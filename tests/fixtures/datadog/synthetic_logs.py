"""Simulated Datadog Logs API v2 payloads for connector tests (#2521).

Checksum-valid synthetic Brazilian CPF only — zero real log data. Safe to commit.
The ``httpx.MockTransport`` used by the tests never opens a socket.
"""

from __future__ import annotations

from typing import Any

from tests.fixtures.hubspot.synthetic_crm import SYNTHETIC_CPF_FORMATTED

SYNTHETIC_QUERY = "service:synthetic-audit"


def log_event(message: str, event_id: str = "evt-1") -> dict[str, Any]:
    """One item of ``GET /api/v2/logs/events`` ``data[]``."""
    return {
        "id": event_id,
        "type": "log",
        "attributes": {
            "message": message,
            "status": "info",
            "service": "synthetic-audit",
        },
    }


def logs_page(messages: list[str], *, after: str | None = None) -> dict[str, Any]:
    """One page of the Logs API v2 list-events response."""
    payload: dict[str, Any] = {
        "data": [
            log_event(message, event_id=f"evt-{i}")
            for i, message in enumerate(messages, start=1)
        ],
        "meta": {},
    }
    if after:
        payload["meta"] = {"page": {"after": after}}
    return payload


def pii_log_message() -> str:
    """Synthetic log line carrying a checksum-valid synthetic CPF."""
    return f"synthetic-audit request finished for document {SYNTHETIC_CPF_FORMATTED}"


def marker_messages(count: int) -> list[str]:
    """Distinct marker lines, so a sample cap can be counted exactly."""
    return [f"SYNTHETIC-MARKER-{i:03d} no personal data here" for i in range(count)]
