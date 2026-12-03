"""Adversarial-review regressions A1 + A2 of PR #2453 (scope enumeration).

A1 (completeness): an anomalous ``@odata.nextLink`` during group-members
enumeration must end the target with an explicit failure; it must never leave
the scan silently incomplete.

A2 (public contract): ``list_scope()`` must work in app-only mode and return the
users' entries, on the same per-user path ``run()`` uses (design T8.4 quotes
``list_scope()`` for acceptance).

The fixes for both were already in the working tree from the earlier agent's
partial work; these tests lock them (see the PR for the TDD-order note).
Simulated tenant only; no network, no real credential.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A
from tests.m365_fake_graph import TEST_CLIENT_ID, install_fake_dns
from tests.m365_fake_graph_app_only import (
    Credentials,
    FakeTenant,
    UserSpec,
    group_member,
    make_credentials,
)

_TWO_USERS = {
    A.U1: UserSpec({"a.txt": A.CPF_TXT}),
    A.U2: UserSpec({"b.txt": A.CPF_TXT}),
}


def test_adv_A1_anomalous_members_nextLink_ends_target_with_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A paginated members answer whose nextLink points elsewhere is a failure."""
    creds = make_credentials(tmp_path / "creds")

    class BadNextLink(FakeTenant):
        def _members(self, request: httpx.Request, group_id: str) -> httpx.Response:
            resp = super()._members(request, group_id)
            body = resp.json()
            if "@odata.nextLink" in body:
                body["@odata.nextLink"] = "https://other.invalid/v1.0/x"
            return httpx.Response(200, json=body)

    members = {A.GROUP: [group_member(A.U1), group_member(A.U2)]}
    fake = BadNextLink(creds, TEST_CLIENT_ID, _TWO_USERS, members, members_page_size=1)
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds),
        source="group",
        user_ids=None,
        group_id=A.GROUP,
    )
    out = A.scan(fake, target)

    details = A.failure_details(out.db, "scope_violation")
    assert details and any("users.group_id" in d for d in details), out.db.failures
    # nothing is reported as scanned: the enumeration never completed
    assert A.paths(out.db) == set(), out.db.findings


def test_adv_A2_list_scope_app_only_returns_user_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``list_scope()`` in app-only mode lists both users' files (no scope_violation)."""
    creds = make_credentials(tmp_path / "creds")
    fake = FakeTenant(creds, TEST_CLIENT_ID, _TWO_USERS)
    install_fake_dns(monkeypatch, fake)
    conn, _db, _clock, _stream = A._build(fake, A.make_app_only_target(creds))

    entries = conn.list_scope()

    display = {e.display_path for e in entries}
    assert f"onedrive:users/{A.U1}/a.txt" in display, display
    assert f"onedrive:users/{A.U2}/b.txt" in display, display


@pytest.mark.parametrize(
    "tail",
    [
        "/users/u/drive/items/abc%2f..%2fx/children",
        "/users/u/drive/items/abc%2F..%2Fx/children",
        "/users/u/drive/items/abc%5c..%5cx/children",
        "/users/u/drive/items/abc%5C..%5Cx/children",
    ],
)
def test_adv_safe_next_link_refuses_encoded_separators(tail: str) -> None:
    """Parecer adversarial do PR #2453: an encoded path separator in a nextLink
    path is refused, like an encoded dot already is."""
    from connectors.sharepoint_online_connector import _safe_next_link

    link = f"https://graph.microsoft.com/v1.0{tail}?$skiptoken=1"
    assert _safe_next_link(link, "graph.microsoft.com", b"/v1.0/") is None


def test_adv_safe_next_link_keeps_plain_link() -> None:
    """Control: a nextLink under the Graph base URL is still followed."""
    from connectors.sharepoint_online_connector import _safe_next_link

    link = (
        "https://graph.microsoft.com/v1.0/users/u/drive/items/abc/children?$skiptoken=1"
    )
    assert _safe_next_link(link, "graph.microsoft.com", b"/v1.0/") is not None


def test_adv_members_nextLink_with_encoded_separator_ends_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end: such a members nextLink ends the target with scope_violation."""
    creds = make_credentials(tmp_path / "creds")

    class EncodedSeparator(FakeTenant):
        def _members(self, request: httpx.Request, group_id: str) -> httpx.Response:
            resp = super()._members(request, group_id)
            body = resp.json()
            if "@odata.nextLink" in body:
                body["@odata.nextLink"] = (
                    f"https://graph.microsoft.com/v1.0/groups/{group_id}%2fx/members"
                    "?$skiptoken=1"
                )
            return httpx.Response(200, json=body)

    members = {A.GROUP: [group_member(A.U1), group_member(A.U2)]}
    fake = EncodedSeparator(
        creds, TEST_CLIENT_ID, _TWO_USERS, members, members_page_size=1
    )
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds),
        source="group",
        user_ids=None,
        group_id=A.GROUP,
    )
    out = A.scan(fake, target)

    details = A.failure_details(out.db, "scope_violation")
    assert details and any("users.group_id" in d for d in details), out.db.failures
    assert A.paths(out.db) == set(), out.db.findings


_SAFETY_STOP = 50


def _guid(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-{n:012x}"


def _group_target(creds: Credentials, **users: object) -> dict[str, object]:
    return A.with_users(
        A.make_app_only_target(creds),
        source="group",
        user_ids=None,
        group_id=A.GROUP,
        **users,
    )


def test_DT8_4_22_group_over_max_users_fails_before_any_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DT8.4-22 (review B4): more members than ``max_users`` -> ``config_error``,
    no request to any drive, and no members page read after the limit is passed."""
    creds = make_credentials(tmp_path / "creds")
    members = {A.GROUP: [group_member(_guid(i)) for i in range(1, 11)]}
    fake = FakeTenant(creds, TEST_CLIENT_ID, _TWO_USERS, members, members_page_size=2)
    install_fake_dns(monkeypatch, fake)

    out = A.scan(fake, _group_target(creds, max_users=3))

    details = A.failure_details(out.db, "config_error")
    assert details == ["the group has more users than users.max_users"], out.db.failures
    assert fake.drive_guids_requested() == set()
    # 4 members are known after page 2, so page 3 is never asked for
    assert len(fake.requests_citing("/members")) == 2, fake.requests_citing("/members")


def test_B4_members_pagination_bounded_by_max_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review B4: an endless members listing (always a fresh nextLink) stops at
    ``max_pages_per_folder`` pages with an explicit failure."""
    creds = make_credentials(tmp_path / "creds")

    class Endless(FakeTenant):
        def _members(self, request: httpx.Request, group_id: str) -> httpx.Response:
            n = int(dict(request.url.params).get("$skiptoken", "0")) + 1
            body: dict[str, object] = {"value": [group_member(_guid(n))]}
            if n < _SAFETY_STOP:  # keeps a red run finite; the bound is far lower
                body["@odata.nextLink"] = (
                    f"https://graph.microsoft.com/v1.0/groups/{group_id}/members"
                    f"?$skiptoken={n}"
                )
            return httpx.Response(200, json=body)

    fake = Endless(creds, TEST_CLIENT_ID, _TWO_USERS, {A.GROUP: []})
    install_fake_dns(monkeypatch, fake)
    target = {**_group_target(creds, max_users=100_000), "max_pages_per_folder": 3}

    out = A.scan(fake, target)

    details = A.failure_details(out.db, "scope_violation")
    assert details and any("users.group_id" in d for d in details), out.db.failures
    assert len(fake.requests_citing("/members")) == 3, fake.requests_citing("/members")
    assert fake.drive_guids_requested() == set()


def test_B4_empty_members_page_with_nextLink_is_a_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review B4: an empty members page that still carries a nextLink ends the
    target with ``scope_violation`` at once."""
    creds = make_credentials(tmp_path / "creds")

    class EmptyPages(FakeTenant):
        def _members(self, request: httpx.Request, group_id: str) -> httpx.Response:
            n = int(dict(request.url.params).get("$skiptoken", "0")) + 1
            body: dict[str, object] = {"value": []}
            if n < _SAFETY_STOP:  # keeps a red run finite
                body["@odata.nextLink"] = (
                    f"https://graph.microsoft.com/v1.0/groups/{group_id}/members"
                    f"?$skiptoken={n}"
                )
            return httpx.Response(200, json=body)

    fake = EmptyPages(creds, TEST_CLIENT_ID, _TWO_USERS, {A.GROUP: []})
    install_fake_dns(monkeypatch, fake)

    out = A.scan(fake, _group_target(creds))

    details = A.failure_details(out.db, "scope_violation")
    assert details and any("users.group_id" in d for d in details), out.db.failures
    assert len(fake.requests_citing("/members")) == 1, fake.requests_citing("/members")
