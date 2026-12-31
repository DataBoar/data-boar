"""Target credentials must not reach the logs through dict or URL forms (#2693)."""

from __future__ import annotations

import pytest

from core.validation import sanitize_log_text


@pytest.mark.parametrize(
    "text",
    [
        '{"pass": "hunter2x"}',
        "{'pass': 'hunter2x'}",
        "{'name': 'db', 'PASS': 'hunter2x', 'port': 5432}",
    ],
)
def test_pass_key_is_masked(text):
    out = sanitize_log_text(text)
    assert "hunter2x" not in out
    assert "***REDACTED***" in out


@pytest.mark.parametrize("text", ["{'passed': 'yes'}", '{"bypass": "no"}'])
def test_keys_that_only_contain_pass_are_kept(text):
    assert sanitize_log_text(text) == text


@pytest.mark.parametrize("password", ["p@sstail", "a@b@tail", "p/x@tail"])
def test_url_password_with_at_sign_is_fully_masked(password):
    out = sanitize_log_text(f"cannot connect: postgresql://svc:{password}@db/app")
    assert "tail" not in out
    assert out.endswith("@db/app")


def test_url_path_after_the_host_is_kept():
    out = sanitize_log_text("GET https://u:s3cret@host/a/b@v2 failed")
    assert out == "GET https://***REDACTED***@host/a/b@v2 failed"
