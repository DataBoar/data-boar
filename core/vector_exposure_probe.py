"""Opt-in vector exposure probe: V1 provenance + V2 canary NN (issue #2488).

Read-only on the database; bounded sample and time budget. Outputs counts, row
identifiers and similarity scores only — never PII values. A low similarity
score does **not** mean the embedding column is free of sensitive data.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from typing import Any, Protocol

from sqlalchemy import column, select, table, text

EVIDENCE_DISCLAIMER = (
    "Evidence only — similarity scores and row identifiers do not prove absence "
    "of sensitive data in embeddings; a clean probe is not a clean bill of health."
)

# Synthetic canary probes (example.com / reserved patterns only).
_CANARY_PROBES = (
    "contact@example.com",
    "555-010-0199",
    "123 Example Street, Anytown",
    "000.000.000-00",
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_PII_LEVELS = frozenset({"HIGH", "MEDIUM"})


class EmbeddingClient(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class DeterministicStubEmbeddingClient:
    """Test/demo stub: deterministic unit vectors from text (no network)."""

    def __init__(self, *, dimension: int = 8) -> None:
        self._dim = max(1, dimension)

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for raw in texts:
            digest = hashlib.sha256(raw.encode("utf-8")).digest()
            vec = [((digest[i % len(digest)] / 255.0) - 0.5) for i in range(self._dim)]
            norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            out.append([x / norm for x in vec])
        return out


def collect_pii_text_column_keys(
    findings: list[dict[str, Any]],
) -> set[tuple[str, str, str]]:
    """Keys (schema, table, column) that have MEDIUM/HIGH database findings."""
    keys: set[tuple[str, str, str]] = set()
    for row in findings:
        level = str(row.get("sensitivity_level") or "").upper()
        if level not in _PII_LEVELS:
            continue
        schema = str(row.get("schema_name") or "").strip()
        table = str(row.get("table_name") or "").strip()
        column = str(row.get("column_name") or "").strip()
        if not table or not column:
            continue
        keys.add((schema, table, column))
        if not schema:
            keys.add(("", table, column))
    return keys


def filter_database_findings_for_target(
    findings: list[dict[str, Any]],
    target_name: str | None,
) -> list[dict[str, Any]]:
    if not target_name:
        return list(findings)
    want = target_name.strip()
    if not want:
        return list(findings)
    return [
        row for row in findings if str(row.get("target_name") or "").strip() == want
    ]


def embedding_client_for_settings(
    settings: dict[str, Any],
) -> EmbeddingClient | None:
    """Resolve client: ``stub://`` for tests/demo; HTTPS endpoints are operator-side."""
    url = str(settings.get("embedding_url") or "").strip()
    if not url:
        return None
    if url.startswith("stub://"):
        dim = 8
        tail = url[len("stub://") :]
        head = tail.split(":")[0] if tail else ""
        if head.isdigit():
            dim = int(head)
        return DeterministicStubEmbeddingClient(dimension=dim)
    return None


def enrich_rag_tables_for_posture(
    rag_tables: list[dict[str, Any]],
    *,
    vector_probe: dict[str, Any] | None,
    database_findings: list[dict[str, Any]] | None,
    connection: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Apply V1 (+ optional V2) to RAG detector rows during postgres posture."""
    settings = vector_probe or {}
    if not settings.get("enabled"):
        return list(rag_tables), None
    pii_keys = collect_pii_text_column_keys(database_findings or [])
    tables = apply_v1_provenance(rag_tables, pii_keys)
    client = embedding_client_for_settings(settings)
    if client is not None and connection is not None:
        enriched: list[dict[str, Any]] = []
        for row in tables:
            block = dict(row)
            v2 = run_v2_canary_probe(connection, row, settings, client)
            block["v2_score"] = v2.get("max_similarity")
            block["v2_rows_sampled"] = v2.get("sample_rows", 0)
            block["v2_nearest_row_ids"] = list(v2.get("nearest_row_ids") or [])
            block["vector_probe_v2_status"] = v2.get("status")
            enriched.append(block)
        tables = enriched
    url = str(settings.get("embedding_url") or "").strip()
    meta = {
        "enabled": True,
        "disclaimer": EVIDENCE_DISCLAIMER,
        "v2_configured": bool(url),
        "v2_embedder": "stub" if url.startswith("stub://") else None,
    }
    return tables, meta


def apply_v1_provenance(
    rag_tables: list[dict[str, Any]],
    pii_keys: set[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    """Annotate each RAG row with ``derived_from_pii`` when the text column matched."""
    out: list[dict[str, Any]] = []
    for row in rag_tables:
        merged = dict(row)
        schema = str(row.get("schema") or "").strip()
        table = str(row.get("table") or "").strip()
        text_col = str(row.get("text_column") or "").strip()
        derived = (schema, table, text_col) in pii_keys or (
            "",
            table,
            text_col,
        ) in pii_keys
        merged["derived_from_pii"] = derived
        out.append(merged)
    return out


def build_vector_probe_report(
    config: dict[str, Any],
    *,
    rag_tables: list[dict[str, Any]],
    database_findings: list[dict[str, Any]],
    connection: Any | None,
    embedding_client: EmbeddingClient | None,
) -> dict[str, Any]:
    """Build the probe report dict (inventory / demo / optional scan hook)."""
    settings = config.get("vector_probe") or {}
    if not settings.get("enabled"):
        return {
            "enabled": False,
            "disclaimer": EVIDENCE_DISCLAIMER,
            "tables": [],
        }
    client = embedding_client or embedding_client_for_settings(settings)
    tables, _meta = enrich_rag_tables_for_posture(
        rag_tables,
        vector_probe=settings,
        database_findings=database_findings,
        connection=connection if client is not None else None,
    )
    if client is not None and connection is not None:
        for row in tables:
            if "vector_probe_v2_status" in row:
                row["v2"] = {
                    "max_similarity": row.get("v2_score"),
                    "sample_rows": row.get("v2_rows_sampled"),
                    "nearest_row_ids": row.get("v2_nearest_row_ids"),
                    "status": row.get("vector_probe_v2_status"),
                }
    return {
        "enabled": True,
        "disclaimer": EVIDENCE_DISCLAIMER,
        "tables": tables,
    }


def run_v2_canary_probe(
    connection: Any,
    rag_row: dict[str, Any],
    settings: dict[str, Any],
    client: EmbeddingClient,
) -> dict[str, Any]:
    """Nearest-neighbour evidence against PII-shaped canaries (read-only sample)."""
    try:
        max_rows = int(settings.get("max_sample_rows", 200))
    except (TypeError, ValueError):
        max_rows = 200
    max_rows = max(1, min(10_000, max_rows))
    try:
        budget_s = float(settings.get("time_budget_seconds", 30))
    except (TypeError, ValueError):
        budget_s = 30.0
    budget_s = max(1.0, min(600.0, budget_s))
    deadline = time.monotonic() + budget_s

    schema = str(rag_row.get("schema") or "public").strip() or "public"
    table = str(rag_row.get("table") or "").strip()
    vector_col = str(rag_row.get("vector_column") or "").strip()
    if not table or not vector_col:
        return {"status": "skipped", "reason": "incomplete_rag_row"}

    try:
        canary_vecs = client.embed(list(_CANARY_PROBES))
        timeout_ms = max(1, int(budget_s * 1000))
        rows = _fetch_vector_sample(
            connection,
            schema,
            table,
            vector_col,
            max_rows,
            statement_timeout_ms=timeout_ms,
        )
    except Exception as exc:
        return {"status": "unavailable", "error": type(exc).__name__}

    best_score = -1.0
    best_ids: list[str] = []
    for sample_index, (row_id, raw_vec) in enumerate(rows, start=1):
        if time.monotonic() > deadline:
            break
        vec = _parse_vector(raw_vec)
        if vec is None:
            continue
        public_id = _public_row_id(row_id, sample_index=sample_index)
        for cvec in canary_vecs:
            if len(cvec) != len(vec):
                continue
            score = _cosine_similarity(cvec, vec)
            if score > best_score:
                best_score = score
                best_ids = [public_id]
            elif score == best_score and public_id not in best_ids:
                best_ids.append(public_id)

    return {
        "status": "ran",
        "max_similarity": round(best_score, 6) if best_score >= 0 else None,
        "nearest_row_ids": best_ids[:20],
        "canary_count": len(_CANARY_PROBES),
        "sample_rows": len(rows),
        "disclaimer": EVIDENCE_DISCLAIMER,
    }


def _safe_ident(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValueError(f"unsafe SQL identifier: {name!r}")
    return f'"{name}"'


def _public_row_id(raw_id: Any, *, sample_index: int) -> str:
    """Reportable row id: native int or UUID only; else 1-based sample ordinal."""
    if isinstance(raw_id, bool):
        return str(sample_index)
    if isinstance(raw_id, int):
        return str(raw_id)
    text_id = str(raw_id).strip()
    if _UUID_RE.fullmatch(text_id):
        return text_id
    return str(sample_index)


def _statement_timeout_ms(settings: dict[str, Any]) -> int | None:
    try:
        budget_s = float(settings.get("time_budget_seconds", 30))
    except (TypeError, ValueError):
        budget_s = 30.0
    budget_s = max(1.0, min(600.0, budget_s))
    return max(1, int(budget_s * 1000))


def _apply_local_statement_timeout(connection: Any, timeout_ms: int | None) -> None:
    if not timeout_ms or timeout_ms <= 0:
        return
    connection.execute(
        text("SET LOCAL statement_timeout = :mt").bindparams(mt=int(timeout_ms))
    )


def _fetch_vector_sample(
    connection: Any,
    schema: str,
    table_name: str,
    vector_column: str,
    limit: int,
    *,
    statement_timeout_ms: int | None = None,
) -> list[tuple[Any, Any]]:
    _apply_local_statement_timeout(connection, statement_timeout_ms)
    # Validate identifiers (same rule as _safe_ident), but pass RAW names to
    # SQLAlchemy Core table()/column(); let the dialect handle quoting.
    for ident in (schema, table_name, vector_column):
        if not _IDENT_RE.match(ident):
            raise ValueError(f"unsafe SQL identifier: {ident!r}")
    tbl = table(table_name, column("id"), column(vector_column), schema=schema)
    stmt = select(tbl.c.id, tbl.c[vector_column]).limit(int(limit))
    result = connection.execute(stmt)
    fetch = getattr(result, "fetchall", None)
    if fetch is None:
        return []
    return list(fetch())


def _parse_vector(raw: Any) -> list[float] | None:
    if isinstance(raw, (list, tuple)):
        try:
            return [float(x) for x in raw]
        except (TypeError, ValueError):
            return None
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1]
        if not s:
            return None
        try:
            return [float(p.strip()) for p in s.split(",") if p.strip()]
        except ValueError:
            return None
    return None


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return -1.0
    return dot / (na * nb)
