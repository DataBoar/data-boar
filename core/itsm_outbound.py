"""Post-scan ITSM incident sync (Jira REST / ServiceNow Table API, #2487).

Creates or updates incidents from finding **metadata** only. Dedupes on a stable
finding fingerprint. Transport mirrors ``findings_push`` (pinned IP, no redirects).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import logging
import os
import re
import sqlite3
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from config.loader import normalize_itsm, validate_findings_push_url
from connectors.url_guard import (
    resolve_and_validate_outbound_url,
    target_allows_private,
)
from core.about import get_about_info
from core.findings_common import (
    FindingRecord,
    collect_session_findings,
    compute_session_delta,
)
from core.findings_push import redacted_destination
from core.licensing.errors import FeatureTierBlockedError
from core.licensing.feature_gate import require_feature

ITSM_FEATURE = "findings_siem_push"
RESPONSE_READ_LIMIT = 64 * 1024
_RETRY_STATUSES = frozenset({408, 425, 429})
# A service that is down must not cost a full retry cycle per finding.
_MAX_CONSECUTIVE_SEARCH_FAILURES = 5
# Pause before looking for a ticket whose create got no clear answer.
_UNCONFIRMED_CREATE_WAIT_SECONDS = 2.0
_TOKEN_RE = re.compile(r"^[\x21-\x7e]{1,4096}$")
_JIRA_ISSUE_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")
_SNOW_SYS_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_DEDUPE_SCHEMA = """
CREATE TABLE IF NOT EXISTS itsm_ticket_links (
    fingerprint TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    ticket_ref TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (fingerprint, scope_key)
);
"""

_SENSITIVITY_JIRA_PRIORITY = {
    "CRITICAL": "Highest",
    "HIGH": "High",
    "MEDIUM": "Medium",
    "LOW": "Low",
    "UNSPECIFIED": "Low",
}

_LOGGER = logging.getLogger("LGPDAudit")


class ItsmOutboundError(RuntimeError):
    """Fixed, redaction-safe ITSM failure description."""


class _UnconfirmedRequestError(ItsmOutboundError):
    """The request was sent, but nothing shows whether the service applied it."""


class _ConnectError(Exception):
    """No connection, so no request was sent. The argument is the reason."""


@dataclass(frozen=True)
class ItsmResult:
    status: str  # sent | skipped | failed
    channel: str  # jira | servicenow | ""
    detail: str
    created: int = 0
    commented: int = 0
    skipped: int = 0
    failed: int = 0
    truncated: int = 0  # findings left out by max_findings

    @property
    def ok(self) -> bool:
        return self.status == "sent"


def itsm_settings(config: dict[str, Any] | None) -> dict[str, Any] | None:
    n = (config or {}).get("notifications")
    if not isinstance(n, dict) or not bool(n.get("enabled", False)):
        return None
    settings = normalize_itsm(n.get("itsm"))
    if not settings["enabled"] or not settings["base_url"]:
        return None
    if not settings.get("auth_env"):
        return None
    return settings


def build_finding_summary(rec: FindingRecord, *, session_id: str) -> tuple[str, str]:
    """Title and description lines — metadata only (no samples)."""
    sens = (rec.sensitivity or "UNSPECIFIED").upper()
    patterns = ", ".join(rec.patterns) if rec.patterns else "—"
    loc = rec.location or rec.target or "unknown"
    target = rec.target or "—"
    norm = rec.norm_tag or "—"
    fp = rec.fingerprint()
    summary = (f"Data Boar finding ({sens}): {loc} — patterns: {patterns}")[:240]
    description = (
        f"Session: {session_id}\n"
        f"Fingerprint: {fp}\n"
        f"Source type: {rec.kind}\n"
        f"Target: {target}\n"
        f"Location: {loc}\n"
        f"Sensitivity: {sens}\n"
        f"Norm tag: {norm}\n"
        f"Patterns: {patterns}\n"
        f"metadata_only: true"
    )
    return summary, description


def _jira_priority(rec: FindingRecord) -> str:
    return _SENSITIVITY_JIRA_PRIORITY.get(
        (rec.sensitivity or "UNSPECIFIED").upper(), "Low"
    )


def _snow_urgency_impact(rec: FindingRecord) -> tuple[str, str]:
    sens = (rec.sensitivity or "UNSPECIFIED").upper()
    if sens in ("CRITICAL", "HIGH"):
        return "1", "1"
    if sens == "MEDIUM":
        return "2", "2"
    return "3", "3"


def _adf_text(text: str) -> dict[str, Any]:
    safe = text[:32_000]
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": safe}],
            }
        ],
    }


class ItsmDedupeStore:
    def __init__(self, path: str) -> None:
        self._path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        try:
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='itsm_ticket_links'"
            ).fetchone()
            ddl = (row[0] or "") if row else ""
            if ddl and "scope_key" not in ddl:
                conn.execute("DROP TABLE itsm_ticket_links")
            conn.executescript(_DEDUPE_SCHEMA)
            conn.commit()
        finally:
            conn.close()

    def get(self, fingerprint: str, scope_key: str) -> str | None:
        conn = sqlite3.connect(self._path)
        try:
            row = conn.execute(
                "SELECT ticket_ref FROM itsm_ticket_links "
                "WHERE fingerprint = ? AND scope_key = ?",
                (fingerprint, scope_key),
            ).fetchone()
        finally:
            conn.close()
        return str(row[0]) if row else None

    def put(self, fingerprint: str, scope_key: str, ticket_ref: str) -> None:
        now = time.time()
        conn = sqlite3.connect(self._path)
        try:
            conn.execute(
                "INSERT INTO itsm_ticket_links "
                "(fingerprint, scope_key, ticket_ref, updated_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(fingerprint, scope_key) DO UPDATE SET "
                "ticket_ref = excluded.ticket_ref, updated_at = excluded.updated_at",
                (fingerprint, scope_key, ticket_ref, now),
            )
            conn.commit()
        finally:
            conn.close()

    def delete(self, fingerprint: str, scope_key: str) -> None:
        conn = sqlite3.connect(self._path)
        try:
            conn.execute(
                "DELETE FROM itsm_ticket_links WHERE fingerprint = ? AND scope_key = ?",
                (fingerprint, scope_key),
            )
            conn.commit()
        finally:
            conn.close()


def _dedupe_scope(settings: dict[str, Any]) -> str:
    parsed = urlparse(settings["base_url"])
    host = (parsed.hostname or "").lower()
    port = parsed.port
    netloc = f"{host}:{port}" if port else host
    provider = settings["provider"]
    if provider == "jira":
        return f"jira|{netloc}|{settings['project_key']}"
    return f"servicenow|{netloc}"


def _dedupe_path(config: dict[str, Any], settings: dict[str, Any]) -> str:
    custom = (settings.get("dedupe_db_path") or "").strip()
    if custom:
        return custom
    base = config.get("sqlite_path") or "data_boar_audit.db"
    return str(Path(str(base)).parent / "itsm_ticket_links.sqlite")


def _auth_header(settings: dict[str, Any]) -> dict[str, str]:
    env_name = settings.get("auth_env") or ""
    token = (os.environ.get(env_name) or "").strip()
    if not token:
        raise ItsmOutboundError("auth token environment variable is not set or empty")
    if not _TOKEN_RE.fullmatch(token):
        raise ItsmOutboundError("auth token contains illegal characters")
    scheme = settings.get("auth_scheme") or "Bearer"
    if scheme == "Basic":
        user_env = settings.get("user_env") or ""
        user = (os.environ.get(user_env) or "").strip()
        if not user:
            raise ItsmOutboundError("basic auth user environment variable is not set")
        blob = base64.b64encode(f"{user}:{token}".encode()).decode("ascii")
        return {"Authorization": f"Basic {blob}"}
    value = f"{scheme} {token}" if scheme else token
    return {"Authorization": value}


def _connect_pinned(ips: list[str], port: int, timeout: float) -> Any:
    import socket

    last: OSError | None = None
    for ip in ips:
        try:
            return socket.create_connection((ip, port), timeout)
        except OSError as exc:
            last = exc
    raise last if last else OSError("no validated address to connect to")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, ips: list[str], timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._pin_ips = ips

    def connect(self) -> None:
        sock_timeout = float(self.timeout) if self.timeout is not None else 30.0
        self.sock = _connect_pinned(self._pin_ips, self.port, sock_timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int,
        ips: list[str],
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._pin_ips = ips
        self._tls_context = context

    def connect(self) -> None:
        sock_timeout = float(self.timeout) if self.timeout is not None else 30.0
        raw = _connect_pinned(self._pin_ips, self.port, sock_timeout)
        try:
            self.sock = self._tls_context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def _parse_json_object(raw: bytes, *, context: str) -> dict[str, Any]:
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ItsmOutboundError(f"invalid response ({context})") from exc
    if not isinstance(doc, dict):
        raise ItsmOutboundError(f"invalid response ({context})")
    return doc


def _tls_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _request_target(parsed: Any) -> str:
    path = parsed.path or "/"
    return f"{path}?{parsed.query}" if parsed.query else path


def _attempt(
    settings: dict[str, Any],
    parsed: Any,
    ips: list[str],
    *,
    method: str,
    path: str,
    body: bytes,
    headers: dict[str, str],
) -> tuple[int, bytes]:
    scheme = parsed.scheme.lower()
    port = parsed.port or (443 if scheme == "https" else 80)
    timeout = float(settings["timeout_seconds"])
    host = parsed.hostname or ""
    conn: http.client.HTTPConnection
    if scheme == "https":
        conn = _PinnedHTTPSConnection(host, port, ips, timeout, _tls_context())
    else:
        conn = _PinnedHTTPConnection(host, port, ips, timeout)
    try:
        try:
            conn.connect()
        except TimeoutError as exc:
            raise _ConnectError("timeout") from exc
        except ssl.SSLError:
            raise
        except OSError as exc:
            raise _ConnectError("connection error") from exc
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(RESPONSE_READ_LIMIT)
        return int(resp.status), raw
    finally:
        conn.close()


def _call_with_retry(
    settings: dict[str, Any],
    base_url: str,
    pinned: list[str],
    *,
    method: str,
    path: str,
    body: bytes,
    headers: dict[str, str],
    sleep: Callable[[float], None],
    creates: bool = False,
) -> bytes:
    """Send with bounded retries.

    ``creates`` marks a request that must not be applied twice: when the outcome is
    unknown it raises ``_UnconfirmedRequestError`` instead of sending it again.
    """
    parsed = urlparse(base_url)
    max_attempts = int(settings["max_attempts"])
    error = "unknown error"
    for attempt in range(max_attempts):
        retryable = True
        unconfirmed = False
        try:
            status, raw = _attempt(
                settings,
                parsed,
                pinned,
                method=method,
                path=path,
                body=body,
                headers=headers,
            )
        except _ConnectError as exc:
            error = str(exc)
        except TimeoutError:
            error, unconfirmed = "timeout", True
        except ssl.SSLError:
            error, retryable = "TLS error", False
        except (OSError, http.client.HTTPException):
            error, unconfirmed = "connection error", True
        else:
            if 200 <= status < 300:
                return raw
            if 300 <= status < 400:
                raise ItsmOutboundError("HTTP redirect not followed")
            error = f"HTTP {status}"
            retryable = status >= 500 or status in _RETRY_STATUSES
            unconfirmed = status >= 500 or status == 408
        if creates and unconfirmed:
            raise _UnconfirmedRequestError(f"{error}, create not confirmed")
        if not retryable or attempt == max_attempts - 1:
            raise ItsmOutboundError(error)
        sleep(0.5 * (2**attempt))
    raise ItsmOutboundError(error)


def _resolved_transport(
    settings: dict[str, Any],
) -> tuple[str, list[str]]:
    base_url = settings["base_url"]
    validate_findings_push_url(base_url)
    err, pinned = resolve_and_validate_outbound_url(
        base_url,
        allow_private=target_allows_private(settings),
        label="notifications.itsm.base_url",
    )
    if err:
        raise ItsmOutboundError(
            "destination rejected by SSRF guard "
            "(set allow_private_networks to opt in to a private host)"
        )
    import ipaddress

    if urlparse(base_url).scheme.lower() == "http" and not all(
        ipaddress.ip_address(str(ip)).is_loopback for ip in pinned
    ):
        raise ItsmOutboundError("plain http is allowed only to a loopback address")
    return base_url, [str(ip) for ip in pinned]


def _base_headers(settings: dict[str, Any]) -> dict[str, str]:
    about = get_about_info()
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Connection": "close",
        "User-Agent": f"data-boar/{about['version']}",
        **_auth_header(settings),
    }


def _fingerprint_label(fp: str) -> str:
    return f"data-boar-{fp}"


def _load_dedupe_secret(settings: dict[str, Any]) -> bytes | None:
    env_name = str(settings.get("dedupe_secret_env") or "").strip()
    if not env_name:
        return None
    raw = os.environ.get(env_name, "")
    if not raw:
        return None
    return raw.encode("utf-8")


def _integration_principal(settings: dict[str, Any]) -> str | None:
    user_env = str(settings.get("user_env") or "").strip()
    if not user_env:
        return None
    val = os.environ.get(user_env, "").strip()
    return val or None


def _hmac_digest(fp: str, secret: bytes) -> str:
    return hmac.new(secret, fp.encode("utf-8"), hashlib.sha256).hexdigest()


def _hmac_fingerprint_label(fp: str, secret: bytes) -> str:
    return f"data-boar-hmac-{_hmac_digest(fp, secret)[:32]}"


def _jira_dedupe_label(fp: str, settings: dict[str, Any]) -> str:
    secret = _load_dedupe_secret(settings)
    if secret:
        return _hmac_fingerprint_label(fp, secret)
    return _fingerprint_label(fp)


def _jira_create_labels(fp: str, settings: dict[str, Any]) -> list[str]:
    secret = _load_dedupe_secret(settings)
    if secret:
        return [_hmac_fingerprint_label(fp, secret)]
    return [_fingerprint_label(fp)]


def _reporter_matches_integration(reporter: dict[str, Any], principal: str) -> bool:
    principal_l = principal.lower()
    email = str(reporter.get("emailAddress") or "").lower()
    if email and email == principal_l:
        return True
    account_id = str(reporter.get("accountId") or "")
    if account_id and account_id == principal:
        return True
    name = str(reporter.get("name") or "").lower()
    return bool(name and name == principal_l)


def _jira_issue_is_trusted(
    settings: dict[str, Any], issue: dict[str, Any], fp: str
) -> bool:
    fields = issue.get("fields")
    if not isinstance(fields, dict):
        fields = {}
    labels_raw = fields.get("labels")
    labels = labels_raw if isinstance(labels_raw, list) else []
    reporter_raw = fields.get("reporter")
    reporter = reporter_raw if isinstance(reporter_raw, dict) else {}

    principal = _integration_principal(settings)
    if principal and _reporter_matches_integration(reporter, principal):
        return True

    secret = _load_dedupe_secret(settings)
    if secret:
        want = _hmac_fingerprint_label(fp, secret)
        if want in labels:
            return True
    return False


def _snow_correlation_id(fp: str, settings: dict[str, Any]) -> str:
    secret = _load_dedupe_secret(settings)
    if secret:
        token = _hmac_digest(fp, secret)[:24]
        return f"db-hmac-{token}"
    return f"db-{fp[:33]}"[:40]


def _snow_opener_matches(row: dict[str, Any], principal: str) -> bool:
    principal_l = principal.lower()
    for key in ("sys_created_by", "opened_by"):
        val = str(row.get(key) or "").lower()
        if val and val == principal_l:
            return True
    return False


def _snow_row_is_trusted(
    settings: dict[str, Any], row: dict[str, Any], fp: str
) -> bool:
    principal = _integration_principal(settings)
    if principal and _snow_opener_matches(row, principal):
        return True
    secret = _load_dedupe_secret(settings)
    if secret:
        corr = str(row.get("correlation_id") or "")
        if corr == _snow_correlation_id(fp, settings):
            return True
    return False


def _itsm_error_is_http_status(exc: ItsmOutboundError, status: int) -> bool:
    if not exc.args:
        return False
    return str(exc.args[0]) == f"HTTP {status}"


def _jira_jql_for_fingerprint(settings: dict[str, Any], fp: str) -> str:
    label = _jira_dedupe_label(fp, settings)
    project = settings["project_key"]
    return f'project = {project} AND labels = "{label}"'


def _api_path(base_url: str, suffix: str) -> str:
    """Join configured ``base_url`` path prefix with a REST suffix (Jira DC / SNOW)."""
    parsed = urlparse(base_url)
    prefix = (parsed.path or "").rstrip("/")
    tail = suffix if suffix.startswith("/") else f"/{suffix}"
    return f"{prefix}{tail}" if prefix else tail


def _is_jira_cloud(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    return host.endswith(".atlassian.net") or host == "api.atlassian.com"


def _jira_find_by_fingerprint(
    settings: dict[str, Any],
    pinned: list[str],
    fp: str,
    sleep: Callable[[float], None],
) -> str | None:
    jql = _jira_jql_for_fingerprint(settings, fp)
    body = json.dumps(
        {
            "jql": jql,
            "maxResults": 1,
            "fields": ["key", "reporter", "labels"],
        },
        separators=(",", ":"),
    ).encode("utf-8")
    base_url = settings["base_url"]

    def search(suffix: str) -> bytes:
        return _call_with_retry(
            settings,
            base_url,
            pinned,
            method="POST",
            path=_api_path(base_url, suffix),
            body=body,
            headers=_base_headers(settings),
            sleep=sleep,
        )

    if _is_jira_cloud(base_url):
        raw = search("/rest/api/3/search/jql")
    else:
        try:
            raw = search("/rest/api/3/search")
        except ItsmOutboundError as exc:
            # Cloud behind a custom domain: the old endpoint answers 410 Gone.
            if not _itsm_error_is_http_status(exc, 410):
                raise
            raw = search("/rest/api/3/search/jql")
    doc = _parse_json_object(raw, context="jira search")
    issues = doc.get("issues")
    if not isinstance(issues, list) or not issues:
        return None
    first = issues[0]
    if not isinstance(first, dict):
        return None
    if not _jira_issue_is_trusted(settings, first, fp):
        return None
    key = first.get("key")
    if key and _JIRA_ISSUE_KEY_RE.fullmatch(str(key)):
        return str(key)
    return None


def _jira_create(
    settings: dict[str, Any],
    pinned: list[str],
    *,
    summary: str,
    description: str,
    rec: FindingRecord,
    sleep: Callable[[float], None],
) -> str:
    fp = rec.fingerprint()
    body_obj = {
        "fields": {
            "project": {"key": settings["project_key"]},
            "issuetype": {"name": settings["issue_type"]},
            "summary": summary,
            "description": _adf_text(description),
            "priority": {"name": _jira_priority(rec)},
            "labels": _jira_create_labels(fp, settings),
        }
    }
    body = json.dumps(body_obj, separators=(",", ":")).encode("utf-8")
    base_url = settings["base_url"]
    raw = _call_with_retry(
        settings,
        base_url,
        pinned,
        method="POST",
        path=_api_path(base_url, "/rest/api/3/issue"),
        body=body,
        headers=_base_headers(settings),
        sleep=sleep,
        creates=True,
    )
    doc = _parse_json_object(raw, context="jira create")
    key = doc.get("key") or doc.get("id")
    if not key:
        raise ItsmOutboundError("jira response missing issue key")
    key_s = str(key)
    if not _JIRA_ISSUE_KEY_RE.fullmatch(key_s):
        raise ItsmOutboundError("jira response issue key failed validation")
    return key_s


def _jira_comment(
    settings: dict[str, Any],
    pinned: list[str],
    *,
    issue_key: str,
    description: str,
    sleep: Callable[[float], None],
) -> None:
    if not _JIRA_ISSUE_KEY_RE.fullmatch(issue_key):
        raise ItsmOutboundError("jira issue key failed validation")
    body = json.dumps({"body": _adf_text(description)}, separators=(",", ":")).encode(
        "utf-8"
    )
    base_url = settings["base_url"]
    path = _api_path(base_url, f"/rest/api/3/issue/{issue_key}/comment")
    _call_with_retry(
        settings,
        base_url,
        pinned,
        method="POST",
        path=path,
        body=body,
        headers=_base_headers(settings),
        sleep=sleep,
    )


def _snow_find_by_fingerprint(
    settings: dict[str, Any],
    pinned: list[str],
    fp: str,
    sleep: Callable[[float], None],
) -> str | None:
    correlation = _snow_correlation_id(fp, settings)
    query = f"correlation_id={correlation}^ORDERBYDESCsys_created_on"
    base_url = settings["base_url"]
    path = _api_path(base_url, "/api/now/table/incident")
    q = quote(query, safe="")
    raw = _call_with_retry(
        settings,
        base_url,
        pinned,
        method="GET",
        path=f"{path}?sysparm_query={q}&sysparm_limit=1",
        body=b"",
        headers=_base_headers(settings),
        sleep=sleep,
    )
    doc = _parse_json_object(raw, context="servicenow query")
    result = doc.get("result")
    if not isinstance(result, list) or not result:
        return None
    row = result[0]
    if not isinstance(row, dict) or not _snow_row_is_trusted(settings, row, fp):
        return None
    ref = row.get("sys_id") or row.get("number")
    if not ref:
        return None
    ref_s = str(ref)
    if _SNOW_SYS_ID_RE.fullmatch(ref_s):
        return ref_s
    if ref_s.startswith("INC") or ref_s.isdigit():
        return ref_s
    return None


def _snow_create(
    settings: dict[str, Any],
    pinned: list[str],
    *,
    summary: str,
    description: str,
    rec: FindingRecord,
    sleep: Callable[[float], None],
) -> str:
    fp = rec.fingerprint()
    urgency, impact = _snow_urgency_impact(rec)
    body_obj = {
        "short_description": summary[:160],
        "description": description,
        "urgency": urgency,
        "impact": impact,
        "correlation_id": _snow_correlation_id(fp, settings),
    }
    body = json.dumps(body_obj, separators=(",", ":")).encode("utf-8")
    base_url = settings["base_url"]
    raw = _call_with_retry(
        settings,
        base_url,
        pinned,
        method="POST",
        path=_api_path(base_url, "/api/now/table/incident"),
        body=body,
        headers=_base_headers(settings),
        sleep=sleep,
        creates=True,
    )
    doc = _parse_json_object(raw, context="servicenow create")
    result = doc.get("result")
    ref = None
    if isinstance(result, dict):
        ref = result.get("sys_id") or result.get("number")
    if not ref:
        raise ItsmOutboundError("servicenow response missing incident reference")
    ref_s = str(ref)
    if _SNOW_SYS_ID_RE.fullmatch(ref_s):
        return ref_s
    if ref_s.startswith("INC") or ref_s.isdigit():
        return ref_s
    raise ItsmOutboundError("servicenow response incident reference failed validation")


def _snow_comment(
    settings: dict[str, Any],
    pinned: list[str],
    *,
    sys_id: str,
    description: str,
    sleep: Callable[[float], None],
) -> None:
    if not _SNOW_SYS_ID_RE.fullmatch(sys_id):
        raise ItsmOutboundError("servicenow sys_id failed validation")
    body = json.dumps({"work_notes": description[:4000]}, separators=(",", ":")).encode(
        "utf-8"
    )
    base_url = settings["base_url"]
    path = _api_path(base_url, f"/api/now/table/incident/{sys_id}")
    _call_with_retry(
        settings,
        base_url,
        pinned,
        method="PATCH",
        path=path,
        body=body,
        headers=_base_headers(settings),
        sleep=sleep,
    )


def _find_ticket(
    settings: dict[str, Any],
    pinned: list[str],
    fp: str,
    sleep: Callable[[float], None],
) -> str | None:
    if settings["provider"] == "jira":
        return _jira_find_by_fingerprint(settings, pinned, fp, sleep=sleep)
    return _snow_find_by_fingerprint(settings, pinned, fp, sleep=sleep)


def _create_ticket(
    settings: dict[str, Any],
    pinned: list[str],
    *,
    summary: str,
    description: str,
    rec: FindingRecord,
    sleep: Callable[[float], None],
) -> str:
    """Create once. With no clear answer, look the ticket up instead of resending."""
    create = _jira_create if settings["provider"] == "jira" else _snow_create
    try:
        return create(
            settings,
            pinned,
            summary=summary,
            description=description,
            rec=rec,
            sleep=sleep,
        )
    except _UnconfirmedRequestError:
        sleep(_UNCONFIRMED_CREATE_WAIT_SECONDS)
        try:
            ticket_ref = _find_ticket(settings, pinned, rec.fingerprint(), sleep)
        except ItsmOutboundError:
            ticket_ref = None
        if ticket_ref:
            return ticket_ref
        raise


def _selected_findings(
    db_manager: Any, session_id: str, scope: str
) -> tuple[list[FindingRecord], str]:
    records, _failures = collect_session_findings(db_manager, session_id)
    delta = compute_session_delta(db_manager, session_id)
    if scope == "new" and delta.available:
        return [r for r in records if delta.is_new(r)], scope
    return records, "all"


def process_itsm_for_session(
    config: dict[str, Any],
    db_manager: Any,
    session_id: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> ItsmResult:
    """Sync ITSM tickets for one finished session. Never raises; no secrets in logs."""
    settings = itsm_settings(config)
    if settings is None:
        return ItsmResult("skipped", "", "itsm disabled")
    channel = settings["provider"]
    dest = redacted_destination(settings["base_url"])

    try:
        require_feature(config, ITSM_FEATURE)
    except FeatureTierBlockedError:
        _LOGGER.warning(
            "ITSM sync skipped: feature requires Pro+ (session=%s)", session_id
        )
        return ItsmResult("skipped", channel, "feature tier blocked")

    created = commented = skipped = failed = 0
    try:
        base_url, pinned = _resolved_transport(settings)
        dest = redacted_destination(base_url)
        store = ItsmDedupeStore(_dedupe_path(config, settings))
        dedupe_scope = _dedupe_scope(settings)
        selected, _scope = _selected_findings(
            db_manager, session_id, settings["findings_scope"]
        )
        in_scope = selected[: int(settings["max_findings"])]
        truncated = len(selected) - len(in_scope)
        search_failures = 0
        for index, rec in enumerate(in_scope):
            fp = rec.fingerprint()
            summary, description = build_finding_summary(rec, session_id=session_id)
            ticket_ref = store.get(fp, dedupe_scope)
            searched = not ticket_ref
            if searched:
                try:
                    ticket_ref = _find_ticket(settings, pinned, fp, sleep)
                except ItsmOutboundError as exc:
                    # Creating without this check could open a duplicate ticket.
                    failed += 1
                    search_failures += 1
                    _LOGGER.warning(
                        "ITSM search failed: session=%s dest=%s reason=%s",
                        session_id,
                        dest,
                        exc.args[0] if exc.args else "search failed",
                    )
                    if search_failures >= _MAX_CONSECUTIVE_SEARCH_FAILURES:
                        failed += len(in_scope) - index - 1
                        break
                    continue
                search_failures = 0
                if ticket_ref:
                    store.put(fp, dedupe_scope, ticket_ref)
            if ticket_ref:
                if settings["on_duplicate"] == "skip":
                    skipped += 1
                    continue
                try:
                    if channel == "jira":
                        _jira_comment(
                            settings,
                            pinned,
                            issue_key=ticket_ref,
                            description=description,
                            sleep=sleep,
                        )
                    else:
                        _snow_comment(
                            settings,
                            pinned,
                            sys_id=ticket_ref,
                            description=description,
                            sleep=sleep,
                        )
                    commented += 1
                    continue
                except ItsmOutboundError as exc:
                    if _itsm_error_is_http_status(exc, 404):
                        store.delete(fp, dedupe_scope)
                        ticket_ref = None
                    else:
                        failed += 1
                        _LOGGER.warning(
                            "ITSM comment failed: session=%s dest=%s reason=%s",
                            session_id,
                            dest,
                            exc.args[0] if exc.args else "comment failed",
                        )
                        continue
            if not ticket_ref:
                try:
                    if not searched:
                        ticket_ref = _find_ticket(settings, pinned, fp, sleep)
                    if not ticket_ref:
                        ticket_ref = _create_ticket(
                            settings,
                            pinned,
                            summary=summary,
                            description=description,
                            rec=rec,
                            sleep=sleep,
                        )
                    store.put(fp, dedupe_scope, ticket_ref)
                    created += 1
                except ItsmOutboundError as exc:
                    failed += 1
                    _LOGGER.warning(
                        "ITSM create failed: session=%s dest=%s reason=%s",
                        session_id,
                        dest,
                        exc.args[0] if exc.args else "create failed",
                    )
    except ItsmOutboundError as exc:
        detail = exc.args[0] if exc.args else "itsm sync failed"
        _LOGGER.warning(
            "ITSM sync failed: session=%s dest=%s reason=%s",
            session_id,
            dest,
            detail,
        )
        return ItsmResult("failed", channel, str(detail), failed=failed or 1)
    except Exception as exc:  # noqa: BLE001
        cls = type(exc).__name__
        _LOGGER.warning(
            "ITSM sync failed: session=%s dest=%s reason=%s",
            session_id,
            dest,
            cls,
        )
        return ItsmResult("failed", channel, f"unexpected error ({cls})")

    if failed and not created and not commented:
        return ItsmResult(
            "failed",
            channel,
            "all operations failed",
            failed=failed,
            truncated=truncated,
        )
    detail = (
        f"created={created} commented={commented} skipped={skipped} failed={failed}"
    )
    if truncated:
        detail += f" truncated={truncated} (max_findings)"
    _LOGGER.info(
        "ITSM sync done: session=%s dest=%s provider=%s %s",
        session_id,
        dest,
        channel,
        detail,
    )
    status = "sent" if failed == 0 and truncated == 0 else "partial"
    return ItsmResult(
        status,
        channel,
        detail,
        created=created,
        commented=commented,
        skipped=skipped,
        failed=failed,
        truncated=truncated,
    )


__all__ = [
    "ITSM_FEATURE",
    "ItsmDedupeStore",
    "ItsmOutboundError",
    "ItsmResult",
    "build_finding_summary",
    "itsm_settings",
    "process_itsm_for_session",
]
