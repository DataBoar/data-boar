"""Slack adapter for findings push (#2487 T19.6 / S2). Loopback mock only."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from core.findings_push import push_findings_for_session
from core.database import LocalDBManager
from core.licensing.guard import reset_license_guard_for_tests
from tests.governance_fixtures import SESSION_NEW, no_sleep, seed_two_sessions

WEBHOOK_ENV = "API_TEST_SLACK_WEBHOOK_URL"


class SlackRecordingServer:
    """Loopback server; path matches the synthetic Slack webhook URL."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                owner.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                del format, args
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> SlackRecordingServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=5)

    @property
    def webhook_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/hooks/slack/secret"

    def json_bodies(self) -> list[dict]:
        return [json.loads(r["body"]) for r in self.requests]


@pytest.fixture(autouse=True)
def _env_and_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    reset_license_guard_for_tests()
    monkeypatch.delenv(WEBHOOK_ENV, raising=False)
    yield
    reset_license_guard_for_tests()


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "audit.db")
    seed_two_sessions(path)
    mgr = LocalDBManager(path)
    yield mgr
    mgr.dispose()


def slack_push_config(**extra: object) -> dict:
    from config.loader import normalize_config

    licensing = {"mode": "open", "effective_tier": "pro_plus"}
    fp = {
        "enabled": True,
        "adapter": "slack",
        "webhook_env": WEBHOOK_ENV,
        "allow_private_networks": True,
        **extra,
    }
    return normalize_config(
        {
            "targets": [],
            "licensing": licensing,
            "notifications": {"enabled": True, "findings_push": fp},
        }
    )


def test_slack_scan_complete_post_uses_env_webhook_and_blocks_shape(db, monkeypatch):
    with SlackRecordingServer() as srv:
        monkeypatch.setenv(WEBHOOK_ENV, srv.webhook_url)
        cfg = slack_push_config()
        res = push_findings_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        assert res.channel == "slack"
        bodies = srv.json_bodies()
        assert len(bodies) >= 1
        first = bodies[0]
        assert isinstance(first.get("text"), str) and first["text"]
        blocks = first.get("blocks")
        assert isinstance(blocks, list) and blocks
        assert blocks[0]["type"] == "header"
        req = srv.requests[0]
        assert WEBHOOK_ENV.encode() not in req["body"]
        assert len(bodies) >= 2  # scan complete + new high-risk finding
        assert bodies[1]["blocks"][0]["text"]["text"] == "Data Boar — high-risk finding"


def test_slack_payload_and_logs_exclude_inline_webhook_and_pii_sample(
    db, monkeypatch, caplog
):
    """Slack body carries metadata only; logs never echo the webhook URL path."""
    caplog.set_level(logging.WARNING, logger="LGPDAudit")
    pii_like = "52998224725"  # synthetic CPF-shaped digit run — must not appear in push
    db.set_current_session_id(SESSION_NEW)
    db.save_finding(
        "database",
        target_name="crm-db",
        schema_name="public",
        table_name="vault",
        column_name="payload",
        sensitivity_level="HIGH",
        pattern_detected="LGPD_CPF",
        norm_tag="LGPD Art. 5(II)",
        sample_text=pii_like,
    )

    with SlackRecordingServer() as srv:
        monkeypatch.setenv(WEBHOOK_ENV, srv.webhook_url)
        cfg = slack_push_config()
        res = push_findings_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        combined = b"".join(r["body"] for r in srv.requests).decode()
        assert pii_like not in combined
        assert "/hooks/slack/secret" not in combined
    log_blob = caplog.text + " ".join(r.getMessage() for r in caplog.records)
    assert pii_like not in log_blob
    assert "/hooks/slack/secret" not in log_blob


def test_slack_disabled_or_missing_env_skips(db, monkeypatch):
    from core.findings_push import push_settings

    cfg = slack_push_config()
    assert push_settings(cfg) is not None
    cfg["notifications"]["findings_push"]["enabled"] = False
    assert push_settings(cfg) is None
    monkeypatch.delenv(WEBHOOK_ENV, raising=False)
    cfg2 = slack_push_config()
    res = push_findings_for_session(cfg2, db, SESSION_NEW, sleep=no_sleep())
    assert res.status == "failed"
    assert "webhook" in res.detail.lower()


def test_slack_mrkdwn_escapes_untrusted_metadata_in_high_risk_body(db, monkeypatch):
    """Scanner-derived fields must not reach Slack as active mrkdwn (links, mentions)."""
    raw_link = "<https://evil|click>"
    raw_mention = "<!channel>"
    evil_column = f"col`{raw_link}&{raw_mention}`"
    evil_norm = f"Norm&Tag`{raw_link}"
    evil_pattern = f"Pat<{raw_mention}>"

    db.set_current_session_id(SESSION_NEW)
    db.save_finding(
        "database",
        target_name="crm-db",
        schema_name="public",
        table_name="injected",
        column_name=evil_column,
        sensitivity_level="HIGH",
        pattern_detected=evil_pattern,
        norm_tag=evil_norm,
    )

    with SlackRecordingServer() as srv:
        monkeypatch.setenv(WEBHOOK_ENV, srv.webhook_url)
        cfg = slack_push_config()
        res = push_findings_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.ok, res.detail
        combined = b"".join(r["body"] for r in srv.requests).decode()

    assert raw_link not in combined
    assert raw_mention not in combined
    assert "col`" not in combined
    assert "&lt;https://evil|click&gt;" in combined
    assert "&lt;!channel&gt;" in combined
    assert "&amp;" in combined

    hr_bodies = [
        b
        for b in srv.json_bodies()
        if b.get("blocks")
        and b["blocks"][0].get("text", {}).get("text")
        == "Data Boar — high-risk finding"
        and "injected" in json.dumps(b)
    ]
    assert len(hr_bodies) == 1
    fields_text = " ".join(
        f["text"]
        for block in hr_bodies[0]["blocks"]
        if block.get("type") == "section"
        for f in block.get("fields", [])
    )
    assert raw_link not in fields_text
    assert "&lt;https://evil|click&gt;" in fields_text


def test_slack_tier_blocked_skips(db, monkeypatch):
    with SlackRecordingServer() as srv:
        monkeypatch.setenv(WEBHOOK_ENV, srv.webhook_url)
        cfg = slack_push_config()
        cfg["licensing"] = {"mode": "community", "effective_tier": "community"}
        res = push_findings_for_session(cfg, db, SESSION_NEW, sleep=no_sleep())
        assert res.status == "skipped"
        assert res.detail == "feature tier blocked"
        assert srv.requests == []
