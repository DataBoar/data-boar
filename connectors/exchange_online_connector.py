"""
Microsoft Graph reader, type ``exchange_online``, app-only mail (read-only).

Uses the same app-only token path as ``sharepoint_online`` (``m365_app_only_auth``).
Validated only against a simulated Graph in CI — not tested against a real tenant.
"""

from __future__ import annotations

import html
import logging
import os
import re
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Literal
from urllib.parse import quote, unquote

import httpx

from connectors import m365_app_only_auth
from connectors import url_guard
from connectors.filesystem_connector import (
    SUPPORTED_EXTENSIONS,
    _read_text_sample,
    remote_read_barrier,
)
from core.about import get_http_user_agent
from core.connector_registry import missing_required_keys, register

_GUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
_HOST = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)+"
)
_HOST_SUFFIX = re.compile(r"(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?){2,}")
_READ_PERMISSION = re.compile(
    r"[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z][A-Za-z0-9]*)*?\.Read(?:\.All|\.Selected)?"
)
_WRITE_WORDS = re.compile(r"write|manage|fullcontrol", re.I)
_OAUTH_ERROR = re.compile(r"[a-z_]{1,64}")
_LOGGED_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_LOGGED_SUBJECT = re.compile(r"(?i)\bsubject\s*[:=]")

THROTTLE_BACKOFF_SECONDS = (1, 2, 4, 8, 16)
SERVER_ERROR_BACKOFF_SECONDS = (1, 2, 4)
REFRESH_MARGIN_SECONDS = 300
_TARGET_ENDING_REASONS = frozenset({"auth_failed", "config_error"})
_MAX_CONSECUTIVE_EXHAUSTED = 3  # requests in a row with no answer end the target
OAUTH_PATH = "oauth2/v2.0"
_TOO_LARGE = (
    "attachment larger than messages.max_attachment_bytes or max_file_bytes; not read"
)
MESSAGES_SELECT = m365_app_only_auth.GRAPH_MAIL_MESSAGES_SELECT

REQUIRED_KEYS = [
    "name",
    "auth.mode",
    "auth.tenant",
    "auth.client_id",
    "auth.login_host",
    "auth.scopes",
    "auth.credential.type",
    "auth.credential.certificate_path",
    "auth.credential.private_key_path",
    "auth.credential.private_key_passphrase_from_env",
    "auth.credential.certificate_sha256",
    "auth.credential.assertion_lifetime_seconds",
    "graph.base_url",
    "download_host_suffixes",
    "mailboxes.source",
    "mailboxes.include_disabled",
    "mailboxes.max_mailboxes",
    "messages.page_size",
    "messages.max_pages_per_mailbox",
    "messages.max_attachment_bytes",
    "include_names",
    "max_file_bytes",
    "http_timeout_seconds",
    "throttle_max_wait_seconds",
]

_LOG_FILTER_INSTALLED = False


class ExchangeOnlineError(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class MailboxScope:
    source: Literal["group", "list"]
    group_id: str | None
    mailbox_ids: tuple[str, ...]
    include_disabled: bool
    max_mailboxes: int


@dataclass(frozen=True)
class _Settings:
    tenant: str
    client_id: str
    login_host: str
    scopes: str
    graph_root: str
    graph_host: str
    graph_prefix: bytes
    download_suffixes: tuple[str, ...]
    page_size: int
    max_pages: int
    max_attachment_bytes: int
    max_file_bytes: int
    http_timeout: int
    throttle_max_wait: int
    include_names: frozenset[str]
    cred_paths: m365_app_only_auth.AppOnlyCredentialPaths
    mailboxes: MailboxScope


def _config_error(message: str) -> ExchangeOnlineError:
    return ExchangeOnlineError("config_error", message)


def _lookup(cfg: dict[str, Any], dotted: str) -> Any:
    node: Any = cfg
    for part in dotted.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node


def _int_key(cfg: dict[str, Any], key: str, low: int, high: int) -> int:
    raw = _lookup(cfg, key)
    if isinstance(raw, bool) or not isinstance(raw, int) or not low <= raw <= high:
        raise _config_error(f"{key} must be an integer between {low} and {high}")
    return raw


def _graph_base(cfg: dict[str, Any]) -> tuple[str, str, bytes]:
    raw = _lookup(cfg, "graph.base_url")
    try:
        url = httpx.URL(raw) if isinstance(raw, str) else None
    except (httpx.InvalidURL, TypeError, ValueError):
        url = None
    host = ((url.host if url is not None else "") or "").lower()
    path = url.raw_path if url is not None else b""
    if (
        url is None
        or url.scheme != "https"
        or url.userinfo
        or url.port not in (None, 443)
        or url.query
        or url.fragment
        or not path.startswith(b"/")
        or b".." in path.split(b"/")
        or not _HOST.fullmatch(host)
    ):
        raise _config_error(
            "graph.base_url must be an https URL with a path and no port, "
            "userinfo, query or fragment"
        )
    prefix = path.rstrip(b"/")
    return f"https://{host}{prefix.decode('ascii')}", host, prefix + b"/"


def _read_only_scopes(raw: Any, graph_host: str) -> str:
    message = (
        "auth.scopes must hold only read permissions (<Resource>.Read, .Read.All "
        "or .Read.Selected, bare or on the graph.base_url host)"
    )
    tokens = raw.split() if isinstance(raw, str) and raw.isprintable() else []
    permissions = 0
    for token in tokens:
        permission = token
        if "://" in token:
            try:
                url = httpx.URL(token)
            except (httpx.InvalidURL, TypeError, ValueError):
                raise _config_error(message) from None
            if (
                url.scheme != "https"
                or (url.host or "").lower() != graph_host
                or url.port is not None
                or url.userinfo
                or url.query
            ):
                raise _config_error(message)
            permission = url.path.lstrip("/")
        if not _READ_PERMISSION.fullmatch(permission) or _WRITE_WORDS.search(
            permission
        ):
            raise _config_error(message)
        permissions += 1
    if not permissions:
        raise _config_error(message)
    return " ".join(tokens)


def _include_names(raw: Any) -> frozenset[str]:
    if not isinstance(raw, list) or not all(
        isinstance(n, str)
        and n
        and n.strip() == n
        and n not in (".", "..")
        and "/" not in n
        and "\\" not in n
        and n.isprintable()
        for n in raw
    ):
        raise _config_error(
            "include_names must be a list of exact attachment file names "
            "([] means no filter)"
        )
    return frozenset(raw)


def parse_mailbox_scope(cfg: dict[str, Any]) -> MailboxScope:
    mailboxes = cfg.get("mailboxes")
    if not isinstance(mailboxes, dict):
        raise _config_error("mailboxes must be a mapping")
    source = mailboxes.get("source")
    if source not in ("group", "list"):
        raise _config_error("mailboxes.source must be group or list")
    group_id = mailboxes.get("group_id")
    ids_raw = mailboxes.get("mailbox_ids")
    if source == "group":
        if not isinstance(group_id, str) or not _GUID.fullmatch(group_id):
            raise _config_error(
                "mailboxes.group_id is required with source group and not allowed "
                "with source list"
            )
        if ids_raw is not None:
            raise _config_error(
                "mailboxes.mailbox_ids is required with source list and not allowed "
                "with source group"
            )
        mailbox_ids: tuple[str, ...] = ()
    else:
        if group_id is not None:
            raise _config_error(
                "mailboxes.group_id is required with source group and not allowed "
                "with source list"
            )
        if not isinstance(ids_raw, list) or not ids_raw:
            raise _config_error(
                "mailboxes.mailbox_ids must be a list of mailbox object GUIDs "
                "(no e-mail or UPN)"
            )
        seen: set[str] = set()
        parsed: list[str] = []
        for raw in ids_raw:
            if not isinstance(raw, str) or not _GUID.fullmatch(raw) or "@" in raw:
                raise _config_error(
                    "mailboxes.mailbox_ids must be a list of mailbox object GUIDs "
                    "(no e-mail or UPN)"
                )
            lowered = raw.lower()
            if lowered in seen:
                raise _config_error(
                    "mailboxes.mailbox_ids must be a list of mailbox object GUIDs "
                    "(no e-mail or UPN)"
                )
            seen.add(lowered)
            parsed.append(raw)
        mailbox_ids = tuple(parsed)
    include_disabled = mailboxes.get("include_disabled")
    if not isinstance(include_disabled, bool):
        raise _config_error("mailboxes.include_disabled must be true or false")
    max_mailboxes = mailboxes.get("max_mailboxes")
    if (
        not isinstance(max_mailboxes, int)
        or isinstance(max_mailboxes, bool)
        or not 1 <= max_mailboxes <= 100_000
    ):
        raise _config_error(
            "mailboxes.max_mailboxes must be an integer between 1 and 100000"
        )
    if source == "list" and len(mailbox_ids) > max_mailboxes:
        raise _config_error(
            "mailboxes.mailbox_ids must be a list of mailbox object GUIDs "
            "(no e-mail or UPN)"
        )
    return MailboxScope(
        source=source,
        group_id=group_id if source == "group" else None,
        mailbox_ids=mailbox_ids,
        include_disabled=include_disabled,
        max_mailboxes=max_mailboxes,
    )


def validate_exchange_target(cfg: dict[str, Any]) -> _Settings:
    if m365_app_only_auth.target_forbids_headers(cfg):
        raise _config_error(
            "headers are not allowed in exchange_online (no traffic disguise)"
        )
    auth = cfg.get("auth")
    if not isinstance(auth, dict):
        raise _config_error("auth must be a mapping")
    if auth.get("mode") != "app_only":
        raise _config_error("exchange_online supports auth.mode app_only only")
    if "token_cache_path" in auth:
        raise _config_error(
            "auth.token_cache_path is not allowed in app_only mode (no refresh token)"
        )
    missing = list(missing_required_keys(cfg, REQUIRED_KEYS))
    mailboxes = cfg.get("mailboxes")
    if isinstance(mailboxes, dict):
        source = mailboxes.get("source")
        if source == "group" and "group_id" not in mailboxes:
            missing = ["mailboxes.group_id", *missing]
        if source == "list" and "mailbox_ids" not in mailboxes:
            missing = ["mailboxes.mailbox_ids", *missing]
    if missing:
        raise _config_error(
            f"required key {missing[0]} is missing (exchange_online has no defaults)"
        )
    graph_root, graph_host, graph_prefix = _graph_base(cfg)
    try:
        scope = parse_mailbox_scope(cfg)
        cred_paths = m365_app_only_auth.parse_app_only_credential(auth)
    except ValueError as problem:
        raise _config_error(str(problem)) from None
    suffixes = cfg.get("download_host_suffixes")
    if (
        not isinstance(suffixes, list)
        or not suffixes
        or not all(
            isinstance(x, str) and _HOST_SUFFIX.fullmatch(x.lower()) for x in suffixes
        )
    ):
        raise _config_error(
            "download_host_suffixes must be a non-empty list of suffixes that start "
            "with a dot and have at least two labels"
        )
    expected_scope = f"https://{graph_host}/.default"
    scopes_raw = auth.get("scopes")
    if scopes_raw != expected_scope:
        raise _config_error(f"auth.scopes must be {expected_scope} in app_only mode")
    scopes = str(scopes_raw)
    from config.loader import assert_explicit_destination_allowlisted

    try:
        assert_explicit_destination_allowlisted(cfg, "exchange_online target")
    except ValueError:
        raise _config_error(
            "auth.login_host or graph.base_url is not approved by the operator "
            "credential host list (#2103)"
        ) from None
    return _Settings(
        tenant=str(auth.get("tenant")),
        client_id=str(auth.get("client_id")),
        login_host=str(auth.get("login_host")).lower(),
        scopes=scopes,
        graph_root=graph_root,
        graph_host=graph_host,
        graph_prefix=graph_prefix,
        download_suffixes=tuple(x.lower() for x in suffixes),
        page_size=_int_key(cfg, "messages.page_size", 1, 1000),
        max_pages=_int_key(cfg, "messages.max_pages_per_mailbox", 1, 1_000_000),
        max_attachment_bytes=_int_key(
            cfg, "messages.max_attachment_bytes", 1, 2 * 1024**3
        ),
        max_file_bytes=_int_key(cfg, "max_file_bytes", 1, 2 * 1024**3),
        http_timeout=_int_key(cfg, "http_timeout_seconds", 1, 600),
        throttle_max_wait=_int_key(cfg, "throttle_max_wait_seconds", 1, 600),
        include_names=_include_names(cfg.get("include_names")),
        cred_paths=cred_paths,
        mailboxes=scope,
    )


def _check_read_request_allowed(
    settings: _Settings, method: str, url: httpx.URL
) -> str | None:
    return m365_app_only_auth.check_request_allowed(
        mode="app_only",
        method=method,
        url=url,
        tenant=settings.tenant,
        login_host=settings.login_host,
        graph_host=settings.graph_host,
        graph_prefix=settings.graph_prefix,
        download_suffixes=settings.download_suffixes,
    )


def _safe_next_link(link: Any, host: str, prefix: bytes) -> httpx.URL | None:
    if not isinstance(link, str):
        return None
    try:
        url = httpx.URL(link)
    except (httpx.InvalidURL, TypeError, ValueError):
        return None
    path = url.raw_path.split(b"?", 1)[0]
    if (
        url.scheme != "https"
        or (url.host or "").lower() != host
        or url.port not in (None, 443)
        or url.userinfo
        or not path.startswith(prefix)
        or b".." in path.split(b"/")
    ):
        return None
    return url


def _collection(url: httpx.URL) -> list[str]:
    """Decoded path segments; a GUID has no case, every other id does."""
    path = url.raw_path.split(b"?", 1)[0].decode("ascii")
    segments = [unquote(segment) for segment in path.split("/")]
    return [s.lower() if _GUID.fullmatch(s) else s for s in segments]


def _retry_after_seconds(resp: httpx.Response) -> int | None:
    raw = (resp.headers.get("retry-after") or "").strip()
    if raw.isdigit():
        return int(raw)
    return None


def _bounded_int(value: Any, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(low, min(high, value))


def _oauth_failure(body: dict[str, Any], status: int) -> ExchangeOnlineError:
    error = body.get("error")
    if not isinstance(error, str) or not _OAUTH_ERROR.fullmatch(error):
        return ExchangeOnlineError(
            "auth_failed", f"token endpoint error (HTTP {status})"
        )
    return ExchangeOnlineError("auth_failed", "token endpoint rejected the client")


def message_location(mailbox_id: str, message_id: str) -> str:
    return f"mailbox:{mailbox_id}/message:{message_id}"


def _html_to_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw)
    return html.unescape(re.sub(r"\s+", " ", text)).strip()


def _body_to_text(body: dict[str, Any]) -> str:
    content = body.get("content")
    if not isinstance(content, str):
        return ""
    ctype = str(body.get("contentType") or "text").lower()
    if ctype == "html":
        return _html_to_text(content)
    return content


class _MailLogScrubber(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        if _LOGGED_EMAIL.search(message) or _LOGGED_SUBJECT.search(message):
            return False
        record.msg = _LOGGED_EMAIL.sub("<redacted>", message)
        record.args = None
        return True


def _install_mail_log_scrubber() -> None:
    global _LOG_FILTER_INSTALLED
    if _LOG_FILTER_INSTALLED:
        return
    logging.getLogger().addFilter(_MailLogScrubber())
    _LOG_FILTER_INSTALLED = True


class ExchangeOnlineConnector:
    """Read-only Exchange Online mail via Microsoft Graph (app-only)."""

    def __init__(
        self,
        target_config: dict[str, Any],
        scanner: Any,
        db_manager: Any,
        extensions: set[str] | list[str] | None = None,
        scan_sqlite_as_db: bool = True,
        sample_limit: int = 5,
        file_sample_max_chars: int = 12_000,
        file_passwords: dict[str, str] | None = None,
        *,
        _transport: httpx.BaseTransport | None = None,
        _sleep: Any = time.sleep,
        _monotonic: Any = time.monotonic,
    ) -> None:
        self.config = target_config
        self.scanner = scanner
        self.db_manager = db_manager
        self.sample_limit = sample_limit
        self.file_sample_max_chars = int(file_sample_max_chars)
        ext = extensions or SUPPORTED_EXTENSIONS
        self.extensions = {e if e.startswith(".") else f".{e}" for e in ext}
        self.file_passwords = file_passwords or {}
        fs_opts = target_config.get("file_scan") or {}
        self.max_inner_size = fs_opts.get("max_inner_size")
        self.max_members = fs_opts.get("max_members")
        self.max_total_uncompressed = fs_opts.get("max_total_uncompressed")
        self.max_expansion_ratio = fs_opts.get("max_expansion_ratio")
        self._name = str(target_config.get("name") or "exchange_online")
        self._transport = _transport
        self._sleep = _sleep
        self._monotonic = _monotonic
        self._settings: _Settings | None = None
        self._access_token_value: str | None = None
        self._token_expires_at = 0.0
        self._exhausted_in_a_row = 0
        self._tmpdir: str | None = None
        self._user_agent = get_http_user_agent()

    def __repr__(self) -> str:
        return f"ExchangeOnlineConnector(name={self._name!r})"

    def run(self) -> None:
        _install_mail_log_scrubber()
        stats = {"listed": 0, "scanned": 0, "attachments": 0}
        unconfirmed = 0
        try:
            self._settings = validate_exchange_target(self.config)
        except ExchangeOnlineError as failure:
            self._save_failure(failure.reason, failure.detail)
            return
        client = self._open_client()
        try:
            self._tmpdir = tempfile.mkdtemp(prefix="databoar-exchange-")
            self._fetch_token(client)
            for mailbox_id in self._resolve_mailbox_ids(client):
                try:
                    if not self._settings.mailboxes.include_disabled:
                        enabled = self._account_enabled(client, mailbox_id)
                        if enabled is None:
                            unconfirmed += 1
                        if not enabled:
                            continue
                    for message in self._iter_messages(client, mailbox_id):
                        stats["listed"] += 1
                        self._scan_message(client, mailbox_id, message, stats)
                except ExchangeOnlineError as failure:
                    self._record_or_end(failure)
        except ExchangeOnlineError as failure:
            self._save_failure(failure.reason, failure.detail)
        finally:
            if unconfirmed:
                self._save_failure(
                    "permission_denied",
                    "cannot confirm the account is enabled "
                    f"(mailboxes.include_disabled is false): {unconfirmed} "
                    + ("mailbox" if unconfirmed == 1 else "mailboxes"),
                )
            client.close()
            if self._tmpdir and os.path.isdir(self._tmpdir):
                for name in os.listdir(self._tmpdir):
                    try:
                        os.unlink(os.path.join(self._tmpdir, name))
                    except OSError:
                        pass
                try:
                    os.rmdir(self._tmpdir)
                except OSError:
                    pass
        from utils.logger import get_logger

        get_logger().info(
            "exchange_online %s: messages_listed=%d body_scanned=%d attachments=%d",
            self._name,
            stats["listed"],
            stats["scanned"],
            stats["attachments"],
        )

    def _open_client(self) -> httpx.Client:
        assert self._settings is not None
        timeout = float(self._settings.http_timeout)
        pins: dict[str, list[str]] = {}
        for host in (self._settings.login_host, self._settings.graph_host):
            err, ips = url_guard.resolve_and_validate_outbound_url(
                f"https://{host}/", allow_private=False, label=host
            )
            if err or not ips:
                raise ExchangeOnlineError(
                    "unreachable", f"outbound URL guard refused {host}"
                )
            pins[host] = [str(ip) for ip in ips]
        if self._transport is not None:
            return httpx.Client(
                transport=self._transport, follow_redirects=False, timeout=timeout
            )
        return url_guard.build_pinned_httpx_client(
            host_to_ips=pins, follow_redirects=False, timeout=timeout
        )

    def _fetch_token(self, client: httpx.Client) -> None:
        settings = self._settings
        assert settings is not None
        try:
            assertion = m365_app_only_auth.sign_client_assertion(
                settings.cred_paths,
                client_id=settings.client_id,
                tenant=settings.tenant,
                login_host=settings.login_host,
            )
        except ValueError as problem:
            raise ExchangeOnlineError("config_error", str(problem)) from None
        request = client.build_request(
            "POST",
            f"https://{settings.login_host}/{settings.tenant}/{OAUTH_PATH}/token",
            data={
                "grant_type": "client_credentials",
                "client_id": settings.client_id,
                "scope": settings.scopes,
                "client_assertion_type": m365_app_only_auth.ASSERTION_TYPE,
                "client_assertion": assertion,
            },
            headers={"User-Agent": self._user_agent, "Accept": "application/json"},
        )
        resp = self._send(client, request, service="Microsoft login")
        try:
            body = resp.json()
        except ValueError:
            body = None
        finally:
            resp.close()
        if resp.status_code != 200 or not isinstance(body, dict):
            raise _oauth_failure(body or {}, resp.status_code)
        token = body.get("access_token")
        if not isinstance(token, str) or not token:
            raise ExchangeOnlineError(
                "auth_failed", "token endpoint returned no access token"
            )
        self._access_token_value = token
        lifetime = _bounded_int(body.get("expires_in"), 1, 86_400, 3600)
        self._token_expires_at = self._monotonic() + lifetime

    def _send(
        self,
        client: httpx.Client,
        request: httpx.Request,
        *,
        service: str,
        where: str | None = None,
        stream: bool = False,
    ) -> httpx.Response:
        settings = self._settings
        assert settings is not None
        problem = _check_read_request_allowed(settings, request.method, request.url)
        if problem:
            raise ExchangeOnlineError("scope_violation", problem)
        prefix = f"{where}: " if where else ""
        cap = settings.throttle_max_wait
        throttled = 0
        failed = 0
        while True:
            try:
                resp = client.send(request, stream=stream)
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as network:
                self._exhausted_in_a_row += 1
                raise ExchangeOnlineError(
                    "unreachable",
                    f"{prefix}network error contacting {service} "
                    f"({type(network).__name__})",
                ) from None
            status = resp.status_code
            if status in (429, 503):
                throttled += 1
                wait = (
                    _retry_after_seconds(resp)
                    or THROTTLE_BACKOFF_SECONDS[throttled - 1]
                )
                resp.close()
                self._sleep(min(wait, cap))
                if throttled >= len(THROTTLE_BACKOFF_SECONDS):
                    self._exhausted_in_a_row += 1
                    raise ExchangeOnlineError(
                        "throttled",
                        f"{prefix}{service} kept throttling the requests (HTTP {status})",
                    )
                continue
            if status >= 500:
                failed += 1
                resp.close()
                self._sleep(min(SERVER_ERROR_BACKOFF_SECONDS[failed - 1], cap))
                if failed >= len(SERVER_ERROR_BACKOFF_SECONDS):
                    self._exhausted_in_a_row += 1
                    raise ExchangeOnlineError(
                        "unreachable",
                        f"{prefix}{service} kept failing (HTTP {status})",
                    )
                continue
            self._exhausted_in_a_row = 0
            return resp

    def _graph_get(
        self,
        client: httpx.Client,
        url: httpx.URL,
        *,
        where: str,
        stream: bool = False,
    ) -> httpx.Response:
        """GET with a per-request bearer; one new token and one retry on 401."""
        for attempt in (1, 2):
            if (
                attempt == 2
                or self._monotonic() >= self._token_expires_at - REFRESH_MARGIN_SECONDS
            ):
                self._fetch_token(client)
            request = client.build_request(
                "GET",
                url,
                headers={
                    "Authorization": f"Bearer {self._access_token_value}",
                    "User-Agent": self._user_agent,
                    "Accept": "application/json",
                },
            )
            resp = self._send(
                client, request, service="Microsoft Graph", where=where, stream=stream
            )
            if resp.status_code != 401:
                return resp
            resp.close()
        raise ExchangeOnlineError(
            "auth_failed", "Microsoft Graph rejected the access token"
        )

    def _graph_json(
        self, client: httpx.Client, url: httpx.URL, where: str
    ) -> dict[str, Any]:
        resp = self._graph_get(client, url, where=where)
        try:
            if resp.status_code != 200:
                raise ExchangeOnlineError(
                    "permission_denied",
                    f"{where}: graph returned HTTP {resp.status_code}",
                )
            body = resp.json()
        except ValueError:
            body = None
        finally:
            resp.close()
        if not isinstance(body, dict):
            raise ExchangeOnlineError(
                "unreachable", f"{where}: malformed graph JSON response"
            )
        return body

    def _resolve_mailbox_ids(self, client: httpx.Client) -> list[str]:
        settings = self._settings
        assert settings is not None
        scope = settings.mailboxes
        if scope.source == "list":
            return list(scope.mailbox_ids)
        assert scope.group_id is not None
        members: list[str] = []
        url = httpx.URL(
            f"{settings.graph_root}/groups/{quote(scope.group_id, safe='')}/members"
        )
        pages = 0
        while True:
            body = self._graph_json(client, url, "mailboxes.group_id")
            pages += 1
            values = body.get("value")
            if not isinstance(values, list):
                raise ExchangeOnlineError(
                    "scope_violation",
                    "mailboxes.group_id: 200 response without a list 'value'",
                )
            for row in values:
                if not isinstance(row, dict):
                    continue
                if row.get("@odata.type") != m365_app_only_auth.GRAPH_USER_TYPE:
                    continue
                uid = row.get("id")
                if isinstance(uid, str) and _GUID.fullmatch(uid):
                    members.append(uid)
            if len(members) > scope.max_mailboxes:
                raise _config_error(
                    "the group has more mailboxes than mailboxes.max_mailboxes"
                )
            link = body.get("@odata.nextLink")
            if link is None:
                break
            next_url = _safe_next_link(link, settings.graph_host, settings.graph_prefix)
            if next_url is None or _collection(next_url) != _collection(url):
                raise ExchangeOnlineError(
                    "scope_violation",
                    "mailboxes.group_id: unexpected @odata.nextLink rejected",
                )
            if pages >= settings.max_pages:
                raise ExchangeOnlineError(
                    "scope_violation",
                    "mailboxes.group_id: too many pages in the members listing",
                )
            url = next_url
        return members

    def _account_enabled(self, client: httpx.Client, mailbox_id: str) -> bool | None:
        """``None`` when Graph does not say (refused, missing or malformed answer)."""
        settings = self._settings
        assert settings is not None
        url = httpx.URL(
            f"{settings.graph_root}/users/{quote(mailbox_id, safe='')}"
            "?$select=id,accountEnabled"
        )
        resp = self._graph_get(client, url, where=mailbox_id)
        try:
            if resp.status_code != 200:
                return None
            body = resp.json()
        except ValueError:
            return None
        finally:
            resp.close()
        enabled = body.get("accountEnabled") if isinstance(body, dict) else None
        return enabled if isinstance(enabled, bool) else None

    def _iter_messages(self, client: httpx.Client, mailbox_id: str) -> Any:
        settings = self._settings
        assert settings is not None
        url = httpx.URL(
            f"{settings.graph_root}/users/{quote(mailbox_id, safe='')}/messages"
            f"?$select={MESSAGES_SELECT}&$top={settings.page_size}"
        )
        yield from self._iter_rows(client, url, mailbox_id)

    def _iter_rows(
        self, client: httpx.Client, url: httpx.URL, where: str
    ) -> Iterator[dict[str, Any]]:
        """Rows of a paged listing; one that cannot be read to its end raises."""
        settings = self._settings
        assert settings is not None
        pages = 0
        while True:
            body = self._graph_json(client, url, where)
            pages += 1
            values = body.get("value")
            if not isinstance(values, list):
                raise ExchangeOnlineError(
                    "scope_violation",
                    f"{where}: 200 response without a list 'value'",
                )
            for row in values:
                if isinstance(row, dict):
                    yield row
            link = body.get("@odata.nextLink")
            if link is None:
                return
            next_url = _safe_next_link(link, settings.graph_host, settings.graph_prefix)
            if next_url is None or _collection(next_url) != _collection(url):
                raise ExchangeOnlineError(
                    "scope_violation",
                    f"{where}: unexpected @odata.nextLink rejected",
                )
            if pages >= settings.max_pages:
                raise ExchangeOnlineError(
                    "limit_reached",
                    f"{where}: messages.max_pages_per_mailbox reached "
                    f"({settings.max_pages}); listing stopped before the end",
                )
            url = next_url

    def _scan_message(
        self,
        client: httpx.Client,
        mailbox_id: str,
        message: dict[str, Any],
        stats: dict[str, int],
    ) -> None:
        message_id = message.get("id")
        if not isinstance(message_id, str):
            return
        loc = message_location(mailbox_id, message_id)
        body = message.get("body")
        if isinstance(body, dict):
            text = _body_to_text(body)
            if text:
                stats["scanned"] += 1
                self._scan_text(text, loc, "body")
        if message.get("hasAttachments") is True:
            try:
                self._scan_attachments(client, mailbox_id, message_id, loc, stats)
            except ExchangeOnlineError as failure:
                self._record_or_end(failure)

    def _scan_text(self, text: str, location: str, label: str) -> None:
        res = self.scanner.scan_file_content(text, Path(label))
        if res is None or self.db_manager is None:
            return
        self.db_manager.save_finding(
            "filesystem",
            target_name=self._name,
            path=location,
            file_name=label,
            data_type="TEXT",
            sensitivity_level=res["sensitivity_level"],
            pattern_detected=res["pattern_detected"],
            norm_tag=res.get("norm_tag", ""),
            ml_confidence=res.get("ml_confidence", 0),
        )

    def _scan_attachments(
        self,
        client: httpx.Client,
        mailbox_id: str,
        message_id: str,
        location: str,
        stats: dict[str, int],
    ) -> None:
        settings = self._settings
        assert settings is not None
        url = httpx.URL(
            f"{settings.graph_root}/users/{quote(mailbox_id, safe='')}/messages/"
            f"{quote(message_id, safe='')}/attachments?$select=id,name,size"
        )
        incomplete = 0
        for row in self._iter_rows(client, url, location):
            name = row.get("name")
            size = row.get("size")
            att_id = row.get("id")
            if (
                not isinstance(name, str)
                or not isinstance(att_id, str)
                or not isinstance(size, int)
            ):
                incomplete += 1
                continue
            if settings.include_names and name not in settings.include_names:
                continue
            ext = Path(name).suffix.lower()
            if ext and ext not in self.extensions:
                continue
            where = f"{location}/{name}"
            if size > settings.max_attachment_bytes or size > settings.max_file_bytes:
                self._save_failure("skipped", f"{where}: {_TOO_LARGE}")
                continue
            value_url = httpx.URL(
                f"{settings.graph_root}/users/{quote(mailbox_id, safe='')}/messages/"
                f"{quote(message_id, safe='')}/attachments/"
                f"{quote(att_id, safe='')}/$value"
            )
            assert self._tmpdir is not None
            fd, temp_path = tempfile.mkstemp(dir=self._tmpdir, prefix="att-")
            try:
                with os.fdopen(fd, "wb") as handle:
                    self._download_attachment(client, value_url, where, handle)
                stats["attachments"] += 1
                text = _read_text_sample(
                    Path(temp_path),
                    ext or ".txt",
                    self.file_sample_max_chars,
                    self.file_passwords,
                    on_read_barrier=remote_read_barrier(
                        self._save_failure, where, temp_path, set()
                    ),
                    max_inner_size=self.max_inner_size,
                    max_members=self.max_members,
                    max_total_uncompressed=self.max_total_uncompressed,
                    max_expansion_ratio=self.max_expansion_ratio,
                )
                if text:
                    self._scan_text(text, location, name)
            except ExchangeOnlineError as failure:
                self._record_or_end(failure)
            finally:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
        if incomplete:
            self._save_failure(
                "skipped",
                f"{location}: {incomplete} attachments listed without name, id or "
                "size; not read",
            )

    def _download_attachment(
        self, client: httpx.Client, url: httpx.URL, where: str, out: IO[bytes]
    ) -> None:
        """Stream one attachment to *out*, aborting above the size limits."""
        settings = self._settings
        assert settings is not None
        cap = min(settings.max_attachment_bytes, settings.max_file_bytes)
        total = 0
        resp = self._graph_get(client, url, where=where, stream=True)
        try:
            if resp.status_code != 200:
                raise ExchangeOnlineError(
                    "permission_denied",
                    f"{where}: graph returned HTTP {resp.status_code}",
                )
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > cap:
                    raise ExchangeOnlineError("skipped", f"{where}: {_TOO_LARGE}")
                out.write(chunk)
        except httpx.HTTPError as network:
            raise ExchangeOnlineError(
                "unreachable",
                f"{where}: download interrupted ({type(network).__name__})",
            ) from None
        finally:
            resp.close()

    def _record_or_end(self, failure: ExchangeOnlineError) -> None:
        """Record a failure of one mailbox, message or attachment; re-raise one that
        would repeat for the whole target."""
        if (
            failure.reason in _TARGET_ENDING_REASONS
            or self._exhausted_in_a_row >= _MAX_CONSECUTIVE_EXHAUSTED
        ):
            raise failure
        self._save_failure(failure.reason, failure.detail)

    def _save_failure(self, reason: str, detail: str) -> None:
        if self.db_manager is not None:
            self.db_manager.save_failure(self._name, reason, detail)


register("exchange_online", ExchangeOnlineConnector, REQUIRED_KEYS)
