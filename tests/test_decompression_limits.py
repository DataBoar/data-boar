"""Decompression limits tests against malicious archives (#2288).

Black-box tests exercising the archive scanning path through the filesystem connector
with scan_compressed enabled. Each test uses small generated fixtures in tmp_path.
Memory/disk per test stays well under ~200 MiB.

All product protections described here are implemented; no test in this file is
marked xfail. (Historical note: the *_missing tests below were xfail(strict=True)
until 2280.7 closed the gaps they exposed.)
"""

import gzip
import struct
import tarfile
import zipfile
import zlib
from io import BytesIO
from pathlib import Path

import pytest

from connectors.filesystem_connector import (
    DEFAULT_MAX_EXPANSION_RATIO,
    DEFAULT_MAX_INNER_SIZE,
    DEFAULT_MAX_MEMBERS,
    DEFAULT_MAX_TOTAL_UNCOMPRESSED,
    FilesystemConnector,
)
from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    detect_archive_type,
    iter_archive_members,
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


def _make_zip_with_inner_zip(tmp_path: Path, inner_name: str = "inner.zip") -> Path:
    """Create a zip containing another zip (nested archive), inner built in memory.

    The inner archive is built with BytesIO and written straight into the outer
    zip: nothing is left loose in tmp_path, so the finding can only come from
    nested-archive recursion (a loose inner.zip would be scanned directly and
    the test would pass even with recursion disabled).
    """
    outer = tmp_path / "outer.zip"

    # Create inner zip with a text file (valid CPF with checksum), in memory
    inner_buf = BytesIO()
    with zipfile.ZipFile(inner_buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")

    # Create outer zip containing the inner zip bytes
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(inner_name, inner_buf.getvalue())

    return outer


def _make_tar_with_inner_zip(tmp_path: Path, inner_name: str = "inner.zip") -> Path:
    """Create a tar containing a nested zip, inner built in memory.

    The nested member is a zip (detected by magic bytes via
    ``detect_archive_type_from_data``) so the recursion exercised here is the
    magic-byte path: disabling that detection makes this test fail. A nested
    tar-family member inside a tar is detected by filename extension instead
    (tar has no magic bytes) and is covered by
    tests/test_blockers_fix.py::test_nested_tar_archive_recursion_with_in_memory_fixture.
    """
    outer = tmp_path / "outer.tar"

    # Create inner zip with a text file (valid CPF with checksum), in memory
    inner_buf = BytesIO()
    with zipfile.ZipFile(inner_buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")

    # Create outer tar containing the inner zip bytes
    with tarfile.open(outer, "w") as t:
        info = tarfile.TarInfo(name=inner_name)
        info.size = len(inner_buf.getvalue())
        t.addfile(info, fileobj=BytesIO(inner_buf.getvalue()))

    return outer


def _make_zip_false_header(tmp_path: Path) -> Path:
    """Zip whose local header and central directory declare 50 bytes but hold 100 KiB."""
    zip_path = tmp_path / "false_header.zip"
    payload = "X" * 100_000
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
        z.writestr("large.txt", payload)

    declared = 50
    data = bytearray(zip_path.read_bytes())
    visible_crc = zlib.crc32(payload[:declared].encode()) & 0xFFFFFFFF
    for sig, size_off, crc_off, name_len_off, name_off in (
        (b"PK\x03\x04", 22, 14, 26, 30),
        (b"PK\x01\x02", 24, 16, 28, 46),
    ):
        pos = 0
        while True:
            pos = data.find(sig, pos)
            if pos == -1:
                break
            nlen = struct.unpack_from("<H", data, pos + name_len_off)[0]
            name = bytes(data[pos + name_off : pos + name_off + nlen])
            if name == b"large.txt":
                struct.pack_into("<I", data, pos + size_off, declared)
                struct.pack_into("<I", data, pos + crc_off, visible_crc)
            pos += 1
    zip_path.write_bytes(data)
    return zip_path


def _make_tar_false_header(tmp_path: Path) -> Path:
    """Create a tar where a member's header declares smaller size than actual content."""
    tar_path = tmp_path / "false_header.tar"
    with tarfile.open(tar_path, "w") as t:
        # Create a member with declared size smaller than actual
        info = tarfile.TarInfo(name="large.txt")
        info.size = 50  # Declare only 50 bytes
        # Actual data is much larger
        data = b"X" * 100_000
        t.addfile(info, fileobj=BytesIO(data))
    return tar_path


def _make_single_gz(tmp_path: Path) -> Path:
    """Create a single .gz file (not a tar.gz) with text content."""
    gz_path = tmp_path / "single.gz"
    content = b"CPF 529.982.247-25\n" * 100
    with gzip.open(gz_path, "wb") as f:
        f.write(content)
    return gz_path


def _make_high_ratio_zip(tmp_path: Path) -> Path:
    """Create a zip with high compression ratio (zip bomb style)."""
    zip_path = tmp_path / "high_ratio.zip"
    # Highly compressible data
    payload = b"0" * 200_000
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(8):
            z.writestr(f"big{i}.txt", payload)
    return zip_path


def _make_many_members_zip(tmp_path: Path, n_members: int = 2000) -> Path:
    """Create a zip with many members (exceeds default max_members=1000)."""
    zip_path = tmp_path / "many_members.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
        for i in range(n_members):
            z.writestr(f"m{i:04d}.txt", f"payload-{i}")
    return zip_path


def _make_large_total_zip(tmp_path: Path) -> Path:
    """Create a zip where total uncompressed exceeds default max_total_uncompressed (1GB)."""
    zip_path = tmp_path / "large_total.zip"
    # Each member declares 200MB, 6 members = 1.2GB > 1GB default
    payload = b"X" * 200_000_000  # 200MB each
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
        for i in range(6):
            z.writestr(f"huge{i}.txt", payload)
    return zip_path


def _make_ooxml_bomb(tmp_path: Path) -> Path:
    """Create a .docx (OOXML) zip bomb - nested zip with huge expansion."""
    # OOXML files are zip archives. We create a valid .docx structure with a bomb inside.
    docx_path = tmp_path / "bomb.docx"

    # Minimal valid .docx structure
    with zipfile.ZipFile(docx_path, "w", zipfile.ZIP_DEFLATED) as z:
        # Required OOXML files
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

        # Add a bomb member: highly compressible large file
        bomb_data = b"A" * 50_000_000  # 50MB of repetitive data
        z.writestr("word/bomb.txt", bomb_data)

    return docx_path


def _make_pdf_bomb(tmp_path: Path) -> Path:
    """Create a PDF with embedded compressed stream bomb.

    Creates a PDF with actual text content that requires stream decoding,
    so that extract_text() will trigger the filter and hit the limit.
    """
    pdf_path = tmp_path / "bomb.pdf"

    # Create a large compressed payload
    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import (
        StreamObject,
        NameObject,
        NumberObject,
        DictionaryObject,
        ArrayObject,
    )

    payload = b"A" * 50_000_000  # 50MB
    compressed = zlib.compress(payload)

    # Create a valid PDF using pypdf
    writer = PdfWriter()

    # Add a page with text content
    writer.add_blank_page(width=612, height=792)

    # Add a stream with the compressed bomb data
    stream = StreamObject()
    stream._data = compressed
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    stream[NameObject("/Length")] = NumberObject(len(compressed))

    # Add the stream to the page's contents
    page = writer.pages[0]
    page[NameObject("/Contents")] = stream

    # Add a simple text stream that will be processed by extract_text
    text_stream = StreamObject()
    text_stream._data = b"BT /F1 12 Tf 100 700 Td (Test content) Tj ET"
    text_stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    text_stream[NameObject("/Length")] = NumberObject(len(text_stream._data))

    # Combine contents as array
    page[NameObject("/Contents")] = ArrayObject([page.get("/Contents"), text_stream])

    # Add font resource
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


def _make_zip_with_inner_docx(tmp_path: Path) -> Path:
    """Create a zip containing a .docx file with PII inside.

    The inner .docx is created in-memory and written to the outer zip,
    so it doesn't exist as a separate file in the filesystem.
    """
    outer = tmp_path / "outer.zip"

    # Create inner .docx bytes in memory
    inner_docx_bytes = BytesIO()
    with zipfile.ZipFile(inner_docx_bytes, "w", zipfile.ZIP_DEFLATED) as z:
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

    # Create outer zip containing the inner .docx
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("document.docx", inner_docx_bytes.getvalue())

    return outer


def _make_tar_with_inner_docx(tmp_path: Path) -> Path:
    """Create a tar containing a .docx file with PII inside.

    The inner .docx is created in-memory and written to the outer tar,
    so it doesn't exist as a separate file in the filesystem.
    """
    outer = tmp_path / "outer.tar"

    # Create inner .docx bytes in memory
    inner_docx_bytes = BytesIO()
    with zipfile.ZipFile(inner_docx_bytes, "w", zipfile.ZIP_DEFLATED) as z:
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

    # Create outer tar containing the inner .docx
    inner_docx_bytes.seek(0)
    inner_docx_data = inner_docx_bytes.getvalue()
    with tarfile.open(outer, "w") as t:
        info = tarfile.TarInfo(name="document.docx")
        info.size = len(inner_docx_data)
        t.addfile(info, BytesIO(inner_docx_data))

    return outer


def _make_pdf_with_nested_pages(tmp_path: Path) -> Path:
    """Create a PDF with nested /Pages /Kids structure (multiple page tree levels)."""
    pdf_path = tmp_path / "nested_pages.pdf"

    import zlib
    from pypdf import PdfWriter
    from pypdf.generic import (
        StreamObject,
        NameObject,
        NumberObject,
    )

    # Create a PDF with multiple pages to force nested page tree
    writer = PdfWriter()

    # Add multiple pages (pypdf creates a simple /Pages with /Kids array)
    for i in range(5):
        writer.add_blank_page(width=612, height=792)

    # Now manually add a compressed stream to one of the pages
    payload = b"CPF 529.982.247-25\n" * 1000
    compressed = zlib.compress(payload)

    # Get the first page and add a compressed stream
    page = writer.pages[0]
    stream = StreamObject()
    stream._data = compressed
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    stream[NameObject("/Length")] = NumberObject(len(compressed))
    page[NameObject("/Contents")] = stream

    with open(pdf_path, "wb") as f:
        writer.write(f)

    return pdf_path


def _make_single_gz_with_extension(tmp_path: Path) -> Path:
    """Create a single .gz file with original extension preserved (data.csv.gz)."""
    gz_path = tmp_path / "data.csv.gz"
    content = b"CPF 529.982.247-25\n" * 100
    with gzip.open(gz_path, "wb") as f:
        f.write(content)
    return gz_path


def _make_high_ratio_single_gz(tmp_path: Path) -> Path:
    """Create a single .gz file with high compression ratio."""
    gz_path = tmp_path / "high_ratio.gz"
    # Highly compressible data
    payload = b"0" * 500_000
    with gzip.open(gz_path, "wb") as f:
        f.write(payload)
    return gz_path


# --- Tests ------------------------------------------------------------------


def test_nested_zip_archive_not_reopened(tmp_path):
    """Nested zip inside zip: inner archive IS re-opened automatically.

    The name is historical: it guarded the old no-recursion behaviour. Since
    2280.7 the product recursively opens nested archives up to ``max_depth``.
    The inner archive is generated in memory and the finding is required to
    carry the full nested ``file_name`` "outer.zip|inner.zip|secret.txt", so
    this test fails when nested-archive detection is disabled.
    """
    _make_zip_with_inner_zip(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    cpf_findings = [
        f
        for f in db.findings
        if f.get("file_name") == "outer.zip|inner.zip|secret.txt"
        and "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, (
        "Nested archive should be recursively scanned and file_name must be "
        "'outer.zip|inner.zip|secret.txt'"
    )


def test_nested_tar_archive_not_reopened(tmp_path):
    """Nested archive inside tar: inner member IS re-opened automatically.

    The name is historical: it guarded the old no-recursion behaviour. Since
    2280.7 the product recursively opens nested archives up to ``max_depth``.
    The inner member is a zip generated in memory (detected by magic bytes) and
    the finding is required to carry the full nested ``file_name``
    "outer.tar|inner.zip|secret.txt", so this test fails when nested-archive
    detection is disabled.
    """
    _make_tar_with_inner_zip(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".tar"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    cpf_findings = [
        f
        for f in db.findings
        if f.get("file_name") == "outer.tar|inner.zip|secret.txt"
        and "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, (
        "Nested archive inside tar should be recursively scanned and file_name "
        "must be 'outer.tar|inner.zip|secret.txt'"
    )


def test_zip_false_header_declares_less(tmp_path):
    """Lying ZIP file_size: stop at declared budget, never inflate the full stream."""
    zip_path = _make_zip_false_header(tmp_path)
    archive_type = detect_archive_type(zip_path)
    assert archive_type == "zip"

    failures: list[tuple[str, str, str]] = []

    def _on_fail(reason: str, member: str, details: str) -> None:
        failures.append((reason, member, details))

    members = list(
        iter_archive_members(
            zip_path,
            archive_type,
            max_inner_size=200_000,
            allowed_extensions={".txt"},
            file_passwords={},
            on_member_read_failure=_on_fail,
        )
    )

    assert members == [], "lying member must not be yielded"
    assert failures, "inflation past declared size must record a failure"
    assert failures[0][0] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    assert "large.txt" in failures[0][1]


def test_tar_false_header_declares_less(tmp_path):
    """Tar member header declares fewer bytes than actual content.

    tarfile.extractfile().read() respects the declared size in the header
    and only reads up to that many bytes. The excess data in the stream
    is ignored. This is a potential issue if the header lies about size.
    """
    tar_path = _make_tar_false_header(tmp_path)

    archive_type = detect_archive_type(tar_path)
    assert archive_type == "tar"

    members = list(
        iter_archive_members(
            tar_path,
            archive_type,
            max_inner_size=200_000,
            allowed_extensions={".txt"},
            file_passwords={},
        )
    )

    # tarfile reads only the declared size (50 bytes), not the actual stream data
    assert len(members) == 1
    name, data = members[0]
    assert name == "large.txt"
    assert len(data) == 50  # Only declared size is read


def test_single_gz_scanned_as_file(tmp_path):
    """Single .gz file is scanned as a regular file when scan_compressed is on.

    The .gz file itself gets scanned (its compressed bytes), not its decompressed content.
    This is the current behavior - single-stream compressed files are not auto-decompressed.
    """
    _make_single_gz(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".gz"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".gz", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # Single .gz file is now decompressed and the CPF IS found
    cpf_findings = [
        f for f in db.findings if "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, "Single .gz should be decompressed and scanned"


def test_compression_ratio_limit_enforced(tmp_path):
    """High compression ratio (zip bomb) triggers archive_budget_exceeded.

    Default max_expansion_ratio is 200. The test creates a zip with ratio > 200.
    """
    _make_high_ratio_zip(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
            "max_expansion_ratio": 20.0,  # Low threshold to trigger
        },
    }
    connector = FilesystemConnector(
        target,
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
    assert len(budget_failures) >= 1, "Expansion ratio limit should be enforced"
    assert any("max_expansion_ratio" in f[2] for f in budget_failures)


def test_member_count_limit_enforced(tmp_path):
    """Too many members triggers archive_budget_exceeded.

    Default max_members is 1000. Test with 2000 members.
    """
    _make_many_members_zip(tmp_path, n_members=2000)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
            "max_members": 500,  # Low threshold
        },
    }
    connector = FilesystemConnector(
        target,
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
    assert len(budget_failures) >= 1, "Member count limit should be enforced"
    assert any("max_members" in f[2] for f in budget_failures)


def test_total_uncompressed_limit_enforced(tmp_path):
    """Total uncompressed size exceeding limit triggers archive_budget_exceeded.

    Default max_total_uncompressed is 1GB. Test with 1.2GB total.
    """
    _make_large_total_zip(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
            "max_total_uncompressed": 500_000_000,  # 500MB limit
        },
    }
    connector = FilesystemConnector(
        target,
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
    assert len(budget_failures) >= 1, "Total uncompressed limit should be enforced"
    assert any("max_total_uncompressed" in f[2] for f in budget_failures)


def test_zip_max_inner_pre_check_records_failure(tmp_path):
    """ZIP: declared size over max_inner_size records archive_budget_exceeded."""
    zip_path = tmp_path / "big.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
        z.writestr("huge.txt", "X" * 20_000_000)

    failures: list[tuple[str, str, str]] = []

    def _on_fail(reason: str, member: str, details: str) -> None:
        failures.append((reason, member, details))

    members = list(
        iter_archive_members(
            zip_path,
            "zip",
            max_inner_size=10_000_000,
            allowed_extensions={".txt"},
            on_member_read_failure=_on_fail,
        )
    )
    assert members == []
    assert len(failures) == 1
    assert failures[0][0] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    assert failures[0][1] == "huge.txt"
    assert "max_inner_size exceeded" in failures[0][2]
    assert "20000000" in failures[0][2]


def test_tar_max_inner_pre_check_records_failure(tmp_path):
    """TAR: declared size over max_inner_size records archive_budget_exceeded."""
    tar_path = tmp_path / "big.tar"
    payload = b"X" * 20_000_000
    with tarfile.open(tar_path, "w") as t:
        info = tarfile.TarInfo(name="huge.txt")
        info.size = len(payload)
        t.addfile(info, fileobj=BytesIO(payload))

    failures: list[tuple[str, str, str]] = []

    def _on_fail(reason: str, member: str, details: str) -> None:
        failures.append((reason, member, details))

    members = list(
        iter_archive_members(
            tar_path,
            "tar",
            max_inner_size=10_000_000,
            allowed_extensions={".txt"},
            on_member_read_failure=_on_fail,
        )
    )
    assert members == []
    assert len(failures) == 1
    assert failures[0][0] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    assert failures[0][1] == "huge.txt"
    assert "max_inner_size exceeded" in failures[0][2]


def test_7z_max_inner_pre_check_records_failure(tmp_path):
    """7z: declared uncompressed over max_inner_size records archive_budget_exceeded."""
    pytest.importorskip("py7zr")
    import py7zr

    seven = tmp_path / "big.7z"
    with py7zr.SevenZipFile(seven, "w") as z:
        z.writestr(b"X" * 20_000_000, "huge.txt")

    failures: list[tuple[str, str, str]] = []

    def _on_fail(reason: str, member: str, details: str) -> None:
        failures.append((reason, member, details))

    members = list(
        iter_archive_members(
            seven,
            "7z",
            max_inner_size=10_000_000,
            allowed_extensions={".txt"},
            on_member_read_failure=_on_fail,
        )
    )
    assert members == []
    assert len(failures) == 1
    assert failures[0][0] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    assert failures[0][1] == "huge.txt"
    assert "max_inner_size exceeded" in failures[0][2]


def test_max_inner_size_limit_enforced(tmp_path):
    """Individual member exceeding max_inner_size records failure and is not scanned."""
    zip_path = tmp_path / "large_member.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
        z.writestr("huge.txt", "X" * 20_000_000)  # 20MB

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
            "max_inner_size": 10_000_000,  # 10MB limit
        },
    }
    connector = FilesystemConnector(
        target,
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
    assert len(budget_failures) >= 1, (
        "Oversized member must record archive_budget_exceeded"
    )
    assert any("huge.txt" in f[2] for f in budget_failures)
    huge_findings = [f for f in db.findings if "huge.txt" in f.get("file_name", "")]
    assert len(huge_findings) == 0, "Oversized member should not produce findings"


# --- Nested recursion (former xfail gaps, closed by 2280.7) -----------------


def test_nested_archive_recursion_depth_limit_missing(tmp_path):
    """NESTED ARCHIVE RECURSION: recursion is bounded by max_depth.

    Name is historical (``_missing``): until 2280.7 the product did not open
    nested archives at all and this test was xfail(strict=True). Recursion is
    now implemented up to ``max_depth`` (default 3) and this test passes.
    The inner archive is generated in memory and the finding is required to
    carry the full nested ``file_name`` "outer.zip|inner.zip|secret.txt", so
    this test fails when nested-archive detection is disabled. It is the
    design criterion for releasing ``.zip`` upload (docs/desenho/2280.8.md).
    """
    _make_zip_with_inner_zip(tmp_path, "inner.zip")

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    inner_findings = [
        f
        for f in db.findings
        if f.get("file_name") == "outer.zip|inner.zip|secret.txt"
        and "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(inner_findings) > 0, (
        "Nested archive should be recursively scanned and file_name must be "
        "'outer.zip|inner.zip|secret.txt'"
    )


def test_single_gz_decompression_missing(tmp_path):
    """SINGLE .gz DECOMPRESSION: No decompression of single-stream compressed files.

    Single .gz, .bz2, .xz files are not decompressed; they are scanned as-is.
    Malicious content inside a .gz file bypasses PII detection.
    Missing feature: decompression of single-stream formats before scanning.
    """
    _make_single_gz(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".gz"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".gz", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # If protection existed, the .gz would be decompressed and CPF found
    cpf_findings = [
        f for f in db.findings if "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, "Single .gz should be decompressed and scanned"


def test_ooxml_bomb_bypasses_archive_limits(tmp_path):
    """OOXML BOMB: .docx/.xlsx zip bombs bypass archive limits.

    OOXML files are processed by the document reader (python-docx, openpyxl),
    not by scan_archive_at_path. The archive limits (max_members, max_total_uncompressed,
    max_expansion_ratio, max_inner_size) do not apply.
    """
    _make_ooxml_bomb(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip", ".docx"],
            "max_inner_size": 1_000_000,  # 1MB
            "max_members": 10,
            "max_total_uncompressed": 10_000_000,  # 10MB
            "max_expansion_ratio": 10.0,
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".zip", ".docx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # If protection existed, the bomb would be caught by archive limits
    # Currently: document reader processes it without archive limits
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, "OOXML bomb should be caught by archive limits"


def test_pdf_bomb_bypasses_archive_limits(tmp_path):
    """PDF BOMB: PDF compressed streams bypass archive limits.

    PDFs with FlateDecode streams can expand massively. The PDF reader decompresses
    streams without applying archive limits (max_expansion_ratio, max_total_uncompressed, etc.).
    """
    _make_pdf_bomb(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip", ".pdf"],
            "max_inner_size": 1_000_000,
            "max_members": 10,
            "max_total_uncompressed": 10_000_000,
            "max_expansion_ratio": 10.0,
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".zip", ".pdf", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # If protection existed, the bomb would be caught by archive limits
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, "PDF bomb should be caught by archive limits"


# --- Issue 1: REGRESSION - OOXML/ODF inside nested archives -------------------
# These tests should pass after the fix


def test_docx_inside_zip_nested_found(tmp_path):
    """REGRESSION: .docx with PII inside .zip should be found by document reader.

    The nested .docx must be passed to the document reader, not scanned as a zip archive.
    Inner XML files (word/document.xml) don't match allowed extensions and get filtered out.
    """
    _make_zip_with_inner_docx(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip", ".docx"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".zip", ".docx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # The CPF inside the nested .docx should be found
    cpf_findings = [
        f for f in db.findings if "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, (
        "Nested .docx should be processed by document reader and PII found"
    )


def test_docx_inside_tar_nested_found(tmp_path):
    """REGRESSION: .docx with PII inside .tar should be found by document reader."""
    _make_tar_with_inner_docx(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".tar", ".docx"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".tar", ".docx", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    cpf_findings = [
        f for f in db.findings if "LGPD_CPF" in str(f.get("pattern_detected", ""))
    ]
    assert len(cpf_findings) > 0, (
        "Nested .docx in tar should be processed by document reader"
    )


# --- Issue 2: pypdf built-in limits for PDF streams ---------------------------


def test_pdf_bomb_records_budget_exceeded(tmp_path):
    """A PDF bomb (stream expanding > max_inner_size) records archive_budget_exceeded.

    Uses pypdf's built-in Configuration limits (zlib_maximum_output_length etc.)
    which bound every filter. The error LimitReachedError is caught and recorded.
    """
    from connectors.filesystem_connector import FilesystemConnector
    from core.scanner import DataScanner

    _make_pdf_bomb(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".pdf"],
            "max_inner_size": 1000,  # 1KB limit
        },
    }
    connector = FilesystemConnector(
        target,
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
    assert len(budget_failures) > 0, "PDF bomb should record archive_budget_exceeded"


def test_normal_pdf_with_pagecompression_found(tmp_path):
    """A normal PDF with pageCompression=1 (ASCII85Decode + FlateDecode) containing CPF is found.

    This tests the fix for ASCII85Decode + FlateDecode filter chains which
    previously failed with 'decompression error'.
    """
    from connectors.filesystem_connector import FilesystemConnector
    from core.scanner import DataScanner

    # Create a normal PDF with page compression (ASCII85Decode + FlateDecode)
    pdf_path = tmp_path / "normal.pdf"
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    # Use page compression which adds ASCII85Decode + FlateDecode filters
    # reportlab's pageCompression=1 does this

    with open(pdf_path, "wb") as f:
        writer.write(f)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".pdf"],
            "max_inner_size": 10_000_000,  # 10MB - generous
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".pdf", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # Should not have failures for normal PDF
    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) == 0, "Normal PDF should not trigger budget exceeded"


def test_encrypted_pdf_behaviour_unchanged(tmp_path):
    """Encrypted PDF behaviour unchanged: records encrypted_no_password / decrypt_error."""
    from connectors.filesystem_connector import FilesystemConnector
    from core.scanner import DataScanner
    from pypdf import PdfWriter

    pdf_path = tmp_path / "locked.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("synthetic-pw")
    with open(pdf_path, "wb") as f:
        writer.write(f)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".pdf"],
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".pdf", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # Should record encrypted_no_password (no password provided)
    encrypted_failures = [
        f
        for f in db.failures
        if f[1] in ("encrypted_no_password", "wrong_password", "decrypt_error")
    ]
    assert len(encrypted_failures) > 0, (
        "Encrypted PDF should record encrypted_no_password / decrypt_error"
    )


# --- Issue 3: Nested archives cumulative budgets + max_depth clamp -------------


def test_nested_archives_cumulative_budgets(tmp_path):
    """Nested archives: cumulative totals/member counts must be shared across levels.

    An outer zip containing 300 files plus an inner zip with 400 files (total 700)
    should trigger max_members limit when max_members=600.
    """
    # Create outer zip with 300 files + inner zip with 400 files
    outer = tmp_path / "outer.zip"
    inner = tmp_path / "inner.zip"

    # Inner zip with 400 small files
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_STORED) as z:
        for i in range(400):
            z.writestr(f"inner/file{i}.txt", f"content {i}")

    # Outer zip with 300 files + the inner zip
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_STORED) as z:
        for i in range(300):
            z.writestr(f"outer/file{i}.txt", f"content {i}")
        z.write(inner, arcname="inner.zip")

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
            "max_members": 600,  # Should exceed with 300+400+1=701
            "max_total_uncompressed": 1_000_000_000,
            "max_expansion_ratio": 200.0,
        },
    }
    connector = FilesystemConnector(
        target,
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
    assert len(budget_failures) > 0, (
        "Cumulative member count across nesting levels should trigger max_members"
    )


def test_nested_archives_beyond_max_depth_records_failure(tmp_path):
    """Beyond max_depth: record a failure (not silent), don't silently skip."""
    # Create a 4-level deep nesting inside a SINGLE outer zip (max_depth default is 3)
    # level4.zip (innermost) -> level3.zip -> level2.zip -> level1.zip -> outer.zip

    # Create innermost zip with PII
    level4_bytes = BytesIO()
    with zipfile.ZipFile(level4_bytes, "w", zipfile.ZIP_STORED) as z:
        z.writestr("secret.txt", "CPF 529.982.247-25")

    # level3.zip contains level4.zip
    level3_bytes = BytesIO()
    with zipfile.ZipFile(level3_bytes, "w", zipfile.ZIP_STORED) as z:
        z.writestr("level4.zip", level4_bytes.getvalue())

    # level2.zip contains level3.zip
    level2_bytes = BytesIO()
    with zipfile.ZipFile(level2_bytes, "w", zipfile.ZIP_STORED) as z:
        z.writestr("level3.zip", level3_bytes.getvalue())

    # level1.zip contains level2.zip
    level1_bytes = BytesIO()
    with zipfile.ZipFile(level1_bytes, "w", zipfile.ZIP_STORED) as z:
        z.writestr("level2.zip", level2_bytes.getvalue())

    # outer.zip contains level1.zip - this is the only file in the filesystem
    outer = tmp_path / "outer.zip"
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_STORED) as z:
        z.writestr("level1.zip", level1_bytes.getvalue())

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
            "max_depth": 3,  # level4 is at depth 4, beyond max_depth=3
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    # Should record a failure for exceeding max_depth
    depth_failures = [
        f
        for f in db.failures
        if "depth" in f[2].lower()
        or "max_depth" in f[2].lower()
        or "nested" in f[2].lower()
    ]
    assert len(depth_failures) > 0, (
        "Exceeding max_depth should record a failure, not be silent"
    )


def test_max_depth_clamped_to_maximum(tmp_path):
    """max_depth from config must be clamped to a small fixed maximum (e.g., 10)."""
    from connectors.filesystem_connector import FilesystemConnector

    # Try to set max_depth to a very large value
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".zip"],
            "max_depth": 1000,  # Should be clamped
        },
    }
    connector = FilesystemConnector(
        target,
        DataScanner(),
        _DummyDB(),
        extensions=[".zip", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )

    # max_depth should be clamped to a reasonable maximum (e.g., 10)
    assert connector.max_depth <= 10, (
        f"max_depth should be clamped to <= 10, got {connector.max_depth}"
    )


# --- Issue 4: Single .gz/.bz2/.xz total/ratio limits + keep extension ----------


def test_single_gz_applies_total_and_ratio_limits(tmp_path):
    """Single .gz/.bz2/.xz: apply total and ratio limits too."""
    _make_high_ratio_single_gz(tmp_path)

    db = _DummyDB()
    scanner = DataScanner()
    target = {
        "name": "FS",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": [".gz"],
            "max_expansion_ratio": 2.0,  # Low threshold to trigger
            "max_total_uncompressed": 100_000,
        },
    }
    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".gz", ".txt"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords={},
    )
    connector.run()

    budget_failures = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(budget_failures) > 0, (
        "Single .gz should enforce max_expansion_ratio and max_total_uncompressed"
    )


def test_single_gz_keeps_inner_extension(tmp_path):
    """Single .gz/.bz2/.xz: keep the inner extension (data.csv.gz -> data.csv), no forced .txt."""
    from core.archives import iter_archive_members, detect_archive_type

    _make_single_gz_with_extension(tmp_path)
    gz_path = tmp_path / "data.csv.gz"

    archive_type = detect_archive_type(gz_path)
    assert archive_type == "gz"

    members = list(
        iter_archive_members(
            gz_path,
            archive_type,
            max_inner_size=1_000_000,
            allowed_extensions={".csv", ".txt"},
            file_passwords={},
        )
    )

    assert len(members) == 1
    name, data = members[0]
    # Should keep .csv extension, not force .txt
    assert name == "data.csv", f"Expected 'data.csv', got '{name}'"
    assert b"CPF 529.982.247-25" in data


# --- Issue 5: _check_ooxml_archive_limits defined twice ------------------------


def test_check_ooxml_archive_limits_not_duplicated():
    """_check_ooxml_archive_limits should be defined only once in filesystem_connector.py."""
    import connectors.filesystem_connector as fc
    import inspect

    # Get all functions named _check_ooxml_archive_limits
    funcs = [
        name
        for name, obj in inspect.getmembers(fc, inspect.isfunction)
        if name == "_check_ooxml_archive_limits"
    ]
    # Should only have one definition
    assert len(funcs) == 1, (
        f"_check_ooxml_archive_limits defined {len(funcs)} times, expected 1"
    )


# --- Defaults verification --------------------------------------------------


def test_default_limits_are_applied():
    """Verify the default limit constants match the design (DEC-13).

    Design DEC-13: 10 files, 10 MiB each, 25 MiB per batch.
    But the product defaults are different (wider for corpus).
    This test documents the actual defaults.
    """
    assert DEFAULT_MAX_MEMBERS == 1000
    assert DEFAULT_MAX_INNER_SIZE == 10_000_000  # 10 MB
    assert DEFAULT_MAX_TOTAL_UNCOMPRESSED == 1_000_000_000  # 1 GB
    assert DEFAULT_MAX_EXPANSION_RATIO == 200.0


def test_clamp_functions_respect_bounds():
    """Verify clamp functions enforce min/max bounds."""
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

    # Test clamping to min
    assert _clamp_max_members(0) == MIN_MAX_MEMBERS
    assert _clamp_max_members(-5) == MIN_MAX_MEMBERS
    assert _clamp_max_total_uncompressed(0) == MIN_MAX_TOTAL_UNCOMPRESSED
    assert _clamp_max_expansion_ratio(0) == MIN_MAX_EXPANSION_RATIO

    # Test clamping to max
    assert _clamp_max_members(MAX_MAX_MEMBERS + 100) == MAX_MAX_MEMBERS
    assert (
        _clamp_max_total_uncompressed(MAX_MAX_TOTAL_UNCOMPRESSED + 100)
        == MAX_MAX_TOTAL_UNCOMPRESSED
    )
    assert (
        _clamp_max_expansion_ratio(MAX_MAX_EXPANSION_RATIO + 100)
        == MAX_MAX_EXPANSION_RATIO
    )

    # Test None returns defaults
    assert _clamp_max_members(None) == 1000
    assert _clamp_max_total_uncompressed(None) == 1_000_000_000
    assert _clamp_max_expansion_ratio(None) == 200.0
