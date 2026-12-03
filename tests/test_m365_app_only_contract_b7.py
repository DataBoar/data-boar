"""Contract items of design T8.4 that the first version did not follow (review B7
of PR #2453): the client assertion signed with ``cryptography`` only (§3), the
drive reference taken from the first child when the drive root has no
``parentReference.driveId`` (§4.3, P-10), and the account-state failure written
once per target with the count (§4.2).

Simulated tenant only; no network, no real credential.
"""

from __future__ import annotations

import ast
import base64
import json
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from connectors import m365_app_only_auth
from connectors.m365_app_only_auth import AppOnlyCredentialPaths
from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A
from tests.m365_fake_graph import OTHER_DRIVE_ID, TEST_CLIENT_ID, File, install_fake_dns
from tests.m365_fake_graph_app_only import (
    Credentials,
    FakeTenant,
    UserSpec,
    make_credentials,
)


def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _paths(creds: Credentials, lifetime: int = 300) -> AppOnlyCredentialPaths:
    return AppOnlyCredentialPaths(
        certificate_path=creds.certificate_path,
        private_key_path=creds.private_key_path,
        certificate_sha256=creds.certificate_sha256,
        assertion_lifetime_seconds=lifetime,
        passphrase_env=None,
    )


def test_B7_assertion_module_does_not_use_pyjwt() -> None:
    """Design §3: no msal and no PyJWT in the app-only signing path."""
    source = Path(m365_app_only_auth.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"jwt", "msal"}, imported


def test_B7_assertion_header_claims_and_pss_salt(tmp_path: Path) -> None:
    """DT8.4-16 and DT8.4-17: header, claims and a PSS signature with MGF1-SHA256
    and a 32-byte salt; two assertions in a row have different jti."""
    creds = make_credentials(tmp_path / "creds")
    tenant = "7e5a0000-0000-4000-8000-0000000a0001"
    first = m365_app_only_auth.sign_client_assertion(
        _paths(creds, 300),
        client_id=TEST_CLIENT_ID,
        tenant=tenant,
        login_host="login.microsoftonline.com",
    )
    second = m365_app_only_auth.sign_client_assertion(
        _paths(creds, 300),
        client_id=TEST_CLIENT_ID,
        tenant=tenant,
        login_host="login.microsoftonline.com",
    )
    head_b64, claims_b64, sig_b64 = first.split(".")
    header = json.loads(_b64(head_b64))
    claims = json.loads(_b64(claims_b64))
    assert header == {
        "alg": "PS256",
        "typ": "JWT",
        "x5t#S256": m365_app_only_auth.x5t_s256_hex(creds.certificate_sha256),
    }
    assert claims["aud"] == (
        f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
    )
    assert claims["iss"] == claims["sub"] == TEST_CLIENT_ID
    assert claims["nbf"] == claims["iat"]
    assert claims["exp"] - claims["nbf"] == 300
    assert claims["jti"] != json.loads(_b64(second.split(".")[1]))["jti"]
    creds.public_key.verify(
        _b64(sig_b64),
        f"{head_b64}.{claims_b64}".encode("ascii"),
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
        hashes.SHA256(),
    )


def test_DT8_4_26b_root_without_drive_id_uses_first_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``root_folder: /`` and a drive root with no ``parentReference.driveId``:
    the first child gives the reference; a child of another drive is ignored."""
    creds = make_credentials(tmp_path / "creds")

    class RootWithoutDriveId(FakeTenant):
        def _user_drive(
            self, request: httpx.Request, guid: str, tail: str
        ) -> httpx.Response:
            if tail == "root":
                drive = self.drive(guid)
                body = drive._item_json(drive.root)
                body.pop("parentReference", None)
                return httpx.Response(200, json=body)
            return super()._user_drive(request, guid, tail)

    users = {
        A.U1: UserSpec(
            {"a.txt": A.CPF_TXT, "z.txt": File(A.CPF_TXT, drive_id=OTHER_DRIVE_ID)}
        )
    }
    fake = RootWithoutDriveId(creds, TEST_CLIENT_ID, users)
    install_fake_dns(monkeypatch, fake)
    target = A.with_users(A.make_app_only_target(creds), user_ids=[A.U1])

    out = A.scan(fake, target)

    assert A.failure_details(out.db, "config_error") == [], out.db.failures
    assert A.paths(out.db) == {f"onedrive:users/{A.U1}/a.txt"}, out.db.findings
    skipped = A.failure_details(out.db, "skipped")
    assert any("other_drive=1" in d for d in skipped), out.db.failures


def test_DT8_4_24b_unconfirmed_accounts_recorded_once_with_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two users whose account state cannot be read: their drives are not asked
    for, and one ``permission_denied`` failure carries the count."""
    creds = make_credentials(tmp_path / "creds")
    users = {
        A.U1: UserSpec({"a.txt": A.CPF_TXT}, enabled=None),
        A.U2: UserSpec({"b.txt": A.CPF_TXT}, enabled=None),
    }
    fake = FakeTenant(creds, TEST_CLIENT_ID, users)
    install_fake_dns(monkeypatch, fake)

    out = A.scan(fake, A.make_app_only_target(creds))

    details = A.failure_details(out.db, "permission_denied")
    assert len(details) == 1, out.db.failures
    assert details[0].startswith(
        "cannot confirm the account is enabled (users.include_disabled is false)"
    )
    assert "2 users" in details[0], details
    assert fake.drive_guids_requested() == set()
