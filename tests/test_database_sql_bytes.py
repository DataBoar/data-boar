"""Tests for ORM byte coercion helpers in ``core.database`` (WebAuthn read path)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from core.database import LocalDBManager, _as_sql_bytes


def test_as_sql_bytes_none_raises_typeerror() -> None:
    """_as_sql_bytes must match bytes() semantics: None is not coerced to b\"\"."""
    with pytest.raises(TypeError):
        _as_sql_bytes(None)


def test_webauthn_list_credentials_null_blob_raises(tmp_path: Path) -> None:
    """Corrupt NULL blob in webauthn_credentials must fail loudly on read (not silent b\"\")."""
    path = tmp_path / "webauthn_null_cred.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE webauthn_credentials ("
                "id INTEGER PRIMARY KEY, user_id BLOB NOT NULL, "
                "credential_id BLOB, public_key BLOB NOT NULL, "
                "sign_count INTEGER NOT NULL, created_at DATETIME, "
                "roles_json VARCHAR(512), session_epoch INTEGER NOT NULL DEFAULT 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO webauthn_credentials "
                "(user_id, credential_id, public_key, sign_count) "
                "VALUES (:u, NULL, :p, 1)"
            ),
            {"u": b"u" * 32, "p": b"pubkey-bytes"},
        )
    engine.dispose()

    mgr = LocalDBManager(str(path))
    try:
        with pytest.raises(TypeError):
            mgr.webauthn_list_credentials()
    finally:
        mgr.dispose()
