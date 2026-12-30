"""Post-scan ITSM hook in utils.notify (#2487 S3)."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from config.loader import normalize_config
from core.itsm_outbound import ItsmResult
from utils import notify


class _FakeDB:
    def get_session_scan_summary_for_notification(self, _session_id: str) -> dict:
        return {"total_findings": 0, "high": 0, "medium": 0, "low": 0}

    def record_notification_send_log(self, **_kwargs: object) -> None:
        return


@pytest.fixture
def cfg_itsm_on(monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.setenv("API_TEST_HOOK_JIRA_TOKEN", "synthetic-jira-token-only")
    monkeypatch.setenv("API_TEST_HOOK_JIRA_USER", "operator@example.test")
    return normalize_config(
        {
            "targets": [],
            "licensing": {"mode": "open", "effective_tier": "pro_plus"},
            "notifications": {
                "enabled": True,
                "itsm": {
                    "enabled": True,
                    "provider": "jira",
                    "base_url": "http://127.0.0.1:19999",
                    "auth_env": "API_TEST_HOOK_JIRA_TOKEN",
                    "user_env": "API_TEST_HOOK_JIRA_USER",
                    "project_key": "SEC",
                    "allow_private_networks": True,
                },
            },
        }
    )


def test_notify_scan_complete_calls_itsm_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch, cfg_itsm_on: dict, caplog: pytest.LogCaptureFixture
):
    """Hook invokes process_itsm_for_session when itsm is on; skips when absent/off."""
    fake_cpf_marker = "123.456.789-" + "09"
    monkeypatch.setenv("API_TEST_HOOK_JIRA_TOKEN", fake_cpf_marker)

    mock_proc = MagicMock(return_value=ItsmResult("skipped", "jira", "itsm disabled"))
    monkeypatch.setattr(
        "core.itsm_outbound.process_itsm_for_session",
        mock_proc,
    )
    monkeypatch.setattr(
        notify,
        "should_send_scan_complete_notification",
        lambda _cfg, _summary: False,
    )

    cfg_off = normalize_config({"targets": [], "notifications": {"enabled": True}})
    db = _FakeDB()

    caplog.set_level(logging.WARNING)
    notify.notify_scan_complete_sync(cfg_off, db, "govsess-hook-1")
    mock_proc.assert_not_called()

    notify.notify_scan_complete_sync(cfg_itsm_on, db, "govsess-hook-2")
    mock_proc.assert_called_once()
    _cfg, _db, sid = mock_proc.call_args[0]
    assert sid == "govsess-hook-2"

    blob = str(mock_proc.call_args) + caplog.text
    assert fake_cpf_marker not in blob


def test_itsm_hook_dedupes_successful_sync_per_session(
    monkeypatch: pytest.MonkeyPatch, cfg_itsm_on: dict
):
    mock_proc = MagicMock(
        return_value=ItsmResult("sent", "jira", "created=1", created=1)
    )
    monkeypatch.setattr(
        "core.itsm_outbound.process_itsm_for_session",
        mock_proc,
    )
    monkeypatch.setattr(
        notify,
        "should_send_scan_complete_notification",
        lambda _cfg, _summary: False,
    )
    db = _FakeDB()
    notify.notify_scan_complete_sync(cfg_itsm_on, db, "govsess-dedupe-1")
    notify.notify_scan_complete_sync(cfg_itsm_on, db, "govsess-dedupe-1")
    assert mock_proc.call_count == 1
