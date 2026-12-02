"""T1.8 — main scan must not sample pgvector columns (#2434)."""

from __future__ import annotations

from connectors.sql_connector import SQLConnector


def test_sql_connector_exposes_pgvector_skip_helper():
    assert hasattr(SQLConnector, "skip_column_for_sampling")
    assert SQLConnector.skip_column_for_sampling(
        "embedding", "USER-DEFINED", udt_name="vector"
    )
    assert not SQLConnector.skip_column_for_sampling("content", "text", udt_name="text")


def test_tsvector_builtin_type_is_not_skipped():
    """#2434 excludes pgvector (udt vector) only; built-in tsvector stays on the scan path."""
    assert not SQLConnector.skip_column_for_sampling(
        "doc_tsv", "tsvector", udt_name="tsvector"
    )
    assert not SQLConnector.skip_column_for_sampling("doc_tsv", "tsvector")


def test_run_path_skips_vector_column(monkeypatch):
    from unittest.mock import MagicMock

    from connectors.sql_connector import _ScanContext

    sampled: list[str] = []

    def _track_sample(self, schema, table, column_name, limit=None):
        sampled.append(column_name)
        return "sample"

    monkeypatch.setattr(SQLConnector, "sample", _track_sample)
    conn = SQLConnector(
        {"name": "pg", "type": "database", "driver": "postgresql"},
        db_manager=MagicMock(),
        scanner=MagicMock(),
        detection_config={},
    )
    conn.scanner.scan_column.return_value = {"sensitivity_level": "LOW"}
    item = {
        "schema": "public",
        "table": "docs",
        "columns": [
            {"name": "embedding", "type": "USER-DEFINED", "udt_name": "vector"},
            {"name": "content", "type": "text", "udt_name": "text"},
        ],
    }
    conn._scan_table_recorded(
        item,
        _ScanContext("pg", "10.0.0.1", "postgresql", "pg"),
        MagicMock(),
    )
    assert "embedding" not in sampled
    assert "content" in sampled
