"""Black-box acceptance for PostgreSQL posture (T1.6 AT1.6-1..7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from core.licensing.guard import reset_license_guard_for_tests
from report.generator import _SHEET_POSTGRES_POSTURE
from tests.fixtures.postgres_posture_audit_boundary import (
    _VALID_CPF,
    col_index,
    conn_factory_at1_6_2,
    run_pg_audit,
    script_at1_6_1,
    script_at1_6_3,
    script_at1_6_7,
    sheet_rows,
)

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

_COL_EMAIL = "user@example.com"


def _discover_clientes() -> list[dict[str, Any]]:
    return [
        {
            "schema": "public",
            "table": "clientes",
            "columns": [{"name": "cpf", "type": "text", "udt_name": "text"}],
        }
    ]


def _discover_permissive_and_tenant() -> list[dict[str, Any]]:
    return [
        {
            "schema": "public",
            "table": "permissive_tbl",
            "columns": [{"name": "email", "type": "text", "udt_name": "text"}],
        },
        {
            "schema": "public",
            "table": "tenant_tbl",
            "columns": [{"name": "email", "type": "text", "udt_name": "text"}],
        },
    ]


def _discover_chunks() -> list[dict[str, Any]]:
    return [
        {
            "schema": "public",
            "table": "chunks",
            "columns": [
                {"name": "embedding", "type": "vector", "udt_name": "vector"},
                {"name": "body", "type": "text", "udt_name": "text"},
            ],
        }
    ]


def test_at1_6_1_public_readable_on_clientes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xlsx = run_pg_audit(
        tmp_path,
        monkeypatch,
        script_at1_6_1(),
        _discover_clientes(),
        sample=_VALID_CPF,
    )
    header, rows = sheet_rows(xlsx)
    assert header
    ki = col_index(header, "Kind")
    oi = col_index(header, "Object")
    ai = col_index(header, "Access exposure")
    hi = col_index(header, "High findings")
    match = [
        r
        for r in rows
        if r[ki] == "table" and r[oi] == "clientes" and r[ai] == "public_readable"
    ]
    assert match
    assert int(match[0][hi] or 0) >= 1


def test_at1_6_2_permissive_policy_and_tenant_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xlsx = run_pg_audit(
        tmp_path,
        monkeypatch,
        {},
        _discover_permissive_and_tenant(),
        sample=_COL_EMAIL,
        conn_factory=conn_factory_at1_6_2,
    )
    header, rows = sheet_rows(xlsx)
    ki = col_index(header, "Kind")
    oi = col_index(header, "Object")
    pi = col_index(header, "Policy risk")
    permissive = [
        r
        for r in rows
        if r[ki] == "table"
        and r[oi] == "permissive_tbl"
        and r[pi] == "permissive_no_tenant"
    ]
    assert permissive
    tenant = [r for r in rows if r[ki] == "table" and r[oi] == "tenant_tbl"]
    assert tenant
    assert not tenant[0][pi]


def test_at1_6_3_rag_row_in_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xlsx = run_pg_audit(
        tmp_path, monkeypatch, script_at1_6_3(), _discover_chunks(), sample="chunk text"
    )
    header, rows = sheet_rows(xlsx)
    ki = col_index(header, "Kind")
    oi = col_index(header, "Object")
    vi = col_index(header, "Vector column")
    ti = col_index(header, "Text column")
    rag = [r for r in rows if r[ki] == "rag_table" and r[oi] == "chunks"]
    assert rag
    assert rag[0][vi] and rag[0][ti]


def test_at1_6_4_no_storage_rows_when_schema_absent_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xlsx = run_pg_audit(
        tmp_path, monkeypatch, script_at1_6_1(), _discover_clientes(), sample=_VALID_CPF
    )
    header, rows = sheet_rows(xlsx)
    ki = col_index(header, "Kind")
    oi = col_index(header, "Object")
    assert not [r for r in rows if r[ki] == "storage_bucket"]
    assert not [r for r in rows if r[ki] == "lens" and r[oi] == "storage"]
    ai = col_index(header, "Access exposure")
    assert any(r[ai] == "public_readable" for r in rows if r[ki] == "table")


def test_at1_6_5_sqlite_has_no_posture_sheet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    db_file = tmp_path / "x.db"
    con = sqlite3.connect(str(db_file))
    con.execute("CREATE TABLE t (a TEXT)")
    con.commit()
    con.close()
    discover = [
        {"schema": "main", "table": "t", "columns": [{"name": "a", "type": "TEXT"}]}
    ]

    def fake_sqlite_connect(self) -> None:
        from sqlalchemy import create_engine

        self.engine = create_engine(f"sqlite:///{db_file}")

    monkeypatch.setattr(
        "connectors.sql_connector.SQLConnector.connect", fake_sqlite_connect
    )
    xlsx = run_pg_audit(
        tmp_path,
        monkeypatch,
        {},
        discover,
        driver="sqlite",
        target_name="sqlite-acc",
    )
    wb = load_workbook(xlsx, read_only=True)
    try:
        assert _SHEET_POSTGRES_POSTURE not in wb.sheetnames
    finally:
        wb.close()


def test_at1_6_6_tier_pro_hides_posture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_license_guard_for_tests()
    xlsx_pro = run_pg_audit(
        tmp_path / "pro",
        monkeypatch,
        script_at1_6_1(),
        _discover_clientes(),
        licensing={"mode": "open", "effective_tier": "pro"},
    )
    header_pro, rows_pro = sheet_rows(xlsx_pro)
    assert not header_pro and not rows_pro
    xlsx_ent = run_pg_audit(
        tmp_path / "ent",
        monkeypatch,
        script_at1_6_1(),
        _discover_clientes(),
        licensing={"mode": "open", "effective_tier": "enterprise"},
    )
    header_ent, rows_ent = sheet_rows(xlsx_ent)
    assert header_ent and rows_ent


def test_at1_6_7_storage_bucket_public(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xlsx = run_pg_audit(
        tmp_path,
        monkeypatch,
        script_at1_6_7(),
        _discover_clientes(),
        sample=_VALID_CPF,
    )
    header, rows = sheet_rows(xlsx)
    ki = col_index(header, "Kind")
    pi = col_index(header, "Bucket public")
    buckets = [r for r in rows if r[ki] == "storage_bucket"]
    assert buckets
    assert buckets[0][pi] == "yes"
