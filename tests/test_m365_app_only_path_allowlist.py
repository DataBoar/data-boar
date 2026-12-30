"""Path allowlist in app-only mode (m365_app_only_auth, T8.4 section 5).

Second correction round of PR #2453 (issue #2262): the deny fragments and the
``/sites/`` rule are structural and must not match inside the client folder
name after ``root:/`` — a ``users.root_folder`` of ``/search``,
``/copywriting``, ``/Docs/permissions``, ``/permissions-audit`` or
``/Docs/sites/x`` is ordinary client data and stays readable. No fragment is
removed: every one of them is still refused wherever it can sit on the
structural part of the route.

Offline unit scope only: ``check_request_allowed`` is called directly with an
``httpx.URL`` per request; no connector, no network, no credential.
"""

from __future__ import annotations

import httpx
import pytest

from connectors import m365_app_only_auth

_REFUSAL = "request not in the read-only allowlist"

_TENANT = "contoso"
_LOGIN_HOST = "login.microsoftonline.com"
_GRAPH_HOST = "graph.microsoft.com"
_GRAPH_PREFIX = "/v1.0"
_DOWNLOAD_SUFFIXES = (".sharepoint.com",)
_USER_GUID = "11111111-0000-4000-8000-000000000001"

# The deny table from the design (T8.4 section 5), in the order of the module.
_DENIED_FRAGMENTS = (
    "$batch",
    "/permissions",
    "/createLink",
    "/invite",
    "/sendMail",
    "/subscriptions",
    "/delta",
    "/search",
    "/workbook",
    "/preview",
    "/checkin",
    "/checkout",
    "/follow",
    "/assignSensitivityLabel",
    "/restore",
    "/copy",
)

# Derived: word of the fragment (leading slash stripped, '$' kept) for structural
# collision tests: "$batch" -> "$batch", "/permissions" -> "permissions".
_FRAGMENT_WORDS = tuple(f.lstrip("/") for f in _DENIED_FRAGMENTS)


def _check(path: str) -> str | None:
    url = httpx.URL(f"https://{_GRAPH_HOST}{_GRAPH_PREFIX}{path}")
    return m365_app_only_auth.check_request_allowed(
        mode="app_only",
        method="GET",
        url=url,
        tenant=_TENANT,
        login_host=_LOGIN_HOST,
        graph_host=_GRAPH_HOST,
        graph_prefix=_GRAPH_PREFIX.encode("ascii") + b"/",
        download_suffixes=_DOWNLOAD_SUFFIXES,
    )


@pytest.mark.parametrize(
    "root_folder",
    [
        "/search",
        "/copywriting",
        "/Docs/permissions",
        "/permissions-audit",
        "/Docs/sites/x",
    ],
)
def test_client_folder_names_that_collide_with_fragments_are_allowed(
    root_folder: str,
) -> None:
    """users.root_folder is client data: the deny table never matches inside it."""
    path = f"/users/{_USER_GUID}/drive/root:{root_folder}"
    assert _check(path) is None


@pytest.mark.parametrize("fragment", _DENIED_FRAGMENTS)
def test_fragment_on_structural_part_of_a_root_route_is_refused(
    fragment: str,
) -> None:
    """Each fragment is still refused on the structural segment, on a route that
    also carries a root:/ client part with a second colon."""
    path = f"/users/{_USER_GUID}/drive{fragment}/root:/Docs:x"
    assert _check(path) == _REFUSAL


@pytest.mark.parametrize("fragment", _DENIED_FRAGMENTS)
def test_fragment_on_plain_structural_route_is_refused(fragment: str) -> None:
    """Without a root:/ client part the whole path is structural."""
    path = f"/users/{_USER_GUID}/drive/items/ITEM1{fragment}"
    assert _check(path) == _REFUSAL


@pytest.mark.parametrize("fragment_word", _FRAGMENT_WORDS)
def test_deny_fragment_as_user_word_in_structural_part_is_refused(
    fragment_word: str,
) -> None:
    """B13: structural part containing a deny fragment word as a user word
    (e.g. /users/permissions/drive/root:/Docs) is refused."""
    path = f"/users/{fragment_word}/drive/root:/Docs"
    assert _check(path) == _REFUSAL


def test_sites_in_user_word_structural_part_is_refused() -> None:
    """B13: /users/sites/drive/root:/Docs — the /sites/ rule applies to
    the structural part even when it looks like a user word."""
    path = "/users/sites/drive/root:/Docs"
    assert _check(path) == _REFUSAL


def test_me_route_is_refused() -> None:
    assert _check("/me/drive/root:/Docs") == _REFUSAL


def test_sites_route_is_refused() -> None:
    assert _check("/sites/mysite/drive/root:/Docs") == _REFUSAL


def test_second_colon_in_client_part_is_refused() -> None:
    """A literal second colon never matches the allowlist: the relation form
    (root:/x:/content) is not approved, fragments or not."""
    path = f"/users/{_USER_GUID}/drive/root:/Docs:x/search"
    assert _check(path) == _REFUSAL


_MSG_ID = "AAMkAGI2TG93AAA="
_ATT_ID = "attachment-1"


def _check_url(url: str) -> str | None:
    return m365_app_only_auth.check_request_allowed(
        mode="app_only",
        method="GET",
        url=httpx.URL(url),
        tenant=_TENANT,
        login_host=_LOGIN_HOST,
        graph_host=_GRAPH_HOST,
        graph_prefix=_GRAPH_PREFIX.encode("ascii") + b"/",
        download_suffixes=_DOWNLOAD_SUFFIXES,
    )


def test_exchange_mail_messages_list_allowed_with_minimal_select() -> None:
    sel = m365_app_only_auth.GRAPH_MAIL_MESSAGES_SELECT
    path = (
        f"https://{_GRAPH_HOST}{_GRAPH_PREFIX}/users/{_USER_GUID}/messages"
        f"?$select={sel}&$top=25"
    )
    assert _check_url(path) is None


def test_exchange_mail_messages_list_refuses_subject_in_select() -> None:
    path = (
        f"https://{_GRAPH_HOST}{_GRAPH_PREFIX}/users/{_USER_GUID}/messages"
        "?$select=id,subject,body&$top=25"
    )
    assert _check_url(path) == _REFUSAL


def test_exchange_mail_attachments_and_value_routes_allowed() -> None:
    base = f"https://{_GRAPH_HOST}{_GRAPH_PREFIX}/users/{_USER_GUID}/messages/{_MSG_ID}"
    assert _check_url(f"{base}/attachments") is None
    assert _check_url(f"{base}/attachments/{_ATT_ID}/$value") is None


def test_exchange_mail_sendmail_fragment_on_structural_route_is_refused() -> None:
    path = f"/users/{_USER_GUID}/messages/sendMail"
    assert _check(path) == _REFUSAL
