"""Shared black-box helpers for the 5.25 / 5.28 / 5.29 archive-hardening acceptance.

Every test in this package talks to the product only as an operator would: a
``config.yaml`` on disk and ``main.py`` run in a subprocess (one-shot scan, no
``--web``). The verdict is read back from the session's **SQLite** database — one of
the two surfaces the design text names ("leitura das falhas do relatório ou do SQLite
da sessão"). No ``connectors.*`` / ``core.*`` / ``report.*`` module is imported to
reach a verdict; building the SQL query below does not require any of that.

SQLite, not the Excel report, is the oracle here on purpose: a dev checkout has no
*packaged* signed integrity manifest matching its own module hashes, so every plain
``main.py`` subprocess run reports ``trust_state=untrusted`` and the report **export**
withholds the "Filesystem findings" sheet content (unrelated to archive hardening).
The underlying ``filesystem_findings`` / ``scan_failures`` rows are written to SQLite
regardless of that export-time redaction.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
MAIN_PY = REPO / "main.py"


def run_scan(tmp_path: Path, data_dir: Path, extra_yaml: str = "") -> Path:
    """Run one one-shot CLI scan over ``data_dir``; return the session's SQLite path.

    ``extra_yaml`` is appended under the top-level ``file_scan:`` block (already
    indented two spaces by the caller).
    """
    db_path = tmp_path / "audit.db"
    out_dir = tmp_path / "reports"
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "targets:\n"
        '  - name: "pasta"\n'
        "    type: filesystem\n"
        f"    path: {data_dir.as_posix()}\n"
        "    recursive: true\n"
        "file_scan:\n"
        f"{extra_yaml}"
        "report:\n"
        f"  output_dir: {out_dir.as_posix()}\n"
        f"sqlite_path: {db_path.as_posix()}\n"
        "scan:\n"
        "  max_workers: 1\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, str(MAIN_PY), "--config", str(cfg)],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    reports = (
        sorted(out_dir.glob("Relatorio_Auditoria_*.xlsx")) if out_dir.is_dir() else []
    )
    if proc.returncode != 0 or not db_path.is_file() or not reports:
        pytest.fail(
            f"scan did not complete cleanly (exit {proc.returncode}, "
            f"db={db_path.is_file()}, report={bool(reports)})\n"
            f"stdout: {proc.stdout[-2000:]}\nstderr: {proc.stderr[-2000:]}"
        )
    return db_path


def scan_failures(db_path: Path) -> list[dict]:
    con = sqlite3.connect(str(db_path))
    try:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT target_name, reason, details FROM scan_failures"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def filesystem_findings(db_path: Path) -> list[dict]:
    con = sqlite3.connect(str(db_path))
    try:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT path, file_name, pattern_detected FROM filesystem_findings"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()
