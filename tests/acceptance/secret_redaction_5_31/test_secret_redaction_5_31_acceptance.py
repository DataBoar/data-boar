"""Black-box acceptance for task 5.31 (`docs/desenho/5.31.md`, issue #2611).

The 5.31 design says "Aceitação: não se aplica" at the CLI level, because the
new mask only ever shows up in a connector's failure *detail* text and
provoking that from the outside needs a server that returns that text (an
integration test). The operator briefing for this task asks for acceptance of
the *function* ``redact_secrets_for_log`` itself, module-level, with the
synthetic secret values the design fixes (C4): ``synthetic-api-key-0001`` /
``synthetic-app-key-0002`` (already on the gitleaks allowlist since 5.29 — do
not use a new value, it would trip the commit gate).

These tests call the public function a client of the module uses; nothing
internal is imported. Pending items are ``PENDING_5_31`` (``xfail(strict=True)``);
the items that already pass today are written unmarked, as characterizations.
"""

from __future__ import annotations

import pytest

from core.validation import clean_error, redact_secrets_for_log, sanitize_log_text

PENDING_5_31 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="pendente: tarefa 5.31 (#2611)"
)

K = "synthetic-api-key-0001"
A = "synthetic-app-key-0002"

_HEADER_NAMES = [
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "api-key",
    "dd-api-key",
    "dd-application-key",
    "x-auth-token",
]


def test_pending_marker_is_strict_xfail():
    """Sanity: ``PENDING_5_31`` is a *strict* xfail — an xpass must fail the run."""
    assert PENDING_5_31.kwargs.get("strict") is True


@PENDING_5_31
def test_redact_secrets_for_log_masks_known_header_names():
    """Header credential form ``Nome: valor`` (C2 rule 4) for every name,
    lowercase and Title-Case, with and without the space after the colon.
    The name in the output stays as it appeared in the input."""
    for name in _HEADER_NAMES:
        variants = [
            (f"{name}: {K}", f"{name}: ***REDACTED***"),
            (f"{name.title()}: {K}", f"{name.title()}: ***REDACTED***"),
            (f"{name}:{K}", f"{name}:***REDACTED***"),
        ]
        for inp, expected in variants:
            assert redact_secrets_for_log(inp) == expected, inp


@PENDING_5_31
def test_redact_secrets_for_log_masks_header_in_mid_text():
    """D5.31-2 shape: a header in the middle of a message; the rest of the
    text is untouched, and ``Cookie`` masks the whole remainder of the line."""
    out = redact_secrets_for_log(
        f"request failed: Authorization: Bearer {K}\nnext line kept"
    )
    assert out == "request failed: Authorization: ***REDACTED***\nnext line kept", out

    out2 = redact_secrets_for_log(f"Cookie: a={K}; b=2")
    assert out2 == "Cookie: ***REDACTED***", out2


@PENDING_5_31
def test_redact_secrets_for_log_masks_json_pairs():
    """JSON / dict-repr quoted pairs (C2 rule 3): only the value is masked,
    the key, the quotes and everything else stay; ``apiKey`` (case-insensitive)
    and the double-mask case with Bearer are covered."""
    cases = [
        (f'{{"api_key": "{K}", "x": 1}}', '{"api_key": "***REDACTED***", "x": 1}'),
        (f'{{"apiKey":"{K}"}}', '{"apiKey":"***REDACTED***"}'),
        (f'{{"client_secret": "{A}"}}', '{"client_secret": "***REDACTED***"}'),
        (f'{{"Authorization": "Bearer {K}"}}', '{"Authorization": "***REDACTED***"}'),
        (f"{{'password': '{A}'}}", "{'password': '***REDACTED***'}"),
        (f'{{"token": "a\\"{K}"}}', '{"token": "***REDACTED***"}'),
    ]
    for inp, expected in cases:
        assert redact_secrets_for_log(inp) == expected, inp


@PENDING_5_31
def test_redact_secrets_for_log_masks_bearer_tokens():
    """Bare Bearer token (C2 rule 5): the token alphabet is b64token, and the
    synthetic K carries non-letter characters, so it must be masked even with
    20+ characters; the surrounding text is untouched."""
    out = redact_secrets_for_log(f"401 with Bearer {K} for url https://h/x")
    assert out == "401 with Bearer ***REDACTED*** for url https://h/x", out


@PENDING_5_31
def test_redact_secrets_for_log_no_double_mask_on_bearer_in_header():
    """D5.31-7: ``Authorization: Bearer …`` is masked once, as a whole header
    line (rule 4 runs before rule 5), not twice."""
    assert (
        redact_secrets_for_log(f"Authorization: Bearer {K}")
        == "Authorization: ***REDACTED***"
    )


def test_redact_secrets_for_log_keeps_unrelated_error_text():
    """D5.31-8 negative: byte-for-byte. Words after Bearer, ``token: expired``,
    a JSON key that is *not* a secret name, and connector URLs must all come
    back unchanged."""
    negatives = [
        "Bearer token missing",
        "Bearer authentication failed",
        'WWW-Authenticate: Bearer realm="api", error="invalid_token"',
        "token: expired",
        '{"tokenizer": "word"}',
        '{"token_count": 5}',
        "Authorization header missing",
        "HTTP 403 Forbidden for url https://api.datadoghq.com/api/v2/logs",
        "keyboard: us",
    ]
    for text in negatives:
        assert redact_secrets_for_log(text) == text, text


def test_current_rules_still_mask_url_credentials_and_key_equals():
    """Regressions that already hold today: ``user:pass@`` in a URL and
    ``password=`` / ``api_key=`` must keep working."""
    assert "secret" not in redact_secrets_for_log("postgresql://user:secret@host/db")
    assert redact_secrets_for_log("password=mysecret") == "password=***REDACTED***"
    assert redact_secrets_for_log("api_key=abc123") == "api_key=***REDACTED***"


@PENDING_5_31
def test_sanitize_log_text_applies_the_widened_secret_mask_before_pii():
    """The full pipeline every connector uses on failure details (``clean_error``
    / ``sanitize_log_text``): the new mask must survive the chain, and the
    surrounding (PII-free) text must be preserved — D5.31-10 shape without
    hypothesis."""
    for text in (
        f"Authorization: {K}",
        f'{{"api_key": "{K}"}}',
        f"401 with Bearer {K} for url https://h/x",
    ):
        out = sanitize_log_text(text)
        assert K not in out, (text, out)
        assert out.startswith(text[:8]), (text, out)


def test_clean_error_known_secrets_still_covers_loose_values():
    """D5.31-11: the loose form ``invalid key K`` is not caught by any shape
    rule; only ``clean_error`` with ``known_secrets=[K]`` (the 5.29 mechanism)
    masks it. This already passes today and documents the limit of the new
    rules, so it is written unmarked."""
    e = Exception(f"invalid key {K}")
    assert K in clean_error(e)
    assert K not in clean_error(e, known_secrets=[K])
