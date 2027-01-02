"""WebAuthn challenges carried by the signed ``state`` token (single-process; see docs).

An unfinished ceremony is not stored: its challenge travels in the token, so
any number of them uses no memory and none can block or evict another (#2707).
Only finished ceremonies are remembered, until their token expires, so a state
is accepted once. That record is filled by successful verifications only.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import math
import secrets
import struct
import threading
import time
from typing import Literal

TTL_SECONDS = 300.0
# Each kind has its own total. A full record refuses; it never forgets a used state.
MAX_FINISHED_PER_KIND = 4096

_kind = Literal["reg", "auth"]
_KIND_BYTE = {"reg": b"r", "auth": b"a"}
_MAC_SIZE = hashlib.sha256().digest_size
_HEADER = struct.Struct(">cd16s")  # kind, expiry (monotonic), nonce
_MAX_TOKEN_CHARS = 1024

# New for each process: a restart voids the ceremonies in progress.
_key = secrets.token_bytes(32)
_lock = threading.Lock()
_finished: dict[bytes, tuple[_kind, float]] = {}


class TooManyFinishedError(Exception):
    """No room to remember another finished ceremony. ``retry_after`` is in seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many finished WebAuthn ceremonies.")
        self.retry_after = retry_after


def issue(kind: _kind, challenge: bytes) -> str:
    """Return the state token of a new ceremony."""
    body = (
        _HEADER.pack(
            _KIND_BYTE[kind], time.monotonic() + TTL_SECONDS, secrets.token_bytes(16)
        )
        + challenge
    )
    return base64.urlsafe_b64encode(_mac(body) + body).rstrip(b"=").decode("ascii")


def challenge_of(token: str, kind: _kind) -> bytes | None:
    """Return the challenge of a valid, unused token of this *kind*."""
    opened = _open(token, kind)
    if opened is None:
        return None
    mac, _, challenge = opened
    with _lock:
        return None if mac in _finished else challenge


def finish(token: str, kind: _kind) -> bool:
    """Use the token up. False when it is not valid or was already used.

    Call it only after the credential was verified.
    """
    opened = _open(token, kind)
    if opened is None:
        return False
    mac, expires_at, _ = opened
    now = time.monotonic()
    with _lock:
        for old in [m for m, (_, expiry) in _finished.items() if expiry < now]:
            del _finished[old]
        if mac in _finished:
            return False
        same_kind = [expiry for k, expiry in _finished.values() if k == kind]
        if len(same_kind) >= MAX_FINISHED_PER_KIND:
            raise TooManyFinishedError(max(1, math.ceil(min(same_kind) - now)))
        _finished[mac] = (kind, expires_at)
        return True


def _mac(body: bytes) -> bytes:
    return hmac.digest(_key, body, "sha256")


def _open(token: str, kind: _kind) -> tuple[bytes, float, bytes] | None:
    if len(token) > _MAX_TOKEN_CHARS:
        return None
    try:
        raw = base64.b64decode(
            token + "=" * (-len(token) % 4), altchars=b"-_", validate=True
        )
    except (binascii.Error, ValueError):
        return None
    mac, body = raw[:_MAC_SIZE], raw[_MAC_SIZE:]
    if len(body) < _HEADER.size or not hmac.compare_digest(mac, _mac(body)):
        return None
    kind_byte, expires_at, _ = _HEADER.unpack_from(body)
    if kind_byte != _KIND_BYTE[kind] or expires_at < time.monotonic():
        return None
    return mac, expires_at, body[_HEADER.size :]
