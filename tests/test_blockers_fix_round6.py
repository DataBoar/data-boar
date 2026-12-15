"""Sixth review round of PR #2569 — blockers 15 (zstd / unverifiable) and 16 (LZMA dict).

15: ZIP method 93 (zstd) must be decoded in bounded chunks wherever
``compression.zstd`` is available; a document member our decoder cannot verify
must refuse the whole file (no partial text) after recording every failure.
16: ZIP-LZMA ``dict_size`` is clamped; documents refuse a dict above the ceiling.
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import zipfile
import zlib
from pathlib import Path

import pytest

from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
    SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD,
)
from tests.test_blockers_fix_round4 import (
    _CPF,
    _PEAK_LIMIT,
    _ZEROS,
    _build_zip,
    _docx_members,
    _odt_members,
    _run_with_peak,
)

ZIP_ZSTANDARD = getattr(zipfile, "ZIP_ZSTANDARD", 93)
_HAS_ZSTD_DECODE = False
try:
    import importlib

    importlib.import_module("compression.zstd")
    _HAS_ZSTD_DECODE = True
except ImportError:
    pass


def _zstd_payload(visible: bytes, zeros: int = 0) -> bytes:
    """Compress visible + zero tail with the system ``zstd`` CLI (frame = ZIP-93)."""
    if shutil.which("zstd") is None:
        pytest.skip("zstd CLI required to craft ZIP method 93 fixtures")
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        plain = Path(td) / "p.bin"
        out = Path(td) / "p.zst"
        with plain.open("wb") as f:
            f.write(visible)
            chunk = bytes(1 << 20)
            left = zeros
            while left > 0:
                n = min(left, len(chunk))
                f.write(chunk[:n])
                left -= n
        subprocess.run(
            ["zstd", "-q", "-f", "-19", "-o", str(out), str(plain)],
            check=True,
        )
        return out.read_bytes()


def _xlsx_members(tmp_path: Path) -> list[dict]:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws["A1"] = _CPF
    src = tmp_path / "src.xlsx"
    wb.save(str(src))
    with zipfile.ZipFile(src) as z:
        members = [{"name": n, "data": z.read(n)} for n in z.namelist()]
    src.unlink()
    return members


def _zstd_entry(name: str, data: bytes, zeros: int = 0) -> dict:
    return {
        "name": name,
        "data": data,
        "method": ZIP_ZSTANDARD,
        "raw_payload": _zstd_payload(data, zeros),
    }


# --- Blocker 15: zstd ---------------------------------------------------------


@pytest.mark.parametrize(
    "kind,target",
    [
        ("docx", "word/document.xml"),
        ("odt", "content.xml"),
        ("xlsx", "xl/sharedStrings.xml"),
    ],
)
@pytest.mark.parametrize("lying", [False, True], ids=["honest", "lying"])
def test_document_zstd_member_stays_bounded_or_refused(tmp_path, kind, target, lying):
    """Zstd document member: peak < 64 MiB; lying/unverifiable never yields text."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    if kind == "docx":
        members = _docx_members(tmp_path)
    elif kind == "odt":
        members = _odt_members()
    else:
        members = _xlsx_members(tmp_path)
        # sharedStrings may be absent in a minimal workbook; fall back to sheet.
        if not any(m["name"] == target for m in members):
            target = next(
                m["name"] for m in members if m["name"].startswith("xl/worksheets/")
            )
    for m in members:
        if m["name"] == target:
            zeros = _ZEROS if lying else 0
            m.update(_zstd_entry(target, m["data"], zeros))
            break
    else:
        pytest.fail(f"target {target} missing from {kind}")
    _build_zip(data_dir / f"doc.{kind}", members)
    db, peak = _run_with_peak(tmp_path, data_dir, f'  extensions: [".{kind}"]\n')
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB"
    if lying:
        # Budget overrun or unverifiable: refuse — no partial text.
        assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
            [f.get("file_name") for f in db.findings],
            db.failures,
        )
        if _HAS_ZSTD_DECODE:
            assert any(
                r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and target in d
                for _, r, d in db.failures
            ), db.failures
        else:
            assert any(target in d for _, _, d in db.failures), db.failures
        return
    if _HAS_ZSTD_DECODE:
        # Honest zstd we can verify: bounded decode, document may yield CPF.
        assert any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
            [f.get("file_name") for f in db.findings],
            db.failures,
        )
        return
    # No decoder: unverifiable → refuse after recording.
    assert any(
        r == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR and target in d
        for _, r, d in db.failures
    ), db.failures
    assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        db.findings,
        db.failures,
    )


@pytest.mark.parametrize("lying", [False, True], ids=["honest", "lying"])
def test_zip_zstd_member_bounded_and_honest_yields_cpf(tmp_path, lying):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    entry = _zstd_entry("secret.txt", _CPF.encode(), _ZEROS if lying else 0)
    _build_zip(data_dir / "outer.zip", [entry])
    db, peak = _run_with_peak(tmp_path, data_dir, "  scan_compressed: true\n")
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB"
    if lying:
        if _HAS_ZSTD_DECODE:
            assert any(
                r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and "secret.txt" in d
                for _, r, d in db.failures
            ), db.failures
        else:
            assert any("secret.txt" in d for _, _, d in db.failures), db.failures
        return
    if not _HAS_ZSTD_DECODE:
        pytest.skip("compression.zstd unavailable; honest zstd decode needs 3.14+")
    names = [f.get("file_name") for f in db.findings]
    assert "outer.zip|secret.txt" in names, (names, db.failures)


def test_document_unsupported_method_refuses_file_after_recording_all(tmp_path):
    """Method our decoder does not support → refuse document; walk every member."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members = _docx_members(tmp_path)
    # Flip document.xml to an unknown method; keep another member readable.
    for m in members:
        if m["name"] == "word/document.xml":
            m["method"] = 99  # not implemented by zipfile or our decoder
            m["raw_payload"] = zlib.compress(m["data"])[2:-4]  # raw deflate bytes
            break
    # Extra trailing member so the walk has something after the bad one.
    members.append({"name": "word/extra.txt", "data": b"extra"})
    _build_zip(data_dir / "doc.docx", members)
    db, peak = _run_with_peak(tmp_path, data_dir, '  extensions: [".docx"]\n')
    assert peak < _PEAK_LIMIT
    assert any("word/document.xml" in d for _, _, d in db.failures), db.failures
    assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        db.findings,
        db.failures,
    )


def test_zip_method_matrix_every_zipfile_method_plus_unknown(tmp_path):
    """Every compress method zipfile exposes, plus one unknown, stays bounded."""
    methods = sorted(
        {
            getattr(zipfile, n)
            for n in dir(zipfile)
            if n.startswith("ZIP_")
            and isinstance(getattr(zipfile, n), int)
            and n
            not in (
                "ZIP_FILECOUNT_LIMIT",
                "ZIP_MAX_COMMENT",
            )
        }
        | {99}
    )
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    entries = []
    for i, method in enumerate(methods):
        name = f"m{method}_{i}.txt"
        data = f"{_CPF}-{method}".encode()
        if method == ZIP_ZSTANDARD:
            entries.append(_zstd_entry(name, data))
        elif method in (
            zipfile.ZIP_STORED,
            zipfile.ZIP_DEFLATED,
            zipfile.ZIP_BZIP2,
            zipfile.ZIP_LZMA,
        ):
            entries.append({"name": name, "data": data, "method": method})
        else:
            entries.append(
                {
                    "name": name,
                    "data": data,
                    "method": method,
                    "raw_payload": data,  # undecodable; must not blow up
                }
            )
    _build_zip(data_dir / "matrix.zip", entries)
    db, peak = _run_with_peak(tmp_path, data_dir, "  scan_compressed: true\n")
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB"
    # At least the stdlib methods we decode must yield CPF when honest.
    for method in (
        zipfile.ZIP_STORED,
        zipfile.ZIP_DEFLATED,
        zipfile.ZIP_BZIP2,
        zipfile.ZIP_LZMA,
    ):
        assert any(
            (f.get("file_name") or "").startswith(f"matrix.zip|m{method}_")
            and f.get("pattern_detected") == "LGPD_CPF"
            for f in db.findings
        ), (method, [f.get("file_name") for f in db.findings], db.failures)
    if _HAS_ZSTD_DECODE:
        assert any(
            (f.get("file_name") or "").startswith(f"matrix.zip|m{ZIP_ZSTANDARD}_")
            and f.get("pattern_detected") == "LGPD_CPF"
            for f in db.findings
        ), db.findings
    assert any("m99_" in d for _, _, d in db.failures), db.failures


# --- Blocker 16: LZMA dict_size -----------------------------------------------


def _lzma_payload(
    visible: bytes,
    zeros: int = 0,
    *,
    dict_size: int = 1 << 20,
    compress_dict_size: int | None = None,
) -> bytes:
    """ZIP-LZMA payload; *dict_size* is what the header declares (may lie)."""
    import lzma

    lc, lp, pb = 3, 0, 2
    # Compress with a legal dict; the ZIP props may claim a huge *dict_size*.
    enc_dict = (
        compress_dict_size
        if compress_dict_size is not None
        else min(dict_size, 1 << 20)
    )
    comp = lzma.LZMACompressor(
        lzma.FORMAT_RAW,
        filters=[
            {
                "id": lzma.FILTER_LZMA1,
                "dict_size": enc_dict,
                "lc": lc,
                "lp": lp,
                "pb": pb,
            }
        ],
    )
    header = struct.pack("<BBHBI", 9, 20, 5, (pb * 5 + lp) * 9 + lc, dict_size)
    out = [header, comp.compress(visible)]
    block = bytes(1 << 20)
    left = zeros
    while left > 0:
        n = min(left, len(block))
        out.append(comp.compress(block[:n]))
        left -= n
    out.append(comp.flush())
    return b"".join(out)


_HUGE_DICT = (4 * 1024 * 1024 * 1024) - 1  # ~4 GiB (uint32 max for ZIP-LZMA props)


@pytest.mark.parametrize("kind", ["zip", "docx", "epub"])
@pytest.mark.parametrize("lying", [False, True], ids=["honest", "lying"])
def test_lzma_huge_dict_stays_under_peak(tmp_path, kind, lying):
    """4 GiB LZMA dict_size must not reserve multi-GiB; lying stays budget failure."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    zeros = _ZEROS if lying else 0
    if kind == "zip":
        payload = _CPF.encode()
        name = "secret.txt"
        _build_zip(
            data_dir / "outer.zip",
            [
                {
                    "name": name,
                    "data": payload,
                    "method": zipfile.ZIP_LZMA,
                    "zeros": zeros,
                    "raw_payload": _lzma_payload(
                        payload,
                        zeros,
                        dict_size=_HUGE_DICT,
                        compress_dict_size=1 << 16,
                    ),
                }
            ],
        )
        yaml = "  scan_compressed: true\n"
    elif kind == "docx":
        members = _docx_members(tmp_path)
        name = "word/document.xml"
        for m in members:
            if m["name"] == name:
                m["method"] = zipfile.ZIP_LZMA
                m["zeros"] = zeros
                m["raw_payload"] = _lzma_payload(
                    m["data"],
                    zeros,
                    dict_size=_HUGE_DICT,
                    compress_dict_size=1 << 16,
                )
        _build_zip(data_dir / "doc.docx", members)
        yaml = '  extensions: [".docx"]\n'
    else:
        name = "OEBPS/ch1.xhtml"
        body = f"<html><body><p>{_CPF}</p></body></html>".encode()
        _build_zip(
            data_dir / "book.epub",
            [
                {
                    "name": "mimetype",
                    "data": b"application/epub+zip",
                    "method": zipfile.ZIP_STORED,
                },
                {
                    "name": name,
                    "data": body,
                    "method": zipfile.ZIP_LZMA,
                    "zeros": zeros,
                    "raw_payload": _lzma_payload(
                        body,
                        zeros,
                        dict_size=_HUGE_DICT,
                        compress_dict_size=1 << 16,
                    ),
                },
            ],
        )
        yaml = '  extensions: [".epub"]\n'

    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB ({kind}, lying={lying})"
    if lying:
        # Zip path: budget. Document path: budget or refuse for huge dict.
        assert any(name in d for _, _, d in db.failures), db.failures
        if kind == "zip":
            assert any(
                r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and name in d
                for _, r, d in db.failures
            ), db.failures
        assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
            db.findings,
            db.failures,
        )
        return
    if kind == "zip":
        assert any(
            f.get("file_name") == "outer.zip|secret.txt"
            and f.get("pattern_detected") == "LGPD_CPF"
            for f in db.findings
        ), (db.findings, db.failures)
        return
    # Document / EPUB: dict above ceiling → refuse (no CPF from that member).
    assert any(name in d for _, _, d in db.failures), db.failures
    assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        db.findings,
        db.failures,
    )


def test_document_encrypted_member_is_recorded(tmp_path):
    """S17: ZIP-encrypted document member must not be skipped silently."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members = _docx_members(tmp_path)
    for m in members:
        if m["name"] == "word/document.xml":
            m["password"] = b"secret"
            break
    _build_zip(data_dir / "doc.docx", members)
    db, peak = _run_with_peak(tmp_path, data_dir, '  extensions: [".docx"]\n')
    assert peak < _PEAK_LIMIT
    assert any(
        r == SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD and "word/document.xml" in d
        for _, r, d in db.failures
    ), db.failures
