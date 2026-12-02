"""Contract tests for Supabase Storage inventory (T1.4 / R1, epic #2410)."""

from __future__ import annotations

import pytest


def test_a2410_t1_4_inventory_module_exists() -> None:
    from core import postgres_storage_inventory

    assert hasattr(postgres_storage_inventory, "collect_bucket_inventory")


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="2410 T1.4 R1 pending: _BUCKETS_QUERY still uses bucket_id",
)
def test_a2410_t1_4_bucket_query_uses_id_column_not_bucket_id() -> None:
    from core.postgres_storage_inventory import _BUCKETS_QUERY

    query_text = _BUCKETS_QUERY.text.lower()
    assert " from storage.buckets" in query_text
    select_part = query_text.split("from")[0]
    assert "bucket_id" not in select_part
    assert " id" in select_part.replace("\n", " ")
    for col in ("name", "public", "file_size_limit", "allowed_mime_types"):
        assert col in query_text
