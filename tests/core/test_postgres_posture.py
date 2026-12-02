"""Unit tests for core.postgres_posture (T1.6 design DT1.6-1, DT1.6-13)."""

from __future__ import annotations


from core.postgres_posture import collect_postgres_posture, postgres_posture_allowed
from core.licensing.guard import reset_license_guard_for_tests
from core.licensing.tier_features import FEATURE_TIER_MAP, Tier


def test_dt1_6_1_empty_high_tables_not_applicable():
    from unittest.mock import MagicMock

    eng = MagicMock()
    eng.dialect.name = "postgresql"
    conn = MagicMock()
    eng.connect.return_value.execution_options.return_value.__enter__.return_value = (
        conn
    )
    conn.execute.return_value.scalar.return_value = False
    conn.execute.return_value.fetchall.return_value = []

    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    assert payload["postgres_posture"]["exposure"]["status"] == "not_applicable"


def test_connect_failure_marks_exposure_rag_and_storage_unavailable():
    from unittest.mock import MagicMock

    eng = MagicMock()
    eng.connect.side_effect = OSError("connection refused")

    payload = collect_postgres_posture(
        eng, {("public", "customers"): 2}, partial_resume=False
    )
    posture = payload["postgres_posture"]
    for lens in ("exposure", "rag", "storage"):
        block = posture[lens]
        assert block["status"] == "unavailable", f"{lens} must not stay not_applicable"
        assert block["error"] == "OSError"


def test_dt1_6_13_tier_and_allowed():
    assert FEATURE_TIER_MAP["postgres_exposure_lens"] is Tier.ENTERPRISE
    reset_license_guard_for_tests()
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
