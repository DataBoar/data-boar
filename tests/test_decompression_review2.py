"""Tests for three real defects in commit a6067d93."""

import tracemalloc
import zlib
from pathlib import Path

from connectors.filesystem_connector import FilesystemConnector
from core.archives import SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
from core.scanner import DataScanner


class _DummyDB:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str, str]] = []
        self.findings: list[dict] = []

    def save_failure(self, target_name: str, reason: str, details: str) -> None:
        self.failures.append((target_name, reason, details))

    def save_finding(self, *args, **kwargs) -> None:
        self.findings.append(kwargs)


def _make_pdf_form_xobject_100mb(tmp_path: Path) -> Path:
    """PDF with a Form XObject stream of 100 MB (FlateDecode)."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        StreamObject,
        NameObject,
        NumberObject,
        DictionaryObject,
        ArrayObject,
    )

    pdf_path = tmp_path / "form_xobject_100mb.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    page = writer.pages[0]

    # 100 MB Form XObject
    large_form_content = b"A" * 100_000_000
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

    resources = page.get("/Resources", DictionaryObject())
    xobjects = resources.get("/XObject", DictionaryObject())
    xobjects[NameObject("/Form1")] = form_stream
    resources[NameObject("/XObject")] = xobjects
    page[NameObject("/Resources")] = resources

    do_stream = StreamObject()
    do_stream._data = b"Do /Form1 Do"
    existing_contents = page.get("/Contents")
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


def _make_normal_pdf(tmp_path: Path) -> Path:
    """Normal compressed PDF with text content."""
    from pypdf import PdfWriter
    from pypdf.generic import StreamObject, NameObject, NumberObject, DictionaryObject

    pdf_path = tmp_path / "normal.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    page = writer.pages[0]

    stream = StreamObject()
    stream._data = zlib.compress(b"BT /F1 12 Tf 100 700 Td (Normal PDF content) Tj ET")
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    stream[NameObject("/Length")] = NumberObject(len(stream._data))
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


def _make_oversized_odt(tmp_path: Path) -> Path:
    """ODT with a content.xml part exceeding 200 MiB."""
    import zipfile

    odt_path = tmp_path / "oversized.odt"
    with zipfile.ZipFile(odt_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr(
            "META-INF/manifest.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">
 <manifest:file-entry manifest:full-path="/" manifest:version="1.2" manifest:media-type="application/vnd.oasis.opendocument.text"/>
 <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>""",
        )
        # 250 MB content.xml (over 200 MiB cap)
        z.writestr("content.xml", "A" * 250_000_000)
    return odt_path


def _make_realistic_xlsx(tmp_path: Path) -> Path:
    """Realistic xlsx with ~2000 rows - should be read."""
    import openpyxl

    xlsx_path = tmp_path / "realistic.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(["CPF", "Name", "Value"])
    for i in range(2000):
        cpf = "529.982.247-25" if i == 0 else f"123.456.789-{i % 10:02d}"
        ws.append([cpf, f"Name {i}", f"Value {i}"])
    wb.save(xlsx_path)
    return xlsx_path


def _make_realistic_docx(tmp_path: Path) -> Path:
    """Realistic docx with some paragraphs - should be read."""
    from docx import Document

    docx_path = tmp_path / "realistic.docx"
    doc = Document()
    doc.add_paragraph("CPF 529.982.247-25")
    for i in range(100):
        doc.add_paragraph(f"Paragraph {i}")
    doc.save(str(docx_path))
    return docx_path


def _make_docx_5000_members(tmp_path: Path) -> Path:
    """docx with 5000 extra XML parts (simulated) - should fail max_members."""
    import zipfile

    docx_path = tmp_path / "many_members.docx"
    with zipfile.ZipFile(docx_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>""",
        )
        z.writestr(
            "_rels/.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>""",
        )
        z.writestr(
            "word/document.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body><w:p><w:r><w:t>CPF 529.982.247-25</w:t></w:r></w:p></w:body>
</w:document>""",
        )
        z.writestr(
            "word/_rels/document.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>""",
        )
        # Add 5000 extra XML parts
        for i in range(5000):
            z.writestr(f"word/extra{i}.xml", f"<extra>data{i}</extra>")
    return docx_path


# --- Defect 1: PDF Form XObject unbound decompression ---


def test_pdf_form_xobject_100mb_peak_memory_under_10mb(tmp_path):
    """100 MB Form XObject with max_inner_size=1MB: peak memory < 10 MB, records budget_exceeded."""
    _make_pdf_form_xobject_100mb(tmp_path)

    tracemalloc.start()
    snapshot1 = tracemalloc.take_snapshot()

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

    snapshot2 = tracemalloc.take_snapshot()
    tracemalloc.stop()

    top_stats = snapshot2.compare_to(snapshot1, "lineno")
    total_diff = sum(stat.size_diff for stat in top_stats if stat.size_diff > 0)
    peak_mb = total_diff / (1024 * 1024)

    assert peak_mb < 10, f"Peak memory {peak_mb:.2f} MB exceeds 10 MB limit"
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, (
        "Form XObject over limit should record archive_budget_exceeded"
    )


def test_normal_pdf_still_read(tmp_path):
    """Normal compressed PDF is still read correctly."""
    _make_normal_pdf(tmp_path)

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

    # Should not have budget exceeded failure
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) == 0, (
        f"Normal PDF should not trigger budget exceeded: {budget_failures}"
    )


# --- Defect 2: ODT branch never calls _check_ooxml_archive_limits ---


def test_oversized_odt_records_budget_exceeded(tmp_path):
    """Oversized ODT part (> 200 MiB) records archive_budget_exceeded."""
    _make_oversized_odt(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".odt"]},
        },
        scanner,
        db,
        extensions=[".odt", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, (
        "Oversized ODT part should record archive_budget_exceeded"
    )


# --- Defect 3: _check_ooxml_archive_limits applies no defaults when None ---


def test_realistic_xlsx_read_with_defaults(tmp_path):
    """Realistic xlsx (2000 rows) is read with defaults applied."""
    _make_realistic_xlsx(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".xlsx"]},
        },
        scanner,
        db,
        extensions=[".xlsx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    cpf_findings = [
        f for f in db.findings if "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, "Realistic xlsx should be read and CPF found"


def test_realistic_docx_read_with_defaults(tmp_path):
    """Realistic docx is read with defaults applied."""
    _make_realistic_docx(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".docx"]},
        },
        scanner,
        db,
        extensions=[".docx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    cpf_findings = [
        f for f in db.findings if "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, "Realistic docx should be read and CPF found"


def test_docx_5000_members_records_failure(tmp_path):
    """docx with 5000 extra parts exceeds DEFAULT_MAX_MEMBERS (1000) -> failure."""
    _make_docx_5000_members(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".docx"]},
        },
        scanner,
        db,
        extensions=[".docx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, (
        "docx with 5000 members should record archive_budget_exceeded (max_members)"
    )
