"""Black-box acceptance tests for the postgres exposure lens (T1.3, epic #2410).

Source: ``docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`` §4 (T1.3) and issue #1732
(RLS / policy / SECURITY DEFINER / PostgREST exposure). Plan rule: **sem ampliar
escopo de credencial** — the lens reads only catalogs (``pg_class``,
``pg_policies``, ``pg_proc``, ``information_schema.role_table_grants``) that
the read-only driver of the SQLConnector already accesses (caveat of #1083).

What this acceptance suite checks (oracle per case, run before the dev lands T1.3):

- **A2410-T1.3-LENS-MODULE-EXISTS** — the module ``core/postgres_exposure_lens.py``
  exists and exposes the public function ``correlate_exposure_for_table``
  (or whatever the dev chooses; the QA oracle is the public call signature
  that takes a connection + a findings list and returns enriched findings).
- **A2410-T1.3-RLS-DISABLED-FLAG** — a table whose ``pg_class.relrowsecurity``
  is ``false`` AND that has a HIGH-sensitivity finding gets the marker
  ``access_exposure_flag = public_readable`` (or the dev-chosen name).
- **A2410-T1.3-PERMISSIVE-POLICY** — a table whose ``pg_policies.qual`` is
  ``true`` (``USING (true)``) AND that has a HIGH-sensitivity finding gets the
  marker ``policy_risk = permissive_no_tenant`` (or the dev-chosen name).
- **A2410-T1.3-SECURITY-DEFINER** — a function ``prosecdef = true`` whose
  ``proacl`` is non-trivial AND whose grantee role is broad is flagged
  ``security_definer_exposed`` when a finding points at the table the function
  writes to.
- **A2410-T1.3-PUBLIC-GRANT** — a row in ``information_schema.role_table_grants``
  with ``grantee = 'PUBLIC'`` AND a HIGH-sensitivity finding produces the
  same ``public_readable`` flag (reuses the primitive of #1083).
- **A2410-T1.3-NO-CONTRACT-CHANGE** — the lens **enriches** the finding dict;
  it does not require schema/SQLite changes (plan §T1.3 *Saída de finding*).

How it talks to the system: a **fake DB-API connection** (the ``.execute``
returns deterministic rows for each catalog query). No network, no real
Postgres. The oracle is the lens dispatching the SQL the dev must write.

Pending marker: ``xfail(strict=True, raises=AssertionError)``. Today the
module does not exist (the import will fail) — once the dev ships the lens,
each mark is removed. A passing marked test is ``XPASS(strict)`` and fails the
run, exactly the #2400 contract.
"""

from __future__ import annotations

from typing import Any

import pytest


def pending(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"2410 T1.3 pending: {case} (lens module not shipped yet)",
    )


def _import_lens():
    """Import the lens or raise AssertionError (so xfail(raises=AssertionError) matches).

    Today the module does not exist; the import raises ``ModuleNotFoundError``
    which is NOT an ``AssertionError`` — pytest would then surface the test as
    a real failure rather than a clean xfail. The wrap turns the missing-module
    state into the same kind of AssertionError the other cases raise, matching
    the #2400 contract.
    """
    try:
        import core.postgres_exposure_lens as lens

        return lens
    except ModuleNotFoundError as exc:
        raise AssertionError(
            f"T1.3: core/postgres_exposure_lens.py is missing ({exc!s}); the "
            "plan §4-T1.3 ship list requires the lens module to exist."
        ) from exc


class _FakeRow:
    def __init__(self, *values: Any) -> None:
        self._values = values

    def __getitem__(self, idx: int) -> Any:
        return self._values[idx]

    def __iter__(self):
        return iter(self._values)


class _FakeCursorResult:
    """A SQLAlchemy-shaped ``Result`` that the lens iterates via ``.fetchall``."""

    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def fetchall(self) -> list[_FakeRow]:
        return [_FakeRow(*r) for r in self._rows]

    def fetchone(self):
        if not self._rows:
            return None
        return _FakeRow(*self._rows[0])


class _FakeConn:
    """Routes ``conn.execute(text(sql), params)`` to a deterministic row set."""

    def __init__(self, script: dict[str, list[tuple]]) -> None:
        self._script = script
        self.calls: list[tuple[str, dict]] = []

    def execute(self, stmt: Any, params: dict | None = None) -> _FakeCursorResult:
        # Normalise the SQL to a key — first 80 chars lowercased.
        sql = str(stmt).strip().lower()
        key = sql[:80]
        self.calls.append((key, params or {}))
        # Find the first script key that is a prefix of the actual SQL.
        for prefix, rows in self._script.items():
            if sql.startswith(prefix):
                return _FakeCursorResult(rows)
        return _FakeCursorResult([])


def _finding(table: str, sensitivity: str = "HIGH") -> dict:
    return {
        "table": table,
        "column": "cpf",
        "sensitivity_level": sensitivity,
        "pattern_detected": "LGPD_CPF",
    }


# ----------------------------------------------------------------------------
# A2410-T1.3-LENS-MODULE-EXISTS — the module imports and exposes the public
# function. The QA oracle asserts the symbol exists; the dev may pick any
# name, the test only requires the module to be importable.
# ----------------------------------------------------------------------------


def test_a2410_t1_3_postgres_exposure_lens_module_imports():
    lens = _import_lens()

    # The dev must expose at least one public function with this shape: it
    # takes (connection, findings) and returns enriched findings.
    public_funcs = [
        name
        for name in dir(lens)
        if not name.startswith("_")
        and callable(getattr(lens, name, None))
        and name not in {"annotations"}
    ]
    assert public_funcs, (
        "T1.3: core/postgres_exposure_lens.py must expose at least one "
        "public function (e.g. correlate_exposure_for_table); the module "
        "exists but defines nothing callable."
    )


# ----------------------------------------------------------------------------
# A2410-T1.3-RLS-DISABLED-FLAG — pg_class.relrowsecurity=false + HIGH finding
# → access_exposure_flag = public_readable.
# ----------------------------------------------------------------------------


def test_a2410_t1_3_table_with_rls_disabled_gets_public_readable_flag():
    lens = _import_lens()

    conn = _FakeConn(
        {
            # relrowsecurity = false for the table.
            "select c.relname, c.relrowsecurity from pg_class c join pg_namespac": [
                ("customers", False),
            ],
            # pg_policies returns nothing (no policies).
            "select schemaname, tablename, policyname, qual from pg_policies": [],
            # SECURITY DEFINER: none.
            "select p.oid, p.proname, p.prosecdef, p.proacl from pg_proc p": [],
            # PUBLIC grant: none.
            "select table_schema, table_name, grantee, privilege_type from info": [],
        }
    )
    findings = [_finding("customers")]

    out = lens.correlate_exposure_for_table(conn, findings)

    flagged = [f for f in out if f.get("access_exposure_flag") == "public_readable"]
    assert flagged, (
        "T1.3: table 'customers' with relrowsecurity=false and a HIGH-sensitivity "
        "finding must be flagged access_exposure_flag='public_readable'."
    )


# ----------------------------------------------------------------------------
# A2410-T1.3-PERMISSIVE-POLICY — pg_policies.qual='true' → policy_risk =
# permissive_no_tenant.
# ----------------------------------------------------------------------------


def test_a2410_t1_3_table_with_permissive_policy_gets_policy_risk_flag():
    lens = _import_lens()

    conn = _FakeConn(
        {
            "select c.relname, c.relrowsecurity from pg_class c join pg_namespac": [
                ("orders", True),  # RLS enabled
            ],
            # qual = 'true' → permissive policy.
            "select schemaname, tablename, policyname, qual from pg_policies": [
                ("public", "orders", "orders_all", "true"),
            ],
            "select p.oid, p.proname, p.prosecdef, p.proacl from pg_proc p": [],
            "select table_schema, table_name, grantee, privilege_type from info": [],
        }
    )
    findings = [_finding("orders")]

    out = lens.correlate_exposure_for_table(conn, findings)

    flagged = [f for f in out if f.get("policy_risk") == "permissive_no_tenant"]
    assert flagged, (
        "T1.3: table 'orders' with a permissive policy (qual='true') and a "
        "HIGH-sensitivity finding must be flagged policy_risk='permissive_no_tenant'."
    )


# ----------------------------------------------------------------------------
# A2410-T1.3-PUBLIC-GRANT — grantee='PUBLIC' in role_table_grants → same flag
# as T1.3-RLS-DISABLED-FLAG (reuses #1083 primitive).
# ----------------------------------------------------------------------------


def test_a2410_t1_3_public_grant_yields_public_readable_flag():
    lens = _import_lens()

    conn = _FakeConn(
        {
            "select c.relname, c.relrowsecurity from pg_class c join pg_namespac": [
                ("audit_log", True),  # RLS on, so RLS-only path would NOT flag
            ],
            "select schemaname, tablename, policyname, qual from pg_policies": [],
            "select p.oid, p.proname, p.prosecdef, p.proacl from pg_proc p": [],
            # PUBLIC grant: yes.
            "select table_schema, table_name, grantee, privilege_type from info": [
                ("public", "audit_log", "PUBLIC", "SELECT"),
            ],
        }
    )
    findings = [_finding("audit_log")]

    out = lens.correlate_exposure_for_table(conn, findings)

    flagged = [f for f in out if f.get("access_exposure_flag") == "public_readable"]
    assert flagged, (
        "T1.3: PUBLIC SELECT grant on 'audit_log' must surface the "
        "public_readable flag even when RLS is on (reuses #1083 primitive)."
    )


# ----------------------------------------------------------------------------
# A2410-T1.3-NO-CONTRACT-CHANGE — the lens enriches finding dicts in place
# (or returns new dicts with the original keys preserved). Plan §T1.3 says
# it MUST NOT touch the SQLite schema.
# ----------------------------------------------------------------------------


def test_a2410_t1_3_lens_enriches_without_dropping_original_keys():
    lens = _import_lens()

    conn = _FakeConn(
        {
            "select c.relname, c.relrowsecurity from pg_class c join pg_namespac": [
                ("customers", False),
            ],
            "select schemaname, tablename, policyname, qual from pg_policies": [],
            "select p.oid, p.proname, p.prosecdef, p.proacl from pg_proc p": [],
            "select table_schema, table_name, grantee, privilege_type from info": [],
        }
    )
    findings = [_finding("customers")]
    original_keys = set(findings[0].keys())

    out = lens.correlate_exposure_for_table(conn, findings)
    assert out, "T1.3: lens returned no enriched findings at all."
    enriched_keys = set(out[0].keys())
    missing = original_keys - enriched_keys
    assert not missing, (
        f"T1.3: lens dropped original finding keys {missing}; the plan §T1.3 "
        "*Saída de finding* says enrichment, not replacement."
    )


# ----------------------------------------------------------------------------
# A2410-T1.3-REVIEW-2414-CRITICAL (Hermes finding: unfiltered pg_proc sweep) —
# _security_definer_exposed used to discard the ``table`` parameter and issue a
# query with no table bind, sweeping EVERY function in the system: any table
# with a HIGH finding got the security_definer_exposed marker as a false
# positive. The fake below simulates the database honestly: an unbound query
# returns every SECURITY DEFINER function; a :table-bound query returns only
# the functions of that table (pg_depend correlation).
# ----------------------------------------------------------------------------


class _TableBoundFakeConn:
    """Routes the SECURITY DEFINER rows by the ``:table`` bind.

    With no table bind the fake answers with ALL functions — the behaviour a
    real database has for an unfiltered query, which is exactly the false
    positive the review found.
    """

    def __init__(self, functions_by_table: dict[str, list[tuple]]) -> None:
        self._functions = functions_by_table

    def execute(self, stmt: Any, params: dict | None = None) -> _FakeCursorResult:
        sql = str(stmt).strip().lower()
        if sql.startswith("select p.oid, p.proname, p.prosecdef, p.proacl"):
            if not params or not params.get("table"):
                all_rows: list[tuple] = []
                for rows in self._functions.values():
                    all_rows.extend(rows)
                return _FakeCursorResult(all_rows)
            return _FakeCursorResult(self._functions.get(params["table"], []))
        return _FakeCursorResult([])


def test_a2410_t1_3_review_2414_security_definer_is_table_bound():
    """Review #2414 (critical): the marker correlates with the target table."""
    lens = _import_lens()

    functions = {"orders": [("123", "write_sensitive", True, "{=r}")]}
    conn = _TableBoundFakeConn(functions)
    findings = [_finding("orders"), _finding("other_table")]

    out = lens.correlate_exposure_for_table(conn, findings)

    flagged = {f["table"]: f.get("security_definer_exposed") for f in out}
    assert flagged["orders"] is True, (
        "T1.3 review #2414: the table the SECURITY DEFINER function depends on "
        "must keep the security_definer_exposed marker."
    )
    assert flagged["other_table"] is not True, (
        "T1.3 review #2414: a SECURITY DEFINER function of ANOTHER table must "
        "not flag this finding — the unfiltered pg_proc sweep was a false "
        "positive."
    )


# ----------------------------------------------------------------------------
# A2410-T1.3-REVIEW-2414-HIGH (Hermes finding: unbounded qual loop) —
# _normalized_qual stripped parentheses in a ``while`` with no iteration cap;
# a deeply nested crafted qual is a DoS vector. The cap makes anything past
# the limit an UNKNOWN qual: no marker, scan keeps running (fail-soft).
# ----------------------------------------------------------------------------


def test_a2410_t1_3_review_2414_normalized_qual_has_iteration_cap():
    """Review #2414 (high): shallow nesting normalizes; deep nesting is capped."""
    lens = _import_lens()

    assert lens._normalized_qual("((true))") == "true", (
        "T1.3 review #2414: shallow paren nesting must still normalize to "
        "'true' (the permissive USING (true) marker)."
    )

    deep = "(" * 50 + "true" + ")" * 50
    assert lens._normalized_qual(deep) != "true", (
        "T1.3 review #2414: the iteration cap must stop stripping past the "
        "limit — an unbounded loop on crafted quals is a DoS vector."
    )

    conn = _FakeConn(
        {
            "select schemaname, tablename, policyname, qual from pg_policies": [
                ("public", "orders", "deep_policy", deep),
            ],
            "select c.relname, c.relrowsecurity from pg_class c join pg_namespac": [
                ("orders", True),
            ],
            "select table_schema, table_name, grantee, privilege_type from info": [],
        }
    )
    out = lens.correlate_exposure_for_table(conn, [_finding("orders")])
    assert out[0].get("policy_risk") != "permissive_no_tenant", (
        "T1.3 review #2414: a qual nested past the cap is unknown — it must "
        "not be treated as the permissive USING (true) marker (fail-soft)."
    )
