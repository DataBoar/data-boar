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
    make_credentials,
)
from tests.m365_fake_graph import TEST_CLIENT_ID
from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A


@pytest.fixture()
def creds(tmp_path):
    return make_credentials(tmp_path / "creds")


def test_group_members_missing_value_fails_target(monkeypatch, creds):
    """200 with no 'value' key must fail the target, not yield empty list."""

    class MembersOverrideTenant(FakeTenant):
        def _handle(self, request):
            if request.url.path.endswith("/groups/valid-group/members"):
                return httpx.Response(200, json={"@odata.context": "..."})
            return super()._handle(request)

    from tests.m365_fake_graph import install_fake_dns

    fake = MembersOverrideTenant(
        creds, TEST_CLIENT_ID, {"u1": type("S", (), {"tree": {}})()}, {}
    )
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id="valid-group"
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert any(r == "scope_violation" for _, r, _ in db.failures), db.failures


def test_group_members_non_list_value_fails_target(monkeypatch, creds):
    """200 with 'value' as a string must fail the target."""

    class MembersOverrideTenant(FakeTenant):
        def _handle(self, request):
            if request.url.path.endswith("/groups/valid-group/members"):
                return httpx.Response(
                    200, json={"value": "this-is-a-string", "@odata.context": "..."}
                )
            return super()._handle(request)

    from tests.m365_fake_graph import install_fake_dns

    fake = MembersOverrideTenant(
        creds, TEST_CLIENT_ID, {"u1": type("S", (), {"tree": {}})()}, {}
    )
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id="valid-group"
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert any(r == "scope_violation" for _, r, _ in db.failures), db.failures


def test_group_members_value_dict_fails_target(monkeypatch, creds):
    """200 with 'value' as a dict must fail the target."""

    class MembersOverrideTenant(FakeTenant):
        def _handle(self, request):
            if request.url.path.endswith("/groups/valid-group/members"):
                return httpx.Response(
                    200, json={"value": {"some": "object"}, "@odata.context": "..."}
                )
            return super()._handle(request)

    from tests.m365_fake_graph import install_fake_dns

    fake = MembersOverrideTenant(
        creds, TEST_CLIENT_ID, {"u1": type("S", (), {"tree": {}})()}, {}
    )
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id="valid-group"
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert any(r == "scope_violation" for _, r, _ in db.failures), db.failures


def test_group_members_empty_list_succeeds(monkeypatch, creds):
    """200 with 'value': [] is valid — zero members, not a violation."""

    class MembersOverrideTenant(FakeTenant):
        def _handle(self, request):
            if request.url.path.endswith("/groups/valid-group/members"):
                return httpx.Response(200, json={"value": [], "@odata.context": "..."})
            return super()._handle(request)

    from tests.m365_fake_graph import install_fake_dns

    fake = MembersOverrideTenant(
        creds, TEST_CLIENT_ID, {"u1": type("S", (), {"tree": {}})()}, {}
    )
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id="valid-group"
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert not any(r == "scope_violation" for _, r, _ in db.failures), db.failures


def test_group_members_normal_list_succeeds(monkeypatch, creds):
    """200 with normal list of users succeeds (regression guard)."""
    from tests.m365_fake_graph import install_fake_dns

    fake = FakeTenant(creds, TEST_CLIENT_ID, {"u1": type("S", (), {"tree": {}})()}, {})
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(
        A.make_app_only_target(creds), source="group", group_id="valid-group"
    )
    conn, db, _clock, _stream = A._build(fake, target)
    conn.run()
    assert not any(r == "scope_violation" for _, r, _ in db.failures), db.failures
