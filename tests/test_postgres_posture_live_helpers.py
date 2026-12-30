"""Unit tests for live PostgreSQL posture test hygiene helpers (T1.10, #2439)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from tests.test_postgres_posture_live import (
    DT16_ISOLATED_STORAGE_TABLE,
    DT16_NO_STORAGE_ROLE,
    _cleanup_storage_isolated,
    _drop_role_without_storage_usage,
    install_vector_extension_or_skip,
    prepare_storage_schema_isolated,
)

_VECTOR_AVAIL_SQL = "pg_available_extensions"


class _FakeResult:
    def __init__(self, scalar: Any) -> None:
        self._scalar = scalar

    def scalar(self) -> Any:
        return self._scalar


def test_install_vector_skips_when_extension_not_on_server():
    conn = MagicMock()
    conn.execute.side_effect = lambda stmt: _FakeResult(
        None if _VECTOR_AVAIL_SQL in str(stmt) else 1
    )
    with pytest.raises(pytest.skip.Exception) as exc:
        install_vector_extension_or_skip(conn)
    assert "pgvector extension not available" in str(exc.value).lower()


def test_install_vector_skips_when_create_extension_denied():
    conn = MagicMock()

    def _execute(stmt: Any) -> _FakeResult:
        sql = str(stmt)
        if _VECTOR_AVAIL_SQL in sql:
            return _FakeResult(1)
        if "create extension" in sql.lower():
            raise ProgrammingError(
                "CREATE EXTENSION IF NOT EXISTS vector",
                {},
                Exception("permission denied to create extension"),
            )
        return _FakeResult(1)

    conn.execute.side_effect = _execute
    with pytest.raises(pytest.skip.Exception) as exc:
        install_vector_extension_or_skip(conn)
    assert "cannot create extension vector" in str(exc.value).lower()


def test_install_vector_does_not_skip_on_connection_error():
    """S4 (#2439): a dropped connection is a failure, never a skip."""
    conn = MagicMock()

    def _execute(stmt: Any) -> _FakeResult:
        if _VECTOR_AVAIL_SQL in str(stmt):
            return _FakeResult(1)
        raise OperationalError(
            "CREATE EXTENSION IF NOT EXISTS vector",
            {},
            Exception("server closed the connection unexpectedly"),
        )

    conn.execute.side_effect = _execute
    with pytest.raises(OperationalError):
        install_vector_extension_or_skip(conn)


def test_prepare_storage_isolated_never_drops_storage_buckets():
    calls: list[str] = []
    conn = MagicMock()

    def _execute(stmt: Any) -> _FakeResult:
        sql = str(stmt)
        calls.append(sql.lower())
        if "to_regclass" in sql and "storage.buckets" in sql:
            return _FakeResult(True)
        return _FakeResult(None)

    conn.execute.side_effect = _execute
    prepare_storage_schema_isolated(conn)
    joined = "\n".join(calls)
    assert "drop table" not in joined or "storage.buckets" not in joined
    assert not any(
        "drop table" in c and "storage.buckets" in c.replace(" if exists", "")
        for c in calls
    )


def test_dt16_isolated_table_name_has_prefix():
    assert DT16_ISOLATED_STORAGE_TABLE.startswith("dt16_")


def _recording_conn(*, schema_exists: bool, role_exists: bool = True, fail_on=None):
    """Mock connection recording lower-cased SQL; ``fail_on`` raises on a matching statement."""
    calls: list[str] = []
    conn = MagicMock()

    def _execute(stmt: Any) -> _FakeResult:
        sql = str(stmt)
        low = sql.lower()
        calls.append(low)
        if fail_on is not None and fail_on in low:
            raise ProgrammingError(sql, {}, Exception("boom"))
        if "pg_namespace" in low:
            return _FakeResult(schema_exists)
        if "pg_roles" in low and "rolname = :r" in low:
            return _FakeResult(1 if role_exists else None)
        if "current_database" in low:
            return _FakeResult("testdb")
        return _FakeResult(None)

    conn.execute.side_effect = _execute
    return conn, calls


def test_prepare_storage_isolated_drops_schema_it_created_when_create_table_fails():
    """N2 (#2450): a failing CREATE TABLE must not leak the schema this call created."""
    conn, calls = _recording_conn(schema_exists=False, fail_on="create table")
    with pytest.raises(ProgrammingError):
        prepare_storage_schema_isolated(conn)
    assert any("create schema" in c for c in calls)
    assert any("drop schema if exists storage" in c for c in calls)


def test_prepare_storage_isolated_keeps_preexisting_schema_when_create_table_fails():
    """N2 (#2450): a schema that already existed is never dropped on failure."""
    conn, calls = _recording_conn(schema_exists=True, fail_on="create table")
    with pytest.raises(ProgrammingError):
        prepare_storage_schema_isolated(conn)
    assert not any("drop schema" in c for c in calls)


def test_drop_role_revokes_database_grant_before_drop_role():
    """N3 (#2450): REVOKE must precede DROP ROLE (a role with grants cannot be dropped)."""
    conn, calls = _recording_conn(schema_exists=False)
    _drop_role_without_storage_usage(conn)
    ddl = [c for c in calls if c.startswith(("revoke", "drop role"))]
    assert len(ddl) == 2
    assert ddl[0].startswith("revoke all on database")
    assert DT16_NO_STORAGE_ROLE in ddl[0]
    assert ddl[1] == f"drop role {DT16_NO_STORAGE_ROLE}"


def test_drop_role_is_noop_when_role_absent():
    conn, calls = _recording_conn(schema_exists=False, role_exists=False)
    _drop_role_without_storage_usage(conn)
    assert not any(c.startswith(("revoke", "drop role")) for c in calls)


def test_cleanup_storage_isolated_drops_table_before_schema():
    conn, calls = _recording_conn(schema_exists=False)
    _cleanup_storage_isolated(conn, True, True)
    assert calls == [
        f"drop table if exists storage.{DT16_ISOLATED_STORAGE_TABLE}",
        "drop schema if exists storage",
    ]


def test_cleanup_storage_isolated_touches_only_what_was_created():
    conn, calls = _recording_conn(schema_exists=False)
    _cleanup_storage_isolated(conn, False, False)
    assert calls == []
    _cleanup_storage_isolated(conn, False, True)
    assert calls == [f"drop table if exists storage.{DT16_ISOLATED_STORAGE_TABLE}"]
    calls.clear()
    _cleanup_storage_isolated(conn, True, False)
    assert calls == ["drop schema if exists storage"]
