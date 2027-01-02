"""Findings of the review of #2730: files without a reader, and undeclared proxies."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import api.routes as routes
import core.database as database
import core.forwarded_headers as forwarded
from core.engine import AuditEngine

_MISSING = "missing_optional_dependency"


# --- B2 and S1: a file without a reader is the only failure of the session ----


def _write(path: Path, text: str) -> None:
    pd.DataFrame([[text]]).to_excel(path, header=False, index=False)


def _reasons(engine: AuditEngine, sid: str) -> list[str]:
    return [f["reason"] for f in engine.db_manager.get_findings(sid)[3]]


def _cpf_files(engine: AuditEngine, sid: str) -> list[str]:
    rows = engine.db_manager.get_findings(sid)[1]
    return sorted(r["file_name"] for r in rows if "CPF" in r["pattern_detected"])


@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize(
    ("change", "installed", "read_again"),
    [
        ("content", True, True),
        ("content", False, True),
        ("deleted", False, True),
        (None, True, True),
        (None, False, False),
    ],
)
def test_resume_reads_a_file_that_had_no_reader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workers: int,
    change: str | None,
    installed: bool,
    read_again: bool,
) -> None:
    tree = tmp_path / "tree"
    tree.mkdir()
    sheet = tree / "sheet.xlsx"
    _write(sheet, "nothing here")
    (tree / "other.txt").write_text("CPF 529.982.247-25")
    opened: list[str] = []
    read_excel = pd.read_excel
    reader = {"installed": False}

    def _read_excel(source: Any, **kwargs: Any) -> Any:
        opened.append(Path(source).name)
        if not reader["installed"]:
            raise ImportError("no reader")
        return read_excel(source, **kwargs)

    monkeypatch.setattr(pd, "read_excel", _read_excel)
    monkeypatch.setattr(
        database, "_reader_installed", lambda _details: reader["installed"]
    )
    engine = AuditEngine(
        {
            "targets": [{"name": "tree", "type": "filesystem", "path": str(tree)}],
            "file_scan": {"extensions": [".xlsx", ".txt"]},
            "scan": {"max_workers": workers},
            "sqlite_path": str(tmp_path / "audit.db"),
            "report": {"output_dir": str(tmp_path)},
        }
    )
    try:
        sid = engine.start_audit()
        assert _reasons(engine, sid) == [_MISSING]
        assert _cpf_files(engine, sid) == ["other.txt"]

        if change == "content":
            _write(sheet, "CPF 529.982.247-25, " * 20)
        elif change == "deleted":
            sheet.unlink()
        reader["installed"] = installed
        opened.clear()
        engine.start_audit(resume_session_id=sid)

        assert opened == (["sheet.xlsx"] if read_again and change != "deleted" else [])
        solved = installed or change == "deleted"
        assert _reasons(engine, sid) == ([] if solved else [_MISSING])
        # The file that was read the first time is not read twice.
        found = ["sheet.xlsx"] if change == "content" and installed else []
        assert _cpf_files(engine, sid) == ["other.txt", *found]

        opened.clear()
        engine.start_audit(resume_session_id=sid)
        assert opened == []
    finally:
        engine.db_manager.dispose()


@pytest.mark.parametrize(
    ("details", "module"),
    [
        ("a.xlsb: no reader installed for .xlsb", "pyxlsb"),
        ("a.xls: no reader installed for .xls after decryption", "xlrd"),
        ("a.orc: no reader installed for .orc: No module named 'pyarrow.orc'", "pyarrow"),
    ],
)  # fmt: skip
def test_reader_is_looked_up_by_the_module_it_needs(
    monkeypatch: pytest.MonkeyPatch, details: str, module: str
) -> None:
    for present in (True, False):
        monkeypatch.setattr(
            database, "module_available", lambda name: present and name == module
        )
        assert database._reader_installed(details) is present
    assert database._reader_installed("a.bin: no reader installed for .bin") is False


# --- B3: forwarded headers from a proxy that was not declared -----------------


@pytest.fixture
def ask(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """Send one request and return the warnings about the proxy."""
    monkeypatch.setattr(forwarded, "_warned_peers", set())
    caplog.set_level(logging.WARNING)

    def _ask(
        headers: dict[str, str],
        *,
        peer: str = "203.0.113.9",
        trusted: list[str] | None = None,
        path: str = "/status",
    ) -> list[str]:
        caplog.clear()
        config = {"targets": [], "api": {"trusted_proxy_cidrs": trusted or []}}
        monkeypatch.setattr(routes, "_get_config", lambda: config)
        client = TestClient(routes.app, client=(peer, 1234))
        client.get(path, headers=headers, follow_redirects=False)
        return [
            r.getMessage()
            for r in caplog.records
            if "api.trusted_proxy_cidrs" in r.getMessage()
        ]

    return _ask


@pytest.mark.parametrize("name", ["X-Forwarded-For", "X-Forwarded-Proto"])
@pytest.mark.parametrize("trusted", [None, ["10.0.0.0/8"]])
def test_undeclared_proxy_gets_one_warning_without_header_values(
    ask: Any, name: str, trusted: list[str] | None
) -> None:
    value = "198.51.100.77" if name.endswith("For") else "https"
    warnings = ask({name: value}, trusted=trusted)
    assert len(warnings) == 1
    assert "203.0.113.9" in warnings[0] and name in warnings[0]
    assert value not in warnings[0]
    assert ask({name: value}, trusted=trusted) == []
    assert len(ask({name: value}, trusted=trusted, peer="203.0.113.10")) == 1


def test_no_warning_without_an_undeclared_proxy(ask: Any) -> None:
    client = {"X-Forwarded-For": "198.51.100.77"}
    assert ask({}) == []
    assert ask(client, trusted=["203.0.113.0/24"]) == []
    # uvicorn already applied the header of a proxy on this machine: the address the
    # app sees is the one of the user, and adding it to the key would be wrong.
    assert ask(client, peer="198.51.100.77") == []


def test_warnings_about_proxies_are_bounded(ask: Any) -> None:
    sent = sum(
        len(ask({"X-Forwarded-Proto": "https"}, peer=f"203.0.113.{i}"))
        for i in range(1, 41)
    )
    assert sent == forwarded._MAX_WARNED_PEERS < 40
