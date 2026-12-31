"""A table that cannot be read is recorded and the others are scanned (SQL, Snowflake)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine.reflection import Inspector

from connectors.snowflake_connector import SnowflakeConnector
from connectors.sql_connector import SQLConnector, _tables_from_schema
from core.database import LocalDBManager
from core.scanner import DataScanner
from tests.m365_fake_graph import RegexScanner

CPF = "123.456.789-09"


class _ColumnScanner(RegexScanner):
    def scan_column(
        self, name: str, sample: str, connector_data_type: str | None = None
    ) -> dict[str, Any]:
        found = self.scan_file_content(sample, name)
        return found or {"sensitivity_level": "LOW", "pattern_detected": ""}


def test_sql_table_with_broken_catalog_does_not_hide_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "src.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        for name in ("a_ok", "b_broken", "c_ok"):
            conn.execute(text(f"CREATE TABLE {name} (doc TEXT)"))
            conn.execute(text(f"INSERT INTO {name} VALUES ('{CPF}')"))
    engine.dispose()
    real = Inspector.get_columns

    def get_columns(self: Any, table: str, schema: str | None = None, **kw: Any) -> Any:
        if table == "b_broken":
            raise RuntimeError(f"driver message with {CPF}")
        return real(self, table, schema=schema, **kw)

    monkeypatch.setattr(Inspector, "get_columns", get_columns)
    db = LocalDBManager(str(tmp_path / "audit.db"))
    try:
        db.set_current_session_id("s1")
        db.create_session_record("s1")
        target = {"name": "sql", "driver": "sqlite", "database": str(path)}
        SQLConnector(target, _ColumnScanner(), db).run()
        found, _, _, failures = db.get_findings("s1")
        assert [f["table_name"] for f in found] == ["a_ok", "c_ok"]
        assert [f["reason"] for f in failures] == ["sampling_error"]
        assert "b_broken" in failures[0]["details"]
        assert "driver message" not in failures[0]["details"]
        done = {table for _, table in db.list_completed_sql_tables("sql")}
        assert done == {"a_ok", "c_ok"}
        assert db.list_targets_with_pending_sql_tables() == {"sql"}

        monkeypatch.setattr(Inspector, "get_columns", real)
        SQLConnector(target, _ColumnScanner(), db).run()
        found = db.get_findings("s1")[0]
        assert sorted(f["table_name"] for f in found) == ["a_ok", "b_broken", "c_ok"]
        assert db.list_targets_with_pending_sql_tables() == set()
    finally:
        db.dispose()


def test_sql_schema_that_cannot_be_listed_is_reported() -> None:
    inspector = MagicMock()
    inspector.get_table_names.side_effect = RuntimeError("denied")
    failures: list[str] = []
    assert _tables_from_schema(inspector, "hr", failures) == []
    assert failures == ["hr: table list not read (RuntimeError)"]


class _Snowflake(SnowflakeConnector):
    """Catalog and rows from a dict; the driver itself is never loaded."""

    column = "DOC"
    broken_columns: set[str] = set()
    broken_samples: set[str] = set()

    def connect(self) -> None:
        cursor = MagicMock()

        def execute(sql: str, params: Any = None) -> None:
            if any(name in sql for name in self.broken_samples):
                raise RuntimeError(f"driver message with {CPF}")

        cursor.execute.side_effect = execute
        cursor.fetchmany.return_value = [(CPF,)]
        self._conn = MagicMock()
        self._conn.cursor.return_value = cursor

    def _list_tables(self) -> list[dict[str, str]]:
        return [{"schema": "S", "table": t} for t in ("T_ONE", "T_TWO", "T_SIX")]

    def _get_columns(self, schema: str, table: str) -> list[dict[str, str]]:
        if table in self.broken_columns:
            raise RuntimeError(f"driver message with {CPF}")
        return [{"name": self.column, "type": "TEXT"}]


@pytest.mark.parametrize("stage", ["broken_columns", "broken_samples"])
def test_snowflake_failed_table_is_recorded_and_retried_on_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    db = LocalDBManager(str(tmp_path / "audit.db"))
    try:
        db.set_current_session_id("s1")
        db.create_session_record("s1")
        monkeypatch.setattr(_Snowflake, stage, {"T_TWO"})
        _Snowflake({"name": "sf"}, _ColumnScanner(), db).run()
        found, _, _, failures = db.get_findings("s1")
        assert [f["table_name"] for f in found] == ["T_ONE", "T_SIX"]
        assert [f["reason"] for f in failures] == ["sampling_error"]
        assert "T_TWO" in failures[0]["details"]
        assert "driver message" not in failures[0]["details"]
        assert db.list_completed_sql_tables("sf") == {("S", "T_ONE"), ("S", "T_SIX")}

        monkeypatch.setattr(_Snowflake, stage, set())
        _Snowflake({"name": "sf"}, _ColumnScanner(), db).run()
        found = db.get_findings("s1")[0]
        assert sorted(f["table_name"] for f in found) == ["T_ONE", "T_SIX", "T_TWO"]
        assert ("S", "T_TWO") in db.list_completed_sql_tables("sf")
    finally:
        db.dispose()


def test_snowflake_unread_column_is_still_judged_by_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = LocalDBManager(str(tmp_path / "audit.db"))
    try:
        db.set_current_session_id("s1")
        db.create_session_record("s1")
        monkeypatch.setattr(_Snowflake, "column", "cpf")
        monkeypatch.setattr(_Snowflake, "broken_samples", {"T_TWO"})
        for _ in range(2):  # the scan, then a resume that fails again
            _Snowflake({"name": "sf"}, DataScanner(), db).run()
            found, _, _, failures = db.get_findings("s1")
            levels = {f["table_name"]: f["sensitivity_level"] for f in found}
            assert levels == dict.fromkeys(("T_ONE", "T_TWO", "T_SIX"), "HIGH")
            assert len(found) == 3
            assert {f["reason"] for f in failures} == {"sampling_error"}
        assert ("S", "T_TWO") in db.list_in_progress_sql_tables("sf")
    finally:
        db.dispose()
