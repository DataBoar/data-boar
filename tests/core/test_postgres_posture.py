"""Unit tests for core.postgres_posture (T1.6 design cases DT1.6-1..13b)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import ProgrammingError

from core.licensing.guard import reset_license_guard_for_tests
from core.licensing.tier_features import FEATURE_TIER_MAP, Tier
from core.postgres_posture import (
    MAX_POSTURE_TABLES,
    collect_postgres_posture,
    postgres_posture_allowed,
)
from report.generator import _split_inventory_details
from tests.fixtures.postgres_posture_fakes import (
    FakeConn,
    FakeCursorResult,
    exposure_base_script,
    make_autocommit_engine,
)


def test_dt1_6_1_empty_high_tables_not_applicable():
    script = exposure_base_script()
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    assert payload["postgres_posture"]["exposure"]["status"] == "not_applicable"
    assert not any("select c.relname, c.relrowsecurity" in c for c in conn.calls)
    assert not any("pg_policies" in c for c in conn.calls)


def test_dt1_6_2_two_high_tables_exposure_markers():
    script = exposure_base_script()

    class _Conn(FakeConn):
        def execute(self, stmt: Any, params: dict | None = None) -> FakeCursorResult:
            sql = str(stmt).strip().lower()
            self.calls.append(sql)
            if "select c.relname, c.relrowsecurity" in sql:
                table = (params or {}).get("table", "")
                if table == "customers":
                    return FakeCursorResult([("customers", False)])
                if table == "profiles":
                    return FakeCursorResult([("profiles", True)])
            if "pg_policies" in sql:
                table = (params or {}).get("table", "")
                if table == "profiles":
                    return FakeCursorResult([("public", "profiles", "p_all", "true")])
            return super().execute(stmt, params)

    eng = make_autocommit_engine(_Conn(script))
    payload = collect_postgres_posture(
        eng,
        {("public", "customers"): 2, ("public", "profiles"): 1},
        partial_resume=False,
    )
    tables = payload["postgres_posture"]["exposure"]["tables"]
    assert [t["table"] for t in tables] == ["customers", "profiles"]
    assert tables[0]["high_findings"] == 2
    assert tables[1]["high_findings"] == 1
    assert tables[0]["access_exposure_flag"] == "public_readable"
    assert tables[0]["policy_risk"] is None
    assert tables[1]["policy_risk"] == "permissive_no_tenant"
    assert payload["executive"]["tables_flagged"] == 2


def test_dt1_6_3_same_table_name_two_schemas():
    script = exposure_base_script()

    class _Conn(FakeConn):
        def execute(self, stmt: Any, params: dict | None = None) -> FakeCursorResult:
            sql = str(stmt).strip().lower()
            self.calls.append(sql)
            if "select c.relname, c.relrowsecurity" in sql:
                schema = (params or {}).get("schema", "")
                if schema == "public":
                    return FakeCursorResult([("shared", False)])
                if schema == "app":
                    return FakeCursorResult([("shared", True)])
            if "pg_policies" in sql:
                schema = (params or {}).get("schema", "")
                if schema == "app":
                    return FakeCursorResult([("app", "shared", "p", "true")])
            return super().execute(stmt, params)

    eng = make_autocommit_engine(_Conn(script))
    payload = collect_postgres_posture(
        eng,
        {("public", "shared"): 1, ("app", "shared"): 1},
        partial_resume=False,
    )
    tables = payload["postgres_posture"]["exposure"]["tables"]
    assert len(tables) == 2
    assert {(t["schema"], t["table"]) for t in tables} == {
        ("public", "shared"),
        ("app", "shared"),
    }
    pub = next(t for t in tables if t["schema"] == "public")
    app = next(t for t in tables if t["schema"] == "app")
    assert pub.get("access_exposure_flag") == "public_readable"
    assert app.get("policy_risk") == "permissive_no_tenant"


def test_dt1_6_4_truncates_at_max_posture_tables():
    script = exposure_base_script()
    script["select c.relname, c.relrowsecurity from pg_class c join pg_namespace n"] = [
        ("t", False)
    ]
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    high = {("public", f"t{i:04d}"): 1 for i in range(501)}
    payload = collect_postgres_posture(eng, high, partial_resume=False)
    exposure = payload["postgres_posture"]["exposure"]
    assert len(exposure["tables"]) == MAX_POSTURE_TABLES
    assert exposure["truncated"] is True
    names = [t["table"] for t in exposure["tables"]]
    assert names == sorted(names)
    assert names[0] == "t0000"
    assert names[-1] == f"t{MAX_POSTURE_TABLES - 1:04d}"


def test_dt1_6_5_exposure_preflight_unavailable_rag_storage_ran():
    script = exposure_base_script()

    class _Conn(FakeConn):
        def execute(self, stmt: Any, params: dict | None = None) -> FakeCursorResult:
            sql = str(stmt).strip().lower()
            self.calls.append(sql)
            if sql.startswith("select relrowsecurity from pg_catalog.pg_class limit 1"):
                raise ProgrammingError(
                    "stmt",
                    {},
                    RuntimeError("preflight failed"),
                )
            return super().execute(stmt, params)

    eng = make_autocommit_engine(_Conn(script))
    payload = collect_postgres_posture(
        eng, {("public", "customers"): 1}, partial_resume=False
    )
    posture = payload["postgres_posture"]
    assert posture["exposure"]["status"] == "unavailable"
    assert posture["exposure"]["error"] == "ProgrammingError"
    assert posture["rag"]["status"] == "ran"
    assert posture["storage"]["status"] == "not_applicable"
    dumped = json.dumps(payload)
    assert "SECRET-CELL" not in dumped


def test_dt1_6_connect_failure_marks_exposure_rag_and_storage_unavailable():
    eng = MagicMock()
    eng.connect.side_effect = OSError("connection refused")
    payload = collect_postgres_posture(
        eng, {("public", "customers"): 2}, partial_resume=False
    )
    posture = payload["postgres_posture"]
    for lens in ("exposure", "rag", "storage"):
        block = posture[lens]
        assert block["status"] == "unavailable"
        assert block["error"] == "OSError"


def test_dt1_6_6_rag_table_detected():
    script = exposure_base_script()
    script[
        "select table_schema, table_name, column_name, udt_name from information_schema.columns"
    ] = [
        ("public", "docs", "embedding", "vector"),
        ("public", "docs", "content", "text"),
    ]
    script["select c.relname, c.relrowsecurity from pg_class c join pg_namespace n"] = [
        ("docs", False)
    ]
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    rag = payload["postgres_posture"]["rag"]
    assert rag["status"] == "ran"
    assert len(rag["tables"]) == 1
    row = rag["tables"][0]
    assert row["table"] == "docs"
    assert row["vector_column"] == "embedding"
    assert row["text_column"] == "content"
    assert payload["executive"]["rag_tables"] == 1


def test_dt1_6_7_storage_not_applicable_no_storage_queries():
    script = exposure_base_script()
    script["select to_regclass('storage.buckets') is not null"] = [(False,)]
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    storage = payload["postgres_posture"]["storage"]
    assert storage["status"] == "not_applicable"
    assert payload["postgres_posture"]["supabase_storage_schema"] is False
    assert not any("storage.buckets" in c and "count" in c for c in conn.calls)


def test_dt1_6_8_storage_buckets_keys(monkeypatch: pytest.MonkeyPatch):
    script = exposure_base_script()
    script["select to_regclass('storage.buckets') is not null"] = [(True,)]

    def fake_inventory(_conn: Any) -> list[dict[str, Any]]:
        return [
            {
                "bucket_id": "b1",
                "name": "avatars",
                "public": True,
                "object_count": 3,
                "total_bytes": 99,
                "allowed_mime_types": ["image/png"],
            }
        ]

    monkeypatch.setattr(
        "core.postgres_posture.postgres_storage_inventory.collect_bucket_inventory",
        fake_inventory,
    )
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    bucket = payload["postgres_posture"]["storage"]["buckets"][0]
    assert set(bucket.keys()) == {
        "bucket_id",
        "name",
        "public",
        "object_count",
        "total_bytes",
    }
    assert payload["executive"]["public_buckets"] == 1


def test_dt1_6_9_storage_inventory_empty_with_buckets(monkeypatch: pytest.MonkeyPatch):
    script = exposure_base_script()
    script["select to_regclass('storage.buckets') is not null"] = [(True,)]
    script["select count(*) from storage.buckets"] = [(3,)]
    monkeypatch.setattr(
        "core.postgres_posture.postgres_storage_inventory.collect_bucket_inventory",
        lambda _c: [],
    )
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    storage = payload["postgres_posture"]["storage"]
    assert storage["status"] == "unavailable"
    assert storage["error"] == "inventory_empty_with_buckets"


def test_vector_probe_wires_into_rag_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    script = exposure_base_script()
    # SQLAlchemy Core with table(schema=...) produces triple-quoted identifiers: """public"""."""kb""".id
    script['select """public"""."""kb""".id,'] = [(1, [1.0, 0.0, 0.0])]
    monkeypatch.setattr(
        "core.postgres_posture.rag_table_detector.detect_rag_tables",
        lambda _c: [
            {
                "schema": "public",
                "table": "kb",
                "vector_column": "embedding",
                "text_column": "body",
            }
        ],
    )
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    findings = [
        {
            "target_name": "pg-vp",
            "schema_name": "public",
            "table_name": "kb",
            "column_name": "body",
            "sensitivity_level": "HIGH",
        },
        {
            "target_name": "other",
            "schema_name": "public",
            "table_name": "kb",
            "column_name": "body",
            "sensitivity_level": "HIGH",
        },
    ]
    payload = collect_postgres_posture(
        eng,
        {},
        partial_resume=False,
        vector_probe={
            "enabled": True,
            "embedding_url": "stub://3",
            "max_sample_rows": 5,
            "time_budget_seconds": 5,
        },
        database_findings=findings,
        target_name="pg-vp",
    )
    rag = payload["postgres_posture"]["rag"]
    assert rag["tables"][0]["derived_from_pii"] is True
    assert rag["tables"][0].get("v2_score") is not None
    assert "vector_probe" in rag
    assert rag["vector_probe"]["enabled"] is True


def test_vector_probe_default_off_rag_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = exposure_base_script()
    monkeypatch.setattr(
        "core.postgres_posture.rag_table_detector.detect_rag_tables",
        lambda _c: [
            {
                "schema": "public",
                "table": "kb",
                "vector_column": "embedding",
                "text_column": "body",
            }
        ],
    )
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    row = payload["postgres_posture"]["rag"]["tables"][0]
    assert "derived_from_pii" not in row
    assert "vector_probe" not in payload["postgres_posture"]["rag"]


def test_dt1_6_10_rag_failure_isolated(monkeypatch: pytest.MonkeyPatch):
    script = exposure_base_script()
    monkeypatch.setattr(
        "core.postgres_posture.rag_table_detector.detect_rag_tables",
        lambda _c: (_ for _ in ()).throw(RuntimeError("rag down")),
    )
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    assert payload["postgres_posture"]["rag"]["status"] == "unavailable"
    assert payload["postgres_posture"]["rag"]["error"] == "RuntimeError"
    assert payload["postgres_posture"]["exposure"]["status"] == "not_applicable"
    assert payload["postgres_posture"]["storage"]["status"] == "not_applicable"


def test_dt1_6_11_connection_uses_autocommit():
    script = exposure_base_script()
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    collect_postgres_posture(eng, {}, partial_resume=False)
    eng.connect.assert_called_once()
    eng.connect.return_value.execution_options.assert_called_once()


def test_dt1_6_12_executive_json_and_split_inventory():
    script = exposure_base_script()
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    json.dumps(payload)
    executive = payload["executive"]
    assert set(executive.keys()) == {
        "posture",
        "exposure_status",
        "tables_checked",
        "tables_flagged",
        "rag_status",
        "rag_tables",
        "storage_status",
        "public_buckets",
        "partial_resume",
    }
    exec_txt, _tech = _split_inventory_details(json.dumps(payload))
    assert "[" not in exec_txt
    assert "{" not in exec_txt


def test_dt1_6_13_tier_and_allowed(monkeypatch: pytest.MonkeyPatch):
    reset_license_guard_for_tests()
    try:
        assert FEATURE_TIER_MAP["postgres_exposure_lens"] is Tier.ENTERPRISE
        assert postgres_posture_allowed({"licensing": {"mode": "open"}}) is True
        reset_license_guard_for_tests()
        assert (
            postgres_posture_allowed(
                {"licensing": {"mode": "open", "effective_tier": "enterprise"}}
            )
            is True
        )
        reset_license_guard_for_tests()
        assert (
            postgres_posture_allowed(
                {"licensing": {"mode": "open", "effective_tier": "pro"}}
            )
            is False
        )
        reset_license_guard_for_tests()
        assert (
            postgres_posture_allowed(
                {"licensing": {"mode": "open", "effective_tier": "community"}}
            )
            is False
        )

        class _BrokenGuard:
            def is_allowed(self, _feature: str) -> bool:
                raise RuntimeError("guard broken")

        monkeypatch.setattr(
            "core.postgres_posture.get_license_guard",
            lambda _cfg: _BrokenGuard(),
        )
        assert postgres_posture_allowed({}) is False
    finally:
        reset_license_guard_for_tests()


def test_dt1_6_13b_inter_query_delay(monkeypatch: pytest.MonkeyPatch):
    script = exposure_base_script()
    script["select c.relname, c.relrowsecurity from pg_class c join pg_namespace n"] = [
        ("t", False)
    ]
    sleeps: list[float] = []
    monkeypatch.setattr(
        "core.postgres_posture.time.sleep", lambda s: sleeps.append(float(s))
    )
    conn = FakeConn(script)
    eng = make_autocommit_engine(conn)
    collect_postgres_posture(
        eng,
        {("public", "a"): 1, ("public", "b"): 1},
        partial_resume=False,
        inter_query_delay_s=0.5,
    )
    assert sleeps
    assert all(s == 0.5 for s in sleeps)
    assert len(sleeps) >= 3

    conn2 = FakeConn(script)
    eng2 = make_autocommit_engine(conn2)
    sleeps.clear()
    collect_postgres_posture(
        eng2,
        {("public", "a"): 1},
        partial_resume=False,
        inter_query_delay_s=0.0,
    )
    assert not sleeps
