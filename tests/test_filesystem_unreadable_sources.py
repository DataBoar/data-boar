"""Unreadable folders and SQLite files, and spreadsheets with empty cells (#2570, #2644)."""

from __future__ import annotations

import os
import sqlite3
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from msoffcrypto.format.ooxml import OOXMLFile
from openpyxl import Workbook

import connectors.filesystem_connector as fs
from tests.m365_fake_graph import FakeDB, RegexScanner

CPF = "123.456.789-09"


class _ColumnScanner(RegexScanner):
    """Same detector for files and for SQLite columns."""

    def __init__(self) -> None:
        self.contents: list[str] = []

    def scan_file_content(self, content: str, file_path: Any) -> dict[str, Any] | None:
        self.contents.append(content)
        return super().scan_file_content(content, file_path)

    def scan_column(
        self, name: str, sample: str, connector_data_type: str | None = None
    ) -> dict[str, Any]:
        found = super().scan_file_content(sample, name)
        return found or {"sensitivity_level": "LOW", "pattern_detected": ""}


def _scan(
    root: Path, extensions: list[str], passwords: dict[str, str] | None = None
) -> tuple[FakeDB, _ColumnScanner]:
    db, scanner = FakeDB(), _ColumnScanner()
    fs.FilesystemConnector(
        {"name": "t", "path": str(root)},
        scanner,
        db,
        extensions=extensions,
        file_passwords=passwords,
    ).run()
    return db, scanner


@pytest.mark.parametrize("recursive", [True, False])
def test_unreadable_folder_is_recorded_and_the_rest_is_scanned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recursive: bool
) -> None:
    (tmp_path / "ok.txt").write_text(CPF, encoding="utf-8")
    locked = tmp_path / "locked"
    locked.mkdir()
    refused = locked if recursive else tmp_path
    real_scandir = os.scandir

    def scandir(path: Any) -> Any:
        if Path(path) == refused:
            raise PermissionError(13, "Permission denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(fs.os, "scandir", scandir)
    db = FakeDB()
    fs.FilesystemConnector(
        {"name": "t", "path": str(tmp_path), "recursive": recursive},
        RegexScanner(),
        db,
        extensions=[".txt"],
    ).run()
    assert db.reasons() == ["permission_denied"]
    assert str(refused) in db.failures[0][2]
    assert [f["file_name"] for f in db.findings] == (["ok.txt"] if recursive else [])


def test_folder_io_error_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def scandir(path: Any) -> Any:
        raise OSError(5, "Input/output error", str(path))

    monkeypatch.setattr(fs.os, "scandir", scandir)
    db, _ = _scan(tmp_path, [".txt"])
    assert db.reasons() == ["error"]


def test_unreadable_sqlite_is_recorded_and_the_rest_is_scanned(tmp_path: Path) -> None:
    (tmp_path / "bad.db").write_bytes(b"not a database, long enough to be read" * 40)
    with sqlite3.connect(tmp_path / "good.db") as conn:
        conn.execute("CREATE TABLE people (doc TEXT)")
        conn.execute("INSERT INTO people VALUES (?)", (CPF,))
    conn.close()
    db, _ = _scan(tmp_path, [".db"])
    assert db.reasons() == ["archive_read_error"]
    assert "bad.db" in db.failures[0][2]
    assert [f["file_name"] for f in db.findings] == ["good.db | people.doc"]


def test_unreadable_sqlite_table_is_one_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with sqlite3.connect(tmp_path / "part.db") as conn:
        conn.execute("CREATE TABLE broken (a TEXT, b TEXT)")
        conn.execute("CREATE TABLE people (doc TEXT)")
        conn.execute("INSERT INTO people VALUES (?)", (CPF,))
    conn.close()
    from connectors.sql_sampling import SamplingManager

    real = SamplingManager.build_column_sample

    def build(dialect: str, **kwargs: Any) -> Any:
        if kwargs["safe_table"] == "broken":
            raise RuntimeError(f"driver message with {CPF}")
        return real(dialect, **kwargs)

    monkeypatch.setattr(SamplingManager, "build_column_sample", build)
    db, _ = _scan(tmp_path, [".db"])
    assert db.reasons() == ["sampling_error"]
    assert "broken" in db.failures[0][2]
    assert CPF not in db.failures[0][2]
    assert [f["file_name"] for f in db.findings] == ["part.db | people.doc"]


def _workbook() -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["nome", None, "doc", 52998224725])
    sheet.append([None, "x", CPF])
    sheet.append(["ana", 12345678909, None])
    sheet.append([None, None, "fim", None])
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def _encrypted(password: str) -> bytes:
    out = BytesIO()
    OOXMLFile(BytesIO(_workbook())).encrypt(password, out)
    return out.getvalue()


@pytest.mark.parametrize("password", [None, "senha-sintetica"])
def test_spreadsheet_with_empty_cells_is_read(
    tmp_path: Path, password: str | None
) -> None:
    data = _workbook() if password is None else _encrypted(password)
    (tmp_path / "a.xlsx").write_bytes(data)
    db, scanner = _scan(tmp_path, [".xlsx"], {".xlsx": password} if password else None)
    assert db.failures == []
    assert [f["pattern_detected"] for f in db.findings] == ["LGPD_CPF"]
    assert scanner.contents == [f"nome doc 52998224725 x {CPF} ana 12345678909 fim"]


@pytest.mark.parametrize(
    ("password", "reason"),
    [(None, "encrypted_no_password"), ("errada", "wrong_password")],
)
def test_encrypted_workbook_records_exactly_one_failure(
    tmp_path: Path, password: str | None, reason: str
) -> None:
    (tmp_path / "a.xlsx").write_bytes(_encrypted("senha-sintetica"))
    db, _ = _scan(tmp_path, [".xlsx"], {".xlsx": password} if password else None)
    assert db.reasons() == [reason]
