"""Black-box acceptance for task 5.25 (`docs/desenho/5.25.md`, issue #2586).

Caixa-preta: a varredura do conector de filesystem pela CLI, com a leitura das
falhas do SQLite da sessão (ver a nota em ``_cli.py`` sobre por que não é o
relatório Excel neste checkout).

- A5.25-1: ODF 1.4 cifrado + um membro externo extra corrompido -> o relatório
  mantém o achado do TEXTO do documento, ``scan_failures`` tem a linha
  ``archive_read_error`` citando o membro (que já existe hoje) e NADA de
  ``decrypt_error`` para ``secret.odt``. O que ainda está pendente até C1
  (``_read_odf_zip_members`` ganhar ``on_member_read_error`` e a leitura não
  abortar): hoje o membro corrompido derruba o pacote inteiro (uma
  ``decrypt_error`` para ``secret.odt``) e o achado de conteúdo (``LGPD_CPF``)
  vira um ``ML_DETECTED`` genérico, sem o CPF.
- A5.25-2: ``.xlsx`` com 1500 membros -> já funciona hoje (PR #2592, item 10
  do comentário da issue): escrito sem marca, como característica/regressão.
- A5.25-3: ``max_inner_size: 1048576`` com um ODF 1.4 cifrado de >= 2 MiB.
  Achado do QA (não bloqueia o PR, reportado ao arquiteto): a pré-checagem
  genérica de OOXML/ODF (``_check_ooxml_archive_limits``) já aplica
  ``max_inner_size`` ao tamanho declarado do membro ``encrypted-package``
  *antes* de C3 sequer rodar, então este cenário já falha (sem achado) hoje,
  com ou sem o teto específico do ODF 1.4 que C3 adiciona. O teste fica
  escrito sem marca de pendência, documentando o estado atual; não exercita
  C3 como o desenho pretende.
"""

from __future__ import annotations

import zipfile

import pytest

from tests.acceptance.archives_hardening._cli import (
    filesystem_findings,
    run_scan,
    scan_failures,
)
from tests.acceptance.archives_hardening._odf14 import build_odf14_encrypted_odt

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

_CPF = "CPF 529.982.247-25"
_PASSWORD = "odf-test-pass-5253"

PENDING_5_25 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="pendente: tarefa 5.25 (#2586)"
)


@PENDING_5_25
def test_A5_25_1_corrupted_sibling_member_does_not_lose_the_content_finding(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    build_odf14_encrypted_odt(
        data / "secret.odt",
        marker=_CPF,
        password=_PASSWORD,
        extra_invalid_deflate_member="Thumbnails/thumbnail.png",
    )
    extra = f'  file_passwords:\n    default: "{_PASSWORD}"\n'
    db = run_scan(tmp_path, data, extra_yaml=extra)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    problems = []
    if not any(
        f.get("file_name") == "secret.odt" and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ):
        problems.append(f"no LGPD_CPF finding for secret.odt; findings={finds}")
    if not any(
        f.get("reason") == "archive_read_error"
        and "thumbnail" in (f.get("details") or "")
        for f in fails
    ):
        problems.append(
            f"no archive_read_error citing the corrupted member; failures={fails}"
        )
    if any(
        f.get("reason") == "decrypt_error" and "secret.odt" in (f.get("details") or "")
        for f in fails
    ):
        problems.append(
            f"a decrypt_error for secret.odt must not exist; failures={fails}"
        )
    assert not problems, problems


def test_odf14_plain_fixture_decrypts_cpf_positive_control(tmp_path):
    """Positive control (5.33/S1): the ODF 1.4 fixture WITHOUT
    ``extra_invalid_deflate_member`` and WITHOUT any budget limits still decrypts
    and yields the ``LGPD_CPF`` finding for ``secret.odt``.

    Unmarked on purpose, so it RUNS (not xfail/skip): it is the canary that tells
    the suite when ODF 1.4 decryption itself breaks (a bad commit that broke it
    once gave the 8 encrypted-archive tests the identical result, so they could
    not tell that their fixture no longer decrypted).
    """
    data = tmp_path / "data"
    data.mkdir()
    build_odf14_encrypted_odt(
        data / "secret.odt",
        marker=_CPF,
        password=_PASSWORD,
    )
    extra = f'  file_passwords:\n    default: "{_PASSWORD}"\n'
    db = run_scan(tmp_path, data, extra_yaml=extra)
    finds = filesystem_findings(db)
    assert any(
        f.get("file_name") == "secret.odt" and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ), f"positive control: ODF 1.4 fixture stopped decrypting; got {finds}"


def _build_xlsx_with_n_members(path, extra_members: int) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheets><sheet name="S1" sheetId="1" r:id="rId1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></sheets>'
            "</workbook>",
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>{_CPF}</t></is></c></row></sheetData>'
            "</worksheet>",
        )
        for i in range(extra_members):
            z.writestr(f"xl/media/image{i}.bin", b"x")


def test_A5_25_2_xlsx_1500_members_budget_and_raised_ceiling(tmp_path):
    """Already correct today (#2592, item 10): written unmarked as a characterization."""
    data = tmp_path / "data"
    data.mkdir()
    _build_xlsx_with_n_members(data / "big.xlsx", extra_members=1495)

    default_dir = tmp_path / "default"
    default_dir.mkdir()
    db1 = run_scan(default_dir, data)
    fails1 = scan_failures(db1)
    finds1 = filesystem_findings(db1)

    raised_dir = tmp_path / "raised"
    raised_dir.mkdir()
    db2 = run_scan(raised_dir, data, extra_yaml="  max_members: 2000\n")
    fails2 = scan_failures(db2)
    finds2 = filesystem_findings(db2)

    problems = []
    if not any(f.get("reason") == "archive_budget_exceeded" for f in fails1):
        problems.append(
            f"default config: expected archive_budget_exceeded; got {fails1}"
        )
    if any(f.get("pattern_detected") == "LGPD_CPF" for f in finds1):
        problems.append(
            f"default config: the planted CPF leaked despite the budget; {finds1}"
        )
    assert not fails2, f"max_members=2000: no scan_failures rows expected; got {fails2}"
    if not any(f.get("pattern_detected") == "LGPD_CPF" for f in finds2):
        problems.append(f"max_members=2000: expected the CPF finding; got {finds2}")
    assert not problems, problems


def test_A5_25_3_odf14_2mib_with_max_inner_size(tmp_path):
    """Caveat for the architect (não bloqueia o PR): already green, but via a generic
    pre-check unrelated to C3 (see module docstring). Written unmarked, documenting
    today's behavior rather than exercising the task's own ceiling.
    """
    data = tmp_path / "data"
    data.mkdir()
    build_odf14_encrypted_odt(
        data / "secret.odt",
        marker=_CPF,
        password=_PASSWORD,
        pad_chars=int(2.8 * 1024 * 1024),
    )
    size = (data / "secret.odt").stat().st_size
    assert size >= 2 * 1024 * 1024, (
        f"fixture must be >= 2 MiB per the design; got {size}"
    )

    extra = (
        f'  file_passwords:\n    default: "{_PASSWORD}"\n  max_inner_size: 1048576\n'
    )
    db = run_scan(tmp_path, data, extra_yaml=extra)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    problems = []
    if not fails:
        problems.append(
            f"expected a scan_failures row for secret.odt; got none ({finds})"
        )
    if not any("secret.odt" in (f.get("details") or "") for f in fails):
        problems.append(
            f"no failure detail cites secret.odt explicitly; failures={fails}"
        )
    if any(f.get("pattern_detected") == "LGPD_CPF" for f in finds):
        problems.append(f"the planted CPF leaked despite max_inner_size; {finds}")
    assert not problems, problems
