"""ITSM outbound (Jira / ServiceNow) contract tests — issue #2487 S3."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from config.loader import normalize_config, normalize_itsm
from core.database import LocalDBManager
from core.findings_common import collect_session_findings
from core.itsm_outbound import (
    ITSM_FEATURE,
    build_finding_summary,
    process_itsm_for_session,
    itsm_settings,
)
from core.licensing.guard import reset_license_guard_for_tests
from tests.governance_fixtures import SESSION_NEW, no_sleep, seed_two_sessions

JIRA_TOKEN_ENV = "API_TEST_JIRA_TOKEN"
JIRA_USER_ENV = "API_TEST_JIRA_USER"
SNOW_TOKEN_ENV = "API_TEST_SNOW_TOKEN"
SNOW_USER_ENV = "API_TEST_SNOW_USER"


class _RecordingITSMServer:
    def __init__(
        self,
        *,
        mode: str,
        flaky_first_jira_create: bool = False,
        path_prefix: str = "",
        comment_404_on_keys: frozenset[str] | None = None,
        jira_search_hits: dict[str, str] | None = None,
    ) -> None:
        self.mode = mode
        self.flaky_first_jira_create = flaky_first_jira_create
        self.path_prefix = path_prefix.rstrip("/")
        self.comment_404_on_keys = comment_404_on_keys or frozenset()
        self.jira_search_hits = jira_search_hits or {}
        self._jira_create_count = 0
        self.requests: list[dict] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _read_body(self) -> bytes:
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def do_POST(self) -> None:  # noqa: N802
                body = self._read_body()
                owner.requests.append(
                    {
                        "method": "POST",
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                issue_path = (
                    f"{owner.path_prefix}/rest/api/3/issue"
                    if owner.path_prefix
                    else "/rest/api/3/issue"
                )
                search_path = (
                    f"{owner.path_prefix}/rest/api/3/search"
                    if owner.path_prefix
                    else "/rest/api/3/search"
                )
                if owner.mode == "jira" and self.path == search_path:
                    req = json.loads(body) if body else {}
                    jql = str(req.get("jql") or "")
                    key = owner.jira_search_hits.get(jql)
                    if key:
                        payload = json.dumps(
                            {"issues": [{"key": key, "fields": {}}]}
                        ).encode()
                        self.send_response(200)
                    else:
                        payload = json.dumps({"issues": []}).encode()
                        self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if owner.mode == "jira" and self.path == issue_path:
                    owner._jira_create_count += 1
                    if owner.flaky_first_jira_create and owner._jira_create_count == 1:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html")
                        self.end_headers()
                        self.wfile.write(b"<html>not json</html>")
                        return
                    payload = json.dumps({"id": "10001", "key": "SEC-42"}).encode()
                    self.send_response(201)
                elif (
                    owner.mode == "jira"
                    and "/rest/api/3/issue/" in self.path
                    and self.path.endswith("/comment")
                ):
                    issue_key = self.path.rsplit("/", 2)[-2]
                    if issue_key in owner.comment_404_on_keys:
                        self.send_response(404)
                        payload = b""
                    else:
                        payload = json.dumps({"id": "20001"}).encode()
                        self.send_response(201)
                elif owner.mode == "snow" and self.path == (
                    f"{owner.path_prefix}/api/now/table/incident"
                    if owner.path_prefix
                    else "/api/now/table/incident"
                ):
                    payload = json.dumps(
                        {
                            "result": {
                                "sys_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                                "number": "INC0009001",
                            }
                        }
                    ).encode()
                    self.send_response(201)
                else:
                    self.send_response(404)
                    payload = b""
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

            def do_PATCH(self) -> None:  # noqa: N802
                body = self._read_body()
                owner.requests.append(
                    {
                        "method": "PATCH",
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                if owner.mode == "snow" and "/api/now/table/incident/" in self.path:
                    self.send_response(200)
                    payload = json.dumps({"result": {}}).encode()
                else:
                    self.send_response(404)
                    payload = b""
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _RecordingITSMServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        root = f"http://127.0.0.1:{self.port}"
        return f"{root}{self.path_prefix}" if self.path_prefix else root

    def json_bodies(self) -> list[dict]:
        out: list[dict] = []
        for req in self.requests:
            if req["body"]:
                out.append(json.loads(req["body"]))
        return out


@pytest.fixture(autouse=True)
def _env_and_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    reset_license_guard_for_tests()
    for name in (
        JIRA_TOKEN_ENV,
        JIRA_USER_ENV,
        SNOW_TOKEN_ENV,
        SNOW_USER_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    yield
    reset_license_guard_for_tests()


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "audit.db")
    seed_two_sessions(path)
    mgr = LocalDBManager(path)
    yield mgr
    mgr.dispose()


def itsm_config(tmp_path, provider: str, base_url: str, **extra: object) -> dict:
    licensing = {"mode": "open", "effective_tier": "pro_plus"}
    block: dict = {
        "enabled": True,
        "provider": provider,
        "base_url": base_url,
        "allow_private_networks": True,
        "findings_scope": "new",
        "on_duplicate": "comment",
        **extra,
    }
    if provider == "jira":
        block.setdefault("auth_env", JIRA_TOKEN_ENV)
        block.setdefault("user_env", JIRA_USER_ENV)
        block.setdefault("project_key", "SEC")
        block.setdefault("issue_type", "Task")
    else:
        block.setdefault("auth_env", SNOW_TOKEN_ENV)
        block.setdefault("user_env", SNOW_USER_ENV)
    return normalize_config(
        {
            "targets": [],
            "sqlite_path": str(tmp_path / "audit.db"),
            "licensing": licensing,
            "notifications": {"enabled": True, "itsm": block},
        }
    )


def test_normalize_itsm_default_off():
    out = normalize_itsm(None)
    assert out["enabled"] is False
    assert out["provider"] == "jira"


def test_jira_creates_issue_for_new_findings(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "synthetic-token-value")
        monkeypatch.setenv(JIRA_USER_ENV, "operator@example.test")
        cfg = itsm_config(tmp_path, "jira", srv.base_url)
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        assert res.channel == "jira"
        creates = [r for r in srv.requests if r["path"] == "/rest/api/3/issue"]
        assert creates
        body = json.loads(creates[0]["body"])
        summary = body["fields"]["summary"]
        assert "123.456.789-09" not in summary
        assert "LGPD_CPF" in summary or "cpf" in summary.lower() or "HIGH" in summary
        auth = creates[0]["headers"].get("authorization", "")
        assert "synthetic-token-value" not in auth


def test_servicenow_creates_incident(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="snow") as srv:
        monkeypatch.setenv(SNOW_TOKEN_ENV, "snow-secret-token")
        monkeypatch.setenv(SNOW_USER_ENV, "snow_user")
        cfg = itsm_config(tmp_path, "servicenow", srv.base_url)
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        assert res.channel == "servicenow"
        posts = [r for r in srv.requests if r["path"] == "/api/now/table/incident"]
        assert posts
        body = json.loads(posts[0]["body"])
        assert "short_description" in body
        assert "snow-secret-token" not in json.dumps(body)


def test_dedupe_comments_instead_of_second_create(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-a")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(
            tmp_path, "jira", srv.base_url, on_duplicate="comment", findings_scope="all"
        )
        res1 = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res1.ok, res1.detail
        creates_after_first = sum(
            1 for r in srv.requests if r["path"] == "/rest/api/3/issue"
        )
        res2 = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res2.ok, res2.detail
        creates_after_second = sum(
            1 for r in srv.requests if r["path"] == "/rest/api/3/issue"
        )
        assert creates_after_second == creates_after_first
        comments = [
            r
            for r in srv.requests
            if r["path"].startswith("/rest/api/3/issue/")
            and r["path"].endswith("/comment")
        ]
        assert comments


def test_dedupe_skip_on_duplicate(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-b")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(
            tmp_path, "jira", srv.base_url, on_duplicate="skip", findings_scope="all"
        )
        assert process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep()).ok
        count_after_first = len(srv.requests)
        res2 = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res2.ok
        assert len(srv.requests) == count_after_first


def test_build_finding_summary_metadata_only():
    from core.findings_common import FindingRecord

    rec = FindingRecord(
        kind="database",
        target="crm-db",
        sensitivity="HIGH",
        pattern="LGPD_CPF",
        norm_tag="LGPD Art. 5(II)",
        schema="public",
        table="users",
        column="cpf",
        path=None,
        file_name=None,
        key=("crm-db", "public", "users", "cpf", "LGPD_CPF"),
    )
    summary, description = build_finding_summary(rec, session_id="sess-1")
    blob = f"{summary}\n{description}"
    assert "123.456.789-09" not in blob
    assert "sample_value" not in blob.lower()
    assert "LGPD_CPF" in blob
    assert "HIGH" in blob
    assert "sess-1" in blob


def test_itsm_disabled_by_default(db):
    cfg = normalize_config({"targets": [], "notifications": {"enabled": False}})
    assert itsm_settings(cfg) is None
    res = process_itsm_for_session(cfg, db, SESSION_NEW)
    assert res.status == "skipped"


def test_itsm_tier_blocked(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-c")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        licensing = {"mode": "open", "effective_tier": "free"}
        block = normalize_itsm(
            {
                "enabled": True,
                "provider": "jira",
                "base_url": srv.base_url,
                "auth_env": JIRA_TOKEN_ENV,
                "user_env": JIRA_USER_ENV,
                "project_key": "SEC",
                "allow_private_networks": True,
            }
        )
        cfg = normalize_config(
            {
                "targets": [],
                "sqlite_path": str(tmp_path / "audit.db"),
                "licensing": licensing,
                "notifications": {"enabled": True, "itsm": block},
            }
        )
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.status == "skipped"
        assert res.detail == "feature tier blocked"
        assert not srv.requests


def test_logs_never_contain_token(db, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    secret = "x" * 32
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, secret)
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(tmp_path, "jira", srv.base_url)
        process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
    assert secret not in caplog.text


def test_feature_key_matches_siem_push():
    assert ITSM_FEATURE == "findings_siem_push"


def test_jira_invalid_json_on_create_does_not_abort_whole_session(
    db, tmp_path, monkeypatch
):
    with _RecordingITSMServer(mode="jira", flaky_first_jira_create=True) as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-invalid-json")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(
            tmp_path, "jira", srv.base_url, findings_scope="all", max_findings=10
        )
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        creates = [r for r in srv.requests if r["path"] == "/rest/api/3/issue"]
        assert len(creates) >= 2
        assert res.failed >= 1
        assert res.created >= 1
        assert res.status == "partial"
        assert res.ok is False


def test_jira_create_sets_data_boar_fingerprint_label(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-label")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(tmp_path, "jira", srv.base_url)
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        creates = [
            r
            for r in srv.requests
            if r["path"].endswith("/rest/api/3/issue") and r["method"] == "POST"
        ]
        assert creates
        body = json.loads(creates[0]["body"])
        labels = body["fields"].get("labels") or []
        assert any(str(lbl).startswith("data-boar-") for lbl in labels)


def test_jira_jql_search_avoids_duplicate_create_without_sqlite_link(
    db, tmp_path, monkeypatch
):
    records, _fail = collect_session_findings(db, SESSION_NEW)
    assert records
    jira_search_hits: dict[str, str] = {}
    for rec in records:
        fp = rec.fingerprint()
        jql = f'project = SEC AND labels = "data-boar-{fp}"'
        jira_search_hits[jql] = "SEC-9001"
    with _RecordingITSMServer(mode="jira", jira_search_hits=jira_search_hits) as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-jql")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        itsm_db = tmp_path / "itsm_ticket_links.sqlite"
        if itsm_db.exists():
            itsm_db.unlink()
        cfg = itsm_config(
            tmp_path,
            "jira",
            srv.base_url,
            on_duplicate="skip",
            findings_scope="all",
            max_findings=len(records),
        )
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        creates = [
            r
            for r in srv.requests
            if r["path"].endswith("/rest/api/3/issue") and r["method"] == "POST"
        ]
        assert not creates
        searches = [r for r in srv.requests if r["path"].endswith("/rest/api/3/search")]
        assert searches


def test_jira_comment_404_recreates_issue_once(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(
        mode="jira", comment_404_on_keys=frozenset({"SEC-42"})
    ) as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-404")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(
            tmp_path,
            "jira",
            srv.base_url,
            on_duplicate="comment",
            findings_scope="all",
            max_findings=1,
        )
        assert process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep()).ok
        res2 = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res2.ok, res2.detail
        creates = [
            r
            for r in srv.requests
            if r["path"].endswith("/rest/api/3/issue") and r["method"] == "POST"
        ]
        assert len(creates) == 2
        assert res2.created >= 1


def test_dedupe_scope_includes_project_key(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-scope")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg_sec = itsm_config(
            tmp_path, "jira", srv.base_url, project_key="SEC", findings_scope="all"
        )
        assert process_itsm_for_session(cfg_sec, db, SESSION_NEW, sleep=no_sleep()).ok
        creates_sec = sum(
            1 for r in srv.requests if r["path"].endswith("/rest/api/3/issue")
        )
        cfg_ops = itsm_config(
            tmp_path, "jira", srv.base_url, project_key="OPS", findings_scope="all"
        )
        res_ops = process_itsm_for_session(cfg_ops, db, SESSION_NEW, sleep=no_sleep())
        assert res_ops.ok, res_ops.detail
        creates_total = sum(
            1 for r in srv.requests if r["path"].endswith("/rest/api/3/issue")
        )
        assert creates_total > creates_sec


def test_jira_honors_base_url_path_prefix(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira", path_prefix="/jira") as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-path")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(tmp_path, "jira", srv.base_url)
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        paths = [r["path"] for r in srv.requests]
        assert any(p.startswith("/jira/rest/api/3/") for p in paths)


def test_partial_failure_when_some_create_fail(db, tmp_path, monkeypatch):
    with _RecordingITSMServer(mode="jira", flaky_first_jira_create=True) as srv:
        monkeypatch.setenv(JIRA_TOKEN_ENV, "token-partial")
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(
            tmp_path, "jira", srv.base_url, findings_scope="all", max_findings=5
        )
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.failed > 0 and res.created > 0
        assert res.status == "partial"


def test_logs_never_contain_token_on_auth_failure(db, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    secret = "supersecret" + "tok" * 8
    with _RecordingITSMServer(mode="jira") as srv:
        monkeypatch.delenv(JIRA_TOKEN_ENV, raising=False)
        monkeypatch.setenv(JIRA_USER_ENV, "user@example.test")
        cfg = itsm_config(tmp_path, "jira", srv.base_url)
        res = process_itsm_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.status == "failed"
        assert secret not in caplog.text
        assert secret not in res.detail
