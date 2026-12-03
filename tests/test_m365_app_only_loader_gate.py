"""Loader gate for the app-only key passphrase name (design T8.4 §2, review B7).

``auth.credential.private_key_passphrase_from_env`` goes through
``_gate_non_rest_env_credential``: a name reserved for this process is refused at
load time, and the value is never copied into the config.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from config.loader import BOAR_INTERNAL_ENV_NAMES, normalize_config
from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A
from tests.m365_fake_graph_app_only import make_credentials


def _config(tmp_path: Path, passphrase_env: str | None) -> dict[str, object]:
    target = A.make_app_only_target(make_credentials(tmp_path / "creds"))
    target["auth"]["credential"]["private_key_passphrase_from_env"] = passphrase_env
    return {"targets": [target], "api": {}, "report": {"output_dir": "."}}


def test_B7_reserved_name_as_passphrase_source_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DT8.4-14: a reserved process name as the passphrase source fails in
    normalize_config."""
    reserved = sorted(BOAR_INTERNAL_ENV_NAMES)[0]
    monkeypatch.setenv(reserved, "unit-test-value")
    with pytest.raises(ValueError, match="private_key_passphrase_from_env.*reserved"):
        normalize_config(_config(tmp_path, reserved))


def test_B7_operator_passphrase_name_loads_without_copying_the_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: an ordinary name loads, and the value stays out of the config."""
    monkeypatch.setenv("DATA_BOAR_M365_KEY_PASSPHRASE", "unit-test-passphrase")
    out = normalize_config(_config(tmp_path, "DATA_BOAR_M365_KEY_PASSPHRASE"))
    assert "unit-test-passphrase" not in repr(out)


def test_B7_null_passphrase_name_loads(tmp_path: Path) -> None:
    out = normalize_config(_config(tmp_path, None))
    cred = out["targets"][0]["auth"]["credential"]
    assert cred["private_key_passphrase_from_env"] is None


def test_B7_strict_mode_with_approved_hosts_loads_passphrase_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Strict mode: with the login and Graph hosts approved by the operator, a
    target naming an ordinary passphrase variable still loads."""
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_STRICT", "1")
    monkeypatch.setenv(
        "DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS",
        "login.microsoftonline.com,graph.microsoft.com",
    )
    monkeypatch.setenv("DATA_BOAR_M365_KEY_PASSPHRASE", "unit-test-passphrase")
    out = normalize_config(_config(tmp_path, "DATA_BOAR_M365_KEY_PASSPHRASE"))
    cred = out["targets"][0]["auth"]["credential"]
    assert cred["private_key_passphrase_from_env"] == "DATA_BOAR_M365_KEY_PASSPHRASE"
