"""Regression tests for issue #1202 web-exposure hardening."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient


def _setup_client(tmp_path: Path, config: dict):
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    import api.routes as routes

    prev_path = routes._config_path
    prev_cfg = routes._config
    prev_engine = routes._audit_engine
    routes._config_path = str(cfg_path)
    routes._config = None
    routes._audit_engine = None
    return routes, TestClient(routes.app), (prev_path, prev_cfg, prev_engine)


def _teardown(routes, previous):
    prev_path, prev_cfg, prev_engine = previous
    routes._config_path = prev_path
    routes._config = prev_cfg
    routes._audit_engine = prev_engine


def test_logs_endpoint_disabled_by_default(tmp_path: Path):
    config = {
        "targets": [],
        "report": {"output_dir": str(tmp_path)},
        "api": {"port": 8088},
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    try:
        resp = client.get("/logs")
        assert resp.status_code == 403
    finally:
        _teardown(routes, previous)


def test_logs_endpoint_requires_specific_permission(tmp_path: Path):
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "audit_20260712.log").write_text(
        "session=abc123def456\n", encoding="utf-8"
    )
    config = {
        "targets": [],
        "report": {"output_dir": str(tmp_path)},
        "licensing": {"effective_tier": "pro"},
        "api": {
            "port": 8088,
            "api_key": "secret123",
            "audit_logs": {
                "enabled": True,
                "directory": str(logs_dir),
            },
            "rbac": {
                "enabled": True,
                "api_key_roles": ["dashboard"],
            },
        },
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    try:
        resp = client.get("/logs", headers={"X-API-Key": "secret123"})
        assert resp.status_code == 403
        detail = resp.json().get("detail") or ""
        # Middleware role map or handler permission message — either is fail-closed.
        assert "Insufficient role" in detail or "audit_logs.read" in detail
    finally:
        _teardown(routes, previous)


def test_logs_endpoint_allows_audit_logs_read_permission(tmp_path: Path):
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    session_id = "abc123def456"
    (logs_dir / "audit_20260712.log").write_text(
        f"session={session_id}\n", encoding="utf-8"
    )
    config = {
        "targets": [],
        "report": {"output_dir": str(tmp_path)},
        "licensing": {"effective_tier": "pro"},
        "api": {
            "port": 8088,
            "api_key": "secret123",
            "audit_logs": {
                "enabled": True,
                "directory": str(logs_dir),
            },
            "rbac": {
                "enabled": True,
                "api_key_roles": ["audit_logs.read"],
            },
        },
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    try:
        latest = client.get("/logs", headers={"X-API-Key": "secret123"})
        assert latest.status_code == 200
        by_session = client.get(
            f"/logs/{session_id}",
            headers={"X-API-Key": "secret123"},
        )
        assert by_session.status_code == 200
    finally:
        _teardown(routes, previous)


@pytest.mark.parametrize("path", ["/logs", "/logs/abc123def456"])
def test_log_files_are_read_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
):
    import asyncio

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    (logs_dir / "audit_20260712.log").write_text(
        "session=abc123def456\n", encoding="utf-8"
    )
    config = {
        "targets": [],
        "report": {"output_dir": str(tmp_path)},
        "api": {
            "port": 8088,
            "audit_logs": {"enabled": True, "directory": str(logs_dir)},
        },
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    on_loop: list[bool] = []
    original = routes._audit_log_file_response

    def record(log_path: Path):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return original(log_path)

    monkeypatch.setattr(routes, "_audit_log_file_response", record)
    try:
        resp = client.get(path)
    finally:
        _teardown(routes, previous)
    assert resp.status_code == 200, resp.text
    assert on_loop == [False]


def test_scan_database_denies_adhoc_target_by_default(tmp_path: Path):
    config = {
        "targets": [],
        "report": {"output_dir": str(tmp_path)},
        "api": {"port": 8088},
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    try:
        resp = client.post(
            "/scan_database",
            json={
                "name": "adhoc-db",
                "host": "127.0.0.1",
                "port": 5432,
                "user": "u",
                "password": "p",
                "database": "d",
                "driver": "postgresql+psycopg2",
            },
        )
        assert resp.status_code == 403
        assert "allow_adhoc_targets" in (resp.json().get("detail") or "")
    finally:
        _teardown(routes, previous)


_LOOPBACK_BODY = {
    "name": "adhoc-db",
    "host": "127.0.0.1",
    "port": 5432,
    "user": "u",
    "password": "p",
    "database": "d",
    "driver": "postgresql+psycopg2",
}


def _loopback_target(**extra: object) -> dict:
    target = {k: v for k, v in _LOOPBACK_BODY.items() if k != "password"}
    return {**target, "type": "database", "pass": "p", **extra}


def _post_scan_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: dict, api: dict, targets=()
):
    """POST the body and return (response, targets handed to the engine)."""
    config = {
        "targets": list(targets),
        "report": {"output_dir": str(tmp_path)},
        "api": {"port": 8088, **api},
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    started: list[dict] = []
    try:
        monkeypatch.setattr(routes._get_engine(), "_run_target", started.append)
        return client.post("/scan_database", json=body), started
    finally:
        _teardown(routes, previous)


def test_scan_database_allows_adhoc_private_target_when_operator_opted_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "allow_private_networks": True},
        {"allow_adhoc_targets": True, "allow_adhoc_private_networks": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json().get("session_id")
    assert [t.get("allow_private_networks") for t in started] == [True]


@pytest.mark.parametrize("api", [{}, {"allow_adhoc_private_networks": False}])
def test_scan_database_body_alone_cannot_open_private_networks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, api: dict
):
    # regression-anchor: #2602 / #2613
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "allow_private_networks": True},
        {"allow_adhoc_targets": True, **api},
    )
    assert resp.status_code == 400
    assert "api.allow_adhoc_private_networks" in resp.json()["detail"]
    assert started == []


def test_scan_database_operator_key_alone_does_not_open_private_networks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        _LOOPBACK_BODY,
        {"allow_adhoc_targets": True, "allow_adhoc_private_networks": True},
    )
    assert resp.status_code == 400
    assert started == []


@pytest.mark.parametrize("operator_key", [True, False])
@pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.5"])
def test_scan_database_private_host_refusal_names_what_the_caller_can_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str, operator_key: bool
):
    """An ad-hoc caller has no target to edit."""
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "host": host},
        {"allow_adhoc_targets": True, "allow_adhoc_private_networks": operator_key},
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert host in detail
    assert "to this target" not in detail
    assert "api.allow_adhoc_private_networks: true" in detail
    assert "in the request body" in detail
    assert started == []


@pytest.mark.parametrize("asks", [True, False])
def test_scan_database_matching_target_with_opt_in_is_honoured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asks: bool
):
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "allow_private_networks": asks},
        {},
        [_loopback_target(allow_private_networks=True)],
    )
    assert resp.status_code == 200, resp.text
    assert [t.get("allow_private_networks") for t in started] == [True]


def test_scan_database_matching_target_without_opt_in_refuses_the_body_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "allow_private_networks": True},
        {},
        [_loopback_target()],
    )
    assert resp.status_code == 400
    assert started == []


@pytest.mark.parametrize("driver", ["sqlite", "SQLite ", "sqlite+pysqlite", "duckdb"])
def test_scan_database_refuses_adhoc_file_path_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, driver: str
):
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "driver": driver, "allow_private_networks": True},
        {"allow_adhoc_targets": True, "allow_adhoc_private_networks": True},
    )
    assert resp.status_code == 400
    assert "file" in resp.json()["detail"]
    assert started == []


def test_scan_database_accepts_configured_file_path_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db = str(tmp_path / "sample.db")
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "driver": "sqlite", "database": db},
        {},
        [_loopback_target(driver="sqlite", database=db)],
    )
    assert resp.status_code == 200, resp.text
    assert [t["database"] for t in started] == [db]


@pytest.mark.parametrize("driver", ["postgresql+a:b", "sqlite:x", "a/b", "a?b"])
def test_scan_database_driver_must_be_a_plain_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, driver: str
):
    resp, started = _post_scan_database(
        tmp_path,
        monkeypatch,
        {**_LOOPBACK_BODY, "driver": driver, "allow_private_networks": True},
        {"allow_adhoc_targets": True, "allow_adhoc_private_networks": True},
    )
    assert resp.status_code == 400
    assert "driver" in resp.json()["detail"]
    assert started == []


def test_adhoc_private_networks_defaults_to_off() -> None:
    from config.loader import normalize_config

    assert normalize_config({})["api"]["allow_adhoc_private_networks"] is False


def test_scan_database_does_not_inherit_private_opt_in_by_name_only(
    tmp_path: Path,
) -> None:
    # regression-anchor: #1556 / Security Agent — full match required to inherit opt-in.
    config = {
        "targets": [
            {
                "name": "shared-name",
                "type": "database",
                "driver": "postgresql+psycopg2",
                "host": "10.0.0.5",
                "port": 5432,
                "user": "lab",
                "pass": "lab-secret",
                "database": "labdb",
                "allow_private_networks": True,
            }
        ],
        "report": {"output_dir": str(tmp_path)},
        "api": {"port": 8088, "allow_adhoc_targets": True},
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    try:
        resp = client.post(
            "/scan_database",
            json={
                "name": "shared-name",  # same name only
                "host": "127.0.0.1",
                "port": 5432,
                "user": "attacker",
                "password": "x",
                "database": "x",
                "driver": "postgresql+psycopg2",
            },
        )
        assert resp.status_code == 400
        detail = resp.json().get("detail") or ""
        assert "#832" in detail or "private" in detail.lower() or "loopback" in detail
    finally:
        _teardown(routes, previous)


def test_status_reflects_forwarded_header_trust_posture(tmp_path: Path):
    config = {
        "targets": [],
        "report": {"output_dir": str(tmp_path)},
        "api": {"port": 8088, "trusted_proxy_cidrs": ["10.0.0.0/8"]},
        "sqlite_path": str(tmp_path / "audit.db"),
    }
    routes, client, previous = _setup_client(tmp_path, config)
    try:
        resp = client.get("/status", headers={"X-Forwarded-Proto": "https"})
        assert resp.status_code == 200
        posture = resp.json().get("forwarded_headers") or {}
        assert posture.get("trusted_proxy_configured") is True
        assert posture.get("forwarded_proto_header_present") is True
        assert posture.get("forwarded_proto_trusted") is False
        assert posture.get("effective_scheme") == "http"
    finally:
        _teardown(routes, previous)
