"""Git containment for app-only private keys (T8.4 / #2262, Bandit B108).

Issue #2482: The git ancestor guard must only count REAL repositories.
An empty stray `.git` directory (e.g. `/tmp/.git`) must never refuse a key.
A real git repo is identified by `.git/HEAD` or a `.git` file containing `gitdir:`.
"""

from __future__ import annotations

import os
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


# -- shared helper tests for issue #2482 --


def test_git_ancestor_refuses_real_git_repo_with_HEAD(tmp_path: Path) -> None:
    """A `.git/HEAD` file indicates a real git repo and should refuse the key."""
    repo = tmp_path / "credential-store"
    repo.mkdir()
    git_dir = repo / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    key_parent = repo / "private"
    key_parent.mkdir(mode=stat.S_IRWXU)
    key_path = key_parent / "app-key.pem"
    key_path.write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    assert _git_ancestor_problem(key_path) == "it is inside a git repository"


def test_git_ancestor_refuses_git_dir_file_with_gitdir(tmp_path: Path) -> None:
    """A `.git` file containing `gitdir:` indicates a real git repo and should refuse."""
    repo = tmp_path / "credential-store"
    repo.mkdir()
    git_file = repo / ".git"
    git_file.write_text("gitdir: /some/real/repo/.git\n", encoding="utf-8")
    key_parent = repo / "private"
    key_parent.mkdir(mode=stat.S_IRWXU)
    key_path = key_parent / "app-key.pem"
    key_path.write_text(
        "placeholder, the guard never reads the file\n", encoding="utf-8"
    )
    assert _git_ancestor_problem(key_path) == "it is inside a git repository"


def test_git_ancestor_ignores_empty_git_dir_above_key(tmp_path: Path) -> None:
    """An empty `.git` directory (no HEAD file) should NOT refuse the key."""
    repo = tmp_path / "credential-store"
    git_dir = repo / "private"
    git_dir.mkdir(parents=True)
    (git_dir / ".git").mkdir()
    key_path = git_dir / "app-key.pem"
    key_path.write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    # Empty .git should be ignored, so no problem should be found
    assert _git_ancestor_problem(key_path) is None


# -- original tests (A8) restored with real-repo fixtures --


def test_git_ancestor_refuses_key_when_system_temp_dir_has_stray_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A8: a temp-directory exemption must never return, on any host.

    The stray ``.git`` is simulated by creating a REAL git repo (with HEAD) at
    the temp root. The rule must refuse keys under the temp directory.
    """
    import tempfile

    # Create a fake temp root under tmp_path
    fake_tmp = tmp_path / "fake_tmp"
    fake_tmp.mkdir()
    # Create a REAL git repo at the fake temp root
    (fake_tmp / ".git").mkdir()
    (fake_tmp / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    # Monkeypatch tempfile.gettempdir to return our fake temp dir
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_tmp))

    # Key is inside the fake temp dir
    probe = fake_tmp / f"databoar-a8-{uuid.uuid4().hex}" / "key.pem"
    probe.parent.mkdir(mode=stat.S_IRWXU, parents=True)
    probe.write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")

    assert _git_ancestor_problem(probe) == "it is inside a git repository"


@pytest.mark.skipif(os.name != "posix", reason="POSIX temp layout")
def test_git_ancestor_refuses_path_under_system_temp_when_only_tmp_has_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stray ``/tmp/.git`` on the host must refuse keys under ``/tmp`` (no special case)."""
    import tempfile

    # Create a fake temp root under tmp_path
    fake_tmp = tmp_path / "fake_tmp"
    fake_tmp.mkdir()
    # Create a REAL git repo at the fake temp root
    (fake_tmp / ".git").mkdir()
    (fake_tmp / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    # Monkeypatch tempfile.gettempdir to return our fake temp dir
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_tmp))

    # Key is inside the fake temp dir
    leaf = fake_tmp / f"databoar-git-guard-{uuid.uuid4().hex}"
    leaf.mkdir(mode=stat.S_IRWXU)
    key_path = leaf / "app-key.pem"
    key_path.write_text("x", encoding="utf-8")

    assert _git_ancestor_problem(key_path) == "it is inside a git repository"


def test_git_ancestor_refuses_private_key_under_nested_git_in_temp_dir(
    tmp_path: Path,
) -> None:
    """A REAL `.git` directory (with HEAD) under the temp tree must refuse the key.

    An empty `.git` would be ignored (see test_git_ancestor_ignores_empty_git_dir_above_key).
    This test verifies that a REAL git repo in a subfolder of temp dir is still caught.
    """
    repo = tmp_path / "credential-store"
    repo.mkdir()
    (repo / ".git").mkdir()
    # Create a real git repo with HEAD
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    key_parent = repo / "private"
    key_parent.mkdir(mode=stat.S_IRWXU)
    key_path = key_parent / "app-key.pem"
    key_path.write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    assert _git_ancestor_problem(key_path) == "it is inside a git repository"


def test_load_app_only_credential_refuses_key_inside_git_repository(
    tmp_path: Path,
) -> None:
    """End-to-end: load_app_only_credential fails before reading PEM when under a REAL `.git` ancestor."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    # Create a real git repo with HEAD
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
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
