from __future__ import annotations

from core.host_resolution import (
    auth_boundary_resolved,
    api_bind_exposes_non_loopback,
    resolve_api_host,
    should_block_non_loopback_without_auth,
    should_warn_insecure_api_bind,
    trusted_api_hosts,
)


def test_resolve_api_host_prefers_cli_host_when_provided() -> None:
    config = {"api": {"host": "1.2.3.4"}}
    assert resolve_api_host(config, cli_host="127.0.0.1") == "127.0.0.1"


def test_resolve_api_host_uses_config_host_when_cli_missing() -> None:
    config = {"api": {"host": "10.0.0.1"}}
    assert resolve_api_host(config, cli_host=None) == "10.0.0.1"


def test_resolve_api_host_falls_back_to_loopback_default() -> None:
    config = {"api": {}}
    assert resolve_api_host(config, cli_host=None) == "127.0.0.1"


def test_resolve_api_host_handles_missing_api_block() -> None:
    config = {}
    assert resolve_api_host(config, cli_host=None) == "127.0.0.1"


def test_trusted_api_hosts_include_loopback_configured_and_explicit_names() -> None:
    config = {
        "api": {"host": "dashboard.example", "trusted_hosts": ["reports.example"]}
    }
    assert trusted_api_hosts(config) == [
        "127.0.0.1",
        "dashboard.example",
        "localhost",
        "reports.example",
        "testserver",
    ]


def test_trusted_api_hosts_reject_wildcard_extras() -> None:
    assert trusted_api_hosts({"api": {"trusted_hosts": ["*"]}}) == [
        "127.0.0.1",
        "localhost",
        "testserver",
    ]


def test_api_rejects_untrusted_host_header() -> None:
    from fastapi.testclient import TestClient
    from api.routes import app

    response = TestClient(app).get("/health", headers={"host": "attacker.example"})
    assert response.status_code == 400


def test_trusted_hosts_follow_use_validated_config_path(tmp_path) -> None:
    """``--config`` Host names must apply after import, not only CONFIG_PATH at import."""
    from fastapi.testclient import TestClient

    import api.routes as routes

    cfg = tmp_path / "served.yaml"
    cfg.write_text(
        "targets: []\n"
        "report:\n"
        f"  output_dir: {tmp_path}\n"
        f"sqlite_path: {tmp_path / 'audit.db'}\n"
        "api:\n"
        "  port: 8088\n"
        "  trusted_hosts:\n"
        "    - dashboard.example\n",
        encoding="utf-8",
    )
    orig_path = routes._config_path
    orig_cfg = routes._config
    orig_engine = routes._audit_engine
    try:
        routes.use_validated_config_path(str(cfg))
        client = TestClient(routes.app)
        ok = client.get("/health", headers={"host": "dashboard.example"})
        assert ok.status_code == 200
        bad = client.get("/health", headers={"host": "attacker.example"})
        assert bad.status_code == 400
    finally:
        routes._config_path = orig_path
        routes._config = orig_cfg
        routes._audit_engine = orig_engine


def test_resolve_api_host_uses_env_api_host_when_no_config() -> None:
    import os

    old = os.environ.get("API_HOST")
    try:
        os.environ["API_HOST"] = "0.0.0.0"
        assert resolve_api_host({}, cli_host=None) == "0.0.0.0"
    finally:
        if old is None:
            os.environ.pop("API_HOST", None)
        else:
            os.environ["API_HOST"] = old


def test_api_bind_exposes_non_loopback() -> None:
    assert api_bind_exposes_non_loopback("0.0.0.0") is True
    assert api_bind_exposes_non_loopback("10.0.1.1") is True
    assert api_bind_exposes_non_loopback("127.0.0.1") is False
    assert api_bind_exposes_non_loopback("localhost") is False


def test_should_warn_insecure_api_bind() -> None:
    cfg_open = {"api": {"require_api_key": False}}
    assert should_warn_insecure_api_bind(cfg_open, "0.0.0.0") is True
    assert should_warn_insecure_api_bind(cfg_open, "127.0.0.1") is False
    cfg_key = {
        "api": {"require_api_key": True, "api_key": "secret"},
    }
    assert should_warn_insecure_api_bind(cfg_key, "0.0.0.0") is False
    cfg_require_no_key = {"api": {"require_api_key": True, "api_key": ""}}
    assert should_warn_insecure_api_bind(cfg_require_no_key, "0.0.0.0") is True


def test_should_warn_insecure_api_bind_false_when_key_from_env(
    monkeypatch,
) -> None:
    monkeypatch.setenv("AUDIT_API_KEY", "x")
    cfg = {
        "api": {
            "require_api_key": True,
            "api_key": "",
            "api_key_from_env": "AUDIT_API_KEY",
        }
    }
    assert should_warn_insecure_api_bind(cfg, "0.0.0.0") is False


def test_auth_boundary_resolved_requires_enforced_api_key() -> None:
    """#1714 — key present is not enough; middleware must be on."""
    assert auth_boundary_resolved({"api": {"api_key": "secret"}}) is False
    assert (
        auth_boundary_resolved({"api": {"require_api_key": True, "api_key": "secret"}})
        is True
    )


def test_auth_boundary_resolved_webauthn_secret_alone_is_not_enough(
    monkeypatch,
) -> None:
    monkeypatch.setenv("DATA_BOAR_WEBAUTHN_TOKEN_SECRET", "secret-min-16")
    cfg = {
        "api": {
            "webauthn": {
                "enabled": True,
                "token_secret_from_env": "DATA_BOAR_WEBAUTHN_TOKEN_SECRET",
            }
        }
    }
    assert auth_boundary_resolved(cfg) is False


def test_should_block_non_loopback_without_auth() -> None:
    cfg = {"api": {"require_api_key": False}}
    assert should_block_non_loopback_without_auth(cfg, "0.0.0.0") is True
    assert should_block_non_loopback_without_auth(cfg, "127.0.0.1") is False


def test_should_block_non_loopback_when_key_present_but_not_required() -> None:
    """#1714 — exact gap: api_key set, require_api_key absent/false, bind 0.0.0.0."""
    cfg_absent = {"api": {"api_key": "secret"}}
    assert should_block_non_loopback_without_auth(cfg_absent, "0.0.0.0") is True
    cfg_false = {"api": {"require_api_key": False, "api_key": "secret"}}
    assert should_block_non_loopback_without_auth(cfg_false, "0.0.0.0") is True
    cfg_enforced = {"api": {"require_api_key": True, "api_key": "secret"}}
    assert should_block_non_loopback_without_auth(cfg_enforced, "0.0.0.0") is False
