"""Unit tests for task 5.28 (`docs/desenho/5.28.md`, issue #2591).

Tests that unreadable spreadsheets record scan failures instead of being silently skipped.
"""

from __future__ import annotations

import os
import random

import pytest

from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR,
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
)
from tests.test_blockers_fix_round6 import _build_zip, _xlsx_members
from tests.test_blockers_fix_round4 import _run_with_peak


def _corrupted_bytes(seed: int) -> bytes:
    """Random 10KB bytes that are not valid ZIP or OLE."""
    data = random.Random(seed).randbytes(10240)
    assert not data.startswith(b"PK\x03\x04"), "Must not start with ZIP header"
    assert not data.startswith(bytes.fromhex("D0CF11E0")), (
        "Must not start with OLE header"
    )
    return data


# D5.28-1: corrupted .xls (random bytes) records archive_read_error
def test_D5_28_1_corrupted_xls_records_archive_read_error(tmp_path):
    """A .xls with 10KB random bytes records archive_read_error citing the file name."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "corrompido.xls").write_bytes(_corrupted_bytes(2591))

    yml = '  extensions: [".xls"]\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yml)

    failures = db.failures
    assert any(
        reason == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
        and "corrompido.xls" in (details or "")
        and "unreadable spreadsheet" in details
        for _target_name, reason, details in failures
    ), f"Expected archive_read_error for corrompido.xls; got {failures}"


# D5.28-2: corrupted .xlsb (random bytes, not ZIP) records archive_read_error
def test_D5_28_2_corrupted_xlsb_records_archive_read_error(tmp_path):
    """A .xlsb that is not a ZIP package records archive_read_error before engine selection."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "corrompido.xlsb").write_bytes(_corrupted_bytes(2591))

    yml = '  extensions: [".xlsb"]\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yml)

    failures = db.failures
    assert any(
        reason == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
        and "corrompido.xlsb" in (details or "")
        and "not a ZIP package" in details
        for _target_name, reason, details in failures
    ), f"Expected archive_read_error for corrompido.xlsb; got {failures}"


# D5.28-3: .xls with OLE header + ImportError on read_excel -> missing_optional_dependency
def test_D5_28_3_xls_missing_reader_import_error(tmp_path, monkeypatch):
    """An .xls with OLE header and no reader installed records missing_optional_dependency."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Build a minimal .xls: OLE header + random data
    # OLE magic bytes: D0CF11E0... (compound file header)
    ole_magic = bytes.fromhex("D0CF11E0")
    (data_dir / "sem_leitor.xls").write_bytes(
        ole_magic + random.Random(2591).randbytes(9824)
    )

    # Monkeypatch pd.read_excel to raise ImportError
    import pandas as pd

    real_read_excel = pd.read_excel

    def fake_read_excel(*args, **kwargs):
        raise ImportError("Import python-calamine failed")

    monkeypatch.setattr(pd, "read_excel", fake_read_excel)

    db, _peak = _run_with_peak(tmp_path, data_dir, '  extensions: [".xls"]\n')

    failures = db.failures
    assert any(
        f[1] == "missing_optional_dependency"
        and "sem_leitor.xls" in (f[2] or "")
        and "no reader installed for .xls" in f[2]
        for f in failures
    ), f"Expected missing_optional_dependency for sem_leitor.xls; got {failures}"

    # Ensure we didn't also get an archive_read_error
    assert not any(f[1] == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR for f in failures), (
        f"Should not have archive_read_error alongside missing_optional_dependency; got {failures}"
    )

    monkeypatch.setattr(pd, "read_excel", real_read_excel)


# D5.28-4: corrupted .xlsx ZIP (valid ZIP but corrupted workbook.xml) records archive_read_error
def test_D5_28_4_corrupted_xlsx_within_zip(tmp_path):
    """A valid .xlsx ZIP with corrupted xl/workbook.xml records archive_read_error."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Build minimal xlsx with corrupted workbook.xml
    members = _xlsx_members(tmp_path)
    for m in members:
        if m["name"] == "xl/workbook.xml":
            m["data"] = b"corrupted: not valid XML"
            break

    path = data_dir / "corrompido.xlsx"
    _build_zip(path, members)

    yml = '  extensions: [".xlsx"]\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yml)

    failures = db.failures
    assert any(
        reason == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR
        and "corrompido.xlsx" in (details or "")
        and "unreadable spreadsheet" in details
        for _target_name, reason, details in failures
    ), f"Expected archive_read_error for corrompido.xlsx; got {failures}"


# D5.28-5: password-protected encrypted .xlsx with ImportError after decryption -> missing_optional_dependency
def test_D5_28_5_encrypted_xlsx_import_error_after_decryption(tmp_path, monkeypatch):
    """An encrypted .xlsx where read_excel on decrypted buffer raises ImportError
    records missing_optional_dependency with 'after decryption'."""
    from tests.test_blockers_fix_round7 import _encrypt_office_zip, _PW

    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Build password-protected xlsx
    members = _xlsx_members(tmp_path)
    plain_path = data_dir / "protegido.xlsx.plain"
    _build_zip(plain_path, members)
    (data_dir / "protegido.xlsx").write_bytes(
        _encrypt_office_zip(plain_path.read_bytes(), _PW)
    )
    plain_path.unlink()

    # Monkeypatch pd.read_excel on the decrypted path to raise ImportError
    import pandas as pd

    real_read_excel = pd.read_excel

    def fake_read_excel_decrypted(*args, **kwargs):
        raise ImportError("Import python-calamine failed")

    monkeypatch.setattr(pd, "read_excel", fake_read_excel_decrypted)

    yaml = f'  extensions: [".xlsx"]\n  file_passwords:\n    ".xlsx": "{_PW}"\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yaml)

    failures = db.failures
    assert any(
        f[1] == "missing_optional_dependency"
        and "protegido.xlsx" in (f[2] or "")
        and "after decryption" in f[2]
        for f in failures
    ), (
        f"Expected missing_optional_dependency with 'after decryption' for protegido.xlsx; got {failures}"
    )
    assert not any(f[1] == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR for f in failures), (
        f"Should not have archive_read_error; got {failures}"
    )

    monkeypatch.setattr(pd, "read_excel", real_read_excel)


# D5.28-6: stat() OSError in ceiling check -> archive_read_error
def test_D5_28_6_stat_oserror_in_ceiling(tmp_path):
    """When path.stat() raises OSError in the size ceiling check, record archive_read_error."""
    from connectors.filesystem_connector import _read_text_sample
    from unittest.mock import patch

    corrupted_bytes = _corrupted_bytes(2591)

    path = tmp_path / "corrompido.xlsb"
    path.write_bytes(corrupted_bytes)

    failures: list[tuple[str, str, str]] = []

    # Patch the stat method on the specific path instance
    with patch.object(type(path), "stat") as mock_stat:
        # Configure mock to raise OSError when called
        mock_stat.side_effect = OSError("simulated stat error")

        result = _read_text_sample(
            path,
            ".xlsb",
            100,
            {},
            on_read_barrier=lambda r, d: failures.append((path.name, r, d)),
        )

    assert result == "", f"Expected empty string, got {result!r}"
    assert any(
        r == SCAN_FAILURE_REASON_ARCHIVE_READ_ERROR and "cannot stat file" in d
        for _name, r, d in failures
    ), (
        f"Expected archive_read_error 'cannot stat file' for corrompido.xlsb; got {failures}"
    )


# D5.28-7 (regression): valid .xlsx with synthetic CPF -> finding, no failure
def test_D5_28_7_valid_xlsx_finding_present_no_failure(tmp_path):
    """A valid .xlsx with a synthetic CPF produces a finding and no failure."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    members = _xlsx_members(tmp_path)
    path = data_dir / "valido.xlsx"
    _build_zip(path, members)

    yml = '  extensions: [".xlsx"]\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yml)

    # Check no failures
    assert db.failures == [], f"Expected no failures; got {db.failures}"

    # Check finding exists
    assert any(
        f.get("file_name") == "valido.xlsx" and f.get("pattern_detected") == "LGPD_CPF"
        for f in db.findings
    ), f"Expected LGPD_CPF finding for valido.xlsx; got {db.findings}"


# D5.28-8: ceiling tests from round7 continue to pass unchanged
@pytest.mark.parametrize("ext", [".xls", ".xlsb", ".xlsx", ".xlsm"])
def test_D5_28_8_spreadsheet_over_size_ceiling_is_refused_before_pandas(
    tmp_path, monkeypatch, ext
):
    """A file above max_inner_size never reaches read_excel (#2586 item 7).
    This is a copy of the regression test to ensure it continues working.
    """
    import pandas as pd

    calls = []
    monkeypatch.setattr(pd, "read_excel", lambda *a, **k: calls.append(a))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / f"big{ext}").write_bytes(os.urandom(1_200_000))
    yaml = f'  extensions: ["{ext}"]\n  max_inner_size: 1048576\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yaml)
    over = [
        f for f, r, d in db.failures if r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert calls == [], "read_excel ran on an oversized file"
    assert len(over) == 1, db.failures
