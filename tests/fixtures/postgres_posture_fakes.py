"""Shared fakes for T1.6 posture tests (fake catalog SQL, no network)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock


class FakeRow:
    def __init__(self, *values: Any) -> None:
        self._values = values

    def __getitem__(self, idx: int) -> Any:
        return self._values[idx]

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


class FakeCursorResult:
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
        row = self._rows[0]
        return row[0] if isinstance(row, tuple) else row


class FakeConn:
    """Routes ``execute`` by SQL prefix; records calls."""

    def __init__(self, script: dict[str, list[tuple[Any, ...]]]) -> None:
        self._script = script
        self.calls: list[str] = []

    def execute(self, stmt: Any, params: dict | None = None) -> FakeCursorResult:
        sql = str(stmt).strip().lower()
        self.calls.append(sql)
        for prefix, rows in self._script.items():
            if sql.startswith(prefix):
                return FakeCursorResult(rows)
        return FakeCursorResult([])


def make_autocommit_engine(conn: FakeConn) -> MagicMock:
    eng = MagicMock()
    eng.dialect.name = "postgresql"
    connect_cm = MagicMock()
    connect_cm.__enter__.return_value = conn
    connect_cm.__exit__.return_value = False

    def execution_options(**kwargs: Any) -> MagicMock:
        assert kwargs.get("isolation_level") == "AUTOCOMMIT"
        return connect_cm

    eng.connect.return_value.execution_options.side_effect = execution_options
    return eng


def exposure_base_script() -> dict[str, list[tuple[Any, ...]]]:
    return {
        "select relrowsecurity from pg_catalog.pg_class limit 1": [(False,)],
        "select c.relname, c.relrowsecurity from pg_class c join pg_namespace n": [],
        "select schemaname, tablename, policyname, qual from pg_policies": [],
        "select p.oid, p.proname, p.prosecdef, p.proacl from pg_proc p": [],
        "select table_schema, table_name, grantee, privilege_type from info": [],
        "select 1 from information_schema.columns limit 1": [(1,)],
        "select table_schema, table_name, column_name, udt_name from information_schema.columns": [],
        "select to_regclass('storage.buckets') is not null": [(False,)],
    }
