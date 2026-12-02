"""Acceptance tests for PostgreSQL exposure posture (T1.6, epic #2410)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="2410 T1.6 pending",
)


def _import_posture():
    try:
        import core.postgres_posture as posture

        return posture
    except ModuleNotFoundError as exc:
        raise AssertionError(
            f"T1.6: core/postgres_posture.py missing ({exc!s})"
        ) from exc


def test_a2410_t1_6_posture_module_imports():
    posture = _import_posture()
    assert hasattr(posture, "collect_postgres_posture")
    assert hasattr(posture, "postgres_posture_allowed")


def test_a2410_t1_6_tier_map_is_enterprise():
    from core.licensing.tier_features import FEATURE_TIER_MAP, Tier

    assert FEATURE_TIER_MAP.get("postgres_exposure_lens") is Tier.ENTERPRISE
