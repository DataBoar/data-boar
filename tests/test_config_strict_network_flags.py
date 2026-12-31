"""Network opt-ins are read strictly, and strict credential hosts cover Exchange Online."""

from __future__ import annotations

from typing import Any

import pytest

from config.loader import (
    BOAR_INTERNAL_ENV_NAMES,
    assert_explicit_destination_allowlisted,
    normalize_config,
)
from connectors.url_guard import target_allows_private

_OFF: list[Any] = ["false", "False", "no", "off", "0", "", " ", "maybe", None, 0, 2, []]
_ON: list[Any] = [True, "true", " TRUE ", "yes", "on", "1", 1]


@pytest.mark.parametrize("key", ["allow_adhoc_targets", "allow_adhoc_private_networks"])
@pytest.mark.parametrize(
    ("raw", "expected"), [(v, False) for v in _OFF] + [(v, True) for v in _ON]
)
def test_api_opt_in_is_strict(key: str, raw: Any, expected: bool) -> None:
    out = normalize_config({"targets": [], "api": {key: raw}})
    assert out["api"][key] is expected


@pytest.mark.parametrize(
    ("raw", "expected"), [(v, False) for v in _OFF] + [(v, True) for v in _ON]
)
def test_target_opt_in_is_strict(raw: Any, expected: bool) -> None:
    target = {"name": "t", "type": "webdav", "allow_private_networks": raw}
    assert target_allows_private(target) is expected
    # Some connectors read the key from the normalized target directly.
    out = normalize_config({"targets": [dict(target)]})
    assert out["targets"][0]["allow_private_networks"] is expected


def test_target_without_the_key_is_left_alone() -> None:
    out = normalize_config({"targets": [{"name": "t", "type": "webdav"}]})
    assert "allow_private_networks" not in out["targets"][0]


def _m365_target(kind: str, passphrase_env: str | None = None) -> dict[str, Any]:
    return {
        "name": "m365",
        "type": kind,
        "auth": {
            "login_host": "login.microsoftonline.com",
            "credential": {"private_key_passphrase_from_env": passphrase_env},
        },
        "graph": {"base_url": "https://graph.microsoft.com/v1.0"},
    }


_M365_KINDS = ["sharepoint_online", "exchange_online"]


@pytest.mark.parametrize("kind", _M365_KINDS)
def test_strict_mode_accepts_listed_m365_hosts(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv(
        "DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS",
        "login.microsoftonline.com,graph.microsoft.com",
    )
    assert_explicit_destination_allowlisted(_m365_target(kind), f"{kind} target")


@pytest.mark.parametrize("kind", _M365_KINDS)
@pytest.mark.parametrize(
    "listed", ["", "login.microsoftonline.com", "graph.microsoft.com"]
)
def test_strict_mode_refuses_an_unlisted_m365_host_on_load(
    kind: str, listed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", listed)
    with pytest.raises(ValueError, match=f"{kind} target"):
        normalize_config({"targets": [_m365_target(kind)]})


@pytest.mark.parametrize("kind", _M365_KINDS)
def test_reserved_name_is_refused_as_m365_passphrase_source(kind: str) -> None:
    reserved = sorted(BOAR_INTERNAL_ENV_NAMES)[0]
    with pytest.raises(ValueError, match="private_key_passphrase_from_env.*reserved"):
        normalize_config({"targets": [_m365_target(kind, reserved)]})


@pytest.mark.parametrize(("raw", "expected"), [("false", False), ("true", True)])
@pytest.mark.parametrize(
    "path",
    [
        ("notifications", "findings_push"),
        ("notifications", "itsm"),
        ("findings_sink",),
    ],
)
def test_outbound_opt_in_is_strict(
    path: tuple[str, ...], raw: str, expected: bool
) -> None:
    block: dict[str, Any] = {"allow_private_networks": raw}
    for key in reversed(path):
        block = {key: block}
    out: Any = normalize_config({"targets": [], **block})
    for key in path:
        out = out[key]
    assert out["allow_private_networks"] is expected
