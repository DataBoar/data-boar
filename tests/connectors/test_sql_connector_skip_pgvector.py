"""T1.8 — main scan must not sample pgvector columns (#2434)."""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from unittest.mock import MagicMock

import pytest
from connectors.sql_connector import SQLConnector, _enrich_postgresql_udt_names


def test_sql_connector_exposes_pgvector_skip_helper():
    assert hasattr(SQLConnector, "skip_column_for_sampling")
    assert SQLConnector.skip_column_for_sampling(
        "embedding", "USER-DEFINED", udt_name="vector"
    )
    assert not SQLConnector.skip_column_for_sampling("content", "text", udt_name="text")


def test_skip_column_null_inspector_type_with_vector_udt():
    """SQLAlchemy 2.1.x reports pgvector as type NULL; udt_name must drive the skip."""
    assert SQLConnector.skip_column_for_sampling("embedding", "NULL", udt_name="vector")
    assert SQLConnector.skip_column_for_sampling(
        "embedding", "NullType()", udt_name="vector"
    )
    assert not SQLConnector.skip_column_for_sampling("embedding", "NULL", udt_name=None)
    assert not SQLConnector.skip_column_for_sampling(
        "embedding", "NULL", udt_name="text"
    )


def test_tsvector_builtin_type_is_not_skipped():
    """#2434 excludes pgvector (udt vector) only; built-in tsvector stays on the scan path."""
    assert not SQLConnector.skip_column_for_sampling(
        "doc_tsv", "tsvector", udt_name="tsvector"
    )
    assert not SQLConnector.skip_column_for_sampling("doc_tsv", "tsvector")


def test_enrich_postgresql_udt_names_fills_vector_udt():
    tables = [
        {
            "schema": "public",
            "table": "docs",
            "columns": [
                {"name": "embedding", "type": "NULL"},
                {"name": "body", "type": "TEXT", "udt_name": "text"},
            ],
        }
    ]

    class _Row:
        def __init__(self, a, b):
            self._a, self._b = a, b

        def __getitem__(self, idx):
            return (self._a, self._b)[idx]

    class _Result:
        def fetchall(self):
            return [_Row("embedding", "vector"), _Row("body", "text")]

    class _Conn:
        def execute(self, _stmt, params=None):
            assert params == {"schema": "public", "table": "docs"}
            return _Result()

    class _Eng:
        def connect(self):
            cm = MagicMock()
            cm.__enter__.return_value = _Conn()
            cm.__exit__.return_value = False
            return cm

    _enrich_postgresql_udt_names(_Eng(), tables)
    assert tables[0]["columns"][0]["udt_name"] == "vector"
    assert SQLConnector.skip_column_for_sampling(
        "embedding", tables[0]["columns"][0]["type"], udt_name="vector"
    )


def test_run_path_skips_vector_column_after_udt_enrichment(monkeypatch):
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
            {"name": "embedding", "type": "NULL"},
            {"name": "content", "type": "text"},
        ],
    }

    class _Row:
        def __init__(self, a, b):
            self._a, self._b = a, b

        def __getitem__(self, idx):
            return (self._a, self._b)[idx]

    class _Result:
        def fetchall(self):
            return [_Row("embedding", "vector")]

    class _Conn:
        def execute(self, _stmt, params=None):
            return _Result()

    class _Eng:
        def connect(self):
            cm = MagicMock()
            cm.__enter__.return_value = _Conn()
            cm.__exit__.return_value = False
            return cm

    _enrich_postgresql_udt_names(_Eng(), [item])
    conn._scan_table_recorded(
        item,
        _ScanContext("pg", "10.0.0.1", "postgresql", "pg"),
        MagicMock(),
    )
    assert "embedding" not in sampled
    assert "content" in sampled


def _psycopg2_available() -> bool:
    try:
        import psycopg2  # noqa: F401
    except ImportError:
        return False
    return True


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker not available")
@pytest.mark.skipif(not _psycopg2_available(), reason="psycopg2 not installed")
def test_pgvector_container_discover_enriches_udt_and_skips_sample(monkeypatch):
    """Live pgvector: inspector type NULL, catalog enrichment, no sample on embedding."""
    container = f"data-boar-pgvector-{uuid.uuid4().hex[:8]}"
    run = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            container,
            "-e",
            "POSTGRES_PASSWORD=secret",
            "-e",
            "PGDATA=/tmp/pgdata",
            "-p",
            "127.0.0.1::5432",
            "pgvector/pgvector:pg16",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if run.returncode != 0:
        pytest.skip(f"docker run failed: {run.stderr.strip()}")
    port_lines = (
        subprocess.run(
            ["docker", "port", container, "5432/tcp"],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .splitlines()
    )
    host_line = next(
        (ln for ln in port_lines if ln.startswith("127.0.0.1:")),
        port_lines[-1],
    )
    port = host_line.rsplit(":", 1)[-1]
    try:
        ddl = (
            "CREATE EXTENSION IF NOT EXISTS vector; "
            "DROP TABLE IF EXISTS t2434_docs; "
            "CREATE TABLE t2434_docs (embedding vector(3), content text);"
        )
        deadline = time.time() + 120
        while time.time() < deadline:
            probe = subprocess.run(
                [
                    "docker",
                    "exec",
                    container,
                    "psql",
                    "-U",
                    "postgres",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-c",
                    "SELECT 1",
                ],
                capture_output=True,
            )
            if probe.returncode != 0:
                time.sleep(1)
                continue
            applied = subprocess.run(
                [
                    "docker",
                    "exec",
                    container,
                    "psql",
                    "-U",
                    "postgres",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-c",
                    ddl,
                ],
                capture_output=True,
            )
            if applied.returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.fail("pgvector container did not become ready for DDL")
        connector = SQLConnector(
            {
                "name": "pg",
                "type": "database",
                "driver": "postgresql",
                "host": "127.0.0.1",
                "port": int(port),
                "database": "postgres",
                "user": "postgres",
                "password": "secret",
                "allow_private_networks": True,
            },
            db_manager=MagicMock(),
            scanner=MagicMock(),
            detection_config={},
        )
        connector.connect()
        discovered = connector.discover()
        row = next(
            (t for t in discovered if t.get("table") == "t2434_docs"),
            None,
        )
        if row is None:
            names = [(t.get("schema"), t.get("table")) for t in discovered[:20]]
            pytest.fail(f"t2434_docs missing after discover (seen {names!r})")
        emb = next(c for c in row["columns"] if c["name"] == "embedding")
        assert emb.get("udt_name") == "vector"
        assert SQLConnector.skip_column_for_sampling(
            "embedding", emb["type"], udt_name=emb.get("udt_name")
        )
        sampled: list[str] = []

        def _track(_schema, _table, column_name, limit=None):
            sampled.append(column_name)
            return "x"

        monkeypatch.setattr(connector, "sample", _track)
        from connectors.sql_connector import _ScanContext

        connector._scan_table_recorded(
            row,
            _ScanContext("pg", "127.0.0.1", "postgresql", "pg"),
            MagicMock(),
        )
        assert "embedding" not in sampled
        assert "content" in sampled
        connector.close()
    finally:
        subprocess.run(
            ["docker", "rm", "-f", container], check=False, capture_output=True
        )
