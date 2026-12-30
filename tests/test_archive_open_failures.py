"""An archive that cannot be opened must record a scan failure (#2574).

A truncated or damaged container used to end the iteration silently, so the file
looked clean in the report.
"""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
    detect_archive_type,
    iter_archive_members,
)


def _tar_bytes() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name in ("a.txt", "b.txt"):
            info = tarfile.TarInfo(name)
            info.size = 5000
            t.addfile(info, io.BytesIO(b"x" * 5000))
    return buf.getvalue()


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.txt", "x" * 5000)
    return buf.getvalue()


def _collect(path: Path) -> tuple[list[str], list[tuple[str, str, str]]]:
    archive_type = detect_archive_type(path)
    assert archive_type is not None, "the fixture must still look like an archive"
    failures: list[tuple[str, str, str]] = []
    names = [
        name
        for name, _data in iter_archive_members(
            path,
            archive_type,
            10_000_000,
            {".txt"},
            on_member_read_failure=lambda *a: failures.append(a),
        )
    ]
    return names, failures


def test_truncated_zip_records_read_error(tmp_path):
    path = tmp_path / "broken.zip"
    path.write_bytes(_zip_bytes()[:3000])
    names, failures = _collect(path)
    assert names == []
    assert [(f[0], f[1]) for f in failures] == [
        (SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, "broken.zip")
    ]


def test_truncated_tar_records_read_error(tmp_path):
    path = tmp_path / "broken.tar"
    path.write_bytes(_tar_bytes()[:7000])
    _names, failures = _collect(path)
    assert [(f[0], f[1]) for f in failures] == [
        (SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, "broken.tar")
    ]


def test_truncated_7z_records_read_error(tmp_path):
    py7zr = pytest.importorskip("py7zr")
    path = tmp_path / "broken.7z"
    with py7zr.SevenZipFile(path, "w") as z:
        z.writestr(b"x" * 5000, "a.txt")
    path.write_bytes(path.read_bytes()[:-20])
    names, failures = _collect(path)
    assert names == []
    assert [(f[0], f[1]) for f in failures] == [
        (SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, "broken.7z")
    ]


def test_nested_truncated_zip_records_read_error_and_keeps_siblings(tmp_path):
    path = tmp_path / "outer.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("inner.zip", _zip_bytes()[:3000])
        z.writestr("ok.txt", "fine")
    names, failures = _collect(path)
    assert names == ["ok.txt"]
    assert [(f[0], f[1]) for f in failures] == [
        (SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, "inner.zip")
    ]


def test_healthy_archives_record_no_failure(tmp_path):
    for name, payload in (("ok.zip", _zip_bytes()), ("ok.tar", _tar_bytes())):
        path = tmp_path / name
        path.write_bytes(payload)
        names, failures = _collect(path)
        assert names and failures == []


def test_tar_with_damaged_middle_header_records_read_error(tmp_path):
    """tarfile stops quietly at a bad header, so the members after it were lost."""
    payload = bytearray(_tar_bytes())
    second_header = 512 + 5120  # header plus the first member padded to 512 bytes
    payload[second_header : second_header + 512] = b"\x01" * 512
    path = tmp_path / "middle.tar"
    path.write_bytes(bytes(payload))
    names, failures = _collect(path)
    assert names == ["a.txt"]
    assert [(f[0], f[1]) for f in failures] == [
        (SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR, "middle.tar")
    ]


def test_tar_without_end_marker_is_not_a_failure(tmp_path):
    """Some writers omit the zero blocks at the end; every member is still read."""
    path = tmp_path / "nomarker.tar"
    path.write_bytes(_tar_bytes()[: 2 * (512 + 5120)])
    names, failures = _collect(path)
    assert names == ["a.txt", "b.txt"]
    assert failures == []


def test_zip_entries_with_the_same_name_are_all_read(tmp_path):
    path = tmp_path / "dup.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("a.txt", "first")
        with pytest.warns(UserWarning, match="Duplicate name"):
            z.writestr("a.txt", "second")
    data = [d for _n, d in iter_archive_members(path, "zip", 10_000_000, {".txt"})]
    assert data == [b"first", b"second"]
