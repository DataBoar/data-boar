"""End-to-end wiring of the `datadog` target (#2521): load_config → AuditEngine →
simulated Logs API → finding. Also covers the tier/licensing and credential-host wiring.
"""

from __future__ import annotations

import ipaddress
from unittest.mock import patch

import httpx
import pytest

from config.loader import load_config
from core.engine import AuditEngine
from tests.fixtures.datadog.synthetic_logs import (
    SYNTHETIC_QUERY,
    logs_page,
    pii_log_message,
)
from tests.fixtures.hubspot.synthetic_crm import SYNTHETIC_CPF_FORMATTED

_SYNTHETIC_API_KEY = "synthetic-dd-api-key-not-real"
_SYNTHETIC_APP_KEY = "synthetic-dd-app-key-not-real"


def _write_config(tmp_path) -> str:
    path = tmp_path / "config.yaml"
    path.write_text(
        "sqlite_path: '" + str(tmp_path / "audit.db").replace("'", "") + "'\n"
        "targets:\n"
        "  - name: datadog-logs\n"
        "    type: datadog\n"
        "    query: '" + SYNTHETIC_QUERY + "'\n"
        "    auth:\n"
        "      api_key_from_env: DATADOG_API_KEY\n"
        "      app_key_from_env: DATADOG_APP_KEY\n"
        "file_scan:\n"
        "  sample_limit: 5\n",
        encoding="utf-8",
    )
    return str(path)


@pytest.fixture
def datadog_env(monkeypatch):
    monkeypatch.setenv("DATADOG_API_KEY", _SYNTHETIC_API_KEY)
    monkeypatch.setenv("DATADOG_APP_KEY", _SYNTHETIC_APP_KEY)


def _simulated_api(message: str):
    """Patch the connector's pinned client with a MockTransport API (no sockets)."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "GET"
        assert request.url.path == "/api/v2/logs/events"
        return httpx.Response(200, json=logs_page([message]), request=request)

    def client_factory(**kwargs):
        return httpx.Client(
            base_url=kwargs["base_url"],
            headers=kwargs["headers"],
            transport=httpx.MockTransport(handler),
        )

    return (
        patch(
            "connectors.datadog_connector.resolve_and_validate_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ),
        patch(
            "connectors.datadog_connector.build_pinned_httpx_client",
            side_effect=client_factory,
        ),
        seen,
    )


def test_load_config_and_engine_run_datadog_target_end_to_end(
    tmp_path, monkeypatch, datadog_env
):
    """A `datadog` target loaded from YAML must really run through the engine."""
    message = pii_log_message()
    cfg = load_config(_write_config(tmp_path))
    assert cfg["targets"][0]["type"] == "datadog"
    assert cfg["targets"][0]["auth"] == {
        "api_key_from_env": "DATADOG_API_KEY",
        "app_key_from_env": "DATADOG_APP_KEY",
    }

    eng = AuditEngine(cfg, db_path=str(tmp_path / "audit.db"))
    findings: list[tuple] = []
    failures: list[tuple] = []
    monkeypatch.setattr(
        eng.db_manager,
        "save_finding",
        lambda *a, **k: findings.append((a, k)),
    )
    monkeypatch.setattr(
        eng.db_manager,
        "save_failure",
        lambda *a, **k: failures.append((a, k)),
    )

    resolve_patch, client_patch, seen = _simulated_api(message)
    with resolve_patch, client_patch:
        eng._run_target(cfg["targets"][0])

    assert seen, "the simulated Logs API must receive the read request"
    assert seen[0].headers["DD-API-KEY"] == _SYNTHETIC_API_KEY
    assert seen[0].headers["DD-APPLICATION-KEY"] == _SYNTHETIC_APP_KEY
    assert not failures, f"engine must not fail the target: {failures}"
    assert findings, "the engine must persist a finding"
    args, kwargs = findings[0]
    assert args[0] == "application"
    assert kwargs["target_name"] == "datadog-logs"
    assert kwargs["path"] == "logs/events"
    assert kwargs["file_name"] == "message"
    assert kwargs["sensitivity_level"] in ("HIGH", "MEDIUM")
    assert SYNTHETIC_CPF_FORMATTED not in repr(findings)
    assert message not in repr(findings)


def test_datadog_tier_feature_is_explicit():
    from core.connector_registry import tier_feature_for_target
    from core.licensing.tier_features import FEATURE_TIER_MAP, Tier, get_required_tier

    feature = tier_feature_for_target({"type": "datadog"})
    assert feature == "connector_datadog"
    assert feature in FEATURE_TIER_MAP
    assert get_required_tier(feature) == Tier.ENTERPRISE


def test_datadog_strict_credential_gate_uses_vendor_host(
    tmp_path, monkeypatch, datadog_env
):
    """Strict host gate: vendor allowlist binds the Datadog API host (#2103)."""
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", "api.datadoghq.com")
    assert load_config(_write_config(tmp_path))["targets"][0]["type"] == "datadog"

    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", "elsewhere.example")
    with pytest.raises(ValueError, match="allowlisted|allowed_hosts|credential"):
        load_config(_write_config(tmp_path))


def test_unset_datadog_key_env_warns_at_load(tmp_path, monkeypatch, datadog_env):
    """An unset *_from_env variable warns at config load, like the other auth keys."""
    monkeypatch.delenv("DATADOG_API_KEY")
    with pytest.warns(UserWarning, match="DATADOG_API_KEY"):
        load_config(_write_config(tmp_path))


def test_root_level_env_name_is_ignored(monkeypatch, datadog_env):
    """Only auth.<key> names an env var: a root key would skip the loader gate."""
    from connectors.datadog_connector import _env_credential

    monkeypatch.setenv("UNRELATED_SECRET", "not-a-datadog-key")
    name, value = _env_credential(
        {"api_key_from_env": "UNRELATED_SECRET"},
        "api_key_from_env",
        "DATADOG_API_KEY",
    )
    assert name == "DATADOG_API_KEY"
    assert value == _SYNTHETIC_API_KEY
