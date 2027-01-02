"""
Pytest configuration: shared fixtures and CLI flags.

**Optional private lint:** Pass ``--include-private`` or set environment variable
``INCLUDE_PRIVATE_LINT=1`` (or ``true`` / ``yes``) to include **gitignored**
``docs/private/`` in markdown lint and optional PowerShell/bash syntax checks under
that tree. Default remains **exclude** so CI and ``check-all`` never depend on local
private notes.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine


@event.listens_for(Engine, "connect")
def _skip_disk_sync_in_tests(connection: Any, _record: Any) -> None:
    """Do not wait for the disk on each commit: test databases are thrown away.

    A new audit database takes about 30 commits, and the suite makes thousands.
    Only a power failure could tell the difference (#2584).
    """
    if isinstance(connection, sqlite3.Connection):
        connection.execute("PRAGMA synchronous=OFF").close()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--include-private",
        action="store_true",
        default=False,
        help=(
            "Include docs/private/ in markdown lint and optional script syntax checks "
            "(gitignored; default: skip)."
        ),
    )


@pytest.fixture(scope="session")
def include_private_lint(request: pytest.FixtureRequest) -> bool:
    """True if private trees should be linted (CLI flag or INCLUDE_PRIVATE_LINT env)."""
    env = os.environ.get("INCLUDE_PRIVATE_LINT", "").strip().lower()
    if env in ("1", "true", "yes"):
        return True
    return bool(request.config.getoption("--include-private"))


# Stand-in operator list so existing *_from_env fixtures keep their YAML asserts.
_FIXTURE_OPERATOR_HOSTS = ",".join(
    (
        "127.0.0.1",
        "api.example.com",
        "api.good.example",
        "api.hubapi.com",
        "api.trusted.example",
        "attacker.example",
        "auth.example.com",
        "db.example",
        "db.example.com",
        "dav.example",
        "db.trusted.example",
        "evil.example.com",
        "example.com",
        "files.example",
        "files.example.com",
        "localhost",
        "login.microsoftonline.com",
        "mongo.example",
        "nas.example",
        "nfs.example.com",
        "org.crm.dynamics.com",
        "other.example",
        "192.0.2.10",
        "REPLACE_WITH_LAB_HOST_IP",
        "redis.example",
        "sharepoint.example",
        "sql.example.com",
        "xy12345.us-east-1",
        "xy12345.us-east-1.snowflakecomputing.com",
    )
)


@pytest.fixture(autouse=True)
def _restore_environment() -> Iterator[None]:
    """Undo what a test, or the code it ran, left in ``os.environ``.

    ``main.main()`` publishes the dashboard transport there. Without this, a later
    test of the same process sees it, or not, depending on the order (#2584).
    """
    before = dict(os.environ)
    yield
    # pytest itself keeps PYTEST_CURRENT_TEST up to date.
    for name in set(os.environ) - set(before) - {"PYTEST_CURRENT_TEST"}:
        del os.environ[name]
    for name, value in before.items():
        if name != "PYTEST_CURRENT_TEST" and os.environ.get(name) != value:
            os.environ[name] = value


@pytest.fixture(autouse=True)
def _signed_integrity_manifest_for_tests(
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Give the suite a matching signed manifest so startup is not tinted."""
    from tests.integrity_manifest_helpers import install_matching_signed_manifest

    install_matching_signed_manifest(
        tmp_path_factory.mktemp("integrity-manifest"),
        monkeypatch,
    )
    yield


@pytest.fixture(autouse=True)
def _operator_credential_host_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give existing env-credential fixtures an operator host list (#2103)."""
    monkeypatch.setenv("DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS", _FIXTURE_OPERATOR_HOSTS)


@pytest.fixture(autouse=True)
def _reset_api_key_auth_failures():
    """Keep the in-memory auth-failure window from leaking between tests."""
    from api.auth_failure_throttle import reset_auth_failure_throttle

    reset_auth_failure_throttle()
    yield
    reset_auth_failure_throttle()


@pytest.fixture(autouse=True)
def _restore_license_verify_key_loader():
    """Drop any test pin of the embedded verify key after the test."""
    yield
    from tests.license_verify_pin import restore_embedded_ed25519_loader

    restore_embedded_ed25519_loader()


@pytest.fixture(autouse=True)
def _reset_license_guard():
    """Drop the process-wide licence evaluation, so its tier does not reach the next test."""
    yield
    from core.licensing import reset_license_guard_for_tests

    reset_license_guard_for_tests()


@pytest.fixture
def hermetic_license_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[Path]:
    """#2226: no developer license file or license/tier env var can leak into the test."""
    from core.licensing import reset_license_guard_for_tests
    from tests.license_config_home import isolate_license_environment

    home = isolate_license_environment(monkeypatch, tmp_path / "license-sandbox")
    yield home
    reset_license_guard_for_tests()


@pytest.fixture(scope="session")
def warm_pwsh() -> None:
    """#860: absorb the pwsh cold-start cost ONCE before ParseFile loops.

    The first pwsh invocation after boot can take >30s under load (assembly /
    JIT cache cold on Linux), which made the per-file 30s ParseFile timeout
    flake in ``test_maestro_scripts.py``. Warming the shell once per session
    (generous 120s budget) makes subsequent per-file parses fast (~0.2s).
    Missing shells are fine — parse tests skip/fall through on their own.
    """
    for pw in ("pwsh", "powershell"):
        try:
            subprocess.run(
                [pw, "-NoProfile", "-NonInteractive", "-Command", "exit 0"],
                capture_output=True,
                timeout=120,
                check=False,
            )
            return
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue


@pytest.fixture
def own_temp_dir(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """System temp folder of this test alone, also for the processes it starts.

    The demo uses one fixed name there and deletes it: two pytest workers would
    remove each other's files (#2584).
    """
    import tempfile

    folder = str(tmp_path_factory.mktemp("systemp"))
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, folder)
    monkeypatch.setattr(tempfile, "tempdir", folder)
