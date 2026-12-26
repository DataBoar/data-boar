"""PR #2652 (B2): production PyPI never dispatches without a release tag.

The wrapper runs with an empty PATH so `gh` cannot be found: a refused call exits 2
before any dispatch, and an accepted call would exit 1 (no gh), so the test never
triggers a real workflow run.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "pypi-publish.sh"


def _run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # Resolve bash from the real PATH before the wrapper gets an empty one.
    # Windows runners have no /bin/bash; Git for Windows ships bash on PATH.
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not available on this platform")
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir(exist_ok=True)
    env = {"PATH": str(empty_bin), "HOME": str(tmp_path)}
    return subprocess.run(
        [bash, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


@pytest.mark.parametrize(
    "args",
    [
        ["-t", "pypi"],
        ["-t", "pypi", "-r", "main"],
        ["-t", "pypi", "-r", "1.8.1.post1"],
    ],
)
def test_production_pypi_refuses_non_tag_ref(tmp_path: Path, args: list[str]) -> None:
    result = _run(tmp_path, *args)
    assert result.returncode == 2, result.stderr
    assert "release tag" in result.stderr


def test_testpypi_still_accepts_default_ref_before_dispatch(tmp_path: Path) -> None:
    """TestPyPI keeps the default ref; with no gh on PATH it stops at the gh check (exit 1)."""
    result = _run(tmp_path, "-t", "testpypi")
    assert result.returncode == 1, result.stderr
    assert "gh not on PATH" in result.stderr


def test_production_pypi_accepts_tag_ref_before_dispatch(tmp_path: Path) -> None:
    result = _run(tmp_path, "-t", "pypi", "-r", "v1.8.1.post1")
    assert result.returncode == 1, result.stderr
    assert "gh not on PATH" in result.stderr
