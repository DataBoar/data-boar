"""The live PostgreSQL posture test stays out of default collection (T1.13, #2451).

It runs only at the version bump, via ``pytest -m pg_live`` with
``DATA_BOAR_TEST_PG_URL`` set (see docs/ops/DOCKER_IMAGE_RELEASE_ORDER.md).
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_FILE = "tests/test_postgres_posture_live.py"
LIVE_TESTS = {
    "test_dt1_6_l1_live_postgres_posture_catalog",
    "test_dt1_6_l1_storage_schema_without_usage_is_unavailable",
}


def _collect(*extra: str) -> tuple[int, set[str], str]:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            LIVE_FILE,
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *extra,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # addopts has -v, so --collect-only prints a tree: "<Function test_name>".
    ids = set(re.findall(r"<Function (\w+)>", proc.stdout))
    return proc.returncode, ids, proc.stdout + proc.stderr


def test_default_collection_excludes_pg_live_tests():
    code, ids, out = _collect()
    assert code in (0, 5), out  # 5 = nothing collected: all deselected
    assert not (ids & LIVE_TESTS), out


def test_pg_live_marker_selects_the_live_tests():
    code, ids, out = _collect("-m", "pg_live")
    assert code == 0, out
    assert ids == LIVE_TESTS, out
