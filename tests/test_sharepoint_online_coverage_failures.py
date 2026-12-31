"""``sharepoint_online``: folders that are not read are recorded (simulated Graph only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

pytest_plugins = ["tests.m365_graph_scan_fixtures"]

from tests.m365_fake_graph import make_target  # noqa: E402
from tests.test_sharepoint_online_connector import (  # noqa: E402
    EXPECTED,
    PREFIX,
    ROOT,
    patched_json,
    scan,
)


def _drop_value(body: dict[str, Any]) -> None:
    body.pop("value", None)


def test_folders_below_max_depth_are_recorded(make_fake) -> None:
    out = scan(make_fake(), make_target(max_depth=1))
    assert out.paths == {f"{PREFIX}/a.txt"}
    assert [r for _t, r, _d in out.db.failures] == ["limit_reached"]
    detail = out.details("limit_reached")[0]
    assert "max_depth" in detail and detail.startswith("1 ")


def test_complete_walk_records_no_depth_failure(make_fake) -> None:
    out = scan(make_fake())
    assert out.paths == EXPECTED
    assert out.db.failures == []


def test_listing_without_value_is_not_an_empty_folder(make_fake) -> None:
    fake = make_fake()
    sub_id = fake.id_of(f"{ROOT}/sub")
    transport = patched_json(
        fake, lambda r: f"/items/{sub_id}/children" in r.url.path, _drop_value
    )
    out = scan(fake, transport=transport)
    assert out.paths == {f"{PREFIX}/a.txt"}
    assert [r for _t, r, _d in out.db.failures] == ["scope_violation"]
    assert f"{PREFIX}/sub" in out.details("scope_violation")[0]


def test_delta_page_without_value_keeps_the_previous_state(
    make_fake, tmp_path: Path
) -> None:
    state = tmp_path / "delta-state.json"
    target = make_target(sync={"mode": "delta", "delta_state_path": str(state)})
    fake = make_fake()
    scan(fake, target)
    before = json.loads(state.read_text(encoding="utf-8"))
    transport = patched_json(fake, lambda r: "/root/delta" in r.url.path, _drop_value)
    out = scan(fake, target, transport=transport)
    assert [r for _t, r, _d in out.db.failures] == ["scope_violation"]
    assert json.loads(state.read_text(encoding="utf-8")) == before
