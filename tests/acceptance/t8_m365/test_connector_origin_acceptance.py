"""Black-box acceptance for T8.2 (#2272): connector origin in findings, report and dashboard.

Source: ``docs/desenho/T8.2.md``, section "Especificacao para a aceitacao do QA"
(cases AT8.2-1 .. AT8.2-8). Written before the implementation.

Black-box rules: data goes in only through the public ``LocalDBManager`` API
(``create_session_record``, ``set_current_session_id``, ``record_target_origin``,
``save_finding``, ``finish_session``) or through ``POST /scan``; everything is read back
only through HTTP routes of the ``TestClient``. Nothing reads the SQLite file directly.
Synthetic data only; no network, no clock, no sleep.

Pending marker: ``xfail(strict=True)``. Two flavours, as in the 2206.1 suite:

* ``NotImplementedError`` for the cases that need ``record_target_origin`` (the helper
  ``record_origin`` converts only the missing method into ``NotImplementedError``);
* ``AssertionError`` for the cases that run today and fail on a plain ``assert`` about the
  three new fields (``connector_type``, ``connector_family``, ``connector_label``).

The dev removes each mark when the test passes (a passing marked test is ``XPASS(strict)``
and fails the run).
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

ORIGIN_FIELDS = ["connector_type", "connector_family", "connector_label"]

# Columns of the CSV / JSON before this task (design T8.2, F6). Fixed here on purpose.
PREVIOUS_FIELDS = [
    "id",
    "session_id",
    "source_type",
    "target_name",
    "path",
    "file_name",
    "data_type",
    "schema_name",
    "table_name",
    "column_name",
    "sensitivity_level",
    "pattern_detected",
    "norm_tag",
    "ml_confidence",
    "source_mtime_ns",
    "source_size",
    "content_fingerprint",
    "created_at",
]

# Closed label table of the design (section "Contrato: parte de backend", item 1).
CLOSED_LABELS = {
    "Microsoft 365",
    "Power BI",
    "Dataverse",
    "Power Apps",
    "HubSpot",
    "Snowflake",
    "Object storage",
    "Filesystem",
    "SMB",
    "CIFS",
    "NFS",
    "WebDAV",
    "SharePoint (on-premises)",
    "API",
    "REST API",
    "Database",
    "PostgreSQL",
    "MySQL",
    "MariaDB",
    "SQL Server",
    "Oracle",
    "SQLite",
    "MongoDB",
    "Redis",
}

CLOUD_TARGET = "OneDrive RH"
DUP_TARGET = "Compartilhado Duplicado"
CPF_TEXT = "Cliente cadastrado: CPF 123.456.789-09, ficha 77.\n"


def pending_not_implemented(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=NotImplementedError,
        reason=f"pendente: T8.2 (#2272) {case}: record_target_origin ainda nao existe",
    )


def pending_assert(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"pendente: T8.2 (#2272) {case}: campos de origem ainda nao existem",
    )


# ----------------------------------------------------------------------------
# Harness
# ----------------------------------------------------------------------------


class Env(NamedTuple):
    client: TestClient
    db: Any
    db_path: Path
    out_dir: Path
    routes: Any


def _write_config(tmp_path: Path, targets_yaml: str) -> Path:
    out_dir = str(tmp_path).replace("\\", "/")
    config = f"""targets: {targets_yaml}
file_scan:
  extensions: [.txt]
  recursive: true
  scan_sqlite_as_db: false
  sample_limit: 2
report:
  output_dir: {out_dir}
api:
  port: 8088
sqlite_path: {out_dir}/audit_results.db
scan:
  max_workers: 1
"""
    path = tmp_path / "config.yaml"
    path.write_text(config, encoding="utf-8")
    return path


@pytest.fixture
def env_factory(tmp_path: Path) -> Iterator[Any]:
    """Build the API (TestClient) over a tmp SQLite; the DB handle is made before the app."""
    import api.routes as routes
    from core.database import LocalDBManager

    saved = (routes._config_path, routes._config, routes._audit_engine)

    def make(targets_yaml: str = "[]") -> Env:
        config_path = _write_config(tmp_path, targets_yaml)
        db_path = tmp_path / "audit_results.db"
        db = LocalDBManager(str(db_path))
        routes._config_path = str(config_path)
        routes._config = None
        routes._audit_engine = None
        return Env(TestClient(routes.app), db, db_path, tmp_path, routes)

    yield make
    routes._config_path, routes._config, routes._audit_engine = saved


def record_origin(db: Any, target_name: str, connector_type: str) -> None:
    """Call ``record_target_origin``; only its absence means "pending"."""
    fn = getattr(db, "record_target_origin", None)
    if fn is None:
        raise NotImplementedError("T8.2: LocalDBManager.record_target_origin missing")
    fn(target_name, connector_type)


def seed_session(
    db: Any,
    session_id: str,
    target_name: str,
    connector_type: str | None,
    *,
    file_name: str = "ficha.txt",
) -> None:
    """One finished session with one filesystem finding for ``target_name``."""
    db.create_session_record(session_id)
    db.set_current_session_id(session_id)
    if connector_type is not None:
        record_origin(db, target_name, connector_type)
    db.save_finding(
        "filesystem",
        target_name=target_name,
        path=f"onedrive:/RH/{file_name}",
        file_name=file_name,
        data_type=".txt",
        sensitivity_level="HIGH",
        pattern_detected="LGPD_CPF",
        norm_tag="LGPD Art. 5",
        ml_confidence=100,
    )
    db.finish_session(session_id)


SID_CLOUD = "t82cloudsession01_20261202_100000"
SID_OLD = "t82oldsession0001_20261201_090000"
SID_DUP = "t82dupsession0001_20261202_110000"


def findings_json(client: TestClient, session_id: str) -> list[dict[str, Any]]:
    resp = client.get(f"/findings/{session_id}")
    assert resp.status_code == 200, resp.text
    items = resp.json()["findings"]
    assert items, "session has no findings"
    return items


def csv_rows(
    client: TestClient, session_id: str
) -> tuple[list[str], list[dict[str, str]]]:
    resp = client.get(f"/findings/{session_id}/csv")
    assert resp.status_code == 200, resp.text
    reader = csv.reader(io.StringIO(resp.text))
    header = next(reader)
    rows = [dict(zip(header, r, strict=False)) for r in reader]
    return header, rows


def report_sheet_columns(
    client: TestClient, session_id: str, sheet: str
) -> list[list[Any]]:
    resp = client.get(f"/reports/{session_id}")
    assert resp.status_code == 200, resp.text
    wb = load_workbook(io.BytesIO(resp.content), read_only=True, data_only=True)
    try:
        assert sheet in wb.sheetnames, wb.sheetnames
        return [list(r) for r in wb[sheet].iter_rows(values_only=True)]
    finally:
        wb.close()


class _ReportsTable(HTMLParser):
    """Collect the ``<th>`` texts and the ``<td>`` texts of each ``<tr>`` of the page."""

    def __init__(self) -> None:
        super().__init__()
        self.headers: list[str] = []
        self.rows: list[list[str]] = []
        self._cell: list[str] | None = None
        self._row: list[str] | None = None
        self._in_th = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []
            self._in_th = tag == "th"

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            text = " ".join("".join(self._cell).split())
            if tag == "th":
                self.headers.append(text)
            elif self._row is not None:
                self._row.append(text)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None


def origins_cell(
    client: TestClient, url: str, header: str, after: str, session_id: str
) -> str:
    """Text of the "origins" column in the row of ``session_id`` on the reports page.

    The column sits right after the technician column (design: between "Tecnico" and "Achados DB").
    """
    resp = client.get(url)
    assert resp.status_code == 200, resp.text
    parser = _ReportsTable()
    parser.feed(resp.text)
    assert header in parser.headers, parser.headers
    col = parser.headers.index(header)
    assert parser.headers[col - 1] == after, parser.headers
    rows = [r for r in parser.rows if any(session_id in c for c in r)]
    assert len(rows) == 1, f"expected one row for {session_id}, got {len(rows)}"
    assert len(rows[0]) == len(parser.headers), rows[0]
    return rows[0][col]


# ----------------------------------------------------------------------------
# Cases
# ----------------------------------------------------------------------------


@pending_not_implemented("AT8.2-1")
def test_AT8_2_1_json_traz_origem_microsoft_365(env_factory):
    """AT8.2-1: GET /findings/{sid} with a sharepoint_online target carries the 3 fields."""
    env = env_factory()
    seed_session(env.db, SID_CLOUD, CLOUD_TARGET, "sharepoint_online")

    items = findings_json(env.client, SID_CLOUD)
    for item in items:
        assert item["connector_type"] == "sharepoint_online"
        assert item["connector_family"] == "cloud"
        assert item["connector_label"] == "Microsoft 365"
        assert item["source_type"] == "filesystem"


@pending_assert("AT8.2-2")
def test_AT8_2_2_varredura_real_filesystem_traz_origem_filesystem(
    env_factory, tmp_path: Path
):
    """AT8.2-2: a real scan of a filesystem target tags its findings Filesystem, no family."""
    data_dir = tmp_path / "dados-sinteticos"
    data_dir.mkdir()
    (data_dir / "ficha.txt").write_text(CPF_TEXT, encoding="utf-8")
    scan_path = str(data_dir).replace("\\", "/")
    env = env_factory(
        f"\n  - name: fs-sintetico\n    type: filesystem\n    path: {scan_path}\n"
        "    recursive: false"
    )

    resp = env.client.post("/scan", json={})
    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]

    items = findings_json(env.client, sid)
    assert any(i.get("target_name") == "fs-sintetico" for i in items)
    for item in items:
        assert "connector_type" in item and "connector_family" in item
        assert item["connector_type"] == "filesystem"
        assert item["connector_family"] is None
        assert item["connector_label"] == "Filesystem"

    latest = env.client.get("/findings")
    assert latest.status_code == 200, latest.text
    for item in latest.json()["findings"]:
        assert item["connector_type"] == "filesystem"


@pending_assert("AT8.2-3")
def test_AT8_2_3_sessao_antiga_sem_registro_continua_legivel(env_factory):
    """AT8.2-3: a session with no origin record answers 200 with the fields present and empty."""
    env = env_factory()
    seed_session(env.db, SID_OLD, "Pasta Antiga", None)

    resp = env.client.get(f"/findings/{SID_OLD}")
    assert resp.status_code == 200, resp.text
    items = resp.json()["findings"]
    assert items
    for item in items:
        for field in ORIGIN_FIELDS:
            assert field in item, field
            assert item[field] is None, (field, item[field])

    header, rows = csv_rows(env.client, SID_OLD)
    assert header[-3:] == ORIGIN_FIELDS
    assert rows
    for row in rows:
        assert [row[f] for f in ORIGIN_FIELDS] == ["", "", ""]


@pending_assert("AT8.2-4")
def test_AT8_2_4_cabecalho_do_csv_mantem_colunas_e_termina_nas_novas(env_factory):
    """AT8.2-4: CSV header = previous columns in the same order + the three origin names."""
    env = env_factory()
    seed_session(env.db, SID_OLD, "Pasta Antiga", None)

    header, _rows = csv_rows(env.client, SID_OLD)
    assert header[-3:] == ORIGIN_FIELDS
    assert header[:-3] == PREVIOUS_FIELDS


@pending_not_implemented("AT8.2-5")
def test_AT8_2_5_relatorio_xlsx_traz_origem_no_fim_da_aba(env_factory):
    """AT8.2-5: GET /reports/{sid}: sheet "Filesystem findings" ends with the 3 columns."""
    env = env_factory()
    seed_session(env.db, SID_CLOUD, CLOUD_TARGET, "sharepoint_online")

    rows = report_sheet_columns(env.client, SID_CLOUD, "Filesystem findings")
    assert len(rows) >= 2, rows
    header = [str(c) if c is not None else "" for c in rows[0]]
    assert header[-3:] == ORIGIN_FIELDS, header
    for row in rows[1:]:
        assert list(row[-3:]) == ["sharepoint_online", "cloud", "Microsoft 365"], row


@pending_not_implemented("AT8.2-6")
@pytest.mark.parametrize(
    ("url", "header", "after"),
    [
        ("/en/reports", "Sources", "Technician / Operator"),
        ("/pt-br/reports", "Origens", "T\u00e9cnico / operador"),
    ],
)
def test_AT8_2_6_tela_de_relatorios_mostra_a_origem_da_sessao(
    env_factory, url, header, after
):
    """AT8.2-6: dashboard reports page: "Microsoft 365" for the registered session, "—" for old."""
    env = env_factory()
    seed_session(env.db, SID_CLOUD, CLOUD_TARGET, "sharepoint_online")
    seed_session(env.db, SID_OLD, "Pasta Antiga", None)

    assert origins_cell(env.client, url, header, after, SID_CLOUD) == "Microsoft 365"
    assert origins_cell(env.client, url, header, after, SID_OLD) == "—"


@pending_not_implemented("AT8.2-7")
def test_AT8_2_7_nome_de_alvo_repetido_com_tipos_diferentes_fica_sem_origem(
    env_factory,
):
    """AT8.2-7: same target name with two types in one session: origin is null, never a guess."""
    env = env_factory()
    env.db.create_session_record(SID_DUP)
    env.db.set_current_session_id(SID_DUP)
    record_origin(env.db, DUP_TARGET, "sharepoint_online")
    record_origin(env.db, DUP_TARGET, "filesystem")
    env.db.save_finding(
        "filesystem",
        target_name=DUP_TARGET,
        path="/dados/ficha.txt",
        file_name="ficha.txt",
        data_type=".txt",
        sensitivity_level="HIGH",
        pattern_detected="LGPD_CPF",
        norm_tag="LGPD Art. 5",
        ml_confidence=100,
    )
    env.db.finish_session(SID_DUP)

    items = findings_json(env.client, SID_DUP)
    for item in items:
        assert item["target_name"] == DUP_TARGET
        for field in ORIGIN_FIELDS:
            assert field in item, field
            assert item[field] is None, (field, item[field])


@pending_not_implemented("AT8.2-8")
def test_AT8_2_8_valores_sao_fechados_e_sem_conta_url_ou_nome(env_factory):
    """AT8.2-8: family in {"cloud"}, label in the closed table, no "@", "://" or target name."""
    env = env_factory()
    seed_session(env.db, SID_CLOUD, CLOUD_TARGET, "sharepoint_online")

    values: list[tuple[str, Any]] = []
    for item in findings_json(env.client, SID_CLOUD):
        values += [(f, item.get(f)) for f in ORIGIN_FIELDS]
    _header, rows = csv_rows(env.client, SID_CLOUD)
    for row in rows:
        values += [(f, row.get(f) or None) for f in ORIGIN_FIELDS]
    sheet = report_sheet_columns(env.client, SID_CLOUD, "Filesystem findings")
    for row in sheet[1:]:
        values += list(zip(ORIGIN_FIELDS, row[-3:], strict=True))

    labels = [v for f, v in values if f == "connector_label" and v is not None]
    # Not vacuous: the registered session must really expose a label in every channel.
    assert len(labels) >= 3, values
    for field, value in values:
        if value is None:
            continue
        text = str(value)
        assert "@" not in text and "://" not in text, (field, text)
        assert CLOUD_TARGET not in text, (field, text)
        if field == "connector_family":
            assert text == "cloud", text
        if field == "connector_label":
            assert text in CLOSED_LABELS, text
