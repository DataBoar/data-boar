"""Reports are written even when report.output_dir does not exist yet (#2668)."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.database import LocalDBManager
from report.generator import (
    _create_heatmap,
    generate_report,
    generate_session_heatmap,
)


@pytest.fixture
def session(tmp_path):
    db = LocalDBManager(str(tmp_path / "audit.db"))
    sid = "outdir-session-2668"
    db.set_current_session_id(sid)
    db.create_session_record(sid)
    db.save_finding(
        source_type="filesystem",
        target_name="fs",
        path="/data",
        file_name="a.txt",
        data_type="text",
        sensitivity_level="HIGH",
        pattern_detected="LGPD_CPF",
        norm_tag="LGPD",
        ml_confidence=90,
    )
    db.finish_session(sid)
    yield db, sid
    db.dispose()


def test_generate_report_creates_missing_output_dir(session, tmp_path):
    db, sid = session
    out = tmp_path / "data" / "reports"
    path = generate_report(db, sid, output_dir=str(out))
    assert path and Path(path).is_file()


def test_heatmap_only_creates_missing_output_dir(session, tmp_path):
    pytest.importorskip("seaborn")
    db, sid = session
    out = tmp_path / "data" / "heatmaps"
    path = generate_session_heatmap(db, sid, output_dir=str(out))
    assert path and Path(path).is_file()


def test_heatmap_creates_only_the_configured_folder(tmp_path):
    """The session id names the file; it must never decide which folder is created."""
    pytest.importorskip("seaborn")
    out = tmp_path / "reports"
    rows = [{"target_name": "fs", "sensitivity_level": "HIGH"}]
    with pytest.raises(OSError):
        _create_heatmap([], rows, output_dir=str(out), session_id="x/y")
    assert out.is_dir()
    assert list(out.iterdir()) == []
