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
