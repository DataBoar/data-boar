"""``python -m data_boar`` package surface (native nfpm / embed channel — #1437)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_data_boar_module_version_exits_zero(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "data_boar", "--version"],
        check=False,
        capture_output=True,
        text=True,
        # Not the repo root: a run there writes to the real audit database.
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
    )
    assert proc.returncode == 0, proc.stderr
    out = (proc.stdout or "") + (proc.stderr or "")
    assert "1." in out or "data" in out.lower() or "boar" in out.lower()
