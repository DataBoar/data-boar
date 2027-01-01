"""A SQL table with an unreadable column is scanned again by --resume."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text

import connectors.sql_connector as sql
from core.engine import AuditEngine

EMAIL = "pessoa.sintetica@example.com"


def _source(path: Path) -> str:
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        for name in ("t_ok", "t_partial"):
            conn.execute(text(f"CREATE TABLE {name} (good TEXT, bad TEXT)"))
            conn.execute(text(f"INSERT INTO {name} VALUES ('{EMAIL}', '{EMAIL}')"))
    engine.dispose()
    return str(path)


@pytest.mark.parametrize("workers", [1, 4])
def test_finished_session_rescans_only_the_table_with_an_unreadable_column(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: int
) -> None:
    files = tmp_path / "files"
    files.mkdir()
    (files / "a.txt").write_text(EMAIL, encoding="utf-8")
    config: dict[str, Any] = {
        "targets": [
            {
                "name": "db",
                "type": "database",
                "driver": "sqlite",
                "database": _source(tmp_path / "src.db"),
            },
            {"name": "files", "type": "filesystem", "path": str(files)},
        ],
        "file_scan": {"sample_limit": 5, "extensions": [".txt"]},
        "detection": {},
    }
    monkeypatch.setattr(sql.SQLConnector, "intra_target_workers", lambda _s: workers)
    real = sql.execute_column_sample_plan
    broken = [True]
    sampled: list[str] = []

    def execute(conn: Any, plan: Any) -> Any:
        statement = str(plan.query)
        sampled.append(statement)
        if broken[0] and "t_partial" in statement and "bad" in statement:
            raise RuntimeError("permission denied")
        return real(conn, plan)

    monkeypatch.setattr(sql, "execute_column_sample_plan", execute)
    eng = AuditEngine(config, db_path=str(tmp_path / "audit.db"))
    try:
        sid = eng.start_audit()
        db = eng.db_manager
        assert db.get_session_status(sid) == "completed_errors"
        found, in_files, _, failures = db.get_findings(sid)
        columns = sorted((f["table_name"], f["column_name"]) for f in found)
        assert columns == [("t_ok", "bad"), ("t_ok", "good"), ("t_partial", "good")]
        assert [f["reason"] for f in failures] == ["sampling_error"]

        broken[0] = False
        sampled.clear()
        ran: list[str] = []
        run_target = eng._run_target
        monkeypatch.setattr(
            eng, "_run_target", lambda t: (ran.append(t["name"]), run_target(t))
        )
        assert eng.start_audit(resume_session_id=sid) == sid
        assert ran == ["db"]
        assert sampled
        assert all("t_partial" in statement for statement in sampled)
        found, in_files_after, _, _ = db.get_findings(sid)
        assert sorted((f["table_name"], f["column_name"]) for f in found) == [
            ("t_ok", "bad"),
            ("t_ok", "good"),
            ("t_partial", "bad"),
            ("t_partial", "good"),
        ]
        assert len(in_files_after) == len(in_files) == 1
        assert db.get_session_status(sid) == "completed"

        # Nothing is pending any more: the next resume is a no-op again.
        ran.clear()
        eng.start_audit(resume_session_id=sid)
        assert ran == []
    finally:
        eng.db_manager.dispose()


def _unreadable_until_fixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **target: Any
) -> tuple[AuditEngine, list[bool], list[bool]]:
    """Engine whose ``t_partial.bad`` fails while broken[0]; stop[0] interrupts it."""
    files = tmp_path / "files"
    files.mkdir()
    (files / "a.txt").write_text(EMAIL, encoding="utf-8")
    config: dict[str, Any] = {
        "targets": [
            {
                **target,
                "type": "database",
                "driver": "sqlite",
                "database": _source(tmp_path / "src.db"),
            },
            {"name": "files", "type": "filesystem", "path": str(files)},
        ],
        "file_scan": {"sample_limit": 5, "extensions": [".txt"]},
        "detection": {},
    }
    monkeypatch.setattr(sql.SQLConnector, "intra_target_workers", lambda _s: 1)
    real = sql.execute_column_sample_plan
    broken, stop = [True], [False]

    def execute(conn: Any, plan: Any) -> Any:
        if "t_partial" in str(plan.query):
            if stop[0]:
                raise KeyboardInterrupt
            if broken[0] and "bad" in str(plan.query):
                raise RuntimeError("permission denied")
        return real(conn, plan)

    monkeypatch.setattr(sql, "execute_column_sample_plan", execute)
    return AuditEngine(config, db_path=str(tmp_path / "audit.db")), broken, stop


def test_interrupted_rescan_returns_only_to_the_unread_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise the next resume would run every target again."""
    eng, broken, stop = _unreadable_until_fixed(tmp_path, monkeypatch, name="db")
    try:
        sid = eng.start_audit()
        broken[0], stop[0] = False, True
        with pytest.raises(KeyboardInterrupt):
            eng.start_audit(resume_session_id=sid)
        assert eng.db_manager.get_session_status(sid) == "completed_errors"

        stop[0] = False
        ran: list[Any] = []
        run_target = eng._run_target
        monkeypatch.setattr(
            eng, "_run_target", lambda t: (ran.append(t["name"]), run_target(t))
        )
        eng.start_audit(resume_session_id=sid)
        assert ran == ["db"]
        found = eng.db_manager.get_findings(sid)[0]
        assert ("t_partial", "bad") in {
            (f["table_name"], f["column_name"]) for f in found
        }
    finally:
        eng.db_manager.dispose()


def test_target_without_a_name_is_rescanned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    eng, broken, _ = _unreadable_until_fixed(tmp_path, monkeypatch)
    try:
        sid = eng.start_audit()
        broken[0] = False
        eng.start_audit(resume_session_id=sid)
        assert eng.db_manager.list_targets_with_pending_sql_tables() == set()
    finally:
        eng.db_manager.dispose()


@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize("still_broken", [("bad",), ("good", "bad")])
def test_table_that_fails_again_keeps_its_findings_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    still_broken: tuple[str, ...],
    workers: int,
) -> None:
    """The earlier findings leave only when the table was read in full (#2719)."""
    eng, broken, _ = _unreadable_until_fixed(tmp_path, monkeypatch, name="db")
    monkeypatch.setattr(sql.SQLConnector, "intra_target_workers", lambda _s: workers)
    try:
        sid = eng.start_audit()
        first = sql.execute_column_sample_plan

        def execute(conn: Any, plan: Any) -> Any:
            statement = str(plan.query)
            if "t_partial" in statement and any(c in statement for c in still_broken):
                raise RuntimeError("connection lost")
            return first(conn, plan)

        monkeypatch.setattr(sql, "execute_column_sample_plan", execute)
        for _ in range(2):
            eng.start_audit(resume_session_id=sid)
            assert _partial_columns(eng, sid) == ["good"]
            assert eng.db_manager.get_session_status(sid) == "completed_errors"

        broken[0] = False
        monkeypatch.setattr(sql, "execute_column_sample_plan", first)
        eng.start_audit(resume_session_id=sid)
        assert _partial_columns(eng, sid) == ["bad", "good"]
        assert eng.db_manager.get_session_status(sid) == "completed"
    finally:
        eng.db_manager.dispose()


def test_interrupted_rescan_keeps_the_findings_of_the_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    eng, _, stop = _unreadable_until_fixed(tmp_path, monkeypatch, name="db")
    try:
        sid = eng.start_audit()
        stop[0] = True
        with pytest.raises(KeyboardInterrupt):
            eng.start_audit(resume_session_id=sid)
        assert _partial_columns(eng, sid) == ["good"]
    finally:
        eng.db_manager.dispose()


def _partial_columns(eng: AuditEngine, sid: str) -> list[str]:
    return sorted(
        f["column_name"]
        for f in eng.db_manager.get_findings(sid)[0]
        if f["table_name"] == "t_partial"
    )
