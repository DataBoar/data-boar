"""A control character in one cell must not cost the whole workbook."""

from __future__ import annotations

import pandas as pd

from core.database import LocalDBManager
from report.excel_sanitizer import excel_sanitize_cell
from report.generator import generate_report


def _report(tmp_path, *, file_name: str, details: str) -> pd.ExcelFile:
    mgr = LocalDBManager(str(tmp_path / "audit.db"))
    try:
        mgr.set_current_session_id("s1")
        mgr.create_session_record("s1")
        mgr.save_finding(
            "filesystem",
            target_name="T1",
            path="/data",
            file_name=file_name,
            sensitivity_level="HIGH",
            pattern_detected="LGPD_CPF",
            norm_tag="LGPD Art. 5",
            ml_confidence=90,
        )
        mgr.save_failure("T1", "error", details)
        mgr.finish_session("s1")
        path = generate_report(mgr, "s1", output_dir=str(tmp_path / "out"))
    finally:
        mgr.dispose()
    assert path is not None
    return pd.ExcelFile(path)


def test_control_character_in_file_name_keeps_the_report(tmp_path) -> None:
    with _report(tmp_path, file_name="folha\x0b2026.txt", details="timeout") as xl:
        text = pd.read_excel(xl, sheet_name="Filesystem findings").to_string()
    assert "folha2026.txt" in text


def test_nul_in_failure_details_keeps_the_report(tmp_path) -> None:
    with _report(tmp_path, file_name="a.txt", details="bad\x00header") as xl:
        text = pd.read_excel(xl, sheet_name="Scan failures").to_string()
    assert "badheader" in text


def test_removed_control_character_does_not_uncover_a_formula() -> None:
    assert excel_sanitize_cell("\x00=1+1") == "'=1+1"


def test_tab_and_line_breaks_stay() -> None:
    assert excel_sanitize_cell("a\tb\r\nc") == "a\tb\r\nc"
