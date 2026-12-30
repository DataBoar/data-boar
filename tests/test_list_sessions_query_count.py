"""list_sessions must not run extra queries for each session."""

from __future__ import annotations

from sqlalchemy import event

from core.database import LocalDBManager


def _finding(db: LocalDBManager, sid: str) -> None:
    db.set_current_session_id(sid)
    db.save_finding(
        source_type="filesystem",
        target_name="fs",
        path="/d",
        file_name="a.txt",
        data_type="text",
        sensitivity_level="HIGH",
        pattern_detected="LGPD_CPF",
        norm_tag="LGPD",
        ml_confidence=90,
    )
    db.save_failure("fs", "archive_read_error", "x")


def _selects(db: LocalDBManager) -> tuple[int, list[dict]]:
    seen: list[str] = []

    def record(_conn, _cur, statement, *_rest):
        seen.append(statement)

    event.listen(db.engine, "before_cursor_execute", record)
    try:
        rows = db.list_sessions()
    finally:
        event.remove(db.engine, "before_cursor_execute", record)
    return len(seen), rows


def test_query_count_does_not_grow_with_sessions(tmp_path):
    db = LocalDBManager(str(tmp_path / "s.db"))
    try:
        db.create_session_record("s0")
        _finding(db, "s0")
        one, _ = _selects(db)
        for i in range(1, 20):
            db.create_session_record(f"s{i}")
        _finding(db, "s7")
        _finding(db, "s7")
        many, rows = _selects(db)
    finally:
        db.dispose()
    assert many == one
    by_id = {r["session_id"]: r for r in rows}
    assert len(by_id) == 20
    assert (by_id["s7"]["filesystem_findings"], by_id["s7"]["scan_failures"]) == (2, 2)
    assert (by_id["s0"]["filesystem_findings"], by_id["s0"]["scan_failures"]) == (1, 1)
    assert by_id["s3"]["filesystem_findings"] == by_id["s3"]["database_findings"] == 0
