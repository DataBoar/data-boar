"""
Input validation helpers for security hardening.

Used for tenant/technician and other operator-supplied values that are stored
or displayed in reports/UI. Keeps values within length limits and strips
control characters to reduce abuse and injection risk.

Log / audit hygiene: ``sanitize_log_text`` and ``clean_error`` mask secrets and
common PII shapes (aligned with ``core.detector.DEFAULT_PATTERNS``) so driver or
HTTP client exceptions cannot leak request bodies, SQL fragments, or customer data
into SQLite or log files.
"""

from __future__ import annotations

import re
from typing import Iterable, Pattern

from utils.luhn_card import CREDIT_CARD_PATTERN

# Match DB column size (core.database.ScanSession.tenant_name / technician_name)
MAX_TENANT_TECHNICIAN_LENGTH = 255

# Compiled once: same strong-PII regex families as core.detector.DEFAULT_PATTERNS
# (omit DATE_DMY here — too noisy in generic error text). Keep list in sync when
# adding new built-in high-confidence patterns intended for log redaction.
_PII_LOG_PATTERNS: tuple[Pattern[str], ...] | None = None

# ---- 5.31: secret redaction constants and compiled regex ----

# Rule 3: JSON/dict-repr quoted pairs - closed key list from code grep (C2 rule 3)
_SECRET_JSON_KEYS = (
    "password",
    "pass",
    "passwd",
    "secret",
    "client_secret",
    "client_assertion",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "session_token",
    "sas_token",
    "api_key",
    "apikey",
    "app_key",
    "appkey",
    "application_key",
    "applicationkey",
    "account_key",
    "secret_access_key",
    "aws_secret_access_key",
    "private_key",
    "connection_string",
    "authorization",
)

# Rule 4: Header credential names - closed name list from code grep (C2 rule 4)
_SECRET_HEADER_NAMES = (
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "api-key",
    "dd-api-key",
    "dd-application-key",
    "x-auth-token",
)

# Rule 5: Bearer token alphabet per RFC 6750 b64token = [A-Za-z0-9-._~+/]+ with optional =
_B64TOKEN_RE = r"[A-Za-z0-9\-._~+/]+=*"

# Pre-compiled regex for rule 3: "key": "value" (JSON or dict repr)
# Keys are both closed lists. Key and value quotes are independent (repr mixes
# them) and the value may carry a bytes prefix. A quote closes the value only when
# a delimiter or the end of the text follows; otherwise the value is treated as
# unterminated and masked to the end of the text (fail closed).
_JSON_KEY_ALTS = "|".join(
    re.escape(k) for k in dict.fromkeys(_SECRET_JSON_KEYS + _SECRET_HEADER_NAMES)
)
_JSON_PATTERN = re.compile(
    rf"""(?i)(?P<kq>["'])(?P<key>{_JSON_KEY_ALTS})(?P=kq)(?P<ws1>\s*):(?P<ws2>\s*)"""
    r"""(?P<b>b?)(?P<vq>["'])"""
    r"""(?:(?:\\[\s\S]|(?!(?P=vq))[^\\])*(?P<close>(?P=vq))(?=\s*(?:[,}\])]|\Z))"""
    r"""|[\s\S]*)"""
)

# Pre-compiled regex for rule 4: header "Name: value"
# Name not preceded by word char or hyphen; followed by colon; value to end of line
# Capture the whitespace after colon to preserve it
# Sorted by length descending to match longer names first (e.g., proxy-authorization before proxy)
_HEADER_NAME_ALTS = "|".join(
    re.escape(n) for n in sorted(_SECRET_HEADER_NAMES, key=len, reverse=True)
)
_HEADER_PATTERN = re.compile(
    rf"(?i)(?<![\w-])(?P<name>{_HEADER_NAME_ALTS})(?P<colon>:)(?P<ws>[ \t]*)(?P<val>.*)"
)

# Pre-compiled regex for rule 5: Bearer token
# Bearer + space/tab + b64token, not preceded by word char or hyphen
# Only mask if token (without trailing =) has >=8 chars with at least one non-letter, or >=20 chars
_BEARER_PATTERN = re.compile(rf"(?i)(?<![\w-])Bearer[ \t]+(?P<token>{_B64TOKEN_RE})")


def _pii_regexes_for_log() -> tuple[Pattern[str], ...]:
    global _PII_LOG_PATTERNS
    if _PII_LOG_PATTERNS is not None:
        return _PII_LOG_PATTERNS
    raw = (
        r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b",  # LGPD_CPF
        r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b",  # LGPD_CNPJ
        r"\b[A-Z0-9]{2}\.?[A-Z0-9]{3}\.?[A-Z0-9]{3}/?[A-Z0-9]{4}-?\d{2}\b",  # LGPD_CNPJ_ALNUM
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",  # EMAIL
        CREDIT_CARD_PATTERN,  # CREDIT_CARD (#1984 IIN SSOT)
        r"\b(?:\+55\s?)?\(?\d{2}\)?\s?\d{4,5}-?\d{4}\b",  # PHONE_BR (#393 DDD required)
        r"\b\d{3}-\d{2}-\d{4}\b",  # CCPA_SSN
    )
    _PII_LOG_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in raw)
    return _PII_LOG_PATTERNS


def sanitize_tenant_technician(
    value: str | None, max_length: int = MAX_TENANT_TECHNICIAN_LENGTH
) -> str | None:
    """
    Sanitize an optional tenant or technician string for storage and display.

    - Strips leading/trailing whitespace.
    - Removes ASCII control characters (ord < 32 and DEL 0x7f) to avoid
      injection or broken rendering in Excel/HTML.
    - Truncates to max_length (default 255, matching DB column) so we never
      overflow the database.

    Returns None if the result is empty after sanitization.
    """
    if value is None:
        return None
    s = value.strip()
    if not s:
        return None
    # Allow only printable / safe chars: drop control chars (0x00-0x1f, 0x7f)
    sanitized = "".join(c for c in s if ord(c) >= 32 and ord(c) != 127)
    sanitized = sanitized.strip()
    if not sanitized:
        return None
    if len(sanitized) > max_length:
        sanitized = sanitized[:max_length]
    return sanitized


def redact_secrets_for_log(text: str | None) -> str:
    """
    Return a copy of text safe for logging: mask passwords, API keys, connection URLs
    with credentials, and similar secrets. Used for failure details and any log message
    that might contain config or exception content.

    Rules (in order, C2):
    1. URL with user:password@
    3. JSON/dict-repr "key": "value" with closed secret key list (runs first)
    2. key=value (password, pass, api_key, client_secret, token)
    4. Header "Name: value" with closed credential header name list
    5. Bearer <token> with length+char-class criterion
    """
    if not text:
        return ""

    out = text
    # Rule 1: Connection URL with user:password@ (e.g. postgresql://u:secret@host/db).
    # An unescaped "@" in the password extends the userinfo up to the last "@" before
    # the path, so the tail of the password is never printed as part of the host.
    out = re.sub(
        r"([a-z][a-z0-9+.-]*://)([^@\s]+(?:@[^@\s/?#]*)*)(@[^\s]+)",
        r"\1***REDACTED***\3",
        out,
        flags=re.IGNORECASE,
    )

    # Rule 3: JSON/dict-repr "key": "value" — only mask value
    def _json_replacer(m: re.Match[str]) -> str:
        key = f"{m['kq']}{m['key']}{m['kq']}{m['ws1']}:{m['ws2']}"
        return f"{key}{m['b']}{m['vq']}***REDACTED***{m['close'] or ''}"

    out = _JSON_PATTERN.sub(_json_replacer, out)

    # Rule 2: password=, pass=, api_key=, client_secret=, token= (key=value)
    out = re.sub(
        r"(password|pass|api_key|client_secret|token)(\s*=\s*)([^\s&]+)",
        r"\1\2***REDACTED***",
        out,
        flags=re.IGNORECASE,
    )

    # Rule 4: Header "Name: value" — mask value to end of line
    # Preserve exact colon and whitespace from input
    def _header_replacer(m: re.Match[str]) -> str:
        name = m.group("name")
        ws = m.group("ws")
        return f"{name}:{ws}***REDACTED***"

    out = _HEADER_PATTERN.sub(_header_replacer, out)

    # Rule 5: Bearer <token> — mask if token meets criteria
    def _bearer_replacer(m: re.Match[str]) -> str:
        token = m.group("token")
        # Remove trailing = for length check
        token_no_eq = token.rstrip("=")
        # Criterion: >=8 chars with at least one non-letter, OR >=20 chars
        has_non_letter = any(not c.isalpha() for c in token_no_eq)
        if (len(token_no_eq) >= 8 and has_non_letter) or len(token_no_eq) >= 20:
            return "Bearer ***REDACTED***"
        return m.group(0)  # no mask

    out = _BEARER_PATTERN.sub(_bearer_replacer, out)

    return out


def redact_pii_for_log(text: str | None) -> str:
    """
    Mask common personal-data shapes that may appear inside exception strings
    (SQL drivers, httpx response text, etc.). Patterns mirror the built-in
    detector regexes in ``core.detector.DEFAULT_PATTERNS`` (strong PII only).
    """
    if not text:
        return ""
    out = text
    for rx in _pii_regexes_for_log():
        out = rx.sub("***REDACTED***", out)
    return out


def sanitize_log_text(text: str | None) -> str:
    """
    Full pipeline for text persisted to audit SQLite or written to logs:
    secrets/URLs first, then PII-shaped substrings. Prefer this (or
    ``clean_error`` for exceptions) over raw ``str(e)``.
    """
    return redact_pii_for_log(redact_secrets_for_log(text))


def clean_error(
    exc: BaseException | None,
    *,
    max_length: int = 8192,
    known_secrets: Iterable[str] = (),
) -> str:
    """
    Serialize an exception for logs or ``save_failure`` details: ``str(exc)``
    plus a short ``__cause__`` chain (httpx/SQLAlchemy often wrap the original
    error), then ``sanitize_log_text``. Never pass raw ``str(e)`` to SQLite or
    user-visible error banners if the string may contain response bodies or SQL.

    ``known_secrets`` (#2593): each value with 8+ characters is replaced
    literally (``str.replace``, before ``sanitize_log_text`` and the length cut)
    by ``***REDACTED***``, closing the header-form / JSON / loose-value holes
    that the shape-based rules do not mask. Shorter values are ignored so
    common text fragments are never masked.
    """
    if exc is None:
        return ""
    parts: list[str] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    depth = 0
    while cur is not None and depth < 6:
        oid = id(cur)
        if oid in seen:
            break
        seen.add(oid)
        parts.append(str(cur))
        cur = cur.__cause__
        depth += 1
    merged = " | ".join(parts)
    # Mask secrets sorted by length (longest first) to avoid exposing suffixes
    secrets = [s for s in known_secrets if isinstance(s, str) and len(s) >= 8]
    for secret in sorted(secrets, key=len, reverse=True):
        merged = merged.replace(secret, "***REDACTED***")
    return sanitize_log_text(merged)[: max(1, max_length)]
