from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def effective_api_key_configured(api_cfg: dict[str, Any] | None) -> bool:
    """
    True when an API key is available after the same rules as ``config.loader``:

    - non-empty ``api.api_key`` in the **normalized** config, or
    - ``api.api_key_from_env`` names a variable that is set to a non-empty value.

    Used for bind warnings and for refusing to start ``--web`` when ``require_api_key``
    is true but no key can be resolved.
    """
    if not isinstance(api_cfg, dict):
        return False
    key = (api_cfg.get("api_key") or "").strip()
    if key:
        return True
    env_name = (api_cfg.get("api_key_from_env") or "").strip()
    if not env_name:
        return False
    return bool((os.environ.get(env_name) or "").strip())


MIN_API_KEY_LENGTH = 32


def resolved_api_key(api_cfg: dict[str, Any] | None) -> str:
    """Key from ``api_key``, or from the env var named by ``api_key_from_env``."""
    if not isinstance(api_cfg, dict):
        return ""
    key = (api_cfg.get("api_key") or "").strip()
    if key:
        return key
    env_name = (api_cfg.get("api_key_from_env") or "").strip()
    if not env_name:
        return ""
    return (os.environ.get(env_name) or "").strip()


def assert_api_key_strength(api_cfg: dict[str, Any] | None) -> None:
    """Refuse a short key when ``require_api_key`` is on. The key is not logged."""
    if not isinstance(api_cfg, dict) or not api_cfg.get("require_api_key"):
        return
    key = resolved_api_key(api_cfg)
    if not key or len(key) >= MIN_API_KEY_LENGTH:
        return
    raise ValueError(
        "api.require_api_key is true but the API key is shorter than "
        f"{MIN_API_KEY_LENGTH} characters. Generate one with: openssl rand -hex 32\n"
        "Help: https://github.com/DataBoar/data-boar/blob/main/docs/ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md"
    )


def resolve_api_host(config: dict[str, Any], cli_host: str | None = None) -> str:
    """
    Resolve the host/interface for the API server.

    Resolution order:
    - If cli_host is provided (e.g. main.py --web --host), prefer it.
    - Else, if config.api.host is set, use it.
    - Else, fall back to a safer desktop default: "127.0.0.1".

    Containers and orchestrated deployments (Docker/Kubernetes) should set an
    explicit api.host or use container-level port bindings when they need to
    expose the service on 0.0.0.0.
    """

    if cli_host:
        return cli_host
    api_cfg = config.get("api") or {}
    host = (api_cfg.get("host") or "").strip()
    if host:
        return host

    # Optional environment override: Docker images can set API_HOST=0.0.0.0 so the
    # container is reachable from outside via port bindings, while CLI/desktop
    # remains safely on 127.0.0.1 by default.
    env_host = (os.environ.get("API_HOST") or "").strip()
    if env_host:
        return env_host

    # Safer default for desktop/CLI: bind only to loopback unless explicitly overridden.
    return "127.0.0.1"


def trusted_api_hosts(config: dict[str, Any]) -> list[str]:
    """Return the exact Host names accepted by the dashboard API."""
    api_cfg = config.get("api") if isinstance(config, dict) else None
    api_cfg = api_cfg if isinstance(api_cfg, dict) else {}
    # ``testserver`` is Starlette's local TestClient host and is equivalent to
    # localhost for in-process tests; it is not a routable production hostname.
    hosts = {"127.0.0.1", "localhost", "testserver"}
    configured_host = str(api_cfg.get("host") or "").strip()
    if configured_host:
        hosts.add(configured_host)
    extras = api_cfg.get("trusted_hosts") or []
    if isinstance(extras, str):
        extras = [extras]
    if isinstance(extras, (list, tuple, set)):
        for extra in extras:
            host = str(extra).strip()
            if host and "*" not in host:
                hosts.add(host)
    return sorted(hosts)


def resolve_served_config_path(
    *, cli_config: str, env_config: str | None, host: str
) -> str:
    """Return the config file the bind gate already loaded.

    A different ``CONFIG_PATH`` on a non-loopback bind is refused. The served
    file is always ``cli_config`` so the API cannot load a second YAML.
    """
    cli = str(Path(cli_config).resolve())
    env = (env_config or "").strip()
    if env:
        env_resolved = str(Path(env).resolve())
        if env_resolved != cli and api_bind_exposes_non_loopback(host):
            raise ValueError("config_path_mismatch")
    return cli


def api_bind_exposes_non_loopback(host: str) -> bool:
    """
    True when the API listens beyond loopback (e.g. 0.0.0.0, LAN IP, ::), so clients on
    other hosts can reach the service without SSH port forwarding.
    """
    h = (host or "").strip().lower()
    if not h:
        return False
    if h in ("127.0.0.1", "::1", "localhost"):
        return False
    return True


def should_warn_insecure_api_bind(config: dict[str, Any], host: str) -> bool:
    """
    Corporate-Entity-C / SECURITY: warn when the bind address is reachable beyond loopback but API key
    is not effectively required (open scan/config surface on untrusted networks).
    """
    if not api_bind_exposes_non_loopback(host):
        return False
    api_cfg = config.get("api")
    if not isinstance(api_cfg, dict):
        api_cfg = {}
    if bool(api_cfg.get("require_api_key")):
        if effective_api_key_configured(api_cfg):
            return False
    return True


def auth_boundary_resolved(config: dict[str, Any]) -> bool:
    """
    True when API-key auth is actually enforced on JSON routes (#1714).

    ``optional_api_key_middleware`` is a no-op unless ``api.require_api_key`` is
    true. A configured key or WebAuthn token secret without that flag does not
    protect ``GET /findings`` / ``POST /scan``; the HTML WebAuthn gate does not
    cover JSON. Presence of credentials alone must not satisfy the bind gate.
    """
    api_cfg = config.get("api")
    if not isinstance(api_cfg, dict):
        return False
    if not bool(api_cfg.get("require_api_key")):
        return False
    return effective_api_key_configured(api_cfg)


def should_block_non_loopback_without_auth(config: dict[str, Any], host: str) -> bool:
    """
    Startup hardening gate for issue #1202 confused-deputy exposure.
    """
    if not api_bind_exposes_non_loopback(host):
        return False
    return not auth_boundary_resolved(config)
