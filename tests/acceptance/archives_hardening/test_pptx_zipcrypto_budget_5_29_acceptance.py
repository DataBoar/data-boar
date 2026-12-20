"""Black-box acceptance for task 5.29 (`docs/desenho/5.29.md`, issue #2593), the
`.pptx` ZipCrypto total-slide-size budget (C4). The Datadog part of 5.29 has no
black-box acceptance (the design says so explicitly); nothing for it lives here.

Caixa-preta: a varredura de pasta pela CLI, com a leitura de ``scan_failures`` e dos
achados no SQLite da sessão (ver a nota em ``_cli.py``).

- A5.29-1: three ZipCrypto slides (~700 KB each), the password configured,
  ``max_inner_size: 1048576``, no ``max_total_uncompressed`` -> the CPF on the
  third slide should be found and the file should carry no failure. Pending:
  today the per-part ``max_inner_size`` is also used as the *total* budget
  (the bug C4 fixes), so the deck is rejected (``archive_budget_exceeded``)
  and only a generic ``ML_DETECTED`` fallback finding survives — the CPF
  never gets read.
- A5.29-2: same deck with ``max_total_uncompressed: 1572864`` configured ->
  already correct today (``archive_budget_exceeded`` for the file, no leaked
  CPF); written unmarked as a characterization.
"""

from __future__ import annotations

import random

import pytest

from tests.acceptance.archives_hardening._cli import (
    filesystem_findings,
    run_scan,
    scan_failures,
)
from tests.acceptance.archives_hardening._zipcrypto import build_zip

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

_PASSWORD = "pw-5293"
_CPF = "CPF 529.982.247-25"

PENDING_5_29 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="pendente: tarefa 5.29 (#2593)"
)


def _build_deck(path):
    rng = random.Random(20250529)
    members = []
    for i in (1, 2, 3):
        # O enchimento fica dentro de uma tag: como texto solto, ele enche o limite
        # de caracteres do leitor antes de o CPF do slide 3 ser alcançado.
        filler = (
            b'<p:x v="' + rng.randbytes(340_000).hex().encode() + b'"/>'
        )  # ~680 KiB
        data = filler if i != 3 else f"<a:t>{_CPF}</a:t>".encode() + filler
        members.append(
            {
                "name": f"ppt/slides/slide{i}.xml",
                "data": data,
                "password": _PASSWORD.encode(),
            }
        )
    build_zip(path, members)


def test_zipcrypto_plain_deck_decrypts_cpf_positive_control(tmp_path):
    """Positive control (5.33/S1): the ZipCrypto deck WITHOUT ``max_inner_size``
    and WITHOUT ``max_total_uncompressed`` (password configured only) still
    decrypts and yields the ``LGPD_CPF`` finding for ``deck.pptx``.

    Unmarked on purpose, so it RUNS (not xfail/skip): it is the canary that tells
    the suite when the ZipCrypto read itself breaks.
    """
    data = tmp_path / "data"
    data.mkdir()
    _build_deck(data / "deck.pptx")
    extra = f'  file_passwords:\n    default: "{_PASSWORD}"\n'
    db = run_scan(tmp_path, data, extra_yaml=extra)
    finds = filesystem_findings(db)
    assert any(
        f.get("file_name") == "deck.pptx" and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ), f"positive control: ZipCrypto deck stopped decrypting; got {finds}"


@PENDING_5_29
def test_A5_29_1_part_limit_alone_does_not_cap_the_total(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _build_deck(data / "deck.pptx")
    extra = (
        f'  file_passwords:\n    default: "{_PASSWORD}"\n  max_inner_size: 1048576\n'
    )
    db = run_scan(tmp_path, data, extra_yaml=extra)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    problems = []
    if not any(
        f.get("file_name") == "deck.pptx" and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ):
        problems.append(f"expected the LGPD_CPF finding for deck.pptx; got {finds}")
    if any("deck.pptx" in (f.get("details") or "") for f in fails):
        problems.append(f"unexpected scan_failures row for deck.pptx; {fails}")
    assert not problems, problems


def test_A5_29_2_max_total_uncompressed_caps_the_budget(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _build_deck(data / "deck.pptx")
    extra = (
        f'  file_passwords:\n    default: "{_PASSWORD}"\n'
        "  max_inner_size: 1048576\n"
        "  max_total_uncompressed: 1572864\n"
    )
    db = run_scan(tmp_path, data, extra_yaml=extra)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    problems = []
    if not any(f.get("reason") == "archive_budget_exceeded" for f in fails):
        problems.append(f"expected archive_budget_exceeded for deck.pptx; got {fails}")
    if any(f.get("pattern_detected") == "LGPD_CPF" for f in finds):
        problems.append(f"the planted CPF leaked despite the budget; {finds}")
    assert not problems, problems
