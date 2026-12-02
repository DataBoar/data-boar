"""PostgreSQL exposure lens (T1.3 of epic #2410, issue #1732).

Correlates **high-sensitivity** findings with PostgreSQL catalogs to produce a
priority-risk signal — enrichment only, never a contract change (plan §T1.3):
the finding dict gains optional markers and keeps every original key, and the
SQLite schema of the product is not touched.

Catalog reads reuse the credential scope of the read-only driver the
``SQLConnector`` already holds (caveat of #1083: no scope amplification) —
``pg_class``, ``pg_policies``, ``pg_proc`` and ``information_schema`` views are
all readable by that driver:

- (a) RLS disabled: ``pg_class.relrowsecurity = false`` on a table with a
  HIGH-sensitivity finding → ``access_exposure_flag = "public_readable"``.
- (b) Permissive policy: a ``pg_policies`` row whose ``qual`` is ``true`` (or
  absent — no tenant filter) on a table with a HIGH-sensitivity finding →
  ``policy_risk = "permissive_no_tenant"``.
- (c) SECURITY DEFINER exposure: a ``pg_proc`` row with ``prosecdef = true``,
  non-trivial ``proacl``, granted to a broad role (PUBLIC) →
  ``security_definer_exposed = True``. NOTE: the QA acceptance suite
  intentionally omits this case (a realistic ``pg_proc`` fixture is complex);
  the primitive ships per the plan §T1.3 anyway, exercised through the same
  catalog-query path.
- (d) Broad grant: an ``information_schema.table_privileges`` row with
  ``grantee = 'PUBLIC'`` (the #1083 primitive) → the same
  ``access_exposure_flag = "public_readable"`` — even when RLS is on.

PostgREST note (plan §T1.3): tables exposed automatically by Supabase derive
the signal from RLS-off plus the default GRANT above; no Management API call
is made here (separate credential scope, out of this lens).

Fail-soft by design: every catalog read is wrapped so a missing view or a
permission error only means "no marker" — the lens never breaks a scan.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

_RLS_QUERY = text(
    "SELECT c.relname, c.relrowsecurity "
    "FROM pg_class c JOIN pg_namespace n ON c.relnamespace = n.oid "
    "WHERE n.nspname = :schema AND c.relname = :table"
)
_POLICIES_QUERY = text(
    "SELECT schemaname, tablename, policyname, qual "
    "FROM pg_policies "
    "WHERE schemaname = :schema AND tablename = :table"
)
_SECURITY_DEFINER_QUERY = text(
    "SELECT p.oid, p.proname, p.prosecdef, p.proacl "
    "FROM pg_proc p "
    "JOIN pg_depend d ON d.objid = p.oid AND d.classid = 'pg_proc'::regclass "
    "JOIN pg_class c ON d.refobjid = c.oid AND d.refclassid = 'pg_class'::regclass "
    "JOIN pg_namespace n ON c.relnamespace = n.oid "
    "JOIN information_schema.role_routine_grants g ON g.routine_name = p.proname "
    "WHERE p.prosecdef = true AND p.proacl IS NOT NULL "
    "AND n.nspname = :schema AND c.relname = :table AND g.grantee = 'PUBLIC'"
)
_PUBLIC_GRANT_QUERY = text(
    "SELECT table_schema, table_name, grantee, privilege_type "
    "FROM information_schema.table_privileges "
    "WHERE table_schema = :schema AND table_name = :table AND grantee = 'PUBLIC'"
)


def correlate_exposure_for_table(
    connection: Any, findings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return enriched copies of *findings* with Postgres exposure markers.

    Only HIGH-sensitivity findings are correlated (plan §T1.3); every finding
    dict — flagged or not — comes back as a copy that preserves all original
    keys (enrichment, not replacement).
    """
    enriched_findings: list[dict[str, Any]] = []
    for finding in findings:
        enriched = dict(finding)
        schema = str(finding.get("schema") or "public").strip()
        table = str(finding.get("table") or "").strip()
        if table and _is_high_sensitivity(finding):
            _apply_catalog_markers(connection, enriched, schema, table)
        enriched_findings.append(enriched)
    return enriched_findings


def _is_high_sensitivity(finding: dict[str, Any]) -> bool:
    return str(finding.get("sensitivity_level") or "").strip().lower() == "high"


def _apply_catalog_markers(
    connection: Any, enriched: dict[str, Any], schema: str, table: str
) -> None:
    bind = {"schema": schema, "table": table}
    if _table_rls_disabled(connection, bind):
        enriched["access_exposure_flag"] = "public_readable"
    if _permissive_policy_risk(connection, bind) is not None:
        enriched["policy_risk"] = "permissive_no_tenant"
    if _security_definer_exposed(connection, bind):
        enriched["security_definer_exposed"] = True
    if _public_grant_exists(connection, bind):
        # The #1083 primitive: PUBLIC can read the table even with RLS on.
        enriched.setdefault("access_exposure_flag", "public_readable")


def _fetch_all(connection: Any, query: Any, params: dict[str, Any]) -> list[Any]:
    """Fail-soft catalog read: an error means "no marker", never a broken scan."""
    try:
        return connection.execute(query, params).fetchall()
    except Exception:  # noqa: BLE001 - catalog availability varies per variant
        return []


def _table_rls_disabled(connection: Any, bind: dict[str, str]) -> bool:
    rows = _fetch_all(connection, _RLS_QUERY, bind)
    return any(row[1] is False for row in rows)


# Fail-soft cap for policy qual normalization (review #2414): deeply nested
# parenthesis strings must not drive an unbounded loop. Past the cap the qual
# is UNKNOWN — no marker, and the scan keeps running.
_QUAL_NORMALIZATION_MAX_PASSES = 8


def _normalized_qual(qual: Any) -> str:
    value = str(qual).strip().lower() if qual is not None else ""
    for _ in range(_QUAL_NORMALIZATION_MAX_PASSES):
        if value.startswith("(") and value.endswith(")"):
            value = value[1:-1].strip()
        else:
            break
    return value


def _permissive_policy_risk(connection: Any, bind: dict[str, str]) -> str | None:
    rows = _fetch_all(connection, _POLICIES_QUERY, bind)
    for row in rows:
        qual = _normalized_qual(row[3])
        if qual in ("true", "1", ""):
            # USING (true) — or no qual at all — is a permissive policy with
            # no tenant filter (plan §T1.3).
            return "permissive_no_tenant"
    return None


def _security_definer_exposed(connection: Any, bind: dict[str, str]) -> bool:
    """SECURITY DEFINER functions bound to *table* (pg_depend), broad grants.

    Review #2414: the query correlates the function with the target table via
    ``pg_depend`` and the ``:table`` bind — never a system-wide ``pg_proc``
    sweep, which flagged every HIGH finding as a false positive. A broad role
    grant (PUBLIC) with non-trivial ``proacl`` marks the table.
    """
    rows = _fetch_all(connection, _SECURITY_DEFINER_QUERY, bind)
    for row in rows:
        proacl = row[3]
        if proacl is not None and str(proacl).strip() not in ("", "{}"):
            return True
    return False


def _public_grant_exists(connection: Any, bind: dict[str, str]) -> bool:
    rows = _fetch_all(connection, _PUBLIC_GRANT_QUERY, bind)
    return bool(rows)
