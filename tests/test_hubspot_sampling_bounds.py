"""HubSpot sampling bounds: stop when full, page cap, repeated cursor (fakes only)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from connectors import hubspot_connector
from connectors.hubspot_connector import HubSpotConnector
from tests.fixtures.hubspot.synthetic_crm import objects_page, properties_response


def _run(
    monkeypatch: pytest.MonkeyPatch,
    names: tuple[str, ...],
    page_for: Any,
    *,
    sample_limit: int = 2,
) -> tuple[int, MagicMock, MagicMock]:
    """Scan contacts with ``page_for(n)`` as the n-th object page (from 1)."""
    pages = 0

    def get_json(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        nonlocal pages
        if "/properties/" in path:
            return properties_response(*names)
        pages += 1
        if pages > 50:
            pytest.fail("pagination is not bounded")
        return page_for(pages)

    scanner = MagicMock()
    scanner.scan_column.return_value = {"sensitivity_level": "LOW"}
    dbm = MagicMock()
    conn = HubSpotConnector(
        {"name": "crm", "type": "hubspot", "objects": ["contacts"]},
        scanner,
        dbm,
        sample_limit=sample_limit,
    )
    monkeypatch.setattr(hubspot_connector, "_HTTPX_AVAILABLE", True)
    monkeypatch.setattr(conn, "connect", lambda: None)
    monkeypatch.setattr(conn, "_get_json", get_json)
    conn.run()
    return pages, scanner, dbm


def test_stops_paging_when_every_property_is_full(monkeypatch):
    pages, scanner, dbm = _run(
        monkeypatch,
        ("email",),
        lambda n: objects_page([{"email": f"v{n}"}], after=f"c{n}"),
    )

    assert pages == 2
    scanner.scan_column.assert_called_once_with("email", "email v1 v2")
    dbm.save_failure.assert_not_called()


def test_page_cap_records_a_scan_failure(monkeypatch):
    monkeypatch.setattr(hubspot_connector, "_MAX_OBJECT_PAGES", 3, raising=False)
    pages, scanner, dbm = _run(
        monkeypatch,
        ("email", "rare"),
        lambda n: objects_page([{"email": f"v{n}"}], after=f"c{n}"),
    )

    assert pages == 3
    dbm.save_failure.assert_called_once()
    target, reason, detail = dbm.save_failure.call_args.args
    assert (target, reason) == ("crm", "limit_reached")
    assert "contacts" in detail
    # What was sampled before the cut is still scanned.
    assert scanner.scan_column.call_count == 2


def test_repeated_cursor_records_a_scan_failure(monkeypatch):
    pages, scanner, dbm = _run(
        monkeypatch,
        ("email", "rare"),
        lambda n: objects_page([{"email": f"v{n}"}], after="same"),
    )

    assert pages == 2
    dbm.save_failure.assert_called_once()
    _target, reason, detail = dbm.save_failure.call_args.args
    assert reason == "error"
    assert "cursor" in detail
    assert scanner.scan_column.call_count == 2


def test_last_page_at_the_cap_is_not_a_cut(monkeypatch):
    monkeypatch.setattr(hubspot_connector, "_MAX_OBJECT_PAGES", 2, raising=False)
    pages, _scanner, dbm = _run(
        monkeypatch,
        ("email", "rare"),
        lambda n: objects_page([{"email": "v"}], after="c1" if n == 1 else None),
    )

    assert pages == 2
    dbm.save_failure.assert_not_called()
