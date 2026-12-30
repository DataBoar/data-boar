"""
Helpers for detecting and classifying compressed files (archives).

Detection by extension + magic bytes; optional iteration over members for scanning
inner content (Phase 4). Used by filesystem/share connectors when scan_compressed
is enabled.
"""

from __future__ import annotations

import contextlib
import lzma
import math
import struct
import tempfile
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Iterable, Iterator

import tarfile

from core.validation import clean_error

# scan_failures reasons for unreadable archive members (#828; shared taxonomy with SQL sampling_error).
SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD = "encrypted_no_password"
SCAN_FAILURE_REASON_WRONG_PASSWORD = "wrong_password"
SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR = "archive_read_error"
SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED = "archive_budget_exceeded"
SCAN_FAILURE_REASON_ARCHIVE_TYPE_MISMATCH = "archive_type_mismatch"

MemberReadFailureCallback = Callable[[str, str, str], None]


# Tier 1 – stdlib-backed formats (see PLAN_COMPRESSED_FILES.md)
_TIER1_EXTENSIONS: set[str] = {
    ".zip",
    ".tar",
    ".gz",
    ".tgz",
    ".bz2",
    ".tbz2",
    ".xz",
    ".txz",
    ".tar.gz",
    ".tar.bz2",
    ".tar.xz",
}

# Tier 2 – 7z (optional py7zr dependency for actual extraction)
_TIER2_EXTENSIONS: set[str] = {
    ".7z",
}

# Extensions for document formats that have dedicated readers and should NOT be
# recursively scanned as archives when found nested inside other archives.
# These are yielded as opaque files so the document reader can process them.
_DOCUMENT_READER_EXTENSIONS: set[str] = {
    # OOXML formats
    ".docx",
    ".xlsx",
    ".xlsm",
    ".pptx",
    ".xls",
    ".ppt",
    ".doc",
    # ODF formats
    ".odt",
    ".ods",
    ".odp",
    ".odg",
    ".odf",
    ".odb",
    ".odm",
    # PDF (handled by PDF reader with stream limits)
    ".pdf",
}


def default_compressed_extensions() -> set[str]:
    """Return the default set of extensions treated as candidate archives."""

    return set(_TIER1_EXTENSIONS | _TIER2_EXTENSIONS)


def normalize_compressed_extensions(exts: Iterable[str] | None) -> set[str]:
    """
    Normalise a list of extensions into a set of lowercase suffixes with leading dot.

    If exts is falsy, return the default Tier 1 + Tier 2 set.
    """

    if not exts:
        return default_compressed_extensions()
    norm: set[str] = set()
    for e in exts:
        if not e:
            continue
        s = str(e).strip().lower().lstrip("*")
        if not s:
            continue
        if not s.startswith("."):
            s = f".{s}"
        norm.add(s)
    return norm


def read_magic(path: Path, n: int = 8) -> bytes:
    """Read the first n bytes of a file (best-effort; returns b'' on error)."""

    try:
        with path.open("rb") as f:
            return f.read(n)
    except OSError:
        return b""


def _has_prefix(data: bytes, prefix: bytes) -> bool:
    return bool(data) and data.startswith(prefix)


def is_zip_magic(data: bytes) -> bool:
    """ZIP: PK\\x03\\x04 (files) or PK\\x05\\x06 (empty) or PK\\x07\\x08 (spanned)."""

    return (
        data.startswith(b"PK\x03\x04")
        or data.startswith(b"PK\x05\x06")
        or data.startswith(b"PK\x07\x08")
    )


def is_gzip_magic(data: bytes) -> bool:
    """Gzip: 0x1f 0x8b."""

    return _has_prefix(data, b"\x1f\x8b")


def is_bzip2_magic(data: bytes) -> bool:
    """Bzip2: ASCII 'BZh'."""

    return _has_prefix(data, b"BZh")


def is_xz_magic(data: bytes) -> bool:
    """XZ: FD 37 7A 58 5A 00."""

    return _has_prefix(data, b"\xfd7zXZ\x00")


def is_7z_magic(data: bytes) -> bool:
    """7z: 37 7A BC AF 27 1C."""

    return _has_prefix(data, b"7z\xbc\xaf'\x1c")


def detect_archive_type(path: Path) -> str | None:
    """
    Best-effort archive type detection using extension + magic bytes.

    Returns one of: "zip", "tar", "tar.gz", "tar.bz2", "tar.xz", "gz", "bz2", "xz", "7z", or None.
    """

    suffixes = [s.lower() for s in path.suffixes]
    magic = read_magic(path, 8)

    # Multi-suffix tar.* first
    if suffixes[-2:] == [".tar", ".gz"] and is_gzip_magic(magic):
        return "tar.gz"
    if suffixes[-2:] == [".tar", ".bz2"] and is_bzip2_magic(magic):
        return "tar.bz2"
    if suffixes[-2:] == [".tar", ".xz"] and is_xz_magic(magic):
        return "tar.xz"

    # Single-suffix cases
    if suffixes and suffixes[-1] in {".tgz"} and is_gzip_magic(magic):
        return "tar.gz"
    if suffixes and suffixes[-1] in {".tbz2"} and is_bzip2_magic(magic):
        return "tar.bz2"
    if suffixes and suffixes[-1] in {".txz"} and is_xz_magic(magic):
        return "tar.xz"

    ext = suffixes[-1] if suffixes else ""
    if ext == ".zip" and is_zip_magic(magic):
        return "zip"
    if ext == ".gz" and is_gzip_magic(magic):
        return "gz"
    if ext == ".bz2" and is_bzip2_magic(magic):
        return "bz2"
    if ext == ".xz" and is_xz_magic(magic):
        return "xz"
    if ext == ".tar":
        # tarfile can validate headers later; here we only check extension.
        return "tar"
    if ext == ".7z" and is_7z_magic(magic):
        return "7z"

    return None


def detect_archive_type_from_data(data: bytes) -> str | None:
    """
    Detect archive type from raw bytes (magic bytes only).

    Returns one of: "zip", "tar", "tar.gz", "tar.bz2", "tar.xz", "gz", "bz2", "xz", "7z", or None.
    """
    if len(data) < 8:
        return None
    magic = data[:8]

    if is_zip_magic(magic):
        return "zip"
    if is_gzip_magic(magic):
        return "gz"
    if is_bzip2_magic(magic):
        return "bz2"
    if is_xz_magic(magic):
        return "xz"
    if is_7z_magic(magic):
        return "7z"
    # tar has no reliable magic bytes; would need tarfile to validate
    return None


_NESTED_TAR_COMPOUND: dict[str, tuple[str, Callable[[bytes], bool]]] = {
    ".tar.gz": ("tar.gz", is_gzip_magic),
    ".tgz": ("tar.gz", is_gzip_magic),
    ".tar.bz2": ("tar.bz2", is_bzip2_magic),
    ".tbz2": ("tar.bz2", is_bzip2_magic),
    ".tar.xz": ("tar.xz", is_xz_magic),
    ".txz": ("tar.xz", is_xz_magic),
}


def classify_nested_member(name: str, data: bytes) -> str | None:
    """Archive type of a member found inside another archive.

    Same type names as :func:`detect_archive_type`. Magic bytes decide the base
    type; a tar-family filename suffix (``.tar.gz``, ``.tgz``, …) upgrades a
    single-stream ``gz``/``bz2``/``xz`` to the matching ``tar.*`` (checked before
    falling back to the single stream), and ``.tar`` names a plain tar, which has
    no magic bytes at offset 0. Used for zip, tar and 7z members alike.
    """
    magic_type = detect_archive_type_from_data(data)
    suffixes = [s.lower() for s in Path(name).suffixes]
    candidates = []
    if len(suffixes) >= 2:
        candidates.append("".join(suffixes[-2:]))
    if suffixes:
        candidates.append(suffixes[-1])
    if magic_type in ("gz", "bz2", "xz"):
        for suffix in candidates:
            hit = _NESTED_TAR_COMPOUND.get(suffix)
            if hit is not None and hit[1](data[:8]):
                return hit[0]
    if magic_type is None and suffixes and suffixes[-1] == ".tar":
        return "tar"
    return magic_type


# Bounded ZIP member reads (#2288): zipfile.read() inflates a member in one call
# and only then truncates to the declared file_size, so a member that lies about
# its size can allocate hundreds of MiB. These helpers inflate in small chunks
# straight from the compressed bytes and count what really comes out.
_ZIP_CHUNK = 64 * 1024
_ZIP_COMPRESSED_CHUNK = 64 * 1024


class ZipMemberBudgetExceeded(Exception):
    """A ZIP member inflated past its declared size or the read budget."""


# ZIP method 93 (Zstandard). Defined on Python 3.14+; keep the numeric id so we
# can still refuse / decode method 93 when the constant is absent.
ZIP_ZSTANDARD = getattr(zipfile, "ZIP_ZSTANDARD", 93)

# Document readers re-inflate with the declared LZMA dict_size; refuse members
# whose props claim more than max(per-part limit, this floor) (#2569 / #16).
ZIP_LZMA_DICT_CEILING_FLOOR = 64 * 1024 * 1024


def zip_lzma_dict_ceiling(per_part_limit: int) -> int:
    """Ceiling for ZIP-LZMA dict_size in document / EPUB readers."""
    return max(int(per_part_limit), ZIP_LZMA_DICT_CEILING_FLOOR)


def _zstd_decompressor():
    """Return a ``compression.zstd.ZstdDecompressor`` or None when unavailable."""
    import importlib

    try:
        mod = importlib.import_module("compression.zstd")
    except ImportError:
        return None
    return mod.ZstdDecompressor()


def zip_compression_method_supported(compress_type: int) -> bool:
    """True when ``iter_zip_member_chunks`` can decode *compress_type*."""
    if compress_type in (
        zipfile.ZIP_STORED,
        zipfile.ZIP_DEFLATED,
        zipfile.ZIP_BZIP2,
        zipfile.ZIP_LZMA,
    ):
        return True
    if compress_type == ZIP_ZSTANDARD:
        return _zstd_decompressor() is not None
    return False


def iter_zip_member_chunks(
    z: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    pwd: bytes | None = None,
    *,
    budget_cap: int | None = None,
    max_dict_size: int | None = None,
) -> Iterator[bytes]:
    """Yield the inflated bytes of one ZIP member in chunks of at most 64 KiB.

    Reads the compressed bytes from the local header on, decrypts traditional
    PKWARE (ZipCrypto) members with *pwd*, and never trusts ``file_size``.
    Supports stored, deflate, bzip2, LZMA, and (when ``compression.zstd`` is
    present) Zstandard members.

    *budget_cap* clamps ZIP-LZMA ``dict_size`` to
    ``min(dict_size, max(budget_cap + 64 KiB, 4096))``. *max_dict_size* refuses
    a declared dict above the ceiling (document readers) before allocating.
    """
    import bz2

    # Same refusal order and exception types as zipfile.ZipFile.open, so the
    # existing failure classification (#828) does not change.
    if info.flag_bits & 0x40:
        raise NotImplementedError("strong encryption (flag bit 6)")
    if info.flag_bits & 0x1 and not pwd:
        raise ZipMemberPasswordRequired(
            f"File {info.filename!r} is encrypted, password required for extraction"
        )
    if not zip_compression_method_supported(info.compress_type):
        raise NotImplementedError("That compression method is not supported")
    fp = z.fp
    if fp is None:
        raise zipfile.BadZipFile("archive is closed")
    fp.seek(info.header_offset)
    head = fp.read(30)
    if len(head) < 30 or head[:4] != b"PK\x03\x04":
        raise zipfile.BadZipFile("bad local file header")
    name_len, extra_len = struct.unpack_from("<HH", head, 26)
    fp.seek(info.header_offset + 30 + name_len + extra_len)
    remaining = int(info.compress_size or 0)

    decrypter = None
    if info.flag_bits & 0x1 and pwd:
        decrypter = getattr(zipfile, "_ZipDecrypter")(pwd)
        header = fp.read(12)
        remaining -= 12
        if len(header) < 12:
            raise zipfile.BadZipFile("truncated encryption header")
        plain_header = decrypter(header)
        if info.flag_bits & 0x8:
            check_byte = (getattr(info, "_raw_time", 0) >> 8) & 0xFF
        else:
            check_byte = (info.CRC >> 24) & 0xFF
        if plain_header[11] != check_byte:
            raise ZipMemberWrongPassword(f"Bad password for file {info.filename!r}")

    def compressed_chunks() -> Iterator[bytes]:
        nonlocal remaining
        while remaining > 0:
            raw = fp.read(min(_ZIP_COMPRESSED_CHUNK, remaining))
            if not raw:
                return
            remaining -= len(raw)
            yield decrypter(raw) if decrypter is not None else raw

    if info.compress_type == zipfile.ZIP_STORED:
        for raw in compressed_chunks():
            for i in range(0, len(raw), _ZIP_CHUNK):
                yield raw[i : i + _ZIP_CHUNK]
        return

    if info.compress_type == zipfile.ZIP_DEFLATED:
        dec = zlib.decompressobj(-zlib.MAX_WBITS)
        for raw in compressed_chunks():
            data = raw
            while data:
                out = dec.decompress(data, _ZIP_CHUNK)
                data = dec.unconsumed_tail
                if out:
                    yield out
                if dec.eof:
                    return
        tail = dec.flush(_ZIP_CHUNK)
        if tail:
            yield tail
        return

    if info.compress_type == zipfile.ZIP_BZIP2:
        bdec = bz2.BZ2Decompressor()
        for raw in compressed_chunks():
            data = raw
            while True:
                out = bdec.decompress(data, max_length=_ZIP_CHUNK)
                data = b""
                if out:
                    yield out
                if bdec.eof:
                    return
                if bdec.needs_input:
                    break
        return

    if info.compress_type == zipfile.ZIP_LZMA:
        # ZIP-LZMA stores raw LZMA1 properties in a 4-byte header; same decoder
        # as zipfile.LZMADecompressor, but with max_length from the first byte.
        ldec = None
        pending = b""
        for raw in compressed_chunks():
            pending += raw
            if ldec is None:
                if len(pending) < 4:
                    continue
                psize = struct.unpack_from("<H", pending, 2)[0]
                if psize < 5:
                    raise zipfile.BadZipFile(
                        f"invalid LZMA properties size {psize} for {info.filename!r}"
                    )
                if len(pending) < 4 + psize:
                    continue
                props = pending[4 : 4 + psize]
                pending = pending[4 + psize :]
                prop = props[0]
                dict_size = struct.unpack_from("<I", props, 1)[0]
                if max_dict_size is not None and dict_size > max_dict_size:
                    raise NotImplementedError(
                        f"LZMA dict_size {dict_size} exceeds ceiling {max_dict_size}"
                    )
                if budget_cap is not None:
                    dict_size = min(dict_size, max(int(budget_cap) + 64 * 1024, 4096))
                ldec = lzma.LZMADecompressor(
                    lzma.FORMAT_RAW,
                    filters=[
                        {
                            "id": lzma.FILTER_LZMA1,
                            "dict_size": dict_size,
                            "lc": prop % 9,
                            "lp": (prop // 9) % 5,
                            "pb": prop // 45,
                        }
                    ],
                )
            while True:
                out = ldec.decompress(pending, max_length=_ZIP_CHUNK)
                pending = b""
                if out:
                    yield out
                if ldec.eof:
                    return
                if ldec.needs_input:
                    break
        return

    if info.compress_type == ZIP_ZSTANDARD:
        zdec = _zstd_decompressor()
        if zdec is None:
            raise NotImplementedError("That compression method is not supported")
        for raw in compressed_chunks():
            data = raw
            while data or not zdec.needs_input:
                out = zdec.decompress(data, _ZIP_CHUNK)
                data = b""
                if out:
                    yield out
                if zdec.eof:
                    return
                if zdec.needs_input:
                    break
        return

    raise NotImplementedError("That compression method is not supported")


def _consume_zip_member(
    z: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    limit: int,
    pwd: bytes | None,
    keep: bool,
    max_dict_size: int | None = None,
) -> bytes:
    cap = min(int(limit), int(info.file_size))
    parts: list[bytes] = []
    total = 0
    crc = 0
    for chunk in iter_zip_member_chunks(
        z, info, pwd, budget_cap=cap, max_dict_size=max_dict_size
    ):
        total += len(chunk)
        if total > cap:
            raise ZipMemberBudgetExceeded(
                f"inflated more than {cap} bytes "
                f"(declared file_size={info.file_size}, limit={limit})"
            )
        crc = zlib.crc32(chunk, crc)
        if keep:
            parts.append(chunk)
    if total != info.file_size:
        raise ZipMemberSizeMismatch(
            f"member ended at {total} bytes, declared {info.file_size}"
        )
    if crc != info.CRC:
        raise ZipMemberCrcMismatch(f"Bad CRC-32 for file {info.filename!r}")
    return b"".join(parts)


class ZipMemberReadFailure(Exception):
    """Any error while decompressing one ZIP member, other than the budget.

    Carries the ``scan_failures`` reason and a detail. Callers record it and go
    on to the next member (#2288): one unreadable member never ends the checks
    of the others nor lets the file through silently.
    """

    def __init__(self, member: str, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.member = member
        self.reason = reason
        self.detail = detail


class ZipMemberPasswordRequired(RuntimeError):
    """A ZIP member is encrypted but no password was provided."""


class ZipMemberWrongPassword(RuntimeError):
    """A ZIP member is encrypted and a password was provided, but it is wrong."""


class ZipMemberSizeMismatch(zipfile.BadZipFile):
    """A ZIP member’s declared size does not match what was read."""


class ZipMemberCrcMismatch(zipfile.BadZipFile):
    """A ZIP member’s CRC-32 checksum does not match."""


class ZipMemberUnverifiable(ZipMemberReadFailure):
    """Member our bounded decoder cannot verify (unsupported method / params).

    Document pre-checks must record every such member, finish the walk, then
    refuse the file so a library ``z.read()`` cannot reopen the hole.
    """


def _checked_zip_member(
    z: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    limit: int,
    pwd: bytes | None,
    keep: bool,
    max_dict_size: int | None = None,
) -> bytes:
    """The one rule for reading a ZIP member (#2288).

    ZipMemberBudgetExceeded passes through unchanged (the budget is handled
    first); any other error while decompressing becomes ZipMemberReadFailure.
    The error list is not enumerated: bz2 raises OSError, LZMA headers can
    raise struct.error, and the next decoder may raise something else.
    """
    try:
        return _consume_zip_member(
            z, info, limit, pwd, keep=keep, max_dict_size=max_dict_size
        )
    except ZipMemberBudgetExceeded:
        raise
    except NotImplementedError as e:
        reason = classify_zip_member_read_failure(
            e,
            encrypted=bool(info.flag_bits & 0x1),
            password_provided=bool(pwd),
        )
        raise ZipMemberUnverifiable(
            info.filename, reason, f"{type(e).__name__}: {e}"
        ) from e
    except Exception as e:
        reason = classify_zip_member_read_failure(
            e,
            encrypted=bool(info.flag_bits & 0x1),
            password_provided=bool(pwd),
        )
        raise ZipMemberReadFailure(
            info.filename, reason, f"{type(e).__name__}: {e}"
        ) from e


def read_zip_member_bounded(
    z: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    limit: int,
    pwd: bytes | None = None,
    *,
    max_dict_size: int | None = None,
) -> bytes:
    """Return a member's bytes, inflating at most min(limit, declared size).

    Raises ZipMemberBudgetExceeded when the stream holds more than that, and
    ZipMemberReadFailure for any other error (shorter stream, bad CRC, bad
    password, corrupted or unsupported stream).
    """
    return _checked_zip_member(
        z, info, limit, pwd, keep=True, max_dict_size=max_dict_size
    )


def check_zip_member_bounded(
    z: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    limit: int,
    pwd: bytes | None = None,
    *,
    max_dict_size: int | None = None,
) -> None:
    """Like read_zip_member_bounded, without keeping the bytes."""
    _checked_zip_member(z, info, limit, pwd, keep=False, max_dict_size=max_dict_size)


def _has_single_stream_suffix(name: str, archive_type: str) -> bool:
    suffix = {"gz": ".gz", "bz2": ".bz2", "xz": ".xz"}.get(archive_type, "")
    return bool(suffix) and name.lower().endswith(suffix)


def _single_stream_inner_name(name: str, archive_type: str) -> str:
    """Inner name of a single-stream file: ``data.csv.gz`` -> ``data.csv``."""
    suffix = {"gz": ".gz", "bz2": ".bz2", "xz": ".xz"}.get(archive_type, "")
    if suffix and name.lower().endswith(suffix):
        return name[: -len(suffix)]
    return name.rsplit(".", 1)[0] if "." in name else name


def _compressed_stream_error(
    path: Path, archive_type: str, max_bytes: int | None
) -> tuple[str, str] | None:
    """Decompress a ``tar.gz``/``tar.bz2``/``tar.xz`` stream to the end in chunks.

    Stops as soon as more than *max_bytes* were inflated (``None`` = no budget).
    Returns ``(reason, detail)`` for a decoding error (truncation, bad data,
    checksum) or a budget overrun, or None when the stream is whole and fits.
    """
    import bz2
    import gzip

    opener = {"tar.gz": gzip.open, "tar.bz2": bz2.open, "tar.xz": lzma.open}[
        archive_type
    ]
    inflated = 0
    try:
        with opener(path, "rb") as f:
            while chunk := f.read(1024 * 1024):
                inflated += len(chunk)
                if max_bytes is not None and inflated > max_bytes:
                    return (
                        SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                        f"compressed tar stream exceeds the decompression budget "
                        f"(inflated>{max_bytes})",
                    )
    except (OSError, EOFError, zlib.error, lzma.LZMAError) as e:
        return (SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, f"{type(e).__name__}: {e}")
    return None


def path_has_compressed_extension(
    path: Path, exts: Iterable[str] | None = None
) -> bool:
    """Return True when the path suffix matches a configured compressed extension."""
    allowed = normalize_compressed_extensions(exts)
    suffixes = [s.lower() for s in path.suffixes]
    if not suffixes:
        return False
    if len(suffixes) >= 2:
        full_suffix = "".join(suffixes[-2:])
        if full_suffix in allowed:
            return True
    return suffixes[-1] in allowed


def archive_temp_suffix(filename: str, ext: str, allowed: set[str]) -> str:
    """Suffix for the temp copy of an archive: keep ``.tar.gz``-style compounds.

    ``Path.suffix`` alone yields ``.gz``/``.bz2`` for ``x.tar.gz``/``x.tar.bz2``, so
    the archive reader saw a single compressed stream instead of a tar archive.
    """
    suffixes = [s.lower() for s in Path(filename).suffixes]
    if len(suffixes) >= 2 and "".join(suffixes[-2:]) in allowed:
        return "".join(suffixes[-2:])
    return ext


def _extension_archive_label(path: Path, allowed: set[str]) -> str | None:
    """Label implied by the filename suffix when it is a configured archive extension."""
    suffixes = [s.lower() for s in path.suffixes]
    if not suffixes:
        return None
    pairs: list[tuple[str, str]] = []
    if len(suffixes) >= 2:
        full = "".join(suffixes[-2:])
        if full in allowed:
            pairs.append((full, full))
    last = suffixes[-1]
    if last in allowed:
        pairs.append((last, last))
    for ext, _ in pairs:
        if ext in {".tar.gz", ".tgz"}:
            return "tar.gz"
        if ext in {".tar.bz2", ".tbz2"}:
            return "tar.bz2"
        if ext in {".tar.xz", ".txz"}:
            return "tar.xz"
        if ext == ".zip":
            return "zip"
        if ext == ".tar":
            return "tar"
        if ext == ".gz":
            return "gz"
        if ext == ".bz2":
            return "bz2"
        if ext == ".xz":
            return "xz"
        if ext == ".7z":
            return "7z"
    return None


def _magic_archive_label(magic: bytes) -> str | None:
    if is_zip_magic(magic):
        return "zip"
    if is_bzip2_magic(magic):
        return "bzip2"
    if is_gzip_magic(magic):
        return "gzip"
    if is_xz_magic(magic):
        return "xz"
    if is_7z_magic(magic):
        return "7z"
    return None


_MAGIC_EXPECTED_FOR_EXTENSION: dict[str, str] = {
    "zip": "zip",
    "tar.gz": "gzip",
    "gz": "gzip",
    "tar.bz2": "bzip2",
    "bz2": "bzip2",
    "tar.xz": "xz",
    "xz": "xz",
    "7z": "7z",
}


def describe_archive_type_mismatch(
    path: Path, exts: Iterable[str] | None = None
) -> str | None:
    """
    When extension claims a supported archive but magic disagrees, return details.

    Plain non-archive files and conjunctive matches return None (no report noise).
    """
    allowed = normalize_compressed_extensions(exts)
    ext_label = _extension_archive_label(path, allowed)
    if ext_label is None:
        return None
    if detect_archive_type(path) is not None:
        return None
    if ext_label == "tar":
        return None
    magic_label = _magic_archive_label(read_magic(path, 8))
    if magic_label is None:
        return f"extension={ext_label}; magic=unrecognized"
    expected = _MAGIC_EXPECTED_FOR_EXTENSION.get(ext_label)
    if expected and magic_label != expected:
        return f"extension={ext_label}; magic={magic_label}"
    if expected is None:
        return f"extension={ext_label}; magic={magic_label}"
    return None


def is_supported_archive(path: Path, exts: Iterable[str] | None = None) -> bool:
    """
    Return True if path looks like a supported archive (by extension + magic bytes).

    exts allows passing a custom compressed_extensions list from config; when None,
    the default Tier 1 + Tier 2 list is used.
    """

    allowed = normalize_compressed_extensions(exts)
    suffixes = [s.lower() for s in path.suffixes]
    full_suffix = (
        "".join(suffixes[-2:])
        if len(suffixes) >= 2
        else (suffixes[-1] if suffixes else "")
    )

    # Quick extension check (full suffix or single suffix)
    if full_suffix and full_suffix in allowed:
        return detect_archive_type(path) is not None
    if suffixes and suffixes[-1] in allowed:
        return detect_archive_type(path) is not None
    return False


def _norm_content_extensions(exts: Iterable[str] | set[str] | None) -> set[str]:
    """Normalise content extensions to lowercase set with leading dot."""
    if not exts:
        return set()
    out: set[str] = set()
    for e in exts:
        s = str(e).strip().lower().lstrip("*")
        if not s:
            continue
        if not s.startswith("."):
            s = f".{s}"
        out.add(s)
    return out


class ArchiveUnsupportedError(Exception):
    """Raised when archive format requires an optional dependency (e.g. py7zr)."""

    pass


def classify_zip_member_read_failure(
    exc: BaseException,
    *,
    encrypted: bool,
    password_provided: bool,
) -> str:
    """Map zipfile member read errors to scan_failures reason codes (#828)."""
    if encrypted and not password_provided:
        return SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD
    if encrypted and password_provided:
        if isinstance(exc, ZipMemberWrongPassword) or isinstance(
            exc, ZipMemberCrcMismatch
        ):
            return SCAN_FAILURE_REASON_WRONG_PASSWORD
    return SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR


def classify_7z_member_read_failure(
    exc: BaseException,
    *,
    password_provided: bool,
) -> str:
    """Map py7zr member read errors to scan_failures reason codes (#828)."""
    try:
        from py7zr import exceptions as py7zr_exc
    except ImportError:
        py7zr_exc = None  # type: ignore[misc, assignment]
    if py7zr_exc is not None and isinstance(exc, py7zr_exc.PasswordRequired):
        return SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD
    if password_provided:
        if py7zr_exc is not None and isinstance(exc, py7zr_exc.CrcError):
            return SCAN_FAILURE_REASON_WRONG_PASSWORD
        msg = str(exc).lower()
        if "password" in msg or "wrong" in msg or "crc" in msg:
            return SCAN_FAILURE_REASON_WRONG_PASSWORD
    return SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR


def iter_archive_members(
    path: Path,
    archive_type: str,
    max_inner_size: int,
    allowed_extensions: Iterable[str] | set[str],
    file_passwords: dict[str, str] | None = None,
    on_member_read_failure: MemberReadFailureCallback | None = None,
    *,
    max_members: int | None = None,
    max_total_uncompressed: int | None = None,
    max_expansion_ratio: float | None = None,
    max_depth: int = 3,
    current_depth: int = 0,
    # Shared cumulative counters for nested archive budget tracking
    _cumulative_examined: list[int] | None = None,
    _cumulative_total_uncompressed: list[int] | None = None,
    _root_archive_name: str | None = None,
    _root_compressed_size: int | None = None,
    _logical_name: str | None = None,
) -> Iterator[tuple[str, bytes]]:
    """
    Yield (member_name, content_bytes) for each file inside the archive whose
    extension is in allowed_extensions and uncompressed size <= max_inner_size.
    Skips directories. Member names use forward slashes.

    Aggregate budgets (#1233): optional ``max_members``, ``max_total_uncompressed``,
    and ``max_expansion_ratio`` are checked from declared sizes **before** materializing
    member bytes. Exceeding any limit invokes ``on_member_read_failure`` with
    ``archive_budget_exceeded`` and stops iteration (fail-closed).

    Nested archives (archives within archives) are recursively scanned up to
    ``max_depth`` levels. Each level increments ``current_depth``. Beyond max_depth,
    a failure is recorded (not silent) and nested members are yielded as opaque files.

    Cumulative budgets are tracked across all nesting levels via
    ``_cumulative_examined`` and ``_cumulative_total_uncompressed``.
    """
    allowed = _norm_content_extensions(allowed_extensions)
    if not allowed:
        return
    pw = file_passwords or {}
    # Name shown in failures and used for single-stream inner names: the member
    # name for nested archives (written to an anonymous temp file), else the file.
    display_name = _logical_name or path.name

    # Initialize or use shared cumulative counters
    if _cumulative_examined is None:
        _cumulative_examined = [0]
    if _cumulative_total_uncompressed is None:
        _cumulative_total_uncompressed = [0]
    if _root_archive_name is None:
        _root_archive_name = display_name
    if _root_compressed_size is None:
        try:
            _root_compressed_size = max(int(path.stat().st_size), 0)
        except OSError:
            _root_compressed_size = 0

    def _budget_exceeded(member_label: str, detail: str) -> bool:
        """True when a budget was hit; caller must stop iteration without materializing."""
        if on_member_read_failure is not None:
            on_member_read_failure(
                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                member_label,
                f"{_root_archive_name}|{member_label}: {detail}",
            )
        return True

    def _after_examine(member_label: str, declared_size: int) -> bool:
        """Increment counters; return True if iteration must stop (budget exceeded)."""
        _cumulative_examined[0] += 1
        _cumulative_total_uncompressed[0] += max(int(declared_size), 0)
        examined = _cumulative_examined[0]
        total_uncompressed = _cumulative_total_uncompressed[0]
        if max_members is not None and examined > max_members:
            return _budget_exceeded(
                member_label,
                f"max_members exceeded (examined={examined} > {max_members})",
            )
        if (
            max_total_uncompressed is not None
            and total_uncompressed > max_total_uncompressed
        ):
            return _budget_exceeded(
                member_label,
                (
                    f"max_total_uncompressed exceeded "
                    f"(total={total_uncompressed} > {max_total_uncompressed})"
                ),
            )
        if (
            max_expansion_ratio is not None
            and _root_compressed_size is not None
            and _root_compressed_size > 0
            and math.isfinite(float(max_expansion_ratio))
            and (total_uncompressed / _root_compressed_size)
            > float(max_expansion_ratio)
        ):
            ratio = total_uncompressed / _root_compressed_size
            return _budget_exceeded(
                member_label,
                (
                    f"max_expansion_ratio exceeded "
                    f"(ratio={ratio:.1f} > {max_expansion_ratio})"
                ),
            )
        return False

    def _emit_member(name: str, data: bytes) -> Iterator[tuple[str, bytes]]:
        """Route one materialized member: document, nested archive or content file.

        Shared by the zip, tar and 7z branches so they classify and filter alike.
        Documents with a dedicated reader (OOXML, ODF, PDF) are yielded only when
        their extension is in ``allowed``; nested archives are opened up to
        ``max_depth`` (beyond it, a failure is recorded and an opaque empty member
        is yielded); other members are yielded only when their extension is in
        ``allowed``.
        """
        ext = Path(name).suffix.lower()
        if ext in _DOCUMENT_READER_EXTENSIONS:
            if ext in allowed:
                yield (name, data)
            return
        nested_type = classify_nested_member(name, data)
        if nested_type is not None:
            if current_depth >= max_depth:
                if on_member_read_failure is not None:
                    on_member_read_failure(
                        SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                        name,
                        f"{_root_archive_name}|{name}: max_depth exceeded "
                        f"(depth={current_depth + 1} > {max_depth})",
                    )
                # Opaque empty member so the caller does not re-scan the archive.
                yield (name, b"")
                return
            if nested_type in ("gz", "bz2", "xz"):
                # data.csv.gz is read as data.csv. The inner name sets the scope
                # only when the member name really ends in the compressor suffix;
                # otherwise (magic and name disagree) the member name does. A
                # compressed member skipped for scope is recorded, never silent.
                if _has_single_stream_suffix(name, nested_type):
                    scope_name = _single_stream_inner_name(name, nested_type)
                else:
                    scope_name = name
                scope_ext = Path(scope_name).suffix.lower()
                if scope_ext not in allowed:
                    if on_member_read_failure is not None:
                        on_member_read_failure(
                            SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                            name,
                            f"{_root_archive_name}|{name}: compressed member not "
                            f"scanned: inner name {Path(scope_name).name!r} is "
                            "outside the configured extensions",
                        )
                    return
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
                tmp.write(data)
                tmp_path = Path(tmp.name)
            try:
                for nested_name, nested_data in iter_archive_members(
                    tmp_path,
                    nested_type,
                    max_inner_size,
                    allowed_extensions,
                    file_passwords,
                    on_member_read_failure,
                    max_members=max_members,
                    max_total_uncompressed=max_total_uncompressed,
                    max_expansion_ratio=max_expansion_ratio,
                    max_depth=max_depth,
                    current_depth=current_depth + 1,
                    _cumulative_examined=_cumulative_examined,
                    _cumulative_total_uncompressed=_cumulative_total_uncompressed,
                    _root_archive_name=_root_archive_name,
                    _root_compressed_size=_root_compressed_size,
                    _logical_name=name,
                ):
                    yield (f"{name}|{nested_name}", nested_data)
            finally:
                tmp_path.unlink(missing_ok=True)
            return
        if ext in allowed:
            yield (name, data)

    def _archive_read_error(e: BaseException) -> None:
        """Record that the container itself could not be read (never silent, #2574)."""
        if on_member_read_failure is not None:
            on_member_read_failure(
                SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                display_name,
                f"{display_name}: {type(e).__name__}: {clean_error(e)}",
            )

    if archive_type == "zip":
        pwd = (pw.get(".zip") or pw.get("default") or "").encode("utf-8") or None
        try:
            with zipfile.ZipFile(path, "r") as z:
                if pwd:
                    z.setpassword(pwd)
                # infolist, not namelist: entries may repeat a name, and a lookup
                # by name would read only the last one.
                for info in z.infolist():
                    name = info.filename
                    if name.endswith("/"):
                        continue
                    if _after_examine(name, info.file_size):
                        return
                    if info.file_size > max_inner_size:
                        if on_member_read_failure is not None:
                            on_member_read_failure(
                                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                name,
                                f"{display_name}|{name}: max_inner_size exceeded "
                                f"(size={info.file_size} > {max_inner_size})",
                            )
                        continue
                    try:
                        data = read_zip_member_bounded(
                            z,
                            info,
                            max_inner_size,
                            pwd if info.flag_bits & 0x1 else None,
                        )
                    except ZipMemberBudgetExceeded as e:
                        if on_member_read_failure is not None:
                            on_member_read_failure(
                                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                name,
                                f"{display_name}|{name}: {e}",
                            )
                        continue
                    except ZipMemberReadFailure as e:
                        if on_member_read_failure is not None:
                            on_member_read_failure(
                                e.reason,
                                name,
                                f"{display_name}|{name}: {e.detail}",
                            )
                        continue
                    yield from _emit_member(name, data)
        except (zipfile.BadZipFile, OSError) as e:
            _archive_read_error(e)
            return

    elif archive_type in ("tar", "tar.gz", "tar.bz2", "tar.xz"):
        mode = "r"
        if archive_type == "tar.gz":
            mode = "r:gz"
        elif archive_type == "tar.bz2":
            mode = "r:bz2"
        elif archive_type == "tar.xz":
            mode = "r:xz"

        if archive_type != "tar":
            # tarfile stops silently at a garbled header and never reaches the
            # stream checksum, so verify the compressed stream end to end first
            # (bounded chunks, nothing kept).
            # Budget for this pass: what is left of max_total_uncompressed and of
            # root compressed size * max_expansion_ratio (same counters as members).
            caps: list[int] = []
            used = _cumulative_total_uncompressed[0]
            if max_total_uncompressed is not None:
                caps.append(max_total_uncompressed - used)
            if (
                max_expansion_ratio is not None
                and _root_compressed_size
                and math.isfinite(float(max_expansion_ratio))
            ):
                caps.append(
                    int(_root_compressed_size * float(max_expansion_ratio)) - used
                )
            stream_problem = _compressed_stream_error(
                path, archive_type, max(min(caps), 0) if caps else None
            )
            if stream_problem is not None:
                reason, detail = stream_problem
                if on_member_read_failure is not None:
                    on_member_read_failure(
                        reason,
                        display_name,
                        f"{display_name}: {detail}",
                    )
                return
        try:
            with tarfile.open(path, mode) as tar:
                for member in tar.getmembers():
                    if not member.isfile():
                        continue
                    declared = int(getattr(member, "size", 0) or 0)
                    if _after_examine(member.name, declared):
                        return
                    if declared > max_inner_size:
                        if on_member_read_failure is not None:
                            on_member_read_failure(
                                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                member.name,
                                f"{display_name}|{member.name}: max_inner_size exceeded "
                                f"(size={declared} > {max_inner_size})",
                            )
                        continue
                    f = tar.extractfile(member)
                    data = f.read() if f else b""
                    yield from _emit_member(member.name, data)
                # tarfile stops without an error at a damaged header; the members
                # after it were never listed. A sound archive stops at a zero block
                # or at the end of the file.
                if tar.fileobj is not None:
                    tar.fileobj.seek(tar.offset)
                    if tar.fileobj.read(tarfile.BLOCKSIZE).strip(tarfile.NUL):
                        raise tarfile.ReadError("damaged member header")
        except (
            tarfile.ReadError,
            OSError,
            EOFError,
            zlib.error,
            lzma.LZMAError,
        ) as e:
            _archive_read_error(e)
            return

    elif archive_type == "7z":
        try:
            import py7zr
            from py7zr.io import BytesIOFactory
        except ImportError:
            raise ArchiveUnsupportedError(
                "7z support requires py7zr: `uv sync --extra compressed` (uv) "
                "or `pip install 'data-boar[compressed]'` (fallback); "
                "on a host without liblzma see issue #926"
            )
        pwd = pw.get(".7z") or pw.get("default") or None
        from py7zr.exceptions import PasswordRequired

        try:
            with py7zr.SevenZipFile(path, "r", password=pwd) as archive:
                # py7zr >= 0.22: use list(); older docs used files_list (removed in 1.x).
                # Collect desired members first, then ONE extract() — solid archives
                # re-decompress per extract call (#1250 / #1248).
                # Don't filter by extension here; we'll filter after extraction
                # to allow nested archive detection by magic bytes.
                desired: list[str] = []
                for member in archive.list():
                    if member.is_directory:
                        continue
                    size = getattr(member, "uncompressed", 0) or 0
                    if _after_examine(member.filename, size):
                        # Stop collecting; still extract members already in desired
                        # (ZIP/TAR parity — do not discard the pre-budget queue).
                        break
                    if size > max_inner_size:
                        if on_member_read_failure is not None:
                            on_member_read_failure(
                                SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                                member.filename,
                                f"{display_name}|{member.filename}: max_inner_size exceeded "
                                f"(size={size} > {max_inner_size})",
                            )
                        continue
                    desired.append(member.filename)

                if not desired:
                    return

                # SevenZipFile is stateful after list(); reset before extract.
                with contextlib.suppress(Exception):
                    archive.reset()

                try:
                    # Per-stream memory cap matches the per-member size filter above.
                    fac = BytesIOFactory(max_inner_size)
                    archive.extract(targets=desired, factory=fac)
                except PasswordRequired:
                    raise
                except (Exception, OSError) as e:
                    if on_member_read_failure is not None:
                        reason = classify_7z_member_read_failure(
                            e, password_provided=bool(pwd)
                        )
                        # Batch extract failed as a whole — record one failure per target
                        # so scan_failures still surfaces the reason for each member.
                        for name in desired:
                            on_member_read_failure(
                                reason,
                                name,
                                f"{display_name}|{name}: {type(e).__name__}: {clean_error(e)}",
                            )
                    return

                for name in desired:
                    bio = fac.products.get(name)
                    if bio is None:
                        continue
                    try:
                        bio.seek(0)
                        data = bio.read()
                    except (Exception, OSError) as e:
                        if on_member_read_failure is not None:
                            reason = classify_7z_member_read_failure(
                                e, password_provided=bool(pwd)
                            )
                            on_member_read_failure(
                                reason,
                                name,
                                f"{display_name}|{name}: {type(e).__name__}: {clean_error(e)}",
                            )
                        continue
                    yield from _emit_member(name, data)
        except PasswordRequired as e:
            if on_member_read_failure is not None:
                on_member_read_failure(
                    SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD,
                    display_name,
                    f"{display_name}: {type(e).__name__}: {e}",
                )
            return
        except (py7zr.Bad7zFile, OSError) as e:
            _archive_read_error(e)
            return

    # Single-file compressed (gz/bz2/xz without tar): decompress with bounded streaming
    elif archive_type in ("gz", "bz2", "xz"):
        import gzip
        import bz2

        # Check max_inner_size against declared size (file size for single-stream)
        try:
            declared = int(path.stat().st_size)
        except OSError:
            declared = 0
        if _after_examine(display_name, declared):
            return
        if declared > max_inner_size:
            if on_member_read_failure is not None:
                on_member_read_failure(
                    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                    display_name,
                    f"{display_name}: max_inner_size exceeded (size={declared} > {max_inner_size})",
                )
            return

        # Decompress with bounded output
        try:
            if archive_type == "gz":
                with gzip.open(path, "rb") as f:
                    data = f.read(max_inner_size + 1)
            elif archive_type == "bz2":
                with bz2.open(path, "rb") as f:
                    data = f.read(max_inner_size + 1)
            else:  # xz
                with lzma.open(path, "rb") as f:
                    data = f.read(max_inner_size + 1)
        except (OSError, gzip.BadGzipFile, lzma.LZMAError, EOFError, zlib.error) as e:
            if on_member_read_failure is not None:
                on_member_read_failure(
                    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
                    display_name,
                    f"{display_name}: {type(e).__name__}: {e}",
                )
            return

        if len(data) > max_inner_size:
            if on_member_read_failure is not None:
                on_member_read_failure(
                    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                    display_name,
                    f"{display_name}: decompressed size {len(data)} exceeds max_inner_size {max_inner_size}",
                )
            return

        # Apply cumulative budget checks for total uncompressed and expansion ratio
        # (uses the same _after_examine logic which tracks cumulative totals)
        if max_total_uncompressed is not None:
            if _cumulative_total_uncompressed is None:
                _cumulative_total_uncompressed = [0]
            _cumulative_total_uncompressed[0] += len(data)
            if _cumulative_total_uncompressed[0] > max_total_uncompressed:
                if on_member_read_failure is not None:
                    on_member_read_failure(
                        SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                        display_name,
                        f"{_root_archive_name or display_name}: max_total_uncompressed exceeded (total={_cumulative_total_uncompressed[0]} > {max_total_uncompressed})",
                    )
                return

        if (
            max_expansion_ratio is not None
            and _root_compressed_size is not None
            and _root_compressed_size > 0
        ):
            if _cumulative_total_uncompressed is None:
                _cumulative_total_uncompressed = [0]
            # Use cumulative total for ratio check against root archive size
            total_for_ratio = _cumulative_total_uncompressed[0]
            if math.isfinite(float(max_expansion_ratio)) and (
                total_for_ratio / _root_compressed_size
            ) > float(max_expansion_ratio):
                ratio = total_for_ratio / _root_compressed_size
                if on_member_read_failure is not None:
                    on_member_read_failure(
                        SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
                        display_name,
                        f"{_root_archive_name or display_name}: max_expansion_ratio exceeded (ratio={ratio:.1f} > {max_expansion_ratio})",
                    )
                return

        base = Path(display_name).name
        if _logical_name is not None and not _has_single_stream_suffix(
            base, archive_type
        ):
            # Nested member whose name lacks the compressor suffix: keep it.
            member_name = base
        else:
            member_name = _single_stream_inner_name(base, archive_type)
        yield (member_name, data)
