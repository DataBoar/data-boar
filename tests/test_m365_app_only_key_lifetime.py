"""Private key lifetime in app-only mode (design T8.4 §3, review B3 of PR #2453).

The design says the private key lives in memory only while each client assertion
is signed, and never in an attribute of the connector. Every signing opens the
key file again through every file control of the loader (git ancestry, private
directory, descriptor proof, size cap, certificate match).

Simulated tenant only; no network, no real credential.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A
from tests.m365_fake_graph import TEST_CLIENT_ID, install_fake_dns
from tests.m365_fake_graph_app_only import FakeTenant, UserSpec, make_credentials

_TWO_USERS = {
    A.U1: UserSpec({"a.txt": A.CPF_TXT}),
    A.U2: UserSpec({"b.txt": A.CPF_TXT}),
}


def _holds_private_key(obj: object, seen: set[int] | None = None) -> bool:
    """True if ``obj`` or anything reachable from its attributes is a private key."""
    seen = set() if seen is None else seen
    if id(obj) in seen:
        return False
    seen.add(id(obj))
    if isinstance(obj, rsa.RSAPrivateKey):
        return True
    if isinstance(obj, dict):
        return any(_holds_private_key(v, seen) for v in obj.values())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return any(_holds_private_key(v, seen) for v in obj)
    if isinstance(obj, (str, bytes, int, float, bool, type(None))):
        return False
    attrs: dict[str, object] = {}
    if hasattr(obj, "__dict__"):
        attrs.update(vars(obj))
    for slot in getattr(type(obj), "__slots__", ()):
        if hasattr(obj, slot):
            attrs[slot] = getattr(obj, slot)
    if type(obj).__module__.startswith(("connectors.", "core.")):
        return any(_holds_private_key(v, seen) for v in attrs.values())
    return False


def test_B3_no_private_key_on_connector_during_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the scan reads the drives, no connector attribute holds the key."""
    creds = make_credentials(tmp_path / "creds")
    seen_during_scan: list[bool] = []
    holder: dict[str, object] = {}

    class Probe(FakeTenant):
        def _user_drive(
            self, request: httpx.Request, guid: str, tail: str
        ) -> httpx.Response:
            seen_during_scan.append(_holds_private_key(holder["conn"]))
            return super()._user_drive(request, guid, tail)

    fake = Probe(creds, TEST_CLIENT_ID, _TWO_USERS)
    install_fake_dns(monkeypatch, fake)
    conn, db, _clock, _stream = A._build(fake, A.make_app_only_target(creds))
    holder["conn"] = conn

    conn.run()

    # the probe ran, so the scan reached the drives
    assert seen_during_scan, db.failures
    assert not any(seen_during_scan), "private key held by the connector mid-scan"
    assert not _holds_private_key(conn)


def test_B3_no_private_key_on_connector_after_list_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``list_scope()`` leaves no key behind on the connector."""
    creds = make_credentials(tmp_path / "creds")
    fake = FakeTenant(creds, TEST_CLIENT_ID, _TWO_USERS)
    install_fake_dns(monkeypatch, fake)
    conn, _db, _clock, _stream = A._build(fake, A.make_app_only_target(creds))

    entries = conn.list_scope()

    assert entries
    assert not _holds_private_key(conn)


def test_B3_key_file_controls_rerun_on_every_signing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key that stops passing a file control before a renewal is refused:
    ``config_error`` citing the key path, and no second token request.
    """
    (tmp_path / "store").mkdir()
    creds = make_credentials(tmp_path / "store" / "creds")

    class TurnsUnsafe(FakeTenant):
        def _user_drive(
            self, request: httpx.Request, guid: str, tail: str
        ) -> httpx.Response:
            if not (tmp_path / "store" / ".git").exists():
                (tmp_path / "store" / ".git").mkdir()
                # Create a real git repo with HEAD
                (tmp_path / "store" / ".git" / "HEAD").write_text(
                    "ref: refs/heads/main\n", encoding="utf-8"
                )
                self.expire_access_after(0)
            return super()._user_drive(request, guid, tail)

    fake = TurnsUnsafe(creds, TEST_CLIENT_ID, _TWO_USERS)
    install_fake_dns(monkeypatch, fake)

    out = A.scan(fake, A.make_app_only_target(creds))

    details = A.failure_details(out.db, "config_error")
    assert details and any("private_key_path" in d for d in details), out.db.failures
    assert len(fake.token_requests) == 1, fake.token_requests
