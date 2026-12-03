"""Windows-DACL containment for app-only private-key directory (T8.4 / PR #2453).

Simulates the Windows branch of ``_private_dir_problem`` on POSIX by patching
the module's platform guard and the SID snapshot helper. The real
``classify_windows_acl_sids`` runs unchanged, proving the containment logic.

The simulated-Windows tests run on every OS (no assertion changes). The POSIX
tests that assert mode bits, ``os.getuid`` or symlink creation carry a
``skipif(os.name != "posix")`` with the missing OS capability named in the
reason: Windows has no POSIX permission bits, no ``os.getuid`` and refuses
unprivileged symlink creation. POSIX behaviour itself is verified unchanged.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NoReturn

import pytest

from connectors import m365_app_only_auth
from core.l3_transformed_rows import (
    L3ContainmentError,
)


# ---- Helpers to simulate Windows on POSIX ----


def _simulate_windows_dacl(
    monkeypatch: pytest.MonkeyPatch,
    aces: list[tuple[str, bool]],
    current_user_sid: str = "S-1-5-21-1000-1",
) -> None:
    """Patch the module's Windows gate and the SID snapshot to return ``aces``."""
    # Force the Windows branch in _private_dir_problem.
    monkeypatch.setattr(m365_app_only_auth, "_on_windows", lambda: True)
    # Patch the snapshot helper used by the Windows branch.
    import core.l3_transformed_rows as l3

    monkeypatch.setattr(
        l3,
        "_windows_acl_sid_snapshot",
        lambda path: (current_user_sid, aces),
    )


# ---- Windows branch tests (simulated on POSIX) ----


def test_windows_permissive_dacl_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """A directory whose DACL grants a non-owner unprivileged SID (Everyone S-1-1-0)
    is refused. The real classifier runs and raises L3ContainmentError."""
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    _simulate_windows_dacl(
        monkeypatch,
        aces=[
            ("S-1-5-21-1000-1", False),  # owner ACE
            ("S-1-1-0", False),  # Everyone = non-owner unprivileged
        ],
    )
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result == "its directory DACL is not restricted to the current user"


def test_windows_owner_only_dacl_accepted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """A directory with only the owner ACE (non-inherited) is accepted."""
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    _simulate_windows_dacl(
        monkeypatch,
        aces=[("S-1-5-21-1000-1", False)],  # owner ACE only
    )
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result is None


def test_windows_owner_plus_privileged_dacl_accepted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """A directory with owner + SYSTEM/Admins (privileged, not owner-equivalent)
    is accepted per the repo's classifier contract (CONTAINMENT_OWNER_PLUS_PRIVILEGED)."""
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    _simulate_windows_dacl(
        monkeypatch,
        aces=[
            ("S-1-5-21-1000-1", False),  # owner
            ("S-1-5-18", False),  # SYSTEM (privileged)
            ("S-1-5-32-544", False),  # Administrators (privileged)
        ],
    )
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result is None


def test_windows_inherited_ace_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Any inherited ACE causes refusal (classifier contract)."""
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    _simulate_windows_dacl(
        monkeypatch,
        aces=[("S-1-5-21-1000-1", True)],  # owner ACE but INHERITED
    )
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result == "its directory DACL is not restricted to the current user"


def test_windows_verification_error_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """If the SID snapshot fails (unreadable, PowerShell error, etc.), the check fails closed."""
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    monkeypatch.setattr(m365_app_only_auth, "_on_windows", lambda: True)
    import core.l3_transformed_rows as l3

    def boom(path: Path) -> NoReturn:
        raise L3ContainmentError(
            "L3 persist: PowerShell ACL/SID failed (exit 1): access denied"
        )

    monkeypatch.setattr(l3, "_windows_acl_sid_snapshot", boom)
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result == "its directory DACL is not restricted to the current user"


# ---- POSIX behaviour unchanged ----


@pytest.mark.skipif(
    os.name != "posix",
    reason="Windows has no POSIX permission mode bits to assert",
)
def test_posix_directory_mode_0700_accepted(tmp_path: Path):
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    dir_path.chmod(0o700)
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result is None


@pytest.mark.skipif(
    os.name != "posix",
    reason="Windows has no POSIX permission mode bits to assert",
)
def test_posix_directory_mode_0755_refused(tmp_path: Path):
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    dir_path.chmod(0o755)
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result == "its directory must be mode 0700"


@pytest.mark.skipif(
    os.name != "posix",
    reason="Windows has no POSIX permission mode bits to assert",
)
def test_posix_directory_group_writable_refused(tmp_path: Path):
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    dir_path.chmod(0o770)
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result == "its directory must be mode 0700"


@pytest.mark.skipif(
    os.name != "posix",
    reason="Windows has no POSIX permission mode bits to assert",
)
def test_posix_directory_other_readable_refused(tmp_path: Path):
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    dir_path.chmod(0o705)
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result == "its directory must be mode 0700"


@pytest.mark.skipif(
    os.name != "posix",
    reason="Windows has no os.getuid() to simulate a different owner uid",
)
def test_posix_directory_not_owned_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    dir_path = tmp_path / "creds"
    dir_path.mkdir(mode=0o700)
    # Monkeypatch os.getuid to a different uid than the dir's st_uid.
    fake_uid = os.getuid() + 1
    monkeypatch.setattr(os, "getuid", lambda: fake_uid)
    result = m365_app_only_auth._private_dir_problem(dir_path)
    assert result == "its directory is not owned by the current user"


@pytest.mark.skipif(
    os.name != "posix",
    reason="Windows does not allow unprivileged users to create symlinks without elevated privileges",
)
def test_posix_symlink_refused(tmp_path: Path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    link = tmp_path / "link"
    os.symlink(real, link)
    result = m365_app_only_auth._private_dir_problem(link)
    assert result == "its directory is a symlink or not a directory"


def test_posix_not_a_directory_refused(tmp_path: Path):
    f = tmp_path / "notadir"
    f.write_text("x")
    result = m365_app_only_auth._private_dir_problem(f)
    assert result == "its directory is a symlink or not a directory"
