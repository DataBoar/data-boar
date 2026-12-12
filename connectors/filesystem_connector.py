"""
Filesystem connector: recursive walk, permission check before read, extensions filter,
extract text (pypdf, docx, openpyxl, etc.), run detector, save filesystem_findings only.
On permission error: save_failure with reason permission_denied.
Scans all compatible/supported file types by extension; unknown types get path/name-only analysis.
"""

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
    default_compressed_extensions,
    describe_archive_type_mismatch,
    detect_archive_type,
    iter_archive_members,
    is_supported_archive,
    normalize_compressed_extensions,
    path_has_compressed_extension,
)


def _read_password_protected_office(
    path: Path,
    ext: str,
    password: str | None,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None,
) -> str | None:
    """
    Read password-protected Office files (DOCX, PPTX, XLSX, XLS) using msoffcrypto.
    Returns extracted text if successful, None if file is not encrypted or password is wrong/missing.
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
    out_bio.seek(0)

    # Re-open the decrypted content with the appropriate library
    try:
        if ext == ".docx":
            from docx import Document

            doc = Document(BytesIO(out_bio.getvalue()))
            text = " ".join(p.text for p in doc.paragraphs[:50])
            return text[:max_chars] if max_chars else text
        elif ext == ".pptx":
            from pptx import Presentation

            prs = Presentation(BytesIO(out_bio.getvalue()))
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

            df = pd.read_excel(BytesIO(out_bio.getvalue()), nrows=20, header=None)
            text = " ".join(df.astype(str).stack().tolist())
            return text[:max_chars] if max_chars else text
    except Exception:
        return None

    return None


def _is_odf_encrypted(path: Path) -> bool:
    """
    Check if an ODF file is encrypted by examining its manifest.

    ODF encrypted files carry a META-INF/manifest.xml with entries
    containing manifest:encryption-data.
    """
    import zipfile
    from defusedxml import ElementTree as ET
    from defusedxml import DefusedXmlException
    from xml.etree.ElementTree import ParseError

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
    except (DefusedXmlException, ParseError, zipfile.BadZipFile, OSError):
        # If we can't read the manifest, assume not encrypted
        return False


# Upper bound for one decrypted + inflated ODF member kept in memory (#2459).
ODF_MAX_INFLATED_MEMBER = 50_000_000


_ODF_MANIFEST_NS = "{urn:oasis:names:tc:opendocument:xmlns:manifest:1.0}"
_ODF_TEXT_NS = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
# Closed lists (ODF 1.2 part 3, packages encryption). Anything else is "unsupported".
_ODF_ALG_AES256_CBC = "http://www.w3.org/2001/04/xmlenc#aes256-cbc"
_ODF_ALG_BLOWFISH_CFB = "Blowfish CFB"
_ODF_START_KEY_SHA1 = (
    "SHA1",
    "http://www.w3.org/2000/09/xmldsig#sha1",
)
_ODF_START_KEY_SHA256 = (
    "SHA256",
    "http://www.w3.org/2000/09/xmldsig#sha256",
    "http://www.w3.org/2001/04/xmlenc#sha256",
)
_ODF_CHECKSUM_SHA1_1K = "SHA1/1K"
_ODF_CHECKSUM_SHA256_1K = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0#sha256-1k"
# META-INF/manifest.xml is small metadata; a huge one is refused before parsing.
_ODF_MAX_MANIFEST_SIZE = 10_000_000
# PBKDF2 iteration ceiling: a hostile manifest must not buy minutes of CPU per file.
_ODF_MAX_PBKDF2_ITERATIONS = 1_000_000


class _OdfUnsupported(Exception):
    """The manifest declares an ODF encryption the scanner does not implement."""


class _OdfCipherParams(NamedTuple):
    algorithm: str
    iv: bytes
    start_key_sha256: bool
    salt: bytes
    iterations: int
    key_size: int
    checksum_type: str | None
    checksum: bytes | None


def _odf_b64(value: str | None, what: str, sizes: tuple[int, ...] | None) -> bytes:
    import base64
    import binascii

    if not value:
        raise _OdfUnsupported(f"missing {what}")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _OdfUnsupported(f"invalid {what}") from exc
    if sizes is not None and len(raw) not in sizes:
        raise _OdfUnsupported(f"invalid {what} length {len(raw)}")
    if not 1 <= len(raw) <= 64:
        raise _OdfUnsupported(f"invalid {what} length {len(raw)}")
    return raw


def _odf_int(value: str | None, what: str, default: int | None) -> int:
    if value is None:
        if default is None:
            raise _OdfUnsupported(f"missing {what}")
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise _OdfUnsupported(f"invalid {what}") from exc


def _odf_cipher_params(enc_data: Any) -> _OdfCipherParams:
    """Validate one manifest:encryption-data against the closed lists."""
    m = _ODF_MANIFEST_NS
    alg = enc_data.find(f"{m}algorithm")
    kdf = enc_data.find(f"{m}key-derivation")
    start = enc_data.find(f"{m}start-key-generation")
    if alg is None or kdf is None:
        raise _OdfUnsupported("incomplete encryption-data")
    algorithm = alg.get(f"{m}algorithm-name")
    if algorithm == _ODF_ALG_AES256_CBC:
        iv_sizes, key_sizes, default_key = (16,), (32,), None
    elif algorithm == _ODF_ALG_BLOWFISH_CFB:
        iv_sizes, key_sizes, default_key = (8,), (16,), 16
    else:
        raise _OdfUnsupported(f"algorithm {algorithm!r}")
    iv = _odf_b64(
        alg.get(f"{m}initialisation-vector"), "initialisation-vector", iv_sizes
    )
    start_name = (
        _ODF_START_KEY_SHA1[0]
        if start is None
        else start.get(f"{m}start-key-generation-name")
    )
    if start_name in _ODF_START_KEY_SHA256:
        start_key_sha256 = True
    elif start_name in _ODF_START_KEY_SHA1:
        start_key_sha256 = False
    else:
        raise _OdfUnsupported(f"start-key-generation {start_name!r}")
    if kdf.get(f"{m}key-derivation-name") != "PBKDF2":
        raise _OdfUnsupported(f"key-derivation {kdf.get(f'{m}key-derivation-name')!r}")
    iterations = _odf_int(kdf.get(f"{m}iteration-count"), "iteration-count", None)
    if not 1 <= iterations <= _ODF_MAX_PBKDF2_ITERATIONS:
        raise _OdfUnsupported(f"iteration-count {iterations}")
    key_size = _odf_int(kdf.get(f"{m}key-size"), "key-size", default_key)
    if key_size not in key_sizes:
        raise _OdfUnsupported(f"key-size {key_size}")
    salt = _odf_b64(kdf.get(f"{m}salt"), "salt", None)
    checksum_type = enc_data.get(f"{m}checksum-type")
    checksum: bytes | None = None
    if checksum_type is not None:
        if checksum_type == _ODF_CHECKSUM_SHA1_1K:
            checksum = _odf_b64(enc_data.get(f"{m}checksum"), "checksum", (20,))
        elif checksum_type == _ODF_CHECKSUM_SHA256_1K:
            checksum = _odf_b64(enc_data.get(f"{m}checksum"), "checksum", (32,))
        else:
            raise _OdfUnsupported(f"checksum-type {checksum_type!r}")
    return _OdfCipherParams(
        algorithm,
        iv,
        start_key_sha256,
        salt,
        iterations,
        key_size,
        checksum_type,
        checksum,
    )


def _odf_decrypt(params: _OdfCipherParams, password: str, data: bytes) -> bytes:
    """Return the still-deflated plaintext; raise ValueError on checksum mismatch."""
    import hashlib
    import hmac

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers import Cipher
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    pw = password.encode("utf-8")
    start_key = (
        hashlib.sha256(pw).digest()
        if params.start_key_sha256
        else hashlib.sha1(pw).digest()
    )
    key = PBKDF2HMAC(
        hashes.SHA1(), params.key_size, params.salt, params.iterations
    ).derive(start_key)
    if params.algorithm == _ODF_ALG_AES256_CBC:
        from cryptography.hazmat.primitives.ciphers import algorithms, modes

        if len(data) % 16:
            raise ValueError("ciphertext is not a whole number of AES blocks")
        cipher = Cipher(algorithms.AES(key), modes.CBC(params.iv))
    else:
        from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
        from cryptography.hazmat.decrepit.ciphers.modes import CFB

        cipher = Cipher(Blowfish(key), CFB(params.iv))
    decryptor = cipher.decryptor()
    plain = decryptor.update(data) + decryptor.finalize()
    if params.checksum is not None:
        digest = (
            hashlib.sha1(plain[:1024]).digest()
            if params.checksum_type == _ODF_CHECKSUM_SHA1_1K
            else hashlib.sha256(plain[:1024]).digest()
        )
        if not hmac.compare_digest(digest, params.checksum):
            raise ValueError("checksum mismatch")
    return plain


def _odf_inflate_bounded(data: bytes, limit: int) -> bytes:
    """Inflate raw deflate *data* in memory; raise ValueError past *limit* bytes (#2459).

    Stops at the end of the deflate stream, so cipher padding after it is ignored.
    Raises zlib.error when the stream is corrupt or truncated.
    """
    import zlib

    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    out = inflater.decompress(data, limit + 1)
    if len(out) > limit or inflater.unconsumed_tail:
        raise ValueError(f"inflated member exceeds {limit} bytes")
    if not inflater.eof:
        raise zlib.error("truncated deflate stream")
    return out


def _odf_extract_text(xml_bytes: bytes) -> str:
    """Text of every text:p / text:h, parsed with defusedxml (DTD/entities refused)."""
    from defusedxml import ElementTree as DET

    root = DET.fromstring(
        xml_bytes, forbid_dtd=True, forbid_entities=True, forbid_external=True
    )
    wanted = (f"{_ODF_TEXT_NS}p", f"{_ODF_TEXT_NS}h")
    return " ".join("".join(el.itertext()) for el in root.iter() if el.tag in wanted)


def _read_password_protected_odf(
    path: Path,
    password: str | None,
    max_chars: int,
    on_read_barrier: Callable[[str, str], None] | None,
) -> str | None:
    """Decrypt a password-protected ODF (.odt/.ods/.odp) in memory (#2459).

    Returns None when the file is not encrypted (caller uses the plain reader),
    the extracted text on success, or "" after reporting a scan failure.
    The decrypted bytes live only in memory; nothing is written to disk.
    Failure order: unsupported encryption (``decrypt_error``, a password would not
    help), then missing password, then wrong password.
    """
    import zlib
    from xml.etree.ElementTree import ParseError

    from defusedxml import DefusedXmlException
    from defusedxml import ElementTree as DET

    def fail(reason: str, why: str) -> str:
        if on_read_barrier is not None:
            on_read_barrier(reason, f"{path}: ODF password-protected: {why}")
        return ""

    m = _ODF_MANIFEST_NS
    try:
        z = zipfile.ZipFile(path, "r")
    except Exception as exc:
        # Truncated or damaged package: encryption cannot be ruled out (fail-closed).
        return fail("decrypt_error", f"unreadable ODF package ({type(exc).__name__})")
    with z:
        if "META-INF/manifest.xml" not in z.namelist():
            # ODF encryption is only declared in the manifest.
            return None
        # From here on, "not encrypted" is only returned after the manifest was
        # read and parsed and lists no encrypted entry (fail-closed, #2459).
        try:
            if z.getinfo("META-INF/manifest.xml").file_size > _ODF_MAX_MANIFEST_SIZE:
                return fail("decrypt_error", "manifest exceeds the size limit")
            manifest_xml = z.read("META-INF/manifest.xml")
            root = DET.fromstring(
                manifest_xml,
                forbid_dtd=True,
                forbid_entities=True,
                forbid_external=True,
            )
        except Exception as exc:
            return fail("decrypt_error", f"unreadable manifest ({type(exc).__name__})")
        encrypted = {
            fe.get(f"{m}full-path"): fe.find(f"{m}encryption-data")
            for fe in root.iter(f"{m}file-entry")
            if fe.find(f"{m}encryption-data") is not None
        }
        if not encrypted:
            return None
        enc_content = encrypted.get("content.xml")
        if enc_content is None:
            return fail(
                "decrypt_error",
                "unsupported encryption layout (content.xml not encrypted "
                "per entry, e.g. ODF 1.4 encrypted-package)",
            )
        try:
            params = _odf_cipher_params(enc_content)
        except _OdfUnsupported as exc:
            return fail("decrypt_error", f"unsupported encryption: {exc}")
        if not password:
            return fail(SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD, "no password")
        try:
            info = z.getinfo("content.xml")
            if info.file_size > ODF_MAX_INFLATED_MEMBER:
                return fail("decrypt_error", "content.xml exceeds the size limit")
            data = z.read("content.xml")
        except Exception as exc:
            return fail(
                "decrypt_error",
                f"unreadable encrypted content.xml ({type(exc).__name__})",
            )

    try:
        plain = _odf_decrypt(params, password, data)
    except ValueError:
        return fail(SCAN_FAILURE_REASON_WRONG_PASSWORD, "wrong password")
    try:
        xml_bytes = _odf_inflate_bounded(plain, ODF_MAX_INFLATED_MEMBER)
    except ValueError:
        return fail("decrypt_error", "inflated content.xml exceeds the size limit")
    except zlib.error:
        if params.checksum is None:
            return fail(SCAN_FAILURE_REASON_WRONG_PASSWORD, "wrong password")
        return fail("decrypt_error", "corrupt compressed content")
    try:
        text = _odf_extract_text(xml_bytes)
    except (DefusedXmlException, ParseError):
        return fail("decrypt_error", "decrypted content.xml is not valid XML")
    return text[:max_chars] if max_chars else text


# Default cap for total uncompressed bytes per member when scanning inside archives.
DEFAULT_MAX_INNER_SIZE = 10_000_000
# Clamp range for max_inner_size (config may be validated in loader; this is defense-in-depth).
MIN_MAX_INNER_SIZE = 1_000_000  # 1 MB
MAX_MAX_INNER_SIZE = 500_000_000  # 500 MB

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
    root: Path, *, recursive: bool, dedup: InodeDedup | None = None
) -> Iterator[Path]:
    """
    Yield files under *root* for filesystem scans.

    - Does not follow directory symlinks (avoids circular walk loops).
    - Skips duplicate regular files reachable via multiple hard links / symlink aliases.
    - File symlinks: yield the symlink path when the *target* inode is new and the
      resolved target stays under *root* (#1579).
    - *dedup* (#1820): optional shared claim set so several concurrent walkers
      visit each directory and file inode exactly once.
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

    def _walk_dir(directory: Path) -> Iterator[Path]:
        dkey = _dir_inode_key(directory)
        if dkey is None:
            return
        if not seen.claim_dir(dkey):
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
        except OSError:
            return

    if recursive:
        yield from _walk_dir(root)
    else:
        try:
            with os.scandir(root) as it:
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
                    except OSError:
                        continue
        except OSError:
            return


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
            return finalize(
                " ".join(p.extract_text() or "" for p in reader.pages[:5])[:max_chars]
            )
        if ext == ".docx":
            # Try password-protected Office file first
            result = _read_password_protected_office(
                path, ext, pw.get(ext) or pw.get("default"), max_chars, on_read_barrier
            )
            if result is not None:
                return finalize(result)
            # Fallback to plain docx
            from docx import Document

            doc = Document(str(path))
            return finalize(" ".join(p.text for p in doc.paragraphs[:50])[:max_chars])
        if ext == ".doc":
            # Extension ".doc" may be OOXML (ZIP) readable like .docx, or legacy Word 97-2003 (OLE binary).
            # Optional mammoth handles OOXML; OLE binary typically fails at zip open — path/name still analyzed.
            try:
                import mammoth
            except ImportError:
                return finalize("")
            try:
                with path.open("rb") as fh:
                    result = mammoth.extract_raw_text(fh)
                raw = result.value or ""
            except Exception:
                return finalize("")
            return finalize(raw)
        if ext in (".odt", ".ods", ".odp"):
            result = _read_password_protected_odf(
                path, pw.get(ext) or pw.get("default"), max_chars, on_read_barrier
            )
            if result is not None:
                return finalize(result)
            try:
                from odf.opendocument import load
                from odf import text as odf_text, teletype

                doc = load(path)
                parts = [
                    teletype.extractText(el) for el in doc.getElementsByType(odf_text.P)
                ]
                return finalize(" ".join(parts)[:max_chars])
            except Exception as exc:
                # Not encrypted (checked above) but unreadable: never a clean sample.
                if on_read_barrier is not None:
                    on_read_barrier(
                        "decrypt_error",
                        f"{path}: unreadable ODF content ({type(exc).__name__})",
                    )
                return finalize("")
        if ext in (".xlsx", ".xls", ".xlsm"):
            # Try password-protected Office file first
            result = _read_password_protected_office(
                path, ext, pw.get(ext) or pw.get("default"), max_chars, on_read_barrier
            )
            if result is not None:
                return finalize(result)
            # Fallback to plain xlsx
            import pandas as pd

            df = pd.read_excel(path, nrows=20, header=None)
            return finalize(" ".join(df.astype(str).stack().tolist())[:max_chars])
        if ext == ".xlsb":
            try:
                import pandas as pd

                df = pd.read_excel(path, engine="pyxlsb", nrows=20, header=None)
                return finalize(" ".join(df.astype(str).stack().tolist())[:max_chars])
            except Exception:
                return finalize("")
        if ext == ".pptx":
            # Try password-protected Office file first
            result = _read_password_protected_office(
                path, ext, pw.get(ext) or pw.get("default"), max_chars, on_read_barrier
            )
            if result is not None:
                return finalize(result)
            # Fallback to ZIP-based password (legacy)
            try:
                with zipfile.ZipFile(path, "r") as z:
                    password = pw.get(ext) or pw.get("default")
                    if password:
                        z.setpassword(
                            password.encode("utf-8")
                            if isinstance(password, str)
                            else password
                        )
                    parts = []
                    for name in z.namelist():
                        if name.startswith("ppt/slides/slide") and name.endswith(
                            ".xml"
                        ):
                            data = z.read(name).decode("utf-8", errors="replace")
                            import re

                            parts.append(re.sub(r"<[^>]+>", " ", data))
                    return finalize(" ".join(parts)[:max_chars])
            except Exception:
                return finalize("")
        if ext == ".msg":
            try:
                import extract_msg

                msg = extract_msg.Message(path)
                body = (msg.body or "") + " " + (msg.subject or "")
                for att in (msg.attachments or [])[:3]:
                    body += " " + (getattr(att, "longFilename", "") or "")
                msg.close()
                return finalize(body[:max_chars])
            except Exception:
                return finalize("")
        if ext in (".eml", ".mht", ".mhtml"):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return finalize(f.read(max_chars))
        if ext == ".epub":
            from connectors.data_soup_formats import sample_epub_text

            return finalize(sample_epub_text(path, max_chars))
        from core.licensing.augmented_scan import (
            DATA_SOUP_EXTRA_EXTENSIONS,
            data_soup_formats_allowed,
        )

        if ext in DATA_SOUP_EXTRA_EXTENSIONS and not data_soup_formats_allowed():
            return finalize("")
        if ext == ".parquet":
            from connectors.data_soup_formats import sample_parquet_text

            return finalize(sample_parquet_text(path, max_chars))
        if ext == ".feather":
            from connectors.data_soup_formats import sample_feather_text

            return finalize(sample_feather_text(path, max_chars))
        if ext == ".orc":
            from connectors.data_soup_formats import sample_orc_text

            return finalize(sample_orc_text(path, max_chars))
        if ext == ".avro":
            from connectors.data_soup_formats import sample_avro_text

            return finalize(sample_avro_text(path, max_chars))
        if ext == ".dbf":
            from connectors.data_soup_formats import sample_dbf_text

            return finalize(sample_dbf_text(path, max_chars))
        # .sqlite, .db, .accdb, .mdb: path/name only for text; SQLite files scanned as DB in run() when scan_sqlite_as_db
        return finalize("")
    except Exception:
        return finalize("")


def _scan_sqlite_file_as_db(
    file_path: Path,
    scanner: Any,
    sample_limit: int = 5,
) -> list[dict[str, Any]]:
    """
    Open a .sqlite/.sqlite3/.db file with SQLAlchemy, discover tables/columns, sample and detect.
    Returns list of findings (dicts for save_finding source_type=filesystem); file_name encodes table.column.
    No raw content stored.
    """
    from sqlalchemy import create_engine, inspect
    from sqlalchemy.engine import URL

    from connectors.sql_sampling import SamplingManager, resolve_sql_sample_limit
    from connectors.sample_value_dedup import (
        join_distinct_sample,
        resolve_fetch_row_budget,
    )

    findings = []
    try:
        engine = create_engine(
            URL.create("sqlite", database=str(file_path.resolve())),
            pool_pre_ping=True,
        )
    except Exception:
        return []
    try:
        inspector = inspect(engine)
        eff_limit = resolve_sql_sample_limit(sample_limit)
        fetch_budget = resolve_fetch_row_budget(eff_limit)
        sqlite_logged: set[str] = set()
        with engine.connect() as conn:
            for table in inspector.get_table_names():
                try:
                    columns = inspector.get_columns(table)
                except Exception:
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
                    except Exception:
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
    except Exception:
        pass
    finally:
        engine.dispose()
    return findings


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
        candidates = (
            fp
            for fp in iter_scan_files(path, recursive=recursive)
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
        if has_archive_ext:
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
                file_path, self.scanner, self.sample_limit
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

        def _record_read_barrier(reason: str, details: str) -> None:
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
        )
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
        key = self._done.get(str(file_path))
        if key is None:
            return False
        if _stat_key(file_path) == tuple(key):
            return True
        self._changed.add(str(file_path))
        return False

    def done(self, file_path: Path, sink: "_RecordingSink") -> None:
        if not self.batching:
            sink.replay(self._db)
            return
        ops, logs = sink.split()
        path = str(file_path)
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
            format_filesystem_finding_location_for_audit_log(
                root, file_path, audit_name, display_name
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
        ):
            ext = Path(member_name).suffix.lower()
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

                def _on_read_barrier(
                    reason: str, details: str, *, _member: str = member_name
                ) -> None:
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
                )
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
                        log_loc,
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
