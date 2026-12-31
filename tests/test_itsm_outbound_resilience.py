"""ITSM sync resilience: Jira Cloud search, failure isolation, ambiguous create (#2487).

Fakes only: the HTTP attempt is scripted in memory and no ticketing service is contacted.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from config.loader import normalize_config
from core import itsm_outbound
from core.database import LocalDBManager
from core.findings_common import collect_session_findings
from core.itsm_outbound import _jira_find_by_fingerprint, process_itsm_for_session
from core.licensing.guard import reset_license_guard_for_tests
from tests.governance_fixtures import SESSION_NEW, no_sleep, seed_two_sessions

TOKEN_ENV = "API_TEST_RESILIENCE_TOKEN"
USER_ENV = "API_TEST_RESILIENCE_USER"
PRINCIPAL = "integration@example.test"
SNOW_SYS_ID = "a" * 32

Reply = tuple[int, dict[str, Any]]


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    reset_license_guard_for_tests()
    monkeypatch.setenv(TOKEN_ENV, "synthetic-token")
    monkeypatch.setenv(USER_ENV, PRINCIPAL)
    yield
    reset_license_guard_for_tests()


@pytest.fixture
def db(tmp_path) -> Iterator[LocalDBManager]:
    path = str(tmp_path / "audit.db")
    seed_two_sessions(path)
    mgr = LocalDBManager(path)
    yield mgr
    mgr.dispose()


class _FakeTransport:
    """Replaces ``_attempt``; ``reply`` may return (status, doc) or raise."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        reply: Callable[[str, str, dict[str, Any]], Reply],
    ) -> None:
        self.calls: list[tuple[str, str]] = []
        self._reply = reply
        monkeypatch.setattr(itsm_outbound, "_attempt", self._attempt)

    def _attempt(
        self,
        _settings: dict[str, Any],
        _parsed: Any,
        _ips: list[str],
        *,
        method: str,
        path: str,
        body: bytes,
        headers: dict[str, str],
    ) -> tuple[int, bytes]:
        self.calls.append((method, path))
        status, doc = self._reply(method, path, json.loads(body) if body else {})
        return status, json.dumps(doc).encode()

    def count(self, method: str, suffix: str) -> int:
        return sum(1 for m, p in self.calls if m == method and p.endswith(suffix))


def _config(tmp_path, provider: str = "jira", **extra: object) -> dict[str, Any]:
    block: dict[str, Any] = {
        "enabled": True,
        "provider": provider,
        "base_url": "http://127.0.0.1:9",
        "allow_private_networks": True,
        "findings_scope": "all",
        "on_duplicate": "comment",
        "auth_env": TOKEN_ENV,
        "user_env": USER_ENV,
        **extra,
    }
    if provider == "jira":
        block["project_key"] = "SEC"
    return normalize_config(
        {
            "targets": [],
            "sqlite_path": str(tmp_path / "audit.db"),
            "licensing": {"mode": "open", "effective_tier": "pro_plus"},
            "notifications": {"enabled": True, "itsm": block},
        }
    )


def _find_settings(base_url: str) -> dict[str, Any]:
    return {
        "provider": "jira",
        "base_url": base_url,
        "project_key": "SEC",
        "auth_env": TOKEN_ENV,
        "user_env": USER_ENV,
        "auth_scheme": "Basic",
        "timeout_seconds": 1,
        "max_attempts": 1,
    }


def _jira_hit(key: str) -> dict[str, Any]:
    return {
        "issues": [{"key": key, "fields": {"reporter": {"emailAddress": PRINCIPAL}}}]
    }


# --- Jira search endpoint ---------------------------------------------------


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://acme.atlassian.net", "/rest/api/3/search/jql"),
        (
            "https://api.atlassian.com/ex/jira/cloud-id",
            "/ex/jira/cloud-id/rest/api/3/search/jql",
        ),
        ("https://jira.example.test/jira", "/jira/rest/api/3/search"),
        ("https://atlassian.net.example.test", "/rest/api/3/search"),
    ],
)
def test_jira_search_endpoint_follows_deployment(monkeypatch, base_url, expected):
    fake = _FakeTransport(monkeypatch, lambda *_a: (200, _jira_hit("SEC-7")))

    ref = _jira_find_by_fingerprint(
        _find_settings(base_url), ["127.0.0.1"], "f" * 64, no_sleep()
    )

    assert ref == "SEC-7"
    assert fake.calls == [("POST", expected)]


def test_jira_search_gone_falls_back_to_enhanced_search(monkeypatch):
    """A Cloud site behind a custom domain answers 410 on the removed endpoint."""

    def reply(_method: str, path: str, _doc: dict[str, Any]) -> Reply:
        return (200, _jira_hit("SEC-8")) if path.endswith("/jql") else (410, {})

    fake = _FakeTransport(monkeypatch, reply)
    ref = _jira_find_by_fingerprint(
        _find_settings("https://jira.example.test"),
        ["127.0.0.1"],
        "f" * 64,
        no_sleep(),
    )

    assert ref == "SEC-8"
    assert [p for _m, p in fake.calls] == [
        "/rest/api/3/search",
        "/rest/api/3/search/jql",
    ]


# --- Failure isolation ------------------------------------------------------


def test_failed_search_affects_only_its_finding(db, tmp_path, monkeypatch):
    records, _ = collect_session_findings(db, SESSION_NEW)
    assert len(records) >= 2
    bad = records[0].fingerprint()

    def reply(_method: str, path: str, doc: dict[str, Any]) -> Reply:
        if path.endswith("/search"):
            return (400, {}) if bad in doc["jql"] else (200, {"issues": []})
        return 201, {"key": "SEC-42"}

    fake = _FakeTransport(monkeypatch, reply)
    res = process_itsm_for_session(_config(tmp_path), db, SESSION_NEW, sleep=no_sleep())

    assert (res.status, res.failed, res.created) == ("partial", 1, len(records) - 1)
    # Without a duplicate check the finding is not ticketed blindly.
    assert fake.count("POST", "/issue") == len(records) - 1
    # One search per finding is enough before opening its ticket.
    assert sum(p.endswith("/search") for _, p in fake.calls) == len(records)


def test_search_outage_stops_early_and_counts_every_finding(db, tmp_path, monkeypatch):
    records, _ = collect_session_findings(db, SESSION_NEW)
    monkeypatch.setattr(itsm_outbound, "_MAX_CONSECUTIVE_SEARCH_FAILURES", 1)
    fake = _FakeTransport(monkeypatch, lambda *_a: (400, {}))

    res = process_itsm_for_session(_config(tmp_path), db, SESSION_NEW, sleep=no_sleep())

    assert (res.status, res.failed) == ("failed", len(records))
    assert len(fake.calls) == 1


# --- Ambiguous create -------------------------------------------------------


def _raise_timeout() -> Reply:
    raise TimeoutError


def _raise_dropped() -> Reply:
    raise ConnectionResetError


AMBIGUOUS = [
    pytest.param(_raise_timeout, id="timeout"),
    pytest.param(_raise_dropped, id="connection-dropped"),
    pytest.param(lambda: (504, {}), id="gateway-timeout"),
]


@pytest.mark.parametrize("outcome", AMBIGUOUS)
@pytest.mark.parametrize("provider", ["jira", "servicenow"])
def test_ambiguous_create_is_not_sent_again(
    db, tmp_path, monkeypatch, provider, outcome
):
    create = "/issue" if provider == "jira" else "/incident"

    def reply(method: str, path: str, _doc: dict[str, Any]) -> Reply:
        if method == "POST" and path.endswith(create):
            return outcome()
        return 200, {"issues": [], "result": []}

    fake = _FakeTransport(monkeypatch, reply)
    res = process_itsm_for_session(
        _config(tmp_path, provider, max_findings=1), db, SESSION_NEW, sleep=no_sleep()
    )

    assert fake.count("POST", create) == 1
    assert (res.created, res.failed) == (0, 1)


def test_ambiguous_create_links_the_ticket_the_service_did_open(
    db, tmp_path, monkeypatch
):
    opened: list[str] = []

    def reply(_method: str, path: str, _doc: dict[str, Any]) -> Reply:
        if path.endswith("/issue"):
            opened.append("SEC-77")
            raise TimeoutError
        if path.endswith("/search"):
            return 200, _jira_hit("SEC-77") if opened else {"issues": []}
        return 201, {"id": "1"}

    fake = _FakeTransport(monkeypatch, reply)
    cfg = _config(tmp_path, max_findings=1)
    res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
    again = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())

    assert (res.created, res.failed) == (1, 0)
    assert (again.created, again.commented) == (0, 1)
    assert opened == ["SEC-77"]
    assert fake.count("POST", "/SEC-77/comment") == 1


def test_rate_limited_create_is_still_retried(db, tmp_path, monkeypatch):
    answers = iter([(429, {}), (201, {"key": "SEC-42"})])

    def reply(_method: str, path: str, _doc: dict[str, Any]) -> Reply:
        return next(answers) if path.endswith("/issue") else (200, {"issues": []})

    fake = _FakeTransport(monkeypatch, reply)
    res = process_itsm_for_session(
        _config(tmp_path, max_findings=1), db, SESSION_NEW, sleep=no_sleep()
    )

    assert (res.created, res.failed) == (1, 0)
    assert fake.count("POST", "/issue") == 2


def test_create_that_never_left_is_still_retried(monkeypatch):
    """No connection means no request was sent, so a retry cannot duplicate."""
    attempts: list[int] = []

    def refuse(*_a: object) -> Any:
        attempts.append(1)
        raise ConnectionRefusedError

    monkeypatch.setattr(itsm_outbound, "_connect_pinned", refuse)
    records_settings = {
        **_find_settings("http://127.0.0.1:9"),
        "issue_type": "Task",
        "max_attempts": 3,
    }
    from core.findings_common import FindingRecord

    rec = FindingRecord(
        kind="database",
        target="crm-db",
        sensitivity="HIGH",
        pattern="LGPD_CPF",
        norm_tag="",
        schema="public",
        table="users",
        column="cpf",
        path=None,
        file_name=None,
        key=("crm-db", "public", "users", "cpf", "LGPD_CPF"),
    )
    with pytest.raises(itsm_outbound.ItsmOutboundError, match="^connection error$"):
        itsm_outbound._jira_create(
            records_settings,
            ["127.0.0.1"],
            summary="s",
            description="d",
            rec=rec,
            sleep=no_sleep(),
        )
    assert len(attempts) == 3


# --- max_findings cut -------------------------------------------------------


def test_max_findings_cut_is_reported_as_partial(db, tmp_path, monkeypatch):
    records, _ = collect_session_findings(db, SESSION_NEW)

    def reply(_method: str, path: str, _doc: dict[str, Any]) -> Reply:
        if path.endswith("/search"):
            return 200, {"issues": []}
        return 201, {"key": "SEC-42"}

    _FakeTransport(monkeypatch, reply)
    cut = process_itsm_for_session(
        _config(tmp_path, max_findings=1), db, SESSION_NEW, sleep=no_sleep()
    )
    whole = process_itsm_for_session(
        _config(tmp_path, max_findings=len(records)),
        db,
        SESSION_NEW,
        sleep=no_sleep(),
    )

    assert (cut.status, cut.ok) == ("partial", False)
    assert cut.truncated == len(records) - 1
    assert f"truncated={len(records) - 1}" in cut.detail
    assert (whole.status, whole.truncated) == ("sent", 0)
