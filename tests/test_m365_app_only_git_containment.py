"""Git containment for app-only private keys (T8.4 / #2262, Bandit B108)."""

from __future__ import annotations

import os
import shutil
import stat
import uuid
from pathlib import Path

import pytest

from connectors.m365_app_only_auth import (
    _git_ancestor_problem,
    load_app_only_credential,
)
from connectors.m365_app_only_auth import AppOnlyCredentialPaths
from tests.m365_fake_graph_app_only import make_credentials


def test_git_ancestor_refuses_private_key_under_nested_git_in_temp_dir(
    tmp_path: Path,
) -> None:
    """A ``.git`` directory under the temp tree must refuse the key (no ``/tmp`` exemption)."""
    repo = tmp_path / "credential-store"
    (repo / ".git").mkdir(parents=True)
    key_parent = repo / "private"
    key_parent.mkdir(mode=stat.S_IRWXU)
    key_path = key_parent / "app-key.pem"
    key_path.write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    assert _git_ancestor_problem(key_path) == "it is inside a git repository"


def test_load_app_only_credential_refuses_key_inside_git_repository(
    tmp_path: Path,
) -> None:
    """End-to-end: load_app_only_credential fails before reading PEM when under a ``.git`` ancestor."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    creds = make_credentials(repo / "m365-creds")
    paths = AppOnlyCredentialPaths(
        certificate_path=creds.certificate_path,
        private_key_path=creds.private_key_path,
        certificate_sha256=creds.certificate_sha256,
        assertion_lifetime_seconds=300,
        passphrase_env=None,
    )
    with pytest.raises(ValueError, match="inside a git repository"):
        load_app_only_credential(paths)


@pytest.mark.skipif(os.name != "posix", reason="POSIX temp layout")
def test_git_ancestor_refuses_path_under_system_temp_when_only_tmp_has_git() -> None:
    """Stray ``/tmp/.git`` on the host must refuse keys under ``/tmp`` (no special case)."""
    tmp_git = Path("/tmp") / ".git"
    if not tmp_git.exists():
        pytest.skip("host has no stray /tmp/.git")
    leaf = Path("/tmp") / f"databoar-git-guard-{uuid.uuid4().hex}"
    leaf.mkdir(mode=stat.S_IRWXU)
    key_path = leaf / "app-key.pem"
    key_path.write_text("x", encoding="utf-8")
    try:
        assert _git_ancestor_problem(key_path) == "it is inside a git repository"
    finally:
        shutil.rmtree(leaf, ignore_errors=True)
