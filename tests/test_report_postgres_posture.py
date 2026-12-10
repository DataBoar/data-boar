"""Report sheet for postgres posture (T1.6 DT1.6-23..26)."""

from __future__ import annotations

import json
from io import BytesIO
from typing import Any, cast

import pandas as pd
from openpyxl import load_workbook

from report.generator import (
    _POSTURE_COLUMNS,
    _POSTURE_NOTE,
    _SHEET_POSTGRES_POSTURE,
    _postgres_posture_rows,
    _split_inventory_details,
    _write_postgres_posture_sheet,
)


def _sample_payload(**overrides: object) -> dict:
    base = {
        "executive": {"posture": "postgresql", "tables_flagged": 1},
        "technical": {"posture_version": 1},
        "postgres_posture": {
            "version": 1,
            "partial_resume": False,
            "supabase_storage_schema": False,
            "exposure": {
                "status": "ran",
                "error": None,
                "truncated": False,
                "tables": [
                    {
                        "schema": "public",
                        "table": "customers",
                        "high_findings": 1,
                        "access_exposure_flag": "public_readable",
                        "policy_risk": None,
                        "security_definer_exposed": False,
                    }
                ],
            },
            "rag": {
                "status": "ran",
                "error": None,
                "truncated": False,
                "tables": [
                    {
                        "schema": "public",
                        "table": "docs",
                        "vector_column": "embedding",
                        "text_column": "content",
                        "access_exposure_flag": "public_readable",
                        "policy_risk": None,
                        "derived_from_pii": True,
                        "v2_score": 0.42,
                        "v2_rows_sampled": 3,
                        "v2_nearest_row_ids": ["7", "8"],
                    }
                ],
            },
            "storage": {
                "status": "ran",
                "error": None,
                "truncated": False,
                "buckets": [
                    {
                        "bucket_id": "b1",
                        "name": "pub",
                        "public": True,
                        "object_count": 2,
                        "total_bytes": 40,
                    }
                ],
            },
        },
    }
    if overrides:
        pp = overrides.get("postgres_posture")
        if isinstance(pp, dict):
            base["postgres_posture"].update(pp)
    return base


def test_dt1_6_23_posture_rows_filter_and_order():
    inv = [
        {
            "target_name": "pg-a",
            "raw_details": json.dumps(_sample_payload()),
        },
        {
            "target_name": "cov",
            "raw_details": json.dumps({"executive": {"coverage": "x"}}),
        },
        {"target_name": "bad", "raw_details": "not-json"},
    ]
    rows = _postgres_posture_rows(inv)
    assert rows
    assert all(set(r.keys()) == set(_POSTURE_COLUMNS) for r in rows)
    kinds = [r["Kind"] for r in rows if r["Target"] == "pg-a"]
    assert (
        kinds.index("table") < kinds.index("rag_table") < kinds.index("storage_bucket")
    )
    rag_row = next(r for r in rows if r["Kind"] == "rag_table")
    assert rag_row["Derived from PII"] == "yes"
    assert rag_row["V2 score"] == 0.42
    assert rag_row["V2 nearest row ids"] == "7,8"


def test_dt1_6_24_lens_rows_unavailable_truncated_resume():
    payload = _sample_payload()
    block = payload["postgres_posture"]
    block["exposure"]["status"] = "unavailable"
    block["exposure"]["error"] = "ProgrammingError"
    block["rag"]["truncated"] = True
    block["partial_resume"] = True
    inv = [{"target_name": "pg-b", "raw_details": json.dumps(payload)}]
    rows = _postgres_posture_rows(inv)
    lens_rows = [r for r in rows if r["Kind"] == "lens"]
    assert len(lens_rows) >= 3
    assert any(
        r["Object"] == "exposure" and r["Status"] == "unavailable" for r in lens_rows
    )
    assert any("truncated at 500" in str(r.get("Note")) for r in lens_rows)
    assert any("resumed run" in str(r.get("Note")) for r in lens_rows)


def test_dt1_6_25_sheet_and_note():
    buf = BytesIO()
    rows = _postgres_posture_rows(
        [{"target_name": "pg", "raw_details": json.dumps(_sample_payload())}]
    )
    with pd.ExcelWriter(cast(Any, buf), engine="openpyxl") as writer:
        _write_postgres_posture_sheet(writer, [])
        assert _SHEET_POSTGRES_POSTURE not in writer.sheets
        _write_postgres_posture_sheet(writer, rows)
        assert _SHEET_POSTGRES_POSTURE in writer.sheets
    wb = load_workbook(buf)
    ws = wb[_SHEET_POSTGRES_POSTURE]
    note_cell = ws.cell(row=1, column=len(_POSTURE_COLUMNS) + 2).value
    assert note_cell == _POSTURE_NOTE


def test_dt1_6_26_inventory_executive_flat():
    payload = _sample_payload()
    exec_txt, _ = _split_inventory_details(json.dumps(payload))
    assert "[" not in exec_txt
    assert "{" not in exec_txt
    assert "postgresql" in exec_txt.lower() or "tables" in exec_txt.lower()
