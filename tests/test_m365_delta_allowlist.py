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


# --- Regression tests for path prefix collision (real connector, no mocks) ---

_ROOT_DISPLAY = "onedrive:/DataBoar-Sintetico/Docs"


def _connector(guid: str = "guid-1"):
    from connectors.sharepoint_online_connector import SharePointOnlineConnector
    from tests.m365_fake_graph import FakeDB, RegexScanner, make_target

    conn = SharePointOnlineConnector(make_target(), RegexScanner(), FakeDB())
    conn._display_user_guid = guid
    return conn


def _row(name: str, parent_path: str) -> dict:
    return {
        "id": "item-1",
        "name": name,
        "file": {"mimeType": "text/plain"},
        "size": 10,
        "parentReference": {"driveId": "d1", "path": parent_path},
    }


def test_folder_excluded_matches_segment_not_prefix() -> None:
    conn = _connector()
    excl = (("Docs",),)
    assert conn._folder_excluded("onedrive:users/guid-1/Docs/a.txt", excl) is True
    assert conn._folder_excluded("onedrive:users/guid-1/Docs", excl) is True
    assert (
        conn._folder_excluded("onedrive:users/guid-1/Docs-secret/a.txt", excl) is False
    )
    assert conn._folder_excluded("onedrive:users/guid-1/Docs-secret", excl) is False


def test_folder_excluded_ignores_other_user_guid() -> None:
    conn = _connector()
    excl = (("Docs",),)
    assert conn._folder_excluded("onedrive:users/guid-10/Docs/a.txt", excl) is False
    assert conn._folder_excluded("onedrive:users/other/Docs/a.txt", excl) is False


def test_folder_excluded_without_exclusions_or_guid() -> None:
    assert _connector()._folder_excluded("onedrive:users/guid-1/Docs", ()) is False
    assert (
        _connector(guid="")._folder_excluded("onedrive:users/guid-1/Docs", (("Docs",),))
        is False
    )


def test_folder_excluded_user_root_exact_path() -> None:
    conn = _connector()
    assert conn._folder_excluded("onedrive:users/guid-1", (("Docs",),)) is False


def test_delta_row_accepts_item_under_root() -> None:
    conn = _connector()
    got = conn._display_path_for_delta_row(
        _row("file1.txt", "/drive/root:/DataBoar-Sintetico/Docs"), _ROOT_DISPLAY
    )
    assert got == "onedrive:/DataBoar-Sintetico/Docs/file1.txt"


def test_delta_row_rejects_sibling_with_shared_prefix() -> None:
    conn = _connector()
    got = conn._display_path_for_delta_row(
        _row("secret.txt", "/drive/root:/DataBoar-Sintetico/Docs-secret"), _ROOT_DISPLAY
    )
    assert got is None
