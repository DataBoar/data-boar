"""#2449 / T1.11 — git-ignored signed integrity manifest must enter the release wheel when present."""

from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
WHEEL_ENTRY_SUFFIX = "core/licensing/integrity_manifest.json"
_DUMMY_MANIFEST = (
    b'{"release_label":"T1.11-packaging-test-dummy",'
    b'"files":{},"signature_b64":"ZHVtbXk="}'
)


def _manifest_in_wheel(wheel: Path) -> bool:
    with zipfile.ZipFile(wheel) as archive:
        return any(entry.endswith(WHEEL_ENTRY_SUFFIX) for entry in archive.namelist())


def _stage_tracked_tree(stage: Path, *, include_manifest: bool) -> None:
    """Populate a temporary project root from git; never write under the canonical clone."""
    stage.mkdir(parents=True, exist_ok=True)
    archive = subprocess.run(
        ["git", "-C", str(REPO), "archive", "HEAD"],
        capture_output=True,
        check=False,
    )
    if archive.returncode != 0:
        pytest.fail(
            "git archive HEAD failed:\n"
            f"stderr:\n{archive.stderr.decode(errors='replace')}"
        )
    extract = subprocess.run(
        ["tar", "-x", "-C", str(stage)],
        input=archive.stdout,
        check=False,
    )
    if extract.returncode != 0:
        pytest.fail("tar extract of git archive failed")
    shutil.copy2(REPO / "pyproject.toml", stage / "pyproject.toml")
    lock = REPO / "uv.lock"
    if lock.is_file():
        shutil.copy2(lock, stage / "uv.lock")
    if include_manifest:
        manifest = stage / "core" / "licensing" / "integrity_manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_bytes(_DUMMY_MANIFEST)


def _build_wheel(project_root: Path, out_dir: Path) -> Path:
    if shutil.which("uv") is None:
        pytest.skip("uv is required to build the wheel")
    out_dir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out_dir)],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            "uv build --wheel failed:\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    wheels = sorted(out_dir.glob("*.whl"))
    assert len(wheels) == 1, f"expected one wheel in {out_dir}, got {wheels!r}"
    return wheels[0]


def test_wheel_includes_integrity_manifest_when_file_exists_on_disk(
    tmp_path: Path,
) -> None:
    """Release wheel must ship the manifest when it exists at build time (git-ignored)."""
    stage = tmp_path / "src-with-manifest"
    _stage_tracked_tree(stage, include_manifest=True)
    wheel = _build_wheel(stage, tmp_path / "dist-with-manifest")
    assert _manifest_in_wheel(wheel), (
        f"{WHEEL_ENTRY_SUFFIX} missing from wheel; "
        "hatch must not drop git-ignored integrity_manifest.json"
    )


def test_wheel_builds_without_packaged_manifest_when_file_absent(
    tmp_path: Path,
) -> None:
    """Without on-disk manifest the build still succeeds and the wheel omits it (-alpha)."""
    stage = tmp_path / "src-without-manifest"
    _stage_tracked_tree(stage, include_manifest=False)
    wheel = _build_wheel(stage, tmp_path / "dist-without-manifest")
    assert not _manifest_in_wheel(wheel)
