"""Black-box acceptance tests for the postgres-variant sampling dialects (T1.2).

Source: ``docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`` §4 (T1.2) and the contract of
``connectors/sql_sampling.py`` (already on origin/main at 2026-11-30, see plan §1
verification). Rule of plan §1: ``SamplingManager.build_column_sample`` is the
only public entrypoint the dev touches. T1.2 adds **explicit dialect branches**
for ``redshift`` and ``citus`` whose only safe strategy is ``LIMIT``-only (no
``TABLESAMPLE``), and a **fallback to None** for the estimator of Redshift rows
in ``connectors/sql_table_row_estimate.py``.

What this acceptance suite checks (oracle per case; the suite ships GREEN since
T1.2 landed — the original ``xfail(strict=True)`` pending marks were removed by
the dev when the branches shipped, per the #2400 contract):

- **A2410-T1.2-REDSHIFT-LIMIT-ONLY** — when the dialect is ``redshift`` the
  sampling plan never contains ``TABLESAMPLE`` regardless of the
  ``TableSamplingMetadata`` large flag; the strategy label is the LIMIT-only
  Postgres variant label.
- **A2410-T1.2-CITUS-LIMIT-ONLY** — same contract for ``citus``: no
  ``TABLESAMPLE``, LIMIT-only plan (the plan marks this as a "premissa a
  confirmar" until smoke proves the image — the QA oracle asserts the safe
  default, never the optimistic TABLESAMPLE path).
- **A2410-T1.2-REDSHIFT-ESTIMATOR-NONE** — the row estimator for
  ``redshift`` does NOT raise on ``pg_class.reltuples`` absence; it returns
  ``None`` and never breaks the scan (``SamplingManager`` already tolerates
  ``estimated_row_count=None`` per plan §1 verification).
- **A2410-T1.2-REDSHIFT-CONSTANT** — the module exposes the constant
  ``REDSHIFT_NO_PG_CLASS_RELTUPLES`` (plan §4-T1.2 *Saídas*) so other code can
  detect the fallback without re-discovering it by string match.
- **A2410-T1.2-DRIVER-IMPLIES** — ``core/scan_audit_log.py`` classifies a
  Redshift / Citus DSN as Postgres-family via the substring check (plan §T1.2
  bullet "Atualizar ``_driver_implies_postgresql`` (se houver impacto)").
- **A2410-T1.2-PREFIX-PROBE** (review #2413, Hermes finding 1) — the connector
  prefix probe (``build_column_prefix_sample``) also serves ``redshift`` and
  ``citus`` with the LIMIT-only SUBSTRING strategy and per-variant audit
  labels; before the review fix it raised ``ValueError`` for both dialects.

How it talks to the system: only through ``SamplingManager.build_column_sample``
/ ``build_column_prefix_sample`` and ``estimate_table_rows`` with a SQLAlchemy
SQLite loopback stand-in for the estimator failure case (no real Postgres
needed; the function under test for the fallback is the dispatch itself). The
pure-Python branch for the LIMIT strategy is dialect-string-dispatched, so a
fake dialect name is the oracle.

History: the cases were born as ``xfail(strict=True, raises=AssertionError)``
while the redshift/citus branches were missing (the dispatch fell into
``_plan_default_column_sample`` — the right *shape*, the wrong *status*). T1.2
shipped the branches, the dev removed each mark, and the suite is now a live
guard: a regression in any branch turns the matching case red again.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from connectors.sql_sampling import (
    SamplingManager,
    TableSamplingMetadata,
)
from connectors.sql_table_row_estimate import estimate_table_rows


def pending(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"2410 T1.2 pending: {case} (redshift/citus LIMIT-only branch not shipped yet)",
    )


# ----------------------------------------------------------------------------
# A2410-T1.2-REDSHIFT-LIMIT-ONLY — the dialect "redshift" never produces a
# plan that contains TABLESAMPLE. Today build_column_sample("redshift", ...)
# would fall through to _plan_default_column_sample and still produce a
# LIMIT-only plan (no TABLESAMPLE), so this assertion is RED because the
# branch is missing: the dev must add the explicit ``if d == "redshift"``
# branch to make this test a *signal*, not an accident.
# ----------------------------------------------------------------------------


def test_a2410_t1_2_redshift_large_table_plan_has_no_tablesample():
    """Even with the large-table flag set, Redshift must not TABLESAMPLE.

    Oracle: the strategy label MUST come from the explicit ``_plan_postgres_like_column_sample``
    branch (flavor="redshift"), NOT from ``_plan_default_column_sample`` whose
    label is ``non_null_limit_default_redshift_*``. The plan §4-T1.2 ship list
    demands an explicit Redshift branch with the audit-friendly label.
    """
    meta = TableSamplingMetadata(estimated_row_count=5_000_000)
    plan = SamplingManager.build_column_sample(
        "redshift",
        safe_col="c",
        safe_table="orders",
        safe_schema="sales",
        schema="sales",
        limit=10,
        table_metadata=meta,
    )
    sql = str(plan.query).upper()
    assert "TABLESAMPLE" not in sql, (
        "T1.2: Redshift large-table plan must not contain TABLESAMPLE "
        "(plan §T1.1 [V] bullet 2 — Redshift does not support it)."
    )
    assert "LIMIT 10" in sql, (
        "T1.2: Redshift plan must keep the LIMIT 10 clause from the config "
        "sample size; the LIMIT-only branch is the safe strategy."
    )
    # The strategy label MUST NOT contain "default_" — that is the signal
    # the dispatch fell through to _plan_default_column_sample. The dev's
    # branch must use the explicit Postgres-like flavor label.
    assert "default_" not in plan.strategy_label, (
        f"T1.2: Redshift plan still uses _plan_default_column_sample "
        f"(strategy_label={plan.strategy_label!r}); plan §4-T1.2 mandates an "
        "explicit ``_plan_postgres_like_column_sample(flavor='redshift')`` branch."
    )
    assert plan.strategy_label == "non_null_limit_redshift_large_table_metadata", (
        f"T1.2: strategy_label expected 'non_null_limit_redshift_large_table_metadata',"
        f" got {plan.strategy_label!r}. The dev must add the explicit Redshift"
        " branch to the dispatch in SamplingManager.build_column_sample."
    )


# ----------------------------------------------------------------------------
# A2410-T1.2-CITUS-LIMIT-ONLY — same contract for Citus (premissa a confirmar
# per plan §4-T1.2): the safe default is LIMIT-only until smoke proves the
# image. This test fails RED today because the branch does not exist.
# ----------------------------------------------------------------------------


def test_a2410_t1_2_citus_large_table_plan_has_no_tablesample():
    meta = TableSamplingMetadata(estimated_row_count=5_000_000)
    plan = SamplingManager.build_column_sample(
        "citus",
        safe_col="c",
        safe_table="events",
        safe_schema="analytics",
        schema="analytics",
        limit=10,
        table_metadata=meta,
    )
    sql = str(plan.query).upper()
    assert "TABLESAMPLE" not in sql, (
        "T1.2: Citus plan must not TABLESAMPLE (plan §4-T1.2: Citus is "
        "'LIMIT until confirmed' — premissa a confirmar)."
    )
    assert "LIMIT 10" in sql, (
        "T1.2: Citus plan must keep the LIMIT clause from the config."
    )
    # Same explicit-branch oracle as T1.2-REDSHIFT-LIMIT-ONLY: the dispatch
    # must NOT fall through to _plan_default_column_sample.
    assert "default_" not in plan.strategy_label, (
        f"T1.2: Citus plan still uses _plan_default_column_sample "
        f"(strategy_label={plan.strategy_label!r}); plan §4-T1.2 mandates an "
        "explicit ``_plan_postgres_like_column_sample(flavor='citus')`` branch."
    )
    assert plan.strategy_label == "non_null_limit_citus_large_table_metadata", (
        f"T1.2: strategy_label expected 'non_null_limit_citus_large_table_metadata',"
        f" got {plan.strategy_label!r}."
    )


# ----------------------------------------------------------------------------
# A2410-T1.2-REDSHIFT-ESTIMATOR-NONE — the estimator must return None for
# Redshift (no pg_class.reltuples) instead of raising. The QA oracle uses a
# SQLite loopback: a fake connection whose ``.execute`` raises simulates the
# missing pg_class view; the dispatch in ``estimate_table_rows`` must NOT
# propagate the exception for Redshift.
# ----------------------------------------------------------------------------


def test_a2410_t1_2_redshift_row_estimate_returns_none_on_missing_pg_class(tmp_path):
    """The dispatch must add an EXPLICIT Redshift estimator that returns None.

    Today the ``_ESTIMATORS`` dict has no ``redshift`` key, so the dispatch
    returns ``None`` silently — the WRONG kind of pass (the plan §4-T1.2 ship
    list demands an explicit ``_estimate_redshift`` helper that documents the
    ``pg_class.reltuples`` absence as ``REDSHIFT_NO_PG_CLASS_RELTUPLES``).
    """
    from connectors import sql_table_row_estimate

    db = tmp_path / "e.db"
    eng = create_engine(f"sqlite:///{db}")
    try:
        with eng.connect() as conn:
            conn.execute(text("CREATE TABLE t (id INTEGER)"))
            conn.commit()
        result = estimate_table_rows(eng.connect().__enter__(), "redshift", "", "t")
        assert result is None, (
            f"T1.2: estimate_table_rows(redshift) must return None when "
            f"pg_class.reltuples is unavailable, got {result!r}."
        )
        # The dispatch MUST have an explicit Redshift helper (so the audit log
        # can attribute the None to the right reason — pg_class unavailable,
        # not "dialect not registered"). Without this assertion, the test is
        # a silent pass.
        assert "redshift" in sql_table_row_estimate._ESTIMATORS, (
            "T1.2: connectors/sql_table_row_estimate._ESTIMATORS has no "
            "'redshift' key; the dispatch returns None silently because the "
            "dialect is unregistered. Plan §4-T1.2 demands an explicit "
            "_estimate_redshift helper."
        )
    finally:
        eng.dispose()


# ----------------------------------------------------------------------------
# A2410-T1.2-REDSHIFT-CONSTANT — the constant REDSHIFT_NO_PG_CLASS_RELTUPLES
# is the public signal other modules use to detect the fallback. Plan §4-T1.2
# says the dev ships this constant.
# ----------------------------------------------------------------------------


def test_a2410_t1_2_redshift_constant_exists_in_sql_table_row_estimate():
    from connectors import sql_table_row_estimate

    assert hasattr(sql_table_row_estimate, "REDSHIFT_NO_PG_CLASS_RELTUPLES"), (
        "T1.2: connectors/sql_table_row_estimate.py must expose the constant "
        "REDSHIFT_NO_PG_CLASS_RELTUPLES (plan §4-T1.2 'Saídas' line 3)."
    )


# ----------------------------------------------------------------------------
# A2410-T1.2-DRIVER-IMPLIES — the audit log's helper still classifies a Redshift
# / Citus DSN as Postgres-family via the substring check. Plan §T1.2 bullet on
# ``core/scan_audit_log.py::_driver_implies_postgresql``: "atualmente a
# checagem é por presença de substring 'postgres' / 'psycopg' / '+pg'; cobre
# Redshift/Timescale/Yugabyte via driver."
# ----------------------------------------------------------------------------


def test_a2410_t1_2_driver_implies_postgresql_covers_redshift_and_citus():
    """Real-world Redshift / Citus DSNs do NOT carry 'postgres' in the URL.

    SQLAlchemy uses ``redshift+psycopg2://...`` and ``citus://...``; the
    substring check on origin/main misses both. Plan §T1.2 mandates the
    dispatch "cobre Redshift/Timescale/Yugabyte via driver" — the dev must
    extend the substring set or add an explicit list. The first assertion
    (vanilla Postgres) passes today; the redshift/citus assertions are RED.
    """
    from core import scan_audit_log

    helper = getattr(scan_audit_log, "_driver_implies_postgresql", None)
    assert helper is not None, (
        "T1.2: core/scan_audit_log.py must define _driver_implies_postgresql "
        "(plan §T1.2 explicit reference)."
    )
    # Vanilla — passes today (substring "postgres" matches).
    assert helper("postgresql+psycopg2://u:p@host:5432/db") is True
    # Real-world Redshift DSN (no "postgres" in the URL — plan §T1.2 mandate).
    assert (
        helper("redshift+psycopg2://u:p@redshift-cluster.acme.amazonaws.com:5439/db")
        is True
    ), (
        "T1.2: _driver_implies_postgresql misses a real-world Redshift DSN "
        "(redshift+psycopg2://); plan §T1.2 says the helper must cover "
        "Redshift via the driver name."
    )
    # Real-world Citus DSN.
    assert helper("citus://u:p@master.citus-cluster.acme.com:5432/db") is True, (
        "T1.2: _driver_implies_postgresql misses a real-world Citus DSN; "
        "plan §T1.2 says the helper must cover Citus via the driver name."
    )


# ----------------------------------------------------------------------------
# A2410-T1.2-PREFIX-PROBE (review #2413, Hermes finding 1) — the T1.2 dispatch
# added redshift/citus to build_column_sample but left PREFIX_PROBE_DIALECTS
# and build_column_prefix_sample behind, so the connector's prefix probe
# (``_sample_column_prefixes``) raised
# ``ValueError("prefix probe not supported for dialect 'redshift'")``.
# ----------------------------------------------------------------------------


def test_a2410_t1_2_prefix_probe_redshift_and_citus_do_not_raise():
    """Review #2413: both variants get the LIMIT-only SUBSTRING prefix probe."""
    for dialect, label in (
        ("redshift", "prefix_probe_redshift"),
        ("citus", "prefix_probe_citus"),
    ):
        plan = SamplingManager.build_column_prefix_sample(
            dialect,
            safe_col="c",
            safe_table="orders",
            safe_schema="sales",
            schema="sales",
            limit=5,
            prefix_bytes=16,
        )
        assert plan.strategy_label == label, (
            f"T1.2 review #2413: the {dialect} prefix probe must carry the "
            f"explicit {label!r} audit label, got {plan.strategy_label!r}."
        )
        body = str(plan.query).upper()
        assert "SUBSTRING" in body, (
            f"T1.2 review #2413: the {dialect} prefix probe must keep the "
            f"SUBSTRING prefix strategy, got {body!r}."
        )
        assert "LIMIT" in body, (
            f"T1.2 review #2413: the {dialect} prefix probe is LIMIT-only, "
            f"got {body!r}."
        )
