"""Tests for password-protected Office files (DOCX, PPTX, XLSX) using msoffcrypto-tool (#2459)."""

from __future__ import annotations

import gc
import sys
from collections.abc import Generator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Reasons from core.archives
SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD = "encrypted_no_password"
SCAN_FAILURE_REASON_WRONG_PASSWORD = "wrong_password"


@pytest.fixture(autouse=True)
def _force_gc_after_test() -> Generator[None, None, None]:
    """Force garbage collection after each test to catch unclosed file handles (ResourceWarning)."""
    yield
    # Force multiple GC cycles to catch unclosed file handles in docx/pptx/openpyxl
    for _ in range(3):
        gc.collect()


def _cleanup_open_files() -> None:
    """Explicitly clean up any open file handles from docx/pptx/openpyxl libraries."""
    gc.collect()


@pytest.fixture(autouse=True)
def _clear_msoffcrypto_module() -> Generator[None, None, None]:
    """Clear msoffcrypto module cache between tests."""
    sys.modules.pop("msoffcrypto", None)
    sys.modules.pop("msoffcrypto.tool", None)
    yield
    sys.modules.pop("msoffcrypto", None)
    sys.modules.pop("msoffcrypto.tool", None)


class _FakeOfficeFile:
    """Mock msoffcrypto.tool.OfficeFile for testing."""

    def __init__(
        self, content: bytes, encrypted: bool = True, password: str = "test123"
    ):
        self._content = content
        self._encrypted = encrypted
        self._password = password
        self._decrypted = False

    def is_encrypted(self) -> bool:
        return self._encrypted

    def load_key(self, password: bytes | str) -> None:
        if isinstance(password, bytes):
            password = password.decode("utf-8")
        if password != self._password:
            raise ValueError("Incorrect password")
        self._decrypted = True

    def save(self, output) -> None:
        if not self._decrypted:
            raise ValueError("File not decrypted")
        output.write(self._content)


# --- Test data fixtures --------------------------------------------------------


# Helper to create a password-protected DOCX file using msoffcrypto
def _create_encrypted_docx(path: Path, content: str, password: str) -> None:
    """Create a password-protected DOCX file for testing."""
    from msoffcrypto import OfficeFile
    from docx import Document
    from io import BytesIO

    # Create a simple DOCX content
    doc = Document()
    doc.add_paragraph(content)
    bio = BytesIO()
    doc.save(bio)
    bio.seek(0)

    # Encrypt with msoffcrypto - use separate buffers for input and output
    ofile = OfficeFile(BytesIO(bio.read()))
    out_bio = BytesIO()
    ofile.encrypt(password, out_bio)  # type: ignore[attr-defined]
    out_bio.seek(0)
    path.write_bytes(out_bio.read())


def _create_encrypted_pptx(path: Path, password: str) -> None:
    """Create a password-protected PPTX file for testing."""
    from msoffcrypto import OfficeFile
    from pptx import Presentation
    from io import BytesIO

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    # type narrowing for pyright - these exist at runtime
    slide.shapes.title.text = "Test Slide"  # type: ignore[attr-defined]
    slide.placeholders[1].text = "Password protected content"  # type: ignore[attr-defined]

    bio = BytesIO()
    prs.save(bio)
    bio.seek(0)

    ofile = OfficeFile(BytesIO(bio.read()))
    out_bio = BytesIO()
    ofile.encrypt(password, out_bio)  # type: ignore[attr-defined]
    out_bio.seek(0)
    path.write_bytes(out_bio.read())


def _create_encrypted_xlsx(path: Path, password: str) -> None:
    """Create a password-protected XLSX file for testing."""
    from msoffcrypto import OfficeFile
    from openpyxl import Workbook
    from io import BytesIO

    wb = Workbook()
    ws = wb.active
    # wb.active is never None for a new Workbook, but pyright doesn't know that
    assert ws is not None
    ws["A1"] = "Test"
    ws["B1"] = "Password protected data"

    bio = BytesIO()
    wb.save(bio)
    bio.seek(0)

    ofile = OfficeFile(BytesIO(bio.read()))
    out_bio = BytesIO()
    ofile.encrypt(password, out_bio)  # type: ignore[attr-defined]
    out_bio.seek(0)
    path.write_bytes(out_bio.read())


# --- Test: DOCX password protected ---


def test_docx_password_protected_correct_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .docx with correct password should be read."""
    # Create encrypted DOCX using helper
    _create_encrypted_docx(
        tmp_path / "protected.docx", "CPF 123.456.789-00 secret data", "test123"
    )

    # Test reading with correct password
    from connectors.filesystem_connector import _read_text_sample

    text = _read_text_sample(
        tmp_path / "protected.docx", ".docx", 500, {".docx": "test123"}
    )
    assert "CPF" in text
    assert "secret" in text


def test_docx_password_protected_wrong_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .docx with wrong password should record scan_failure."""
    # Create encrypted DOCX using helper
    _create_encrypted_docx(
        tmp_path / "protected.docx", "CPF 123.456.789-00 secret data", "test123"
    )

    # Test reading with wrong password - should record failure
    from connectors.filesystem_connector import FilesystemConnector

    class _DummyDB:
        def __init__(self):
            self.failures = []
            self.findings = []

        def save_failure(self, target_name, reason, details):
            self.failures.append((target_name, reason, details))

        def save_finding(self, *args, **kwargs):
            self.findings.append(kwargs)

    db = _DummyDB()
    scanner = MagicMock()
    scanner.scan_file_content.return_value = None

    # Run connector with wrong password
    target = {
        "name": "test",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": False,
        "file_scan": {
            "extensions": [".docx"],
            "file_passwords": {".docx": "wrong_password"},
        },
    }

    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".docx"],
        file_passwords={".docx": "wrong_password"},
    )
    connector.run()

    # Check that failure was recorded
    wrong_failures = [f for f in db.failures if f[1] == "wrong_password"]
    assert len(wrong_failures) >= 1
    assert "protected.docx" in wrong_failures[0][2]


def test_docx_password_protected_no_password_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .docx without password in config should record scan_failure."""
    # Create encrypted DOCX using helper
    _create_encrypted_docx(
        tmp_path / "protected.docx", "CPF 123.456.789-00 secret data", "test123"
    )

    from connectors.filesystem_connector import FilesystemConnector
    from unittest.mock import MagicMock

    class _DummyDB:
        def __init__(self):
            self.failures = []
            self.findings = []

        def save_failure(self, target_name, reason, details):
            self.failures.append((target_name, reason, details))

        def save_finding(self, *args, **kwargs):
            self.findings.append(kwargs)

    db = _DummyDB()
    scanner = MagicMock()
    scanner.scan_file_content.return_value = None

    target = {
        "name": "test",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": False,
        "file_scan": {
            "extensions": [".docx"],
            "file_passwords": {},  # No password provided
        },
    }

    connector = FilesystemConnector(
        target, scanner, db, extensions=[".docx"], file_passwords={}
    )
    connector.run()

    # Check that failure was recorded
    encrypted_failures = [f for f in db.failures if f[1] == "encrypted_no_password"]
    assert len(encrypted_failures) >= 1
    assert "protected.docx" in encrypted_failures[0][2]


# --- Test: PPTX password protected ---


def test_pptx_password_protected_correct_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .pptx with correct password should be read."""
    # Create encrypted PPTX using helper
    _create_encrypted_pptx(tmp_path / "protected.pptx", "test123")

    # Test reading with correct password
    from connectors.filesystem_connector import _read_text_sample

    text = _read_text_sample(
        tmp_path / "protected.pptx", ".pptx", 500, {".pptx": "test123"}
    )
    assert "Test Slide" in text
    assert "Password protected content" in text


def test_pptx_password_protected_wrong_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .pptx with wrong password should record scan_failure."""
    # Create encrypted PPTX using helper
    _create_encrypted_pptx(tmp_path / "protected.pptx", "test123")

    from connectors.filesystem_connector import FilesystemConnector
    from unittest.mock import MagicMock

    class _DummyDB:
        def __init__(self):
            self.failures = []
            self.findings = []

        def save_failure(self, target_name, reason, details):
            self.failures.append((target_name, reason, details))

        def save_finding(self, *args, **kwargs):
            self.findings.append(kwargs)

    db = _DummyDB()
    scanner = MagicMock()
    scanner.scan_file_content.return_value = None

    target = {
        "name": "test",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": False,
        "file_scan": {
            "extensions": [".pptx"],
            "file_passwords": {".pptx": "wrong_password"},
        },
    }

    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".pptx"],
        file_passwords={".pptx": "wrong_password"},
    )
    connector.run()

    wrong_failures = [f for f in db.failures if f[1] == "wrong_password"]
    assert len(wrong_failures) >= 1
    assert "protected.pptx" in wrong_failures[0][2]


# --- Test: XLSX password protected ---


def test_xlsx_password_protected_correct_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .xlsx with correct password should be read."""
    # Create encrypted XLSX using helper
    _create_encrypted_xlsx(tmp_path / "protected.xlsx", "test123")

    # Test reading with correct password
    from connectors.filesystem_connector import _read_text_sample

    text = _read_text_sample(
        tmp_path / "protected.xlsx", ".xlsx", 500, {".xlsx": "test123"}
    )
    assert "Test" in text
    assert "Password protected data" in text


def test_xlsx_password_protected_wrong_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .xlsx with wrong password should record scan_failure."""
    # Create encrypted XLSX using helper
    _create_encrypted_xlsx(tmp_path / "protected.xlsx", "test123")

    from connectors.filesystem_connector import FilesystemConnector
    from unittest.mock import MagicMock

    class _DummyDB:
        def __init__(self):
            self.failures = []
            self.findings = []

        def save_failure(self, target_name, reason, details):
            self.failures.append((target_name, reason, details))

        def save_finding(self, *args, **kwargs):
            self.findings.append(kwargs)

    db = _DummyDB()
    scanner = MagicMock()
    scanner.scan_file_content.return_value = None

    target = {
        "name": "test",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": False,
        "file_scan": {
            "extensions": [".xlsx"],
            "file_passwords": {".xlsx": "wrong_password"},
        },
    }

    connector = FilesystemConnector(
        target,
        scanner,
        db,
        extensions=[".xlsx"],
        file_passwords={".xlsx": "wrong_password"},
    )
    connector.run()

    wrong_failures = [f for f in db.failures if f[1] == "wrong_password"]
    assert len(wrong_failures) >= 1
    assert "protected.xlsx" in wrong_failures[0][2]


def test_xlsx_password_protected_no_password_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Password-protected .xlsx without password in config should record scan_failure."""
    # Create encrypted XLSX using helper
    _create_encrypted_xlsx(tmp_path / "protected.xlsx", "test123")

    from connectors.filesystem_connector import FilesystemConnector
    from unittest.mock import MagicMock

    class _DummyDB:
        def __init__(self):
            self.failures = []
            self.findings = []

        def save_failure(self, target_name, reason, details):
            self.failures.append((target_name, reason, details))

        def save_finding(self, *args, **kwargs):
            self.findings.append(kwargs)

    db = _DummyDB()
    scanner = MagicMock()
    scanner.scan_file_content.return_value = None

    target = {
        "name": "test",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": False,
        "file_scan": {
            "extensions": [".xlsx"],
            "file_passwords": {},
        },
    }

    connector = FilesystemConnector(
        target, scanner, db, extensions=[".xlsx"], file_passwords={}
    )
    connector.run()

    encrypted_failures = [f for f in db.failures if f[1] == "encrypted_no_password"]
    assert len(encrypted_failures) >= 1
    assert "protected.xlsx" in encrypted_failures[0][2]


# --- Test: scan_failures recording ---


def test_password_protected_office_records_scan_failure_wrong_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wrong password should record scan_failure with reason 'wrong_password'."""
    # This is covered by the individual format tests above
    pass


def test_password_protected_office_records_scan_failure_no_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing password should record scan_failure with reason 'encrypted_no_password'."""
    # This is covered by the individual format tests above
    pass


# --- Test: file_scan.file_passwords configuration ---


def test_file_passwords_config_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """file_scan.file_passwords should accept extension keys and 'default'."""
    from connectors.filesystem_connector import FilesystemConnector
    from unittest.mock import MagicMock

    class _DummyDB:
        def __init__(self):
            self.failures = []
            self.findings = []

        def save_failure(self, target_name, reason, details):
            self.failures.append((target_name, reason, details))

        def save_finding(self, *args, **kwargs):
            self.findings.append(kwargs)

    # Test with extension key
    target = {
        "name": "test",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": False,
        "file_scan": {
            "extensions": [".docx"],
            "file_passwords": {".docx": "test123"},
        },
    }

    connector = FilesystemConnector(
        target,
        MagicMock(),
        _DummyDB(),
        extensions=[".docx"],
        file_passwords={".docx": "test123"},
    )
    assert connector.file_passwords.get(".docx") == "test123"

    # Test with default key
    target2 = {
        "name": "test",
        "type": "filesystem",
        "path": str(tmp_path),
        "recursive": False,
        "file_scan": {
            "extensions": [".docx"],
            "file_passwords": {"default": "default123"},
        },
    }

    connector2 = FilesystemConnector(
        target2,
        MagicMock(),
        _DummyDB(),
        extensions=[".docx"],
        file_passwords={"default": "default123"},
    )
    assert connector2.file_passwords.get("default") == "default123"


def test_read_text_sample_docx_password_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_read_text_sample should handle password-protected .docx via file_passwords."""
    # Create encrypted DOCX using helper
    _create_encrypted_docx(
        tmp_path / "protected.docx", "CPF 123.456.789-00 secret data", "test123"
    )

    # Test reading with correct password
    from connectors.filesystem_connector import _read_text_sample

    text = _read_text_sample(
        tmp_path / "protected.docx", ".docx", 500, {".docx": "test123"}
    )
    assert "CPF" in text
    assert "secret" in text


def test_read_text_sample_pptx_password_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_read_text_sample should handle password-protected .pptx via file_passwords."""
    # Create encrypted PPTX using helper
    _create_encrypted_pptx(tmp_path / "protected.pptx", "test123")

    # Test reading with correct password
    from connectors.filesystem_connector import _read_text_sample

    text = _read_text_sample(
        tmp_path / "protected.pptx", ".pptx", 500, {".pptx": "test123"}
    )
    assert "Test Slide" in text
    assert "Password protected content" in text


def test_read_text_sample_xlsx_password_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_read_text_sample should handle password-protected .xlsx via file_passwords."""
    # Create encrypted XLSX using helper
    _create_encrypted_xlsx(tmp_path / "protected.xlsx", "test123")

    # Test reading with correct password
    from connectors.filesystem_connector import _read_text_sample

    text = _read_text_sample(
        tmp_path / "protected.xlsx", ".xlsx", 500, {".xlsx": "test123"}
    )
    assert "Test" in text
    assert "Password protected data" in text


def test_scan_archive_password_protected_office_inner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Encrypted Office file inside archive should respect file_passwords."""
    from msoffcrypto import OfficeFile
    from docx import Document
    from io import BytesIO
    import zipfile
    from connectors.filesystem_connector import scan_archive_at_path
    from unittest.mock import MagicMock

    class _DummyDB:
        def __init__(self):
            self.failures = []
            self.findings = []

        def save_failure(self, target_name, reason, details):
            self.failures.append((target_name, reason, details))

        def save_finding(self, *args, **kwargs):
            self.findings.append(kwargs)

    # Create encrypted DOCX inside a ZIP using helper
    root = tmp_path / "root"
    root.mkdir()
    zip_path = root / "bundle.zip"

    doc = Document()
    doc.add_paragraph("CPF 123.456.789-00 inside archive")
    bio = BytesIO()
    doc.save(bio)
    bio.seek(0)

    ofile = OfficeFile(BytesIO(bio.getvalue()))
    out_bio = BytesIO()
    ofile.encrypt("test123", out_bio)  # type: ignore[attr-defined]
    out_bio.seek(0)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("protected.docx", out_bio.getvalue())

    db = _DummyDB()
    scanner = MagicMock()
    scanner.scan_file_content.return_value = {
        "sensitivity_level": "HIGH",
        "pattern_detected": "SYNTHETIC_PROBE_FIXTURE",
        "norm_tag": "CPF",
        "ml_confidence": 0.9,
    }

    scan_archive_at_path(
        archive_path=zip_path,
        archive_display_name=zip_path.name,
        target_name="T",
        path_display=str(tmp_path),
        scanner=scanner,
        db_manager=db,
        extensions={".docx"},
        max_inner_size=1_000_000,
        file_passwords={".docx": "test123"},
        file_sample_max_chars=5000,
    )

    # Check that findings were created (not failures)
    assert len(db.findings) >= 1
    assert any("CPF" in str(f) for f in db.findings)
    assert len(db.failures) == 0


# --- Test: ODF encryption detection ---


def _create_encrypted_odf_manifest_fixture(path: Path) -> None:
    """Create a synthetic ODF-like fixture with encryption-data in manifest (not actually encrypted)."""
    import zipfile
    from xml.etree.ElementTree import Element, SubElement, tostring

    # Create a minimal ODF structure with encryption-data in manifest
    manifest_ns = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
    manifest_root = Element(f"{{{manifest_ns}}}manifest")

    # Add file entry for content.xml with encryption-data
    file_entry = SubElement(manifest_root, f"{{{manifest_ns}}}file-entry")
    file_entry.set(f"{{{manifest_ns}}}full-path", "content.xml")
    file_entry.set(
        f"{{{manifest_ns}}}media-type", "application/vnd.oasis.opendocument.text"
    )
    enc_data = SubElement(file_entry, f"{{{manifest_ns}}}encryption-data")
    enc_data.set(
        f"{{{manifest_ns}}}checksum-type",
        "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0#sha256",
    )
    enc_data.set(f"{{{manifest_ns}}}checksum", "dummy-checksum")

    manifest_xml = tostring(manifest_root, encoding="utf-8", xml_declaration=True)

    # Create a minimal content.xml (empty but valid)
    content_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
                         xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
    <office:body><office:text/></office:body>
</office:document-content>"""

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/manifest.xml", manifest_xml)
        z.writestr("content.xml", content_xml)
        # Add a dummy mimetype
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")


def _create_normal_odf_fixture(path: Path) -> None:
    """Create a normal (non-encrypted) ODF fixture."""
    import zipfile

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr(
            "content.xml",
            b"""<?xml version="1.0"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0">
    <office:body><office:text><text:p>Hello</text:p></office:text></office:body>
</office:document-content>""",
        )


def _create_corrupt_odf_fixture(path: Path) -> None:
    """Create a corrupt ODF file (not encrypted, just invalid)."""
    import zipfile

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/manifest.xml", b"not valid xml")
        z.writestr("content.xml", b"not valid xml")
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")


def test_odf_encrypted_detected(tmp_path: Path) -> None:
    """Encrypted ODF-like fixture should be detected as encrypted by manifest check."""
    from connectors.filesystem_connector import _is_odf_encrypted

    encrypted_odf = tmp_path / "encrypted.odt"
    _create_encrypted_odf_manifest_fixture(encrypted_odf)

    # Should be detected as encrypted (has encryption-data in manifest)
    assert _is_odf_encrypted(encrypted_odf) is True


def test_odf_not_encrypted_detected(tmp_path: Path) -> None:
    """Normal (non-encrypted) ODF-like fixture should NOT be detected as encrypted."""
    from connectors.filesystem_connector import _is_odf_encrypted

    normal_odf = tmp_path / "normal.odt"
    _create_normal_odf_fixture(normal_odf)

    # Should NOT be detected as encrypted (no encryption-data in manifest)
    assert _is_odf_encrypted(normal_odf) is False


def test_odf_corrupt_not_marked_encrypted(tmp_path: Path) -> None:
    """Corrupt ODF should not be marked as encrypted; should return empty text."""
    from connectors.filesystem_connector import _read_text_sample

    corrupt_odf = tmp_path / "corrupt.odt"
    _create_corrupt_odf_fixture(corrupt_odf)

    # Should return empty string, not call on_read_barrier for encryption
    barrier_called = []

    def dummy_barrier(reason, details):
        barrier_called.append((reason, details))

    text = _read_text_sample(
        corrupt_odf, ".odt", 500, {}, on_read_barrier=dummy_barrier
    )
    assert text == ""
    # Barrier should NOT be called with encrypted_no_password for corrupt file
    encrypted_calls = [c for c in barrier_called if c[0] == "encrypted_no_password"]
    assert len(encrypted_calls) == 0, (
        f"Expected no encrypted_no_password calls, got: {encrypted_calls}"
    )


def test_odf_encrypted_manifest_detected(tmp_path: Path) -> None:
    """ODF with encryption-data in manifest should be detected by _is_odf_encrypted."""
    from connectors.filesystem_connector import _is_odf_encrypted

    encrypted_odf = tmp_path / "encrypted.odt"
    _create_encrypted_odf_manifest_fixture(encrypted_odf)

    # The detection function should identify it as encrypted
    assert _is_odf_encrypted(encrypted_odf) is True


def test_tampered_encrypted_file_verify_integrity(tmp_path: Path) -> None:
    """Wrong password should fail with verify_integrity=True and reach wrong_password barrier."""
    from connectors.filesystem_connector import _read_password_protected_office

    # Create encrypted DOCX
    from msoffcrypto import OfficeFile
    from docx import Document
    from io import BytesIO

    doc = Document()
    doc.add_paragraph("CPF 123.456.789-00 secret data")
    bio = BytesIO()
    doc.save(bio)
    bio.seek(0)
    ofile = OfficeFile(BytesIO(bio.read()))
    out_bio = BytesIO()
    ofile.encrypt("test123", out_bio)  # type: ignore[attr-defined]
    out_bio.seek(0)
    test_file = tmp_path / "protected.docx"
    test_file.write_bytes(out_bio.read())

    barrier_called = []

    def dummy_barrier(reason, details):
        barrier_called.append((reason, details))

    # With verify_integrity=True, wrong password should fail with wrong_password barrier
    result = _read_password_protected_office(
        test_file, ".docx", "wrong_password", 500, dummy_barrier
    )
    assert result is None
    # Should have called wrong_password barrier
    wrong_calls = [c for c in barrier_called if c[0] == "wrong_password"]
    assert len(wrong_calls) == 1, f"Expected wrong_password call, got: {barrier_called}"

    # Correct password should still work
    barrier_called.clear()
    result = _read_password_protected_office(
        test_file, ".docx", "test123", 500, dummy_barrier
    )
    assert result is not None
    assert "CPF" in result


def test_odf_manifest_with_external_entity_rejected(tmp_path: Path) -> None:
    """ODF manifest with external entity/DTD must not be parsed (defusedxml blocks it)."""
    import zipfile
    from connectors.filesystem_connector import _is_odf_encrypted

    # Create a manifest with external entity reference (XXE attack vector)
    # defusedxml should reject this and raise DefusedXmlException
    manifest_with_entity = b"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE manifest [
    <!ENTITY xxe SYSTEM "file:///etc/passwd">
]>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">
    <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="application/vnd.oasis.opendocument.text"/>
</manifest:manifest>"""

    content_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
                         xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
    <office:body><office:text/></office:body>
</office:document-content>"""

    malicious_odf = tmp_path / "malicious.odt"
    with zipfile.ZipFile(malicious_odf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/manifest.xml", manifest_with_entity)
        z.writestr("content.xml", content_xml)
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")

    # defusedxml should reject the external entity, function should return False (not encrypted)
    # because the parse fails and we treat parse failure as "not encrypted"
    assert _is_odf_encrypted(malicious_odf) is False


def test_odf_manifest_malformed_returns_not_encrypted(tmp_path: Path) -> None:
    """Malformed (not well-formed) manifest.xml must not raise; function returns False."""
    import zipfile
    from connectors.filesystem_connector import _is_odf_encrypted

    # Create a manifest with invalid XML (not well-formed)
    malformed_manifest = b"<not xml"

    content_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
                         xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
    <office:body><office:text/></office:body>
</office:document-content>"""

    malformed_odf = tmp_path / "malformed.odt"
    with zipfile.ZipFile(malformed_odf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/manifest.xml", malformed_manifest)
        z.writestr("content.xml", content_xml)
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")

    # ParseError should be caught; function returns False (not encrypted)
    assert _is_odf_encrypted(malformed_odf) is False
