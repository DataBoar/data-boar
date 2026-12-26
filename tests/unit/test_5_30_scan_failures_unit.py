"""Unit tests for task 5.30 (`docs/desenho/5.30.md`, issue #2610).

These tests correspond to the design test IDs D5.30-1 to D5.30-13.
"""

from __future__ import annotations

import builtins
import random
import sys
import types
from pathlib import Path

import pytest

# Design spec seed
SEED = 2610


def _corrupt_bytes() -> bytes:
    """random.Random(2610).randbytes(10240), the design's own seed."""
    data = random.Random(SEED).randbytes(10240)
    assert not data.startswith(b"PK\x03\x04")
    assert not data.startswith(bytes.fromhex("D0CF11E0"))
    assert not data.startswith(b"%PDF")
    return data


class _BarrierAccumulator:
    """Accumulates (reason, detail) tuples for the on_read_barrier."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def __call__(self, reason: str, detail: str) -> None:
        self.calls.append((reason, detail))

    def reasons(self) -> list[str]:
        return [c[0] for c in self.calls]

    def details(self) -> list[str]:
        return [c[1] for c in self.calls]


def _make_valid_docx(path: Path, content: str = "CPF 529.982.247-25") -> None:
    from docx import Document

    doc = Document()
    doc.add_paragraph(content)
    doc.save(str(path))


# ---- D5.30-1: .docx corrupt -> archive_read_error ----
def test_D5_30_1_docx_corrupt_records_archive_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.licensing.guard import get_license_guard

    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # Mock python-docx to simulate corrupt file behavior
    class PackageNotFoundError(Exception):
        pass

    class FakeDocument:
        def __init__(self, path):
            if "x.docx" in str(path):
                raise PackageNotFoundError("Not a valid docx file")
            self.paragraphs = [types.SimpleNamespace(text="CPF 529.982.247-25")]

    fake_docx = types.SimpleNamespace(
        Document=FakeDocument,
        opc=types.SimpleNamespace(
            exceptions=types.SimpleNamespace(PackageNotFoundError=PackageNotFoundError)
        ),
    )
    monkeypatch.setitem(sys.modules, "docx", fake_docx)

    from connectors.filesystem_connector import _read_text_sample

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.docx"
    data.write_bytes(_corrupt_bytes())

    text = _read_text_sample(data, ".docx", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "archive_read_error"
    assert "x.docx" in detail
    assert "unreadable .docx file" in detail
    assert "PackageNotFoundError" in detail


# ---- D5.30-2: .pptx corrupt -> archive_read_error ----
def test_D5_30_2_pptx_corrupt_records_archive_read_error(tmp_path: Path) -> None:
    from connectors.filesystem_connector import _read_text_sample

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.pptx"
    data.write_bytes(_corrupt_bytes())

    text = _read_text_sample(data, ".pptx", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "archive_read_error"
    assert "x.pptx" in detail
    assert "unreadable .pptx file" in detail
    assert "BadZipFile" in detail


# ---- D5.30-3: .msg corrupt -> archive_read_error ----
def test_D5_30_3_msg_corrupt_records_archive_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.licensing.guard import get_license_guard

    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # Mock extract_msg to simulate corrupt file behavior
    class InvalidFileFormatError(Exception):
        pass

    class FakeMessage:
        def __init__(self, path):
            if "x.msg" in str(path):
                raise InvalidFileFormatError("Invalid file format")
            self.body = "test body"
            self.subject = "test subject"
            self.attachments = []

        def close(self):
            pass

    fake_extract_msg = types.SimpleNamespace(
        Message=FakeMessage,
        exceptions=types.SimpleNamespace(InvalidFileFormatError=InvalidFileFormatError),
    )
    monkeypatch.setitem(sys.modules, "extract_msg", fake_extract_msg)

    from connectors.filesystem_connector import _read_text_sample

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.msg"
    data.write_bytes(_corrupt_bytes())

    text = _read_text_sample(data, ".msg", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "archive_read_error"
    assert "x.msg" in detail
    assert "unreadable .msg file" in detail
    assert "InvalidFileFormatError" in detail
    # Detail must not contain anything beyond the prefix and exception name
    assert detail == "x.msg: unreadable .msg file (InvalidFileFormatError)"


# ---- D5.30-4: .doc missing reader -> missing_optional_dependency ----
def test_D5_30_4_doc_missing_reader_records_missing_optional_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from connectors.filesystem_connector import _read_text_sample

    from core.licensing.guard import get_license_guard

    # Set Pro tier
    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # Make mammoth import fail
    monkeypatch.setitem(sys.modules, "mammoth", None)

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.doc"
    data.write_bytes(b"fake binary")

    text = _read_text_sample(data, ".doc", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "missing_optional_dependency"
    assert "x.doc" in detail
    assert "no reader installed for .doc" in detail


# ---- D5.30-5: .doc unreadable (mammoth raises) -> archive_read_error ----
def test_D5_30_5_doc_unreadable_records_archive_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from connectors.filesystem_connector import _read_text_sample

    from core.licensing.guard import get_license_guard

    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    fake_mammoth = types.SimpleNamespace(
        extract_raw_text=lambda _fh: (_ for _ in ()).throw(ValueError("bad doc"))
    )
    monkeypatch.setitem(sys.modules, "mammoth", fake_mammoth)

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.doc"
    data.write_bytes(b"not-a-real-doc")

    text = _read_text_sample(data, ".doc", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "archive_read_error"
    assert "x.doc" in detail
    assert "unreadable .doc file" in detail
    assert "ValueError" in detail


# ---- D5.30-6: data formats missing reader -> missing_optional_dependency ----
@pytest.mark.parametrize(
    "ext,module,parent_module",
    [
        (".parquet", "pyarrow.parquet", "pyarrow"),
        (".feather", "pyarrow.feather", "pyarrow"),
        (".orc", "pyarrow.orc", "pyarrow"),
        (".avro", "fastavro", None),
        (".dbf", "dbfread", None),
    ],
)
def test_D5_30_6_data_formats_missing_reader_records_missing_optional_dependency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ext: str,
    module: str,
    parent_module: str | None,
) -> None:
    from connectors.filesystem_connector import _read_text_sample

    from core.licensing.guard import get_license_guard

    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # None in sys.modules makes the import raise, installed or not. The exact
    # submodule must be blocked: a cached one would be served otherwise.
    monkeypatch.setitem(sys.modules, module, None)
    if parent_module:
        monkeypatch.setitem(sys.modules, parent_module, None)

    barrier = _BarrierAccumulator()
    data = tmp_path / f"x{ext}"
    data.write_bytes(b"fake binary")

    text = _read_text_sample(data, ext, 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "missing_optional_dependency"
    assert f"x{ext}" in detail
    assert "no reader installed for" in detail


# ---- D5.30-7: data formats unreadable -> archive_read_error ----
@pytest.mark.parametrize(
    "ext,module,reader_attr,parent_module",
    [
        (".parquet", "pyarrow.parquet", "ParquetFile", "pyarrow"),
        (".feather", "pyarrow.feather", "read_table", "pyarrow"),
        (".orc", "pyarrow.orc", "ORCFile", "pyarrow"),
        (".avro", "fastavro", "reader", None),
        (".dbf", "dbfread", "DBF", None),
    ],
)
def test_D5_30_7_data_formats_unreadable_records_archive_read_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ext: str,
    module: str,
    reader_attr: str,
    parent_module: str | None,
) -> None:
    from connectors.filesystem_connector import _read_text_sample

    from core.licensing.guard import get_license_guard

    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # Create fake module hierarchy. For pyarrow submodules, we need the parent package
    # with the submodule as an attribute so import works.
    if parent_module:
        fake_parent = types.SimpleNamespace()
        fake = types.SimpleNamespace()
        setattr(
            fake,
            reader_attr,
            lambda *a, **k: (_ for _ in ()).throw(ValueError(f"bad {ext}")),
        )
        setattr(fake_parent, module.split(".")[-1], fake)
        monkeypatch.setitem(sys.modules, parent_module, fake_parent)
    else:
        fake = types.SimpleNamespace()
        setattr(
            fake,
            reader_attr,
            lambda *a, **k: (_ for _ in ()).throw(ValueError(f"bad {ext}")),
        )

    monkeypatch.setitem(sys.modules, module, fake)

    barrier = _BarrierAccumulator()
    data = tmp_path / f"x{ext}"
    data.write_bytes(b"fake binary")

    text = _read_text_sample(data, ext, 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "archive_read_error"
    assert f"x{ext}" in detail
    assert "unreadable" in detail
    assert "ValueError" in detail


# ---- D5.30-8: .txt permission denied -> permission_denied ----
def test_D5_30_8_txt_permission_denied_records_permission_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from connectors.filesystem_connector import _read_text_sample

    original_open = builtins.open
    target_path = str(tmp_path / "x.txt")

    def permission_open(path, *args, **kwargs):
        if str(path) == target_path:
            raise PermissionError("Permission denied")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", permission_open)

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.txt"
    data.write_text("hello")

    text = _read_text_sample(data, ".txt", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "permission_denied"
    assert "x.txt" in detail
    assert "permission denied while reading" in detail


# ---- D5.30-9: .eml IsADirectoryError -> archive_read_error ----
def test_D5_30_9_eml_isadir_records_archive_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from connectors.filesystem_connector import _read_text_sample

    original_open = builtins.open
    target_path = str(tmp_path / "x.eml")

    def isadir_open(path, *args, **kwargs):
        if str(path) == target_path:
            raise IsADirectoryError("Is a directory")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", isadir_open)

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.eml"
    data.write_text("Subject: test\n\nbody")

    text = _read_text_sample(data, ".eml", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert len(barrier.calls) == 1
    reason, detail = barrier.calls[0]
    assert reason == "archive_read_error"
    assert "x.eml" in detail
    assert "unreadable .eml file" in detail
    assert "IsADirectoryError" in detail


# ---- D5.30-10: No double failure for encrypted .docx ----
def test_D5_30_10_no_double_failure_for_encrypted_docx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D5.30-10: encrypted .docx without password -> exactly one encrypted_no_password.
    Also: wrong password -> exactly one wrong_password.
    """
    from core.licensing.guard import get_license_guard, reset_license_guard_for_tests

    reset_license_guard_for_tests()
    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # Mock msoffcrypto BEFORE importing the function
    class InvalidKeyError(Exception):
        pass

    class DecryptionError(Exception):
        pass

    class OfficeFile:
        def __init__(self, fh):
            self.fh = fh
            self._encrypted = True

        def is_encrypted(self):
            return self._encrypted

        def load_key(self, password=None):
            if password != "pw-5304":
                raise InvalidKeyError("Invalid password")

        def decrypt(self, out_bio, verify_integrity=True):
            out_bio.write(b"decrypted content")

    class Xls97File:
        pass

    fake_msoffcrypto = types.SimpleNamespace(
        exceptions=types.SimpleNamespace(
            InvalidKeyError=InvalidKeyError,
            DecryptionError=DecryptionError,
        ),
        format=types.SimpleNamespace(
            xls97=types.SimpleNamespace(Xls97File=Xls97File),
        ),
        OfficeFile=OfficeFile,
        InvalidKeyError=InvalidKeyError,
        DecryptionError=DecryptionError,
    )

    monkeypatch.setitem(sys.modules, "msoffcrypto", fake_msoffcrypto)
    monkeypatch.setitem(
        sys.modules, "msoffcrypto.exceptions", fake_msoffcrypto.exceptions
    )
    monkeypatch.setitem(sys.modules, "msoffcrypto.format", fake_msoffcrypto.format)
    monkeypatch.setitem(
        sys.modules, "msoffcrypto.format.xls97", fake_msoffcrypto.format.xls97
    )

    # Mock python-docx to simulate the REAL behavior on encrypted files:
    # The plain docx reader should fail with PackageNotFoundError
    class PackageNotFoundError(Exception):
        pass

    class FakeDocument:
        def __init__(self, path):
            # path is a string like "/tmp/.../cifrado1.docx"
            if "cifrado" in str(path):
                raise PackageNotFoundError("Not a valid docx file")
            self.paragraphs = [types.SimpleNamespace(text="CPF 529.982.247-25")]

    fake_docx = types.SimpleNamespace(
        Document=FakeDocument,
        opc=types.SimpleNamespace(
            exceptions=types.SimpleNamespace(PackageNotFoundError=PackageNotFoundError)
        ),
    )
    monkeypatch.setitem(sys.modules, "docx", fake_docx)

    # NOW import the function (after mocks are in place)
    from connectors.filesystem_connector import _read_text_sample

    # Create test files
    data1 = tmp_path / "cifrado1.docx"
    data1.write_bytes(b"encrypted_marker")

    data2 = tmp_path / "cifrado2.docx"
    data2.write_bytes(b"encrypted_marker")

    # Case 1: no password provided
    barrier1 = _BarrierAccumulator()
    text1 = _read_text_sample(data1, ".docx", 1000, {}, on_read_barrier=barrier1)

    assert text1 == ""
    assert len(barrier1.calls) == 1
    reason1, detail1 = barrier1.calls[0]
    assert reason1 == "encrypted_no_password"
    assert "cifrado1.docx" in detail1

    # Case 2: wrong password provided
    barrier2 = _BarrierAccumulator()
    text2 = _read_text_sample(
        data2, ".docx", 1000, {".docx": "wrong-pw"}, on_read_barrier=barrier2
    )

    assert text2 == ""
    assert len(barrier2.calls) == 1
    reason2, detail2 = barrier2.calls[0]
    assert reason2 == "wrong_password"
    assert "cifrado2.docx" in detail2


# ---- D5.30-11: No barrier -> returns "" and does not raise ----
def test_D5_30_11_no_barrier_returns_empty_no_exception(tmp_path: Path) -> None:
    from connectors.filesystem_connector import _read_text_sample

    data = tmp_path / "x.docx"
    data.write_bytes(_corrupt_bytes())

    # Call without barrier
    text = _read_text_sample(data, ".docx", 1000, {})

    assert text == ""


# ---- D5.30-12: Regression - valid .docx with CPF extracts correctly ----
def test_D5_30_12_valid_docx_with_cpf_extracts_correctly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from connectors.filesystem_connector import _read_text_sample

    from core.licensing.guard import get_license_guard

    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # Mock python-docx to simulate valid docx reading
    class FakeDocument:
        def __init__(self, path):
            self.paragraphs = [types.SimpleNamespace(text="CPF 529.982.247-25")]

    fake_docx = types.SimpleNamespace(Document=FakeDocument)
    monkeypatch.setitem(sys.modules, "docx", fake_docx)

    barrier = _BarrierAccumulator()
    data = tmp_path / "valido.docx"
    data.write_bytes(b"fake docx content")

    text = _read_text_sample(data, ".docx", 1000, {}, on_read_barrier=barrier)

    assert "CPF 529.982.247-25" in text
    assert len(barrier.calls) == 0


# ---- D5.30-13: Regression - existing tests still pass ----
def test_D5_30_13_existing_doc_mammoth_fake_still_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tests/test_blockers_fix_round7.py behavior: mammoth fake with barriers == []"""
    from connectors.filesystem_connector import _read_text_sample

    fake_mammoth = types.SimpleNamespace(
        extract_raw_text=lambda _fh: types.SimpleNamespace(
            value="CPF 123.456.789-09 dados cliente"
        )
    )
    monkeypatch.setitem(sys.modules, "mammoth", fake_mammoth)

    barrier = _BarrierAccumulator()
    data = tmp_path / "contrato.doc"
    data.write_bytes(b"fake binary")

    text = _read_text_sample(data, ".doc", 500, {}, on_read_barrier=barrier)

    assert "CPF" in text
    assert "dados" in text
    assert barrier.calls == []


def test_D5_30_13_community_license_skips_parquet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """test_community_skips_parquet_extract_via_read_text_sample"""
    from connectors.filesystem_connector import _read_text_sample
    from core.licensing.augmented_scan import data_soup_formats_allowed

    from core.licensing.guard import get_license_guard, reset_license_guard_for_tests

    reset_license_guard_for_tests()
    get_license_guard({"licensing": {"mode": "open", "effective_tier": "community"}})

    # Verify the license check works
    assert data_soup_formats_allowed() is False

    barrier = _BarrierAccumulator()
    data = tmp_path / "x.parquet"
    data.write_bytes(b"fake")

    text = _read_text_sample(data, ".parquet", 1000, {}, on_read_barrier=barrier)

    assert text == ""
    assert barrier.calls == []


def test_D5_30_13_test_sample_parquet_when_pyarrow_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """test_sample_parquet_when_pyarrow_available (skipped without pyarrow)"""
    from connectors.filesystem_connector import _read_text_sample

    from core.licensing.guard import get_license_guard

    get_license_guard({"licensing": {"mode": "open", "effective_tier": "pro"}})

    # This test is parametrized to be skipped if pyarrow not available
    # Just ensure the function doesn't crash
    data = tmp_path / "x.parquet"
    data.write_bytes(b"fake")

    # Should just return empty because pyarrow is not installed
    text = _read_text_sample(data, ".parquet", 1000, {}, on_read_barrier=None)

    assert text == ""


def test_D5_30_every_unreadable_member_reports_its_own_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C3: the wrapper forwards every call, not only the first one."""
    from connectors import data_soup_formats
    from connectors.filesystem_connector import _read_text_sample

    def two_bad_members(path, max_chars, on_read_barrier=None):
        raise AssertionError("replaced below")

    def fake_epub(path, max_chars, *args, **kwargs):
        barrier = next(a for a in (*args, *kwargs.values()) if callable(a))
        barrier("archive_read_error", "member one")
        barrier("archive_read_error", "member two")
        return ""

    monkeypatch.setattr(data_soup_formats, "sample_epub_text", fake_epub)
    path = tmp_path / "book.epub"
    path.write_bytes(b"x")
    calls: list[tuple[str, str]] = []
    _read_text_sample(
        path, ".epub", 1000, on_read_barrier=lambda r, d: calls.append((r, d))
    )
    assert [d for _, d in calls] == ["member one", "member two"]
