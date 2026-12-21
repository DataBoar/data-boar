"""Black-box acceptance for task 5.28 (`docs/desenho/5.28.md`, issue #2591).

Caixa-preta: a varredura de uma pasta pela CLI, com a leitura de ``scan_failures``
no SQLite da sessão (ver a nota em ``_cli.py``).

All three A-items share one folder and one scan (A5.28-1/-2/-3 "na mesma
pasta"), to not add a second Windows-job scan on top of what 5.23 is trying to
shrink.

- A5.28-1 / A5.28-2: ``.xls`` / ``.xlsb`` with 10 KiB of random bytes -> today
  these are silently skipped (no row at all in ``scan_failures``); pending
  until the task makes an unreadable spreadsheet record ``archive_read_error``
  citing the file name.
- A5.28-3: a valid ``.xlsx`` with a synthetic CPF in the same folder -> already
  correct today (the finding is present, no failure for that file); written
  unmarked as a characterization.

Per the design, a *valid* ``.xls`` is explicitly out of QA scope (its result
depends on whether an engine gets installed later), so none is built here.
"""

from __future__ import annotations

import random
import re
import zipfile

import pytest

from tests.acceptance.archives_hardening._cli import (
    filesystem_findings,
    run_scan,
    scan_failures,
)

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

_CPF = "CPF 529.982.247-25"

PENDING_5_28 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="pendente: tarefa 5.28 (#2591)"
)


def _corrupted_bytes(seed: int) -> bytes:
    """``random.Random(2591).randbytes(10240)``, per the dev's own TDD spec (D5.28-1)."""
    data = random.Random(seed).randbytes(10240)
    assert not data.startswith(b"PK\x03\x04")
    assert not data.startswith(bytes.fromhex("D0CF11E0"))
    return data


@pytest.fixture(scope="module")
def module_hermetic_license_env(tmp_path_factory):
    """#2226 isolation at module scope, for the module-scoped scan fixture (5.33/S2).

    The conftest ``hermetic_license_env`` is function-scoped (it uses
    ``monkeypatch``), so a module-scoped fixture cannot request it. This does the
    same isolation once per module, via a dedicated ``MonkeyPatch`` instance.
    """
    from core.licensing import reset_license_guard_for_tests
    from tests.license_config_home import isolate_license_environment

    mp = pytest.MonkeyPatch()
    home = isolate_license_environment(mp, tmp_path_factory.mktemp("hermetic-license"))
    yield home
    mp.undo()
    reset_license_guard_for_tests()


@pytest.fixture(scope="module")
def scanned_folder(tmp_path_factory, module_hermetic_license_env):
    """One scan shared by all three A-items (one Windows CI job run, not three).

    Module-scoped on purpose, and it depends on the module-scoped hermetic license
    env so the shared scan runs without the machine's license/tier env (5.33/S2):
    the conftest ``hermetic_license_env`` is function-scoped and set up after
    this module fixture, so the scan would otherwise inherit the machine's env.
    """
    tmp_path = tmp_path_factory.mktemp("spreadsheet_scan_failures_5_28")
    data = tmp_path / "data"
    data.mkdir()
    (data / "corrompido.xls").write_bytes(_corrupted_bytes(2591))
    (data / "corrompido.xlsb").write_bytes(_corrupted_bytes(2591))
    with zipfile.ZipFile(data / "valid.xlsx", "w", zipfile.ZIP_DEFLATED) as z:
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
    db = run_scan(tmp_path, data)
    return scan_failures(db), filesystem_findings(db)


def _names_file(row: dict, name: str) -> bool:
    """True if the row names exactly ``name`` (``corrompido.xls`` must not match ``corrompido.xlsb``)."""
    text = (row.get("target_name", "") or "") + " " + (row.get("details") or "")
    return re.search(re.escape(name) + r"(?![A-Za-z0-9])", text) is not None


@PENDING_5_28
def test_A5_28_1_corrupted_xls_records_archive_read_error(scanned_folder):
    fails, _finds = scanned_folder
    assert any(
        f.get("reason") == "archive_read_error" and _names_file(f, "corrompido.xls")
        for f in fails
    ), fails


@PENDING_5_28
def test_A5_28_2_corrupted_xlsb_records_archive_read_error(scanned_folder):
    fails, _finds = scanned_folder
    assert any(
        f.get("reason") == "archive_read_error" and _names_file(f, "corrompido.xlsb")
        for f in fails
    ), fails


def test_A5_28_3_valid_xlsx_finding_present_no_failure(scanned_folder):
    fails, finds = scanned_folder
    problems = []
    if not any(
        f.get("file_name") == "valid.xlsx" and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ):
        problems.append(f"expected the LGPD_CPF finding for valid.xlsx; got {finds}")
    if any("valid.xlsx" in (f.get("details") or "") for f in fails):
        problems.append(f"unexpected scan_failures row for valid.xlsx; {fails}")
    assert not problems, problems
