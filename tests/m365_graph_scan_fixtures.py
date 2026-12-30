"""Shared pytest fixtures for M365 simulated Graph scan tests (no network)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.m365_fake_graph import FakeGraph, install_fake_dns
from tests.test_sharepoint_online_connector import tree


@pytest.fixture
def make_fake(monkeypatch: pytest.MonkeyPatch):
    made: list[FakeGraph] = []

    def factory(t: dict[str, Any] | None = None, **kw: Any) -> FakeGraph:
        fake = FakeGraph(tree() if t is None else t, **kw)
        install_fake_dns(monkeypatch, fake)
        made.append(fake)
        return fake

    yield factory
    for fake in made:
        assert fake.violations == [], fake.violations
