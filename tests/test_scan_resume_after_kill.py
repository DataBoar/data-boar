"""A process killed during a partial ``--resume`` must not widen the next one (#2711)."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

import core.engine as engine_mod
from core.database import LocalDBManager
from core.engine import AuditEngine

NAMES = ("ok", "bad", "late")
FIELDS = ("f1", "f2", "f3")
REPO_ROOT = Path(__file__).resolve().parents[1]


def _run(
    db_path: Path, mode: str, resume: str | None = None
) -> tuple[str, list[str], LocalDBManager]:
    """Scan with a connector that has no checkpoints; return what it ran.

    ``first``: bad and late save their findings, then fail. ``kill``: the process
    dies in the middle of bad. ``down``: bad and late answer nothing. ``up``: all well.
    """
    ran: list[str] = []

    class Connector:
        def __init__(self, target: dict[str, Any], _scanner: Any, db: Any, **_: Any):
            self.name, self.db = target["name"], db

        def run(self) -> None:
            ran.append(self.name)
            if mode == "down":
                self.db.save_failure(self.name, "unreachable", "x")
                return
            for field in FIELDS:
                self.db.save_finding(
                    "application",
                    target_name=self.name,
                    path="/",
                    file_name=field,
                    pattern_detected="CPF",
                    sensitivity_level="HIGH",
                )
                if mode == "kill" and self.name == "bad" and field == "f2":
                    os._exit(9)
            if mode in ("first", "kill") and self.name != "ok":
                self.db.save_failure(self.name, "redis_error", "x")

    engine_mod.connector_for_target = lambda _t: (Connector, ["name"])  # type: ignore[assignment]
    config = {
        "targets": [{"name": n, "type": "fake"} for n in NAMES],
        "scan": {"max_workers": 1},
    }
    eng = AuditEngine(config, db_path=str(db_path))
    return eng.start_audit(resume_session_id=resume), ran, eng.db_manager


@pytest.fixture(autouse=True)
def _real_connectors_after(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        engine_mod, "connector_for_target", engine_mod.connector_for_target
    )


def _killed_resume(tmp_path: Path) -> tuple[Path, str]:
    db_path = tmp_path / "audit.db"
    sid, ran, db = _run(db_path, "first")
    db.dispose()
    assert ran == list(NAMES)
    code = (
        "from pathlib import Path; from tests.test_scan_resume_after_kill import _run; "
        f"_run(Path({str(db_path)!r}), 'kill', {sid!r})"
    )
    dead = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, check=False)
    assert dead.returncode == 9
    return db_path, sid


def _state(db: LocalDBManager, sid: str) -> tuple[dict[str, int], list[str]]:
    found = [f["target_name"] for f in db.get_findings(sid)[2]]
    reasons = sorted(f["reason"] for f in db.get_findings(sid)[3])
    return {name: found.count(name) for name in NAMES}, reasons


def test_resume_after_a_kill_runs_only_what_is_missing(tmp_path: Path) -> None:
    db_path, sid = _killed_resume(tmp_path)
    _, ran, db = _run(db_path, "up", sid)
    assert ran == ["bad", "late"]
    assert _state(db, sid) == ({"ok": 3, "bad": 3, "late": 3}, [])
    assert db.get_session_status(sid) == "completed"
    db.dispose()


def test_failed_resume_after_a_kill_keeps_each_finding_once(tmp_path: Path) -> None:
    db_path, sid = _killed_resume(tmp_path)
    for _ in range(2):
        _, ran, db = _run(db_path, "down", sid)
        assert ran == ["bad", "late"]
        assert _state(db, sid) == (
            {"ok": 3, "bad": 3, "late": 3},
            ["unreachable", "unreachable"],
        )
        assert db.get_session_status(sid) == "completed_errors"
        db.dispose()


def test_kill_after_the_last_target_still_ends_the_session(tmp_path: Path) -> None:
    db_path, sid = _killed_resume(tmp_path)
    with sqlite3.connect(db_path) as con:
        con.execute("DELETE FROM scan_failures")
    con.close()
    _, ran, db = _run(db_path, "up", sid)
    assert ran == []
    assert db.get_session_status(sid) == "completed"
    db.dispose()


def test_scan_killed_before_it_ended_still_runs_every_target(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    code = (
        "from pathlib import Path; from tests.test_scan_resume_after_kill import _run; "
        f"_run(Path({str(db_path)!r}), 'kill')"
    )
    subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, check=False)
    with sqlite3.connect(db_path) as con:
        (sid,) = con.execute("SELECT session_id FROM scan_sessions").fetchone()
    con.close()
    _, ran, db = _run(db_path, "up", sid)
    assert ran == list(NAMES)
    assert _state(db, sid) == ({"ok": 3, "bad": 3, "late": 3}, [])
    db.dispose()


def test_older_database_gets_the_retry_column(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    LocalDBManager(str(db_path)).dispose()
    with sqlite3.connect(db_path) as con:
        con.execute("ALTER TABLE scan_sessions DROP COLUMN retry_started_at")
    con.close()
    db = LocalDBManager(str(db_path))
    with db.engine.connect() as conn:
        cols = [r[1] for r in conn.execute(text("PRAGMA table_info(scan_sessions)"))]
    assert "retry_started_at" in cols
    db.dispose()
