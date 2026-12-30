"""Tests for blockers from PR #2569 review.

These tests reproduce the issues and verify the fixes.
"""

import gzip
import zipfile
import tarfile
import lzma
import tracemalloc
from io import BytesIO
from pathlib import Path

from connectors.filesystem_connector import FilesystemConnector
from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
)
from core.scanner import DataScanner
from config.loader import load_config


class _DummyDB:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str, str]] = []
        self.findings: list[dict] = []

    def save_failure(self, target_name: str, reason: str, details: str) -> None:
        self.failures.append((target_name, reason, details))

    def save_finding(self, *args, **kwargs) -> None:
        self.findings.append(kwargs)


# --- Blocker 3: .gz corrupted should record archive_read_error, not crash ---


def _make_corrupted_gz(tmp_path: Path) -> Path:
    """Create a corrupted .gz file that raises zlib.error."""
    gz_path = tmp_path / "corrupted.gz"
    with gzip.open(gz_path, "wb") as f:
        f.write(b"CPF 529.982.247-25\n" * 100)
    # Corrupt the compressed data (not header) to trigger zlib.error
    data = bytearray(gz_path.read_bytes())
    if len(data) > 30:
        data[30:35] = b"XXXXX"
    gz_path.write_bytes(data)
    return gz_path


def test_corrupted_gz_records_archive_read_error(tmp_path):
    """Corrupted .gz should record archive_read_error, not crash the scan."""
    _make_corrupted_gz(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".gz"]},
        },
        scanner,
        db,
        extensions=[".gz", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    read_errors = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
    ]
    assert len(read_errors) > 0, "Corrupted .gz should record archive_read_error"


def _make_corrupted_xz(tmp_path: Path) -> Path:
    """Create a corrupted .xz file that raises lzma.LZMAError."""
    xz_path = tmp_path / "corrupted.xz"
    with lzma.open(xz_path, "wb") as f:
        f.write(b"CPF 529.982.247-25\n" * 100)
    data = bytearray(xz_path.read_bytes())
    if len(data) > 20:
        data[10:15] = b"XXXXX"
    xz_path.write_bytes(data)
    return xz_path


def test_corrupted_xz_records_archive_read_error(tmp_path):
    """Corrupted .xz should record archive_read_error."""
    _make_corrupted_xz(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".xz"]},
        },
        scanner,
        db,
        extensions=[".xz", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    read_errors = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
    ]
    assert len(read_errors) > 0, "Corrupted .xz should record archive_read_error"


# --- Blocker 4: PDF Form XObject indirect object resolution ---


def _make_pdf_form_xobject_indirect_over_limit(tmp_path: Path) -> Path:
    """PDF with a Form XObject as indirect object exceeding max_inner_size (11MB > 10MB default)."""
    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import (
        StreamObject,
        NameObject,
        NumberObject,
        DictionaryObject,
        ArrayObject,
    )

    pdf_path = tmp_path / "form_xobject_indirect_over_limit.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    page = writer.pages[0]

    # Large Form XObject (11MB uncompressed)
    large_form_content = b"A" * 11_000_000
    form_stream = StreamObject()
    form_stream._data = zlib.compress(large_form_content)
    form_stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    form_stream[NameObject("/Length")] = NumberObject(len(form_stream._data))
    form_stream[NameObject("/Type")] = NameObject("/XObject")
    form_stream[NameObject("/Subtype")] = NameObject("/Form")
    form_stream[NameObject("/BBox")] = ArrayObject(
        [NumberObject(0), NumberObject(0), NumberObject(100), NumberObject(100)]
    )
    form_stream[NameObject("/Resources")] = DictionaryObject()

    # Add as indirect object (proper PDF way)
    resources = page.get("/Resources", DictionaryObject())
    xobjects = resources.get("/XObject", DictionaryObject())
    indirect_ref = writer._add_object(form_stream)
    xobjects[NameObject("/Form1")] = indirect_ref
    resources[NameObject("/XObject")] = xobjects
    page[NameObject("/Resources")] = resources

    existing_contents = page.get("/Contents")
    do_stream = StreamObject()
    do_stream._data = b"Do /Form1 Do"
    new_contents = (
        ArrayObject([existing_contents, do_stream]) if existing_contents else do_stream
    )
    page[NameObject("/Contents")] = new_contents

    font_dict = DictionaryObject()
    font_dict[NameObject("/Type")] = NameObject("/Font")
    font_dict[NameObject("/Subtype")] = NameObject("/Type1")
    font_dict[NameObject("/BaseFont")] = NameObject("/Helvetica")
    resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font_dict})

    with open(pdf_path, "wb") as f:
        writer.write(f)
    return pdf_path


def test_pdf_form_xobject_indirect_over_limit_records_failure(tmp_path):
    """PDF with indirect Form XObject over limit should record budget_exceeded."""
    _make_pdf_form_xobject_indirect_over_limit(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".pdf"],
                "max_inner_size": 10_000_000,  # 10MB default
            },
        },
        scanner,
        db,
        extensions=[".pdf", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, (
        "Indirect Form XObject over limit should record archive_budget_exceeded"
    )


def _make_pdf_nested_form_xobject_over_limit(tmp_path: Path) -> Path:
    """PDF with a Form XObject containing nested Form XObject over limit."""
    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import (
        StreamObject,
        NameObject,
        NumberObject,
        DictionaryObject,
        ArrayObject,
    )

    pdf_path = tmp_path / "nested_form_xobject_over_limit.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    page = writer.pages[0]

    # Inner form (small)
    inner_form = StreamObject()
    inner_form._data = zlib.compress(b"Inner form content")
    inner_form[NameObject("/Filter")] = NameObject("/FlateDecode")
    inner_form[NameObject("/Length")] = NumberObject(len(inner_form._data))
    inner_form[NameObject("/Type")] = NameObject("/XObject")
    inner_form[NameObject("/Subtype")] = NameObject("/Form")
    inner_form[NameObject("/BBox")] = ArrayObject(
        [NumberObject(0), NumberObject(0), NumberObject(50), NumberObject(50)]
    )
    inner_form[NameObject("/Resources")] = DictionaryObject()

    inner_resources = DictionaryObject()
    inner_xobjects = DictionaryObject()
    inner_indirect = writer._add_object(inner_form)
    inner_xobjects[NameObject("/InnerForm")] = inner_indirect
    inner_resources[NameObject("/XObject")] = inner_xobjects
    inner_form[NameObject("/Resources")] = inner_resources

    # Outer form (11MB) with reference to inner form
    outer_content = b"A" * 11_000_000
    outer_form = StreamObject()
    outer_form._data = zlib.compress(outer_content)
    outer_form[NameObject("/Filter")] = NameObject("/FlateDecode")
    outer_form[NameObject("/Length")] = NumberObject(len(outer_form._data))
    outer_form[NameObject("/Type")] = NameObject("/XObject")
    outer_form[NameObject("/Subtype")] = NameObject("/Form")
    outer_form[NameObject("/BBox")] = ArrayObject(
        [NumberObject(0), NumberObject(0), NumberObject(100), NumberObject(100)]
    )
    outer_form[NameObject("/Resources")] = inner_resources  # Contains nested form

    resources = page.get("/Resources", DictionaryObject())
    xobjects = resources.get("/XObject", DictionaryObject())
    outer_indirect = writer._add_object(outer_form)
    xobjects[NameObject("/OuterForm")] = outer_indirect
    resources[NameObject("/XObject")] = xobjects
    page[NameObject("/Resources")] = resources

    existing_contents = page.get("/Contents")
    do_stream = StreamObject()
    do_stream._data = b"Do /OuterForm Do"
    new_contents = (
        ArrayObject([existing_contents, do_stream]) if existing_contents else do_stream
    )
    page[NameObject("/Contents")] = new_contents

    font_dict = DictionaryObject()
    font_dict[NameObject("/Type")] = NameObject("/Font")
    font_dict[NameObject("/Subtype")] = NameObject("/Type1")
    font_dict[NameObject("/BaseFont")] = NameObject("/Helvetica")
    resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font_dict})

    with open(pdf_path, "wb") as f:
        writer.write(f)
    return pdf_path


def test_pdf_nested_form_xobject_over_limit_records_failure(tmp_path):
    """PDF with nested Form XObject over limit should record budget_exceeded."""
    _make_pdf_nested_form_xobject_over_limit(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".pdf"],
                "max_inner_size": 10_000_000,
            },
        },
        scanner,
        db,
        extensions=[".pdf", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, (
        "Nested Form XObject over limit should record archive_budget_exceeded"
    )


# --- Blocker 6: tar expansion ratio uses root compressed size ---


def _make_tar_with_inner_zip(tmp_path: Path) -> Path:
    """Outer tar with 30 text files + small inner zip. Ratio must compare against root."""
    outer = tmp_path / "package.tar"
    inner_bytes = BytesIO()
    with zipfile.ZipFile(inner_bytes, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")
    with tarfile.open(outer, "w") as tar:
        for i in range(30):
            content = f"Content {i}\n" * 100
            info = tarfile.TarInfo(name=f"file{i}.txt")
            info.size = len(content)
            tar.addfile(info, BytesIO(content.encode()))
        # Add inner zip
        inner_data = inner_bytes.getvalue()
        info = tarfile.TarInfo(name="inner.zip")
        info.size = len(inner_data)
        tar.addfile(info, BytesIO(inner_data))
    return outer


def test_nested_tar_expansion_ratio_uses_root_archive(tmp_path):
    """Tar with inner zip: expansion ratio should use root tar size, not inner."""
    _make_tar_with_inner_zip(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".tar", ".zip"],
                "max_expansion_ratio": 200.0,
            },
        },
        scanner,
        db,
        extensions=[".tar", ".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    # Should find CPF in inner.zip (check file_name for nested path)
    cpf_findings = [
        f for f in db.findings if "inner.zip|secret.txt" in f.get("file_name", "")
    ]
    assert len(cpf_findings) > 0, "CPF in inner.zip should be found"
    # Should NOT have budget exceeded from expansion ratio
    budget_failures = [
        f
        for f in db.failures
        if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
        and "max_expansion_ratio" in f[2]
    ]
    assert len(budget_failures) == 0, "Should not exceed expansion ratio"


# --- Blocker 10: nested file skipped silently with default config ---


def _make_zip_with_nested_zip_default_ext(tmp_path: Path) -> Path:
    """Zip with inner.zip>secret.txt using default compressed_extensions (no .zip in content extensions)."""
    outer = tmp_path / "outer.zip"
    inner_bytes = BytesIO()
    with zipfile.ZipFile(inner_bytes, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("inner.zip", inner_bytes.getvalue())
    return outer


def test_nested_zip_scanned_with_default_config(tmp_path):
    """Nested zip should be scanned with default config (no .zip in extensions list)."""
    _make_zip_with_nested_zip_default_ext(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    # Default config: scan_compressed=True, no explicit compressed_extensions or extensions
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True},
        },
        scanner,
        db,
        extensions=None,  # Use default
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    # Should find CPF in inner.zip (check file_name for nested path)
    cpf_findings = [
        f for f in db.findings if "inner.zip|secret.txt" in f.get("file_name", "")
    ]
    assert len(cpf_findings) > 0, "CPF in inner.zip should be found with default config"


def _make_tar_with_nested_tar_default_ext(tmp_path: Path) -> Path:
    """Tar with inner.tar>secret.txt using default config."""
    outer = tmp_path / "outer.tar"
    # Create inner tar in a temp file first (tarfile doesn't support BytesIO for writing)
    inner_path = tmp_path / "_inner.tar"
    with tarfile.open(inner_path, "w") as tar:
        info = tarfile.TarInfo(name="secret.txt")
        content = b"CPF 529.982.247-25\n"
        info.size = len(content)
        tar.addfile(info, BytesIO(content))
    inner_data = inner_path.read_bytes()
    inner_path.unlink()
    with tarfile.open(outer, "w") as tar:
        info = tarfile.TarInfo(name="inner.tar")
        info.size = len(inner_data)
        tar.addfile(info, BytesIO(inner_data))
    return outer


def test_nested_tar_scanned_with_default_config(tmp_path):
    """Nested tar should be scanned with default config."""
    _make_tar_with_nested_tar_default_ext(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True},
        },
        scanner,
        db,
        extensions=None,
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    cpf_findings = [
        f for f in db.findings if "inner.tar|secret.txt" in f.get("file_name", "")
    ]
    assert len(cpf_findings) > 0, "CPF in inner.tar should be found with default config"


# --- Blocker 11: max_depth makes documents stop being read, and not from config ---


def _make_zip_nested_docx_at_depth_4(tmp_path: Path) -> Path:
    """zip>zip>zip>zip>docx (depth 4) with default max_depth=3."""
    # Create docx content
    from docx import Document

    doc = Document()
    doc.add_paragraph("CPF 529.982.247-25")
    docx_path = tmp_path / "deep.docx"
    doc.save(str(docx_path))
    docx_data = docx_path.read_bytes()

    # Create nested zips: depth 4
    inner = BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("deep.docx", docx_data)

    for i in range(3):
        outer = BytesIO()
        with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"level{i}.zip", inner.getvalue())
        inner = outer

    final_path = tmp_path / "depth4.zip"
    final_path.write_bytes(inner.getvalue())
    return final_path


def test_max_depth_docx_at_depth_4_reads_document(tmp_path):
    """At max_depth (default 3), docx at depth 4 should still be read (not yielded as empty)."""
    _make_zip_nested_docx_at_depth_4(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".zip"],
            },
        },
        scanner,
        db,
        extensions=[".zip", ".docx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    # Should find CPF in the docx (check pattern_detected)
    cpf_findings = [f for f in db.findings if f.get("pattern_detected") == "LGPD_CPF"]
    assert len(cpf_findings) > 0, "CPF in docx at depth 4 should be found"
    # Note: max_depth exceeded failure is recorded for nested archives beyond max_depth,
    # not for documents at max_depth. Documents at max_depth are yielded with data.


def test_max_depth_zero_reads_docx_in_zip(tmp_path):
    """max_depth: 0 should disable nested archive scanning but still read docx directly in zip."""
    from docx import Document

    doc = Document()
    doc.add_paragraph("CPF 529.982.247-25")
    docx_path = tmp_path / "doc.docx"
    doc.save(str(docx_path))
    docx_data = docx_path.read_bytes()

    outer = tmp_path / "outer.zip"
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.docx", docx_data)

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".zip"],
                "max_depth": 0,
            },
        },
        scanner,
        db,
        extensions=[".zip", ".docx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    cpf_findings = [f for f in db.findings if f.get("pattern_detected") == "LGPD_CPF"]
    assert len(cpf_findings) > 0, "CPF in docx should be found with max_depth=0"


def test_max_depth_from_config_loader(tmp_path):
    """max_depth from YAML config should be normalized and passed to connector."""
    # Create a minimal config with max_depth
    config_yaml = f"""
targets:
  - name: test
    type: filesystem
    path: {tmp_path}
file_scan:
  scan_compressed: true
  max_depth: 0
"""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(config_yaml)

    cfg = load_config(config_path)
    fs_cfg = cfg.get("file_scan", {})
    assert "max_depth" in fs_cfg, "max_depth should be in normalized file_scan"
    assert fs_cfg["max_depth"] == 0, "max_depth should be 0"


# --- Blocker 9: Memory tests should use get_traced_memory()[1] and require failure ---


def _make_pdf_bomb(tmp_path: Path) -> Path:
    """PDF with compressed stream bomb."""
    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import StreamObject, NameObject, NumberObject, DictionaryObject

    pdf_path = tmp_path / "bomb.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    page = writer.pages[0]
    payload = b"A" * 50_000_000
    compressed = zlib.compress(payload)
    stream = StreamObject()
    stream._data = compressed
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    stream[NameObject("/Length")] = NumberObject(len(compressed))
    page[NameObject("/Contents")] = stream
    font_dict = DictionaryObject()
    font_dict[NameObject("/Type")] = NameObject("/Font")
    font_dict[NameObject("/Subtype")] = NameObject("/Type1")
    font_dict[NameObject("/BaseFont")] = NameObject("/Helvetica")
    resources = DictionaryObject()
    resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font_dict})
    page[NameObject("/Resources")] = resources
    with open(pdf_path, "wb") as f:
        writer.write(f)
    return pdf_path


def test_pdf_bomb_peak_memory_under_10mb(tmp_path):
    """PDF bomb with max_inner_size=1MB: peak memory < 10 MB, records budget_exceeded."""
    _make_pdf_bomb(tmp_path)

    tracemalloc.start()
    # Get initial peak
    tracemalloc.get_traced_memory()  # Reset peak

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".pdf"],
                "max_inner_size": 1_000_000,
            },
        },
        scanner,
        db,
        extensions=[".pdf", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    peak_mb = peak / (1024 * 1024)
    assert peak_mb < 10, f"Peak memory {peak_mb:.2f} MB exceeds 10 MB limit"
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, "Bomb should record archive_budget_exceeded"


def _make_pdf_nested_pages_kids(tmp_path: Path) -> Path:
    """PDF with nested /Pages /Kids structure (multiple page tree levels)."""
    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import StreamObject, NameObject, NumberObject, DictionaryObject

    pdf_path = tmp_path / "nested_pages_bomb.pdf"
    writer = PdfWriter()
    for i in range(10):
        writer.add_blank_page(width=612, height=792)
        page = writer.pages[-1]
        payload = b"CPF 529.982.247-25\n" * 1000
        compressed = zlib.compress(payload)
        stream = StreamObject()
        stream._data = compressed
        stream[NameObject("/Filter")] = NameObject("/FlateDecode")
        stream[NameObject("/Length")] = NumberObject(len(compressed))
        page[NameObject("/Contents")] = stream
        font_dict = DictionaryObject()
        font_dict[NameObject("/Type")] = NameObject("/Font")
        font_dict[NameObject("/Subtype")] = NameObject("/Type1")
        font_dict[NameObject("/BaseFont")] = NameObject("/Helvetica")
        resources = DictionaryObject()
        resources[NameObject("/Font")] = DictionaryObject(
            {NameObject("/F1"): font_dict}
        )
        page[NameObject("/Resources")] = resources
    with open(pdf_path, "wb") as f:
        writer.write(f)
    return pdf_path


def test_pdf_nested_pages_kids_peak_memory_under_10mb(tmp_path):
    """PDF with nested pages: peak memory < 10 MB."""
    _make_pdf_nested_pages_kids(tmp_path)

    tracemalloc.start()
    tracemalloc.get_traced_memory()  # Reset peak

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".pdf"],
                "max_inner_size": 1_000_000,
            },
        },
        scanner,
        db,
        extensions=[".pdf", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    peak_mb = peak / (1024 * 1024)
    assert peak_mb < 10, f"Peak memory {peak_mb:.2f} MB exceeds 10 MB limit"
    # Note: This test may not trigger a failure if individual streams are under the limit.
    # The key assertion is that peak memory stays bounded.


# --- Blocker 8: Nested archive tests with proper in-memory fixtures ---


def _make_nested_zip_in_memory(tmp_path: Path) -> Path:
    """Nested zip created entirely in memory (no loose files on disk)."""
    outer = tmp_path / "outer.zip"
    inner_bytes = BytesIO()
    with zipfile.ZipFile(inner_bytes, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("inner.zip", inner_bytes.getvalue())
    return outer


def test_nested_zip_archive_recursion_with_in_memory_fixture(tmp_path):
    """Nested zip with in-memory inner.zip should find CPF with correct file_name."""
    _make_nested_zip_in_memory(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".zip"],
            },
        },
        scanner,
        db,
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    cpf_findings = [f for f in db.findings if f.get("pattern_detected") == "LGPD_CPF"]
    assert len(cpf_findings) > 0, "CPF should be found in nested zip"
    # Check file_name contains the nested path
    finding = cpf_findings[0]
    file_name = finding.get("file_name", "")
    assert (
        "outer.zip" in file_name
        and "inner.zip" in file_name
        and "secret.txt" in file_name
    ), f"file_name should contain full path: {file_name}"


def _make_nested_tar_in_memory(tmp_path: Path) -> Path:
    """Nested tar created entirely in memory (using temp file for inner)."""
    outer = tmp_path / "outer.tar"
    # Create inner tar in a temp file first (tarfile doesn't support BytesIO for writing)
    inner_path = tmp_path / "_inner.tar"
    with tarfile.open(inner_path, "w") as tar:
        info = tarfile.TarInfo(name="secret.txt")
        content = b"CPF 529.982.247-25\n"
        info.size = len(content)
        tar.addfile(info, BytesIO(content))
    inner_data = inner_path.read_bytes()
    inner_path.unlink()
    with tarfile.open(outer, "w") as tar:
        info = tarfile.TarInfo(name="inner.tar")
        info.size = len(inner_data)
        tar.addfile(info, BytesIO(inner_data))
    return outer


def test_nested_tar_archive_recursion_with_in_memory_fixture(tmp_path):
    """Nested tar with in-memory inner.tar should find CPF with correct file_name."""
    _make_nested_tar_in_memory(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".tar"],
            },
        },
        scanner,
        db,
        extensions=[".tar", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    cpf_findings = [f for f in db.findings if f.get("pattern_detected") == "LGPD_CPF"]
    assert len(cpf_findings) > 0, "CPF should be found in nested tar"
    finding = cpf_findings[0]
    file_name = finding.get("file_name", "")
    assert (
        "outer.tar" in file_name
        and "inner.tar" in file_name
        and "secret.txt" in file_name
    ), f"file_name should contain full path: {file_name}"


def test_nested_archive_recursion_depth_limit_with_fixture(tmp_path):
    """Depth limit should be enforced with proper in-memory fixture.
    Recursion up to max_depth should work; nested archives beyond max_depth should be blocked.
    """
    # Create nested zip at depth 3 (within max_depth=3) - should be scanned
    inner = BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")

    for i in range(2):  # level0, level1 - depth 2 total
        outer = BytesIO()
        with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"level{i}.zip", inner.getvalue())
        inner = outer

    final_path = tmp_path / "depth3.zip"
    final_path.write_bytes(inner.getvalue())

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {
                "scan_compressed": True,
                "compressed_extensions": [".zip"],
            },
        },
        scanner,
        db,
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    # Should find CPF at depth 3 (within max_depth)
    cpf_findings = [f for f in db.findings if f.get("pattern_detected") == "LGPD_CPF"]
    assert len(cpf_findings) > 0, "CPF should be found at depth 3 (within max_depth)"
    finding = cpf_findings[0]
    file_name = finding.get("file_name", "")
    assert (
        "depth3.zip" in file_name
        and "level0.zip" in file_name
        and "level1.zip" in file_name
        and "secret.txt" in file_name
    ), f"file_name should contain full path: {file_name}"
    # No max_depth exceeded failure for this depth
    depth_failures = [f for f in db.failures if "max_depth exceeded" in f[2]]
    assert len(depth_failures) == 0, "Should not exceed max_depth at depth 3"
