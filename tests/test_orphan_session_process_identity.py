"""Orphan reaper: a recycled PID is not the owner of the session (#2372)."""

from __future__ import annotations

import os
import socket
import sqlite3
import sys

import pytest

from core.database import LocalDBManager, ScanSession, process_identity

OTHER_PID = os.getpid() + 1


@pytest.fixture
def fake_processes(monkeypatch):
    """Every PID is alive and has a known identity, on any platform."""
    monkeypatch.setattr("core.database.process_identity", lambda pid: f"id-{pid}")
    monkeypatch.setattr(
        LocalDBManager, "pid_is_alive", staticmethod(lambda pid: pid is not None)
    )


def _seed(path, *, pid: int, identity: str | None) -> None:
    db = LocalDBManager(path)
    try:
        with db._session_factory() as s:
            s.add(
                ScanSession(
                    session_id="sess",
                    status="running",
                    pid=pid,
                    owner_hostname=socket.gethostname(),
                    owner_process_identity=identity,
                )
            )
            s.commit()
    finally:
        db.dispose()


def _status_after_restart(path) -> str | None:
    db = LocalDBManager(path)
    try:
        return db.get_session_status("sess")
    finally:
        db.dispose()


def test_recycled_pid_with_other_identity_is_reaped(tmp_path, fake_processes):
    path = str(tmp_path / "a.db")
    _seed(path, pid=os.getpid(), identity="another-process")
    assert _status_after_restart(path) == "interrupted"


def test_row_from_before_the_upgrade_with_own_pid_is_reaped(tmp_path, fake_processes):
    path = str(tmp_path / "b.db")
    _seed(path, pid=os.getpid(), identity=None)
    assert _status_after_restart(path) == "interrupted"


def test_live_scan_of_this_process_is_kept(tmp_path, fake_processes):
    path = str(tmp_path / "c.db")
    db = LocalDBManager(path)
    try:
        db.create_session_record("sess")
        assert _status_after_restart(path) == "running"
    finally:
        db.dispose()


def test_live_scan_of_another_process_is_kept(tmp_path, fake_processes):
    path = str(tmp_path / "d.db")
    _seed(path, pid=OTHER_PID, identity=f"id-{OTHER_PID}")
    assert _status_after_restart(path) == "running"


def test_other_live_process_without_recorded_identity_is_kept(tmp_path, fake_processes):
    path = str(tmp_path / "e.db")
    _seed(path, pid=OTHER_PID, identity=None)
    assert _status_after_restart(path) == "running"


def test_without_identity_support_the_pid_check_still_protects(tmp_path, monkeypatch):
    """Platforms that cannot tell processes apart keep the previous behaviour."""
    monkeypatch.setattr("core.database.process_identity", lambda _pid: None)
    path = str(tmp_path / "f.db")
    _seed(path, pid=os.getpid(), identity=None)
    monkeypatch.setattr(LocalDBManager, "pid_is_alive", staticmethod(lambda _pid: True))
    assert _status_after_restart(path) == "running"


def test_process_identity_is_stable_and_none_when_unknown():
    mine = process_identity(os.getpid())
    assert mine == process_identity(os.getpid())
    assert (mine is not None) == sys.platform.startswith("linux")
    assert process_identity(2_147_483_647) is None
    assert process_identity(None) is None


def test_legacy_table_gets_the_identity_column(tmp_path):
    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE scan_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "session_id VARCHAR(64) NOT NULL UNIQUE, started_at DATETIME,"
        "finished_at DATETIME, status VARCHAR(20), pid INTEGER,"
        "owner_hostname VARCHAR(255))"
    )
    con.commit()
    con.close()
    LocalDBManager(str(path)).dispose()
    con = sqlite3.connect(path)
    cols = {row[1] for row in con.execute("PRAGMA table_info(scan_sessions)")}
    con.close()
    assert "owner_process_identity" in cols
