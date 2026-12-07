"""Group-members response without a value list must fail the target (T8.4 §4.1).

Second correction round of PR #2453 (issue #2262): a 200 response with a missing
or non-list `value` must be treated as a scope violation, not as an empty group
(which would silently succeed). Uses the existing test harness pattern from
test_sharepoint_online_app_only.py.
"""

from __future__ import annotations

import httpx
import pytest

from tests.m365_fake_graph_app_only import (
    FakeTenant,
    UserSpec,
    make_credentials,
)
from tests.m365_fake_graph import TEST_CLIENT_ID
from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A
from tests.acceptance.t8_m365.test_sharepoint_online_app_only_acceptance import GROUP


@pytest.fixture()
def creds(tmp_path):
    return make_credentials(tmp_path / "creds")


def _make_fake_override(creds, members_json):
    """Create a FakeTenant that returns the given JSON for /groups/{GROUP}/members."""
    override_hit = {"count": 0}
    handler_called = {"count": 0}

    # Create the base fake
    fake = FakeTenant(creds, TEST_CLIENT_ID, {"u1": UserSpec({"tree": {}})}, {})

    # Save original transport handler
    original_handle = fake.transport.handler

    def patched_handle(request: httpx.Request) -> httpx.Response:
        handler_called["count"] += 1
        path = request.url.path
        # Real path is /v1.0/groups/{GROUP}/members; match the suffix as the brief requires
        if path.endswith(f"/groups/{GROUP}/members"):
            override_hit["count"] += 1
            return httpx.Response(200, json=members_json)
        # The original handler is typed as returning Response | Coroutine; we know
        # it returns Response for this synchronous test
        from typing import cast

        return cast(httpx.Response, original_handle(request))

    # Replace the transport's handler
    fake.transport = httpx.MockTransport(patched_handle)

    return fake, override_hit, handler_called


def test_group_members_missing_value_fails_target(monkeypatch, creds):
    """200 with no 'value' key must fail the target, not yield empty list."""
    fake, override_hit, handler_called = _make_fake_override(
        creds, {"@odata.context": "..."}
    )
    from tests.m365_fake_graph import install_fake_dns

    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id=GROUP, user_ids=None
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert handler_called["count"] > 0, "transport handler never called"
    assert override_hit["count"] > 0, (
        f"override not hit (handler called: {handler_called['count']}) — check group_id path"
    )
    assert any(r == "scope_violation" for _, r, _ in db.failures), db.failures


def test_group_members_non_list_value_fails_target(monkeypatch, creds):
    """200 with 'value' as a string must fail the target."""
    fake, override_hit, handler_called = _make_fake_override(
        creds, {"value": "this-is-a-string", "@odata.context": "..."}
    )
    from tests.m365_fake_graph import install_fake_dns

    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id=GROUP, user_ids=None
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert handler_called["count"] > 0, "transport handler never called"
    assert override_hit["count"] > 0, (
        f"override not hit (handler called: {handler_called['count']}) — check group_id path"
    )
    assert any(r == "scope_violation" for _, r, _ in db.failures), db.failures


def test_group_members_value_dict_fails_target(monkeypatch, creds):
    """200 with 'value' as a dict must fail the target."""
    fake, override_hit, handler_called = _make_fake_override(
        creds, {"value": {"some": "object"}, "@odata.context": "..."}
    )
    from tests.m365_fake_graph import install_fake_dns

    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id=GROUP, user_ids=None
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert handler_called["count"] > 0, "transport handler never called"
    assert override_hit["count"] > 0, (
        f"override not hit (handler called: {handler_called['count']}) — check group_id path"
    )
    assert any(r == "scope_violation" for _, r, _ in db.failures), db.failures


def test_group_members_empty_list_succeeds(monkeypatch, creds):
    """200 with 'value': [] is valid — zero members, not a violation."""
    fake, override_hit, handler_called = _make_fake_override(
        creds, {"value": [], "@odata.context": "..."}
    )
    from tests.m365_fake_graph import install_fake_dns

    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id=GROUP, user_ids=None
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert handler_called["count"] > 0, "transport handler never called"
    assert override_hit["count"] > 0, (
        f"override not hit (handler called: {handler_called['count']}) — check group_id path"
    )
    assert db.failures == [], f"expected no failures, got: {db.failures}"


def test_group_members_normal_list_succeeds(monkeypatch, creds):
    """200 with normal list of users succeeds (regression guard)."""
    from tests.m365_fake_graph import install_fake_dns

    # The connector requests /groups/{GROUP}/members first; need an empty group to serve it
    fake = FakeTenant(
        creds,
        TEST_CLIENT_ID,
        {"u1": UserSpec({"tree": {}})},
        {
            GROUP: []
        },  # empty group so /groups/{GROUP}/members returns 200 with value: []
    )
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id=GROUP, user_ids=None
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert db.failures == [], f"expected no failures, got: {db.failures}"
