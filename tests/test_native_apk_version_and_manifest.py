"""PR #2652 (S5, S6): native packages must carry the signed manifest and apk-valid versions.

S6: apk rejects PEP 440 ``.postN`` (``apk version -c 1.8.1.post1-r1`` exits 1,
``1.8.1_p1-r1`` exits 0), so the apk package and its depends use ``_pN``.
S5: deb/rpm/apk are built from the checkout, so the workflow must fetch the signed
manifest from the release (fail closed) before the staging step, like publish-pypi.yml.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from core.native_nfpm import (
    CORE_PACKAGE,
    apk_version,
    build_core_nfpm_doc,
    build_subpackage_nfpm_doc,
)

REPO = Path(__file__).resolve().parents[1]
NATIVE_WORKFLOW = REPO / ".github" / "workflows" / "native-packages.yml"


def test_apk_version_maps_post_release_counter_to_apk_suffix() -> None:
    assert apk_version("1.8.1.post1") == "1.8.1_p1"
    assert apk_version("1.8.1.post12") == "1.8.1_p12"
    assert apk_version("1.8.1") == "1.8.1"


def test_core_and_subpackage_docs_take_version_from_environment() -> None:
    core = build_core_nfpm_doc(version="1.8.1.post1")
    assert core["version"] == "${NFPM_VERSION}"
    sub = build_subpackage_nfpm_doc(
        package_name="data-boar-mssql",
        extra_name="mssql",
        packages=[],
        modules=[],
        version="1.8.1.post1",
    )
    assert sub["version"] == "${NFPM_VERSION}"


def test_subpackage_apk_depends_on_apk_valid_core_version() -> None:
    sub = build_subpackage_nfpm_doc(
        package_name="data-boar-mssql",
        extra_name="mssql",
        packages=[],
        modules=[],
        version="1.8.1.post1",
    )
    assert sub["overrides"]["apk"]["depends"] == [f"{CORE_PACKAGE}=1.8.1_p1-r1"]
    assert sub["overrides"]["deb"]["depends"] == [f"{CORE_PACKAGE} (= 1.8.1.post1-1)"]


def test_native_build_fetches_signed_manifest_before_staging() -> None:
    """S5 (PR #2652): the manifest must be in the checkout before pip builds the wheel."""
    data = yaml.safe_load(NATIVE_WORKFLOW.read_text(encoding="utf-8"))
    steps = data["jobs"]["build-deb-rpm"]["steps"]
    names = [str(step.get("name", "")) for step in steps]
    fetch = next(i for i, n in enumerate(names) if "integrity manifest" in n.lower())
    populate = next(i for i, n in enumerate(names) if n.startswith("Populate staging"))
    assert fetch < populate, "signed manifest must be fetched before staging"
    assert "integrity_manifest.json" in steps[fetch]["run"]
    assert "exit 1" in steps[fetch]["run"], "missing release manifest must fail closed"


def test_native_packaging_sets_apk_valid_nfpm_version() -> None:
    """S6: the packaging loop hands nfpm an apk-valid version for the apk packager."""
    data = yaml.safe_load(NATIVE_WORKFLOW.read_text(encoding="utf-8"))
    steps = data["jobs"]["build-deb-rpm"]["steps"]
    package = next(
        s for s in steps if str(s.get("name", "")).startswith("Package deb rpm")
    )
    assert "NFPM_APK_VERSION" in package["run"]
    assert "NFPM_VERSION" in package["run"]
