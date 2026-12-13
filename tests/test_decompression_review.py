"""Decompression limits tests against malicious archives (#2288).

Black-box tests exercising the archive scanning path through the filesystem connector
with scan_compressed enabled. Each test uses small generated fixtures in tmp_path.
Memory/disk per test stays well under ~200 MiB.

Tests that expose a missing product protection are marked xfail(strict=True) with
the reason and the file:line of the missing limit.
"""

import gzip
import zipfile
import bz2
import lzma
import tracemalloc
from io import BytesIO
from pathlib import Path


from connectors.filesystem_connector import (
    DEFAULT_MAX_EXPANSION_RATIO,
    DEFAULT_MAX_INNER_SIZE,
    DEFAULT_MAX_MEMBERS,
    DEFAULT_MAX_TOTAL_UNCOMPRESSED,
    FilesystemConnector,
)
from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
)
from core.scanner import DataScanner


class _DummyDB:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str, str]] = []
        self.findings: list[dict] = []

    def save_failure(self, target_name: str, reason: str, details: str) -> None:
        self.failures.append((target_name, reason, details))

    def save_finding(self, *args, **kwargs) -> None:
        self.findings.append(kwargs)


# --- Helpers ----------------------------------------------------------------


def _make_truncated_gz(tmp_path: Path) -> Path:
    gz_path = tmp_path / "truncated.gz"
    with gzip.open(gz_path, "wb") as f:
        f.write(b"CPF 529.982.247-25\n" * 100)
    gz_path.write_bytes(gz_path.read_bytes()[: gz_path.stat().st_size // 2])
    return gz_path


def _make_truncated_bz2(tmp_path: Path) -> Path:
    bz2_path = tmp_path / "truncated.bz2"
    with bz2.open(bz2_path, "wb") as f:
        f.write(b"CPF 529.982.247-25\n" * 100)
    bz2_path.write_bytes(bz2_path.read_bytes()[: bz2_path.stat().st_size // 2])
    return bz2_path


def _make_truncated_xz(tmp_path: Path) -> Path:
    xz_path = tmp_path / "truncated.xz"
    with lzma.open(xz_path, "wb") as f:
        f.write(b"CPF 529.982.247-25\n" * 100)
    xz_path.write_bytes(xz_path.read_bytes()[: xz_path.stat().st_size // 2])
    return xz_path


def _make_corrupted_bz2(tmp_path: Path) -> Path:
    bz2_path = tmp_path / "corrupted.bz2"
    with bz2.open(bz2_path, "wb") as f:
        f.write(b"CPF 529.982.247-25\n" * 100)
    data = bytearray(bz2_path.read_bytes())
    if len(data) > 20:
        data[10:15] = b"XXXXX"
    bz2_path.write_bytes(data)
    return bz2_path


def _make_pdf_form_xobject_over_limit(tmp_path: Path) -> Path:
    """PDF with a Form XObject stream exceeding max_inner_size (11MB > 10MB default)."""
    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import (
        StreamObject,
        NameObject,
        NumberObject,
        DictionaryObject,
        ArrayObject,
    )

    pdf_path = tmp_path / "form_xobject_over_limit.pdf"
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

    resources = page.get("/Resources", DictionaryObject())
    xobjects = resources.get("/XObject", DictionaryObject())
    xobjects[NameObject("/Form1")] = form_stream
    resources[NameObject("/XObject")] = xobjects
    page[NameObject("/Resources")] = resources

    existing_contents = page.get("/Contents")
    do_stream = StreamObject()
    do_stream._data = b"Do /Form1 Do"
    new_contents = (
        ArrayObject([existing_contents, do_stream]) if existing_contents else do_stream
    )
    page[NameObject("/Contents")] = new_contents

    # Font
    font_dict = DictionaryObject()
    font_dict[NameObject("/Type")] = NameObject("/Font")
    font_dict[NameObject("/Subtype")] = NameObject("/Type1")
    font_dict[NameObject("/BaseFont")] = NameObject("/Helvetica")
    resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font_dict})

    with open(pdf_path, "wb") as f:
        writer.write(f)
    return pdf_path


def _make_legitimate_large_xlsx(tmp_path: Path) -> Path:
    """Legitimate xlsx with ~40MB sheet XML (200k rows). Should be readable (200 MiB doc cap)."""
    import openpyxl

    xlsx_path = tmp_path / "legitimate_large.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(["CPF", "Name", "Value"])
    for i in range(200_000):
        cpf = "529.982.247-25" if i == 0 else f"123.456.789-{i % 10:02d}"
        ws.append([cpf, f"Name {i}", f"Value {i}"])
    wb.save(xlsx_path)
    return xlsx_path


def _make_ooxml_bomb_over_200mib(tmp_path: Path) -> Path:
    """OOXML bomb (.docx) with a part exceeding 200 MiB cap."""
    docx_path = tmp_path / "ooxml_bomb.docx"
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
<w:body><w:p><w:r><w:t>Bomb</w:t></w:r></w:p></w:body>
</w:document>""",
        )
        z.writestr(
            "word/_rels/document.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>""",
        )
        z.writestr("word/bomb.xml", b"A" * 250_000_000)
    return docx_path


def _make_zip_with_small_inner_zip(tmp_path: Path) -> Path:
    """Ordinary zip with 30 text files + small inner zip. Ratio must compare against root."""
    outer = tmp_path / "package.zip"
    inner_bytes = BytesIO()
    with zipfile.ZipFile(inner_bytes, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(30):
            z.writestr(f"file{i}.txt", f"Content {i}\n" * 100)
        z.writestr("inner.zip", inner_bytes.getvalue())
    return outer


def _make_nested_zip_no_recursion(tmp_path: Path) -> Path:
    """Nested zip where inner.zip is created in-memory (not left loose on disk)."""
    outer = tmp_path / "outer.zip"
    inner_bytes = BytesIO()
    with zipfile.ZipFile(inner_bytes, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("inner.zip", inner_bytes.getvalue())
    return outer


def _make_pdf_bomb(tmp_path: Path) -> Path:
    """PDF with compressed stream bomb (existing helper from original test file)."""
    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import (
        StreamObject,
        NameObject,
        NumberObject,
        DictionaryObject,
    )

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


def _make_odf14_different_start_key(tmp_path: Path) -> Path:
    """ODF 1.4 encrypted package with modified start-key-generation-name (sha512 instead of sha256)."""
    odt_path = tmp_path / "odf14_diff_start_key.odt"
    # Use existing encrypted_default.odt as base, modify manifest
    import zipfile

    with zipfile.ZipFile(
        "tests/fixtures/odf_encrypted/encrypted_default.odt", "r"
    ) as src:
        with zipfile.ZipFile(odt_path, "w", zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "META-INF/manifest.xml":
                    # Change start-key-generation-name from sha256 to sha512
                    data = data.replace(
                        b'start-key-generation-name="http://www.w3.org/2001/04/xmlenc#sha256"',
                        b'start-key-generation-name="http://www.w3.org/2001/04/xmlenc#sha512"',
                    )
                dst.writestr(item, data)
    return odt_path


# --- Blocking issue 1: bz2.BZ2Error does not exist (core/archives.py:890) ---


def test_truncated_gz_records_archive_read_error(tmp_path):
    _make_truncated_gz(tmp_path)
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
    assert len(read_errors) > 0, "Truncated .gz should record archive_read_error"


def test_truncated_bz2_records_archive_read_error(tmp_path):
    _make_truncated_bz2(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".bz2"]},
        },
        scanner,
        db,
        extensions=[".bz2", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    read_errors = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
    ]
    assert len(read_errors) > 0, "Truncated .bz2 should record archive_read_error"


def test_truncated_xz_records_archive_read_error(tmp_path):
    _make_truncated_xz(tmp_path)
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
    assert len(read_errors) > 0, "Truncated .xz should record archive_read_error"


def test_corrupted_bz2_records_archive_read_error(tmp_path):
    _make_corrupted_bz2(tmp_path)
    db = _DummyDB()
    scanner = DataScanner()
    connector = FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(tmp_path),
            "recursive": True,
            "file_scan": {"scan_compressed": True, "compressed_extensions": [".bz2"]},
        },
        scanner,
        db,
        extensions=[".bz2", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    read_errors = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
    ]
    assert len(read_errors) > 0, "Corrupted .bz2 should record archive_read_error"


# --- Blocking issue 2: PDF Form XObject over limit must record failure ---


def test_pdf_form_xobject_over_limit_records_failure(tmp_path):
    _make_pdf_form_xobject_over_limit(tmp_path)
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
        "Form XObject over limit should record archive_budget_exceeded"
    )


# --- Blocking issue 3: Legitimate large OOXML (200 MiB cap), bomb over cap fails ---


def test_legitimate_large_xlsx_read_with_200mib_cap(tmp_path):
    _make_legitimate_large_xlsx(tmp_path)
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
    assert len(cpf_findings) > 0, "Legitimate large xlsx should be read and CPF found"


def test_ooxml_bomb_over_200mib_cap_records_failure(tmp_path):
    _make_ooxml_bomb_over_200mib(tmp_path)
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
        "OOXML bomb over 200 MiB cap should record archive_budget_exceeded"
    )


# --- Blocking issue 4: Nested zip expansion ratio uses root archive ---


def test_nested_zip_expansion_ratio_uses_root_archive(tmp_path):
    _make_zip_with_small_inner_zip(tmp_path)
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
                "max_expansion_ratio": 200.0,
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
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) == 0, (
        f"Nested zip should not trigger false expansion ratio failure: {budget_failures}"
    )
    cpf_findings = [
        f for f in db.findings if "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, "CPF in nested inner.zip should be found"


# --- Blocking issue 5: Nested tests must fail when recursion is off ---


def test_nested_archive_not_left_loose_when_recursion_off(tmp_path):
    _make_nested_zip_no_recursion(tmp_path)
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
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()
    inner_loose = list(tmp_path.glob("**/inner.zip"))
    assert len(inner_loose) == 0, (
        "inner.zip must not be left loose on disk when recursion is off"
    )
    depth_failures = [
        f for f in db.failures if "max_depth" in f[2].lower() or "depth" in f[2].lower()
    ]
    assert len(depth_failures) > 0, "Exceeding max_depth should record a failure"


# --- Blocking issue 6: Peak memory under 10 MB for PDF bomb ---


def test_pdf_bomb_peak_memory_under_10mb(tmp_path):
    _make_pdf_bomb(tmp_path)
    tracemalloc.start()
    tracemalloc.reset_peak()  # measure PEAK from the scan, not from the fixture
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
                "max_inner_size": 1000,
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
    _, peak = tracemalloc.get_traced_memory()  # PEAK, not retained-diff
    tracemalloc.stop()
    peak_mb = peak / (1024 * 1024)
    assert peak_mb < 10, f"Peak memory {peak_mb:.2f} MB exceeds 10 MB limit"
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, (
        "PDF bomb above limit should record archive_budget_exceeded in scan_failures"
    )


def test_pdf_nested_pages_kids_peak_memory_under_10mb(tmp_path):
    _make_pdf_nested_pages_kids(tmp_path)
    tracemalloc.start()
    tracemalloc.reset_peak()  # measure PEAK from the scan, not from the fixture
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
                "max_inner_size": 1000,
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
    _, peak = tracemalloc.get_traced_memory()  # PEAK, not retained-diff
    tracemalloc.stop()
    peak_mb = peak / (1024 * 1024)
    assert peak_mb < 10, f"Peak memory {peak_mb:.2f} MB exceeds 10 MB limit"
    assert len(db.failures) > 0, (
        "Nested /Pages /Kids PDF above limit should record a scan failure"
    )


# --- Blocking issue 7: ODF 1.4 different start-key records decrypt_error ---


def test_odf14_different_start_key_records_decrypt_error(tmp_path):
    _make_odf14_different_start_key(tmp_path)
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
    decrypt_errors = [f for f in db.failures if f[1] == "decrypt_error"]
    wrong_password_errors = [f for f in db.failures if f[1] == "wrong_password"]
    assert len(decrypt_errors) > 0, "Different start-key should record decrypt_error"
    assert len(wrong_password_errors) == 0, (
        "Should not record wrong_password for different start-key"
    )


# --- Defaults verification --------------------------------------------------


def test_default_limits_are_applied():
    assert DEFAULT_MAX_MEMBERS == 1000
    assert DEFAULT_MAX_INNER_SIZE == 10_000_000
    assert DEFAULT_MAX_TOTAL_UNCOMPRESSED == 1_000_000_000
    assert DEFAULT_MAX_EXPANSION_RATIO == 200.0


def test_clamp_functions_respect_bounds():
    from connectors.filesystem_connector import (
        _clamp_max_members,
        _clamp_max_total_uncompressed,
        _clamp_max_expansion_ratio,
        MAX_MAX_MEMBERS,
        MIN_MAX_MEMBERS,
        MAX_MAX_TOTAL_UNCOMPRESSED,
        MIN_MAX_TOTAL_UNCOMPRESSED,
        MAX_MAX_EXPANSION_RATIO,
        MIN_MAX_EXPANSION_RATIO,
    )

    assert _clamp_max_members(0) == MIN_MAX_MEMBERS
    assert _clamp_max_members(-5) == MIN_MAX_MEMBERS
    assert _clamp_max_total_uncompressed(0) == MIN_MAX_TOTAL_UNCOMPRESSED
    assert _clamp_max_expansion_ratio(0) == MIN_MAX_EXPANSION_RATIO
    assert _clamp_max_members(MAX_MAX_MEMBERS + 100) == MAX_MAX_MEMBERS
    assert (
        _clamp_max_total_uncompressed(MAX_MAX_TOTAL_UNCOMPRESSED + 100)
        == MAX_MAX_TOTAL_UNCOMPRESSED
    )
    assert (
        _clamp_max_expansion_ratio(MAX_MAX_EXPANSION_RATIO + 100)
        == MAX_MAX_EXPANSION_RATIO
    )
    assert _clamp_max_members(None) == 1000
    assert _clamp_max_total_uncompressed(None) == 1_000_000_000
    assert _clamp_max_expansion_ratio(None) == 200.0
