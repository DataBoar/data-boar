"""#2449 / T1.11 — git-ignored signed integrity manifest must enter the release wheel when present."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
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


def _build_all(project_root: Path, out_dir: Path) -> list[Path]:
    """Mirror publish-pypi.yml: plain `uv build` (sdist + wheel, wheel built from sdist)."""
    if shutil.which("uv") is None:
        pytest.skip("uv is required to build the dist")
    out_dir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["uv", "build", "--out-dir", str(out_dir)],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            f"uv build failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return sorted(out_dir.iterdir())


def _manifest_in_sdist(sdist: Path) -> bool:
    with tarfile.open(sdist) as archive:
        return any(name.endswith(WHEEL_ENTRY_SUFFIX) for name in archive.getnames())


def test_plain_uv_build_ships_manifest_in_sdist_and_wheel(tmp_path: Path) -> None:
    """B1 (PR #2652): the publish workflow runs plain `uv build`, which builds the
    wheel from the sdist. The manifest must survive in BOTH artifacts, otherwise the
    release ships unsigned even when the asset was attached and verified."""
    stage = tmp_path / "src-plain-build"
    _stage_tracked_tree(stage, include_manifest=True)
    artifacts = _build_all(stage, tmp_path / "dist-plain-build")
    sdists = [p for p in artifacts if p.name.endswith(".tar.gz")]
    wheels = [p for p in artifacts if p.name.endswith(".whl")]
    assert len(sdists) == 1, f"expected one sdist, got {artifacts!r}"
    assert len(wheels) == 1, f"expected one wheel, got {artifacts!r}"
    assert _manifest_in_sdist(sdists[0]), (
        f"{WHEEL_ENTRY_SUFFIX} missing from sdist; add it to "
        "[tool.hatch.build.targets.sdist] artifacts"
    )
    assert _manifest_in_wheel(wheels[0]), (
        f"{WHEEL_ENTRY_SUFFIX} missing from wheel built by plain uv build"
    )


def test_wheel_builds_without_packaged_manifest_when_file_absent(
    tmp_path: Path,
) -> None:
    """Without on-disk manifest the build still succeeds and the wheel omits it (-alpha)."""
    stage = tmp_path / "src-without-manifest"
    _stage_tracked_tree(stage, include_manifest=False)
    wheel = _build_wheel(stage, tmp_path / "dist-without-manifest")
    assert not _manifest_in_wheel(wheel)
