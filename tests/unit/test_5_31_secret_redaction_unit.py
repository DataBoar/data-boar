"""Unit tests for task 5.31 (`docs/desenho/5.31.md`, issue #2611).

These tests correspond to the design test IDs D5.31-1 to D5.31-12.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core.validation import clean_error, redact_secrets_for_log, sanitize_log_text

# Synthetic secret values per C4
K = "synthetic-api-key-0001"
A = "synthetic-app-key-0002"

# Header names from C2 rule 4
_HEADER_NAMES = (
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

# JSON secret keys from C2 rule 3
_JSON_SECRET_KEYS = (
    "password",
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


# ---- D5.31-1: Header credential form ----
@pytest.mark.parametrize("name", _HEADER_NAMES)
def test_D5_31_1_header_masks_known_names(name: str) -> None:
    """Header credential form 'Nome: valor' for every name, lowercase and Title-Case."""
    # lowercase
    inp = f"{name}: {K}"
    expected = f"{name}: ***REDACTED***"
    assert redact_secrets_for_log(inp) == expected

    # Title-Case
    inp_tc = f"{name.title()}: {K}"
    expected_tc = f"{name.title()}: ***REDACTED***"
    assert redact_secrets_for_log(inp_tc) == expected_tc

    # no space after colon
    inp_ns = f"{name}:{K}"
    expected_ns = f"{name}:***REDACTED***"
    assert redact_secrets_for_log(inp_ns) == expected_ns


# ---- D5.31-2: Header in middle of text ----
def test_D5_31_2_header_in_mid_text() -> None:
    """Header in the middle of a message; rest of text untouched, Cookie masks whole line."""
    out = redact_secrets_for_log(
        f"request failed: Authorization: Bearer {K}\nnext line kept"
    )
    assert out == "request failed: Authorization: ***REDACTED***\nnext line kept", out

    out2 = redact_secrets_for_log(f"Cookie: a={K}; b=2")
    assert out2 == "Cookie: ***REDACTED***"


# ---- D5.31-8: Negative cases (byte-for-byte) ----


# ---- D5.31-3: JSON pairs ----
@pytest.mark.parametrize(
    "inp,expected",
    [
        (f'{{"api_key": "{K}", "x": 1}}', '{"api_key": "***REDACTED***", "x": 1}'),
        (f'{{"apiKey":"{K}"}}', '{"apiKey":"***REDACTED***"}'),
        (f'{{"client_secret": "{A}"}}', '{"client_secret": "***REDACTED***"}'),
        (f'{{"Authorization": "Bearer {K}"}}', '{"Authorization": "***REDACTED***"}'),
        (f"{{'password': '{A}'}}", "{'password': '***REDACTED***'}"),
    ],
)
def test_D5_31_3_json_masks_pairs(inp: str, expected: str) -> None:
    """JSON/dict-repr quoted pairs: only value masked, key and quotes preserved."""
    assert redact_secrets_for_log(inp) == expected


# ---- D5.31-4: Escaped quotes in JSON value ----
def test_D5_31_5_json_escaped_quote() -> None:
    """JSON value with escaped quote inside."""
    inp = '{"token": "a\\"' + K + '"}'
    expected = '{"token": "***REDACTED***"}'
    assert redact_secrets_for_log(inp) == expected


# ---- D5.31-6: Bearer tokens ----
def test_D5_31_6_bearer_tokens() -> None:
    """Bare Bearer token masked; surrounding text untouched."""
    out = redact_secrets_for_log(f"401 with Bearer {K} for url https://h/x")
    assert out == "401 with Bearer ***REDACTED*** for url https://h/x"


# ---- D5.31-7: No double mask on Bearer in header ----
def test_D5_31_7_no_double_mask_on_bearer_in_header() -> None:
    """Authorization: Bearer ... masked once as whole header (rule 4 before rule 5)."""
    assert (
        redact_secrets_for_log(f"Authorization: Bearer {K}")
        == "Authorization: ***REDACTED***"
    )


# ---- D5.31-8: Negative cases (byte-for-byte) ----
@pytest.mark.parametrize(
    "text",
    [
        "Bearer token missing",
        "Bearer authentication failed",
        'WWW-Authenticate: Bearer realm="api", error="invalid_token"',
        "token: expired",
        '{"tokenizer": "word"}',
        '{"token_count": 5}',
        "Authorization header missing",
        "HTTP 403 Forbidden for url https://api.datadoghq.com/api/v2/logs",
        "keyboard: us",
    ],
)
def test_D5_31_8_keeps_unrelated_error_text(text: str) -> None:
    """Negative: byte-for-byte unchanged."""
    assert redact_secrets_for_log(text) == text


# ---- D5.31-9: Whitespace in header names (space vs tab) ----
# Proof that \s is NOT used; only [ \t] matches literal space/tab
def test_D5_31_9_whitespace_only_space_not_newline() -> None:
    """Cookie with newline: must keep next line as its own line (not eat it)."""
    out = redact_secrets_for_log("Cookie:\nnext line kept")
    assert out == "Cookie:***REDACTED***\nnext line kept", out

    # Bearer with newline: must keep the line break and not eat next line
    out2 = redact_secrets_for_log("see Bearer\nabcdefgh12 end")
    assert out2 == "see Bearer\nabcdefgh12 end", out2


# ---- D5.31-9: Idempotence ----
_IDEMPOTENCE_INPUTS = (
    *(f"{name}: {K}" for name in _HEADER_NAMES),
    *(f"{name.title()}:{K}" for name in _HEADER_NAMES),
    f"request failed: Authorization: Bearer {K}\nnext line kept",
    f"Cookie: a={K}; b=2",
    f'{{"api_key": "{K}", "x": 1}}',
    f'{{"apiKey":"{K}"}}',
    f'{{"client_secret": "{A}"}}',
    f'{{"Authorization": "Bearer {K}"}}',
    f"{{'password': '{A}'}}",
    '{"token": "a\\"' + K + '"}',
    f"401 with Bearer {K} for url https://h/x",
    "Bearer token missing",
    "Bearer authentication failed",
    'WWW-Authenticate: Bearer realm="api", error="invalid_token"',
    "token: expired",
    '{"tokenizer": "word"}',
    '{"token_count": 5}',
    "Authorization header missing",
    "HTTP 403 Forbidden for url https://api.datadoghq.com/api/v2/logs",
    "keyboard: us",
)


@pytest.mark.parametrize("text", _IDEMPOTENCE_INPUTS)
def test_D5_31_9_idempotence(text: str) -> None:
    """Applying twice gives same as applying once (every D5.31-1..8 input)."""
    once = redact_secrets_for_log(text)
    assert redact_secrets_for_log(once) == once


# ---- D5.31-10: Property test (hypothesis) ----
_AFFIX = st.text(alphabet=" .,;()", max_size=8)


@settings(derandomize=True)
@given(
    prefix=_AFFIX,
    suffix=_AFFIX,
    form=st.sampled_from(
        (f"Authorization: {K}", f'{{"api_key": "{K}"}}', f"Bearer {K}")
    ),
)
def test_D5_31_10_property_prefix_and_suffix_survive(
    prefix: str, suffix: str, form: str
) -> None:
    """The secret is gone; the text before and after it survives."""
    out = sanitize_log_text(f"{prefix}{form}\n{suffix}")
    assert K not in out, out
    assert out.startswith(prefix), out
    assert out.endswith(suffix), out


# ---- D5.31-16: fail closed when the quote is not followed by a delimiter ----
@pytest.mark.parametrize(
    "inp,expected",
    [
        ('{"token": "abc" (code 401)', '{"token": "***REDACTED***'),
        (
            '{"token": "abc"} (code 401)',
            '{"token": "***REDACTED***"} (code 401)',
        ),
    ],
)
def test_D5_31_16_text_after_value(inp: str, expected: str) -> None:
    """Without a delimiter the rest is masked; with one it survives."""
    assert redact_secrets_for_log(inp) == expected


# ---- D5.31-11: known_secrets from 5.29 still covers loose values ----
def test_D5_31_11_known_secrets_still_covers_loose_values() -> None:
    """Loose form 'invalid key K' not caught by shape rules; only clean_error with known_secrets masks it."""
    e = Exception(f"invalid key {K}")
    assert K in clean_error(e)
    assert K not in clean_error(e, known_secrets=[K])


# ---- D5.31-12: Regression - existing tests still pass ----
def test_D5_31_12_existing_redact_test_still_passes() -> None:
    """Regression: test_redact_secrets_for_log_masks_passwords_and_urls from test_security.py."""
    assert "secret" not in redact_secrets_for_log("postgresql://user:secret@host/db")
    assert redact_secrets_for_log("password=mysecret") == "password=***REDACTED***"
    assert redact_secrets_for_log("api_key=abc123") == "api_key=***REDACTED***"


def test_D5_31_12_clean_error_and_sanitize_still_pass() -> None:
    """Regression: clean_error and sanitize_log_text tests still pass."""

    # From test_clean_error_walks_cause_chain_and_redacts
    class Inner(Exception):
        pass

    class Outer(Exception):
        pass

    try:
        try:
            raise Inner("inner leak@inner.com")
        except Inner as inner:
            raise Outer("outer 52998224725") from inner
    except Outer as outer:
        msg = clean_error(outer)
        assert "leak@inner.com" not in msg
        assert "52998224725" not in msg

    # From test_sanitize_log_text_applies_secrets_then_pii
    s = sanitize_log_text(
        "postgresql://u:dbpass@db:5432/app and user@x.com CPF 111.444.777-35"
    )
    assert "dbpass" not in s
    assert "user@x.com" not in s
    assert "111.444.777-35" not in s


@pytest.mark.parametrize(
    "template",
    [
        '{{"X-Api-Key": "{s}"}}',
        "{{'Proxy-Authorization': '{s}'}}",
        '{{"Set-Cookie": "{s}"}}',
        "{{'password': \"{s}\"}}",
        "{{'token': b'{s}'}}",
    ],
)
def test_quoted_secret_is_masked_in_every_quoting_form(template):
    value = "sentinel-" + "not-a-real-value"
    out = redact_secrets_for_log(template.format(s=value) + "\nnext line kept")
    assert value not in out
    assert "***REDACTED***" in out
    assert out.endswith("\nnext line kept")


@pytest.mark.parametrize(
    "text",
    [
        '{{"private_key": "-----BEGIN KEY-----\n{s}\n-----END KEY-----"}}',
        "{{'password': 'first\r\n{s}'}}",
        '{{"token": "{s}\\',
        '{{"token": "{s}\r\nnext',
        '{{"client_secret": "{s}\nnext line',
        '{{"private_key": "-----BEGIN KEY-----\n{s}',
        '{{"token": "abc\n"password": "{s}"}}',
    ],
)
def test_multiline_and_broken_quoted_secret_is_masked(text):
    value = "sentinel-" + "not-a-real-value"
    out = redact_secrets_for_log(text.replace("{s}", value))
    assert value not in out
    assert "***REDACTED***" in out


@pytest.mark.parametrize(
    "text",
    [
        '{{"connection_string": "Server=db;Password=abc", "client_secret": "{s}"}}',
        '{{"token": "abc, "password": "{s}"}}',
        "{{'token': 'x password=abc', 'client_secret': '{s}'}}",
    ],
)
def test_neighbour_secret_survives_no_parser_desync(text):
    value = "sentinel-" + "not-a-real-value"
    assert value not in redact_secrets_for_log(text.format(s=value))
