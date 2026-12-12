"""T1.7 — variant redshift|citus reaches T1.2 sampling branches (#2433)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from connectors.sql_connector import SQLConnector
from sqlalchemy import text
from sqlalchemy.dialects.postgresql.psycopg2 import PGDialect_psycopg2


def test_pg_set_local_statement_timeout_is_literal_not_bound():
    """PostgreSQL SET rejects bind parameters; the timeout must be inlined."""
    bound = text("SET LOCAL statement_timeout = :mt").bindparams(mt=5000)
    compiled_bound = str(bound.compile(dialect=PGDialect_psycopg2()))
    assert "%(mt)s" in compiled_bound or "$" in compiled_bound

    literal = text("SET LOCAL statement_timeout = 5000")
    compiled_literal = str(literal.compile(dialect=PGDialect_psycopg2()))
    assert "5000" in compiled_literal
    assert "%(mt)s" not in compiled_literal


def test_effective_sampling_dialect_maps_variant():
    conn = SQLConnector(
        {
            "name": "pg",
            "type": "database",
            "driver": "postgresql",
            "variant": "redshift",
        },
        db_manager=MagicMock(),
        scanner=MagicMock(),
        detection_config={},
    )
    conn.engine = MagicMock()
    conn.engine.dialect.name = "postgresql"
    assert conn._effective_sampling_dialect() == "redshift"
    conn.config["variant"] = "citus"
    assert conn._effective_sampling_dialect() == "citus"
    conn.config.pop("variant", None)
    assert conn._effective_sampling_dialect() == "postgresql"


def _pg_variant_connector(
    variant: str,
    *,
    timeout_ms: int = 4200,
) -> SQLConnector:
    conn = SQLConnector(
        {
            "name": "pg",
            "type": "database",
            "driver": "postgresql",
            "variant": variant,
            "sample_statement_timeout_ms": timeout_ms,
        },
        db_manager=MagicMock(),
        scanner=MagicMock(),
        detection_config={},
    )
    conn.engine = MagicMock()
    conn.engine.dialect.name = "postgresql"
    return conn


def _mock_pg_connection():
    mock_conn = MagicMock()
    executed: list[object] = []

    def _execute(stmt, *args, **kwargs):
        executed.append(stmt)
        return MagicMock()

    mock_conn.execute = _execute
    mock_conn.begin.return_value.__enter__ = lambda _self: mock_conn
    mock_conn.begin.return_value.__exit__ = MagicMock(return_value=False)
    engine = MagicMock()
    engine.dialect.name = "postgresql"
    engine.connect.return_value.__enter__ = lambda _self: mock_conn
    engine.connect.return_value.__exit__ = MagicMock(return_value=False)
    return engine, mock_conn, executed


def _set_local_statement_timeout_calls(executed: list[object]) -> list[object]:
    out: list[object] = []
    for stmt in executed:
        text = str(stmt)
        compiled = getattr(stmt, "text", None)
        if compiled is not None:
            text = f"{text} {compiled}"
        if "statement_timeout" in text:
            out.append(stmt)
    return out


@patch(
    "connectors.sql_connector.execute_column_sample_plan",
    return_value=[("cell",)],
)
@patch("connectors.sql_table_row_estimate.estimate_table_rows", return_value=None)
def test_dt1_7_sample_redshift_variant_sets_local_statement_timeout(
    _estimate, _execute_plan
):
    connector = _pg_variant_connector("redshift")
    engine, _mock_conn, executed = _mock_pg_connection()
    connector.engine = engine

    connector.sample("public", "events", "payload", limit=3)

    timeout_calls = _set_local_statement_timeout_calls(executed)
    assert timeout_calls, (
        "redshift variant must SET LOCAL statement_timeout before sampling"
    )
    stmt = timeout_calls[0]
    compiled = str(stmt)
    extra = getattr(stmt, "text", None)
    if extra is not None:
        compiled = f"{compiled} {extra}"
    assert str(stmt) == "SET LOCAL statement_timeout = 4200"
    assert ":mt" not in compiled
    assert "%(mt)s" not in compiled


@patch(
    "connectors.sql_connector.execute_column_sample_plan",
    return_value=[("cell",)],
)
@patch("connectors.sql_table_row_estimate.estimate_table_rows", return_value=None)
def test_dt1_7_sample_citus_variant_sets_local_statement_timeout(
    _estimate, _execute_plan
):
    connector = _pg_variant_connector("citus")
    engine, _mock_conn, executed = _mock_pg_connection()
    connector.engine = engine

    connector.sample("public", "shards", "body", limit=3)

    assert _set_local_statement_timeout_calls(executed), (
        "citus variant must SET LOCAL statement_timeout before sampling"
    )


@patch(
    "connectors.sql_connector.execute_column_sample_plan",
    return_value=[(b"\x89PNG",)],
)
def test_dt1_7_blob_prefix_redshift_variant_sets_local_statement_timeout(
    _execute_plan,
):
    connector = _pg_variant_connector("redshift")
    engine, _mock_conn, executed = _mock_pg_connection()
    connector.engine = engine

    connector._sample_column_prefixes(
        "public",
        "blobs",
        "data",
        "bytea",
        limit=2,
    )

    assert _set_local_statement_timeout_calls(executed), (
        "redshift variant BLOB prefix probe must SET LOCAL statement_timeout"
    )


@patch(
    "connectors.sql_connector.execute_column_sample_plan",
    return_value=[(b"\x89PNG",)],
)
def test_dt1_7_blob_prefix_citus_variant_sets_local_statement_timeout(
    _execute_plan,
):
    connector = _pg_variant_connector("citus")
    engine, _mock_conn, executed = _mock_pg_connection()
    connector.engine = engine

    connector._sample_column_prefixes(
        "public",
        "blobs",
        "data",
        "bytea",
        limit=2,
    )

    assert _set_local_statement_timeout_calls(executed), (
        "citus variant BLOB prefix probe must SET LOCAL statement_timeout"
    )


@patch(
    "connectors.sql_connector.execute_column_sample_plan",
    return_value=[("cell",)],
)
@patch("connectors.sql_table_row_estimate.estimate_table_rows", return_value=100)
def test_dt1_7_sample_redshift_uses_redshift_row_estimator(
    mock_estimate, _execute_plan
):
    connector = _pg_variant_connector("redshift")
    engine, mock_conn, _executed = _mock_pg_connection()
    connector.engine = engine

    connector.sample("public", "events", "payload", limit=3)

    mock_estimate.assert_called_once()
    assert mock_estimate.call_args[0][1] == "redshift"
