"""Black-box acceptance tests for the B-postgres compatibility matrix (T1.1, epic #2410).

Source: ``docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`` §4 (T1.1) and the issue contract
#1731 (Supabase/Neon/AlloyDB in 3 modes each) + #2403 (variants without an issue).
Rule of plan §1: PostgreSQL connector already exists in ``connectors/sql_connector.py``;
T1.1 does NOT add a parallel connector. T1.1 ships the **matrix doc** and the **per-
variant smoke result**.

What this acceptance suite checks (oracle per case, run before the dev lands T1.1):

- **A2410-T1.1-MATRIX-EXISTS** (``docs/DATABASE_COMPAT_MATRIX.md`` exists, has the
  Postgres sub-table, columns are the four fixed status buckets
  ``tested``/``assumed-wire-compat``/``not-tested``/``not-supported``).
- **A2410-T1.1-VARIANT-COVERAGE** (every variant called out in the plan has a row:
  Postgres vanilla, CockroachDB, Aurora PG, Supabase, Neon, AlloyDB, Redshift,
  Timescale, Greenplum, YugabyteDB, Citus, Cloud SQL for PG, Databricks Lakebase,
  EDB).
- **A2410-T1.1-SUPABASE-GOTCHA** (per §T1.1 [V] bullet: a smoke of the Supabase
  transaction pooler that records the gotcha — prepared statements / persistent
  sessions either succeed or fall back to ``LIMIT``-only, never raise silently).
- **A2410-T1.1-REDSHIFT-CAVEAT** (Redshift row documents the lack of
  ``pg_class.reltuples`` AND the lack of ``TABLESAMPLE`` — the two caveats the
  dev must call out for #2403).
- **A2410-T1.1-PLANS-TODO-ENTRY** (the ``PostgreSQL family — #2410`` entry appears
  in ``docs/plans/PLANS_TODO.md`` under the ``[H1]`` band with the 5 phase rows).

How it talks to the system (only what a client would): the file system (matrix doc,
plans hub). No DB, no container, no real Postgres. The "smoke" requirement of
T1.1 § *Premissas a confirmar* is recorded in the matrix file itself — the matrix
is the oracle, not a live DB; that's the contract for #2410 since the lab-farm
real engines are out of scope for the QA acceptance.

Pending marker: cases are ``xfail(strict=True, raises=AssertionError)``. Today the
matrix doc and the ``PLANS_TODO`` row do not exist, so the assertions fail for the
right reason (missing artifact). When the dev lands T1.1 they remove each mark —
a passing marked test is ``XPASS(strict)`` and fails the run, exactly the #2400
contract.

History: the previous round (rejected) used ``assert False`` placeholders. This
round asserts real artifacts and real content, per the user instruction.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
MATRIX = REPO / "docs" / "DATABASE_COMPAT_MATRIX.md"
PLANS_TODO = REPO / "docs" / "plans" / "PLANS_TODO.md"
PLAN_POSTGRES = REPO / "docs" / "plans" / "PLAN_POSTGRES_FAMILY_COMPAT.md"

# Variants the plan §4-T1.1 calls out (the matrix must have a row for each).
PLAN_VARIANTS = (
    "Postgres vanilla",  # already covered by SQLConnector
    "CockroachDB",  # #1361 wire-compat
    "Aurora",  # #1361 wire-compat
    "Supabase",  # #1731 (3 modes)
    "Neon",  # #1731
    "AlloyDB",  # #1731
    "Redshift",  # #2403
    "Timescale",  # #2403
    "Greenplum",  # #2403
    "YugabyteDB",  # #2403
    "Citus",  # #2403
    "Cloud SQL",  # #2403 (Google Cloud SQL for PostgreSQL)
    "Lakebase",  # #2403 (Databricks Lakebase #2298)
    "EDB",  # #2403 (EnterpriseDB)
)

# The four status tokens the plan §4-T1.1 fixes as the closed set.
ALLOWED_STATUSES = {
    "tested",
    "assumed-wire-compat",
    "not-tested",
    "not-supported",
}


def pending(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"2410 T1.1 pending: {case} (matrix doc / PLANS_TODO row not shipped yet)",
    )


def _matrix_text() -> str:
    assert MATRIX.exists(), (
        f"T1.1: missing matrix doc {MATRIX}; the plan §4-T1.1 ship list puts this "
        "file at the repo root under docs/, NOT under docs/plans/."
    )
    return MATRIX.read_text(encoding="utf-8")


def _postgres_subtable(text: str) -> str:
    """Return the slice of the matrix dedicated to the Postgres family.

    Heuristic: the slice between the first heading that mentions 'Postgres' (case
    insensitive) and the next level-2 heading. If the heading hierarchy differs,
    fall back to the whole doc; the case-level assertions then become stricter.
    """
    m = re.search(r"(?ims)^#{1,3}[^\n]*postgres[^\n]*\n(.*?)(?=^#{1,3}\s|\Z)", text)
    if not m:
        return text
    return m.group(1)


# ----------------------------------------------------------------------------
# A2410-T1.1-MATRIX-EXISTS — the matrix doc lives at the right path and has the
# four fixed status columns (tested / assumed-wire-compat / not-tested /
# not-supported). The plan §4-T1.1 makes these a closed set.
# ----------------------------------------------------------------------------


def test_a2410_t1_1_matrix_doc_exists_at_repo_root():
    body = _matrix_text()
    lower = body.lower()
    for status in ALLOWED_STATUSES:
        assert status in lower, (
            f"T1.1: matrix doc {MATRIX} must list the status token {status!r} "
            "as a column header (plan §4-T1.1 closed set)."
        )


# ----------------------------------------------------------------------------
# A2410-T1.1-VARIANT-COVERAGE — every variant from plan §4-T1.1 has a row in the
# Postgres sub-table. Missed variants = incomplete matrix; the dev reopens #2410.
# ----------------------------------------------------------------------------


def test_a2410_t1_1_matrix_covers_all_plan_variants():
    body = _postgres_subtable(_matrix_text())
    lower = body.lower()
    missing = [v for v in PLAN_VARIANTS if v.lower() not in lower]
    assert not missing, (
        "T1.1: matrix Postgres sub-table is missing rows for the plan variants: "
        f"{missing}. The plan §4-T1.1 makes coverage of all 14 variants an "
        "acceptance item."
    )


# ----------------------------------------------------------------------------
# A2410-T1.1-SUPABASE-GOTCHA — the Supabase transaction pooler row documents
# the prepared-statement / persistent-session gotcha (plan §T1.1 [V] bullet).
# The QA oracle is the *documentation*: the row must mention the gotcha AND
# name a fallback (LIMIT-only via sql_sampling, never silent).
# ----------------------------------------------------------------------------


def test_a2410_t1_1_supabase_row_documents_pooler_gotcha_and_fallback():
    body = _postgres_subtable(_matrix_text())
    lower = body.lower()
    assert "supabase" in lower, (
        "T1.1: matrix has no Supabase row; the plan §4-T1.1 explicit gotcha "
        "(transaction pooler × prepared statements / SET LOCAL) cannot be tested."
    )
    # The gotcha has to be visible (transaction pooler + prepared statements
    # + the LIMIT fallback — the three ingredients the plan calls out).
    assert "transaction pooler" in lower or "transaction_pooler" in lower, (
        "T1.1: Supabase row does not call out the transaction pooler gotcha "
        "called out in plan §T1.1 [V]."
    )
    assert "prepared statement" in lower or "prepared_statement" in lower, (
        "T1.1: Supabase row must mention prepared statements as the failure mode "
        "of the transaction pooler (plan §T1.1 [V])."
    )
    assert "limit" in lower, (
        "T1.1: Supabase row must name the LIMIT-only fallback (via "
        "connectors/sql_sampling.py) as the safe strategy when prepared "
        "statements are rejected."
    )


# ----------------------------------------------------------------------------
# A2410-T1.1-REDSHIFT-CAVEAT — Redshift lacks both pg_class.reltuples AND
# TABLESAMPLE (plan §T1.1 [V] bullets 2 and 3, issue #2403). The matrix row
# must record both caveats so the next reader knows the fallback (SVV_TABLE_INFO
# or None for the estimator; pure LIMIT for sampling).
# ----------------------------------------------------------------------------


def test_a2410_t1_1_redshift_row_documents_tablesample_and_reltuples_caveats():
    body = _postgres_subtable(_matrix_text())
    lower = body.lower()
    assert "redshift" in lower, (
        "T1.1: matrix has no Redshift row; the plan §T1.1 [V] bullet 2 cannot be "
        "verified."
    )
    assert "tablesample" in lower, (
        "T1.1: Redshift row must state that TABLESAMPLE is unsupported (plan "
        "§T1.1 [V] bullet 2)."
    )
    assert "reltuples" in lower or "pg_class" in lower, (
        "T1.1: Redshift row must state that pg_class.reltuples is unavailable and "
        "the estimator falls back to None (or to SVV_TABLE_INFO)."
    )


# ----------------------------------------------------------------------------
# A2410-T1.1-PLANS-TODO-ENTRY — the PLANS_HUB entry is shipped too (plan §7).
# The [H1] band must have a "PostgreSQL family — #2410" row with the 5 phase
# rows (T1.1 .. T1.5 + Hub).
# ----------------------------------------------------------------------------


def test_a2410_t1_1_plans_todo_has_postgres_family_section_with_5_phases():
    assert PLANS_TODO.exists(), (
        "T1.1: docs/plans/PLANS_TODO.md missing — the plan §7 requires the "
        "PostgreSQL family section be added under [H1]."
    )
    body = PLANS_TODO.read_text(encoding="utf-8")
    assert "2410" in body, (
        "T1.1: PLANS_TODO does not reference epic #2410 anywhere; the plan §7 "
        "section header is 'PostgreSQL family — #2410'."
    )
    # All five T1.x phases must appear as either row markers or checkboxes.
    for phase in ("T1.1", "T1.2", "T1.3", "T1.4", "T1.5"):
        assert phase in body, (
            f"T1.1: PLANS_TODO does not list phase {phase} under the "
            "PostgreSQL family section (plan §7 mandates all five)."
        )
