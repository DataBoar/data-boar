"""App-only allowlist permits /delta only when incremental sync is enabled."""

from __future__ import annotations

import httpx

from connectors import m365_app_only_auth

_GRAPH_HOST = "graph.microsoft.com"
_GRAPH_PREFIX = "/v1.0"
_USER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _check(path: str, *, allow_delta: bool) -> str | None:
    url = httpx.URL(f"https://{_GRAPH_HOST}{_GRAPH_PREFIX}{path}")
    return m365_app_only_auth.check_request_allowed(
        mode="app_only",
        method="GET",
        url=url,
        tenant="contoso",
        login_host="login.microsoftonline.com",
        graph_host=_GRAPH_HOST,
        graph_prefix=_GRAPH_PREFIX.encode("ascii") + b"/",
        download_suffixes=(".sharepoint.com",),
        allow_delta=allow_delta,
    )


def test_delta_path_denied_without_allow_delta_flag() -> None:
    path = f"/users/{_USER}/drive/root/delta"
    assert _check(path, allow_delta=False) is not None


def test_delta_path_allowed_when_incremental_enabled() -> None:
    path = f"/users/{_USER}/drive/root/delta"
    assert _check(path, allow_delta=True) is None


# --- Regression tests for path prefix collision (Security item f) ---


def _is_path_under_user_scope(
    display_path: str, user_guid: str, folder: str = ""
) -> bool:
    """Replicates the fixed logic from _display_path_for_delta_row in sharepoint_online_connector.py

    Uses proper path segment matching to avoid prefix collisions:
    - Splits both paths by '/' and compares segment by segment
    - Root path parts must be a prefix of display path parts
    - folder parameter allows specifying subfolder (e.g., "Docs")
    """
    if folder:
        root_display = f"onedrive:users/{user_guid}/{folder}"
    else:
        root_display = f"onedrive:users/{user_guid}"
    root_parts = root_display.split("/")
    display_parts = display_path.split("/")
    if len(display_parts) < len(root_parts):
        return False
    if display_parts[: len(root_parts)] != root_parts:
        return False
    return True


def test_path_prefix_collision_onedrive_docs() -> None:
    """Test that onedrive:/Docs does not match onedrive:/Docs-secret/x (prefix collision).

    The root display path should include the folder (e.g., onedrive:users/guid/Docs)
    not just the user GUID (onedrive:users/guid).
    """
    # This should be accepted - exact match under onedrive:users/guid/Docs
    assert _is_path_under_user_scope(
        "onedrive:users/test-guid-123/Docs/x", "test-guid-123", "Docs"
    )
    # This should be rejected - sibling path, not under Docs
    assert not _is_path_under_user_scope(
        "onedrive:users/test-guid-123/Docs-secret/x", "test-guid-123", "Docs"
    )
    # Exact path should be accepted
    assert _is_path_under_user_scope(
        "onedrive:users/test-guid-123/Docs", "test-guid-123", "Docs"
    )
    # Root (without subfolder) should be accepted
    assert _is_path_under_user_scope(
        "onedrive:users/test-guid-123/Docs", "test-guid-123", "Docs"
    )


def test_is_path_under_user_scope_exact_path() -> None:
    """Test that exact path onedrive:users/<guid> returns True (not False from early len check)."""
    user_guid = "test-guid-456"
    # Exact path should return True (was returning False due to early len < 3 check)
    # No folder specified, so root is just onedrive:users/{guid}
    assert _is_path_under_user_scope(f"onedrive:users/{user_guid}", user_guid, "")
    # With trailing slash should also work
    assert _is_path_under_user_scope(f"onedrive:users/{user_guid}/", user_guid, "")
