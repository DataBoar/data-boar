"""E2E demo: generic_http payload_template includes RAG vector probe fields (#2487)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

import pytest

from core import vector_exposure_probe as vep
from core.database import LocalDBManager
from core.findings_push import push_findings_for_session
from core.licensing.guard import reset_license_guard_for_tests
from tests.governance_fixtures import RecordingServer, no_sleep, push_config

SESSION_DEMO = "demo-vector-push-e2e-0001"
TARGET = "pgvector-synthetic"
TOKEN = "tok-demo-vector-push-9f2c"

# Mirrors tests/fixtures/pgvector_synthetic/schema.sql (metadata only in push).
_KB_VECTORS = [
    (1, [0.95, 0.05, 0.0]),
    (2, [0.0, 0.95, 0.05]),
]

_VECTOR_DEMO_TEMPLATE = {
    "session": {"session": "session_id"},
    "finding": {
        "where": "location",
        "v1_from_pii": "derived_from_pii",
        "v2_similarity": "v2_score",
        "rows_sampled": "v2_rows_sampled",
    },
}

_PII_NEEDLES = (
    "contact@example.com",
    "555-010-0199",
    "Synthetic KB chunk",
    "Session memory line",
)


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _FakeConn:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        _ = stmt, params
        return _FakeResult(self._rows)


@pytest.fixture(autouse=True)
def _env_and_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    reset_license_guard_for_tests()
    monkeypatch.setenv("API_TEST_SIEM_TOKEN", TOKEN)
    yield
    reset_license_guard_for_tests()


def _postgres_posture_inventory_payload() -> dict[str, Any]:
    rag_tables = [
        {
            "schema": "public",
            "table": "kb",
            "vector_column": "embedding",
            "text_column": "body",
        }
    ]
    db_findings = [
        {
            "target_name": TARGET,
            "schema_name": "public",
            "table_name": "kb",
            "column_name": "body",
            "sensitivity_level": "HIGH",
            "pattern_detected": "EMAIL",
        }
    ]
    vp_cfg = {
        "vector_probe": {
            "enabled": True,
            "embedding_url": "stub://3",
            "max_sample_rows": 10,
            "time_budget_seconds": 5,
        }
    }
    report = vep.build_vector_probe_report(
        vp_cfg,
        rag_tables=rag_tables,
        database_findings=db_findings,
        connection=_FakeConn(_KB_VECTORS),
        embedding_client=None,
    )
    enriched = report["tables"][0]
    return {
        "executive": {"posture": "postgresql", "rag_status": "ok", "rag_tables": 1},
        "postgres_posture": {
            "version": 1,
            "rag": {
                "status": "ok",
                "tables": [enriched],
                "vector_probe": {
                    "enabled": True,
                    "disclaimer": report.get("disclaimer"),
                },
            },
        },
    }


def _seed_vector_push_session(db_path: str) -> None:
    mgr = LocalDBManager(db_path)
    try:
        mgr.create_session_record(SESSION_DEMO)
        mgr.set_current_session_id(SESSION_DEMO)
        mgr.save_data_source_inventory(
            target_name=TARGET,
            source_type="database",
            product="postgresql_posture",
            protocol_or_api_version="postgres_posture_v1",
            raw_details=json.dumps(
                _postgres_posture_inventory_payload(), ensure_ascii=False
            ),
        )
        mgr.save_finding(
            "database",
            target_name=TARGET,
            schema_name="public",
            table_name="kb",
            column_name="body",
            sensitivity_level="HIGH",
            pattern_detected="EMAIL",
            norm_tag="LGPD Art. 5(II)",
        )
        mgr.finish_session(SESSION_DEMO)
    finally:
        mgr.dispose()


def test_demo_vector_push_delivers_rag_probe_metadata_without_pii(
    tmp_path: Any,
) -> None:
    path = str(tmp_path / "vector_push_demo.db")
    _seed_vector_push_session(path)
    mgr = LocalDBManager(path)
    try:
        with RecordingServer() as srv:
            cfg = push_config(
                srv.url,
                findings_scope="all",
                payload_template=_VECTOR_DEMO_TEMPLATE,
            )
            res = push_findings_for_session(cfg, mgr, SESSION_DEMO, sleep=no_sleep())
            assert res.ok, res.detail
            assert len(srv.requests) == 1
            body = srv.json_bodies()[0]
    finally:
        mgr.dispose()

    assert body["session"] == SESSION_DEMO
    assert len(body["findings"]) == 1
    row = body["findings"][0]
    assert row["where"] == "public.kb.body"
    assert row["v1_from_pii"] is True
    assert isinstance(row["v2_similarity"], (int, float))
    assert row["rows_sampled"] == len(_KB_VECTORS)

    raw = json.dumps(body, ensure_ascii=False)
    for needle in _PII_NEEDLES:
        assert needle not in raw
    assert not re.search(r"@[\w.-]+\.(com|org)", raw)
