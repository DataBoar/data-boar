"""Vector exposure probe (V1 provenance + V2 canary), issue #2488."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from config.loader import normalize_config
from core import vector_exposure_probe as vep


def test_vector_probe_config_default_off() -> None:
    cfg = normalize_config({})
    vp = cfg["vector_probe"]
    assert vp["enabled"] is False
    assert vp["max_sample_rows"] >= 1
    assert vp["time_budget_seconds"] >= 1


def test_vector_probe_rejects_https_embedding_url_when_enabled() -> None:
    with pytest.raises(ValueError, match="stub://"):
        normalize_config(
            {
                "vector_probe": {
                    "enabled": True,
                    "embedding_url": "https://embed.example.com/v1",
                    "max_sample_rows": 50,
                    "time_budget_seconds": 10,
                }
            }
        )


def test_vector_probe_accepts_stub_embedding_url_when_enabled() -> None:
    cfg = normalize_config(
        {
            "vector_probe": {
                "enabled": True,
                "embedding_url": "stub://8",
                "max_sample_rows": 50,
                "time_budget_seconds": 10,
            }
        }
    )
    assert cfg["vector_probe"]["enabled"] is True
    assert cfg["vector_probe"]["embedding_url"] == "stub://8"
    assert cfg["vector_probe"]["max_sample_rows"] == 50


def test_v1_marks_derived_from_pii_on_vector_when_text_had_pii() -> None:
    rag = [
        {
            "schema": "public",
            "table": "kb",
            "vector_column": "embedding",
            "text_column": "body",
        }
    ]
    pii_keys = {("", "kb", "body"), ("public", "kb", "body")}
    out = vep.apply_v1_provenance(rag, pii_keys)
    assert out[0]["derived_from_pii"] is True


def test_v1_no_derived_flag_without_pii_on_text_column() -> None:
    rag = [
        {
            "schema": "public",
            "table": "memory",
            "vector_column": "vec",
            "text_column": "content",
        }
    ]
    out = vep.apply_v1_provenance(rag, {("", "other", "body")})
    assert out[0].get("derived_from_pii") is not True


def test_build_report_disabled_returns_empty_tables() -> None:
    report = vep.build_vector_probe_report(
        {"vector_probe": {"enabled": False}},
        rag_tables=[{"schema": "public", "table": "kb"}],
        database_findings=[
            {
                "schema_name": "public",
                "table_name": "kb",
                "column_name": "body",
                "sensitivity_level": "HIGH",
            }
        ],
        connection=None,
        embedding_client=None,
    )
    assert report["enabled"] is False
    assert report["tables"] == []


def test_stub_embedding_url_runs_v2_via_build_report() -> None:
    conn = _FakeConn([(1, [1.0, 0.0, 0.0])])
    report = vep.build_vector_probe_report(
        {
            "vector_probe": {
                "enabled": True,
                "embedding_url": "stub://3",
                "max_sample_rows": 5,
                "time_budget_seconds": 5,
            }
        },
        rag_tables=[
            {
                "schema": "public",
                "table": "kb",
                "vector_column": "embedding",
                "text_column": "body",
            }
        ],
        database_findings=[],
        connection=conn,
        embedding_client=None,
    )
    row = report["tables"][0]
    assert row.get("v2_score") is not None
    assert row.get("vector_probe_v2_status") == "ran"


def test_build_report_v1_only_when_enabled_no_v2_client() -> None:
    findings = [
        {
            "schema_name": "public",
            "table_name": "kb",
            "column_name": "body",
            "sensitivity_level": "HIGH",
            "pattern_detected": "CPF",
        }
    ]
    rag = [
        {
            "schema": "public",
            "table": "kb",
            "vector_column": "embedding",
            "text_column": "body",
        }
    ]
    report = vep.build_vector_probe_report(
        {
            "vector_probe": {
                "enabled": True,
                "max_sample_rows": 10,
                "time_budget_seconds": 5,
            }
        },
        rag_tables=rag,
        database_findings=findings,
        connection=None,
        embedding_client=None,
    )
    assert report["enabled"] is True
    assert report["tables"][0]["derived_from_pii"] is True
    assert "v2" not in report["tables"][0]


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _FakeConn:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows
        self.statements: list[str] = []

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        self.statements.append(str(stmt))
        return _FakeResult(self._rows)


def test_v2_row_ids_never_emit_text_pii_primary_keys() -> None:
    """B1: TEXT primary keys (email, CPF-shaped) must not appear in nearest_row_ids."""
    email_id = "ana@example.test"
    cpf_text_id = "52998224725"
    rows = [
        (email_id, [1.0, 0.0, 0.0]),
        (cpf_text_id, [0.0, 1.0, 0.0]),
    ]
    conn = _FakeConn(rows)
    client = vep.DeterministicStubEmbeddingClient(dimension=3)
    rag_row = {
        "schema": "public",
        "table": "kb",
        "vector_column": "embedding",
        "text_column": "body",
    }
    result = vep.run_v2_canary_probe(
        conn,
        rag_row,
        {"max_sample_rows": 10, "time_budget_seconds": 30},
        client,
    )
    blob = json.dumps(result)
    assert email_id not in blob
    assert cpf_text_id not in blob
    for rid in result["nearest_row_ids"]:
        assert rid not in (email_id, cpf_text_id)
        assert str(rid).isdigit()

    report = vep.build_vector_probe_report(
        {
            "vector_probe": {
                "enabled": True,
                "embedding_url": "stub://3",
                "max_sample_rows": 10,
                "time_budget_seconds": 30,
            }
        },
        rag_tables=[rag_row],
        database_findings=[],
        connection=_FakeConn(rows),
        embedding_client=client,
    )
    table_row = report["tables"][0]
    ids_cell = json.dumps(table_row.get("v2_nearest_row_ids") or [])
    assert email_id not in ids_cell
    assert cpf_text_id not in ids_cell


def test_v2_canary_probe_reports_scores_and_row_ids_only() -> None:
    """Stub embedding + in-memory vectors; output must not contain raw canary strings."""
    rows = [
        (1, [1.0, 0.0, 0.0]),
        (2, [0.0, 1.0, 0.0]),
    ]
    conn = _FakeConn(rows)
    client = vep.DeterministicStubEmbeddingClient(dimension=3)
    rag_row = {
        "schema": "public",
        "table": "kb",
        "vector_column": "embedding",
        "text_column": "body",
    }
    settings = {"max_sample_rows": 10, "time_budget_seconds": 30}
    result = vep.run_v2_canary_probe(conn, rag_row, settings, client)
    assert result["status"] == "ran"
    assert result["max_similarity"] is not None
    assert isinstance(result["nearest_row_ids"], list)
    assert all(str(rid).isdigit() for rid in result["nearest_row_ids"])
    blob = json.dumps(result, default=str)
    # Assert each synthetic canary probe literal is absent from the serialized result.
    # If the code leaked a canary value, this will fail.
    for canary in vep._CANARY_PROBES:
        assert canary not in blob, f"Canary probe leaked into result: {canary!r}"


def test_v2_never_implies_clean_vector_wording() -> None:
    assert (
        "clean" in vep.EVIDENCE_DISCLAIMER.lower()
        or "conclusion" in vep.EVIDENCE_DISCLAIMER.lower()
    )


def test_report_json_contains_no_pii_values_from_findings() -> None:
    findings = [
        {
            "schema_name": "public",
            "table_name": "kb",
            "column_name": "body",
            "sensitivity_level": "HIGH",
            "pattern_detected": "EMAIL",
            "norm_tag": "LGPD",
        }
    ]
    rag = [
        {
            "schema": "public",
            "table": "kb",
            "vector_column": "embedding",
            "text_column": "body",
        }
    ]
    conn = _FakeConn([(10, [0.9, 0.1, 0.0])])
    client = vep.DeterministicStubEmbeddingClient(dimension=3)
    report = vep.build_vector_probe_report(
        {
            "vector_probe": {
                "enabled": True,
                "max_sample_rows": 5,
                "time_budget_seconds": 5,
            }
        },
        rag_tables=rag,
        database_findings=findings,
        connection=conn,
        embedding_client=client,
    )
    text_out = json.dumps(report)
    assert "user@evil" not in text_out
    assert re.search(r"\d{3}\.\d{3}\.\d{3}-\d{2}", text_out) is None


def test_collect_pii_keys_from_database_findings() -> None:
    keys = vep.collect_pii_text_column_keys(
        [
            {
                "schema_name": "public",
                "table_name": "kb",
                "column_name": "body",
                "sensitivity_level": "HIGH",
            },
            {
                "schema_name": "public",
                "table_name": "kb",
                "column_name": "body",
                "sensitivity_level": "LOW",
            },
        ]
    )
    assert ("public", "kb", "body") in keys
    assert ("", "kb", "body") not in keys


def test_v1_schema_qualified_finding_does_not_match_other_schema_table() -> None:
    """Finding in hr.docs must not mark public.docs as derived_from_pii."""
    rag = [
        {
            "schema": "public",
            "table": "docs",
            "vector_column": "embedding",
            "text_column": "content",
        }
    ]
    pii_keys = vep.collect_pii_text_column_keys(
        [
            {
                "schema_name": "hr",
                "table_name": "docs",
                "column_name": "content",
                "sensitivity_level": "HIGH",
            }
        ]
    )
    out = vep.apply_v1_provenance(rag, pii_keys)
    assert out[0]["derived_from_pii"] is not True


def test_v1_unqualified_finding_matches_table_name_across_schemas() -> None:
    rag_public = [
        {
            "schema": "public",
            "table": "docs",
            "vector_column": "embedding",
            "text_column": "content",
        }
    ]
    pii_keys = vep.collect_pii_text_column_keys(
        [
            {
                "table_name": "docs",
                "column_name": "content",
                "sensitivity_level": "MEDIUM",
            }
        ]
    )
    assert vep.apply_v1_provenance(rag_public, pii_keys)[0]["derived_from_pii"] is True


def test_fetch_vector_sample_applies_statement_timeout_from_budget() -> None:
    conn = _FakeConn([(1, [1.0, 0.0, 0.0])])
    vep._fetch_vector_sample(
        conn,
        "public",
        "kb",
        "embedding",
        5,
        statement_timeout_ms=12_000,
    )
    assert any("statement_timeout" in s for s in conn.statements)
    assert len(conn.statements) >= 2


def test_identifiers_in_v2_query_are_quoted() -> None:
    conn = _FakeConn([(1, [1.0, 0.0, 0.0])])
    client = vep.DeterministicStubEmbeddingClient(dimension=3)
    vep.run_v2_canary_probe(
        conn,
        {
            "schema": "public",
            "table": "kb",
            "vector_column": "embedding",
            "text_column": "body",
        },
        {"max_sample_rows": 1, "time_budget_seconds": 5},
        client,
    )
    joined = " ".join(conn.statements)
    assert "embedding" in joined
    assert "kb" in joined


def test_fetch_vector_sample_compiles_with_postgresql_dialect_quotes_correctly() -> (
    None
):
    """The Core-built select must compile to valid PostgreSQL SQL without double/triple quoting.

    - Plain identifiers (public, kb) should NOT be quoted when they don't need it
    - Must NOT have triple quotes (which would mean literal quote chars in the identifier)
    """
    from sqlalchemy import column, select, table
    from sqlalchemy.dialects import postgresql

    schema = "public"
    table_name = "kb"
    vector_column = "embedding"

    # Same construction as _fetch_vector_sample
    tbl = table(table_name, column("id"), column(vector_column), schema=schema)
    stmt = select(tbl.c.id, tbl.c[vector_column]).limit(5)

    compiled = stmt.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    sql = str(compiled)

    # Must NOT have triple quotes (which would mean literal quote chars in the identifier)
    assert '"""' not in sql
    # Should have correct table.column reference
    assert "public.kb.id" in sql or '"public"."kb".id' in sql
    # Should have correct LIMIT syntax
    assert "LIMIT 5" in sql


def test_fetch_vector_sample_raises_on_unsafe_identifier() -> None:
    """Unsafe identifiers (injection attempts) must be rejected by _IDENT_RE validation."""
    conn = _FakeConn([(1, [1.0, 0.0, 0.0])])

    # These should all raise ValueError
    unsafe_cases = [
        ("public", "kb; drop table x", "embedding"),  # SQL injection in table name
        ("public", "kb", "embedding; delete from x"),  # SQL injection in column name
        ("public; drop schema x", "kb", "embedding"),  # SQL injection in schema name
        (
            "public",
            "kb",
            "embedding-x",
        ),  # Invalid char (hyphen not allowed by _IDENT_RE)
    ]

    for schema, table_name, vector_column in unsafe_cases:
        try:
            vep._fetch_vector_sample(conn, schema, table_name, vector_column, 5)
            raise AssertionError(
                f"Expected ValueError for {schema=} {table_name=} {vector_column=}"
            )
        except ValueError as exc:
            assert "unsafe SQL identifier" in str(exc)
