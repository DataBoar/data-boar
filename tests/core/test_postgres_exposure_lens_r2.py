"""Contract tests for exposure lens R2 (epic #2410, T1.6 design R2)."""

from __future__ import annotations

import inspect

import pytest

from core import postgres_exposure_lens as lens

pytestmark = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="2410 T1.6 R2 pending",
)


def test_r2_catalog_uses_table_privileges_not_role_table_grants():
    src = inspect.getsource(lens)
    assert "table_privileges" in src
    assert "role_table_grants" not in src


def test_r2_rls_query_binds_schema():
    q = str(lens._RLS_QUERY).lower()
    assert ":schema" in q
    assert "nspname" in q


def test_r2_correlate_does_not_lowercase_table_name():
    calls: list[dict] = []

    class _Result:
        def fetchall(self):
            return []

    class _Conn:
        def execute(self, statement, params=None):
            if params:
                calls.append(dict(params))
            return _Result()

    lens.correlate_exposure_for_table(
        _Conn(),
        [{"schema": "Sales", "table": "CustomerAccounts", "sensitivity_level": "HIGH"}],
    )
    assert calls
    for params in calls:
        if "table" in params:
            assert params["table"] == "CustomerAccounts"
