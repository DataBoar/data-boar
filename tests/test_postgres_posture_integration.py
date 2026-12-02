"""DT1.6-I1 — AuditEngine + fake SQL boundary → posture in report (#2432).

Contract: ``docs/desenho/T1.6.md`` (DT1.6-I1). Fails if ``SQLConnector.run()`` drops
``_save_postgres_posture``, if the engine omits ``_postgres_posture``, or if the
report sheet is not written.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from openpyxl import load_workbook

from connectors.sql_connector import SQLConnector
from core.engine import AuditEngine
from core.licensing.guard import reset_license_guard_for_tests
from report.generator import _SHEET_POSTGRES_POSTURE

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

_VALID_CPF_SAMPLE = "529.982.247-25"
_TARGET_NAME = "pg-epic-i1"


class _FakeRow:
    def __init__(self, *values: Any) -> None:
        self._values = values

    def __getitem__(self, idx: int) -> Any:
        return self._values[idx]

    def __iter__(self):
        return iter(self._values)


class _FakeCursorResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[_FakeRow]:
        return [_FakeRow(*r) for r in self._rows]

    def fetchone(self):
        if not self._rows:
            return None
        return _FakeRow(*self._rows[0])

    def scalar(self) -> Any:
        if not self._rows:
            return None
        row = self._rows[0]
        return row[0] if isinstance(row, tuple) else row


class _FakeConn:
    """Routes ``execute`` by SQL prefix (same contract as lens unit fakes)."""

    def __init__(self, script: dict[str, list[tuple[Any, ...]]]) -> None:
        self._script = script

    def execute(self, stmt: Any, params: dict | None = None) -> _FakeCursorResult:
        sql = str(stmt).strip().lower()
        for prefix, rows in self._script.items():
            if sql.startswith(prefix):
                return _FakeCursorResult(rows)
        return _FakeCursorResult([])


def _posture_catalog_script() -> dict[str, list[tuple[Any, ...]]]:
    return {
        "select relrowsecurity from pg_catalog.pg_class limit 1": [()],
        "select c.relname, c.relrowsecurity from pg_class c join pg_namespace n": [
            ("customers", False),
        ],
        "select schemaname, tablename, policyname, qual from pg_policies": [],
        "select p.oid, p.proname, p.prosecdef, p.proacl from pg_proc p": [],
        "select table_schema, table_name, grantee, privilege_type from info": [],
        "select 1 from information_schema.columns limit 1": [(1,)],
        "select table_schema, table_name, column_name, udt_name "
        "from information_schema.columns": [],
        "select to_regclass('storage.buckets') is not null": [(False,)],
    }


def _fake_sql_boundary(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    posture_conn = _FakeConn(_posture_catalog_script())
    fake_engine = MagicMock()
    fake_engine.dialect.name = "postgresql"

    enter_cm = MagicMock()
    enter_cm.__enter__.return_value = posture_conn
    enter_cm.__exit__.return_value = False
    fake_engine.connect.return_value.execution_options.return_value = enter_cm

    def fake_connect(self: SQLConnector) -> None:
        self.engine = fake_engine

    def fake_discover(self: SQLConnector) -> list[dict[str, Any]]:
        return [
            {
                "schema": "public",
                "table": "customers",
                "columns": [{"name": "cpf", "type": "text", "udt_name": "text"}],
            }
        ]

    def fake_sample(
        self: SQLConnector,
        schema: str,
        table: str,
        column_name: str,
        limit: int | None = None,
    ) -> str:
        return _VALID_CPF_SAMPLE

    monkeypatch.setattr(SQLConnector, "connect", fake_connect)
    monkeypatch.setattr(SQLConnector, "discover", fake_discover)
    monkeypatch.setattr(SQLConnector, "sample", fake_sample)
    return fake_engine


def test_dt1_6_i1_audit_engine_posture_reaches_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_license_guard_for_tests()
    out_dir = tmp_path / "reports"
    out_dir.mkdir()
    db_path = tmp_path / "audit.db"
    cfg: dict[str, Any] = {
        "licensing": {"mode": "open"},
        "targets": [
            {
                "name": _TARGET_NAME,
                "type": "database",
                "driver": "postgresql",
                "host": "db.example.com",
                "port": 5432,
                "database": "app",
                "user": "reader",
                "password": "secret",
            }
        ],
        "file_scan": {"sample_limit": 5},
        "detection": {},
        "report": {"output_dir": str(out_dir)},
        "sqlite_path": str(db_path),
    }
    _fake_sql_boundary(monkeypatch)

    engine = AuditEngine(cfg, db_path=str(db_path))
    session_id = engine.start_audit()
    assert session_id

    report_path = engine.generate_final_reports(session_id)
    assert report_path
    xlsx = Path(report_path)
    assert xlsx.is_file()

    inv = engine.db_manager.get_data_source_inventory(session_id)
    posture_rows = [
        r
        for r in inv
        if r.get("product") == "postgresql_posture"
        and r.get("target_name") == _TARGET_NAME
    ]
    assert posture_rows, "postgres posture inventory row must exist"
    raw = posture_rows[0].get("raw_details") or ""
    assert "postgres_posture" in raw
    assert "public_readable" in raw

    wb = load_workbook(xlsx, read_only=True, data_only=True)
    try:
        assert _SHEET_POSTGRES_POSTURE in wb.sheetnames
        ws = wb[_SHEET_POSTGRES_POSTURE]
        header = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
        kind_i = header.index("Kind")
        obj_i = header.index("Object")
        access_i = header.index("Access exposure")
        match = False
        for row in ws.iter_rows(min_row=2, values_only=True):
            if row[kind_i] == "table" and row[obj_i] == "customers":
                assert row[access_i] == "public_readable"
                match = True
                break
        assert match, (
            "PostgreSQL exposure sheet must list customers with public_readable"
        )
    finally:
        wb.close()
