"""Delta state file and deltaLink validation (simulated Graph only)."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

pytest_plugins = ["tests.m365_graph_scan_fixtures"]  # noqa: E402

from connectors.sharepoint_online_connector import (  # noqa: E402
    _DELTA_STATE_MARKER,
    _DELTA_STATE_VERSION,
    _load_delta_state,
    _save_delta_state,
)
from tests.m365_fake_graph import EVIL_HOST, GRAPH_HOST  # noqa: E402
from tests.test_sharepoint_online_connector import EXPECTED, scan  # noqa: E402
from tests.test_m365_delta_delegated import _delta_target  # noqa: E402


def test_load_delta_state_rejects_delta_link_outside_graph_base(tmp_path: Path) -> None:
    state_file = tmp_path / "delta-state.json"
    state_file.write_text(
        json.dumps(
            {
                "format": _DELTA_STATE_MARKER,
                "version": _DELTA_STATE_VERSION,
                "drives": {
                    "me:drive:drive-synthetic": (
                        f"https://{EVIL_HOST}/v1.0/me/drive/root/delta?$deltatoken=9"
                    ),
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = _load_delta_state(
        state_file,
        graph_host=GRAPH_HOST,
        graph_prefix=b"/v1.0/",
    )
    assert loaded == {}


def test_save_delta_state_drops_unsafe_delta_link(tmp_path: Path) -> None:
    state_file = tmp_path / "delta-state.json"
    _save_delta_state(
        state_file,
        {
            "me:drive:x": (
                f"https://{EVIL_HOST}/v1.0/me/drive/root/delta?$deltatoken=1"
            ),
        },
        graph_host=GRAPH_HOST,
        graph_prefix=b"/v1.0/",
    )
    raw = json.loads(state_file.read_text(encoding="utf-8"))
    assert raw.get("drives") == {}


def test_poisoned_state_falls_back_to_initial_delta_scan(
    make_fake, tmp_path: Path
) -> None:
    state_file = tmp_path / "delta-state.json"
    state_file.write_text(
        json.dumps(
            {
                "format": _DELTA_STATE_MARKER,
                "version": _DELTA_STATE_VERSION,
                "drives": {
                    "me:drive:drive-synthetic": (
                        f"https://{EVIL_HOST}/v1.0/me/drive/root/delta?$deltatoken=9"
                    ),
                },
            }
        ),
        encoding="utf-8",
    )
    fake = make_fake()
    out = scan(fake, _delta_target(state_file))
    assert out.paths == EXPECTED
    assert not any(EVIL_HOST in r.url for r in fake.requests)
    assert any("/root/delta" in r.url for r in fake.requests)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX file modes are not enforceable on NTFS: os.chmod only toggles the read-only flag",
)
def test_delta_state_file_created_with_mode_0600(make_fake, tmp_path: Path) -> None:
    state_file = tmp_path / "delta-state.json"
    fake = make_fake()
    scan(fake, _delta_target(state_file))
    assert state_file.is_file()
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600


def test_delta_link_validation_required_for_persist(
    make_fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removing _safe_next_link on persist must not store an off-graph deltaLink."""
    from connectors import sharepoint_online_connector as mod

    def noop_safe(link, host, prefix):  # type: ignore[no-untyped-def]
        return None

    monkeypatch.setattr(mod, "_safe_next_link", noop_safe)
    state_file = tmp_path / "delta-state.json"
    fake = make_fake()
    scan(fake, _delta_target(state_file))
    if state_file.exists():
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        assert raw.get("drives") == {}
    # With validation disabled, no deltaLink may be written at all (fail closed).
