"""
Filesystem connector: recursive walk, permission check before read, extensions filter,
extract text (pypdf, docx, openpyxl, etc.), run detector, save filesystem_findings only.
On permission error: save_failure with reason permission_denied.
Scans all compatible/supported file types by extension; unknown types get path/name-only analysis.
"""

import errno
import hashlib
import math
import os
import stat
import tempfile
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any, NamedTuple

from core.content_type import (
    choose_effective_pdf_extension,
    choose_effective_rich_media_extension,
)
from utils.subtitle_text import SUBTITLE_EXTENSIONS, normalize_subtitle_sample

from core.connector_registry import register
from core.archives import (
    ArchiveUnsupportedError,
    SCAN_FAILURE_REASON_ARCHIVE_TYPE_MISMATCH,
    SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD,
    SCAN_FAILURE_REASON_WRONG_PASSWORD,
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
    default_compressed_extensions,
    describe_archive_type_mismatch,
    detect_archive_type,
    iter_archive_members,
    ZipMemberBudgetExceeded,
    ZipMemberReadFailure,
    ZipMemberUnverifiable,
    check_zip_member_bounded,
    zip_lzma_dict_ceiling,
    is_supported_archive,
    iter_zip_member_chunks,
    normalize_compressed_extensions,
    read_zip_member_bounded,
    path_has_compressed_extension,
)
from core.database import storable_text


_OOXML_DECRYPT_EXTS = frozenset({".docx", ".pptx", ".xlsx", ".xlsm"})


def _read_password_protected_office(
    path: Path,
    ext: str,
    password: str | None,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None,
    *,
    max_inner_size: int | None = None,
    max_members: int | None = None,
    max_total_uncompressed: int | None = None,
    max_expansion_ratio: float | int | None = None,
) -> str | None:
    """
    Read password-protected Office files (DOCX, PPTX, XLSX, XLS) using msoffcrypto.
    Returns extracted text if successful, None if file is not encrypted or password is wrong/missing,
    or "" after a bounded pre-check refuses the decrypted package (do not fall back).
    Calls on_read_barrier for wrong/missing password or other decrypt errors.
    """
    try:
        from msoffcrypto import OfficeFile
        from msoffcrypto.exceptions import DecryptionError, InvalidKeyError
        from msoffcrypto.format.xls97 import Xls97File
    except ImportError:
        return None

    fh = path.open("rb")
    try:
        # Use OfficeFile factory to auto-detect format (OOXML or legacy)
        ofile = OfficeFile(fh)
    except Exception:
        fh.close()
        return None

    if not ofile.is_encrypted():
        fh.close()
        return None

    if not password:
        fh.close()
        if on_read_barrier is not None:
            on_read_barrier("encrypted_no_password", str(path))
        return None

    try:
        ofile.load_key(password=password)
    except InvalidKeyError:
        fh.close()
        if on_read_barrier is not None:
            on_read_barrier("wrong_password", str(path))
        return None
    except Exception:
        fh.close()
        if on_read_barrier is not None:
            on_read_barrier("wrong_password", str(path))
        return None

    out_bio = BytesIO()
    try:
        # Xls97File.decrypt() does not accept verify_integrity parameter.
        # Use isinstance check since OfficeFile factory returns the appropriate type.
        if isinstance(ofile, Xls97File):
            ofile.decrypt(out_bio)
        else:
            ofile.decrypt(out_bio, verify_integrity=True)
    except InvalidKeyError:
        fh.close()
        if on_read_barrier is not None:
            on_read_barrier("wrong_password", str(path))
        return None
    except DecryptionError as exc:
        fh.close()
        if on_read_barrier is not None:
            on_read_barrier("decrypt_error", f"{path}: {exc}")
        return None
    except Exception as exc:
        fh.close()
        if on_read_barrier is not None:
            on_read_barrier("decrypt_error", f"{path}: {exc}")
        return None

    fh.close()
    decrypted = out_bio.getvalue()

    # Same bounded checks as on-disk documents before any library opens the bytes.
    if ext in _OOXML_DECRYPT_EXTS:
        if not _check_ooxml_archive_limits(
            path,
            max_inner_size,
            max_members,
            max_total_uncompressed,
            max_expansion_ratio,
            on_read_barrier,
            is_document=True,
            buffer=decrypted,
            display_name=path.name,
        ):
            return ""
    elif ext == ".xls":
        if not _check_decrypted_buffer_limits(
            decrypted,
            display_name=path.name,
            max_inner_size=max_inner_size,
            on_read_barrier=on_read_barrier,
        ):
            return ""

    # Re-open the decrypted content with the appropriate library
    try:
        if ext == ".docx":
            from docx import Document

            doc = Document(BytesIO(decrypted))
            text = " ".join(p.text for p in doc.paragraphs[:50])
            return text[:max_chars] if max_chars else text
        elif ext == ".pptx":
            from pptx import Presentation

            prs = Presentation(BytesIO(decrypted))
            parts = []
            for slide in prs.slides:
                for shape in slide.shapes:
                    # Use hasattr for runtime check; pyright stubs don't model text_frame
                    if hasattr(shape, "has_text_frame") and shape.has_text_frame:
                        # Type narrowing for runtime attribute access
                        text_frame = getattr(shape, "text_frame", None)
                        if text_frame is not None:
                            for para in text_frame.paragraphs:
                                parts.append(para.text)
            text = " ".join(parts)
            return text[:max_chars] if max_chars else text
        elif ext in (".xlsx", ".xls", ".xlsm"):
            import pandas as pd

            try:
                df = pd.read_excel(
                    BytesIO(decrypted), nrows=20, header=None, dtype=object
                )
            except ImportError:
                if on_read_barrier is not None:
                    on_read_barrier(
                        "missing_optional_dependency",
                        f"{path.name}: no reader installed for {ext} after decryption",
                    )
                return ""
            except Exception as exc:
                if on_read_barrier is not None:
                    detail = f"{path.name}: unreadable spreadsheet after decryption ({type(exc).__name__})"
                    on_read_barrier(SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, detail)
                return ""
            text = _spreadsheet_text(df)
            return text[:max_chars] if max_chars else text
    except Exception:
        return None

    return None


def _spreadsheet_text(df: Any) -> str:
    """Join the filled cells; empty ones stay NaN and would break the join (#2570)."""
    return " ".join(df.stack().dropna().astype(str).tolist())


def _starts_like_zip(path: Path) -> bool:
    """True when the file begins with a ZIP local header, as pandas sniffs it.

    ``zipfile.is_zipfile`` searches the end of the file, so it also accepts a
    legacy binary with a ZIP appended.
    """
    with path.open("rb") as handle:
        return handle.read(4) == b"PK\x03\x04"


def _is_odf_encrypted(path: Path) -> bool:
    """
    Check if an ODF file is encrypted by examining its manifest.

    ODF encrypted files carry a META-INF/manifest.xml with entries
    containing manifest:encryption-data.
    """
    import zipfile
    from defusedxml import ElementTree as ET

    try:
        with zipfile.ZipFile(path, "r") as z:
            # Check if manifest exists
            if "META-INF/manifest.xml" not in z.namelist():
                return False
            with z.open("META-INF/manifest.xml") as f:
                manifest_xml = f.read()
            root = ET.fromstring(
                manifest_xml,
                forbid_dtd=True,
                forbid_entities=True,
                forbid_external=True,
            )
            # Namespace for OpenDocument manifest
            ns = {"manifest": "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"}
            # Look for encryption-data elements
            # Any encrypted entry counts: LibreOffice encrypts content.xml,
            # styles.xml, ... (media-type text/xml), never the "/" root entry.
            for file_entry in root.findall(".//manifest:file-entry", ns):
                if file_entry.find("manifest:encryption-data", ns) is not None:
                    return True
            return False
    except Exception:
        # Any error reading the manifest: assume not encrypted
        return False


# Bounded ZIP member reads for ODF 1.4 (#2521 follow-up). ZipExtFile.read()
# hands compressed bytes to BZ2/LZMA decompressors WITHOUT max_length, so a
# member whose declared file_size lies (100) but really holds hundreds of MiB
# inflates the whole stream in one allocation before truncating to the lie.
# The chunked reader lives in core.archives and is shared with the zip branch
# and the OOXML/ODF pre-check (#2288).


class _ODFZipBudgetExceeded(Exception):
    """A ZIP member inflated past the decompression budget."""


def _iter_odf_zip_member_chunks(
    z,
    info,
    *,
    budget_cap: int | None = None,
    max_dict_size: int | None = None,
):
    """Yield inflated chunks of one ZIP member, each bounded to 64 KiB."""
    return iter_zip_member_chunks(
        z, info, budget_cap=budget_cap, max_dict_size=max_dict_size
    )


def _read_odf_zip_members(
    z,
    wanted,
    caps,
    total_cap,
    on_budget_exceeded,
    on_member_read_error: Callable[[str, str], None] | None = None,
    *,
    max_dict_size: int | None = None,
):
    """Read every ZIP member in bounded chunks; return only the wanted blobs."""
    blobs: dict[str, bytes] = {}
    total = 0
    for info in z.infolist():
        if info.is_dir():
            continue
        cap = caps.get(info.filename, total_cap)
        member_total = 0
        parts = []
        try:
            for chunk in _iter_odf_zip_member_chunks(
                z, info, budget_cap=cap, max_dict_size=max_dict_size
            ):
                member_total += len(chunk)
                total += len(chunk)
                if member_total > cap or total > total_cap:
                    on_budget_exceeded(
                        f"{info.filename}: decompression budget exceeded "
                        f"(member={member_total} > {cap}, total={total} > {total_cap})"
                    )
                    raise _ODFZipBudgetExceeded
                parts.append(chunk)
        except _ODFZipBudgetExceeded:
            raise
        except Exception as exc:
            if info.filename not in wanted:
                if on_member_read_error is not None:
                    on_member_read_error(
                        "archive_read_error", f"{info.filename}: {type(exc).__name__}"
                    )
                # continue to next member
                continue
            else:
                raise
        if info.filename in wanted:
            blobs[info.filename] = b"".join(parts)
    return blobs


def _odf14_start_key(password: str) -> bytes:
    """ODF 1.4 start-key-generation: SHA-256(password) before Argon2id (#2513).

    LibreOffice / ODF 1.4 require this intermediate start key; Argon2id is the
    expensive KDF. This is the single product call site for that mandated step
    (CodeQL alerts 490 and 492 triaged as false positive). Callers must not reimplement
    ``hashlib.sha256(password)`` elsewhere.
    """
    return hashlib.sha256(password.encode("utf-8")).digest()


def _read_password_protected_odf14(
    path: Path,
    password: str | None,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None,
    *,
    max_inner_size: int | None = None,
    max_members: int | None = None,
    max_total_uncompressed: int | None = None,
    max_expansion_ratio: float | int | None = None,
) -> str | None:
    """
    Decrypt an ODF 1.4 encrypted-package file in memory (#2513).

    ODF 1.4 uses a single encrypted-package entry containing the entire
    ODF package encrypted with AES-256-GCM and Argon2id key derivation.
    The manifest declares the encryption parameters in the encrypted-package
    entry's manifest:encryption-data element.

    Returns None when the file is not an ODF 1.4 encrypted-package,
    the extracted text on success, or "" after reporting a scan failure.
    The decrypted bytes live only in memory; nothing is written to disk.
    Failure order: unsupported encryption (decrypt_error), then missing
    password (encrypted_no_password), then wrong password (decrypt_error).
    """
    import base64
    import binascii
    import io
    import zipfile
    import zlib

    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    from defusedxml import ElementTree as ET

    def fail(reason: str, why: str) -> str:
        if on_read_barrier is not None:
            on_read_barrier(reason, f"{path}: ODF 1.4 password-protected: {why}")
        return ""

    # Limits to prevent DoS via hostile KDF parameters / zip bombs.
    # C3 (docs/desenho/5.25.md): the ODF 1.4 ceilings can only be lowered by
    # the configuration (max_inner_size / max_total_uncompressed), never raised.
    MAX_MEMORY_KIB = 262144  # 256 MiB
    MAX_ITERATIONS = 16
    MAX_LANES = 16
    MAX_MANIFEST = 1024 * 1024  # 1 MiB manifest cap (structural, fixed)
    DEFAULT_ODF_CEILING = 64 * 1024 * 1024  # 64 MiB
    MAX_PLAIN = (
        min(DEFAULT_ODF_CEILING, max_total_uncompressed)
        if max_total_uncompressed is not None
        else DEFAULT_ODF_CEILING
    )
    MAX_ENCRYPTED_PKG = (
        min(DEFAULT_ODF_CEILING, max_inner_size)
        if max_inner_size is not None
        else DEFAULT_ODF_CEILING
    )
    MAX_INNER_TOTAL = MAX_PLAIN
    # Same LZMA dict ceiling the OOXML/ODF document pre-check uses (#2569 B16).
    inner_size_limit = max_inner_size or DEFAULT_MAX_DOC_INNER_SIZE
    dict_ceiling = zip_lzma_dict_ceiling(inner_size_limit)

    def budget_fail(detail: str) -> None:
        if on_read_barrier is not None:
            on_read_barrier(
                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                f"{path.name}: ODF 1.4 password-protected: {detail}",
            )

    def inner_member_error(reason: str, detail: str) -> None:
        if on_read_barrier is not None:
            on_read_barrier(reason, detail)

    def outer_member_error(reason: str, detail: str) -> None:
        inner_member_error(reason, f"{path.name}|{detail}")

    def decrypted_member_error(reason: str, detail: str) -> None:
        inner_member_error(reason, f"{path.name}|decrypted|{detail}")

    # Declared-size caps keep the original decrypt_error contract. Bounded
    # reads below then catch a *lying* size: declared small, inflated huge.
    try:
        with zipfile.ZipFile(path, "r") as z:
            names = z.namelist()
            if "META-INF/manifest.xml" not in names:
                return None
            if "encrypted-package" not in names:
                return None

            manifest_info = z.getinfo("META-INF/manifest.xml")
            if manifest_info.file_size > MAX_MANIFEST:
                return fail(
                    "decrypt_error",
                    f"manifest size {manifest_info.file_size} exceeds limit {MAX_MANIFEST}",
                )
            enc_info = z.getinfo("encrypted-package")
            if enc_info.file_size > MAX_ENCRYPTED_PKG:
                return fail(
                    "decrypt_error",
                    f"encrypted-package size {enc_info.file_size} exceeds limit {MAX_ENCRYPTED_PKG}",
                )
            try:
                blobs = _read_odf_zip_members(
                    z,
                    {"META-INF/manifest.xml", "encrypted-package"},
                    {
                        "META-INF/manifest.xml": MAX_MANIFEST,
                        "encrypted-package": MAX_ENCRYPTED_PKG,
                    },
                    MAX_PLAIN,
                    budget_fail,
                    outer_member_error,
                    max_dict_size=dict_ceiling,
                )
            except _ODFZipBudgetExceeded:
                return ""
            manifest_xml = blobs["META-INF/manifest.xml"]
            encrypted_blob = blobs["encrypted-package"]
    except Exception:
        # Any error reading outer package: decrypt_error
        return fail("decrypt_error", "unreadable ODF 1.4 package")

    try:
        root = ET.fromstring(
            manifest_xml,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except Exception:
        return fail("decrypt_error", "unreadable manifest")

    # Namespace for OpenDocument manifest
    MANIFEST_NS = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
    LOEXT_NS = "urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0"
    ns = {"manifest": MANIFEST_NS}

    # Helper to get attribute with manifest namespace
    def mf(entry, name: str) -> str | None:
        return entry.get(f"{{{MANIFEST_NS}}}{name}")

    # Helper to get attribute with loext namespace
    def lx(entry, name: str) -> str | None:
        return entry.get(f"{{{LOEXT_NS}}}{name}")

    # Find the encrypted-package entry
    encrypted_entry = None
    for file_entry in root.findall(".//manifest:file-entry", ns):
        if mf(file_entry, "full-path") == "encrypted-package":
            encrypted_entry = file_entry
            break

    if encrypted_entry is None:
        return None  # Not an ODF 1.4 encrypted-package

    # Check declared size of encrypted-package entry (defense against zip bombs)
    try:
        declared_size = int(mf(encrypted_entry, "size") or "0")
    except (ValueError, TypeError):
        declared_size = 0
    if declared_size > MAX_PLAIN:
        return fail(
            "decrypt_error",
            f"declared package size {declared_size} exceeds limit {MAX_PLAIN}",
        )

    enc = encrypted_entry.find("manifest:encryption-data", ns)
    if enc is None:
        return fail("decrypt_error", "missing encryption-data for encrypted-package")

    algo = enc.find("manifest:algorithm", ns)
    kdf = enc.find("manifest:key-derivation", ns)
    if algo is None or kdf is None:
        return fail("decrypt_error", "incomplete encryption-data")

    # Verify cipher is AES-256-GCM (ODF 1.4 standard)
    alg_name = mf(algo, "algorithm-name") or ""
    if not alg_name.endswith("#aes256-gcm"):
        return fail("decrypt_error", f"unsupported cipher: {alg_name}")

    # Check start-key-generation-name (must be SHA-256 per ODF 1.4 spec)
    # The attribute is on the manifest:start-key-generation element
    start_key_gen_elem = enc.find("manifest:start-key-generation", ns)
    start_key_gen_raw = (
        mf(start_key_gen_elem, "start-key-generation-name")
        if start_key_gen_elem is not None
        else None
    )
    start_key_gen: str = start_key_gen_raw if start_key_gen_raw is not None else ""
    if not start_key_gen.endswith("#sha256"):
        return fail(
            "decrypt_error",
            f"unsupported start-key-generation: {start_key_gen}",
        )

    # Check key-derivation-name (must be Argon2id per ODF 1.4 spec with LibreOffice extension)
    # The attribute is on the manifest:key-derivation element (loext namespace for parameters)
    # LibreOffice uses urn:org:documentfoundation:names:experimental:office:manifest:argon2id
    key_derivation_name = mf(kdf, "key-derivation-name") or ""
    if not (
        key_derivation_name.endswith("#argon2id")
        or key_derivation_name.endswith(":argon2id")
    ):
        return fail(
            "decrypt_error",
            f"unsupported key-derivation: {key_derivation_name}",
        )

    # Parse Argon2id parameters with bounds checking
    try:
        iterations = int(lx(kdf, "argon2-iterations") or "0")
        memory = int(lx(kdf, "argon2-memory") or "0")
        lanes = int(lx(kdf, "argon2-lanes") or "0")
    except (ValueError, TypeError):
        return fail("decrypt_error", "invalid kdf parameters")

    if not (
        0 < iterations <= MAX_ITERATIONS
        and 0 < lanes <= MAX_LANES
        and 0 < memory <= MAX_MEMORY_KIB
    ):
        return fail("decrypt_error", "kdf parameters out of bounds")

    # Parse salt and IV
    try:
        salt = base64.b64decode(mf(kdf, "salt") or "", validate=True)
        iv = base64.b64decode(mf(algo, "initialisation-vector") or "", validate=True)
    except (binascii.Error, ValueError):
        return fail("decrypt_error", "invalid salt or iv encoding")

    if len(iv) != 12:
        return fail("decrypt_error", f"AES-GCM requires 12-byte IV, got {len(iv)}")

    # Check password
    if not password:
        return fail("encrypted_no_password", "no password")

    # Derive key using Argon2id
    # The ODF 1.4 manifest (manifest:start-key-generation-name="…#sha256" +
    # manifest:key-derivation-name="…#argon2id") declares this key derivation.
    try:
        key = Argon2id(
            salt=salt,
            length=32,
            iterations=iterations,
            lanes=lanes,
            memory_cost=memory,
        ).derive(_odf14_start_key(password))
    except Exception as exc:
        return fail("decrypt_error", f"key derivation failed: {type(exc).__name__}")

    # Decrypt: LibreOffice may prepend IV to the encrypted blob
    if len(encrypted_blob) >= len(iv) and encrypted_blob[: len(iv)] == iv:
        encrypted_blob = encrypted_blob[len(iv) :]

    try:
        # AESGCM.decrypt expects nonce, ciphertext+tag, associated_data
        # The blob is ciphertext || tag (16 bytes)
        packed = AESGCM(key).decrypt(iv, encrypted_blob, None)
    except InvalidTag:
        return fail("decrypt_error", "wrong password or corrupted data")
    except Exception as exc:
        return fail("decrypt_error", f"decryption failed: {type(exc).__name__}")

    # Inflate the decrypted package (raw DEFLATE, no zlib header)
    try:
        stream = zlib.decompressobj(-zlib.MAX_WBITS)
        plain_package = stream.decompress(packed, MAX_PLAIN + 1)
        if len(plain_package) > MAX_PLAIN or stream.unconsumed_tail:
            budget_fail("decrypted package exceeds size limit")
            return ""
        if not stream.eof:
            return fail("decrypt_error", "truncated deflate stream")
    except zlib.error as exc:
        return fail(
            "decrypt_error", f"corrupt compressed content: {type(exc).__name__}"
        )

    # Same bounded checks as on-disk ODF before odfpy opens the inner package.
    # Refusing here is required: limiting only our own inflate pass is not
    # enough, because odfpy re-reads with the declared LZMA dict_size (#2569 B16).
    if not _check_ooxml_archive_limits(
        path,
        max_inner_size,
        max_members,
        max_total_uncompressed,
        max_expansion_ratio,
        on_read_barrier,
        is_document=True,
        buffer=plain_package,
        display_name=path.name,
    ):
        return ""

    # The pre-check above already refused a buffer that is not a ZIP.
    inner_zip = zipfile.ZipFile(io.BytesIO(plain_package))

    # Check inner zip total declared size before reading
    try:
        inner_total = sum(info.file_size for info in inner_zip.infolist())
        if inner_total > MAX_INNER_TOTAL:
            return fail(
                "decrypt_error",
                f"inner package total size {inner_total} exceeds limit {MAX_INNER_TOTAL}",
            )
    except Exception:
        return fail("decrypt_error", "unreadable inner package manifest")

    with inner_zip:
        if "content.xml" not in inner_zip.namelist():
            return fail("decrypt_error", "content.xml missing from decrypted package")
        try:
            _read_odf_zip_members(
                inner_zip,
                set(),
                {},
                MAX_INNER_TOTAL,
                budget_fail,
                decrypted_member_error,
                max_dict_size=dict_ceiling,
            )
        except _ODFZipBudgetExceeded:
            return ""
        except Exception:
            return fail("decrypt_error", "unreadable content.xml in decrypted package")

    # Extract text from content.xml (paragraphs + headings)
    try:
        from odf import text as odf_text, teletype
        from odf.opendocument import load

        inner_doc = load(io.BytesIO(plain_package))
        # Extract both paragraphs (text:p) and headings (text:h)
        parts = [
            teletype.extractText(el) for el in inner_doc.getElementsByType(odf_text.P)
        ] + [teletype.extractText(el) for el in inner_doc.getElementsByType(odf_text.H)]
        text = " ".join(parts)
        return text[:max_chars] if max_chars else text
    except Exception as exc:
        return fail(
            "decrypt_error",
            f"failed to extract text from decrypted ODF: {type(exc).__name__}",
        )


# Default cap for total uncompressed bytes per member when scanning inside archives.
DEFAULT_MAX_INNER_SIZE = 10_000_000
# Default cap for document parts (OOXML/ODF) — larger to allow legitimate large documents.
DEFAULT_MAX_DOC_INNER_SIZE = 200 * 1024 * 1024  # 200 MiB
# Clamp range for max_inner_size (config may be validated in loader; this is defense-in-depth).
MIN_MAX_INNER_SIZE = 1_000_000  # 1 MB
MAX_MAX_INNER_SIZE = 500_000_000  # 500 MB
# PDF Form XObject walk (#2288): each form is checked once; nesting depth and the
# number of distinct forms are capped so a hostile PDF cannot hang the scan.
_PDF_MAX_FORM_XOBJECT_DEPTH = 32
_PDF_MAX_FORM_XOBJECTS = 1000

# Aggregate archive budgets (#1233) — anti zip-bomb / DoS; applied even when caller omits kwargs.
DEFAULT_MAX_MEMBERS = 1000
MIN_MAX_MEMBERS = 1
MAX_MAX_MEMBERS = 100_000
DEFAULT_MAX_TOTAL_UNCOMPRESSED = 1_000_000_000  # 1 GB
MIN_MAX_TOTAL_UNCOMPRESSED = 1_000_000  # 1 MB
MAX_MAX_TOTAL_UNCOMPRESSED = 50_000_000_000  # 50 GB
DEFAULT_MAX_EXPANSION_RATIO = 200.0
MIN_MAX_EXPANSION_RATIO = 1.0
MAX_MAX_EXPANSION_RATIO = 10_000.0


def _check_decrypted_buffer_limits(
    buffer: bytes,
    *,
    display_name: str,
    max_inner_size: int | None,
    on_read_barrier: Callable[[str, str], None] | None,
) -> bool:
    """Refuse a non-ZIP decrypted buffer that exceeds the document size ceiling.

    Used for legacy ``.xls`` after msoffcrypto (not an OOXML package). Returns
    True when within limits; False after recording ``archive_budget_exceeded``.
    """
    limit = max_inner_size or DEFAULT_MAX_DOC_INNER_SIZE
    if len(buffer) <= limit:
        return True
    if on_read_barrier is not None:
        on_read_barrier(
            SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
            f"{display_name}|decrypted: max_inner_size exceeded "
            f"(size={len(buffer)} > {limit})",
        )
    return False


def _check_ooxml_archive_limits(
    path: Path | None,
    max_inner_size: int | None,
    max_members: int | None,
    max_total_uncompressed: int | None,
    max_expansion_ratio: float | int | None,
    on_read_barrier: Callable[[str, str], None] | None,
    is_document: bool = False,
    *,
    buffer: bytes | None = None,
    display_name: str | None = None,
    password_configured: bool = False,
    allow_encrypted_zip_members: bool = False,
) -> bool:
    """
    Shared pre-check for OOXML/ODF (path or in-memory buffer) before a library opens it.

    Rules in this helper:
    1. ZIP package limits (declared + bounded inflate + LZMA dict ceiling) on path or buffer.
    2. Callers use ``_check_decrypted_buffer_limits`` for non-ZIP decrypted buffers (``.xls``).
    3. Encrypted ZIP members: skip silently when ``allow_encrypted_zip_members`` and a
       password is configured (ZipCrypto reader will open them); otherwise record
       ``encrypted_no_password`` once per file (not per member).

    Returns True if limits are OK, False if a budget was exceeded (failure recorded).
    """
    import zipfile

    label = display_name or (path.name if path is not None else "buffer")

    # For documents (docx, xlsx, pptx, odt, ods, odp), use larger default per-part limit (200 MiB)
    inner_size_limit = max_inner_size or (
        DEFAULT_MAX_DOC_INNER_SIZE if is_document else DEFAULT_MAX_INNER_SIZE
    )

    # For documents, apply defaults when caller omits aggregate budgets
    if is_document:
        if max_members is None:
            max_members = DEFAULT_MAX_MEMBERS
        if max_total_uncompressed is None:
            max_total_uncompressed = DEFAULT_MAX_DOC_INNER_SIZE  # 200 MiB total
        if max_expansion_ratio is None:
            max_expansion_ratio = DEFAULT_MAX_EXPANSION_RATIO

    if buffer is not None:
        compressed_size = len(buffer)
        zip_source: Path | BytesIO = BytesIO(buffer)
    else:
        if path is None:
            return True
        try:
            compressed_size = max(int(path.stat().st_size), 0)
        except OSError:
            compressed_size = 0
        zip_source = path

    try:
        z = zipfile.ZipFile(zip_source, "r")
    except (zipfile.BadZipFile, OSError, TypeError):
        # Not a readable ZIP at all (e.g. legacy .xls on disk): the reader decides.
        # Applies only to opening the file, never to a member (#2288).
        # A decrypted buffer that is not ZIP must not be treated as OK for OOXML.
        if buffer is not None:
            if on_read_barrier is not None:
                on_read_barrier(
                    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                    f"{label}|decrypted: not a readable ZIP package",
                )
            return False
        return True
    with z:
        examined = 0
        total_uncompressed = 0

        def _budget_exceeded(member_label: str, detail: str) -> bool:
            if on_read_barrier is not None:
                on_read_barrier(
                    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                    f"{label}|{member_label}: {detail}",
                )
            return True

        # infolist, not namelist: a name may repeat, and a lookup by name would
        # see only the last entry.
        for info in z.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            declared = info.file_size
            if declared > inner_size_limit:
                if _budget_exceeded(
                    name,
                    f"max_inner_size exceeded (size={declared} > {inner_size_limit})",
                ):
                    return False
            examined += 1
            total_uncompressed += max(int(declared), 0)
            if max_members is not None and examined > max_members:
                if _budget_exceeded(
                    name,
                    f"max_members exceeded (examined={examined} > {max_members})",
                ):
                    return False
            if (
                max_total_uncompressed is not None
                and total_uncompressed > max_total_uncompressed
            ):
                if _budget_exceeded(
                    name,
                    f"max_total_uncompressed exceeded (total={total_uncompressed} > {max_total_uncompressed})",
                ):
                    return False
            if (
                max_expansion_ratio is not None
                and compressed_size > 0
                and math.isfinite(float(max_expansion_ratio))
                and (total_uncompressed / compressed_size) > float(max_expansion_ratio)
            ):
                ratio = total_uncompressed / compressed_size
                if _budget_exceeded(
                    name,
                    f"max_expansion_ratio exceeded (ratio={ratio:.1f} > {max_expansion_ratio})",
                ):
                    return False
        # The declared sizes passed; now inflate each member in bounded
        # chunks and count the real bytes, because the reader library calls
        # z.read() and trusts file_size (#2288). An overrun rejects the file;
        # a corrupted member under a supported method records and goes on;
        # a member we cannot verify (unsupported method / params) is recorded
        # and the walk continues, then the file is refused so the library
        # never gets an unbounded second pass (#2569 / blocker 15).
        unverifiable = False
        dict_ceiling = zip_lzma_dict_ceiling(inner_size_limit)
        encrypted_recorded = False
        for info in z.infolist():
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                # Encrypted ZIP member (#2569 B17 / S17).
                if allow_encrypted_zip_members and password_configured:
                    continue
                if on_read_barrier is not None and not encrypted_recorded:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD,
                        f"{label}|{info.filename}",
                    )
                    encrypted_recorded = True
                continue
            try:
                check_zip_member_bounded(
                    z, info, inner_size_limit, max_dict_size=dict_ceiling
                )
            except ZipMemberBudgetExceeded:
                _budget_exceeded(
                    info.filename,
                    "inflated past its declared size or max_inner_size "
                    f"(declared file_size={info.file_size}, "
                    f"limit={inner_size_limit})",
                )
                return False
            except ZipMemberUnverifiable as e:
                if on_read_barrier is not None:
                    on_read_barrier(e.reason, f"{label}|{info.filename}: {e.detail}")
                unverifiable = True
                continue
            except ZipMemberReadFailure as e:
                if on_read_barrier is not None:
                    on_read_barrier(e.reason, f"{label}|{info.filename}: {e.detail}")
                continue
        return not unverifiable


def _clamp_max_members(raw: int | None) -> int:
    try:
        n = int(raw) if raw is not None else DEFAULT_MAX_MEMBERS
    except (TypeError, ValueError):
        return DEFAULT_MAX_MEMBERS
    return max(MIN_MAX_MEMBERS, min(MAX_MAX_MEMBERS, n))


def _clamp_max_total_uncompressed(raw: int | None) -> int:
    try:
        n = int(raw) if raw is not None else DEFAULT_MAX_TOTAL_UNCOMPRESSED
    except (TypeError, ValueError):
        return DEFAULT_MAX_TOTAL_UNCOMPRESSED
    return max(MIN_MAX_TOTAL_UNCOMPRESSED, min(MAX_MAX_TOTAL_UNCOMPRESSED, n))


def _clamp_max_expansion_ratio(raw: float | int | None) -> float:
    try:
        n = float(raw) if raw is not None else DEFAULT_MAX_EXPANSION_RATIO
    except (TypeError, ValueError):
        return DEFAULT_MAX_EXPANSION_RATIO
    if not math.isfinite(n):
        return DEFAULT_MAX_EXPANSION_RATIO
    return max(MIN_MAX_EXPANSION_RATIO, min(MAX_MAX_EXPANSION_RATIO, n))


def _file_content_fingerprint(raw_bytes: bytes | None) -> str | None:
    """Return blake2s(raw_bytes, digest_size=8).hexdigest() for change detection.

    Returns None when raw_bytes is None or empty. Not a cryptographic commitment
    (see ADR-0051): used only as a fast equality probe between scan runs.
    """
    if not raw_bytes:
        return None
    return hashlib.blake2s(raw_bytes, digest_size=8).hexdigest()


def _file_content_fingerprint_stream(path: Path) -> str | None:
    """Stream a file through blake2s for change detection fingerprinting.

    Reads the on-disk bytes (ciphertext for encrypted files) to compute a
    change-detection fingerprint that does not depend on passwords or
    decryption. Uses chunked reading (64 KB chunks) for bounded memory.
    Returns None on any read error. See ADR-0051.
    """
    try:
        hasher = hashlib.blake2s(digest_size=8)
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
    except OSError:
        return None


def _dir_inode_key(path: Path) -> tuple[int, int] | None:
    """Return (st_dev, st_ino) for a directory, or None if stat fails."""
    try:
        st = path.stat()
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode):
        return None
    return (st.st_dev, st.st_ino)


def _file_inode_key(path: Path) -> tuple[int, int] | None:
    """Return (st_dev, st_ino) for a regular file (symlink not followed)."""
    try:
        st = path.stat(follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return (st.st_dev, st.st_ino)


def _symlink_target_inode_key(entry: os.DirEntry[str]) -> tuple[int, int] | None:
    """Return (st_dev, st_ino) of a symlink's target regular file (#1579)."""
    try:
        st = entry.stat(follow_symlinks=True)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return (st.st_dev, st.st_ino)


def _path_contained_under_root(path: Path, root: Path) -> bool:
    """True when *path* resolves to a location under *root* (#1579 / #1560)."""
    try:
        resolved = path.resolve()
        return resolved.is_relative_to(root)
    except (OSError, ValueError):
        return False


# Thread-name prefix of the intra-target worker pool (#1820).
INTRA_TARGET_THREAD_PREFIX = "databoar-fs-intra"


class InodeDedup:
    """Atomic ``(st_dev, st_ino)`` claim set shared by walkers (#1820).

    ``key in seen`` followed by ``seen.add(key)`` is a check-then-act race once
    more than one thread walks (and free-threaded CPython does not serialize
    the two steps). ``claim`` does both under one lock. Directory and file keys
    live in separate sets so a directory never shadows a file with equal ids.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._dirs: set[tuple[int, int]] = set()
        self._files: set[tuple[int, int]] = set()

    def claim(self, key: tuple[int, int]) -> bool:
        """Return True exactly once per file *key*, even under concurrent callers."""
        return self._claim(self._files, key)

    def claim_dir(self, key: tuple[int, int]) -> bool:
        """Return True exactly once per directory *key*."""
        return self._claim(self._dirs, key)

    def _claim(self, bucket: set[tuple[int, int]], key: tuple[int, int]) -> bool:
        with self._lock:
            if key in bucket:
                return False
            bucket.add(key)
            return True


def iter_scan_files(
    root: Path,
    *,
    recursive: bool,
    dedup: InodeDedup | None = None,
    on_error: Callable[[Path, OSError], None] | None = None,
) -> Iterator[Path]:
    """
    Yield files under *root* for filesystem scans.

    - Does not follow directory symlinks (avoids circular walk loops).
    - Skips duplicate regular files reachable via multiple hard links / symlink aliases.
    - File symlinks: yield the symlink path when the *target* inode is new and the
      resolved target stays under *root* (#1579).
    - *dedup* (#1820): optional shared claim set so several concurrent walkers
      visit each directory and file inode exactly once.
    - *on_error*: called with each folder that could not be read; the walk goes on.
    """
    root = root.resolve()
    seen = dedup if dedup is not None else InodeDedup()

    def _maybe_yield_file_symlink(entry: os.DirEntry[str]) -> Iterator[Path]:
        if not entry.is_file(follow_symlinks=True):
            return
        fpath = Path(entry.path)
        if not _path_contained_under_root(fpath, root):
            return
        fkey = _symlink_target_inode_key(entry)
        if fkey is not None and seen.claim(fkey):
            yield fpath

    def _report(directory: Path, exc: OSError) -> None:
        if on_error is not None:
            on_error(directory, exc)

    def _walk_dir(directory: Path) -> Iterator[Path]:
        try:
            directory.stat()
        except OSError as exc:
            _report(directory, exc)
            return
        dkey = _dir_inode_key(directory)
        if dkey is None:
            return
        if not seen.claim_dir(dkey):
            return
        if not os.access(directory, os.X_OK):
            # Names can be listed, but no entry can be opened.
            _report(directory, PermissionError(errno.EACCES, "folder not searchable"))
            return
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            yield from _maybe_yield_file_symlink(entry)
                            continue
                        if entry.is_file(follow_symlinks=False):
                            fpath = Path(entry.path)
                            fkey = _file_inode_key(fpath)
                            if fkey is not None and seen.claim(fkey):
                                yield fpath
                        elif recursive and entry.is_dir(follow_symlinks=False):
                            yield from _walk_dir(Path(entry.path))
                    except OSError:
                        continue
        except OSError as exc:
            _report(directory, exc)

    yield from _walk_dir(root)


# Plain text and markup (read as text with errors=replace)
_TEXT_EXTENSIONS = {
    ".txt",
    ".csv",
    ".tsv",
    ".tab",
    ".json",
    ".jsonl",
    ".ndjson",
    ".xml",
    ".html",
    ".htm",
    ".xhtml",
    ".md",
    ".markdown",
    ".rst",
    ".log",
    ".ini",
    ".cfg",
    ".conf",
    ".config",
    ".yml",
    ".yaml",
    ".toml",
    ".env",
    ".properties",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
    ".py",
    ".js",
    ".ts",
    ".mjs",
    ".cjs",
    ".vue",
    ".rb",
    ".php",
    ".pl",
    ".pm",
    ".java",
    ".kt",
    ".kts",
    ".scala",
    ".go",
    ".rs",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".cs",
    ".vb",
    ".r",
    ".R",
    ".graphql",
    ".gql",
    ".tex",
    ".bib",
    ".rtf",
    ".rtfd",
    ".rdf",
    ".owl",
    ".ttl",
    ".n3",
    ".svg",
    ".svgz",
    ".diff",
    ".patch",
    # Sidecar subtitles / captions (timing stripped before sensitivity scan; see utils/subtitle_text.py)
    ".srt",
    ".vtt",
    ".ass",
    ".ssa",
}

# Binary/document formats with dedicated extractors
_DOCUMENT_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".odt",
    ".ods",
    ".odp",
    ".odm",
    ".odg",
    ".odf",
    ".odb",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".xlsb",
    ".ppt",
    ".pptx",
    ".pps",
    ".ppsx",
    ".msg",
    ".eml",
    ".mht",
    ".mhtml",
    ".epub",
}

# Database / structured (sample or path-only)
_DATA_EXTENSIONS = {
    ".sqlite",
    ".sqlite3",
    ".db",
    ".accdb",
    ".mdb",
    ".parquet",
    ".feather",
    ".orc",
    ".avro",
    ".dbf",
}

# Supported extensions = all of the above (recursive scan uses this when config does not override)
SUPPORTED_EXTENSIONS = _TEXT_EXTENSIONS | _DOCUMENT_EXTENSIONS | _DATA_EXTENSIONS

# Optional: extension -> MIME (for reference; scanning is extension-based)
EXTENSION_MIME = {
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".xml": "application/xml",
    ".html": "text/html",
    ".htm": "text/html",
    ".eml": "message/rfc822",
    ".msg": "application/vnd.ms-outlook",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".rtf": "application/rtf",
    ".sqlite": "application/vnd.sqlite3",
    ".yml": "text/yaml",
    ".yaml": "text/yaml",
}


def _is_unread_encrypted_odf(ext: str, content: str, reasons: set[str]) -> bool:
    """True when an encrypted ODF was not read: detection has nothing to judge (#2646)."""
    return (
        not content
        and ext.lower() in (".odt", ".ods", ".odp")
        and bool(reasons & {"decrypt_error", "encrypted_no_password"})
    )


def _read_text_sample(
    path: Path,
    ext: str,
    max_chars: int = 10000,
    file_passwords: dict[str, str] | None = None,
    *,
    rich_media_metadata: bool = False,
    scan_image_ocr: bool = False,
    ocr_max_dimension: int = 2000,
    ocr_lang: str = "eng",
    scan_for_stego: bool = False,
    on_read_barrier: Callable[[str, str], None] | None = None,
    max_inner_size: int | None = None,
    max_members: int | None = None,
    max_total_uncompressed: int | None = None,
    max_expansion_ratio: float | int | None = None,
) -> str:
    """Extract text from file for sensitivity scan; return empty on error. No content stored after return.

    ``max_chars`` is a **character budget** for plain-text-like types (``.txt``, ``.md``, …).
    It comes from ``file_scan.file_sample_max_chars`` (not ``sample_limit``, which is still used
    for SQL row caps and similar).
    When file_passwords is provided (e.g. {'.pdf': 'secret', 'default': 'fallback'}), use it to open
    password-protected PDF and ZIP-based (e.g. .pptx) files. Unsupported or wrong password yields empty string.

    When *rich_media_metadata* or *scan_image_ocr* is true, image/audio/video extensions invoke
    ``connectors.rich_media_sample.build_rich_media_text_sample`` (optional mutagen, ffprobe, tesseract).

    When *scan_for_stego* is true, rich-media containers may receive a short entropy-based hint line
    (heuristic only; see ``connectors.stego_hint``).
    """
    pw = file_passwords or {}

    def finalize(text: str) -> str:
        text = text if len(text) <= max_chars else text[:max_chars]
        if not scan_for_stego:
            return text[:max_chars]
        from connectors.stego_hint import append_stego_hint

        return append_stego_hint(path, ext, text, max_chars)

    # C3: note that a failure was recorded so the outer classifier (C1) does not
    # add a second one. Every call is still forwarded: containers report one
    # failure per unreadable member.
    _barrier_recorded = False
    _caller_barrier = on_read_barrier

    def _barrier(reason: str, detail: str) -> None:
        nonlocal _barrier_recorded
        _barrier_recorded = True
        if _caller_barrier is not None:
            _caller_barrier(reason, detail)

    on_read_barrier = _barrier

    try:
        from connectors.rich_media_sample import build_rich_media_text_sample
        from core.rich_media_magic import IMAGE_EXTENSIONS, RICH_MEDIA_SCAN_EXTENSIONS

        if ext.lower() in RICH_MEDIA_SCAN_EXTENSIONS and (
            rich_media_metadata or scan_image_ocr
        ):
            from core.licensing.augmented_scan import effective_rich_media_flags

            metadata_ok, ocr_ok = effective_rich_media_flags(
                rich_media_metadata, scan_image_ocr
            )
            if not metadata_ok and not ocr_ok:
                return finalize("")
            return finalize(
                build_rich_media_text_sample(
                    path,
                    ext,
                    max_chars,
                    metadata=metadata_ok,
                    image_ocr=bool(ocr_ok and ext.lower() in IMAGE_EXTENSIONS),
                    ocr_max_dimension=ocr_max_dimension,
                    ocr_lang=ocr_lang,
                )
            )

        # Plain text and markup: read as text
        if ext in _TEXT_EXTENSIONS:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read(max_chars)
            if ext in SUBTITLE_EXTENSIONS:
                return finalize(normalize_subtitle_sample(raw, ext)[:max_chars])
            return finalize(raw)

        if ext == ".pdf":
            from pypdf import PdfReader
            from pypdf import Configuration, apply_configuration
            from pypdf.errors import LimitReachedError
            from pypdf.generic import (
                NameObject,
                StreamObject,
                IndirectObject,
                DictionaryObject,
            )

            inner_size_limit = max_inner_size or DEFAULT_MAX_INNER_SIZE

            # Configure pypdf's built-in stream limits based on max_inner_size
            # pypdf 7.1.0 bounds every filter via Configuration attributes
            # Use min() with pypdf defaults so we never loosen the built-in guards
            config = Configuration(
                zlib_maximum_output_length=inner_size_limit,
                lzw_maximum_output_length=inner_size_limit,
                run_length_maximum_output_length=inner_size_limit,
                jbig2_maximum_output_length=inner_size_limit,
                brotli_maximum_output_length=inner_size_limit,
                array_based_stream_maximum_output_length=inner_size_limit,
                maximum_declared_stream_length=inner_size_limit,
                flate_maximum_row_length=min(inner_size_limit, 4_000_000),
                flate_maximum_columns=min(inner_size_limit, 250_000),
            )

            try:
                with apply_configuration(config):
                    reader = PdfReader(path)
                    if reader.is_encrypted:
                        password = pw.get(ext) or pw.get("default")
                        if password:
                            decrypt_status = reader.decrypt(password)
                            if decrypt_status == 0:
                                if on_read_barrier is not None:
                                    on_read_barrier(
                                        SCAN_FAILURE_REASON_WRONG_PASSWORD, str(path)
                                    )
                                return finalize("")
                        else:
                            if on_read_barrier is not None:
                                on_read_barrier(
                                    SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD, str(path)
                                )
                            return finalize("")

                    # Check Form XObject streams for size limit before extracting text.
                    # Walk page resources -> /XObject -> /Form -> /Resources with an
                    # explicit stack: every form is visited once (cycles and shared
                    # forms), depth and form count are capped, and indirect objects are
                    # resolved at every level.

                    def _resolve(obj: Any) -> Any:
                        if isinstance(obj, IndirectObject):
                            try:
                                return obj.get_object()
                            except RecursionError:
                                raise
                            except Exception:
                                return None
                        return obj

                    def _budget(detail: str) -> bool:
                        if on_read_barrier is not None:
                            on_read_barrier(
                                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                f"{path.name}|{detail}",
                            )
                        return True

                    visited_forms: set[tuple[int, int] | int] = set()

                    def _check_form_xobjects(
                        page_resources: DictionaryObject,
                    ) -> bool:
                        """Check Form XObjects reachable from *page_resources*.
                        Returns True if a limit was exceeded and scan should stop.
                        """
                        stack: list[tuple[Any, str, int]] = [(page_resources, "", 0)]
                        while stack:
                            resources_obj, path_prefix, depth = stack.pop()
                            resources_dict = _resolve(resources_obj)
                            if not isinstance(resources_dict, DictionaryObject):
                                continue
                            xobjects = _resolve(resources_dict.get("/XObject"))
                            if not isinstance(xobjects, DictionaryObject):
                                continue
                            for xobj_name, xobj_ref in xobjects.items():
                                if isinstance(xobj_ref, IndirectObject):
                                    key: tuple[int, int] | int = (
                                        xobj_ref.idnum,
                                        xobj_ref.generation,
                                    )
                                else:
                                    key = id(xobj_ref)
                                if key in visited_forms:
                                    continue
                                xobj = _resolve(xobj_ref)
                                if not isinstance(xobj, StreamObject):
                                    continue
                                if xobj.get("/Subtype") != NameObject("/Form"):
                                    continue
                                visited_forms.add(key)
                                label = f"form_xobject:{path_prefix}{xobj_name}"
                                if len(visited_forms) > _PDF_MAX_FORM_XOBJECTS:
                                    return _budget(
                                        f"{label}: form XObject count exceeds "
                                        f"{_PDF_MAX_FORM_XOBJECTS}"
                                    )
                                if depth + 1 > _PDF_MAX_FORM_XOBJECT_DEPTH:
                                    return _budget(
                                        f"{label}: form XObject nesting depth exceeds "
                                        f"{_PDF_MAX_FORM_XOBJECT_DEPTH}"
                                    )
                                # Check declared stream length
                                length = xobj.get("/Length")
                                if length is not None:
                                    try:
                                        declared_len = int(length)
                                    except (ValueError, TypeError):
                                        declared_len = 0
                                    if declared_len > inner_size_limit:
                                        return _budget(
                                            f"{label}: declared length {declared_len} "
                                            f"exceeds max_inner_size {inner_size_limit}"
                                        )
                                # Decode under the configured pypdf limits; over the
                                # limit, LimitReachedError is raised.
                                try:
                                    _ = xobj.get_data()
                                except LimitReachedError:
                                    return _budget(
                                        f"{label}: decoded stream exceeds limit"
                                    )
                                form_resources = xobj.get("/Resources")
                                if form_resources is not None:
                                    stack.append(
                                        (
                                            form_resources,
                                            f"{path_prefix}{xobj_name}",
                                            depth + 1,
                                        )
                                    )
                        return False

                    for page in reader.pages[:5]:
                        resources = page.get("/Resources")
                        if not resources:
                            continue
                        if _check_form_xobjects(resources):
                            return finalize("")

                    return finalize(
                        " ".join(p.extract_text() or "" for p in reader.pages[:5])[
                            :max_chars
                        ]
                    )
            except LimitReachedError as e:
                # pypdf's built-in limit was exceeded -> record budget exceeded
                if on_read_barrier is not None:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                        f"{path.name}|stream: {e}",
                    )
                return finalize("")
            except Exception as e:
                # Any other error is an unreadable file: record it, never report clean
                if on_read_barrier is not None:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                        f"{path.name}|stream: {type(e).__name__}: {e}",
                    )
                return finalize("")
        if ext == ".docx":
            # Check OOXML archive limits before document reader opens it (#2288)
            if not _check_ooxml_archive_limits(
                path,
                max_inner_size,
                max_members,
                max_total_uncompressed,
                max_expansion_ratio,
                on_read_barrier,
                is_document=True,
            ):
                return finalize("")
            # Try password-protected Office file first
            result = _read_password_protected_office(
                path,
                ext,
                pw.get(ext) or pw.get("default"),
                max_chars,
                on_read_barrier,
                max_inner_size=max_inner_size,
                max_members=max_members,
                max_total_uncompressed=max_total_uncompressed,
                max_expansion_ratio=max_expansion_ratio,
            )
            if result is not None:
                return finalize(result)
            # Fallback to plain docx
            from docx import Document

            doc = Document(str(path))
            return finalize(" ".join(p.text for p in doc.paragraphs[:50])[:max_chars])
        if ext == ".doc":
            # Extension ".doc" may be OOXML (ZIP) readable like .docx, or legacy Word 97-2003 (OLE binary).
            # Shared helper: ZIP → full archive limits; non-ZIP (OLE) → True so mammoth still runs.
            if not _check_ooxml_archive_limits(
                path,
                max_inner_size,
                max_members,
                max_total_uncompressed,
                max_expansion_ratio,
                _barrier,
                is_document=True,
            ):
                return finalize("")
            # Optional mammoth handles OOXML; OLE binary typically fails at zip open — path/name still analyzed.
            import mammoth

            with path.open("rb") as fh:
                result = mammoth.extract_raw_text(fh)
            raw = result.value or ""
            return finalize(raw)
        if ext in (".odt", ".ods", ".odp"):
            # Check ODF archive limits before document reader opens it (#2288)
            # ODF files are ZIP-based; apply same limits as OOXML documents
            if not _check_ooxml_archive_limits(
                path,
                max_inner_size,
                max_members,
                max_total_uncompressed,
                max_expansion_ratio,
                on_read_barrier,
                is_document=True,
            ):
                return finalize("")

            # First, try ODF 1.4 encrypted-package decryption (#2513).
            # If the file is an ODF 1.4 encrypted-package, this will decrypt
            # and extract text in memory. It returns None if not an ODF 1.4
            # encrypted-package, the text on success, or "" after reporting
            # a scan failure via on_read_barrier.
            result = _read_password_protected_odf14(
                path,
                pw.get(ext) or pw.get("default"),
                max_chars,
                on_read_barrier,
                max_inner_size=max_inner_size,
                max_members=max_members,
                max_total_uncompressed=max_total_uncompressed,
                max_expansion_ratio=max_expansion_ratio,
            )
            if result is not None:
                return finalize(result)

            # Not an ODF 1.4 encrypted-package: check for other encryption.
            # Encrypted ODF with per-entry encryption (ODF 1.2/1.1) is not
            # supported for decryption (#2459). Record a scan failure.
            if _is_odf_encrypted(path):
                if on_read_barrier is not None:
                    on_read_barrier(
                        "decrypt_error",
                        f"{path}: ODF password-protected: unsupported encryption layout (each entry encrypted on its own, ODF 1.0 to 1.3); only the ODF 1.4 encrypted-package is decrypted",
                    )
                return finalize("")

            # Not encrypted: use the plain ODF reader.
            try:
                from odf.opendocument import load
                from odf import text as odf_text, teletype

                doc = load(path)
                parts = [
                    teletype.extractText(el) for el in doc.getElementsByType(odf_text.P)
                ]
                return finalize(" ".join(parts)[:max_chars])
            except Exception as exc:
                # Unreadable ODF: never a clean sample.
                if on_read_barrier is not None:
                    on_read_barrier(
                        "decrypt_error",
                        f"{path}: unreadable ODF content ({type(exc).__name__})",
                    )
                return finalize("")
        if ext in (".xls", ".xlsb") or (
            ext in (".xlsx", ".xlsm") and not _starts_like_zip(path)
        ):
            # pandas picks the reader by content and loads the whole workbook, so
            # anything the ZIP pre-check cannot bound is capped on disk (#2586).
            size_limit = max_inner_size or DEFAULT_MAX_DOC_INNER_SIZE
            try:
                size = path.stat().st_size
            except OSError as exc:
                if on_read_barrier is not None:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                        f"{path.name}: cannot stat file ({type(exc).__name__})",
                    )
                return finalize("")
            if size > size_limit:
                if on_read_barrier is not None:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                        f"{path.name}: file size exceeded ({size} > {size_limit})",
                    )
                return finalize("")
        if ext in (".xlsx", ".xls", ".xlsm", ".xlsb"):
            # Check OOXML archive limits before document reader opens it (#2288)
            if not _check_ooxml_archive_limits(
                path,
                max_inner_size,
                max_members,
                max_total_uncompressed,
                max_expansion_ratio,
                on_read_barrier,
                is_document=True,
            ):
                return finalize("")
        if ext in (".xlsx", ".xls", ".xlsm"):
            # Try password-protected Office file first
            result = _read_password_protected_office(
                path,
                ext,
                pw.get(ext) or pw.get("default"),
                max_chars,
                on_read_barrier,
                max_inner_size=max_inner_size,
                max_members=max_members,
                max_total_uncompressed=max_total_uncompressed,
                max_expansion_ratio=max_expansion_ratio,
            )
            if result is not None:
                return finalize(result)
            if _barrier_recorded:
                # Encrypted and not read: pandas would add a second, wrong failure (#2644).
                return finalize("")
            # Fallback to plain xlsx
            import pandas as pd

            try:
                df = pd.read_excel(path, nrows=20, header=None, dtype=object)
            except ImportError:
                if on_read_barrier is not None:
                    on_read_barrier(
                        "missing_optional_dependency",
                        f"{path.name}: no reader installed for {ext}",
                    )
                return finalize("")
            except Exception as exc:
                if on_read_barrier is not None:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                        f"{path.name}: unreadable spreadsheet ({type(exc).__name__})",
                    )
                return finalize("")
            return finalize(_spreadsheet_text(df)[:max_chars])
        if ext == ".xlsb":
            if not _starts_like_zip(path):
                if on_read_barrier is not None:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                        f"{path.name}: unreadable spreadsheet (not a ZIP package)",
                    )
                return finalize("")
            try:
                import pandas as pd

                df = pd.read_excel(
                    path, engine="pyxlsb", nrows=20, header=None, dtype=object
                )
                return finalize(_spreadsheet_text(df)[:max_chars])
            except ImportError:
                if on_read_barrier is not None:
                    on_read_barrier(
                        "missing_optional_dependency",
                        f"{path.name}: no reader installed for {ext}",
                    )
                return finalize("")
            except Exception as exc:
                if on_read_barrier is not None:
                    on_read_barrier(
                        SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                        f"{path.name}: unreadable spreadsheet ({type(exc).__name__})",
                    )
                return finalize("")
        if ext == ".pptx":
            # Check OOXML archive limits before document reader opens it (#2288).
            # ZipCrypto .pptx: when a password is configured the alternative
            # reader opens encrypted members — do not record false
            # encrypted_no_password per member (#2569 B17 / S17).
            pptx_password = pw.get(ext) or pw.get("default")
            if not _check_ooxml_archive_limits(
                path,
                max_inner_size,
                max_members,
                max_total_uncompressed,
                max_expansion_ratio,
                on_read_barrier,
                is_document=True,
                password_configured=bool(pptx_password),
                allow_encrypted_zip_members=True,
            ):
                return finalize("")
            # Try password-protected Office file first
            result = _read_password_protected_office(
                path,
                ext,
                pptx_password,
                max_chars,
                on_read_barrier,
                max_inner_size=max_inner_size,
                max_members=max_members,
                max_total_uncompressed=max_total_uncompressed,
                max_expansion_ratio=max_expansion_ratio,
            )
            if result is not None:
                return finalize(result)
            # Fallback to ZIP-based password (legacy)
            with zipfile.ZipFile(path, "r") as z:
                password = pptx_password
                if password:
                    z.setpassword(
                        password.encode("utf-8")
                        if isinstance(password, str)
                        else password
                    )
                pwd_bytes = (
                    (
                        password.encode("utf-8")
                        if isinstance(password, str)
                        else password
                    )
                    if password
                    else None
                )
                # C4 (T5.29): per-part and total budgets are separate.
                # part_limit = max_inner_size or 200 MiB default.
                # total_limit = max_total_uncompressed or 200 MiB default.
                part_limit = max_inner_size or DEFAULT_MAX_DOC_INNER_SIZE
                total_limit = max_total_uncompressed or DEFAULT_MAX_DOC_INNER_SIZE
                parts = []
                slides_total = 0
                for info in z.infolist():
                    name = info.filename
                    if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                        # Pre-read bound: refuse before inflating a slide whose
                        # cumulative declared size pushes the running total past
                        # the budget.
                        if slides_total + info.file_size > total_limit:
                            if on_read_barrier is not None:
                                on_read_barrier(
                                    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                    f"{path.name}: total slide size exceeded "
                                    f"({slides_total + info.file_size} > {total_limit})",
                                )
                            return finalize("")
                        try:
                            raw = read_zip_member_bounded(
                                z,
                                info,
                                min(part_limit, total_limit - slides_total),
                                pwd_bytes,
                                max_dict_size=zip_lzma_dict_ceiling(part_limit),
                            )
                        except ZipMemberBudgetExceeded as e:
                            if on_read_barrier is not None:
                                on_read_barrier(
                                    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                    f"{path.name}|{name}: {e}",
                                )
                            return finalize("")
                        except ZipMemberReadFailure as e:
                            # Pre-check already records encrypted_no_password
                            # once per file; do not duplicate here (#2569 B17).
                            if e.reason == SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD:
                                continue
                            if on_read_barrier is not None:
                                on_read_barrier(
                                    e.reason, f"{path.name}|{name}: {e.detail}"
                                )
                            continue
                        slides_total += len(raw)
                        if slides_total > total_limit:
                            if on_read_barrier is not None:
                                on_read_barrier(
                                    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                    f"{path.name}: total slide size exceeded ({slides_total} > {total_limit})",
                                )
                            return finalize("")
                        data = raw.decode("utf-8", errors="replace")
                        import re

                        parts.append(re.sub(r"<[^>]+>", " ", data))
                return finalize(" ".join(parts)[:max_chars])
        if ext == ".msg":
            import extract_msg

            msg = extract_msg.Message(path)
            try:
                body = (msg.body or "") + " " + (msg.subject or "")
                for att in (msg.attachments or [])[:3]:
                    body += " " + (getattr(att, "longFilename", "") or "")
            finally:
                msg.close()
            return finalize(body[:max_chars])
        if ext in (".eml", ".mht", ".mhtml"):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return finalize(f.read(max_chars))
        if ext == ".epub":
            from connectors.data_soup_formats import sample_epub_text

            return finalize(
                sample_epub_text(
                    path,
                    max_chars,
                    _barrier,
                    max_inner_size or DEFAULT_MAX_DOC_INNER_SIZE,
                )
            )
        from core.licensing.augmented_scan import (
            DATA_SOUP_EXTRA_EXTENSIONS,
            data_soup_formats_allowed,
        )

        if ext in DATA_SOUP_EXTRA_EXTENSIONS and not data_soup_formats_allowed():
            return finalize("")
        if ext == ".parquet":
            from connectors.data_soup_formats import sample_parquet_text

            return finalize(sample_parquet_text(path, max_chars, _barrier))
        if ext == ".feather":
            from connectors.data_soup_formats import sample_feather_text

            return finalize(sample_feather_text(path, max_chars, _barrier))
        if ext == ".orc":
            from connectors.data_soup_formats import sample_orc_text

            return finalize(sample_orc_text(path, max_chars, _barrier))
        if ext == ".avro":
            from connectors.data_soup_formats import sample_avro_text

            return finalize(sample_avro_text(path, max_chars, _barrier))
        if ext == ".dbf":
            from connectors.data_soup_formats import sample_dbf_text

            return finalize(sample_dbf_text(path, max_chars, _barrier))
        # .sqlite, .db, .accdb, .mdb: path/name only for text; SQLite files scanned as DB in run() when scan_sqlite_as_db
        return finalize("")
    except Exception as e:
        # C1 (5.30): single outer classifier for every read error that escapes a
        # branch. Reasons already exist; no new reason code (DEC-2).
        if _barrier_recorded:
            return finalize("")
        if isinstance(e, ImportError):
            # ModuleNotFoundError is a subclass of ImportError
            from core.validation import clean_error

            msg = clean_error(e)[:200]
            _barrier(
                "missing_optional_dependency",
                f"{path.name}: no reader installed for {ext}: {msg}",
            )
        elif isinstance(e, PermissionError):
            _barrier(
                "permission_denied",
                f"{path.name}: permission denied while reading",
            )
        else:
            # No str(e) here: readers of .msg/.docx may quote file content.
            _barrier(
                SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                f"{path.name}: unreadable {ext} file ({type(e).__name__})",
            )
        return finalize("")


def _scan_sqlite_file_as_db(
    file_path: Path,
    scanner: Any,
    sample_limit: int = 5,
    *,
    on_read_barrier: Callable[[str, str], None] | None = None,
) -> list[dict[str, Any]]:
    """
    Open a .sqlite/.sqlite3/.db file with SQLAlchemy, discover tables/columns, sample and detect.
    Returns list of findings (dicts for save_finding source_type=filesystem); file_name encodes table.column.
    No raw content stored. *on_read_barrier* gets one failure for an unreadable file and one
    per table that could not be sampled (type name only: a driver message can quote cells).
    """
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.engine import URL

    from connectors.sql_sampling import SamplingManager, resolve_sql_sample_limit
    from connectors.sample_value_dedup import (
        join_distinct_sample,
        resolve_fetch_row_budget,
    )

    findings = []

    def _barrier(reason: str, detail: str) -> None:
        if on_read_barrier is not None:
            on_read_barrier(reason, f"{file_path.name}: {detail}")

    try:
        engine = create_engine(
            URL.create("sqlite", database=str(file_path.resolve())),
            pool_pre_ping=True,
        )
    except Exception as exc:
        _barrier(
            SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
            f"unreadable SQLite file ({type(exc).__name__})",
        )
        return []
    try:
        inspector = inspect(engine)
        eff_limit = resolve_sql_sample_limit(sample_limit)
        fetch_budget = resolve_fetch_row_budget(eff_limit)
        sqlite_logged: set[str] = set()
        with engine.connect() as conn:
            for table in inspector.get_table_names():
                table_error = ""
                try:
                    columns = inspector.get_columns(table)
                except Exception as exc:
                    table_error = type(exc).__name__
                    columns = []
                for col in columns:
                    cname = col["name"]
                    ctype = str(col["type"])
                    try:
                        safe_table = table.replace('"', '""')
                        safe_col = cname.replace('"', '""')
                        plan = SamplingManager.build_column_sample(
                            "sqlite",
                            safe_col=safe_col,
                            safe_table=safe_table,
                            safe_schema="",
                            schema=None,
                            limit=fetch_budget,
                            table_metadata=None,
                        )
                        log_key = f"{file_path.name}:{table}"
                        if log_key not in sqlite_logged:
                            sqlite_logged.add(log_key)
                            try:
                                from utils.logger import get_logger

                                get_logger().info(
                                    "sql_sampling table=%s strategy=%s dialect=sqlite",
                                    log_key,
                                    plan.strategy_label,
                                )
                            except Exception:
                                pass
                        row = conn.execute(plan.query)
                        sample = join_distinct_sample(
                            (r[0] for r in row), distinct_cap=eff_limit
                        )
                    except Exception as exc:
                        table_error = table_error or type(exc).__name__
                        sample = ""
                    res = scanner.scan_column(cname, sample, connector_data_type=ctype)
                    if res["sensitivity_level"] == "LOW":
                        continue
                    findings.append(
                        {
                            "path": str(file_path.parent),
                            "file_name": f"{file_path.name} | {table}.{cname}",
                            "data_type": ctype,
                            "sensitivity_level": res["sensitivity_level"],
                            "pattern_detected": res["pattern_detected"],
                            "norm_tag": res.get("norm_tag", ""),
                            "ml_confidence": res.get("ml_confidence", 0),
                        }
                    )
                if table_error:
                    _barrier(
                        "sampling_error",
                        f"table {table} not fully sampled ({table_error})",
                    )
    except Exception as exc:
        _barrier(
            SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
            f"unreadable SQLite file ({type(exc).__name__})",
        )
    finally:
        engine.dispose()
    return findings


def remote_read_barrier(
    save: Callable[[str, str], None],
    display: str,
    temp_path: str | Path,
    reasons: set[str],
) -> Callable[[str, str], None]:
    """Read barrier for a downloaded copy: details name the remote file, not the temp one.

    *reasons* collects what was recorded, for ``_is_unread_encrypted_odf``.
    """
    temp = Path(temp_path)

    def _barrier(reason: str, detail: str) -> None:
        reasons.add(reason)
        tail = detail.replace(str(temp), "").replace(temp.name, "").lstrip(": ")
        save(reason, f"{display}: {tail}" if tail else display)

    return _barrier


class FilesystemConnector:
    """
    Scan a directory recursively (or not), filter by extensions, check os.access(R_OK) before read,
    run sensitivity detection, save filesystem findings. Implements run() for engine.
    """

    SQLITE_EXTENSIONS = {".sqlite", ".sqlite3", ".db"}

    def __init__(
        self,
        target_config: dict[str, Any],
        scanner: Any,
        db_manager: Any,
        extensions: set[str] | list[str] | None = None,
        scan_sqlite_as_db: bool = True,
        sample_limit: int = 5,
        file_sample_max_chars: int = 12_000,
        file_passwords: dict[str, str] | None = None,
    ):
        self.config = target_config
        self.scanner = scanner
        self.db_manager = db_manager
        self.scan_sqlite_as_db = scan_sqlite_as_db
        self.sample_limit = sample_limit
        self.file_sample_max_chars = int(file_sample_max_chars)
        self.file_passwords = file_passwords or {}
        # Optional: scan inside compressed files (archives) – wiring only; extraction handled later.
        fs_opts = target_config.get("file_scan") or {}
        self.scan_compressed = bool(
            fs_opts.get("scan_compressed")
        )  # default False when not present
        # max_inner_size may be None -> meaning "use engine/connector default" in later phases
        self.max_inner_size = fs_opts.get("max_inner_size")
        # Aggregate budgets (#1233); None -> scan_archive_at_path applies defaults.
        self.max_members = fs_opts.get("max_members")
        self.max_total_uncompressed = fs_opts.get("max_total_uncompressed")
        self.max_expansion_ratio = fs_opts.get("max_expansion_ratio")
        # Clamp max_depth to a reasonable maximum (10) to prevent excessive recursion
        # Allow 0 to disable nested archive scanning entirely
        try:
            raw_max_depth = int(fs_opts.get("max_depth", 3))
        except (TypeError, ValueError):
            raw_max_depth = 3
        self.max_depth = max(0, min(10, raw_max_depth))
        self.compressed_extensions = normalize_compressed_extensions(
            fs_opts.get("compressed_extensions") or default_compressed_extensions()
        )
        # Planned: optional content-based type detection helper (magic bytes) to help
        # with renamed/cloaked files. Currently an inert toggle; future phases will
        # consult this flag before choosing how to extract/scan content.
        self.use_content_type = bool(fs_opts.get("use_content_type", False))
        from core.licensing.augmented_scan import effective_rich_media_flags

        self.scan_rich_media_metadata, self.scan_image_ocr = effective_rich_media_flags(
            bool(fs_opts.get("scan_rich_media_metadata", False)),
            bool(fs_opts.get("scan_image_ocr", False)),
        )
        try:
            self.ocr_max_dimension = int(fs_opts.get("ocr_max_dimension", 2000))
        except (TypeError, ValueError):
            self.ocr_max_dimension = 2000
        self.ocr_max_dimension = max(256, min(8000, self.ocr_max_dimension))
        self.ocr_lang = str(fs_opts.get("ocr_lang") or "eng").strip() or "eng"
        self.scan_for_stego = bool(fs_opts.get("scan_for_stego", False))
        # "*" or "all" in list => use full SUPPORTED_EXTENSIONS; else use provided list or default
        use_all = False
        if extensions:
            exts = (
                list(extensions)
                if isinstance(extensions, (list, set))
                else [extensions]
            )
            use_all = any(str(x).strip().lower() in ("*", "all", ".*") for x in exts)
        self.extensions = (
            SUPPORTED_EXTENSIONS if use_all else set(extensions or SUPPORTED_EXTENSIONS)
        )
        # Normalize to lowercase with dot
        self.extensions = {
            e if e.startswith(".") else f".{e.lstrip('*')}" for e in self.extensions
        }
        from core.rich_media_magic import IMAGE_EXTENSIONS, RICH_MEDIA_SCAN_EXTENSIONS

        if self.scan_rich_media_metadata:
            self.extensions = set(self.extensions) | set(RICH_MEDIA_SCAN_EXTENSIONS)
        elif self.scan_image_ocr:
            self.extensions = set(self.extensions) | set(IMAGE_EXTENSIONS)

    def _scan_archive_contents(
        self,
        file_path: Path,
        target_name: str,
        scan_root: Path,
        audit_log_name: str,
        db: Any = None,
    ) -> None:
        """Open archive and scan inner members with supported extensions; save findings with path like archive.zip|inner/path.txt.

        *db* (#1820): write target (a sink on the pool path); defaults to ``db_manager``.
        """
        scan_archive_at_path(
            archive_path=file_path,
            archive_display_name=file_path.name,
            target_name=target_name,
            path_display=str(file_path.parent),
            scanner=self.scanner,
            db_manager=self.db_manager if db is None else db,
            extensions=self.extensions,
            max_inner_size=self.max_inner_size,
            max_members=self.max_members,
            max_total_uncompressed=self.max_total_uncompressed,
            max_expansion_ratio=self.max_expansion_ratio,
            max_depth=self.max_depth,
            file_passwords=self.file_passwords,
            file_sample_max_chars=self.file_sample_max_chars,
            rich_media_metadata=self.scan_rich_media_metadata,
            scan_image_ocr=self.scan_image_ocr,
            ocr_max_dimension=self.ocr_max_dimension,
            ocr_lang=self.ocr_lang,
            scan_for_stego=self.scan_for_stego,
            use_content_type=self.use_content_type,
            scan_root=scan_root,
            audit_log_name=audit_log_name,
        )

    def run(self) -> None:
        """Walk target path, check permission, read sample, detect, save_finding or save_failure."""
        from utils.audit_log_display import (
            audit_log_target_label,
            format_filesystem_scan_root_for_audit_log,
        )

        target_name = self.config.get("name", "filesystem")
        audit_name = audit_log_target_label(self.config, default="filesystem")
        root = self.config.get("path", "")
        recursive = self.config.get("recursive", True)
        path = Path(root)
        if not path.exists():
            self.db_manager.save_failure(
                target_name, "unreachable", f"Path does not exist: {root}"
            )
            return
        if not path.is_dir():
            self.db_manager.save_failure(
                target_name, "error", "Path is not a directory"
            )
            return
        try:
            from utils.logger import log_connection

            log_connection(
                audit_name,
                "filesystem",
                format_filesystem_scan_root_for_audit_log(path),
            )
        except Exception:
            pass
        workers = self.intra_target_workers()
        ctx = _FileScanContext(
            target_name=target_name, audit_name=audit_name, root=path
        )
        writer = _FileCheckpointer(self.db_manager, target_name)

        def _record_folder_error(directory: Path, exc: OSError) -> None:
            reason = (
                "permission_denied" if isinstance(exc, PermissionError) else "error"
            )
            self.db_manager.save_failure(
                target_name,
                reason,
                f"{directory}: folder not read ({type(exc).__name__})",
            )

        candidates = (
            fp
            for fp in iter_scan_files(
                path, recursive=recursive, on_error=_record_folder_error
            )
            if self._is_candidate(fp) and not writer.already_done(fp)
        )
        try:
            if workers > 1:
                self._run_pool(candidates, ctx, workers, writer)
            elif not writer.batching:
                # Serial path without checkpoint support (e.g. test doubles):
                # writes go straight to db_manager, as before #1820.
                sink = _DirectSink(self.db_manager)
                for file_path in candidates:
                    self._process_file(file_path, ctx, sink)
            else:
                # Serial path (default; tier cap or scan.max_workers of 1): no pool.
                for file_path in candidates:
                    rec = _RecordingSink()
                    try:
                        self._process_file_tracked(file_path, ctx, rec)
                    except BaseException:
                        writer.partial(rec)
                        raise
                    writer.done(file_path, rec)
        finally:
            # Completed files reach SQLite with their checkpoints, also on
            # interrupt; a hard kill loses at most the unflushed batch.
            writer.flush(final=True)

    def intra_target_workers(self) -> int:
        """Pool size for this target (#1820), injected by the engine.

        The engine derives ``_intra_target_workers`` from ``scan.max_workers``
        after the licensing clamp (#551 / #856), so this connector never widens
        the tier cap. Missing or malformed values mean serial (1).
        """
        try:
            n = int(self.config.get("_intra_target_workers", 1) or 1)
        except (TypeError, ValueError):
            return 1
        return max(1, n)

    def _is_candidate(self, file_path: Path) -> bool:
        """Extension filter (pure string check, no I/O) applied on the walking thread."""
        if file_path.suffix.lower() in self.extensions:
            return True
        return self.scan_compressed and path_has_compressed_extension(
            file_path, self.compressed_extensions
        )

    def _run_pool(
        self,
        candidates: Iterator[Path],
        ctx: "_FileScanContext",
        workers: int,
        writer: "_FileCheckpointer",
    ) -> None:
        """Read and detect on *workers* threads; persist on this thread in walk order.

        Workers never touch ``db_manager``: each one fills a ``_RecordingSink``
        that this (target) thread replays in submission order. Persisted rows
        and their order are therefore identical to the serial path, and SQLite
        sees no extra concurrent writers. The in-flight window bounds memory.
        """
        window = workers * _INTRA_TARGET_WINDOW_FACTOR
        pending: deque[tuple[Future[None], _RecordingSink, Path]] = deque()
        pool = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix=INTRA_TARGET_THREAD_PREFIX
        )
        try:
            for file_path in candidates:
                sink = _RecordingSink()
                fut = pool.submit(self._process_file_tracked, file_path, ctx, sink)
                pending.append((fut, sink, file_path))
                if len(pending) >= window:
                    self._drain_oldest(pending, writer)
            while pending:
                self._drain_oldest(pending, writer)
        finally:
            # Interrupt or error: drop queued work, wait for running items, so no
            # pool thread outlives run().
            pool.shutdown(wait=True, cancel_futures=True)

    def _drain_oldest(
        self,
        pending: "deque[tuple[Future[None], _RecordingSink, Path]]",
        writer: "_FileCheckpointer",
    ) -> None:
        fut, sink, file_path = pending.popleft()
        exc = fut.exception()
        if exc is not None:
            # Writes recorded before a failure are kept, as in the serial path,
            # but the file is not checkpointed (resume re-scans it).
            writer.partial(sink)
            raise exc
        writer.done(file_path, sink)

    def _process_file_tracked(
        self, file_path: Path, ctx: "_FileScanContext", sink: "_RecordingSink"
    ) -> None:
        """``_process_file`` plus the ``(mtime_ns, size)`` checkpoint key (#1820)."""
        sink.ckey = _stat_key(file_path)
        self._process_file(file_path, ctx, sink)

    def _process_file(
        self, file_path: Path, ctx: "_FileScanContext", sink: Any
    ) -> None:
        """Read, detect and report one file through *sink* (direct or recording)."""
        target_name = ctx.target_name
        audit_name = ctx.audit_name
        path = ctx.root
        ext = file_path.suffix.lower()
        has_archive_ext = self.scan_compressed and path_has_compressed_extension(
            file_path, self.compressed_extensions
        )
        if ext not in self.extensions and not has_archive_ext:
            return
        if not os.access(file_path, os.R_OK):
            sink.save_failure(target_name, "permission_denied", str(file_path))
            return
        # When scan_compressed is enabled, open archive and scan inner members.
        # OOXML files (.docx, .xlsx, .xlsm, .pptx), ODF files (.odt, .ods, .odp)
        # and PDF files are handled by the document reader path, not the archive
        # scanner, so they can apply archive limits and password decryption
        # before text extraction.
        DOCUMENT_READER_EXTENSIONS = {
            ".docx",
            ".xlsx",
            ".xlsm",
            ".pptx",
            ".xls",
            ".pdf",
            ".odt",
            ".ods",
            ".odp",
        }
        if has_archive_ext and ext not in DOCUMENT_READER_EXTENSIONS:
            if is_supported_archive(file_path, exts=self.compressed_extensions):
                self._scan_archive_contents(
                    file_path, target_name, path, audit_name, db=sink
                )
                return
            mismatch = describe_archive_type_mismatch(
                file_path, self.compressed_extensions
            )
            if mismatch:
                sink.save_failure(
                    target_name,
                    SCAN_FAILURE_REASON_ARCHIVE_TYPE_MISMATCH,
                    f"{file_path}:{mismatch}",
                )
            return
        # 2.6: treat .sqlite/.sqlite3/.db as DBs when scan_sqlite_as_db is True
        if self.scan_sqlite_as_db and ext in self.SQLITE_EXTENSIONS:
            for finding in _scan_sqlite_file_as_db(
                file_path,
                self.scanner,
                self.sample_limit,
                on_read_barrier=lambda reason, details: sink.save_failure(
                    target_name, reason, f"{path}/{details}"
                ),
            ):
                sink.save_finding(
                    source_type="filesystem",
                    target_name=target_name,
                    path=finding["path"],
                    file_name=finding["file_name"],
                    data_type=finding["data_type"],
                    sensitivity_level=finding["sensitivity_level"],
                    pattern_detected=finding["pattern_detected"],
                    norm_tag=finding["norm_tag"],
                    ml_confidence=finding["ml_confidence"],
                )
                sink.log_finding(
                    path,
                    file_path,
                    audit_name,
                    finding["file_name"],
                    finding["sensitivity_level"],
                    finding["pattern_detected"],
                )
            return
        # Optional: when use_content_type is enabled, use shared helper for the narrow PDF-only
        # slice so renamed PDFs are treated as .pdf for extraction.
        effective_ext = choose_effective_pdf_extension(
            ext, self.use_content_type, file_path
        )
        effective_ext = choose_effective_rich_media_extension(
            effective_ext, self.use_content_type, file_path
        )
        # Collect file-identity stats before read (Phase 1 — ADR-0051).
        # Stat is best-effort; failure never aborts the scan.
        _mtime_ns: int | None = None
        _size: int | None = None
        try:
            _stat = file_path.stat()
            _mtime_ns = _stat.st_mtime_ns
            _size = _stat.st_size
        except OSError:  # noqa: BLE001
            pass  # stat() best-effort for file-identity metadata

        barrier_reasons: set[str] = set()

        def _record_read_barrier(reason: str, details: str) -> None:
            barrier_reasons.add(reason)
            sink.save_failure(target_name, reason, details)

        content = _read_text_sample(
            file_path,
            effective_ext,
            self.file_sample_max_chars,
            self.file_passwords,
            rich_media_metadata=self.scan_rich_media_metadata,
            scan_image_ocr=self.scan_image_ocr,
            ocr_max_dimension=self.ocr_max_dimension,
            ocr_lang=self.ocr_lang,
            scan_for_stego=self.scan_for_stego,
            on_read_barrier=_record_read_barrier,
            max_inner_size=self.max_inner_size,
            max_members=self.max_members,
            max_total_uncompressed=self.max_total_uncompressed,
            max_expansion_ratio=self.max_expansion_ratio,
        )
        if _is_unread_encrypted_odf(effective_ext, content, barrier_reasons):
            return
        res = self.scanner.scan_file_content(content, file_path)
        if res is None:
            return
        # Compute content fingerprint from the on-disk file bytes.
        # This breaks the taint path from password -> decrypted plaintext -> fingerprint
        # (CodeQL py/weak-sensitive-data-hashing). Streams the file in chunks for bounded memory.
        _fingerprint: str | None = None
        try:
            _fingerprint = _file_content_fingerprint_stream(file_path)
        except Exception:  # noqa: BLE001
            pass  # fingerprint is optional audit metadata
        sink.save_finding(
            source_type="filesystem",
            target_name=target_name,
            path=str(file_path.parent),
            file_name=file_path.name,
            data_type=file_path.suffix.replace(".", "").upper(),
            sensitivity_level=res["sensitivity_level"],
            pattern_detected=res["pattern_detected"],
            norm_tag=res.get("norm_tag", ""),
            ml_confidence=res.get("ml_confidence", 0),
            source_mtime_ns=_mtime_ns,
            source_size=_size,
            content_fingerprint=_fingerprint,
        )
        # Phase 2 (ADR-0051): upsert cross-session file identity index.
        _sid = getattr(self.db_manager, "_current_session_id", None)
        if _sid:
            # Non-fatal: Phase 2 state index should not break the scan.
            sink.upsert_object_state(
                target_name=target_name,
                abs_path=str(file_path),
                session_id=_sid,
                mtime_ns=_mtime_ns,
                size=_size,
                content_fingerprint=_fingerprint,
                sensitivity_level=res["sensitivity_level"],
            )
        sink.log_finding(
            path,
            file_path,
            audit_name,
            file_path.name,
            res["sensitivity_level"],
            res["pattern_detected"],
        )


# Per-file resume (#1820 epic 2): checkpoint rows written per transaction.
FILE_CHECKPOINT_BATCH = 256


# Also flush when this many seconds passed, so live finding counts lag little.
FILE_CHECKPOINT_FLUSH_SECONDS = 1.0


def _stat_key(path: Path) -> tuple[int | None, int | None]:
    try:
        st = path.stat()
    except OSError:
        return (None, None)
    return (st.st_mtime_ns, st.st_size)


class _FileCheckpointer:
    """Per-file resume and batched writes for one target (#1820 epic 2).

    With a ``LocalDBManager`` (``persist_file_batch`` / ``list_file_checkpoints``):
    each finished file's recorded writes plus its ``(abs_path, mtime_ns, size)``
    checkpoint are queued and committed together in batches, so findings and
    checkpoints of a file are durable in the same transaction. On resume
    (checkpoints already in the session) unchanged files are skipped; a file
    changed since its checkpoint is re-scanned and its old findings replaced.
    Without that support (test doubles), writes are replayed immediately and
    nothing is checkpointed.
    """

    def __init__(self, db_manager: Any, target_name: str) -> None:
        self._db = db_manager
        self._target = target_name
        self.batching = callable(
            getattr(db_manager, "persist_file_batch", None)
        ) and callable(getattr(db_manager, "list_file_checkpoints", None))
        self._done: dict[str, tuple[int | None, int | None]] = {}
        if self.batching:
            self._done = dict(db_manager.list_file_checkpoints(target_name) or {})
        self._changed: set[str] = set()
        self._items: list[tuple[list, tuple | None, bool]] = []
        self._logs: list[tuple[Any, ...]] = []
        self._last_flush = time.monotonic()

    def already_done(self, file_path: Path) -> bool:
        if not self._done:
            return False
        path = storable_text(str(file_path))  # the form the checkpoint is stored in
        key = self._done.get(path)
        if key is None:
            return False
        if _stat_key(file_path) == tuple(key):
            return True
        self._changed.add(path)
        return False

    def done(self, file_path: Path, sink: "_RecordingSink") -> None:
        if not self.batching:
            sink.replay(self._db)
            return
        ops, logs = sink.split()
        path = storable_text(str(file_path))
        mtime_ns, size = sink.ckey
        self._items.append(((ops), (path, mtime_ns, size), path in self._changed))
        self._logs.extend(logs)
        if (
            len(self._items) >= FILE_CHECKPOINT_BATCH
            or time.monotonic() - self._last_flush >= FILE_CHECKPOINT_FLUSH_SECONDS
        ):
            self.flush()

    def partial(self, sink: "_RecordingSink") -> None:
        if not self.batching:
            sink.replay(self._db)
            return
        ops, logs = sink.split()
        self._items.append((ops, None, False))
        self._logs.extend(logs)

    def flush(self, *, final: bool = False) -> None:
        if not self.batching or not self._items:
            return
        items, logs = self._items, self._logs
        self._items, self._logs = [], []
        self._db.persist_file_batch(self._target, items)
        for args in logs:
            _emit_log_finding(*args)
        self._last_flush = time.monotonic()


# In-flight work items per pool worker before the target thread drains (#1820).
_INTRA_TARGET_WINDOW_FACTOR = 4


class _FileScanContext(NamedTuple):
    target_name: str
    audit_name: str
    root: Path


def _emit_log_finding(
    root: Path,
    file_path: Path,
    audit_name: str,
    display_name: str,
    sensitivity_level: Any,
    pattern_detected: Any,
) -> None:
    """Audit log line for one finding; best-effort, as before #1820."""
    try:
        from utils.audit_log_display import (
            format_filesystem_finding_location_for_audit_log,
        )
        from utils.logger import log_finding

        log_finding(
            "filesystem",
            audit_name,
            storable_text(
                format_filesystem_finding_location_for_audit_log(
                    root, file_path, audit_name, display_name
                )
            ),
            sensitivity_level,
            pattern_detected,
        )
    except Exception:
        pass


class _DirectSink:
    """Serial path: forward writes to ``db_manager`` immediately (#1820)."""

    def __init__(self, db_manager: Any) -> None:
        self._db = db_manager

    @property
    def _current_session_id(self) -> Any:
        return getattr(self._db, "_current_session_id", None)

    def save_finding(self, *args: Any, **kwargs: Any) -> None:
        self._db.save_finding(*args, **kwargs)

    def save_failure(self, *args: Any, **kwargs: Any) -> None:
        self._db.save_failure(*args, **kwargs)

    def upsert_object_state(self, **kwargs: Any) -> None:
        try:
            self._db.upsert_object_state(**kwargs)
        except Exception:
            pass  # non-fatal: Phase 2 state index should not break the scan

    def log_finding(self, *args: Any) -> None:
        _emit_log_finding(*args)


class _RecordingSink:
    """Pool worker side: buffer writes; the target thread replays them in order."""

    def __init__(self) -> None:
        self._ops: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.ckey: tuple[int | None, int | None] = (None, None)

    def save_finding(self, *args: Any, **kwargs: Any) -> None:
        self._ops.append(("save_finding", args, kwargs))

    def save_failure(self, *args: Any, **kwargs: Any) -> None:
        self._ops.append(("save_failure", args, kwargs))

    def upsert_object_state(self, **kwargs: Any) -> None:
        self._ops.append(("upsert_object_state", (), kwargs))

    def log_finding(self, *args: Any) -> None:
        self._ops.append(("log_finding", args, {}))

    def split(self) -> tuple[list, list]:
        """(db write ops, audit-log argument tuples) in recorded order."""
        ops = [op for op in self._ops if op[0] != "log_finding"]
        logs = [op[1] for op in self._ops if op[0] == "log_finding"]
        self._ops = []
        return ops, logs

    def replay(self, db_manager: Any) -> None:
        direct = _DirectSink(db_manager)
        for name, args, kwargs in self._ops:
            getattr(direct, name)(*args, **kwargs)
        self._ops.clear()


def scan_archive_at_path(
    archive_path: Path,
    archive_display_name: str,
    target_name: str,
    path_display: str,
    *,
    scanner: Any,
    db_manager: Any,
    extensions: set[str],
    max_inner_size: int | None,
    file_passwords: dict[str, str],
    file_sample_max_chars: int,
    rich_media_metadata: bool = False,
    scan_image_ocr: bool = False,
    ocr_max_dimension: int = 2000,
    ocr_lang: str = "eng",
    scan_for_stego: bool = False,
    use_content_type: bool = False,
    scan_root: Path | None = None,
    audit_log_name: str | None = None,
    max_members: int | None = None,
    max_total_uncompressed: int | None = None,
    max_expansion_ratio: float | int | None = None,
    max_depth: int = 3,
) -> None:
    """
    Open archive at path and scan inner members; save findings with file_name like archive.zip|inner/path.txt.
    Used by FilesystemConnector and by share connectors (SMB, WebDAV, SharePoint) when scan_compressed is True.
    Inner plain-text reads use *file_sample_max_chars* (not SQL row limits).

    When *scan_root* and *audit_log_name* are set (local filesystem), audit log lines use
    ``format_filesystem_finding_location_for_audit_log`` for the third column. Share connectors
    pass only *audit_log_name* so logs stay ``archive|inner`` without a temp path.
    """
    archive_type = detect_archive_type(archive_path)
    if not archive_type:
        return
    try:
        raw_max = max_inner_size
        max_size = int(raw_max) if raw_max is not None else DEFAULT_MAX_INNER_SIZE
        max_size = max(MIN_MAX_INNER_SIZE, min(MAX_MAX_INNER_SIZE, max_size))
    except (TypeError, ValueError):
        max_size = DEFAULT_MAX_INNER_SIZE
    members_cap = _clamp_max_members(max_members)
    total_cap = _clamp_max_total_uncompressed(max_total_uncompressed)
    ratio_cap = _clamp_max_expansion_ratio(max_expansion_ratio)
    try:

        def _on_member_read_failure(reason: str, member: str, details: str) -> None:
            db_manager.save_failure(target_name, reason, details)

        # Shared cumulative counters for nested archive budget tracking
        cumulative_examined = [0]
        cumulative_total_uncompressed = [0]

        for member_name, data in iter_archive_members(
            archive_path,
            archive_type,
            max_size,
            extensions,
            file_passwords,
            on_member_read_failure=_on_member_read_failure,
            max_members=members_cap,
            max_total_uncompressed=total_cap,
            max_expansion_ratio=ratio_cap,
            max_depth=max_depth,
            _cumulative_examined=cumulative_examined,
            _cumulative_total_uncompressed=cumulative_total_uncompressed,
            _root_archive_name=archive_display_name,
        ):
            ext = Path(member_name).suffix.lower()
            # For single-file compressed archives (gz, bz2, xz), the member name
            # may have no extension (e.g., "single" from "single.gz"). Use .txt
            # as fallback so the content can be scanned as text.
            if not ext:
                ext = ".txt"
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
                    tmp.write(data)
                    tmp_path = Path(tmp.name)
                ext_use = choose_effective_pdf_extension(
                    ext, use_content_type, tmp_path
                )
                ext_use = choose_effective_rich_media_extension(
                    ext_use, use_content_type, tmp_path
                )

                barrier_reasons: set[str] = set()

                def _on_read_barrier(
                    reason: str,
                    details: str,
                    *,
                    _member: str = member_name,
                    _reasons: set[str] = barrier_reasons,
                ) -> None:
                    _reasons.add(reason)
                    db_manager.save_failure(
                        target_name,
                        reason,
                        f"{archive_display_name}|{_member}: {details}",
                    )

                content = _read_text_sample(
                    tmp_path,
                    ext_use,
                    file_sample_max_chars,
                    file_passwords,
                    rich_media_metadata=rich_media_metadata,
                    scan_image_ocr=scan_image_ocr,
                    ocr_max_dimension=ocr_max_dimension,
                    ocr_lang=ocr_lang,
                    scan_for_stego=scan_for_stego,
                    on_read_barrier=_on_read_barrier,
                    max_inner_size=max_inner_size,
                    max_members=max_members,
                    max_total_uncompressed=max_total_uncompressed,
                    max_expansion_ratio=max_expansion_ratio,
                )
                if _is_unread_encrypted_odf(ext_use, content, barrier_reasons):
                    continue
                res = scanner.scan_file_content(content, member_name)
                if res is None:
                    continue
                db_manager.save_finding(
                    source_type="filesystem",
                    target_name=target_name,
                    path=path_display,
                    file_name=f"{archive_display_name}|{member_name}",
                    data_type=ext.replace(".", "").upper() if ext else "BIN",
                    sensitivity_level=res["sensitivity_level"],
                    pattern_detected=res["pattern_detected"],
                    norm_tag=res.get("norm_tag", ""),
                    ml_confidence=res.get("ml_confidence", 0),
                )
                try:
                    from utils.audit_log_display import (
                        format_filesystem_finding_location_for_audit_log,
                    )
                    from utils.logger import log_finding

                    log_label = audit_log_name or target_name
                    if scan_root is not None and audit_log_name is not None:
                        log_loc = format_filesystem_finding_location_for_audit_log(
                            scan_root,
                            archive_path,
                            audit_log_name,
                            f"{archive_display_name}|{member_name}",
                        )
                    else:
                        log_loc = f"{archive_display_name}|{member_name}"
                    log_finding(
                        "filesystem",
                        log_label,
                        storable_text(log_loc),
                        res["sensitivity_level"],
                        res["pattern_detected"],
                    )
                except Exception:
                    pass
            finally:
                if tmp_path and tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
    except ArchiveUnsupportedError as e:
        db_manager.save_failure(
            target_name,
            "archive_unsupported",
            f"{archive_display_name}: {e}",
        )


register("filesystem", FilesystemConnector, ["name", "type", "path"])
