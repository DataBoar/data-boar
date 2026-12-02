"""AuditEngine boundary fakes for T1.6 acceptance / integration tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import pytest
from openpyxl import load_workbook

from connectors.sql_connector import SQLConnector
from core.engine import AuditEngine
from core.licensing.guard import reset_license_guard_for_tests
from report.generator import _SHEET_POSTGRES_POSTURE
from tests.fixtures.postgres_posture_fakes import FakeConn

_VALID_CPF = "529.982.247-25"


class FakeRow:
    def __init__(self, *values: Any) -> None:
        self._values = values

    def __getitem__(self, idx: int) -> Any:
        return self._values[idx]


class _FakeCursorResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[FakeRow]:
        return [FakeRow(*r) for r in self._rows]

    def fetchone(self):
        if not self._rows:
            return None
        return FakeRow(*self._rows[0])

    def scalar(self) -> Any:
        if not self._rows:
            return None
        return self._rows[0][0]


def _base_script() -> dict[str, list[tuple[Any, ...]]]:
    return {
        "select relrowsecurity from pg_catalog.pg_class limit 1": [()],
        "select schemaname, tablename, policyname, qual from pg_policies": [],
        "select p.oid, p.proname, p.prosecdef, p.proacl from pg_proc p": [],
        "select table_schema, table_name, grantee, privilege_type from info": [],
        "select 1 from information_schema.columns limit 1": [(1,)],
        "select table_schema, table_name, column_name, udt_name from information_schema.columns": [],
        "select to_regclass('storage.buckets') is not null": [(False,)],
    }


def script_at1_6_1() -> dict[str, list[tuple[Any, ...]]]:
    script = _base_script()
    script["select c.relname, c.relrowsecurity from pg_class c join pg_namespace n"] = [
        ("clientes", False)
    ]
    return script


def conn_factory_at1_6_2() -> FakeConn:
    script = _base_script()

    class _Conn(FakeConn):
        def execute(self, stmt: Any, params: dict | None = None) -> _FakeCursorResult:
            sql = str(stmt).strip().lower()
            table = (params or {}).get("table", "")
            if "select c.relname, c.relrowsecurity" in sql:
                if table == "permissive_tbl":
                    return _FakeCursorResult([("permissive_tbl", True)])
                if table == "tenant_tbl":
                    return _FakeCursorResult([("tenant_tbl", True)])
            if "pg_policies" in sql and table == "permissive_tbl":
                return _FakeCursorResult([("public", "permissive_tbl", "p", "true")])
            if "pg_policies" in sql and table == "tenant_tbl":
                return _FakeCursorResult(
                    [("public", "tenant_tbl", "p", "(tenant_id = current_setting")]
                )
            return super().execute(stmt, params)

    return _Conn(script)


def script_at1_6_3() -> dict[str, list[tuple[Any, ...]]]:
    script = _base_script()
    script[
        "select table_schema, table_name, column_name, udt_name from information_schema.columns"
    ] = [
        ("public", "chunks", "embedding", "vector"),
        ("public", "chunks", "body", "text"),
    ]
    script["select c.relname, c.relrowsecurity from pg_class c join pg_namespace n"] = [
        ("chunks", False)
    ]
    return script


def script_at1_6_7() -> dict[str, list[tuple[Any, ...]]]:
    script = _base_script()
    script["select to_regclass('storage.buckets') is not null"] = [(True,)]
    script[
        "select id, name, public, file_size_limit, allowed_mime_types from storage.buckets"
    ] = [("bid", "avatars", True, 1000, None)]
    script["select bucket_id, name, owner, metadata from storage.objects"] = [
        ("bid", "a.png", None, None)
    ]
    script["select c.relname, c.relrowsecurity from pg_class c join pg_namespace n"] = [
        ("clientes", False)
    ]
    return script


def apply_sql_boundary(
    monkeypatch: pytest.MonkeyPatch,
    script: dict[str, list[tuple[Any, ...]]],
    discover: list[dict[str, Any]],
    *,
    sample: str = _VALID_CPF,
    conn_factory: Callable[[], FakeConn] | None = None,
) -> None:
    posture_conn = conn_factory() if conn_factory is not None else FakeConn(script)

    fake_engine = __import__("unittest.mock", fromlist=["MagicMock"]).MagicMock()
    fake_engine.dialect.name = "postgresql"
    enter_cm = __import__("unittest.mock", fromlist=["MagicMock"]).MagicMock()
    enter_cm.__enter__.return_value = posture_conn
    enter_cm.__exit__.return_value = False
    fake_engine.connect.return_value.execution_options.return_value = enter_cm

    def fake_connect(self: SQLConnector) -> None:
        self.engine = fake_engine

    def fake_discover(self: SQLConnector) -> list[dict[str, Any]]:
        return discover

    def fake_sample(self: SQLConnector, *a: Any, **k: Any) -> str:
        return sample

    monkeypatch.setattr(SQLConnector, "connect", fake_connect)
    monkeypatch.setattr(SQLConnector, "discover", fake_discover)
    monkeypatch.setattr(SQLConnector, "sample", fake_sample)


def run_pg_audit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: dict[str, list[tuple[Any, ...]]],
    discover: list[dict[str, Any]],
    *,
    licensing: dict[str, Any] | None = None,
    target_name: str = "pg-acc",
    driver: str = "postgresql",
    conn_factory: Callable[[], FakeConn] | None = None,
    sample: str | None = None,
) -> Path:
    reset_license_guard_for_tests()
    out_dir = tmp_path / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "audit.db"
    lic = licensing or {"mode": "open"}
    if driver == "postgresql":
        apply_sql_boundary(
            monkeypatch,
            dict(script),
            discover,
            conn_factory=conn_factory,
            sample=sample or _VALID_CPF,
        )
    cfg: dict[str, Any] = {
        "licensing": lic,
        "targets": [
            {
                "name": target_name,
                "type": "database",
                "driver": driver,
                "host": "db.example.com",
                "port": 5432,
                "database": "app",
                "user": "reader",
                "password": "secret",
                **(
                    {"database": str(tmp_path / "local.db")}
                    if driver == "sqlite"
                    else {}
                ),
            }
        ],
        "file_scan": {"sample_limit": 5},
        "detection": {},
        "report": {"output_dir": str(out_dir)},
        "sqlite_path": str(db_path),
    }
    if driver == "sqlite":
        import sqlite3

        sqlite3.connect(str(tmp_path / "local.db")).close()
    engine = AuditEngine(cfg, db_path=str(db_path))
    session_id = engine.start_audit()
    assert session_id
    report_path = engine.generate_final_reports(session_id)
    assert report_path
    return Path(report_path)


def sheet_rows(xlsx: Path) -> tuple[list[str], list[tuple[Any, ...]]]:
    wb = load_workbook(xlsx, read_only=True, data_only=True)
    try:
        if _SHEET_POSTGRES_POSTURE not in wb.sheetnames:
            return [], []
        ws = wb[_SHEET_POSTGRES_POSTURE]
        header = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
        body = [tuple(row) for row in ws.iter_rows(min_row=2, values_only=True)]
        return header, body
    finally:
        wb.close()


def col_index(header: list[str], name: str) -> int:
    return header.index(name)
