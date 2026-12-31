"""``api.allow_insecure_http`` accepts plaintext only for an explicit yes."""

from __future__ import annotations

from typing import Any

import pytest

from core.dashboard_transport import resolve_web_listen_options


def _listen(value: Any) -> tuple[Any, ...]:
    return resolve_web_listen_options(
        allow_insecure_http_cli=False,
        https_cert_file_cli=None,
        https_key_file_cli=None,
        api_cfg={"allow_insecure_http": value},
    )


@pytest.mark.parametrize("value", [True, "true", "yes", 1])
def test_explicit_yes_accepts_plaintext(value: Any) -> None:
    assert _listen(value)[0] == "http"


@pytest.mark.parametrize("value", [False, "false", "no", "off", "0", "", None])
def test_anything_else_does_not_accept_plaintext(value: Any) -> None:
    with pytest.raises(ValueError):
        _listen(value)
