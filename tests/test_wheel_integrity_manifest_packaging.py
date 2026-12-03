"""#2449 / T1.11 — git-ignored signed integrity manifest must enter the release wheel when present."""

from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO / "core" / "licensing" / "integrity_manifest.json"
WHEEL_ENTRY_SUFFIX = "core/licensing/integrity_manifest.json"
_DUMMY_MANIFEST = (
    b'{"release_label":"T1.11-packaging-test-dummy",'
    b'"files":{},"signature_b64":"ZHVtbXk="}'
)


def _manifest_in_wheel(wheel: Path) -> bool:
    with zipfile.ZipFile(wheel) as archive:
        return any(entry.endswith(WHEEL_ENTRY_SUFFIX) for entry in archive.namelist())


def _build_wheel(out_dir: Path) -> Path:
    if shutil.which("uv") is None:
        pytest.skip("uv is required to build the wheel")
    result = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out_dir)],
        cwd=REPO,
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
    created_dummy = False
    if not MANIFEST_PATH.is_file():
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST_PATH.write_bytes(_DUMMY_MANIFEST)
        created_dummy = True
    try:
        wheel = _build_wheel(tmp_path / "dist-with-manifest")
        assert _manifest_in_wheel(wheel), (
            f"{WHEEL_ENTRY_SUFFIX} missing from wheel; "
            "hatch must not drop git-ignored integrity_manifest.json"
        )
    finally:
        if created_dummy and MANIFEST_PATH.is_file():
            MANIFEST_PATH.unlink()


@pytest.mark.skipif(
    MANIFEST_PATH.is_file(),
    reason="operator manifest on disk; absence case needs a tree without the file",
)
def test_wheel_builds_without_packaged_manifest_when_file_absent(
    tmp_path: Path,
) -> None:
    """Without on-disk manifest the build still succeeds and the wheel omits it (-alpha)."""
    wheel = _build_wheel(tmp_path / "dist-without-manifest")
    assert not _manifest_in_wheel(wheel)
