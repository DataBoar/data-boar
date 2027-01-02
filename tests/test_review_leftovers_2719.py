"""Suggestions left open by the reviews of #2719 and #2686."""

from __future__ import annotations

import asyncio
import io
import threading
import zipfile
from pathlib import Path
from typing import Any

import anyio.to_thread
import httpx
import pytest

import api.routes as routes
import connectors.sql_sampling as sampling
from connectors.sql_connector import SQLConnector
from core.database import LocalDBManager
from core.engine import AuditEngine
from core.validation import clean_error
from tests.test_sql_image_blob import _create_docs_db


@pytest.fixture
def db(tmp_path: Path):
    manager = LocalDBManager(str(tmp_path / "audit.db"))
    manager.set_current_session_id("s1")
    manager.create_session_record("s1")
    yield manager
    manager.dispose()


def _left(db: LocalDBManager, session_id: str = "s1") -> list[tuple[str, str]]:
    return sorted((f["reason"], f["details"]) for f in db.get_findings(session_id)[3])


# --- S2: what the reader returns after it refuses a decrypted package ---------


@pytest.mark.parametrize("kind", ["docx", "xlsx", "pptx"])
def test_refused_decrypted_office_file_is_not_offered_to_another_reader(
    tmp_path: Path, kind: str
) -> None:
    """``None`` means "not encrypted, try the plain reader"; a refusal is not that."""
    from connectors.filesystem_connector import _read_password_protected_office
    from tests.test_blockers_fix_round7 import (
        _PW,
        _members_for,
        _write_encrypted_office,
    )

    path = tmp_path / f"many.{kind}"
    _write_encrypted_office(path, _members_for(tmp_path, kind))
    failures: list[str] = []
    text = _read_password_protected_office(
        path, f".{kind}", _PW, 1000, lambda r, _d: failures.append(r), max_members=1
    )
    assert text == ""
    assert len(failures) == 1


def test_inner_odf_package_above_the_limit_is_a_decrypt_error(tmp_path: Path) -> None:
    from tests.test_archive_hardening_5_25 import _odf14_call
    from tests.test_blockers_fix_round7 import _PW_ODF, _encrypt_odf14

    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        package.writestr("content.xml", b" " * (65 * 1024 * 1024))
    path = tmp_path / "big.odt"
    path.write_bytes(_encrypt_odf14(inner.getvalue(), _PW_ODF))
    text, failures = _odf14_call(
        path,
        _PW_ODF,
        max_inner_size=200 * 1024 * 1024,
        max_total_uncompressed=400 * 1024 * 1024,
        max_expansion_ratio=100_000,
    )
    assert text == ""
    assert [reason for reason, _ in failures] == ["decrypt_error"]
    assert "inner package total size" in failures[0][1]


# --- S3: the worker cap belongs to one run ------------------------------------


def test_worker_cap_is_worked_out_again_for_each_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core import integrity_anchor

    engine = AuditEngine(
        {"targets": [], "scan": {"max_workers": 8}},
        db_path=str(tmp_path / "audit.db"),
    )
    monkeypatch.setattr(integrity_anchor, "OPEN_MODE_WORKER_CAP", 2)
    engine.prepare_run()
    assert engine._max_workers == 2
    monkeypatch.setattr(integrity_anchor, "OPEN_MODE_WORKER_CAP", 5)
    engine.prepare_run()
    assert engine._max_workers == 5


# --- S4: failures of single files, on a target with file checkpoints ----------


def _checkpoint(db: LocalDBManager, path: Path) -> None:
    st = path.stat()
    db.persist_file_batch(
        "tree", [([], (str(path), st.st_mtime_ns, st.st_size), False)]
    )


def _resume(db: LocalDBManager) -> dict[str, Any]:
    before = db.rows_before_resume("tree", with_findings=False)
    db.settle_resumed_target("tree", before, finished=True)
    return dict(db.list_file_checkpoints("tree"))


def test_sqlite_file_not_fully_sampled_is_read_again(
    db: LocalDBManager, tmp_path: Path
) -> None:
    path = tmp_path / "people.db"
    path.write_bytes(b"x")
    _checkpoint(db, path)
    detail = f"{tmp_path}/people.db: table t not fully sampled (OperationalError)"
    db.save_failure("tree", "sampling_error", detail)
    assert db.failed_target_names("s1") == {"tree"}
    done = _resume(db)
    assert done[str(path)][1] == -1  # never equal to a real size: read again
    assert _left(db) == []


@pytest.mark.parametrize("change", ["content", "deleted", None])
def test_file_without_a_reader_is_read_again_only_if_it_changed(
    db: LocalDBManager,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str | None,
) -> None:
    # Some environments do have the reader of this format.
    monkeypatch.setattr("core.database._reader_installed", lambda _details: False)
    path = tmp_path / "sheet.xlsb"
    path.write_bytes(b"x")
    _checkpoint(db, path)
    detail = "sheet.xlsb: no reader installed for .xlsb"
    db.save_failure("tree", "missing_optional_dependency", detail)
    if change == "content":
        path.write_bytes(b"longer")
    elif change == "deleted":
        path.unlink()
    done = _resume(db)
    if change is None:
        assert done[str(path)][1] == 1
        assert _left(db) == [("missing_optional_dependency", detail)]
    else:
        assert done[str(path)][1] == -1
        assert _left(db) == []


# --- S5: limits and failed image probes ---------------------------------------


def test_findings_beyond_a_limit_are_not_resolved(db: LocalDBManager) -> None:
    db.save_finding(
        "application", target_name="logs", path="/a", file_name="f",
        pattern_detected="CPF", sensitivity_level="HIGH",
    )  # fmt: skip
    db.set_current_session_id("s2")
    db.create_session_record("s2")
    db.save_failure("logs", "limit_reached", "5 pages")
    diff = db.diff_sessions("s1", "s2")["application"]
    assert diff["resolved"] == {}
    assert len(diff["unread"]) == 1
    # A limit is a choice, not an error: no failed session, nothing to resume.
    assert db.failed_target_names("s2") == set()


@pytest.mark.parametrize("workers", [1, 4])
def test_resume_probes_again_the_column_whose_image_check_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: int
) -> None:
    source = tmp_path / "docs.sqlite"
    _create_docs_db(source)
    config: dict[str, Any] = {
        "targets": [
            {
                "name": "docs",
                "type": "database",
                "driver": "sqlite",
                "database": str(source),
            }
        ],
        "detection": {"image_blob": {"enabled": True}},
    }
    monkeypatch.setattr(SQLConnector, "intra_target_workers", lambda _s: workers)
    real = sampling.SamplingManager.build_column_prefix_sample
    broken = [True]

    def build(*args: Any, **kwargs: Any) -> Any:
        if broken[0]:
            raise RuntimeError("boom")
        return real(*args, **kwargs)

    monkeypatch.setattr(
        sampling.SamplingManager, "build_column_prefix_sample", staticmethod(build)
    )
    engine = AuditEngine(config, db_path=str(tmp_path / "audit.db"))
    try:
        sid = engine.start_audit()
        manager = engine.db_manager
        assert {reason for reason, _ in _left(manager, sid)} == {"image_probe_error"}
        assert manager.get_session_status(sid) == "completed_errors"
        found = len(manager.get_findings(sid)[0])

        broken[0] = False
        engine.start_audit(resume_session_id=sid)
        assert _left(manager, sid) == []
        assert manager.get_session_status(sid) == "completed"
        assert len(manager.get_findings(sid)[0]) > found
    finally:
        engine.db_manager.dispose()


# --- S6: secrets list with something that is not text -------------------------


def test_clean_error_ignores_secrets_that_are_not_text() -> None:
    secrets: Any = [None, 7, "a-long-secret"]
    out = clean_error(RuntimeError("bad a-long-secret"), known_secrets=secrets)
    assert "a-long-secret" not in out


# --- S12: the same place read twice -------------------------------------------


def _finding(db: LocalDBManager, **extra: Any) -> None:
    fields = {
        "target_name": "crm", "path": "/a", "file_name": "cpf",
        "pattern_detected": "CPF", "sensitivity_level": "HIGH",
        "ml_confidence": 80, "data_type": "text",
    }  # fmt: skip
    db.save_finding("application", **{**fields, **extra})


def test_partial_reread_keeps_one_row_per_place_and_pattern(db: LocalDBManager) -> None:
    _finding(db)
    before = db.rows_before_resume("crm", with_findings=True)
    _finding(db, ml_confidence=81, data_type="string")
    _finding(db, file_name="other")
    _finding(db, sensitivity_level="MEDIUM")
    db.save_failure("crm", "redis_error", "x")
    db.settle_resumed_target("crm", before, finished=True)
    rows = db.get_findings("s1")[2]
    assert [
        (f["file_name"], f["sensitivity_level"], f["ml_confidence"]) for f in rows
    ] == [("cpf", "HIGH", 80), ("other", "HIGH", 80), ("cpf", "MEDIUM", 80)]


# --- #2686 S4: requests that wait for a report --------------------------------


def test_waiting_for_a_report_does_not_take_threads_from_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    active, peak = 0, 0

    class Engine:
        config: dict[str, Any] = {}

        def generate_final_reports(self, _sid: str, **_k: Any) -> None:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            release.wait(30)
            active -= 1

    monkeypatch.setattr(routes, "_get_engine", Engine)

    async def check() -> tuple[int, list[int]]:
        transport = httpx.ASGITransport(app=routes.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as http:
            waiting = [
                asyncio.ensure_future(http.get(f"/{kind}/abcdef123456"))
                for kind in ("reports", "heatmap", "reports", "heatmap")
            ]
            try:
                async with asyncio.timeout(20):
                    while not active:
                        await asyncio.sleep(0.01)
                await asyncio.sleep(0.3)  # time for the other three to queue
                taken = anyio.to_thread.current_default_thread_limiter().borrowed_tokens
            finally:
                release.set()
            return taken, [(await r).status_code for r in waiting]

    taken, statuses = asyncio.run(check())
    assert statuses == [404] * 4
    assert peak == 1
    assert taken == 0
