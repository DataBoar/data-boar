"""An unfinished WebAuthn ceremony costs the server nothing, so none blocks another."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from webauthn.helpers import bytes_to_base64url

from api import webauthn_routes
from core.webauthn_rp import challenges

CREDENTIAL_ID = b"unit-test-credential-id-32bytes!!"


@pytest.fixture(autouse=True)
def empty_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(challenges, "_finished", {})


def test_unfinished_ceremonies_are_not_stored_and_all_stay_valid() -> None:
    tokens = [challenges.issue("auth", b"%d" % n) for n in range(5000)]
    assert not challenges._finished
    assert all(
        challenges.challenge_of(token, "auth") == b"%d" % n
        for n, token in enumerate(tokens)
    )


def test_a_state_is_refused_when_expired_changed_or_of_the_other_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr(challenges.time, "monotonic", lambda: now[0])
    token = challenges.issue("auth", b"x" * 64)
    assert challenges.challenge_of(token, "auth") == b"x" * 64
    assert challenges.challenge_of(token, "reg") is None
    for bad in (
        "",
        "a",
        "é",
        "=",
        token[:-4],
        token + "AAAA",
        ("B" if token[0] == "A" else "A") + token[1:],
        token[:-1] + ("A" if token[-1] != "A" else "Q"),
        "A" * 1_000_000,
    ):
        assert challenges.challenge_of(bad, "auth") is None, bad[:20]
        assert not challenges.finish(bad, "auth")
    now[0] += challenges.TTL_SECONDS + 1
    assert challenges.challenge_of(token, "auth") is None
    assert not challenges.finish(token, "auth")


def test_a_state_of_another_process_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    token = challenges.issue("auth", b"x")
    monkeypatch.setattr(challenges, "_key", b"another process")
    assert challenges.challenge_of(token, "auth") is None


def test_a_state_finishes_once_and_its_record_expires(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr(challenges.time, "monotonic", lambda: now[0])
    token = challenges.issue("auth", b"x")
    assert challenges.finish(token, "auth")
    assert not challenges.finish(token, "auth")
    assert challenges.challenge_of(token, "auth") is None
    now[0] += challenges.TTL_SECONDS + 1
    assert challenges.finish(challenges.issue("auth", b"y"), "auth")
    assert len(challenges._finished) == 1


def test_finished_records_have_a_total_limit_for_each_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(challenges, "MAX_FINISHED_PER_KIND", 2)
    used = [challenges.issue("auth", b"%d" % n) for n in range(2)]
    assert all(challenges.finish(token, "auth") for token in used)
    waiting = challenges.issue("auth", b"w")
    with pytest.raises(challenges.TooManyFinishedError) as err:
        challenges.finish(waiting, "auth")
    assert 1 <= err.value.retry_after <= challenges.TTL_SECONDS + 1
    # Full means refused, never forgotten: a used state stays used.
    assert not any(challenges.finish(token, "auth") for token in used)
    assert challenges.challenge_of(waiting, "auth") == b"w"
    assert challenges.finish(challenges.issue("reg", b"r"), "reg")


@contextmanager
def _app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, registered: bool) -> Any:
    import api.routes as routes

    monkeypatch.setenv(
        "DATA_BOAR_WEBAUTHN_TOKEN_SECRET", "unit-test-webauthn-secret-min-16"
    )
    cfg = tmp_path / "config.yaml"
    config = {
        "targets": [],
        "report": {"output_dir": str(tmp_path)},
        "sqlite_path": str(tmp_path / "audit.db"),
        "api": {
            "port": 8088,
            "api_key": "dummy-key",
            "webauthn": {
                "enabled": True,
                "rp_id": "localhost",
                "origin": "http://testserver",
            },
        },
    }
    cfg.write_text(yaml.safe_dump(config), encoding="utf-8")
    prev = (routes._config_path, routes._config, routes._audit_engine)
    routes._config_path, routes._config, routes._audit_engine = str(cfg), None, None
    try:
        if registered:
            routes._get_engine().db_manager.webauthn_save_credential(
                user_id=b"u",
                credential_id=CREDENTIAL_ID,
                public_key=b"k" * 64,
                sign_count=0,
            )
        yield lambda host: TestClient(routes.app, client=(host, 5000))
    finally:
        routes._config_path, routes._config, routes._audit_engine = prev


HEADERS = {"X-API-Key": "dummy-key"}


@pytest.mark.parametrize("ceremony", ["registration", "authentication"])
def test_users_of_one_address_are_not_refused_by_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ceremony: str
) -> None:
    """An undeclared proxy or a NAT shows many people as one address (#2707)."""
    with _app(
        tmp_path, monkeypatch, registered=ceremony == "authentication"
    ) as client_at:
        client = client_at("192.0.2.1")
        url = f"/auth/webauthn/{ceremony}/options"
        codes = {client.post(url, headers=HEADERS).status_code for _ in range(40)}
        assert codes == {200}


def _sign_in(client: TestClient, state: str) -> Any:
    return client.post(
        "/auth/webauthn/authentication/verify",
        json={
            "state": state,
            "credential": {"rawId": bytes_to_base64url(CREDENTIAL_ID)},
        },
    )


def _verifier(good: list[bool], seen: list[bytes]) -> Callable[..., Any]:
    def verify(**kwargs: Any) -> Any:
        seen.append(kwargs["expected_challenge"])
        if not good[0]:
            raise ValueError("bad signature")
        return SimpleNamespace(new_sign_count=1)

    return verify


def test_sign_in_started_before_the_others_still_finishes_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good, seen = [True], []
    monkeypatch.setattr(
        webauthn_routes, "verify_authentication_response", _verifier(good, seen)
    )
    with _app(tmp_path, monkeypatch, registered=True) as client_at:
        client = client_at("192.0.2.1")
        url = "/auth/webauthn/authentication/options"
        first = client.post(url).json()
        for _ in range(40):
            assert client.post(url).status_code == 200
        done = _sign_in(client, first["state"])
        assert done.status_code == 200
        assert bytes_to_base64url(seen[0]) == first["options"]["challenge"]
        again = _sign_in(client, first["state"])
        assert again.status_code == 400
        assert "set-cookie" not in again.headers


def test_failed_verifications_fill_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else anyone could spend the limit that protects the finished sign-ins."""
    good: list[bool] = [False]
    monkeypatch.setattr(
        webauthn_routes, "verify_authentication_response", _verifier(good, [])
    )
    monkeypatch.setattr(challenges, "MAX_FINISHED_PER_KIND", 1)
    with _app(tmp_path, monkeypatch, registered=True) as client_at:
        client = client_at("192.0.2.1")
        url = "/auth/webauthn/authentication/options"
        states = [client.post(url).json()["state"] for _ in range(3)]
        assert [_sign_in(client, s).status_code for s in states] == [400] * 3
        good[0] = True
        assert _sign_in(client, states[0]).status_code == 200
        full = _sign_in(client, states[1])
        assert full.status_code == 429
        assert int(full.headers["Retry-After"]) >= 1
        assert "set-cookie" not in full.headers
