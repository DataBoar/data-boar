"""A file name that is not valid UTF-8 is stored escaped and never stops the target.

Synthetic data only.
"""

from __future__ import annotations

import os
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest

from core.database import LocalDBManager, storable_text
from tests.test_filesystem_file_resume import _MARK, _engine, _rows, _Scanner

_BAD = "caf\udce9.txt"  # os.fsdecode(b"caf\xe9.txt"); that call fails on Windows
_ESCAPED = "caf\\xe9.txt"

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="needs a file system that accepts any byte"
)


def _corpus(tmp_path: Path) -> Path:
    root = tmp_path / "corpus"
    root.mkdir()
    for name in ("a.txt", _BAD, "z.txt"):
        (root / name).write_text(f"{_MARK}\n", encoding="utf-8")
    return root


def _names(db: Path, sid: str) -> list[str]:
    findings, _ = _rows(db, sid)
    return sorted(row[2] for row in findings.elements())


@pytest.mark.parametrize("workers", [1, 4])
def test_every_file_of_the_batch_is_stored(tmp_path: Path, workers: int) -> None:
    root = _corpus(tmp_path)
    db = tmp_path / "a.db"
    sid = _engine(db, root, workers, _Scanner()).start_audit()
    assert _names(db, sid) == ["a.txt", _ESCAPED, "z.txt"]
    _, failures = _rows(db, sid)
    assert not failures


def test_failure_details_with_such_a_name_are_stored(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / os.fsdecode(b"caf\xe9.pdf")).write_bytes(b"%PDF-1.4 not a pdf")
    (root / "z.txt").write_text(f"{_MARK}\n", encoding="utf-8")
    db = tmp_path / "a.db"
    sid = _engine(db, root, 1, _Scanner()).start_audit()
    _, failures = _rows(db, sid)
    assert any("caf\\xe9.pdf" in row[2] for row in failures)
    assert _names(db, sid) == ["z.txt"]


@pytest.mark.parametrize(("change", "scanned"), [(False, 1), (True, 2)])
def test_resume_skips_it_when_unchanged_and_replaces_it_when_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: bool, scanned: int
) -> None:
    real_scandir = os.scandir

    def by_name(path="."):
        with real_scandir(path) as entries:
            return nullcontext(sorted(entries, key=lambda e: e.name))

    # The file system decides the order of the walk; the interrupt needs a known one.
    monkeypatch.setattr(os, "scandir", by_name)
    root = _corpus(tmp_path)
    db = tmp_path / "a.db"
    # a.txt and the odd name are checkpointed, z.txt is not.
    eng = _engine(db, root, 1, _Scanner(interrupt_at=3))
    with pytest.raises(KeyboardInterrupt):
        eng.start_audit()
    sid = eng.db_manager.current_session_id
    assert _names(db, sid) == ["a.txt", _ESCAPED]

    if change:
        (root / _BAD).write_text(f"{_MARK} changed\n", encoding="utf-8")
    scanner = _Scanner()
    _engine(db, root, 1, scanner).start_audit(resume_session_id=sid)
    assert scanner.calls == scanned
    assert _names(db, sid) == ["a.txt", _ESCAPED, "z.txt"]


def test_object_state_round_trips(tmp_path: Path) -> None:
    db = LocalDBManager(str(tmp_path / "a.db"))
    try:
        db.upsert_object_state("t", f"/x/{_BAD}", "s", 1, 2, None, "HIGH")
        state = db.get_object_state("t", f"/x/{_BAD}")
    finally:
        db.dispose()
    assert state is not None
    assert state["abs_path"] == f"/x/{_ESCAPED}"


@pytest.mark.parametrize("text", ["a.txt", "ação.txt", "日本.txt", "a\\xe9.txt", ""])
def test_valid_text_keeps_its_stored_form(text: str) -> None:
    """Checkpoint keys of existing sessions do not change."""
    assert storable_text(text) is text


def test_lone_surrogate_outside_the_file_name_range_is_escaped() -> None:
    assert storable_text("a\ud800b") == "a\\ud800b"
