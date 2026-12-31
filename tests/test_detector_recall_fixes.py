"""Regression tests for detector recall and precision fixes.

- Card Luhn gate looks at every candidate, not only the first one.
- Age/DOB column hints match whole tokens (``idade`` is not in ``cidade``).
- Birth dates written with ``-``, ``.`` or an ISO time part are parsed.
- Unified plugin files (``patterns_plugin_file``) load every documented section.
"""

from __future__ import annotations

import textwrap

import pytest

from config.loader import normalize_config
from core.detector import (
    SensitivityDetector,
    _detect_possible_minor,
    _load_dl_terms,
    _load_ml_patterns,
    _load_regex_overrides,
)
from utils.luhn_card import check_luhn

_BAD_CARD = "4111 1111 1111 1112"
_GOOD_CARD = "4111 1111 1111 1111"


@pytest.fixture(scope="module")
def detector() -> SensitivityDetector:
    return SensitivityDetector()


def _names(det: SensitivityDetector, text: str) -> list[str]:
    return [name for name, _norm in det._match_regex_patterns(text)]


@pytest.mark.parametrize(
    "text",
    [
        f"{_BAD_CARD} ; {_GOOD_CARD}",
        f"{_GOOD_CARD} ; {_BAD_CARD}",
        f"{_BAD_CARD} ; {_BAD_CARD} ; {_GOOD_CARD}",
    ],
)
def test_valid_card_is_found_wherever_it_appears(detector, text):
    assert "CREDIT_CARD" in _names(detector, text)


def test_only_invalid_cards_are_still_rejected(detector):
    assert "CREDIT_CARD" not in _names(detector, f"{_BAD_CARD} ; {_BAD_CARD}")


# Luhn-valid, and no card brand starts with 9 or 1.
_VALID_LUHN_NO_BRAND = ["9000000000000001", "1000000000000008"]


@pytest.mark.parametrize("number", _VALID_LUHN_NO_BRAND)
def test_later_luhn_valid_number_without_card_brand_is_not_a_card(detector, number):
    assert "CREDIT_CARD" not in _names(detector, f"{_BAD_CARD} ; {number}")


@pytest.mark.parametrize("number", _VALID_LUHN_NO_BRAND)
def test_first_luhn_valid_number_is_still_accepted_without_brand(detector, number):
    assert "CREDIT_CARD" in _names(detector, f"{number} ; {_BAD_CARD}")


def _with_check_digit(body: str) -> str:
    return next(body + d for d in "0123456789" if check_luhn(body + d))


@pytest.mark.parametrize(
    ("prefix", "length"),
    [
        ("4", 16),  # Visa
        ("51", 16),  # Mastercard
        ("55", 16),
        ("2221", 16),
        ("2720", 16),
        ("34", 15),  # Amex
        ("37", 15),
        ("300", 14),  # Diners
        ("305", 14),
        ("36", 14),
        ("38", 14),
        ("6011", 16),  # Discover
        ("644", 16),
        ("65", 16),
        ("3528", 16),  # JCB
        ("3589", 16),
        ("504175", 16),  # Elo
        ("506699", 16),
        ("506778", 16),
        ("509000", 16),
        ("627780", 16),
        ("636297", 16),
        ("636368", 16),
        ("606282", 16),  # Hipercard
    ],
)
def test_later_card_of_each_brand_is_found(detector, prefix, length):
    card = _with_check_digit(prefix.ljust(length - 1, "0"))
    assert "CREDIT_CARD" in _names(detector, f"{_BAD_CARD} ; {card}")


@pytest.mark.parametrize("prefix", ["2220", "2721", "50", "56", "3527", "3590", "643"])
def test_later_number_just_outside_a_brand_range_is_not_a_card(detector, prefix):
    number = _with_check_digit(prefix.ljust(15, "0"))
    assert "CREDIT_CARD" not in _names(detector, f"{_BAD_CARD} ; {number}")


def test_luhn_validator_of_a_custom_pattern_checks_every_match(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text(
        '- name: "MY_CARD"\n  pattern: "\\\\b\\\\d{16}\\\\b"\n  validator: luhn\n',
        encoding="utf-8",
    )
    det = SensitivityDetector(regex_overrides_path=str(path))
    assert "MY_CARD" in _names(det, "4111111111111112 4111111111111111")
    assert "MY_CARD" not in _names(det, "4111111111111112")


@pytest.mark.parametrize(
    "column",
    [
        "page_count",
        "message",
        "storage_gb",
        "homepage.html",
        "percentage",
        "language_id",
        "cidade",
        "quantidade",
        "validade",
        "unidadeVenda",
        "danos",
        "middleware",
    ],
)
def test_age_token_inside_another_word_is_not_an_age_column(column):
    assert not _detect_possible_minor(column, "3 7 12", 18)


@pytest.mark.parametrize(
    "column",
    [
        "dns_server",
        "adobe_release",
        "birthplace",
        "birth_place",
        "update_date",
        "birthplace_update_date",
        "birth_place_update_date",
    ],
)
def test_dob_token_inside_another_word_is_not_a_dob_column(column):
    assert not _detect_possible_minor(column, "01/02/2015", 18)


@pytest.mark.parametrize(
    "column",
    [
        "idade",
        "Idade",
        "IDADE_PACIENTE",
        "idadePaciente",
        "idadepaciente",
        "idades",
        "idade1",
        "age",
        "ages",
        "patientAge",
        "patient-age",
        "person age",
        "anos",
        "faixa_etaria",
        "faixa etária",
        "criancas",
        "adolescentes",
        "idade.csv",
    ],
)
def test_age_columns_are_still_recognised(column):
    assert _detect_possible_minor(column, "12", 18)


@pytest.mark.parametrize(
    "column",
    [
        "dob",
        "patientDOB",
        "DOBPatient",
        "dn",
        "DN_CLIENTE",
        "ddn",
        "dtn",
        "dt_nasc",
        "dtnasc",
        "datanasc",
        "dataNascimento",
        "datanascimento",
        "birthDate",
        "date of birth",
        "birthdate",
        "birth_date",
        "BIRTH_DATE",
        "customer-birth-date",
        "date_of_birth",
        "dateOfBirth",
        "dateofbirth",
        "data_nascimento",
        "dt_nascimento",
    ],
)
def test_dob_columns_are_still_recognised(column):
    assert _detect_possible_minor(column, "01/01/2022", 18)


@pytest.mark.parametrize(
    "value",
    [
        "25-03-2022",
        "25.03.2022",
        "2022-03-25T00:00:00",
        "2022-03-25T00:00:00Z",
    ],
)
def test_birth_date_formats_of_a_minor(value):
    assert _detect_possible_minor("data_nascimento", value, 18)


@pytest.mark.parametrize(
    "value",
    ["25-03-1980", "25.03.1980", "1980-03-25T00:00:00", "99.99.2022", "25-03.2022"],
)
def test_adult_or_invalid_birth_dates_are_not_a_minor(value):
    assert not _detect_possible_minor("data_nascimento", value, 18)


_UNIFIED = textwrap.dedent(
    """
    regex_patterns:
      - name: "PLUGIN_BADGE"
        pattern: "\\\\bBDG-\\\\d{4}\\\\b"
        norm_tag: "Custom"
    ml_patterns:
      - text: "zorblax ledger"
        label: sensitive
    dl_patterns:
      - text: "quuxian registry"
        label: sensitive
    """
)


@pytest.fixture
def unified_file(tmp_path) -> str:
    path = tmp_path / "unified.yaml"
    path.write_text(_UNIFIED, encoding="utf-8")
    return path.as_posix()


def test_each_section_of_a_unified_plugin_file_is_loaded(unified_file):
    patterns, _validators = _load_regex_overrides(unified_file)
    assert list(patterns) == ["PLUGIN_BADGE"]
    assert _load_ml_patterns(unified_file) == [("zorblax ledger", 1)]
    assert _load_dl_terms(unified_file, None) == [("quuxian registry", 1)]


def test_patterns_plugin_file_reaches_the_detector(unified_file):
    cfg = normalize_config({"targets": [], "patterns_plugin_file": unified_file})
    det = SensitivityDetector(
        regex_overrides_path=cfg["regex_overrides_files"],
        ml_patterns_path=cfg["ml_patterns_files"],
        dl_patterns_path=cfg["dl_patterns_file"],
    )
    assert "PLUGIN_BADGE" in _names(det, "ref BDG-1234")
    assert "zorblax ledger" in det._declared_sensitive_terms
