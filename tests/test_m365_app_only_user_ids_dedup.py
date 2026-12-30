"""Case-insensitive duplicate detection for users.user_ids (T8.4 §1.2).

Second correction round of PR #2453 (issue #2262): duplicates must be refused
as before (raise config_error), but the comparison must ignore case. The
stored GUIDs keep the spelling as written. Offline unit scope only.
"""

from __future__ import annotations

import pytest

from connectors.m365_app_only_auth import parse_app_only_user_scope

_GUID1 = "11111111-0000-4000-8000-000000000001"
_GUID2 = "22222222-0000-4000-8000-000000000002"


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


def test_user_ids_exact_duplicate_is_refused():
    """Two identical GUIDs are refused, as before this correction."""
    with pytest.raises(ValueError, match="user_ids must be a list"):
        parse_app_only_user_scope(_cfg([_GUID1, _GUID1]))


def test_user_ids_different_case_duplicate_is_refused():
    """The duplicate comparison ignores case: upper/lower variants are refused."""
    with pytest.raises(ValueError, match="user_ids must be a list"):
        parse_app_only_user_scope(_cfg([_GUID1, _GUID1.upper()]))
    with pytest.raises(ValueError, match="user_ids must be a list"):
        parse_app_only_user_scope(_cfg([_GUID1.upper(), _GUID1.lower()]))


def test_user_ids_distinct_guids_keep_the_written_spelling():
    """Distinct GUIDs pass through unchanged (no case normalisation)."""
    cfg = _cfg([_GUID1.upper(), _GUID2])
    scope = parse_app_only_user_scope(cfg)
    assert scope.user_ids == (_GUID1.upper(), _GUID2)


def test_user_ids_non_guid_still_raises():
    """Non-GUID strings must still raise (regression guard)."""
    with pytest.raises(ValueError, match="user_ids must be a list"):
        parse_app_only_user_scope(_cfg(["not-a-guid"]))
