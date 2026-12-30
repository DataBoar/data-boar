"""Datadog Logs connector tests (#2521): read-only scope, env-only auth, sample cap,
findings without raw values, against a simulated API (httpx.MockTransport, no network).
"""

from __future__ import annotations

import ipaddress
from unittest.mock import MagicMock, patch

import httpx
import pytest

from config.loader import OperatorCredentialHostError
from connectors.datadog_connector import (
    _DEFAULT_API_KEY_ENV,
    _DEFAULT_APP_KEY_ENV,
    _HTTPX_AVAILABLE,
    _MAX_PAGES,
    _SAMPLE_HARD_CAP,
    DatadogConnector,
    normalize_datadog_api_base_url,
)
from connectors.url_guard import OutboundUrlRejection
from tests.fixtures.datadog.synthetic_logs import (
    SYNTHETIC_QUERY,
    logs_page,
    marker_messages,
    pii_log_message,
)
from tests.fixtures.hubspot.synthetic_crm import SYNTHETIC_CPF_FORMATTED

_SYNTHETIC_API_KEY = "synthetic-dd-api-key-not-real"
_SYNTHETIC_APP_KEY = "synthetic-dd-app-key-not-real"
_EVENTS_PATH = "/api/v2/logs/events"
_ALLOWED_PARAMS = {
    "filter[query]",
    "filter[from]",
    "filter[to]",
    "page[limit]",
    "page[cursor]",
}


def _cfg(**overrides):
    cfg = {"name": "datadog-logs", "type": "datadog", "query": SYNTHETIC_QUERY}
    cfg.update(overrides)
    return cfg


@pytest.fixture
def datadog_keys(monkeypatch):
    monkeypatch.setenv(_DEFAULT_API_KEY_ENV, _SYNTHETIC_API_KEY)
    monkeypatch.setenv(_DEFAULT_APP_KEY_ENV, _SYNTHETIC_APP_KEY)


def _scanner_mock(level: str = "LOW", pattern: str = ""):
    scanner = MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": level,
        "pattern_detected": pattern,
        "norm_tag": "",
        "ml_confidence": 0,
    }
    return scanner


def _run(pages, *, cfg=None, scanner=None, sample_limit=5, connect_only=False):
    """Run the connector against a simulated Logs API; return observed evidence."""
    seen: list[httpx.Request] = []
    client_kwargs: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "GET", "connector must never write to the API"
        assert request.url.path == _EVENTS_PATH
        cursor = request.url.params.get("page[cursor]")
        assert cursor is None or cursor in pages, f"unexpected cursor {cursor}"
        payload = pages[cursor]
        return httpx.Response(200, json=payload, request=request)

    def client_factory(**kwargs):
        client_kwargs.append(kwargs)
        return httpx.Client(
            base_url=kwargs["base_url"],
            headers=kwargs["headers"],
            transport=httpx.MockTransport(handler),
        )

    dbm = MagicMock()
    connector = DatadogConnector(
        cfg or _cfg(), scanner or _scanner_mock(), dbm, sample_limit=sample_limit
    )
    with (
        patch(
            "connectors.datadog_connector.classify_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ) as mock_resolve,
        patch(
            "connectors.datadog_connector.build_pinned_httpx_client",
            side_effect=client_factory,
        ) as mock_client,
    ):
        if connect_only:
            connector.connect()
            connector.close()
        else:
            connector.run()
    return dbm, seen, client_kwargs, mock_resolve, mock_client, connector


def test_simulated_api_receives_only_get_and_env_auth_headers(datadog_keys):
    _, seen, _, _, _, _ = _run({None: logs_page(marker_messages(3))})
    assert seen, "the simulated API must receive the read request"
    for req in seen:
        assert req.method == "GET"
        assert req.url.path == _EVENTS_PATH
        assert req.headers["DD-API-KEY"] == _SYNTHETIC_API_KEY
        assert req.headers["DD-APPLICATION-KEY"] == _SYNTHETIC_APP_KEY


def test_scope_params_stay_read_only_and_minimal(datadog_keys):
    _, seen, _, _, _, _ = _run({None: logs_page(marker_messages(2))})
    params = seen[0].url.params
    assert params["filter[query]"] == SYNTHETIC_QUERY
    assert params["filter[from]"] and params["filter[to]"]
    assert 1 <= int(params["page[limit]"]) <= _SAMPLE_HARD_CAP
    assert set(params.keys()) <= _ALLOWED_PARAMS


def test_empty_query_is_refused_before_any_request(datadog_keys):
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(query="  "), _scanner_mock(), dbm, sample_limit=5)
    with pytest.raises(ValueError, match="query"):
        connector.connect()
    dbm.save_failure.assert_not_called()


def test_detects_pii_in_log_message(datadog_keys):
    from core.scanner import DataScanner

    dbm, _, _, _, _, _ = _run(
        {None: logs_page([pii_log_message()])}, scanner=DataScanner()
    )
    assert dbm.save_finding.called
    call = dbm.save_finding.call_args_list[0]
    assert call.args[0] == "application"
    assert call.kwargs["target_name"] == "datadog-logs"
    assert call.kwargs["path"] == "logs/events"
    assert call.kwargs["file_name"] == "message"
    assert call.kwargs["sensitivity_level"] in ("HIGH", "MEDIUM")


def test_findings_and_failures_carry_no_raw_values(datadog_keys):
    from core.scanner import DataScanner

    message = pii_log_message()
    dbm, _, _, _, _, _ = _run({None: logs_page([message])}, scanner=DataScanner())
    reported = [
        repr(c.args) + repr(c.kwargs)
        for c in dbm.save_finding.call_args_list + dbm.save_failure.call_args_list
    ]
    assert reported
    for text in reported:
        assert SYNTHETIC_CPF_FORMATTED not in text
        assert message not in text
        assert _SYNTHETIC_API_KEY not in text
        assert _SYNTHETIC_APP_KEY not in text


def test_sample_cap_limits_messages_read(datadog_keys):
    cap = 3
    _, seen, _, _, _, _ = _run({None: logs_page(marker_messages(10))}, sample_limit=cap)
    assert int(seen[0].url.params["page[limit]"]) == cap
    assert len(seen) == 1, "must not paginate past the sample cap"


def test_sample_cap_is_clamped_to_hard_cap(datadog_keys):
    _, seen, _, _, _, connector = _run(
        {None: logs_page(marker_messages(200))}, sample_limit=1000
    )
    assert connector.sample_limit == _SAMPLE_HARD_CAP
    assert int(seen[0].url.params["page[limit]"]) <= _SAMPLE_HARD_CAP


def test_pagination_follows_cursor_and_stops_at_cap(datadog_keys):
    pages = {
        None: logs_page(marker_messages(2), after="cur-1"),
        "cur-1": logs_page(marker_messages(2), after="cur-2"),
        "cur-2": logs_page(marker_messages(2), after="cur-3"),
    }
    _, seen, _, _, _, _ = _run(pages, sample_limit=5)
    cursors = [r.url.params.get("page[cursor]") for r in seen]
    assert cursors[0] is None
    assert cursors[1:] == ["cur-1", "cur-2"]
    assert len(seen) == 3, "sample cap stops pagination before cur-3"


def test_page_cap_is_reported_as_visible_failure(datadog_keys):
    loop = logs_page(marker_messages(2), after="cur-loop")
    dbm, seen, _, _, _, _ = _run(
        {None: loop, "cur-loop": loop}, sample_limit=_SAMPLE_HARD_CAP
    )
    assert len(seen) <= _MAX_PAGES
    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "limit_reached"
    assert SYNTHETIC_CPF_FORMATTED not in repr(call)


def test_inline_credentials_refused_before_any_client(datadog_keys):
    cfg = _cfg(auth={"api_key": "literal-secret-must-not-be-used"})
    with pytest.raises(ValueError, match="auth.api_key") as exc:
        DatadogConnector(cfg, _scanner_mock(), MagicMock()).connect()
    assert "literal-secret-must-not-be-used" not in str(exc.value)


def test_connect_requires_env_var_names_and_never_copies_values(monkeypatch):
    monkeypatch.delenv(_DEFAULT_API_KEY_ENV, raising=False)
    monkeypatch.delenv(_DEFAULT_APP_KEY_ENV, raising=False)
    with pytest.raises(ValueError, match=_DEFAULT_API_KEY_ENV):
        DatadogConnector(_cfg(), _scanner_mock(), MagicMock()).connect()


def test_credentials_are_env_references_not_config_values(datadog_keys):
    cfg = _cfg(
        auth={
            "api_key_from_env": _DEFAULT_API_KEY_ENV,
            "app_key_from_env": _DEFAULT_APP_KEY_ENV,
        }
    )
    _, _, client_kwargs, _, _, connector = _run(
        {None: logs_page(marker_messages(1))}, cfg=cfg
    )
    assert connector.config["auth"] == {
        "api_key_from_env": _DEFAULT_API_KEY_ENV,
        "app_key_from_env": _DEFAULT_APP_KEY_ENV,
    }
    assert "token" not in connector.config["auth"]
    assert client_kwargs[0]["headers"]["DD-API-KEY"] == _SYNTHETIC_API_KEY


def test_connect_uses_url_guard(datadog_keys):
    _, _, client_kwargs, mock_resolve, mock_client, _ = _run(
        {None: logs_page(marker_messages(1))}, connect_only=True
    )
    mock_resolve.assert_called()
    assert mock_resolve.call_args.kwargs.get("label") == "base_url"
    assert "host_to_ips" in mock_client.call_args.kwargs


def test_base_url_allowlist_accepts_only_datadog_api_hosts():
    assert normalize_datadog_api_base_url(None) == "https://api.datadoghq.com"
    assert normalize_datadog_api_base_url("") == "https://api.datadoghq.com"
    assert (
        normalize_datadog_api_base_url("https://api.datadoghq.eu/")
        == "https://api.datadoghq.eu"
    )
    assert (
        normalize_datadog_api_base_url("https://API.US3.DATADOGHQ.COM")
        == "https://api.us3.datadoghq.com"
    )


@pytest.mark.parametrize(
    "bad",
    [
        "https://attacker.example",
        "https://api.datadoghq.com.attacker.example",
        "http://api.datadoghq.com",
        "https://user:pass@api.datadoghq.com",
        "https://api.datadoghq.com:8443",
        "https://api.datadoghq.com/api/v2",
        "https://api.datadoghq.com?x=1",
    ],
)
def test_base_url_rejects_key_exfiltration_hosts(bad, datadog_keys):
    with pytest.raises(ValueError, match="#2521"):
        normalize_datadog_api_base_url(bad)
    with (
        patch("connectors.datadog_connector.build_pinned_httpx_client") as mock_client,
        patch("connectors.datadog_connector.classify_outbound_url") as mock_resolve,
    ):
        with pytest.raises(ValueError, match="#2521"):
            DatadogConnector(_cfg(base_url=bad), _scanner_mock(), MagicMock()).connect()
        mock_client.assert_not_called()
        mock_resolve.assert_not_called()


def test_registers_datadog_type_in_connector_registry():
    import connectors.datadog_connector
    from core.connector_registry import get_connector

    assert connectors.datadog_connector.DatadogConnector is DatadogConnector
    assert _HTTPX_AVAILABLE
    cls, keys = get_connector("datadog")
    assert cls is DatadogConnector
    assert "name" in keys and "type" in keys


def test_engine_import_resolves_datadog_target_without_direct_import():
    """Importing core.engine must load/register the connector (#2521).

    Clean subprocess: no connector module imported by the test script itself, so
    collection order of this suite cannot hide a missing engine-side import.
    """
    import subprocess
    import sys

    script = (
        "import sys\n"
        "import core.engine\n"
        "assert 'connectors.datadog_connector' in sys.modules\n"
        "from core.connector_registry import get_connector\n"
        "target = {'type': 'datadog', 'name': 'datadog-logs'}\n"
        "cls, keys = get_connector(target['type'])\n"
        "print(cls.__name__, ','.join(keys))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert "DatadogConnector name,type" in result.stdout


def test_strict_credential_gate_default_env_names_datadog(monkeypatch):
    """Strict gate applies to default DATADOG_API_KEY / DATADOG_APP_KEY when no auth block."""
    from config.loader import load_config
    import tempfile
    import os

    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", "elsewhere.example")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(
            "sqlite_path: 'test.db'\n"
            "targets:\n"
            "  - name: datadog-logs\n"
            "    type: datadog\n"
            "    query: 'test'\n"
            "file_scan:\n"
            "  sample_limit: 5\n"
        )
        path = f.name

    try:
        with pytest.raises(
            OperatorCredentialHostError, match="allowlisted|allowed_hosts|credential"
        ):
            load_config(path)
    finally:
        os.unlink(path)


def test_strict_credential_gate_default_env_names_hubspot(monkeypatch):
    """Strict gate applies to default HUBSPOT_PRIVATE_APP_TOKEN when no auth block."""
    from config.loader import load_config
    import tempfile
    import os

    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", "elsewhere.example")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(
            "sqlite_path: 'test.db'\n"
            "targets:\n"
            "  - name: crm-hubspot\n"
            "    type: hubspot\n"
            "    objects: ['contacts']\n"
            "file_scan:\n"
            "  sample_limit: 5\n"
        )
        path = f.name

    try:
        with pytest.raises(
            OperatorCredentialHostError, match="allowlisted|allowed_hosts|credential"
        ):
            load_config(path)
    finally:
        os.unlink(path)


def test_inline_api_key_at_root_refused(monkeypatch):
    """load_config of datadog target with api_key at root raises ValueError."""
    from config.loader import load_config
    import tempfile
    import os

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(
            "sqlite_path: 'test.db'\n"
            "targets:\n"
            "  - name: datadog-logs\n"
            "    type: datadog\n"
            "    query: 'test'\n"
            "    api_key: 'literal-secret'\n"
            "file_scan:\n"
            "  sample_limit: 5\n"
        )
        path = f.name

    try:
        with pytest.raises(ValueError, match="api_key") as exc:
            load_config(path)
        assert "literal-secret" not in str(exc.value)
    finally:
        os.unlink(path)


def test_inline_app_key_in_auth_refused(monkeypatch):
    """load_config of datadog target with auth.app_key raises ValueError."""
    from config.loader import load_config
    import tempfile
    import os

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(
            "sqlite_path: 'test.db'\n"
            "targets:\n"
            "  - name: datadog-logs\n"
            "    type: datadog\n"
            "    query: 'test'\n"
            "    auth:\n"
            "      app_key: 'literal-secret'\n"
            "file_scan:\n"
            "  sample_limit: 5\n"
        )
        path = f.name

    try:
        with pytest.raises(ValueError, match="app_key") as exc:
            load_config(path)
        assert "literal-secret" not in str(exc.value)
    finally:
        os.unlink(path)


def test_iter_messages_cap_hit_mid_page_reports_truncated(datadog_keys):
    """sample_limit=5, one page with 8 messages and no cursor -> returns 5 messages and True."""
    from connectors.datadog_connector import DatadogConnector
    from unittest.mock import MagicMock
    import ipaddress

    dbm = MagicMock()
    scanner = MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": "LOW",
        "pattern_detected": "",
        "norm_tag": "",
        "ml_confidence": 0,
    }
    connector = DatadogConnector(_cfg(), scanner, dbm, sample_limit=5)

    # Create a page with 8 messages
    messages = [f"message {i}" for i in range(8)]
    page_data = {
        "data": [{"attributes": {"message": m}} for m in messages],
        "meta": {"page": {}},
    }

    with (
        patch(
            "connectors.datadog_connector.classify_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ),
        patch("connectors.datadog_connector.build_pinned_httpx_client") as mock_client,
    ):
        mock_client_instance = MagicMock()
        mock_client_instance.get.return_value = MagicMock(
            status_code=200, json=lambda: page_data, content=b"{}"
        )
        mock_client.return_value = mock_client_instance

        connector.connect()
        collected, cursor_left = connector._iter_messages()

    assert len(collected) == 5
    assert cursor_left is True  # Truncated mid-page


def test_iter_messages_cap_exact_page_no_truncated(datadog_keys):
    """sample_limit=5, one page with exactly 5 messages and no cursor -> returns 5 messages and False."""
    from connectors.datadog_connector import DatadogConnector
    from unittest.mock import MagicMock
    import ipaddress

    dbm = MagicMock()
    scanner = MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": "LOW",
        "pattern_detected": "",
        "norm_tag": "",
        "ml_confidence": 0,
    }
    connector = DatadogConnector(_cfg(), scanner, dbm, sample_limit=5)

    messages = [f"message {i}" for i in range(5)]
    page_data = {
        "data": [{"attributes": {"message": m}} for m in messages],
        "meta": {"page": {}},
    }

    with (
        patch(
            "connectors.datadog_connector.classify_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ),
        patch("connectors.datadog_connector.build_pinned_httpx_client") as mock_client,
    ):
        mock_client_instance = MagicMock()
        mock_client_instance.get.return_value = MagicMock(
            status_code=200, json=lambda: page_data, content=b"{}"
        )
        mock_client.return_value = mock_client_instance

        connector.connect()
        collected, cursor_left = connector._iter_messages()

    assert len(collected) == 5
    assert cursor_left is False  # Not truncated, exactly at cap with no more items


def test_run_missing_env_key_records_config_error(monkeypatch):
    """Missing env var for credentials -> config_error, not unreachable."""
    # Remove the env vars that the fixture set
    monkeypatch.delenv(_DEFAULT_API_KEY_ENV, raising=False)
    monkeypatch.delenv(_DEFAULT_APP_KEY_ENV, raising=False)

    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)
    connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "config_error"
    assert _DEFAULT_API_KEY_ENV in str(call.args[2])


def test_run_empty_query_records_config_error(datadog_keys):
    """Empty query in config -> config_error, not unreachable."""
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(query="  "), _scanner_mock(), dbm)
    connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "config_error"
    assert "query" in str(call.args[2]).lower()


def test_run_unresolvable_host_records_unreachable(datadog_keys):
    """DNS resolution failure -> unreachable, not config_error."""
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    with patch(
        "connectors.datadog_connector.classify_outbound_url",
        return_value=(
            OutboundUrlRejection(
                "dns_failed",
                "base_url rejected: DNS resolution failed for host "
                "'nonexistent.invalid' (getaddrinfo failed). "
                "Fail-closed — refusing outbound connect. (#1552)",
            ),
            [],
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "unreachable"


def test_run_private_loopback_address_records_config_error(datadog_keys):
    """Private/loopback resolved address -> config_error, not unreachable."""
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    with patch(
        "connectors.datadog_connector.classify_outbound_url",
        return_value=(
            OutboundUrlRejection(
                "non_global",
                "base_url rejected: host 'api.datadoghq.com' resolves to "
                "127.0.0.1 [loopback]. Scanning internal/private networks "
                "requires explicit opt-in — add 'allow_private_networks: true' "
                "to this target. (#832)",
            ),
            [],
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "config_error"
    assert (
        "private" in str(call.args[2]).lower()
        or "loopback" in str(call.args[2]).lower()
    )


def test_run_http_403_failure_does_not_leak_keys(datadog_keys):
    """HTTP 403 from events endpoint -> failure detail contains neither key value."""
    import ipaddress

    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"}, request=request)

    def client_factory(**kwargs):
        return httpx.Client(
            base_url=kwargs["base_url"],
            headers=kwargs["headers"],
            transport=httpx.MockTransport(handler),
        )

    with (
        patch(
            "connectors.datadog_connector.classify_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ),
        patch(
            "connectors.datadog_connector.build_pinned_httpx_client",
            side_effect=client_factory,
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    detail = str(call.args[2])
    assert _SYNTHETIC_API_KEY not in detail
    assert _SYNTHETIC_APP_KEY not in detail


# --- 5.29 (issue #2593): DNS vs config by structured kind; exact key masking --

_D529_API_KEY = "synthetic-api-key-0001"
_D529_APP_KEY = "synthetic-app-key-0002"


def test_D5_29_6_dns_failure_kind_records_unreachable(datadog_keys):
    """D5.29-6: a dns_failed kind (not the message text) routes to unreachable."""
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    with patch(
        "connectors.datadog_connector.classify_outbound_url",
        return_value=(
            OutboundUrlRejection(
                "dns_failed",
                "base_url rejected: DNS resolution failed for host "
                "'api.datadoghq.com' (getaddrinfo failed). "
                "Fail-closed — refusing outbound connect. (#1552)",
            ),
            [],
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "unreachable"


def test_D5_29_6_no_addresses_kind_records_unreachable(datadog_keys):
    """D5.29-6: a no_addresses kind routes to unreachable, like the DNS text did."""
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    with patch(
        "connectors.datadog_connector.classify_outbound_url",
        return_value=(
            OutboundUrlRejection(
                "no_addresses",
                "base_url rejected: host 'api.datadoghq.com' resolved to no "
                "addresses. Fail-closed — refusing outbound connect. (#1552)",
            ),
            [],
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "unreachable"


def test_D5_29_6_non_global_kind_records_config_error(datadog_keys):
    """D5.29-6: a non_global kind (resolves to 10.0.0.1 [private]) -> config_error."""
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    with patch(
        "connectors.datadog_connector.classify_outbound_url",
        return_value=(
            OutboundUrlRejection(
                "non_global",
                "base_url rejected: host 'api.datadoghq.com' resolves to "
                "10.0.0.1 [private (RFC1918 / ULA)]. Scanning internal/private "
                "networks requires explicit opt-in — add "
                "'allow_private_networks: true' to this target. (#832)",
            ),
            [],
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "config_error"


def test_D5_29_9_403_body_keys_never_reach_scan_failures(monkeypatch):
    """D5.29-9: a 403 whose body echoes the two keys leaves no key in any failure.

    The connector does not put the response body in the exception today, so the
    test raises the ``httpx.HTTPStatusError`` with that body as its message via
    a ``side_effect`` on the client (design 5.29, C3/D5.29-9).
    """
    import httpx

    monkeypatch.setenv(_DEFAULT_API_KEY_ENV, _D529_API_KEY)
    monkeypatch.setenv(_DEFAULT_APP_KEY_ENV, _D529_APP_KEY)
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    body = {"errors": [f"invalid key {_D529_API_KEY} / {_D529_APP_KEY}"]}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json=body, request=request)

    def client_factory(**kwargs):
        client = httpx.Client(
            base_url=kwargs["base_url"],
            headers=kwargs["headers"],
            transport=httpx.MockTransport(handler),
        )

        def _get(url, *args, **kwargs_):
            request = client.build_request("GET", url)
            response = handler(request)
            raise httpx.HTTPStatusError(
                f"403 {response.text}", request=request, response=response
            )

        client.get = _get
        return client

    with (
        patch(
            "connectors.datadog_connector.classify_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ),
        patch(
            "connectors.datadog_connector.build_pinned_httpx_client",
            side_effect=client_factory,
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    for call in dbm.save_failure.call_args_list:
        detail = str(call.args[2])
        assert _D529_API_KEY not in detail
        assert _D529_APP_KEY not in detail
        assert "***REDACTED***" in detail


def test_D5_29_10_network_failure_masks_known_keys(monkeypatch):
    """D5.29-10: a ConnectError whose message cites a key -> masked unreachable."""
    import httpx

    monkeypatch.setenv(_DEFAULT_API_KEY_ENV, _D529_API_KEY)
    monkeypatch.setenv(_DEFAULT_APP_KEY_ENV, _D529_APP_KEY)
    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    with (
        patch(
            "connectors.datadog_connector.classify_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ),
        patch(
            "connectors.datadog_connector.build_pinned_httpx_client",
            side_effect=httpx.ConnectError(f"connect failed, key {_D529_API_KEY}"),
        ),
    ):
        connector.run()

    assert dbm.save_failure.called
    call = dbm.save_failure.call_args_list[0]
    assert call.args[0] == "datadog-logs"
    assert call.args[1] == "unreachable"
    detail = str(call.args[2])
    assert _D529_API_KEY not in detail
    assert "***REDACTED***" in detail


def test_connect_refuses_non_approved_host_for_default_credentials(monkeypatch):
    """connect() refuses non-approved host for default credential env names with OperatorCredentialHostError."""
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", "approved.example")
    monkeypatch.setenv(_DEFAULT_API_KEY_ENV, "fake-key")
    monkeypatch.setenv(_DEFAULT_APP_KEY_ENV, "fake-app-key")

    dbm = MagicMock()
    connector = DatadogConnector(_cfg(), _scanner_mock(), dbm)

    with patch(
        "connectors.datadog_connector.classify_outbound_url",
        return_value=(None, [ipaddress.ip_address("1.2.3.4")]),
    ):
        with pytest.raises(
            OperatorCredentialHostError,
            match="outside DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS",
        ):
            connector.connect()


def test_connect_accepts_eu_base_url_when_approved(monkeypatch):
    """A .eu Datadog base_url that is approved loads and connects (mock transport, mock resolve)."""
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", "api.datadoghq.eu")
    monkeypatch.setenv(_DEFAULT_API_KEY_ENV, "fake-key")
    monkeypatch.setenv(_DEFAULT_APP_KEY_ENV, "fake-app-key")

    dbm = MagicMock()
    scanner = MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": "LOW",
        "pattern_detected": "",
        "norm_tag": "",
        "ml_confidence": 0,
    }
    connector = DatadogConnector(
        _cfg(base_url="https://api.datadoghq.eu"), scanner, dbm
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"data": [], "meta": {"page": {}}}, request=request
        )

    def client_factory(**kwargs):
        return httpx.Client(
            base_url=kwargs["base_url"],
            headers=kwargs["headers"],
            transport=httpx.MockTransport(handler),
        )

    with (
        patch(
            "connectors.datadog_connector.classify_outbound_url",
            return_value=(None, [ipaddress.ip_address("104.16.0.1")]),
        ),
        patch(
            "connectors.datadog_connector.build_pinned_httpx_client",
            side_effect=client_factory,
        ),
    ):
        connector.connect()
        # If we get here without exception, the .eu base_url was accepted
        assert connector._base_url == "https://api.datadoghq.eu"
        connector.close()
