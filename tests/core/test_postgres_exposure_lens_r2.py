"""Contract tests for exposure lens R2 (epic #2410, T1.6 design R2)."""

from __future__ import annotations

import inspect

from core import postgres_exposure_lens as lens


def test_r2_catalog_uses_table_privileges_not_role_table_grants():
    src = inspect.getsource(lens)
    assert "table_privileges" in src
    assert "role_table_grants" not in src
    grants_sql = str(lens._PUBLIC_GRANT_QUERY).lower()
    assert "information_schema.table_privileges" in grants_sql
    assert ":table" in grants_sql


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
    table_binds = [params["table"] for params in calls if "table" in params]
    assert table_binds, "correlate_exposure_for_table must bind :table at least once"
    assert all(name == "CustomerAccounts" for name in table_binds)
