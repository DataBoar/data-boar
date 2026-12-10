"""TDD for ``exchange_online`` Graph mail reader (M365 epic phase 2).

Simulated tenant only (``tests/m365_fake_graph_mail.py``) — not tested against a real tenant.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import pytest

from connectors.exchange_online_connector import (
    REQUIRED_KEYS,
    ExchangeOnlineConnector,
    message_location,
)
from tests.m365_fake_graph import (
    LOGIN_HOST,
    TEST_CLIENT_ID,
    FakeDB,
    RegexScanner,
    install_fake_dns,
)
from tests.m365_fake_graph_app_only import (
    APP_TENANT,
    GRAPH_SCOPE,
    Credentials,
    UserSpec,
    make_credentials,
)
from tests.m365_fake_graph_mail import MailFakeTenant, MailMessageSpec, mailbox_user

MB1 = "11111111-0000-4000-8000-000000000001"
MB2 = "22222222-0000-4000-8000-000000000002"
MSG1 = "msg-0001"
CPF_TXT = "Funcionario: CPF 123.456.789-09, ficha 42.\n"
CPF_VALUE = "123.456.789-09"
MAIL_IN_BODY = "contato: pessoa.teste@exemplo.com\n"
EMAIL_SAMPLE = "pessoa.teste@exemplo.com"
CLEAN_TXT = "Ata da reuniao sem dado pessoal.\n"


def make_exchange_target(creds: Credentials, **overrides: Any) -> dict[str, Any]:
    target: dict[str, Any] = {
        "name": "m365-mail-sintetico",
        "type": "exchange_online",
        "auth": {
            "mode": "app_only",
            "tenant": APP_TENANT,
            "client_id": TEST_CLIENT_ID,
            "login_host": LOGIN_HOST,
            "scopes": GRAPH_SCOPE,
            "credential": {
                "type": "certificate",
                "certificate_path": str(creds.certificate_path),
                "private_key_path": str(creds.private_key_path),
                "private_key_passphrase_from_env": None,
                "certificate_sha256": creds.certificate_sha256,
                "assertion_lifetime_seconds": 300,
            },
        },
        "graph": {"base_url": "https://graph.microsoft.com/v1.0"},
        "download_host_suffixes": [".sharepoint.com"],
        "mailboxes": {
            "source": "list",
            "mailbox_ids": [MB1],
            "include_disabled": False,
            "max_mailboxes": 500,
        },
        "messages": {
            "page_size": 50,
            "max_pages_per_mailbox": 100,
            "max_attachment_bytes": 1024 * 1024,
        },
        "include_names": [],
        "max_file_bytes": 100 * 1024 * 1024,
        "http_timeout_seconds": 30,
        "throttle_max_wait_seconds": 120,
    }
    target.update(overrides)
    return target


def _without(target: dict[str, object], dotted: str) -> dict[str, object]:
    out: dict[str, object] = {**target}
    node: dict[str, object] = out
    parts = dotted.split(".")
    for part in parts[:-1]:
        child = node[part]
        assert isinstance(child, dict)
        copy = dict(child)
        node[part] = copy
        node = copy
    node.pop(parts[-1])
    return out


def _mail_tenant(
    monkeypatch: pytest.MonkeyPatch,
    creds: Credentials,
    *,
    mailboxes: dict[str, list[tuple[str, MailMessageSpec]]],
    users: dict[str, UserSpec] | None = None,
) -> MailFakeTenant:
    if users is None:
        users = {guid: mailbox_user(enabled=True) for guid in mailboxes}
    fake = MailFakeTenant(
        creds,
        TEST_CLIENT_ID,
        users,
        mailboxes=mailboxes,
    )
    install_fake_dns(monkeypatch, fake)
    return fake


def _scan(
    fake: MailFakeTenant,
    target: dict[str, Any],
    db: FakeDB | None = None,
) -> FakeDB:
    record = db if db is not None else FakeDB()
    conn = ExchangeOnlineConnector(
        target,
        RegexScanner(),
        record,
        _transport=fake.transport,
    )
    conn.run()
    return record


@pytest.fixture
def creds(tmp_path: Path) -> Credentials:
    return make_credentials(tmp_path / "creds")


@pytest.mark.parametrize("key", REQUIRED_KEYS)
def test_required_key_missing_is_config_error(
    key: str, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB1: [(MSG1, MailMessageSpec(body=CLEAN_TXT))]},
    )
    target = _without(make_exchange_target(creds), key)
    db = _scan(fake, target)
    assert db.failures
    assert db.failures[0][1] == "config_error"
    assert key in (db.failures[0][2] or "")
    assert fake.requests == []


def test_delegated_mode_refused(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB1: [(MSG1, MailMessageSpec(body=CLEAN_TXT))]},
    )
    target = make_exchange_target(creds)
    target["auth"] = {**target["auth"], "mode": "delegated"}
    db = _scan(fake, target)
    assert any("app_only" in (d or "") for _, _, d in db.failures)


def test_body_cpf_yields_finding_at_mailbox_message_location(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB1: [(MSG1, MailMessageSpec(body=CPF_TXT))]},
    )
    db = _scan(fake, make_exchange_target(creds))
    assert len(db.findings) == 1
    finding = db.findings[0]
    assert finding["path"] == message_location(MB1, MSG1)
    assert finding["file_name"] == "body"
    assert CPF_VALUE not in finding["path"]
    assert fake.violations == []


def test_attachment_text_is_scanned(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = CPF_TXT.encode()
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={
            MB1: [
                (
                    MSG1,
                    MailMessageSpec(
                        body=CLEAN_TXT,
                        attachments={"evidence.txt": payload},
                    ),
                )
            ]
        },
    )
    db = _scan(fake, make_exchange_target(creds))
    paths = {f["path"] for f in db.findings}
    assert message_location(MB1, MSG1) in paths
    assert any(f["file_name"] == "evidence.txt" for f in db.findings)


def test_findings_location_never_carries_subject_or_mail_address(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = f"Assunto: segredo\n{MAIL_IN_BODY}{CPF_TXT}"
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB1: [(MSG1, MailMessageSpec(body=body))]},
    )
    db = _scan(fake, make_exchange_target(creds))
    blob = db.as_text()
    assert EMAIL_SAMPLE not in blob
    assert "subject" not in blob.lower()
    for row in db.findings:
        assert row["path"].startswith(f"mailbox:{MB1}/message:")
        assert "@" not in row["path"]
        assert row["file_name"] in {"body", "evidence.txt"} or "." in row["file_name"]


def test_messages_list_uses_minimal_select(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB1: [(MSG1, MailMessageSpec(body=CLEAN_TXT))]},
    )
    _scan(fake, make_exchange_target(creds))
    mail_gets = [
        r for r in fake.requests if "/messages" in r.url and "attachments" not in r.url
    ]
    assert mail_gets
    for req in mail_gets:
        assert "$select=" in req.url
        assert "subject" not in req.url.lower()


def test_mail_log_scrubber_drops_email_lines() -> None:
    from connectors.exchange_online_connector import _MailLogScrubber

    filt = _MailLogScrubber()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="alert to %s",
        args=(EMAIL_SAMPLE,),
        exc_info=None,
    )
    assert filt.filter(record) is False


@pytest.fixture
def clean_guard():
    from core.licensing.guard import reset_license_guard_for_tests

    reset_license_guard_for_tests()
    yield reset_license_guard_for_tests
    reset_license_guard_for_tests()
    os.environ.pop("DATA_BOAR_LICENSE_PUBLIC_KEY_PEM", None)


def test_tier_is_enterprise_fail_closed(tmp_path: Path, clean_guard) -> None:
    from core.connector_registry import (
        require_connector_allowed,
        tier_feature_for_target,
    )
    from core.licensing.errors import FeatureTierBlockedError
    from core.licensing.tier_features import FEATURE_TIER_MAP, Tier
    from tests.test_connector_tier_gating import _signed_license

    target = {"type": "exchange_online"}
    assert tier_feature_for_target(target) == "connector_exchange_online"
    assert FEATURE_TIER_MAP["connector_exchange_online"] == Tier.ENTERPRISE

    clean_guard()
    with pytest.raises(FeatureTierBlockedError):
        require_connector_allowed(_signed_license(tmp_path, "pro"), target)
    clean_guard()
    require_connector_allowed(_signed_license(tmp_path, "enterprise"), target)
    clean_guard()
    require_connector_allowed({"licensing": {"mode": "open"}}, target)


def test_registry_and_engine_pass_file_scan_kwargs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, creds: Credentials
) -> None:
    import core.engine  # noqa: F401
    from core import connector_registry as reg

    resolved = reg.connector_for_target({"type": "exchange_online"})
    assert resolved is not None
    assert resolved[0] is ExchangeOnlineConnector

    seen: dict[str, Any] = {}

    class Spy:
        def __init__(self, target: Any, scanner: Any, db: Any, **kw: Any) -> None:
            seen.update(kw)

        def run(self) -> None:
            seen["ran"] = True

    monkeypatch.setitem(reg._REGISTRY, "exchange_online", (Spy, ["name"]))
    from core.engine import AuditEngine

    cfg = {
        "licensing": {"mode": "open"},
        "sqlite_path": str(tmp_path / "audit.db"),
        "targets": [],
    }
    engine = AuditEngine(cfg, db_path=str(tmp_path / "audit.db"))
    try:
        engine._run_target({"type": "exchange_online", "name": "x"})
    finally:
        engine.db_manager.dispose()
    assert seen.pop("ran") is True
    assert set(seen) == {
        "extensions",
        "scan_sqlite_as_db",
        "sample_limit",
        "file_sample_max_chars",
        "file_passwords",
    }


def test_loader_strict_mode_accepts_exchange_online_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, creds: Credentials
) -> None:
    from config.loader import normalize_config

    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv(
        "DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS",
        "login.microsoftonline.com,graph.microsoft.com",
    )
    cfg = {
        "targets": [make_exchange_target(creds)],
        "api": {},
        "report": {"output_dir": "."},
    }
    out = normalize_config(cfg)
    assert out["targets"][0]["type"] == "exchange_online"
