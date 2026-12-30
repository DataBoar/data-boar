"""PostgreSQL catalog posture (T1.6, epic #2410): exposure, RAG, Supabase Storage."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from core import postgres_exposure_lens, postgres_storage_inventory, rag_table_detector
from core.licensing.guard import get_license_guard

logger = logging.getLogger(__name__)

POSTURE_SCHEMA_VERSION = 1
POSTURE_FEATURE = "postgres_exposure_lens"
MAX_POSTURE_TABLES = 500
MAX_POSTURE_ROWS = 500
INVENTORY_PRODUCT = "postgresql_posture"
INVENTORY_PROTOCOL = "postgres_posture_v1"

_EXPOSURE_PREFLIGHT = text("SELECT relrowsecurity FROM pg_catalog.pg_class LIMIT 1")
_RAG_PREFLIGHT = text("SELECT 1 FROM information_schema.columns LIMIT 1")
_STORAGE_REGCLASS = text("SELECT to_regclass('storage.buckets') IS NOT NULL")
_STORAGE_COUNT = text("SELECT count(*) FROM storage.buckets")


def postgres_posture_allowed(config: dict[str, Any]) -> bool:
    try:
        return bool(get_license_guard(config).is_allowed(POSTURE_FEATURE))
    except Exception:
        return False


def collect_postgres_posture(
    engine: Engine,
    high_tables: Mapping[tuple[str, str], int],
    *,
    partial_resume: bool,
    inter_query_delay_s: float = 0.0,
    vector_probe: dict[str, Any] | None = None,
    database_findings: list[dict[str, Any]] | None = None,
    target_name: str | None = None,
) -> dict[str, Any]:
    """Build JSON-serializable posture payload; never raises on database errors."""
    exposure = _empty_lens_block("tables")
    rag = _empty_lens_block("tables")
    storage = _empty_lens_block("buckets")
    supabase_storage_schema = False

    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            exposure = _run_exposure(conn, high_tables, inter_query_delay_s)
            rag = _run_rag(
                conn,
                inter_query_delay_s,
                vector_probe=vector_probe,
                database_findings=database_findings,
                target_name=target_name,
            )
            storage, supabase_storage_schema = _run_storage(conn, inter_query_delay_s)
    except Exception as exc:
        err = type(exc).__name__
        exposure = _unavailable_lens_block("tables", err)
        rag = _unavailable_lens_block("tables", err)
        storage = _unavailable_lens_block("buckets", err)

    tables_flagged = sum(
        1
        for row in exposure.get("tables", [])
        if row.get("access_exposure_flag")
        or row.get("policy_risk")
        or row.get("security_definer_exposed")
    )
    public_buckets = sum(
        1 for b in storage.get("buckets", []) if b.get("public") is True
    )
    executive = {
        "posture": "postgresql",
        "exposure_status": exposure.get("status"),
        "tables_checked": len(exposure.get("tables", [])),
        "tables_flagged": tables_flagged,
        "rag_status": rag.get("status"),
        "rag_tables": len(rag.get("tables", [])),
        "storage_status": storage.get("status"),
        "public_buckets": public_buckets,
        "partial_resume": partial_resume,
    }
    return {
        "executive": executive,
        "technical": {"posture_version": POSTURE_SCHEMA_VERSION},
        "postgres_posture": {
            "version": POSTURE_SCHEMA_VERSION,
            "partial_resume": partial_resume,
            "supabase_storage_schema": supabase_storage_schema,
            "exposure": exposure,
            "rag": rag,
            "storage": storage,
        },
    }


def _empty_lens_block(list_key: str) -> dict[str, Any]:
    return {"status": "not_applicable", "error": None, "truncated": False, list_key: []}


def _unavailable_lens_block(list_key: str, error: str) -> dict[str, Any]:
    return {"status": "unavailable", "error": error, "truncated": False, list_key: []}


def _maybe_sleep(delay_s: float) -> None:
    if delay_s > 0:
        time.sleep(delay_s)


def _run_exposure(
    conn: Any,
    high_tables: Mapping[tuple[str, str], int],
    delay_s: float,
) -> dict[str, Any]:
    if not high_tables:
        return _empty_lens_block("tables")
    try:
        _maybe_sleep(delay_s)
        conn.execute(_EXPOSURE_PREFLIGHT)
    except Exception as exc:
        return {
            "status": "unavailable",
            "error": type(exc).__name__,
            "truncated": False,
            "tables": [],
        }
    ordered = sorted(high_tables.items())
    truncated = len(ordered) > MAX_POSTURE_TABLES
    tables_out: list[dict[str, Any]] = []
    for (schema, table), high_count in ordered[:MAX_POSTURE_TABLES]:
        probe = [{"schema": schema, "table": table, "sensitivity_level": "HIGH"}]
        _maybe_sleep(delay_s)
        try:
            enriched = postgres_exposure_lens.correlate_exposure_for_table(conn, probe)
        except Exception as exc:
            logger.debug(
                "exposure_table_failed schema=%s table=%s err=%s",
                schema,
                table,
                type(exc).__name__,
            )
            enriched = probe
        row = enriched[0] if enriched else probe[0]
        tables_out.append(
            {
                "schema": schema,
                "table": table,
                "high_findings": high_count,
                "access_exposure_flag": row.get("access_exposure_flag"),
                "policy_risk": row.get("policy_risk"),
                "security_definer_exposed": bool(row.get("security_definer_exposed")),
            }
        )
    return {
        "status": "ran",
        "error": None,
        "truncated": truncated,
        "tables": tables_out,
    }


def _run_rag(
    conn: Any,
    delay_s: float,
    *,
    vector_probe: dict[str, Any] | None = None,
    database_findings: list[dict[str, Any]] | None = None,
    target_name: str | None = None,
) -> dict[str, Any]:
    try:
        _maybe_sleep(delay_s)
        conn.execute(_RAG_PREFLIGHT)
    except Exception as exc:
        return {
            "status": "unavailable",
            "error": type(exc).__name__,
            "truncated": False,
            "tables": [],
        }
    _maybe_sleep(delay_s)
    try:
        rows = rag_table_detector.detect_rag_tables(conn)
    except Exception as exc:
        return {
            "status": "unavailable",
            "error": type(exc).__name__,
            "truncated": False,
            "tables": [],
        }
    truncated = len(rows) > MAX_POSTURE_ROWS
    rows = rows[:MAX_POSTURE_ROWS]
    vector_probe_meta: dict[str, Any] | None = None
    if vector_probe and vector_probe.get("enabled"):
        from core.vector_exposure_probe import (
            enrich_rag_tables_for_posture,
            filter_database_findings_for_target,
        )

        scoped = filter_database_findings_for_target(
            database_findings or [], target_name
        )
        rows, vector_probe_meta = enrich_rag_tables_for_posture(
            rows,
            vector_probe=vector_probe,
            database_findings=scoped,
            connection=conn,
        )
    block: dict[str, Any] = {
        "status": "ran",
        "error": None,
        "truncated": truncated,
        "tables": rows,
    }
    if vector_probe_meta is not None:
        block["vector_probe"] = vector_probe_meta
    return block


def _run_storage(conn: Any, delay_s: float) -> tuple[dict[str, Any], bool]:
    _maybe_sleep(delay_s)
    try:
        reg = conn.execute(_STORAGE_REGCLASS).scalar()
    except Exception as exc:
        return (
            {
                "status": "unavailable",
                "error": type(exc).__name__,
                "truncated": False,
                "buckets": [],
            },
            False,
        )
    if not reg:
        return _empty_lens_block("buckets"), False
    _maybe_sleep(delay_s)
    try:
        raw = postgres_storage_inventory.collect_bucket_inventory(conn)
    except Exception as exc:
        return (
            {
                "status": "unavailable",
                "error": type(exc).__name__,
                "truncated": False,
                "buckets": [],
            },
            True,
        )
    buckets = [
        {
            "bucket_id": b.get("bucket_id"),
            "name": b.get("name"),
            "public": b.get("public"),
            "object_count": b.get("object_count"),
            "total_bytes": b.get("total_bytes"),
        }
        for b in raw[:MAX_POSTURE_ROWS]
    ]
    if not buckets:
        try:
            _maybe_sleep(delay_s)
            count = int(conn.execute(_STORAGE_COUNT).scalar() or 0)
        except Exception:
            count = 0
        if count > 0:
            return (
                {
                    "status": "unavailable",
                    "error": "inventory_empty_with_buckets",
                    "truncated": False,
                    "buckets": [],
                },
                True,
            )
    truncated = len(raw) > MAX_POSTURE_ROWS
    return (
        {
            "status": "ran",
            "error": None,
            "truncated": truncated,
            "buckets": buckets,
        },
        True,
    )
