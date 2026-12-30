"""The heatmap is optional: a plotting library that fails to import only omits it
(review B5 of PR #2453; the behaviour before that PR).

Setting ``sys.modules[name] = None`` makes ``import name`` raise ``ImportError``
while ``importlib.util.find_spec`` may still report the package as installed,
which is what a broken install (missing native library) looks like.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import report.generator as generator
from core.database import LocalDBManager
from report.generator import generate_report


def _seed(db_path: str, sid: str = "heatmap-sess-01") -> str:
    mgr = LocalDBManager(db_path)
    try:
        mgr.create_session_record(sid)
        mgr.set_current_session_id(sid)
        mgr.save_finding(
            "database",
            target_name="prod-postgres",
            schema_name="public",
            table_name="users",
            column_name="email",
            sensitivity_level="HIGH",
            pattern_detected="EMAIL",
            norm_tag="LGPD Art. 5(I)",
        )
        mgr.finish_session(sid)
    finally:
        mgr.dispose()
    return sid


@pytest.mark.parametrize("broken", ["matplotlib", "seaborn"])
def test_B5_broken_plotting_library_only_omits_heatmap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    monkeypatch.setattr(generator, "_PLOT_AVAILABLE", True)
    monkeypatch.setitem(sys.modules, broken, None)
    if broken == "matplotlib":
        monkeypatch.setitem(sys.modules, "matplotlib.pyplot", None)
    out_dir = tmp_path / "reports"
    out_dir.mkdir()
    db_path = tmp_path / "audit.db"
    sid = _seed(str(db_path))
    mgr = LocalDBManager(str(db_path))
    try:
        mgr.set_current_session_id(sid)
        path = generate_report(mgr, sid, output_dir=str(out_dir))
    finally:
        mgr.dispose()

    assert path and Path(path).is_file()
    assert list(out_dir.glob("*.png")) == []
