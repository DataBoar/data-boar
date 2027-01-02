"""One scan lifecycle for CLI and API: caps, status, session ownership and run slot."""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml
from fastapi.testclient import TestClient

import api.routes as routes
from core.database import LocalDBManager
from core.engine import AuditEngine
from core.findings_common import compute_session_delta
from core.integrity_anchor import OPEN_MODE_WORKER_CAP


@pytest.fixture
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    config: dict[str, Any] = {
        "targets": [
            {"name": "gone", "type": "filesystem", "path": str(tmp_path / "missing")}
        ],
        "report": {"output_dir": str(tmp_path)},
        "sqlite_path": str(tmp_path / "audit.db"),
        "scan": {"max_workers": 8},
        "api": {"port": 8088},
        "rate_limit": {"enabled": False},
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setattr(routes, "_config_path", str(path))
    monkeypatch.setattr(routes, "_config", None)
    monkeypatch.setattr(routes, "_audit_engine", None)
    monkeypatch.setattr(routes, "_audit_engine_stale", False)
    return config


def _session(engine: AuditEngine, session_id: str) -> dict[str, Any]:
    rows = engine.db_manager.list_sessions()
    return next(s for s in rows if s["session_id"] == session_id)


def test_api_scan_has_the_caps_hash_and_status_of_a_cli_scan(cfg) -> None:
    cli = AuditEngine(routes._get_config())
    cli_row = _session(cli, cli.start_audit())

    resp = TestClient(routes.app).post("/scan", json={})
    assert resp.status_code == 200, resp.text
    engine = routes._get_engine()
    api_row = _session(engine, resp.json()["session_id"])

    assert engine._max_workers == cli._max_workers == OPEN_MODE_WORKER_CAP
    assert api_row["config_scope_hash"] == cli_row["config_scope_hash"]
    assert api_row["config_scope_hash"]
    assert api_row["status"] == cli_row["status"] == "completed_errors"
    assert engine.is_running is False


def test_clean_scan_still_ends_as_completed(cfg, tmp_path: Path) -> None:
    (tmp_path / "missing").mkdir()
    engine = AuditEngine(routes._get_config())
    assert _session(engine, engine.start_audit())["status"] == "completed"


def test_file_level_missing_reader_does_not_fail_a_local_tree(tmp_path: Path) -> None:
    db = LocalDBManager(str(tmp_path / "a.db"))
    db.set_current_session_id("s1")
    for name, kind in (("tree", "filesystem"), ("mongo", "mongodb")):
        db.record_target_origin(name, kind)
        db.save_failure(name, "missing_optional_dependency", "x")
    db.save_failure("tree", "encrypted_no_password", "x")
    assert db.failed_target_names("s1") == {"mongo"}


def test_findings_of_a_failed_target_are_not_resolved(tmp_path: Path) -> None:
    db = LocalDBManager(str(tmp_path / "a.db"))
    for sid in ("s1", "s2"):
        db.set_current_session_id(sid)
        db.create_session_record(sid)
        if sid == "s1":
            for target in ("down", "read"):
                db.save_finding(
                    "filesystem",
                    target_name=target,
                    path="/p",
                    file_name="f",
                    pattern_detected="CPF",
                    sensitivity_level="HIGH",
                )
        else:
            db.save_failure("down", "unreachable", "x")
        db.finish_session(sid)
    assert compute_session_delta(db, "s2").resolved_count == 1


def test_sink_export_does_not_redirect_a_running_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import core.findings_sink as sink

    def fail(*_a: Any, **_k: Any) -> str:
        raise sink.FindingsSinkError("down")

    monkeypatch.setattr(sink, "push_session_to_sink", fail)
    db = LocalDBManager(str(tmp_path / "a.db"))
    db.set_current_session_id("running")
    sink.maybe_push_findings_sink(
        {"findings_sink": {"enabled": True, "type": "sqlite"}}, db, "old"
    )
    assert db.current_session_id == "running"
    assert [f["reason"] for f in db.get_findings("old")[3]] == ["sink_error"]
    assert db.get_findings("running")[3] == []


def test_config_save_keeps_the_slot_until_the_scan_ends(cfg) -> None:
    engine = routes._get_engine()
    assert engine.try_claim_running()
    cfg["scan"]["max_workers"] = 1
    routes._save_config_yaml(yaml.safe_dump(cfg))

    assert routes._get_config()["scan"]["max_workers"] == 1
    assert routes._get_engine() is engine
    resp = TestClient(routes.app).post("/scan", json={})
    assert resp.status_code == 409

    engine.clear_running()
    fresh = routes._get_engine()
    assert fresh is not engine
    assert fresh._max_workers == 1


def test_report_is_generated_outside_the_event_loop(cfg, monkeypatch) -> None:
    seen: list[bool] = []

    def fake_report(_sid: str, **_k: Any) -> None:
        try:
            asyncio.get_running_loop()
            seen.append(True)
        except RuntimeError:
            seen.append(False)

    monkeypatch.setattr(routes._get_engine(), "generate_final_reports", fake_report)
    client = TestClient(routes.app)
    for path in ("/reports/abcdef123456", "/heatmap/abcdef123456"):
        assert client.get(path).status_code == 404
    assert seen == [False, False]


def test_reports_are_generated_one_at_a_time() -> None:
    active, peak = 0, 0
    guard = threading.Lock()

    class Engine:
        def generate_final_reports(self, _sid: str) -> None:
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(peak, active)
            threading.Event().wait(0.02)
            with guard:
                active -= 1

    async def three() -> None:
        calls = (
            routes._in_report_thread(Engine().generate_final_reports, sid)
            for sid in ("a", "b", "c")
        )
        await asyncio.gather(*calls)

    asyncio.run(three())
    assert peak == 1


def test_web_mode_runs_one_process_when_more_workers_are_set(
    cfg, monkeypatch, capsys
) -> None:
    import sys

    import uvicorn

    import main

    cfg["api"]["workers"] = 2
    Path(routes._config_path).write_text(yaml.safe_dump(cfg), encoding="utf-8")
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda _app, **kw: calls.append(kw))
    monkeypatch.delenv("CONFIG_PATH", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        ["main.py", "--config", routes._config_path, "--web", "--allow-insecure-http"],
    )
    # main() publishes the transport posture in the environment: restore it after.
    with patch.dict(os.environ):
        main.main()
    assert calls[0]["workers"] == 1
    assert "api.workers > 1 is not supported" in capsys.readouterr().err


def test_all_target_failure_reasons_leave_a_target_unread(tmp_path: Path) -> None:
    db = LocalDBManager(str(tmp_path / "a.db"))
    db.set_current_session_id("s1")
    for reason in (
        "permission_denied",
        "auth_required",
        "sampling_error",
        "redis_error",
        "download_failed",
        "extract_failed",
        "size_mismatch",
    ):
        db.save_failure("tgt", reason, "x")
    assert db.failed_target_names("s1") == {"tgt"}


def test_resume_recovers_completed_errors_to_completed(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    db = tmp_path / "audit.db"
    cfg = {
        "targets": [{"name": "gone", "type": "filesystem", "path": str(root)}],
        "file_scan": {"extensions": [".txt"]},
        "scan": {"max_workers": 1},
        "sqlite_path": str(db),
    }
    eng = AuditEngine(cfg, db_path=str(db))
    sid = eng.start_audit()
    assert _session(eng, sid)["status"] == "completed_errors"

    root.mkdir()
    (root / "a.txt").write_text("clean row\n", encoding="utf-8")
    eng2 = AuditEngine(cfg, db_path=str(db))
    assert eng2.start_audit(resume_session_id=sid) == sid
    assert _session(eng2, sid)["status"] == "completed"


def test_resume_does_not_duplicate_checkpointless_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import core.engine as engine_mod

    class CheckpointlessConnector:
        def __init__(self, target, scanner, db_manager, **kwargs):
            self._target = target
            self._db = db_manager

        def run(self) -> None:
            self._db.save_finding(
                "application",
                target_name=self._target.get("name"),
                path="/api",
                file_name="field",
                pattern_detected="CPF",
                sensitivity_level="HIGH",
            )

    real_resolve = engine_mod.connector_for_target

    def fake_resolve(target):
        if target.get("type") == "checkpointless":
            return CheckpointlessConnector, ["name", "type"]
        return real_resolve(target)

    monkeypatch.setattr(engine_mod, "connector_for_target", fake_resolve, raising=True)

    root = tmp_path / "corpus"
    db = tmp_path / "audit.db"
    cfg = {
        "targets": [
            {"name": "down", "type": "filesystem", "path": str(root)},
            {"name": "cp", "type": "checkpointless"},
        ],
        "file_scan": {"extensions": [".txt"]},
        "scan": {"max_workers": 1},
        "sqlite_path": str(db),
    }
    eng = AuditEngine(cfg, db_path=str(db))
    sid = eng.start_audit()
    assert _session(eng, sid)["status"] == "completed_errors"
    cp = [f for f in eng.db_manager.get_findings(sid)[2] if f["target_name"] == "cp"]
    assert len(cp) == 1

    root.mkdir()
    (root / "a.txt").write_text("clean row\n", encoding="utf-8")
    eng2 = AuditEngine(cfg, db_path=str(db))
    assert eng2.start_audit(resume_session_id=sid) == sid
    assert _session(eng2, sid)["status"] == "completed"
    cp = [f for f in eng2.db_manager.get_findings(sid)[2] if f["target_name"] == "cp"]
    assert len(cp) == 1


def test_checkpointed_resume_keeps_failures_of_items_it_will_skip(
    tmp_path: Path,
) -> None:
    """#2685: the re-scan skips these items, so their failures would not come back."""
    db = LocalDBManager(str(tmp_path / "r.db"))
    db.set_current_session_id("s1")
    db.create_session_record("s1")
    db.persist_file_batch("files", [([], ("/data/read.txt", 1, 1), False)])
    db.save_failure("files", "unreachable", "x")
    db.save_failure("files", "permission_denied", "an item with no checkpoint")
    db.mark_sql_table_completed("sql", "main", "people")
    db.save_failure("sql", "unreachable", "x")
    db.save_failure("sql", "sampling_error", "main.people.cpf dialect=x: E")
    db.save_failure("sql", "sampling_error", "main.orders.cpf dialect=x: E")

    for name in ("files", "sql"):
        before = db.rows_before_resume(name, with_findings=False)
        db.settle_resumed_target(name, before, finished=True)

    left = sorted((f["target_name"], f["details"]) for f in db.get_findings("s1")[3])
    assert left == [
        ("files", "an item with no checkpoint"),
        ("sql", "main.people.cpf dialect=x: E"),
    ]


def _local_tree_config(tmp_path: Path, root: Path) -> dict[str, Any]:
    return {
        "targets": [{"name": "tree", "type": "filesystem", "path": str(root)}],
        "file_scan": {"extensions": [".txt"]},
        "scan": {"max_workers": 1},
        "sqlite_path": str(tmp_path / "audit.db"),
    }


def test_resume_reads_a_denied_file_after_its_permission_is_fixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chmod changes neither mtime nor size, which is what the checkpoint holds."""
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "open.txt").write_text("person@example.com\n", encoding="utf-8")
    denied = root / "denied.txt"
    denied.write_text("other@example.com\n", encoding="utf-8")
    real_access = os.access
    locked = [True]
    monkeypatch.setattr(
        os,
        "access",
        lambda p, mode, **kw: (
            not (locked[0] and Path(p).name == "denied.txt")
            and real_access(p, mode, **kw)
        ),
    )
    cfg = _local_tree_config(tmp_path, root)
    eng = AuditEngine(cfg, db_path=cfg["sqlite_path"])
    sid = eng.start_audit()
    assert _session(eng, sid)["status"] == "completed_errors"

    # Still denied: the failure is recorded again, once.
    eng.start_audit(resume_session_id=sid)
    assert _session(eng, sid)["status"] == "completed_errors"
    _, _, _, failures = eng.db_manager.get_findings(sid)
    assert [f["reason"] for f in failures] == ["permission_denied"]

    locked[0] = False
    eng.start_audit(resume_session_id=sid)
    assert _session(eng, sid)["status"] == "completed"
    _, found, _, failures = eng.db_manager.get_findings(sid)
    assert sorted(f["file_name"] for f in found) == ["denied.txt", "open.txt"]
    assert failures == []


def _fake_connector(monkeypatch: pytest.MonkeyPatch, behaviour: Any) -> list[str]:
    """Register a connector without checkpoints; return the paths it has run."""
    import core.engine as engine_mod

    ran: list[str] = []

    class Connector:
        def __init__(self, target, scanner, db_manager, **kwargs):
            self._target, self._db = target, db_manager

        def run(self) -> None:
            ran.append(self._target["path"])
            behaviour(self._target, self._db)

    real = engine_mod.connector_for_target
    monkeypatch.setattr(
        engine_mod,
        "connector_for_target",
        lambda t: (Connector, ["name"]) if t.get("type") == "fake" else real(t),
    )
    return ran


def _save(target: dict[str, Any], db: Any) -> None:
    db.save_finding(
        "application",
        target_name=target["name"],
        path=target["path"],
        file_name="field",
        pattern_detected="CPF",
        sensitivity_level="HIGH",
    )


def test_targets_with_the_same_name_keep_all_their_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    down = [True]

    def behaviour(target, db) -> None:
        _save(target, db)
        if down[0] and target["path"] == "/b":
            db.save_failure(target["name"], "unreachable", "x")

    _fake_connector(monkeypatch, behaviour)
    cfg = _local_tree_config(tmp_path, tmp_path)
    cfg["targets"] = [{"name": "api", "type": "fake", "path": p} for p in ("/a", "/b")]
    eng = AuditEngine(cfg, db_path=cfg["sqlite_path"])
    sid = eng.start_audit()
    assert len(eng.db_manager.get_findings(sid)[2]) == 2

    down[0] = False
    eng.start_audit(resume_session_id=sid)
    assert len(eng.db_manager.get_findings(sid)[2]) == 2
    assert _session(eng, sid)["status"] == "completed"


def test_interrupted_retry_returns_only_to_the_unread_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mode = ["down"]

    def behaviour(target, db) -> None:
        if target["path"] != "/ok":
            if mode[0] == "down":
                db.save_failure(target["name"], "unreachable", "x")
                return
            if mode[0] == "stop" and target["path"] == "/b":
                raise KeyboardInterrupt
        _save(target, db)

    ran = _fake_connector(monkeypatch, behaviour)
    cfg = _local_tree_config(tmp_path, tmp_path)
    cfg["targets"] = [
        {"name": p, "type": "fake", "path": p} for p in ("/ok", "/a", "/b", "/c")
    ]
    eng = AuditEngine(cfg, db_path=cfg["sqlite_path"])
    sid = eng.start_audit()

    mode[0] = "stop"
    ran.clear()
    with pytest.raises(KeyboardInterrupt):
        eng.start_audit(resume_session_id=sid)
    assert ran == ["/a", "/b"]
    assert _session(eng, sid)["status"] == "completed_errors"
    assert eng.db_manager.failed_target_names(sid) == {"/b", "/c"}

    mode[0] = "up"
    ran.clear()
    eng.start_audit(resume_session_id=sid)
    assert ran == ["/b", "/c"]
    assert _session(eng, sid)["status"] == "completed"
    found = eng.db_manager.get_findings(sid)[2]
    assert sorted(f["target_name"] for f in found) == ["/a", "/b", "/c", "/ok"]


def _resumed_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    first: str,
    second: str,
    workers: int = 1,
) -> tuple[AuditEngine, str, dict[str, int]]:
    """Scan /a, /b and /c, resume, and count the findings each one still has.

    ``first``: ``partial`` (every target saves 3 findings, then fails) or ``stop``
    (Ctrl+C after the 3 findings of /a). ``second``: what the resume meets.
    """
    step = [first]

    def behaviour(target, db) -> None:
        path, now = target["path"], step[0]
        if now == "down":
            db.save_failure(target["name"], "unreachable", "x")
            return
        if now == "stop_early" and path == "/a":
            raise KeyboardInterrupt
        for field in ("f1", "f2", "f3"):
            db.save_finding(
                "application",
                target_name=target["name"],
                path=path,
                file_name=field,
                pattern_detected="CPF",
                sensitivity_level="HIGH",
            )
            if now == "stop_midway" and path == "/a" and field == "f2":
                raise KeyboardInterrupt
        if now == "partial":
            db.save_failure(target["name"], "redis_error", "x")
        if now == "stop" and path == "/a":
            raise KeyboardInterrupt

    _fake_connector(monkeypatch, behaviour)
    cfg = _local_tree_config(tmp_path, tmp_path)
    cfg["targets"] = [
        {"name": p, "type": "fake", "path": p} for p in ("/a", "/b", "/c")
    ]
    cfg["scan"]["max_workers"] = workers
    eng = AuditEngine(cfg, db_path=cfg["sqlite_path"])
    if first == "stop":
        with pytest.raises(KeyboardInterrupt):
            eng.start_audit()
        sid = eng.db_manager.current_session_id
    else:
        sid = eng.start_audit()

    step[0] = second
    if second.startswith("stop"):
        with pytest.raises(KeyboardInterrupt):
            eng.start_audit(resume_session_id=sid)
    else:
        eng.start_audit(resume_session_id=sid)
    counts = {"/a": 0, "/b": 0, "/c": 0}
    for finding in eng.db_manager.get_findings(sid)[2]:
        counts[finding["target_name"]] += 1
    return eng, sid, counts


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("second", ["down", "partial", "up"])
def test_resume_never_loses_or_repeats_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second: str, workers: int
) -> None:
    """Old findings leave only when the target was read again (#2719)."""
    eng, sid, counts = _resumed_counts(
        tmp_path, monkeypatch, first="partial", second=second, workers=workers
    )
    assert counts == {"/a": 3, "/b": 3, "/c": 3}
    failures = [f["reason"] for f in eng.db_manager.get_findings(sid)[3]]
    expected = {"down": "unreachable", "partial": "redis_error"}
    assert failures == ([expected[second]] * 3 if second in expected else [])
    status = _session(eng, sid)["status"]
    assert status == ("completed" if second == "up" else "completed_errors")


@pytest.mark.parametrize("second", ["stop_early", "stop_midway"])
def test_interrupted_resume_keeps_the_findings_of_every_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second: str
) -> None:
    """/a was being read, /b and /c had not started."""
    eng, sid, counts = _resumed_counts(
        tmp_path, monkeypatch, first="partial", second=second
    )
    assert counts == {"/a": 3, "/b": 3, "/c": 3}
    assert _session(eng, sid)["status"] == "completed_errors"
    assert eng.db_manager.failed_target_names(sid) == {"/a", "/b", "/c"}


@pytest.mark.parametrize(
    ("second", "expected"),
    [("down", 3), ("stop_early", 3), ("stop_midway", 3), ("up", 9)],
)
def test_resume_of_an_interrupted_session_keeps_its_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second: str, expected: int
) -> None:
    _, _, counts = _resumed_counts(tmp_path, monkeypatch, first="stop", second=second)
    assert sum(counts.values()) == expected
    assert counts["/a"] == 3


def test_resume_that_finds_less_does_not_touch_the_next_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SQLite reuses the ids of deleted rows: rows are told apart by id, not by order."""
    clean = [False]

    def behaviour(target, db) -> None:
        if clean[0] and target["path"] == "/b":
            return
        _save(target, db)
        if not clean[0]:
            db.save_failure(target["name"], "redis_error", "x")

    _fake_connector(monkeypatch, behaviour)
    cfg = _local_tree_config(tmp_path, tmp_path)
    cfg["targets"] = [{"name": p, "type": "fake", "path": p} for p in ("/a", "/b")]
    eng = AuditEngine(cfg, db_path=cfg["sqlite_path"])
    sid = eng.start_audit()
    cfg["targets"].reverse()
    clean[0] = True
    eng.start_audit(resume_session_id=sid)
    found = eng.db_manager.get_findings(sid)[2]
    assert [f["target_name"] for f in found] == ["/a"]
