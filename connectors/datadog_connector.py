"""
Datadog Logs connector (#2521): read-only scan source, v1.8.1.

Auth: ``DD-API-KEY`` / ``DD-APPLICATION-KEY`` headers, values read from environment
variable *names* referenced in config — never from committed config values.
Outbound HTTP uses ``connectors.url_guard`` host pinning (#1552).

Target type: ``datadog``. Required config keys: ``name``, ``type``, ``query``.
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote, urlencode, urlparse

from core.about import get_http_user_agent
from core.connector_registry import register
from core.suggested_review import (
    SUGGESTED_REVIEW_PATTERN,
    augment_low_id_like_for_persist,
)
from core.validation import clean_error

from .url_guard import (
    build_pinned_httpx_client,
    classify_outbound_url,
    merge_host_pins,
    target_allows_private,
)

try:
    import httpx

    _HTTPX_AVAILABLE = True
except ImportError:
    _HTTPX_AVAILABLE = False
    httpx = None

_DEFAULT_API_BASE = "https://api.datadoghq.com"
_DEFAULT_API_KEY_ENV = "DATADOG_API_KEY"
_DEFAULT_APP_KEY_ENV = "DATADOG_APP_KEY"
_SAMPLE_HARD_CAP = 100
_MAX_PAGES = 5
_MAX_MESSAGE_CHARS = 500
_EVENTS_PATH = "/api/v2/logs/events"

# Canonical Datadog Logs API v2 hosts only. A free-form base_url would receive
# the DD-API-KEY / DD-APPLICATION-KEY headers on an arbitrary public host
# (same class as #1607), so the origin is allowlisted before auth is attached.
_ALLOWED_API_HOSTS = frozenset(
    {
        "api.datadoghq.com",
        "api.datadoghq.eu",
        "api.us3.datadoghq.com",
        "api.us5.datadoghq.com",
        "api.ap1.datadoghq.com",
        "api.ddog-gov.com",
    }
)
_INLINE_CREDENTIAL_KEYS = (
    "api_key",
    "app_key",
    "application_key",
    "token",
    "client_secret",
)


def normalize_datadog_api_base_url(raw: str | None) -> str:
    """Return a normalized allowlisted Datadog API base URL or raise ``ValueError`` (#2521)."""
    candidate = (raw or "").strip() or _DEFAULT_API_BASE
    parsed = urlparse(candidate)
    if parsed.scheme.lower() != "https":
        raise ValueError("Datadog base_url must use https:// (#2521).")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_API_HOSTS:
        raise ValueError(f"Datadog base_url host {host!r} is not allowlisted (#2521).")
    if parsed.username or parsed.password:
        raise ValueError("Datadog base_url must not include userinfo (#2521).")
    if parsed.port not in (None, 443):
        raise ValueError("Datadog base_url must use default HTTPS port 443 (#2521).")
    if (parsed.path or "") not in ("", "/"):
        raise ValueError("Datadog base_url must not include a path (#2521).")
    if parsed.query or parsed.fragment:
        raise ValueError("Datadog base_url must not include query or fragment (#2521).")
    return f"https://{host}"


def _auth_config(target: dict[str, Any]) -> dict[str, Any]:
    auth = target.get("auth")
    return auth if isinstance(auth, dict) else {}


def _reject_inline_credentials(target: dict[str, Any]) -> None:
    """Only env var *names* belong in config; never a credential value (#2521)."""
    for where, mapping in (("", target), ("auth.", _auth_config(target))):
        for key in _INLINE_CREDENTIAL_KEYS:
            if key in mapping:
                raise ValueError(
                    f"Datadog target: {where}{key} is not accepted (#2521); "
                    "use auth.<credential>_from_env with an env var name."
                )


def _env_credential(
    target: dict[str, Any], key: str, default_name: str
) -> tuple[str, str]:
    """Resolve (env var name, value) from the environment; never from config values."""
    name = str(_auth_config(target).get(key) or default_name).strip()
    return name, (os.environ.get(name) or "").strip()


class DatadogConnector:
    """Read-only scanner of Datadog Logs API v2 events, with a sample cap."""

    def __init__(
        self,
        target_config: dict[str, Any],
        scanner: Any,
        db_manager: Any,
        sample_limit: int = 5,
        detection_config: dict[str, Any] | None = None,
    ):
        self.config = target_config
        self.scanner = scanner
        self.db_manager = db_manager
        self.detection_config = detection_config or {}
        self.sample_limit = min(max(int(sample_limit), 1), _SAMPLE_HARD_CAP)
        self._client: Any = None
        self._base_url = _DEFAULT_API_BASE
        self._query = ""
        self._time_from = "now-1h"
        self._time_to = "now"
        # Masking inputs for run() failure details (#2593): the two key values
        # read from the environment in connect(); empty until then.
        self._api_key = ""
        self._app_key = ""

    def connect(self) -> None:
        if not _HTTPX_AVAILABLE or httpx is None:
            raise RuntimeError("httpx is required for the Datadog connector (#2521)")
        # Host allowlist BEFORE any credential is attached (#1607 pattern).
        self._base_url = normalize_datadog_api_base_url(self.config.get("base_url"))
        from config.loader import assert_explicit_destination_allowlisted

        assert_explicit_destination_allowlisted(self.config, "datadog target")
        _reject_inline_credentials(self.config)
        api_name, api_key = _env_credential(
            self.config, "api_key_from_env", _DEFAULT_API_KEY_ENV
        )
        app_name, app_key = _env_credential(
            self.config, "app_key_from_env", _DEFAULT_APP_KEY_ENV
        )
        # Keep the values so run() can mask them from every failure detail (#2593).
        self._api_key = api_key
        self._app_key = app_key
        for name, value in ((api_name, api_key), (app_name, app_key)):
            if not value:
                raise ValueError(
                    f"Datadog auth failed: set env {name} (#2521). "
                    "Never put the key in committed config."
                )
        self._query = str(self.config.get("query") or "").strip()
        if not self._query:
            raise ValueError("Datadog requires a non-empty query as read scope (#2521)")
        self._time_from = str(self.config.get("time_from") or "now-1h").strip()
        self._time_to = str(self.config.get("time_to") or "now").strip()
        allow_private = target_allows_private(self.config)
        rej, ips = classify_outbound_url(
            self._base_url, allow_private=allow_private, label="base_url"
        )
        if rej is not None:
            # Structured routing (#2593): DNS / empty resolution -> unreachable;
            # any other rejection (scheme, private address, ...) -> config_error.
            if rej.kind in ("dns_failed", "no_addresses"):
                raise RuntimeError(rej.message)
            raise ValueError(rej.message)
        host_pins: dict[str, list[str]] = {}
        merge_host_pins(host_pins, self._base_url, ips)
        connect_s = float(self.config.get("connect_timeout_seconds", 25))
        read_s = float(self.config.get("read_timeout_seconds", 90))
        timeout = httpx.Timeout(read_s, connect=connect_s, read=read_s)
        client_kwargs: dict[str, Any] = {
            "base_url": self._base_url,
            "headers": {
                "User-Agent": get_http_user_agent(),
                "DD-API-KEY": api_key,
                "DD-APPLICATION-KEY": app_key,
                "Accept": "application/json",
            },
            "timeout": timeout,
        }
        self._client = build_pinned_httpx_client(host_to_ips=host_pins, **client_kwargs)

    def close(self) -> None:
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def _get_page(self, cursor: str | None) -> dict[str, Any]:
        """GET one page of log events; read-only params only (#2521)."""
        if not self._client:
            raise RuntimeError("Datadog client not connected")
        params: dict[str, Any] = {
            "filter[query]": self._query,
            "filter[from]": self._time_from,
            "filter[to]": self._time_to,
            "page[limit]": self.sample_limit,
        }
        if cursor:
            params["page[cursor]"] = cursor
        query = urlencode(params, quote_via=quote)
        r = self._client.get(f"{_EVENTS_PATH}?{query}")
        r.raise_for_status()
        return r.json() if r.content else {}

    def _iter_messages(self) -> tuple[list[str], bool]:
        """Collect at most ``sample_limit`` messages; bool = cursor left unread."""
        messages: list[str] = []
        cursor: str | None = None
        pages = 0
        truncated = False
        while len(messages) < self.sample_limit and pages < _MAX_PAGES:
            data = self._get_page(cursor)
            pages += 1
            items = data.get("data") or []
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                attrs = item.get("attributes")
                if not isinstance(attrs, dict):
                    continue
                raw = attrs.get("message")
                if isinstance(raw, str) and raw:
                    messages.append(raw[:_MAX_MESSAGE_CHARS])
                if len(messages) >= self.sample_limit:
                    truncated = index < len(items) - 1
                    break
            meta = data.get("meta") or {}
            page = meta.get("page") if isinstance(meta, dict) else None
            next_cursor = page.get("after") if isinstance(page, dict) else None
            cursor = (
                next_cursor if isinstance(next_cursor, str) and next_cursor else None
            )
            if not cursor:
                break
        return messages, bool(cursor) or truncated

    def _report_finding(self, target_name: str, sample_text: str) -> None:
        """Save only metadata about the finding, never the sampled values (#2521)."""
        result = self.scanner.scan_column("message", sample_text)
        result = augment_low_id_like_for_persist(
            result, "message", self.detection_config
        )
        hi_med = result.get("sensitivity_level") in ("HIGH", "MEDIUM")
        suggested = result.get("pattern_detected") == SUGGESTED_REVIEW_PATTERN
        if not hi_med and not suggested:
            return
        self.db_manager.save_finding(
            "application",
            target_name=target_name,
            path="logs/events",
            file_name="message",
            data_type="application/json",
            sensitivity_level=result.get("sensitivity_level", "MEDIUM"),
            pattern_detected=result.get("pattern_detected", ""),
            norm_tag=result.get("norm_tag", ""),
            ml_confidence=result.get("ml_confidence") or 0,
        )

    def run(self) -> None:
        target_name = self.config.get("name", "Datadog")
        if not _HTTPX_AVAILABLE:
            self.db_manager.save_failure(
                target_name, "error", "httpx not installed (#2521)"
            )
            return
        try:
            self.connect()
        except ValueError as e:
            self.db_manager.save_failure(
                target_name,
                "config_error",
                clean_error(e, known_secrets=(self._api_key, self._app_key)),
            )
            return
        except Exception as e:
            self.db_manager.save_failure(
                target_name,
                "unreachable",
                clean_error(e, known_secrets=(self._api_key, self._app_key)),
            )
            return
        try:
            samples, cursor_left = self._iter_messages()
            if cursor_left:
                self.db_manager.save_failure(
                    target_name,
                    "limit_reached",
                    f"Datadog logs: sample cap reached; {len(samples)} messages "
                    "read, later logs not scanned (#2521)",
                )
            if samples:
                self._report_finding(target_name, " ".join(samples))
        except Exception as e:
            self.db_manager.save_failure(
                target_name,
                "error",
                clean_error(e, known_secrets=(self._api_key, self._app_key)),
            )
        finally:
            self.close()


if _HTTPX_AVAILABLE:
    register("datadog", DatadogConnector, ["name", "type"])
