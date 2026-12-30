"""CNPJ format counts and recommendation overrides without a norm tag."""

from __future__ import annotations

import pytest

from report.generator import _build_report_info, _recommendations_rows


def _cnpj_note(*patterns: str) -> str:
    meta = {"started_at": None, "tenant_name": None, "technician_name": None}
    about = dict.fromkeys(("name", "version", "author", "license", "copyright"), "x")
    rows = [
        {"target_name": "db1", "column_name": f"c{i}", "pattern_detected": p}
        for i, p in enumerate(patterns)
    ]
    info = _build_report_info("s1", meta, about, rows, [])
    return next(r["Value"] for r in info if r["Field"] == "CNPJ format compatibility")


@pytest.mark.parametrize(
    ("pattern", "legacy", "alnum", "mixed"),
    [
        ("LGPD_CNPJ_ALNUM", 0, 1, 0),
        ("LGPD_CNPJ", 1, 0, 0),
        ("LGPD_CNPJ, LGPD_CNPJ_ALNUM", 0, 0, 1),
        ("EMAIL, LGPD_CNPJ_ALNUM", 0, 1, 0),
    ],
)
def test_cnpj_format_counts(pattern: str, legacy: int, alnum: int, mixed: int) -> None:
    note = _cnpj_note(pattern)
    assert f"Legacy numeric: {legacy} columns" in note
    assert f"Alphanumeric: {alnum} columns" in note
    assert f"Mixed: {mixed} columns" in note


_OVERRIDES = [{"norm_tag_pattern": "HIPAA", "recommendation": "Custom HIPAA text"}]


@pytest.mark.parametrize("norm", ["", None, "  "])
def test_finding_without_norm_tag_gets_no_override(norm: str | None) -> None:
    rows = [{"pattern_detected": "EMAIL", "norm_tag": norm}]
    recs = _recommendations_rows(rows, [], _OVERRIDES)
    assert recs[0]["Recomendação"] != "Custom HIPAA text"


def test_finding_with_matching_norm_tag_still_gets_override() -> None:
    rows = [{"pattern_detected": "EMAIL", "norm_tag": "HIPAA 164"}]
    recs = _recommendations_rows(rows, [], _OVERRIDES)
    assert recs[0]["Recomendação"] == "Custom HIPAA text"
