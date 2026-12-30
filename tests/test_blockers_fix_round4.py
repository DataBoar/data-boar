"""Tests for the fourth review round of PR #2569 (blockers 15 and 10).

15: a ZIP member whose central directory and local header declare a small
``file_size`` (with the CRC of that visible slice) while the compressed stream
inflates to hundreds of MiB must not be inflated in one allocation, in a plain
``.zip``, in an encrypted zip member, or behind the ``.docx`` / ``.odt`` /
``.pptx`` readers; the overrun is recorded as ``archive_budget_exceeded``.

10: ``.gz`` / ``.bz2`` / ``.xz`` single streams inside zip, tar and 7z are read
with the logical inner name (``data.csv.gz`` -> ``data.csv``).
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import os
import struct
import tarfile
import tracemalloc
import zipfile
import zlib
from io import BytesIO
from pathlib import Path

import pytest

from config.loader import load_config
from connectors.filesystem_connector import FilesystemConnector
from core.archives import SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
from core.scanner import DataScanner

_CPF = "CPF 529.982.247-25"
_ZEROS = 200 * 1024 * 1024  # real inflated tail of the lying member
_CHUNK = 1 << 20
_PEAK_LIMIT = 64 * 1024 * 1024


class _DummyDB:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str, str]] = []
        self.findings: list[dict] = []

    def save_failure(self, target_name: str, reason: str, details: str) -> None:
        self.failures.append((target_name, reason, details))

    def save_finding(self, *args, **kwargs) -> None:
        self.findings.append(kwargs)


def _run_from_config(tmp_path: Path, data_dir: Path, file_scan_yaml: str) -> _DummyDB:
    """Build the connector the way ``core.engine`` does, from ``load_config``."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(exist_ok=True)
    config_path = cfg_dir / "config.yaml"
    config_path.write_text(
        f"targets:\n  - name: fs\n    type: filesystem\n    path: {data_dir}\n"
        f"file_scan:\n{file_scan_yaml}",
        encoding="utf-8",
    )
    cfg = load_config(config_path)
    fs = cfg["file_scan"]
    target = {**cfg["targets"][0], "file_scan": fs}
    db = _DummyDB()
    FilesystemConnector(
        target,
        DataScanner(),
        db,
        extensions=fs.get("extensions"),
        scan_sqlite_as_db=fs.get("scan_sqlite_as_db", True),
        sample_limit=fs.get("sample_limit", 5),
        file_passwords=fs.get("file_passwords") or {},
    ).run()
    return db


def _run_with_peak(tmp_path, data_dir, yaml) -> tuple[_DummyDB, int]:
    tracemalloc.start()
    try:
        db = _run_from_config(tmp_path, data_dir, yaml)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return db, peak


# --- Hand-built ZIP with a lying member --------------------------------------


def _compress(method: int, visible: bytes, zeros: int) -> bytes:
    """Compress *visible* + *zeros* zero bytes without materializing the tail."""
    if method == zipfile.ZIP_STORED:
        assert zeros == 0
        return visible
    if method == zipfile.ZIP_DEFLATED:
        comp = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    elif method == zipfile.ZIP_BZIP2:
        comp = bz2.BZ2Compressor(9)
    else:
        # ZIP-LZMA: 4-byte header (SDK 9.20, props size 5) + LZMA1 props + raw stream.
        lc, lp, pb, dict_size = 3, 0, 2, 1 << 20
        comp = lzma.LZMACompressor(
            lzma.FORMAT_RAW,
            filters=[
                {
                    "id": lzma.FILTER_LZMA1,
                    "dict_size": dict_size,
                    "lc": lc,
                    "lp": lp,
                    "pb": pb,
                }
            ],
        )
        header = struct.pack("<BBHBI", 9, 20, 5, (pb * 5 + lp) * 9 + lc, dict_size)
        return header + _stream(comp, visible, zeros)
    return _stream(comp, visible, zeros)


def _stream(comp, visible: bytes, zeros: int) -> bytes:
    out = [comp.compress(visible)]
    block = bytes(_CHUNK)
    left = zeros
    while left > 0:
        n = min(left, _CHUNK)
        out.append(comp.compress(block[:n]))
        left -= n
    out.append(comp.flush())
    return b"".join(out)


def _zipcrypto_encrypt(password: bytes, plaintext: bytes) -> bytes:
    """Traditional PKWARE (ZipCrypto) encryption, the inverse of zipfile's."""
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        table.append(c)
    keys = [305419896, 591751049, 878082192]

    def crc(ch: int, value: int) -> int:
        return (value >> 8) ^ table[(value ^ ch) & 0xFF]

    def update(ch: int) -> None:
        keys[0] = crc(ch, keys[0])
        keys[1] = (keys[1] + (keys[0] & 0xFF)) & 0xFFFFFFFF
        keys[1] = (keys[1] * 134775813 + 1) & 0xFFFFFFFF
        keys[2] = crc(keys[1] >> 24, keys[2])

    for ch in password:
        update(ch)
    out = bytearray()
    for ch in plaintext:
        k = keys[2] | 2
        out.append(ch ^ (((k * (k ^ 1)) >> 8) & 0xFF))
        update(ch)
    return bytes(out)


def _build_zip(path: Path, entries: list[dict]) -> Path:
    """Write a ZIP by hand. Each entry: name, data (visible), method, zeros,
    password (optional). Declared size and CRC always describe *data* only."""
    body = bytearray()
    central = bytearray()
    for e in entries:
        name = e["name"].encode()
        visible = e["data"]
        method = e.get("method", zipfile.ZIP_DEFLATED)
        payload = e.get("raw_payload") or _compress(method, visible, e.get("zeros", 0))
        crc = zlib.crc32(visible) & 0xFFFFFFFF
        flags = 0
        password = e.get("password")
        if password:
            flags |= 0x1
            header = os.urandom(11) + bytes([crc >> 24])
            payload = _zipcrypto_encrypt(password, header + payload)
        offset = len(body)
        version = 63 if method == zipfile.ZIP_LZMA else 46 if method == 12 else 20
        body += struct.pack(
            "<4s5H3I2H",
            b"PK\x03\x04",
            version,
            flags,
            method,
            0,
            0x21,
            crc,
            len(payload),
            len(visible),
            len(name),
            0,
        )
        body += name + payload
        central += struct.pack(
            "<4s6H3I5H2I",
            b"PK\x01\x02",
            version,
            version,
            flags,
            method,
            0,
            0x21,
            crc,
            len(payload),
            len(visible),
            len(name),
            0,
            0,
            0,
            0,
            0,
            offset,
        )
        central += name
    eocd = struct.pack(
        "<4s4H2IH",
        b"PK\x05\x06",
        0,
        0,
        len(entries),
        len(entries),
        len(central),
        len(body),
        0,
    )
    path.write_bytes(bytes(body + central + eocd))
    return path


def _assert_bounded_with_failure(db: _DummyDB, peak: int, member: str) -> None:
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB"
    budget = [
        d
        for _, r, d in db.failures
        if r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and member in d
    ]
    assert budget, db.failures


# --- Blocker 15: lying file_size in .zip --------------------------------------


@pytest.mark.parametrize(
    "method",
    [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA],
    ids=["deflate", "bz2", "lzma"],
)
def test_zip_member_lying_size_is_bounded_and_recorded(tmp_path, method):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = _build_zip(
        data_dir / "outer.zip",
        [
            {
                "name": "secret.txt",
                "data": _CPF.encode(),
                "method": method,
                "zeros": _ZEROS,
            }
        ],
    )
    assert path.stat().st_size < 2 * 1024 * 1024
    with zipfile.ZipFile(path) as z:
        assert z.getinfo("secret.txt").file_size == len(_CPF)
    db, peak = _run_with_peak(tmp_path, data_dir, "  scan_compressed: true\n")
    _assert_bounded_with_failure(db, peak, "secret.txt")


def test_encrypted_zip_member_lying_size_is_bounded_and_recorded(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _build_zip(
        data_dir / "outer.zip",
        [
            {
                "name": "secret.txt",
                "data": _CPF.encode(),
                "zeros": _ZEROS,
                "password": b"pw",
            }
        ],
    )
    db, peak = _run_with_peak(
        tmp_path,
        data_dir,
        '  scan_compressed: true\n  file_passwords:\n    ".zip": "pw"\n',
    )
    _assert_bounded_with_failure(db, peak, "secret.txt")


def test_encrypted_zip_member_honest_is_read(tmp_path):
    """Control: the bounded reader still decrypts an honest ZipCrypto member."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _build_zip(
        data_dir / "outer.zip",
        [{"name": "secret.txt", "data": _CPF.encode(), "password": b"pw"}],
    )
    db = _run_from_config(
        tmp_path,
        data_dir,
        '  scan_compressed: true\n  file_passwords:\n    ".zip": "pw"\n',
    )
    names = [f.get("file_name") for f in db.findings]
    assert "outer.zip|secret.txt" in names, (names, db.failures)


# --- Blocker 15: lying file_size behind the document readers ------------------


def _docx_members(tmp_path: Path) -> list[dict]:
    from docx import Document

    doc = Document()
    doc.add_paragraph(_CPF)
    src = tmp_path / "src.docx"
    doc.save(str(src))
    with zipfile.ZipFile(src) as z:
        members = [{"name": n, "data": z.read(n)} for n in z.namelist()]
    src.unlink()
    return members


def _odt_members() -> list[dict]:
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:'
        'xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:'
        'text:1.0" office:version="1.2"><office:body><office:text>'
        f"<text:p>{_CPF}</text:p></office:text></office:body>"
        "</office:document-content>"
    ).encode()
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?><manifest:manifest '
        'xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.2"><manifest:file-entry manifest:full-path="/" '
        'manifest:media-type="application/vnd.oasis.opendocument.text"/>'
        '<manifest:file-entry manifest:full-path="content.xml" '
        'manifest:media-type="text/xml"/></manifest:manifest>'
    ).encode()
    return [
        {
            "name": "mimetype",
            "data": b"application/vnd.oasis.opendocument.text",
            "method": zipfile.ZIP_STORED,
        },
        {"name": "content.xml", "data": content},
        {"name": "META-INF/manifest.xml", "data": manifest},
    ]


@pytest.mark.parametrize("kind", ["docx", "odt"])
def test_document_member_lying_size_is_bounded_and_recorded(tmp_path, kind):
    """The member the document library reads (document.xml / content.xml) lies."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members = _docx_members(tmp_path) if kind == "docx" else _odt_members()
    target = "word/document.xml" if kind == "docx" else "content.xml"
    for m in members:
        if m["name"] == target:
            m["zeros"] = _ZEROS
    _build_zip(data_dir / f"doc.{kind}", members)
    db, peak = _run_with_peak(tmp_path, data_dir, f'  extensions: [".{kind}"]\n')
    _assert_bounded_with_failure(db, peak, target)


def test_pptx_fallback_encrypted_slide_lying_size_is_bounded(tmp_path):
    """The legacy ZIP-password fallback for .pptx must read slides bounded."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _build_zip(
        data_dir / "deck.pptx",
        [
            {
                "name": "ppt/slides/slide1.xml",
                "data": f"<p>{_CPF}</p>".encode(),
                "zeros": _ZEROS,
                "password": b"pw",
            }
        ],
    )
    db, peak = _run_with_peak(
        tmp_path,
        data_dir,
        '  extensions: [".pptx"]\n  file_passwords:\n    ".pptx": "pw"\n',
    )
    _assert_bounded_with_failure(db, peak, "ppt/slides/slide1.xml")


# --- Blocker 10: single-stream compressed members inside archives -------------


_SINGLE = {
    "data.csv.gz": lambda b: gzip.compress(b),
    "data.csv.bz2": lambda b: bz2.compress(b),
    "data.csv.xz": lambda b: lzma.compress(b),
}


def _write_outer(data_dir: Path, outer_kind: str, members: dict[str, bytes]) -> str:
    if outer_kind == "zip":
        name = "outer.zip"
        with zipfile.ZipFile(data_dir / name, "w", zipfile.ZIP_DEFLATED) as z:
            for n, d in members.items():
                z.writestr(n, d)
    elif outer_kind == "tar":
        name = "outer.tar"
        with tarfile.open(data_dir / name, "w") as tar:
            for n, d in members.items():
                info = tarfile.TarInfo(name=n)
                info.size = len(d)
                tar.addfile(info, BytesIO(d))
    else:
        py7zr = pytest.importorskip("py7zr")
        name = "outer.7z"
        with py7zr.SevenZipFile(data_dir / name, "w") as archive:
            for n, d in members.items():
                archive.writestr(d, n)
    return name


@pytest.mark.parametrize("outer_kind", ["zip", "tar", "7z"])
@pytest.mark.parametrize("inner_name", sorted(_SINGLE))
def test_single_stream_member_inside_archive_is_read(tmp_path, outer_kind, inner_name):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    payload = f"nome;cpf\nFulano;{_CPF}\n".encode()
    outer = _write_outer(
        data_dir, outer_kind, {inner_name: _SINGLE[inner_name](payload)}
    )
    db = _run_from_config(tmp_path, data_dir, "  scan_compressed: true\n")
    expected = f"{outer}|{inner_name}|data.csv"
    hits = [
        f
        for f in db.findings
        if f.get("file_name") == expected and f.get("pattern_detected") == "LGPD_CPF"
    ]
    assert hits, (expected, [f.get("file_name") for f in db.findings], db.failures)


def test_single_stream_member_in_subdirectory_uses_basename(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    payload = f"nome;cpf\nFulano;{_CPF}\n".encode()
    _write_outer(data_dir, "zip", {"dir/data.csv.gz": gzip.compress(payload)})
    db = _run_from_config(tmp_path, data_dir, "  scan_compressed: true\n")
    names = {f.get("file_name") for f in db.findings}
    assert "outer.zip|dir/data.csv.gz|data.csv" in names, (names, db.failures)


def test_nested_single_stream_bomb_is_bounded_and_recorded(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    buf = BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9) as gz:
        block = bytes(_CHUNK)
        for _ in range(_ZEROS // _CHUNK):
            gz.write(block)
    _write_outer(data_dir, "zip", {"data.csv.gz": buf.getvalue()})
    db, peak = _run_with_peak(tmp_path, data_dir, "  scan_compressed: true\n")
    _assert_bounded_with_failure(db, peak, "data.csv.gz")


# --- Security review follow-up: fail-open paths in core.archives ---------------


def test_gzip_member_without_gz_suffix_is_scanned_by_outer_name(tmp_path):
    """Magic bytes say gzip, the name says .csv: scan it, never skip silently."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    payload = f"nome;cpf\nFulano;{_CPF}\n".encode()
    _write_outer(data_dir, "zip", {"report.csv": gzip.compress(payload)})
    db = _run_from_config(tmp_path, data_dir, "  scan_compressed: true\n")
    hits = [
        f
        for f in db.findings
        if str(f.get("file_name", "")).startswith("outer.zip|report.csv")
        and f.get("pattern_detected") == "LGPD_CPF"
    ]
    assert hits, ([f.get("file_name") for f in db.findings], db.failures)


def test_compressed_member_out_of_scope_records_failure(tmp_path):
    """x.zip.gz: the inner name is outside extensions; the skip is recorded."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    inner = BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("a.csv", f"cpf;{_CPF}\n")
    _write_outer(data_dir, "zip", {"x.zip.gz": gzip.compress(inner.getvalue())})
    db = _run_from_config(tmp_path, data_dir, "  scan_compressed: true\n")
    assert any("x.zip.gz" in d for _, _, d in db.failures), db.failures


@pytest.mark.parametrize("psize,props", [(2, b"\x5d\x00"), (5, b"\x5d")])
def test_zip_lzma_short_properties_record_failure_and_continue(tmp_path, psize, props):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    bad = struct.pack("<BBH", 9, 20, psize) + props
    _build_zip(
        data_dir / "outer.zip",
        [
            {
                "name": "bad.txt",
                "data": b"x",
                "method": zipfile.ZIP_LZMA,
                "raw_payload": bad,
            },
            {"name": "good.txt", "data": _CPF.encode()},
        ],
    )
    db = _run_from_config(tmp_path, data_dir, "  scan_compressed: true\n")
    assert any("bad.txt" in d for _, _, d in db.failures), db.failures
    names = [f.get("file_name") for f in db.findings]
    assert "outer.zip|good.txt" in names, (names, db.failures)


def test_pptx_fallback_bad_slide_records_failure(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _build_zip(
        data_dir / "deck.pptx",
        [
            {
                "name": "ppt/slides/slide1.xml",
                "data": b"x",
                "method": zipfile.ZIP_LZMA,
                "raw_payload": struct.pack("<BBH", 9, 20, 2) + b"\x5d\x00",
            }
        ],
    )
    db = _run_from_config(tmp_path, data_dir, '  extensions: [".pptx"]\n')
    assert any("ppt/slides/slide1.xml" in d for _, _, d in db.failures), db.failures
