"""Tests for the third review round of PR #2569 (blockers 4, 10, 12, 13, 14).

PDF Form XObject walk: cycles, depth and count caps, indirect ``/Resources`` on
nested forms. Archives: nested tar family inside zip/7z/tar, ``extensions``
honoured for documents inside archives, corrupted zip members.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tarfile
import zipfile
import zlib
from io import BytesIO
from pathlib import Path
from typing import Literal

import pytest

from config.loader import load_config
from connectors.filesystem_connector import FilesystemConnector
from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
)
from core.scanner import DataScanner

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CPF = "CPF 529.982.247-25"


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


_SUBPROCESS_SCRIPT = r"""
import json, sys
from connectors.filesystem_connector import FilesystemConnector
from core.scanner import DataScanner

class DB:
    def __init__(self):
        self.failures, self.findings = [], []
    def save_failure(self, t, r, d):
        self.failures.append([r, d])
    def save_finding(self, *a, **k):
        self.findings.append([k.get("file_name", ""), k.get("pattern_detected", "")])

db = DB()
FilesystemConnector(
    {"name": "FS", "type": "filesystem", "path": sys.argv[1], "recursive": True,
     "file_scan": {"scan_compressed": True, "max_inner_size": 10_000_000}},
    DataScanner(), db, extensions=[".pdf"], scan_sqlite_as_db=False,
    sample_limit=5000, file_passwords={},
).run()
print(json.dumps({"failures": db.failures, "findings": db.findings}))
"""


def _scan_pdf_dir_with_timeout(data_dir: Path, timeout: float = 20.0) -> dict:
    """Run the connector in a child process so a hang fails the test, not the suite."""
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _SUBPROCESS_SCRIPT, str(data_dir)],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"PDF scan did not finish within {timeout} s")
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


# --- PDF helpers -------------------------------------------------------------


def _form(content: bytes = b""):
    from pypdf.generic import ArrayObject, NameObject, NumberObject, StreamObject

    form = StreamObject()
    form._data = zlib.compress(content)
    form[NameObject("/Filter")] = NameObject("/FlateDecode")
    form[NameObject("/Length")] = NumberObject(len(form._data))
    form[NameObject("/Type")] = NameObject("/XObject")
    form[NameObject("/Subtype")] = NameObject("/Form")
    form[NameObject("/BBox")] = ArrayObject(
        [NumberObject(0), NumberObject(0), NumberObject(50), NumberObject(50)]
    )
    return form


def _xobject_resources(entries: dict):
    from pypdf.generic import DictionaryObject, NameObject

    xobjects = DictionaryObject()
    for name, ref in entries.items():
        xobjects[NameObject(name)] = ref
    res = DictionaryObject()
    res[NameObject("/XObject")] = xobjects
    return res


def _write_pdf_with_cpf_page(pdf_path: Path, writer, page_xobjects: dict) -> Path:
    """Page with the CPF as text, page /Resources holding *page_xobjects*."""
    from pypdf.generic import DictionaryObject, NameObject, StreamObject

    page = writer.pages[0]
    resources = _xobject_resources(page_xobjects)
    font = DictionaryObject()
    font[NameObject("/Type")] = NameObject("/Font")
    font[NameObject("/Subtype")] = NameObject("/Type1")
    font[NameObject("/BaseFont")] = NameObject("/Helvetica")
    resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
    page[NameObject("/Resources")] = resources
    contents = StreamObject()
    contents._data = f"BT /F1 12 Tf 72 700 Td ({_CPF}) Tj ET".encode()
    page[NameObject("/Contents")] = writer._add_object(contents)
    with open(pdf_path, "wb") as f:
        writer.write(f)
    return pdf_path


def _new_writer():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    return writer


def _make_pdf_self_referencing_form(data_dir: Path) -> Path:
    """Form whose /Resources references the form itself twice (cycle)."""
    from pypdf.generic import NameObject

    writer = _new_writer()
    form = _form()
    ref = writer._add_object(form)
    form[NameObject("/Resources")] = _xobject_resources({"/A": ref, "/B": ref})
    return _write_pdf_with_cpf_page(data_dir / "cycle.pdf", writer, {"/Fm": ref})


def _make_pdf_form_graph(data_dir: Path, levels: int, fanout: int) -> Path:
    """Chain of *levels* forms; each one references the next *fanout* times."""
    from pypdf.generic import NameObject

    writer = _new_writer()
    forms = [_form() for _ in range(levels)]
    refs = [writer._add_object(f) for f in forms]
    for i in range(levels - 1):
        forms[i][NameObject("/Resources")] = _xobject_resources(
            {f"/R{k}": refs[i + 1] for k in range(fanout)}
        )
    name = f"graph_{levels}_{fanout}.pdf"
    return _write_pdf_with_cpf_page(data_dir / name, writer, {"/F0": refs[0]})


def _make_pdf_many_sibling_forms(data_dir: Path, count: int) -> Path:
    writer = _new_writer()
    refs = {f"/S{i}": writer._add_object(_form(b"q Q")) for i in range(count)}
    return _write_pdf_with_cpf_page(data_dir / f"siblings_{count}.pdf", writer, refs)


def _make_pdf_nested_form_indirect_resources(data_dir: Path) -> Path:
    """Small outer form whose /Resources is an indirect object; inner form is 11 MB."""
    from pypdf.generic import NameObject

    writer = _new_writer()
    inner = _form(b"A" * 11_000_000)
    inner_ref = writer._add_object(inner)
    outer = _form(b"q Q")
    outer_resources_ref = writer._add_object(
        _xobject_resources({"/InnerForm": inner_ref})
    )
    outer[NameObject("/Resources")] = outer_resources_ref
    outer_ref = writer._add_object(outer)
    return _write_pdf_with_cpf_page(
        data_dir / "nested_indirect.pdf", writer, {"/OuterForm": outer_ref}
    )


def _make_pdf_indirect_xobject_dict_over_limit(data_dir: Path) -> Path:
    """Page /Resources and its /XObject dict are both indirect; the form is 11 MB."""
    from pypdf.generic import DictionaryObject, NameObject

    writer = _new_writer()
    form_ref = writer._add_object(_form(b"A" * 11_000_000))
    pdf_path = _write_pdf_with_cpf_page(
        data_dir / "indirect_xobject.pdf", writer, {"/Big": form_ref}
    )
    page = writer.pages[0]
    resources = page["/Resources"]
    assert isinstance(resources, DictionaryObject)
    resources[NameObject("/XObject")] = writer._add_object(resources["/XObject"])
    page[NameObject("/Resources")] = writer._add_object(resources)
    with open(pdf_path, "wb") as f:
        writer.write(f)
    return pdf_path


# --- Blocker 12: Form XObject cycle / exponential graph ---------------------


def test_pdf_self_referencing_form_terminates_and_finds_cpf(tmp_path):
    """Blocker 12: a ~1 KB PDF whose form references itself must not hang the scan."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    pdf = _make_pdf_self_referencing_form(data_dir)
    assert pdf.stat().st_size < 2000
    out = _scan_pdf_dir_with_timeout(data_dir)
    assert ["cycle.pdf", "LGPD_CPF"] in out["findings"], out


def test_pdf_form_graph_24_levels_fanout_2_terminates(tmp_path):
    """Blocker 12: 24 levels, each form referencing the next twice, stays linear."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_pdf_form_graph(data_dir, levels=24, fanout=2)
    out = _scan_pdf_dir_with_timeout(data_dir)
    assert ["graph_24_2.pdf", "LGPD_CPF"] in out["findings"], out


def test_pdf_form_chain_over_depth_cap_records_failure(tmp_path):
    """Blocker 12: a chain deeper than the form depth cap records a budget failure."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_pdf_form_graph(data_dir, levels=80, fanout=1)
    out = _scan_pdf_dir_with_timeout(data_dir)
    budget = [
        d
        for r, d in out["failures"]
        if r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and "depth" in d
    ]
    assert budget, out


def test_pdf_form_count_over_cap_records_failure(tmp_path):
    """Blocker 12: more forms than the form count cap records a budget failure."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_pdf_many_sibling_forms(data_dir, count=1200)
    out = _scan_pdf_dir_with_timeout(data_dir)
    budget = [
        d
        for r, d in out["failures"]
        if r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and "count" in d
    ]
    assert budget, out


# --- Blocker 4: nested form with indirect /Resources -------------------------


def test_pdf_nested_form_with_indirect_resources_records_failure(tmp_path):
    """Blocker 4: outer form small, /Resources indirect, inner form over the limit."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_pdf_nested_form_indirect_resources(data_dir)
    out = _scan_pdf_dir_with_timeout(data_dir, timeout=60.0)
    budget = [
        d
        for r, d in out["failures"]
        if r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
        and "form_xobject:/OuterForm/InnerForm" in d
    ]
    assert budget, out


# --- Blocker 10: tar family nested inside zip / 7z / tar ---------------------


def _open_tar_writer(
    buf: BytesIO, compression: Literal["", "gz", "bz2", "xz"]
) -> tarfile.TarFile:
    if compression == "gz":
        return tarfile.open(fileobj=buf, mode="w:gz")
    if compression == "bz2":
        return tarfile.open(fileobj=buf, mode="w:bz2")
    if compression == "xz":
        return tarfile.open(fileobj=buf, mode="w:xz")
    return tarfile.open(fileobj=buf, mode="w")


def _tar_bytes(compression: Literal["", "gz", "bz2", "xz"]) -> bytes:
    buf = BytesIO()
    content = f"{_CPF}\n".encode()
    with _open_tar_writer(buf, compression) as tar:
        info = tarfile.TarInfo(name="secret.txt")
        info.size = len(content)
        tar.addfile(info, BytesIO(content))
    return buf.getvalue()


def _zip_bytes() -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", _CPF)
    return buf.getvalue()


_INNER = {
    "inner.zip": _zip_bytes,
    "inner.tar": lambda: _tar_bytes(""),
    "inner.tar.gz": lambda: _tar_bytes("gz"),
    "inner.tgz": lambda: _tar_bytes("gz"),
    "inner.tar.bz2": lambda: _tar_bytes("bz2"),
    "inner.tbz2": lambda: _tar_bytes("bz2"),
    "inner.tar.xz": lambda: _tar_bytes("xz"),
    "inner.txz": lambda: _tar_bytes("xz"),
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


@pytest.mark.parametrize("outer_kind", ["zip", "7z", "tar"])
@pytest.mark.parametrize("inner_name", sorted(_INNER))
def test_nested_archive_matrix_from_load_config(tmp_path, outer_kind, inner_name):
    """Blocker 10: every outer/inner pair is opened, with the full nested file_name."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    outer = _write_outer(data_dir, outer_kind, {inner_name: _INNER[inner_name]()})
    db = _run_from_config(tmp_path, data_dir, "  scan_compressed: true\n")
    expected = f"{outer}|{inner_name}|secret.txt"
    hits = [
        f
        for f in db.findings
        if f.get("file_name") == expected and f.get("pattern_detected") == "LGPD_CPF"
    ]
    assert hits, (expected, [f.get("file_name") for f in db.findings], db.failures)


# --- Blocker 13: documents inside archives honour `extensions` ---------------


def _docx_bytes(tmp_path: Path) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph(_CPF)
    p = tmp_path / "src.docx"
    doc.save(str(p))
    data = p.read_bytes()
    p.unlink()
    return data


@pytest.mark.parametrize("max_depth", [0, 3])
@pytest.mark.parametrize("outer_kind", ["zip", "7z", "tar"])
def test_document_in_archive_respects_extensions(tmp_path, outer_kind, max_depth):
    """Blocker 13: with extensions [.txt], a .docx inside an archive is not read."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    docx = _docx_bytes(tmp_path)
    outer = _write_outer(
        data_dir, outer_kind, {"a.docx": docx, "control.txt": _CPF.encode()}
    )
    db = _run_from_config(
        tmp_path,
        data_dir,
        f'  scan_compressed: true\n  max_depth: {max_depth}\n  extensions: [".txt"]\n',
    )
    names = [f.get("file_name") for f in db.findings]
    assert f"{outer}|control.txt" in names, (names, db.failures)
    assert not [n for n in names if n and n.endswith("a.docx")], names


# --- Blocker 14: corrupted zip member must not crash the scan ----------------


def _make_zip_with_corrupted_member(data_dir: Path) -> Path:
    path = data_dir / "outer.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("blob.bin", b"x" * 5000)
        z.writestr("secret.txt", _CPF)
    raw = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as z:
        info = z.getinfo("blob.bin")
    name_len = int.from_bytes(
        raw[info.header_offset + 26 : info.header_offset + 28], "little"
    )
    extra_len = int.from_bytes(
        raw[info.header_offset + 28 : info.header_offset + 30], "little"
    )
    start = info.header_offset + 30 + name_len + extra_len
    raw[start : start + 4] = b"\xff\xff\xff\xff"  # invalid deflate block type
    path.write_bytes(bytes(raw))
    with zipfile.ZipFile(path) as z, pytest.raises(zlib.error):
        z.read("blob.bin")
    return path


@pytest.mark.parametrize(
    "extensions", ['[".txt"]', '[".txt", ".bin"]'], ids=["unselected", "selected"]
)
def test_corrupted_zip_member_records_failure_and_continues(tmp_path, extensions):
    """Blocker 14: zlib.error on one member is recorded; the other member is scanned."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_zip_with_corrupted_member(data_dir)
    db = _run_from_config(
        tmp_path,
        data_dir,
        f"  scan_compressed: true\n  extensions: {extensions}\n",
    )
    names = [f.get("file_name") for f in db.findings]
    assert "outer.zip|secret.txt" in names, (names, db.failures)
    read_errors = [
        d
        for _, r, d in db.failures
        if r == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR and "blob.bin" in d
    ]
    assert read_errors, db.failures


def test_pdf_indirect_xobject_dict_over_limit_records_failure(tmp_path):
    """Blocker 4 (USAGE claim): indirect page /Resources and /XObject are resolved."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _make_pdf_indirect_xobject_dict_over_limit(data_dir)
    out = _scan_pdf_dir_with_timeout(data_dir, timeout=60.0)
    budget = [
        d
        for r, d in out["failures"]
        if r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED and "form_xobject:/Big" in d
    ]
    assert budget, out


# --- Blocker 14 (tar branch): corrupted compressed tar must be reported -----


def _corrupt(data: bytes, variant: str) -> bytes:
    if variant == "truncated":
        return data[: len(data) // 2]
    raw = bytearray(data)
    mid = len(raw) // 2
    raw[mid : mid + 16] = b"\xff" * 16
    return bytes(raw)


def _multi_member_tar(compression: Literal["gz", "xz"]) -> bytes:
    buf = BytesIO()
    with _open_tar_writer(buf, compression) as tar:
        for i in range(3):
            content = (f"{_CPF} line {i}\n" * 2000).encode()
            info = tarfile.TarInfo(name=f"f{i}.txt")
            info.size = len(content)
            tar.addfile(info, BytesIO(content))
    return buf.getvalue()


@pytest.mark.parametrize("variant", ["truncated", "garbled"])
@pytest.mark.parametrize("compression", ["gz", "xz"])
@pytest.mark.parametrize("outer_kind", ["zip", "tar"])
def test_corrupted_nested_compressed_tar_records_failure(
    tmp_path, outer_kind, compression, variant
):
    """A corrupted inner .tar.gz/.tar.xz records archive_read_error; the scan goes on."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    inner_name = f"inner.tar.{compression}"
    bad = _corrupt(_multi_member_tar(compression), variant)
    outer = _write_outer(
        data_dir, outer_kind, {inner_name: bad, "secret.txt": _CPF.encode()}
    )
    db = _run_from_config(
        tmp_path, data_dir, '  scan_compressed: true\n  extensions: [".txt"]\n'
    )
    names = [f.get("file_name") for f in db.findings]
    assert f"{outer}|secret.txt" in names, (names, db.failures)
    read_errors = [
        d for _, r, d in db.failures if r == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
    ]
    assert read_errors, (names, db.failures)


@pytest.mark.parametrize("variant", ["truncated", "garbled"])
def test_corrupted_top_level_tar_gz_records_failure(tmp_path, variant):
    """A corrupted top-level .tar.gz records archive_read_error instead of silence."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "outer.tar.gz").write_bytes(_corrupt(_multi_member_tar("gz"), variant))
    db = _run_from_config(
        tmp_path, data_dir, '  scan_compressed: true\n  extensions: [".txt"]\n'
    )
    read_errors = [
        d for _, r, d in db.failures if r == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
    ]
    assert read_errors, db.failures


# --- Security review: the compressed-tar integrity pass must honour budgets --


class _ZeroReader(BytesIO):
    """File-like source of *n* zero bytes without holding them in memory."""

    def __init__(self, n: int) -> None:
        super().__init__()
        self._left = n

    def read(self, size: int | None = -1) -> bytes:
        k = self._left if size is None or size < 0 else min(size, self._left)
        self._left -= k
        return bytes(k)


def test_tar_gz_bomb_integrity_pass_stops_at_budget(tmp_path, monkeypatch):
    """A 200 MiB-of-zeros .tar.gz (~200 KB) must not be inflated past the budget."""
    import gzip

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    size = 200 * 1024 * 1024
    with tarfile.open(data_dir / "bomb.tar.gz", "w:gz", compresslevel=9) as tar:
        info = tarfile.TarInfo(name="zeros.txt")
        info.size = size
        tar.addfile(info, _ZeroReader(size))
    compressed = (data_dir / "bomb.tar.gz").stat().st_size
    budget = compressed * 200  # default max_expansion_ratio

    inflated = [0]
    original_read = gzip.GzipFile.read

    def counting_read(self, *args, **kwargs):
        data = original_read(self, *args, **kwargs)
        inflated[0] += len(data)
        return data

    monkeypatch.setattr(gzip.GzipFile, "read", counting_read)
    db = _run_from_config(
        tmp_path, data_dir, '  scan_compressed: true\n  extensions: [".txt"]\n'
    )
    assert inflated[0] <= budget + 2 * 1024 * 1024, (inflated[0], budget)
    assert [
        d for _, r, d in db.failures if r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ], db.failures
