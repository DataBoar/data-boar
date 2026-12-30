"""Executive summary: worst risk, incomplete coverage and application findings."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.database import LocalDBManager
from core.recommendations import apg_lookup, apg_priority
from report.recommendation_engine import apg_row_for_pattern, top_n_recommendations
from report.session_export import export_session_formats

SID = "exec-status-0001"


def _finding(kind: str, pattern: str, level: str) -> dict:
    return {
        "source_type": kind,
        "target_name": "T1",
        "file_name": "a.txt",
        "path": "/data",
        "sensitivity_level": level,
        "pattern_detected": pattern,
        "norm_tag": "LGPD Art. 5",
        "ml_confidence": 80,
    }


def _executive_md(tmp_path: Path, findings: list[dict], *, failures: int = 0) -> str:
    db_path = tmp_path / "audit.db"
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"targets: []\nreport:\n  output_dir: {tmp_path.as_posix()}\n"
        f"sqlite_path: {db_path.as_posix()}\n",
        encoding="utf-8",
    )
    mgr = LocalDBManager(str(db_path))
    try:
        mgr.set_current_session_id(SID)
        mgr.create_session_record(SID)
        for f in findings:
            mgr.save_finding(**f)
        for i in range(failures):
            mgr.save_failure(f"T{i}", "unreachable", "timeout")
        mgr.finish_session(SID)
    finally:
        mgr.dispose()
    written = export_session_formats(config_path=cfg, session_id=SID, formats=["md"])
    return written["md"].read_text(encoding="utf-8")


def _status(md: str) -> str:
    return md.split("## 1. Status")[1].strip().splitlines()[0]


# Item 6


@pytest.mark.parametrize(
    ("combined", "worst"),
    [
        ("CREDIT_CARD, LGPD_CPF", "CREDIT_CARD"),
        ("EMAIL, LGPD_CPF", "LGPD_CPF"),
        ("LGPD_CPF, CCPA_SSN", "CCPA_SSN"),
        ("EMAIL, DATE_DMY", "EMAIL"),
        ("ML_DETECTED, PHONE_BR", "PHONE_BR"),
    ],
)
def test_combined_pattern_takes_the_worst_risk(combined: str, worst: str) -> None:
    assert apg_lookup(combined) == apg_lookup(worst)
    assert apg_priority(combined) == apg_priority(worst)
    row, alone = apg_row_for_pattern(combined), apg_row_for_pattern(worst)
    assert row["pii_type"] == combined
    assert row["risk_band"] == alone["risk_band"]
    assert row["business_impact"] == alone["business_impact"]


def test_combined_pattern_ranks_above_email() -> None:
    rows = [
        {"pattern_detected": "EMAIL", "finding_count": 9},
        {"pattern_detected": "CREDIT_CARD, LGPD_CPF", "finding_count": 1},
    ]
    top = top_n_recommendations(rows, 1)
    assert top[0]["pattern_detected"] == "CREDIT_CARD, LGPD_CPF"


def test_combined_file_finding_is_high_risk(tmp_path) -> None:
    md = _executive_md(tmp_path, [_finding("filesystem", "EMAIL, LGPD_CPF", "MEDIUM")])
    assert _status(md).startswith("🔴")


def test_high_sensitivity_file_finding_is_high_risk(tmp_path) -> None:
    md = _executive_md(tmp_path, [_finding("filesystem", "ML_DETECTED", "HIGH")])
    assert _status(md).startswith("🔴")


def test_medium_email_file_finding_stays_moderate(tmp_path) -> None:
    md = _executive_md(tmp_path, [_finding("filesystem", "EMAIL", "MEDIUM")])
    assert _status(md).startswith("🟡")


# Item 7


def test_session_with_only_failures_is_incomplete_coverage(tmp_path) -> None:
    status = _status(_executive_md(tmp_path, [], failures=1))
    assert not status.startswith("🟢")
    assert "Cobertura incompleta" in status


def test_session_without_findings_or_failures_stays_green(tmp_path) -> None:
    assert _status(_executive_md(tmp_path, [])).startswith("🟢")


# Item 8


def test_md_export_includes_application_findings(tmp_path) -> None:
    md = _executive_md(tmp_path, [_finding("application", "LGPD_CPF", "HIGH")])
    assert _status(md).startswith("🔴")
    assert "### Alta sensibilidade — **1** achado(s)" in md
    assert "#### `LGPD_CPF` — **1** ocorrência(s)" in md
