"""ODF 1.4 lying ZIP file_size: the manifest declares 100 bytes but really holds
hundreds of MiB. ZipExtFile.read() inflates the whole member before truncating to
the declared size, so a ~500-byte file can allocate hundreds of MiB.

Regression: every ZIP member must be read in bounded chunks under the existing
decompression budget, and the budget failure must be recorded (#2521 follow-up).
"""

from __future__ import annotations

import struct
import tracemalloc
import zipfile
import zlib
from pathlib import Path

import pytest

from connectors.filesystem_connector import (
    _read_odf_zip_members,
    _read_password_protected_odf14,
)
from core.archives import SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED

_REAL_BYTES = 200 * 1024 * 1024  # real inflated size of the lying member
_DECLARED = 100  # what the ZIP central directory / local header claims
_CHUNK = 1 << 20
_PEAK_LIMIT = 32 * 1024 * 1024  # tracemalloc bound for the whole read
_SMALL_FILE_LIMIT = (
    1024 * 1024
)  # crafted file stays small on disk (deflate is ~200 KiB)


def _craft_lying_odt(path: Path, compress_type: int) -> Path:
    """Write a tiny .odt whose manifest entry lies about file_size."""
    zi = zipfile.ZipInfo("META-INF/manifest.xml", date_time=(2026, 1, 1, 0, 0, 0))
    zi.compress_type = compress_type
    with zipfile.ZipFile(path, "w") as z:
        with z.open(zi, "w") as f:
            chunk = b"0" * _CHUNK
            for _ in range(_REAL_BYTES // _CHUNK):
                f.write(chunk)
        z.writestr("encrypted-package", b"short")

    # Lie in both local header and central directory; keep CRC of the first
    # _DECLARED bytes so the read reaches the decompression path, not CRC error.
    data = bytearray(path.read_bytes())
    for sig, size_off, crc_off, name_len_off, name_off in (
        (b"PK\x03\x04", 22, 14, 26, 30),
        (b"PK\x01\x02", 24, 16, 28, 46),
    ):
        pos = data.find(sig)
        while pos != -1:
            nlen = struct.unpack_from("<H", data, pos + name_len_off)[0]
            name = bytes(data[pos + name_off : pos + name_off + nlen])
            if name == b"META-INF/manifest.xml":
                struct.pack_into("<I", data, pos + size_off, _DECLARED)
                struct.pack_into(
                    "<I", data, pos + crc_off, zlib.crc32(b"0" * _DECLARED)
                )
            pos = data.find(sig, pos + 1)
    path.write_bytes(data)
    return path


@pytest.mark.parametrize(
    "compress_type,label",
    [
        (zipfile.ZIP_DEFLATED, "deflate"),
        (zipfile.ZIP_BZIP2, "bz2"),
        (zipfile.ZIP_LZMA, "lzma"),
    ],
)
def test_lying_manifest_size_stays_within_tracemalloc_bound(
    tmp_path, compress_type, label
):
    path = _craft_lying_odt(tmp_path / f"lying_{label}.odt", compress_type)
    assert path.stat().st_size < _SMALL_FILE_LIMIT, (
        "crafted file must stay small on disk"
    )

    with zipfile.ZipFile(path) as z:
        assert z.getinfo("META-INF/manifest.xml").file_size == _DECLARED

    barriers: list[tuple[str, str]] = []
    tracemalloc.start()
    try:
        result = _read_password_protected_odf14(
            path,
            "synthetic-password",
            1000,
            lambda reason, detail: barriers.append((reason, detail)),
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < _PEAK_LIMIT, (
        f"{label}: read allocated {peak / 1024 / 1024:.1f} MiB, "
        f"bound is {_PEAK_LIMIT / 1024 / 1024:.0f} MiB"
    )
    assert result == ""
    assert any(
        reason == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED for reason, _ in barriers
    ), f"budget failure must be recorded; got {barriers}"


@pytest.mark.parametrize(
    "compress_type,label",
    [
        (zipfile.ZIP_DEFLATED, "deflate"),
        (zipfile.ZIP_BZIP2, "bz2"),
        (zipfile.ZIP_LZMA, "lzma"),
    ],
)
def test_bounded_reader_returns_legitimate_member_bytes(tmp_path, compress_type, label):
    """Bounded reads must return the real member bytes for honest ODF packages."""
    manifest = (
        b"<?xml version='1.0'?><manifest:manifest "
        b"xmlns:manifest='urn:oasis:names:tc:opendocument:xmlns:manifest:1.0'/>"
    )
    path = tmp_path / f"honest_{label}.odt"
    zi = zipfile.ZipInfo("META-INF/manifest.xml", date_time=(2026, 1, 1, 0, 0, 0))
    zi.compress_type = compress_type
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zi, manifest)
        z.writestr("encrypted-package", b"ciphertext")

    def budget_must_not_fire(detail):
        pytest.fail(f"unexpected budget failure on honest file: {detail}")

    with zipfile.ZipFile(path) as z:
        blobs = _read_odf_zip_members(
            z, {"META-INF/manifest.xml"}, {}, 1024 * 1024, budget_must_not_fire
        )
    assert blobs["META-INF/manifest.xml"] == manifest
