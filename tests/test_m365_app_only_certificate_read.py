"""Certificate file read is bounded (parecer adversarial do PR #2453, T8.4 §3).

The private key read is already capped; the certificate read gets the same cap,
and an oversized file is refused before any parsing.
"""

from __future__ import annotations

from pathlib import Path
import pytest
from cryptography import x509

from connectors import m365_app_only_auth
from connectors.m365_app_only_auth import AppOnlyCredentialPaths
from tests.m365_fake_graph_app_only import Credentials, make_credentials


def _paths(creds: Credentials) -> AppOnlyCredentialPaths:
    return AppOnlyCredentialPaths(
        certificate_path=creds.certificate_path,
        private_key_path=creds.private_key_path,
        certificate_sha256=creds.certificate_sha256,
        assertion_lifetime_seconds=300,
        passphrase_env=None,
    )


def test_adv_oversized_certificate_refused_before_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = make_credentials(tmp_path / "creds")
    pem = creds.certificate_path.read_bytes()
    creds.certificate_path.write_bytes(pem + b"\n" * (1_048_576 + 1))
    parsed: list[int] = []
    real = m365_app_only_auth.x509.load_pem_x509_certificate

    def spy(data: bytes) -> x509.Certificate:
        parsed.append(len(data))
        return real(data)

    monkeypatch.setattr(m365_app_only_auth.x509, "load_pem_x509_certificate", spy)

    with pytest.raises(ValueError, match="certificate_path"):
        m365_app_only_auth.load_app_only_credential(_paths(creds))
    assert parsed == []


def test_adv_certificate_within_cap_still_loads(tmp_path: Path) -> None:
    """Control: a normal certificate passes and the key proof still runs."""
    creds = make_credentials(tmp_path / "creds")
    key = m365_app_only_auth.load_app_only_credential(_paths(creds))
    assert key.key_size == 2048
