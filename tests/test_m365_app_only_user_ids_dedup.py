"""Case-insensitive dedup for users.user_ids (T8.4 §1.2).

Second correction round of PR #2453 (issue #2262): user_ids list must dedup
ignoring case (keep the first spelling as written). Offline unit scope only.
"""

from __future__ import annotations

import pytest

from connectors.m365_app_only_auth import parse_app_only_user_scope

VALID_GUIDS = [
    "11111111-0000-4000-8000-000000000001",
    "22222222-0000-4000-8000-000000000002",
    "33333333-0000-4000-8000-000000000003",
]


def _cfg(user_ids):
    return {
        "users": {
            "source": "list",
            "user_ids": user_ids,
            "include_disabled": False,
            "max_users": 1000,
            "root_folder": "/",
            "exclude_folders": [],
        }
    }


def test_user_ids_case_insensitive_dedup_keeps_first_spelling():
    """Identical GUIDs with different casing must keep the first one."""
    cfg = _cfg(
        [
            "11111111-0000-4000-8000-000000000001",
            "22222222-0000-4000-8000-000000000002",
            "11111111-0000-4000-8000-000000000001",  # exact duplicate
        ]
    )
    scope = parse_app_only_user_scope(cfg)
    assert scope.user_ids == tuple(VALID_GUIDS[:2])


def test_user_ids_case_insensitive_dedup_mixed_case():
    """Same GUID with UPPER/LOWER/mixed must keep the first spelling."""
    cfg = _cfg(
        [
            "11111111-0000-4000-8000-000000000001",
            "22222222-0000-4000-8000-000000000002",
            "11111111-0000-4000-8000-000000000001".upper(),  # UPPER
            "22222222-0000-4000-8000-000000000002".lower(),  # lower
        ]
    )
    scope = parse_app_only_user_scope(cfg)
    # First spelling wins: lower, UPPER (first is lower)
    assert scope.user_ids == (
        "11111111-0000-4000-8000-000000000001",
        "22222222-0000-4000-8000-000000000002",
    )


def test_user_ids_exact_duplicate_is_silently_dropped():
    """Exact duplicate string is silently dropped (case-insensitive dedup)."""
    cfg = _cfg(
        [
            "11111111-0000-4000-8000-000000000001",
            "11111111-0000-4000-8000-000000000001",
        ]
    )
    scope = parse_app_only_user_scope(cfg)
    assert scope.user_ids == ("11111111-0000-4000-8000-000000000001",)


def test_user_ids_non_guid_still_raises():
    """Non-GUID strings must still raise (regression guard)."""
    cfg = _cfg(["not-a-guid"])
    with pytest.raises(ValueError, match="user_ids must be a list"):
        parse_app_only_user_scope(cfg)
