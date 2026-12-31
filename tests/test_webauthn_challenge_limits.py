"""Pending WebAuthn ceremonies are bounded in number and in time."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest
import yaml
from fastapi.testclient import TestClient

from core.webauthn_rp import challenges


@pytest.fixture(autouse=True)
def empty_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(challenges, "_store", {})


def _put(client: str, kind: Literal["reg", "auth"] = "auth") -> str:
    token = challenges.new_state_token()
    challenges.put_pending(token=token, kind=kind, challenge=b"x", client=client)
    return token


def test_one_client_reaches_its_cap_without_affecting_others() -> None:
    first = _put("192.0.2.1")
    for _ in range(challenges.MAX_PENDING_PER_CLIENT - 1):
        _put("192.0.2.1")
    with pytest.raises(challenges.TooManyPendingError) as err:
        _put("192.0.2.1")
    assert 1 <= err.value.retry_after <= challenges.TTL_SECONDS + 1
    other = _put("192.0.2.2")
    assert challenges.pop_pending(other) is not None
    assert challenges.pop_pending(first) is not None
    _put("192.0.2.1")


def test_total_cap_is_separate_for_each_ceremony(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(challenges, "MAX_PENDING_PER_KIND", 3)
    kept = [_put(f"192.0.2.{n}") for n in range(3)]
    with pytest.raises(challenges.TooManyPendingError):
        _put("192.0.2.9")
    assert len(challenges._store) == 3
    assert challenges.pop_pending(_put("192.0.2.9", "reg")) is not None
    assert all(challenges.pop_pending(token) for token in kept)


def test_expired_entries_free_their_place(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(challenges.time, "monotonic", lambda: now[0])
    for _ in range(challenges.MAX_PENDING_PER_CLIENT):
        _put("192.0.2.1")
    now[0] += challenges.TTL_SECONDS + 1
    _put("192.0.2.1")
    assert len(challenges._store) == 1


@pytest.mark.parametrize("ceremony", ["registration", "authentication"])
def test_options_answer_429_when_the_client_is_at_its_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ceremony: str
) -> None:
    import api.routes as routes

    monkeypatch.setenv(
        "DATA_BOAR_WEBAUTHN_TOKEN_SECRET", "unit-test-webauthn-secret-min-16"
    )
    monkeypatch.setattr(challenges, "MAX_PENDING_PER_CLIENT", 2)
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
        if ceremony == "authentication":
            routes._get_engine().db_manager.webauthn_save_credential(
                user_id=b"u",
                credential_id=b"unit-test-credential-id-32bytes!!",
                public_key=b"k" * 64,
                sign_count=0,
            )
        url = f"/auth/webauthn/{ceremony}/options"
        headers = {"X-API-Key": "dummy-key"}
        client = TestClient(routes.app, client=("192.0.2.1", 5000))
        codes = [client.post(url, headers=headers).status_code for _ in range(2)]
        assert codes == [200, 200]
        refused = client.post(url, headers=headers)
        assert refused.status_code == 429
        assert int(refused.headers["Retry-After"]) >= 1
        other = TestClient(routes.app, client=("192.0.2.2", 5000))
        assert other.post(url, headers=headers).status_code == 200
    finally:
        routes._config_path, routes._config, routes._audit_engine = prev
