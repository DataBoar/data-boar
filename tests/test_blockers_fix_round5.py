"""Fifth review round of PR #2569 (review 6340860434, item 15, defect class).

Any error while decompressing one ZIP member must record a scan failure and move
on to the next member; it must never switch off the bounded pre-check for the
rest of the document, nor drop content silently. Matrix: the corrupted member's
method {stored, deflate, bzip2, lzma} x its position {before, after the target}
x the container {.docx, .odt, .pptx, .docx inside a .zip} x the target
{honest member with a CPF, lying member that inflates 200 MiB}.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from core.archives import SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
from tests.test_blockers_fix_round4 import (
    _CPF,
    _PEAK_LIMIT,
    _ZEROS,
    _build_zip,
    _compress,
    _docx_members,
    _odt_members,
    _run_with_peak,
)

_METHODS = {
    "stored": zipfile.ZIP_STORED,
    "deflate": zipfile.ZIP_DEFLATED,
    "bzip2": zipfile.ZIP_BZIP2,
    "lzma": zipfile.ZIP_LZMA,
}


def _corrupted_entry(name: str, method: int) -> dict:
    """A member whose stream fails: a flipped byte in the middle of the payload
    (decoder error or CRC mismatch, depending on the method)."""
    visible = b"<x>" + b"filler text " * 400 + b"</x>"
    payload = bytearray(_compress(method, visible, 0))
    mid = len(payload) // 2
    for i in range(mid, min(mid + 8, len(payload))):
        payload[i] ^= 0xFF
    return {
        "name": name,
        "data": visible,
        "method": method,
        "raw_payload": bytes(payload),
    }


def _pptx_members(cpf_slide: str) -> list[dict]:
    return [{"name": cpf_slide, "data": f"<p:sld><a:t>{_CPF}</a:t></p:sld>".encode()}]


def _container_members(tmp_path: Path, kind: str) -> tuple[list[dict], str, str]:
    """Return (members, target member name, corrupted member name)."""
    if kind in ("docx", "docx_in_zip"):
        return _docx_members(tmp_path), "word/document.xml", "word/extra.bin"
    if kind == "odt":
        return _odt_members(), "content.xml", "extra.bin"
    target = "ppt/slides/slide2.xml"
    return _pptx_members(target), target, "ppt/slides/slide1.xml"


def _build_case(tmp_path, kind, method, position, lying) -> tuple[Path, str, str, str]:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members, target, bad_name = _container_members(tmp_path, kind)
    if lying:
        for m in members:
            if m["name"] == target:
                m["zeros"] = _ZEROS
    bad = _corrupted_entry(bad_name, method)
    idx = next(i for i, m in enumerate(members) if m["name"] == target)
    members.insert(idx if position == "before" else idx + 1, bad)
    ext = "docx" if kind == "docx_in_zip" else kind
    doc = _build_zip(data_dir / f"doc.{ext}", members)
    yaml = '  extensions: [".docx", ".odt", ".pptx"]\n'
    if kind == "docx_in_zip":
        with zipfile.ZipFile(data_dir / "outer.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.write(doc, "inner/doc.docx")
        doc.unlink()
        yaml += "  scan_compressed: true\n"
    return data_dir, yaml, target, bad_name


@pytest.mark.parametrize("kind", ["docx", "odt", "pptx", "docx_in_zip"])
@pytest.mark.parametrize("position", ["before", "after"])
@pytest.mark.parametrize("method", sorted(_METHODS))
@pytest.mark.parametrize("lying", [False, True], ids=["honest", "lying"])
def test_corrupted_member_records_failure_and_checks_the_rest(
    tmp_path, kind, position, method, lying
):
    data_dir, yaml, target, bad_name = _build_case(
        tmp_path, kind, _METHODS[method], position, lying
    )
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)

    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB"
    # The corrupted member is recorded whenever the check reaches it. A lying
    # target before it already rejects the whole file (fail-closed, recorded
    # below), so members after it are not read at all.
    if not (lying and position == "after"):
        assert any(bad_name in d for _, _, d in db.failures), (
            "corrupted member must be recorded, never dropped silently",
            db.failures,
        )
    if lying:
        assert any(
            r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and target in d
            for _, r, d in db.failures
        ), db.failures
    else:
        cpf = [f for f in db.findings if f.get("pattern_detected") == "LGPD_CPF"]
        assert cpf, ([f.get("file_name") for f in db.findings], db.failures)


@pytest.mark.parametrize("method", sorted(_METHODS))
@pytest.mark.parametrize("lying", [False, True], ids=["honest", "lying"])
def test_epub_corrupted_chapter_records_failure_and_reads_the_rest(
    tmp_path, method, lying
):
    """The EPUB reader is a ZIP member reader too: same rule, same bounds."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    target = {
        "name": "OEBPS/ch2.xhtml",
        "data": f"<html><body><p>{_CPF}</p></body></html>".encode(),
    }
    if lying:
        target["zeros"] = _ZEROS
    _build_zip(
        data_dir / "book.epub",
        [
            {
                "name": "mimetype",
                "data": b"application/epub+zip",
                "method": zipfile.ZIP_STORED,
            },
            _corrupted_entry("OEBPS/ch1.xhtml", _METHODS[method]),
            target,
        ],
    )
    db, peak = _run_with_peak(tmp_path, data_dir, '  extensions: [".epub"]\n')
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB"
    assert any("OEBPS/ch1.xhtml" in d for _, _, d in db.failures), db.failures
    if lying:
        assert any(
            r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and "OEBPS/ch2.xhtml" in d
            for _, r, d in db.failures
        ), db.failures
    else:
        assert any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
            [f.get("file_name") for f in db.findings],
            db.failures,
        )
