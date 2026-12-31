"""Exchange Online: a certificate or key problem is a ``config_error`` of the target."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from connectors.git_utils import git_ancestor_problem
from tests.m365_fake_graph_app_only import make_credentials
from tests.test_exchange_online_connector import MB1, _mail_tenant
from tests.test_exchange_online_coverage_failures import _run, _target


def test_wrong_certificate_fingerprint_is_a_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = make_credentials(tmp_path / "creds")
    target = _target(creds)
    target["auth"]["credential"]["certificate_sha256"] = "0" * 64
    db = _run(_mail_tenant(monkeypatch, creds, mailboxes={MB1: []}), target)
    assert [(f[1], f[2]) for f in db.failures] == [
        (
            "config_error",
            "auth.credential.certificate_sha256 does not match certificate_path",
        )
    ]


needs_posix_permissions = pytest.mark.skipif(
    os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX permissions that apply to the current user",
)


@needs_posix_permissions
def test_unreadable_certificate_is_a_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = make_credentials(tmp_path / "creds")
    target = _target(creds)
    certificate = Path(target["auth"]["credential"]["certificate_path"])
    certificate.chmod(0)
    db = _run(_mail_tenant(monkeypatch, creds, mailboxes={MB1: []}), target)
    assert [(f[1], f[2]) for f in db.failures] == [
        ("config_error", "auth.credential.certificate_path could not be opened")
    ]


@needs_posix_permissions
@pytest.mark.parametrize("kind", ["directory", "file"])
def test_git_entry_that_cannot_be_read_refuses_the_key(
    tmp_path: Path, kind: str
) -> None:
    git = tmp_path / ".git"
    if kind == "directory":
        git.mkdir()
    else:
        git.write_text("gitdir: elsewhere", encoding="utf-8")
    git.chmod(0)
    try:
        problem = git_ancestor_problem(tmp_path / "keys" / "app.pem")
    finally:
        git.chmod(0o700)
    assert problem == "it is inside a git repository"
