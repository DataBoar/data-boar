"""Unit tests for https-only enforcement in app-only mode (m365_app_only_auth).

Task 1 of 3 of PR #2453 (branch docs/desenho-t8). Root cause: ``check_request_allowed``
validates method, host and path but never ``url.scheme``, so plain-http requests to the
token, Graph and download hosts were accepted in ``app_only`` mode. Decided approach:
refuse every non-https request in app-only mode with the same refusal string the
function already returns. These tests are written before the fix (TDD): the http cases
fail first, the https cases already pass, and no https behaviour is allowed to change.

Offline unit scope only: the function is called directly with a ``httpx.URL`` per
request; no connector, no network, no credential.
"""

from __future__ import annotations

import httpx

from connectors import m365_app_only_auth

_REFUSAL = "request not in the read-only allowlist"

_TENANT = "contoso"
_LOGIN_HOST = "login.microsoftonline.com"
_GRAPH_HOST = "graph.microsoft.com"
_GRAPH_PREFIX = b"/v1.0/"
_DOWNLOAD_SUFFIXES = (".sharepoint.com",)
_USER_GUID = "11111111-0000-4000-8000-000000000001"

# One allowed request per host role (token POST, Graph GET, download GET).
_TOKEN_HTTP = f"http://{_LOGIN_HOST}/{_TENANT}/oauth2/v2.0/token"
_TOKEN_HTTPS = f"https://{_LOGIN_HOST}/{_TENANT}/oauth2/v2.0/token"
_GRAPH_HTTP = f"http://{_GRAPH_HOST}/v1.0/users/{_USER_GUID}?$select=id,accountEnabled"
_GRAPH_HTTPS = (
    f"https://{_GRAPH_HOST}/v1.0/users/{_USER_GUID}?$select=id,accountEnabled"
)
_DOWNLOAD_HTTP = "http://contoso-my.sharepoint.com/personal/user/Documents/sample.bin"
_DOWNLOAD_HTTPS = "https://contoso-my.sharepoint.com/personal/user/Documents/sample.bin"


def _check(method: str, url: str) -> str | None:
    return m365_app_only_auth.check_request_allowed(
        mode="app_only",
        method=method,
        url=httpx.URL(url),
        tenant=_TENANT,
        login_host=_LOGIN_HOST,
        graph_host=_GRAPH_HOST,
        graph_prefix=_GRAPH_PREFIX,
        download_suffixes=_DOWNLOAD_SUFFIXES,
    )


def test_token_post_http_refused() -> None:
    assert _check("POST", _TOKEN_HTTP) == _REFUSAL


def test_graph_get_http_refused() -> None:
    assert _check("GET", _GRAPH_HTTP) == _REFUSAL


def test_download_get_http_refused() -> None:
    assert _check("GET", _DOWNLOAD_HTTP) == _REFUSAL


def test_token_post_https_allowed() -> None:
    assert _check("POST", _TOKEN_HTTPS) is None


def test_graph_get_https_allowed() -> None:
    assert _check("GET", _GRAPH_HTTPS) is None


def test_download_get_https_allowed() -> None:
    assert _check("GET", _DOWNLOAD_HTTPS) is None


# Item 6 leftover (PR #2453): the design needs no non-default ports and no
# userinfo; the runtime allowlist must refuse them on every host role.
def test_token_post_https_nondefault_port_refused() -> None:
    assert (
        _check(
            "POST",
            f"https://{_LOGIN_HOST}:8443/{_TENANT}/oauth2/v2.0/token",
        )
        == _REFUSAL
    )


def test_graph_get_https_nondefault_port_refused() -> None:
    assert (
        _check(
            "GET",
            f"https://{_GRAPH_HOST}:8443/v1.0/users/{_USER_GUID}"
            "?$select=id,accountEnabled",
        )
        == _REFUSAL
    )


def test_download_get_https_nondefault_port_refused() -> None:
    assert (
        _check(
            "GET",
            "https://contoso-my.sharepoint.com:8443/personal/user/Documents/sample.bin",
        )
        == _REFUSAL
    )


def test_url_with_userinfo_refused() -> None:
    assert (
        _check(
            "POST",
            f"https://user:secret@{_LOGIN_HOST}/{_TENANT}/oauth2/v2.0/token",
        )
        == _REFUSAL
    )
    assert (
        _check(
            "GET",
            f"https://user@{_GRAPH_HOST}/v1.0/users/{_USER_GUID}"
            "?$select=id,accountEnabled",
        )
        == _REFUSAL
    )
