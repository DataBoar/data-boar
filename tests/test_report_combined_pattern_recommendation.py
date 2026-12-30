"""Recommendations sheet: a combined pattern takes the row of its worst risk."""

from __future__ import annotations

import pytest

from report.generator import _recommendations_rows


def _row(pattern: str, norm: str) -> dict:
    return _recommendations_rows([{"pattern_detected": pattern, "norm_tag": norm}], [])[
        0
    ]


@pytest.mark.parametrize(
    "pattern",
    ["CREDIT_CARD, EMAIL", "EMAIL, CREDIT_CARD", "EMAIL, STORE_CARD_NO"],
)
def test_card_with_email_gets_the_card_row(pattern: str) -> None:
    row = _row(pattern, "PCI/GLBA, GDPR Art. 4(1)")
    assert row["Data / Pattern"] == pattern
    assert row["Prioridade"] == "CRÍTICA"
    assert "PCI-DSS" in row["Recomendação"]


@pytest.mark.parametrize(
    ("pattern", "norm", "priority"),
    [
        ("EMAIL", "GDPR Art. 4(1)", "ALTA"),
        ("CREDIT_CARD", "PCI/GLBA", "CRÍTICA"),
        ("EMAIL_CARD", "Custom", "ALTA"),
        ("DATE_DMY", "Personal data context", "MÉDIA"),
        ("EMAIL, DATE_DMY", "GDPR Art. 4(1), Personal data context", "ALTA"),
        ("EMAIL, CCPA_SSN", "GDPR Art. 4(1), CCPA", "CRÍTICA"),
    ],
)
def test_other_rows_keep_their_priority(pattern: str, norm: str, priority: str) -> None:
    assert _row(pattern, norm)["Prioridade"] == priority


def test_possible_minor_still_comes_before_the_card() -> None:
    row = _row("DOB_POSSIBLE_MINOR, CREDIT_CARD, EMAIL", "LGPD Art. 14, PCI/GLBA")
    assert "menores" in row["Recomendação"]
