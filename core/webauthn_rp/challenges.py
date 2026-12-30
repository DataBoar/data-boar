"""In-memory WebAuthn challenge/state store (single-process; see docs)."""

from __future__ import annotations

import math
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Literal

TTL_SECONDS = 300.0
# A full store refuses new entries. It never evicts a ceremony in progress.
# Each kind has its own total, so sign-in traffic cannot block registration.
MAX_PENDING_PER_CLIENT = 32
MAX_PENDING_PER_KIND = 4096

_kind = Literal["reg", "auth"]


@dataclass
class PendingWebAuthn:
    kind: _kind
    challenge: bytes
    expires_at: float
    # For authentication, we may need the current sign_count for the credential being used.
    credential_id: bytes | None
    client: str = ""


class TooManyPendingError(Exception):
    """No room for another pending ceremony. ``retry_after`` is in seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many pending WebAuthn ceremonies.")
        self.retry_after = retry_after


_lock = threading.Lock()
_store: dict[str, PendingWebAuthn] = {}


def new_state_token() -> str:
    return secrets.token_urlsafe(32)


def put_pending(
    *,
    token: str,
    kind: _kind,
    challenge: bytes,
    credential_id: bytes | None = None,
    client: str = "",
) -> None:
    now = time.monotonic()
    with _lock:
        _prune_unlocked(now)
        same_kind = [p for p in _store.values() if p.kind == kind]
        same_client = [p for p in same_kind if p.client == client]
        for group, limit in (
            (same_client, MAX_PENDING_PER_CLIENT),
            (same_kind, MAX_PENDING_PER_KIND),
        ):
            if len(group) >= limit:
                wait = min(p.expires_at for p in group) - now
                raise TooManyPendingError(max(1, math.ceil(wait)))
        _store[token] = PendingWebAuthn(
            kind=kind,
            challenge=challenge,
            expires_at=now + TTL_SECONDS,
            credential_id=credential_id,
            client=client,
        )


def pop_pending(token: str) -> PendingWebAuthn | None:
    now = time.monotonic()
    with _lock:
        _prune_unlocked(now)
        return _store.pop(token, None)


def _prune_unlocked(now: float) -> None:
    dead = [k for k, v in _store.items() if v.expires_at < now]
    for k in dead:
        del _store[k]
