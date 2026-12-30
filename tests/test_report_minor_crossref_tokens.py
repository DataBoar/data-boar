"""Minor cross-reference: short identifiers match whole tokens only."""

from __future__ import annotations

import pytest

from report.generator import (
    _minor_cross_reference_confidence,
    _row_suggests_identifier_or_health,
)


@pytest.mark.parametrize(
    "column",
    ["cidade", "charge", "cargo", "órgão", "energia", "capacidade", "classnr"],
)
def test_short_identifier_inside_another_column_name_does_not_match(
    column: str,
) -> None:
    assert not _row_suggests_identifier_or_health({"column_name": column})


@pytest.mark.parametrize("pattern", ["CHARGE", "ORG_CODE", "DATE_DMY, CHARGE"])
def test_short_identifier_inside_another_pattern_does_not_match(pattern: str) -> None:
    assert not _row_suggests_identifier_or_health({"pattern_detected": pattern})


@pytest.mark.parametrize(
    "column",
    [
        "RG",
        "nr_rg",
        "rg_cliente",
        "numero_rg",
        "numeroRG",
        "rg1",
        "cpf",
        "cpf_titular",
        "clienteCpf",
        "nrcpf",
        "cpfcliente",
        "cpfs",
        "ssn",
        "cid",
        "cid-10",
        "nome_completo",
        "diagnostico",
    ],
)
def test_identifier_or_health_column_still_matches(column: str) -> None:
    assert _row_suggests_identifier_or_health({"column_name": column})


@pytest.mark.parametrize(
    "pattern", ["RG", "LGPD_CPF", "CCPA_SSN", "EMAIL", "DATE_DMY, CUSTOM_RG"]
)
def test_identifier_pattern_still_matches(pattern: str) -> None:
    assert _row_suggests_identifier_or_health({"pattern_detected": pattern})


def test_charge_next_to_a_possible_minor_is_not_a_cross_reference() -> None:
    table = {"target_name": "db1", "schema_name": "s", "table_name": "t"}
    minor = {
        **table,
        "column_name": "dt",
        "pattern_detected": "DOB_POSSIBLE_MINOR",
    }
    charge = {**table, "column_name": "valor", "pattern_detected": "CHARGE"}
    rg = {**table, "column_name": "nr_rg", "pattern_detected": "ML_DETECTED"}
    assert _minor_cross_reference_confidence([minor, charge], [])[0] == set()
    assert _minor_cross_reference_confidence([minor, rg], [])[0] == {
        ("db1", "s", "t", "dt")
    }
