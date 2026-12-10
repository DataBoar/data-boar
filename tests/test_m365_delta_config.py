"""Config for Graph delta incremental scan (Phase 1b, brief M1 Part B)."""

from __future__ import annotations

import pytest

from connectors.sharepoint_online_connector import (
    SharePointOnlineError,
    _parse_sync_settings,
)


def test_sync_defaults_to_full_when_absent() -> None:
    mode, path = _parse_sync_settings({})
    assert mode == "full"
    assert path is None


def test_sync_delta_requires_delta_state_path(tmp_path) -> None:
    with pytest.raises(SharePointOnlineError) as exc:
        _parse_sync_settings({"sync": {"mode": "delta"}})
    assert exc.value.reason == "config_error"
    assert "sync.delta_state_path" in exc.value.detail


def test_sync_delta_accepts_delta_state_path(tmp_path) -> None:
    state_file = tmp_path / "delta-state.json"
    mode, path = _parse_sync_settings(
        {"sync": {"mode": "delta", "delta_state_path": str(state_file)}}
    )
    assert mode == "delta"
    assert path == state_file.resolve()


def test_sync_unknown_mode_rejected() -> None:
    with pytest.raises(SharePointOnlineError) as exc:
        _parse_sync_settings({"sync": {"mode": "incremental"}})
    assert exc.value.reason == "config_error"
    assert "sync.mode" in exc.value.detail


def test_delegated_validate_includes_sync_mode(tmp_path) -> None:
    """Delegated target keeps working; sync is optional."""
    base = {
        "name": "t",
        "type": "sharepoint_online",
        "auth": {
            "mode": "delegated",
            "tenant": "consumers",
            "client_id": "5ec2e700-0000-4000-8000-00000000c11d",
            "login_host": "login.microsoftonline.com",
            "scopes": "https://graph.microsoft.com/Files.Read offline_access",
        },
        "graph": {"base_url": "https://graph.microsoft.com/v1.0"},
        "download_host_suffixes": [".microsoftpersonalcontent.com"],
        "drive": "me",
        "root_folder": "/Demo",
        "include_names": [],
        "max_depth": 4,
        "max_file_bytes": 1_048_576,
        "page_size": 50,
        "max_pages_per_folder": 20,
        "http_timeout_seconds": 60,
        "throttle_max_wait_seconds": 120,
    }
    # Smoke: import validate via connector session (no network).
    from connectors import sharepoint_online_connector as mod

    mod._validate(base)  # noqa: SLF001 — unit test of validator
