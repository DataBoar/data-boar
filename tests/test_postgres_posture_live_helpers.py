"""Unit tests for live PostgreSQL posture test hygiene helpers (T1.10, #2439)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from tests.test_postgres_posture_live import (
    DT16_ISOLATED_STORAGE_TABLE,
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
