"""Trends compare only sessions that share the scan scope."""

from __future__ import annotations

from collections.abc import Hashable
from typing import Any

import pandas as pd

from core.database import LocalDBManager
from report.generator import generate_report


def _total_row(
    tmp_path, sessions: list[tuple[str, str | None, int]]
) -> dict[Hashable, Any]:
    """Report the last of ``sessions`` (id, scope hash, finding count)."""
    mgr = LocalDBManager(str(tmp_path / "audit.db"))
    try:
        for sid, scope, count in sessions:
            mgr.set_current_session_id(sid)
            mgr.create_session_record(sid, config_scope_hash=scope)
            for i in range(count):
                mgr.save_finding(
                    "database",
                    target_name="T1",
                    column_name=f"c{i}",
                    sensitivity_level="HIGH",
                    pattern_detected="LGPD_CPF",
                    norm_tag="LGPD Art. 5",
                    ml_confidence=90,
                )
            mgr.finish_session(sid)
        path = generate_report(mgr, sessions[-1][0], output_dir=str(tmp_path / "out"))
    finally:
        mgr.dispose()
    assert path is not None
    df = pd.read_excel(path, sheet_name="Trends - Session comparison")
    return df.to_dict("records")[0]


def test_other_scope_is_not_an_improvement(tmp_path) -> None:
    row = _total_row(tmp_path, [("s1", "scope-a", 5), ("s2", "scope-b", 1)])
    assert "Improvement" not in row["Note"]
    # The placeholder "-" is stored as text by the formula sanitizer.
    assert row["Prev run 1 (count)"] == "'-"
    assert row["Change"] == "'-"


def test_same_scope_is_found_behind_other_scopes(tmp_path) -> None:
    others = [(f"o{i}", "scope-b", 1) for i in range(4)]
    row = _total_row(tmp_path, [("s1", "scope-a", 3), *others, ("s2", "scope-a", 2)])
    assert row["Prev run 1 (count)"] == 3
    assert "Improvement" in row["Note"]


def test_session_without_scope_hash_is_still_compared(tmp_path) -> None:
    row = _total_row(tmp_path, [("s1", None, 2), ("s2", "scope-a", 1)])
    assert row["Prev run 1 (count)"] == 2
