"""SDK MetadataProjection host mirror (#2456, data-boar-sdk trust.rs / ADR-0003)."""

from __future__ import annotations

import uuid

import pytest

from core.sdk.metadata_projection import (
    MetadataProjectionError,
    build_metadata_projection,
    is_session_token,
    new_projection_session_id,
)


def test_new_projection_session_id_is_canonical_uuid() -> None:
    token = new_projection_session_id()
    assert is_session_token(token)
    uuid.UUID(token)


def test_build_metadata_projection_uses_projection_uuid_not_scan_session() -> None:
    scan_sid = "abc123def456_20251210_120000"
    projection = build_metadata_projection(
        "customers",
        "email",
        "lgpd_art_5_i",
        scan_session_id=scan_sid,
    )
    assert projection["table"] == "customers"
    assert projection["column"] == "email"
    assert projection["norm_tag"] == "lgpd_art_5_i"
    assert is_session_token(projection["session_id"])
    assert projection["session_id"] != scan_sid
    assert projection["scan_session_id"] == scan_sid


def test_build_metadata_projection_rejects_internal_scan_session_shape_as_session_id() -> (
    None
):
    bad = "l3-sess-01"
    with pytest.raises(MetadataProjectionError, match="session token"):
        build_metadata_projection(
            "users",
            "cpf",
            "lgpd_art_5_ii",
            scan_session_id=bad,
            projection_session_id=bad,
        )


def test_is_session_token_rejects_digit_only_pii() -> None:
    assert not is_session_token("52998224725")
    assert not is_session_token("4539578763621486")
