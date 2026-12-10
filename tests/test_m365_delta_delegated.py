"""Delegated Graph delta scan (simulated Graph only, brief M1 Part B)."""

from __future__ import annotations

import json
from pathlib import Path

pytest_plugins = ["tests.m365_graph_scan_fixtures"]  # noqa: E402

from tests.m365_fake_graph import GRAPH_HOST, make_target  # noqa: E402
from tests.test_sharepoint_online_connector import EXPECTED, scan  # noqa: E402


def _delta_target(state_path: Path, **overrides: object) -> dict:
    return make_target(
        sync={
            "mode": "delta",
            "delta_state_path": str(state_path),
        },
        **overrides,
    )


def test_delta_first_scan_uses_root_delta_and_persists_state(
    make_fake, tmp_path: Path, monkeypatch
) -> None:
    state_file = tmp_path / "delta-state.json"
    fake = make_fake()
    out = scan(fake, _delta_target(state_file))
    assert out.paths == EXPECTED
    assert any("/root/delta" in r.url for r in fake.requests)
    raw = json.loads(state_file.read_text(encoding="utf-8"))
    assert raw.get("format") == "databoar-m365-graph-delta"
    drives = raw.get("drives")
    assert isinstance(drives, dict) and drives
    link = next(iter(drives.values()))
    assert link.startswith(f"https://{GRAPH_HOST}/")
    assert "deltatoken" in link.lower()


def test_delta_second_scan_follows_stored_link(
    make_fake, tmp_path: Path, monkeypatch
) -> None:
    state_file = tmp_path / "delta-state.json"
    fake = make_fake()
    target = _delta_target(state_file)
    scan(fake, target)
    before = len(fake.requests)
    fake.queue_delta_followup([[]])
    scan(fake, target)
    delta_urls = [r.url for r in fake.requests[before:] if "delta" in r.url.lower()]
    assert delta_urls
    assert "deltatoken" in delta_urls[0].lower()


def test_delta_410_triggers_full_children_resync(
    make_fake, tmp_path: Path, monkeypatch
) -> None:
    state_file = tmp_path / "delta-state.json"
    fake = make_fake()
    target = _delta_target(state_file)
    scan(fake, target)
    before = len(fake.requests)
    fake.expire_delta_token("1")
    scan(fake, target)
    new = fake.requests[before:]
    assert any("/children" in r.url for r in new)
