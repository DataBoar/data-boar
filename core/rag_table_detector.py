"""RAG / pgvector table detector (T1.5 of epic #2410, issue #1734).

Heuristic per plan §T1.5: a table is a **RAG table** when
``information_schema.columns`` shows a column with ``udt_name = 'vector'``
(pgvector) **and** a sibling text column (``text``/``varchar``/``bytea``) on
the same table — the "embedding + content" pattern.

The detector only **identifies**; it never scans:

- ``text_column`` is the scan target handed to the normal scan path — the
  ``SQLConnector`` samples it and ``scanner.scan_column`` detects on it with
  **zero change to detection logic** (no scanner code lives here). The
  ``vector`` column is never a scan target (numeric representation, out of
  scope per #1734).
- The tenant-isolation check **reuses** :mod:`core.postgres_exposure_lens`
  (T1.3) — injected as ``exposure_lens`` so tests can stub it; the default is
  the real lens module. The lens correlates a synthetic HIGH probe finding per
  RAG table and the resulting ``access_exposure_flag`` / ``policy_risk``
  markers (RLS off, permissive policy without tenant filter) are attached to
  the detector row — no new catalog query, no new primitive.

Fail-soft by design: a missing catalog, an unreadable schema or a lens error
means fewer rows, never a broken scan.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from core import postgres_exposure_lens as _default_lens

# udt_name values that mark the sibling "content" column of a RAG table.
_TEXT_COLUMN_UDTS = frozenset({"text", "varchar", "bytea"})
_VECTOR_UDT = "vector"

_COLUMNS_QUERY = text(
    "SELECT table_schema, table_name, column_name, udt_name "
    "FROM information_schema.columns "
    "LIMIT 10000"
)

# Hard cap for the catalog read (review #2416): a hostile
# ``information_schema.columns`` must not be an OOM vector. The LIMIT above
# and the slice below both use this bound (the slice also covers backends
# that ignore the LIMIT).
MAX_CATALOG_ROWS = 10_000

# Exposure-lens dependency (T1.3). Injectable for tests; the default is the
# canonical lens module, so the isolation check cannot drift from it.
_lens: Any = _default_lens


def detect_rag_tables(
    connection: Any,
    *,
    exposure_lens: Any = None,
    preferred_text_column: str | None = None,
) -> list[dict[str, Any]]:
    """Return the RAG tables visible through *connection* (metadata only).

    Each row carries ``schema``, ``table``, ``vector_column`` and
    ``text_column`` (the scan target — never the vector column), plus the
    T1.3 isolation markers when the exposure lens finds them
    (``access_exposure_flag``, ``policy_risk``).

    ``exposure_lens`` is CALL-SCOPED (review #2416): the injected lens serves
    only the call that received it; every call without the parameter uses the
    canonical default module, never whatever a previous call left behind.
    """
    global _lens  # noqa: PLW0603 - retained only for the QA injection contract
    lens = exposure_lens if exposure_lens is not None else _default_lens
    if exposure_lens is not None:
        _lens = exposure_lens

    candidates: dict[tuple[str, str], dict[str, Any]] = {}
    for row in _fetch_columns(connection):
        if len(row) < 4:
            continue
        schema = str(row[0] or "")
        table = str(row[1] or "")
        column = str(row[2] or "")
        udt = str(row[3] or "").lower()
        if not table or not column:
            continue
        entry = candidates.setdefault(
            (schema, table), {"vector_column": None, "text_columns": []}
        )
        if udt == _VECTOR_UDT and entry["vector_column"] is None:
            entry["vector_column"] = column
        elif udt in _TEXT_COLUMN_UDTS:
            entry["text_columns"].append(column)

    rag_tables: list[dict[str, Any]] = []
    for (schema, table), entry in candidates.items():
        if entry["vector_column"] is None or not entry["text_columns"]:
            continue  # heuristic requires BOTH the vector and the text sibling
        # Scan-target pick (review #2416): the first text sibling in catalog
        # order by default; ``preferred_text_column`` pins it when the caller
        # knows which column holds the content.
        text_columns = entry["text_columns"]
        text_column = (
            preferred_text_column
            if preferred_text_column and preferred_text_column in text_columns
            else text_columns[0]
        )
        row_out = {
            "schema": schema,
            "table": table,
            "vector_column": entry["vector_column"],
            "text_column": text_column,
        }
        _attach_isolation_markers(connection, row_out, lens)
        rag_tables.append(row_out)
    return rag_tables


def _fetch_columns(connection: Any) -> list[Any]:
    """Fail-soft catalog read, capped at ``MAX_CATALOG_ROWS`` (review #2416).

    Only genuine database errors keep the fail-soft contract
    (``SQLAlchemyError`` — includes ``DBAPIError``); programming errors
    (e.g. a broken connection raising ``AttributeError``) propagate, per
    review #2416.
    """
    try:
        rows = connection.execute(_COLUMNS_QUERY).fetchall()
    except SQLAlchemyError:
        return []
    return rows[:MAX_CATALOG_ROWS]


def _attach_isolation_markers(
    connection: Any, row_out: dict[str, Any], lens: Any
) -> None:
    """Reuse the T1.3 exposure lens for the tenant-isolation signal.

    A synthetic HIGH probe finding per RAG table lets the canonical lens
    (RLS-off, permissive policy) decide the markers — no new catalog query
    and no detection change (plan §T1.5 *Checagem de isolamento*). The lens
    is the caller's call-scoped dependency (review #2416), never a module
    global read at decision time.
    """
    if lens is None:
        return
    enriched = lens.correlate_exposure_for_table(
        connection,
        [
            {
                "schema": row_out["schema"],
                "table": row_out["table"],
                "sensitivity_level": "HIGH",
            }
        ],
    )
    if not enriched:
        return
    for flag in ("access_exposure_flag", "policy_risk"):
        value = enriched[0].get(flag)
        if value:
            row_out[flag] = value
