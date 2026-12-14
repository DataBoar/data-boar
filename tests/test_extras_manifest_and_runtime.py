"""EXTRAS_MANIFEST, --check-extras, ABI guard, missing-extra messages (#1400/#1401/#1402)."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from core.extras_manifest import (
    IMAGE_BASE_EXTRAS,
    assert_in_artifact_imports,
    build_manifest,
    check_extras_rows,
    format_check_extras_table,
    parse_metadata_extras,
)
from core.extras_runtime import (
    EXTRAS_CATALOG_URL,
    install_hint_for_extra,
    optional_extra_for_target,
    pipx_inject_command,
    unresolved_connector_failure,
    verify_extras_abi,
)


REPO = Path(__file__).resolve().parents[1]


def test_manifest_lists_all_pyproject_extras() -> None:
    m = build_manifest(probe=False)
    assert "postgres" in m["extras"]
    assert "nosql" in m["extras"]
    assert "shares" in m["extras"]
    assert set(m["image_base_extras"]) == set(IMAGE_BASE_EXTRAS)
    for name in IMAGE_BASE_EXTRAS:
        assert m["extras"][name]["in_artifact"] is True


def test_assert_in_artifact_imports_fails_when_marked_missing(tmp_path: Path) -> None:
    """Smoke-guard proof: in_artifact true + missing module → RuntimeError (#1401)."""
    bogus = {
        "schema_version": 1,
        "extras": {
            "nosql": {
                "packages": ["pymongo>=4.0"],
                "modules": ["definitely_not_a_real_module_xyz_1401"],
                "in_artifact": True,
            }
        },
    }
    path = tmp_path / "EXTRAS_MANIFEST.json"
    path.write_text(json.dumps(bogus), encoding="utf-8")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    with pytest.raises(RuntimeError, match="in_artifact import failed"):
        assert_in_artifact_imports(loaded)


def test_check_extras_table_names_extras() -> None:
    text = format_check_extras_table(check_extras_rows(build_manifest(probe=True)))
    assert "extra" in text
    assert "nosql" in text
    assert "shares" in text


def test_unresolved_typo_vs_missing_optional() -> None:
    reason, detail = unresolved_connector_failure({"type": "unknowntype_xyz"})
    assert reason == "unknown_connector_type"
    assert "typo" in detail.lower()

    reason2, detail2 = unresolved_connector_failure({"type": "smb"})
    assert reason2 == "missing_optional_dependency"
    assert "shares" in detail2
    assert "/extras" in detail2

    reason3, detail3 = unresolved_connector_failure(
        {"type": "database", "driver": "redis"}
    )
    assert reason3 == "missing_optional_dependency"
    assert "nosql" in detail3


def _pyproject_extras() -> dict[str, list[str]]:
    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    return dict(data["project"]["optional-dependencies"])


def test_d5_12_7_install_hint_names_pipx_pip_extras_and_catalog() -> None:
    """D5.12-7: one ASCII line, double quotes, pipx + pip + /extras + catalog URL.

    Replaces ``test_install_hint_names_extra_and_runtime_path`` (#1402), keeping its
    ``/extras`` assertion and extending it to every pyproject extra.
    """
    problems: list[str] = []
    for extra in _pyproject_extras():
        hint = install_hint_for_extra(extra)
        for needle in (
            f'pipx inject data-boar "data-boar[{extra}]"',
            f'pip install "data-boar[{extra}]"',
            "/extras",
            EXTRAS_CATALOG_URL,
        ):
            if needle not in hint:
                problems.append(f"{extra}: missing {needle!r} in {hint!r}")
        if "'" in hint or "\n" in hint or not hint.isascii():
            problems.append(f"{extra}: single quote, newline or non-ASCII in {hint!r}")
    assert not problems, problems
    assert (
        pipx_inject_command("postgres") == 'pipx inject data-boar "data-boar[postgres]"'
    )


def test_d5_12_8_optional_extra_for_target_database_drivers() -> None:
    """D5.12-8: database driver -> extra; ``mssql+pyodbc`` is ``mssql-pyodbc``."""
    cases = {
        "postgresql": "postgres",
        "postgresql+psycopg2": "postgres",
        "mysql": "mysql",
        "mariadb": "mariadb",
        "mssql": "mssql",
        "mssql+pymssql": "mssql-pymssql",
        "mssql+pyodbc": "mssql-pyodbc",
        "oracle": "oracle",
        "redis": "nosql",
        "mongodb": "nosql",
        "snowflake": "bigdata",
        "sqlite": None,
        # Current behaviour kept: a database target without driver names no extra.
        "": None,
    }
    got = {
        d: optional_extra_for_target({"type": "database", "driver": d}) for d in cases
    }
    assert got == cases


def _metadata_text(extras: dict[str, list[str]]) -> str:
    """Wheel-style METADATA built from the pyproject extras (D5.12-13 / D5.12-14)."""
    lines = [
        "Metadata-Version: 2.4",
        "Name: data-boar",
        "Version: 0.0.0",
        "Requires-Dist: pyyaml>=6.0.3",
        'Requires-Dist: colorama>=0.4.6; sys_platform == "win32"',
    ]
    for name, reqs in extras.items():
        lines.append(f"Provides-Extra: {name}")
        for i, req in enumerate(reqs):
            marker = f'extra == "{name}"'
            if name == "otel" and i == 0:
                # Combined marker that holds everywhere: still part of the extra.
                marker = f'{marker} and python_version >= "3"'
            lines.append(f"Requires-Dist: {req}; {marker}")
    # Combined marker that never holds: must not be listed under ``otel``.
    lines.append(
        'Requires-Dist: not-a-real-package-5-12>=1; extra == "otel" '
        'and sys_platform == "no-such-platform"'
    )
    return "\n".join(lines) + "\n\nlong description body\n"


def _sorted_map(m: dict[str, list[str]]) -> dict[str, list[str]]:
    return {k: sorted(v) for k, v in m.items()}


def test_d5_12_13_metadata_reader_matches_pyproject() -> None:
    """D5.12-13: wheel METADATA (markers evaluated) gives the pyproject extras map."""
    extras = _pyproject_extras()
    got = parse_metadata_extras(_metadata_text(extras))
    assert _sorted_map(got) == _sorted_map(extras)


def test_d5_12_13_installed_distribution_provides_pyproject_extras() -> None:
    """D5.12-13: the installed data-boar distribution declares the pyproject extras."""
    import importlib.metadata as md

    try:
        provided = md.metadata("data-boar").get_all("Provides-Extra") or []
    except md.PackageNotFoundError:
        pytest.skip("data-boar distribution not installed in this environment")
    assert set(provided) == set(_pyproject_extras())


def test_d5_12_14_check_extras_rows_from_metadata_without_pyproject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D5.12-14: no pyproject.toml (wheel install) -> rows come from metadata."""
    extras = _pyproject_extras()
    monkeypatch.setattr("core.extras_manifest.repo_root", lambda: tmp_path)
    monkeypatch.setattr(
        "core.extras_manifest._installed_metadata_text", lambda: _metadata_text(extras)
    )
    rows = check_extras_rows()
    assert sorted(r["extra"] for r in rows) == sorted(extras)


def test_d5_12_14_main_check_extras_without_any_source_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """D5.12-14: neither pyproject nor metadata -> exit 2, ERROR line, no traceback."""
    import main as main_module

    monkeypatch.setattr("core.extras_manifest.repo_root", lambda: tmp_path)
    monkeypatch.setattr("core.extras_manifest._installed_metadata_text", lambda: None)
    monkeypatch.setattr(sys, "argv", ["main.py", "--check-extras"])
    with pytest.raises(SystemExit) as ei:
        main_module.main()
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert "ERROR: cannot locate extras" in err
    assert "Traceback" not in err


def test_d5_12_15_check_extras_table_keeps_action_whole() -> None:
    """D5.12-15: ``falta`` truncates at 72, ``acao`` never; footer only when not all OK."""
    long_missing = ", ".join(f"module_{i:02d}_not_installed" for i in range(6))
    assert len(long_missing) > 72
    rows = [
        {
            "extra": "nosql",
            "estado": "AUSENTE",
            "origem": "-",
            "falta": long_missing,
            "acao": pipx_inject_command("nosql"),
        },
        {
            "extra": "postgres",
            "estado": "OK",
            "origem": "ambiente",
            "falta": "-",
            "acao": "-",
        },
    ]
    text = format_check_extras_table(rows)
    lines = text.splitlines()
    assert lines[0].split() == ["extra", "estado", "origem", "falta", "acao"]
    nosql = next(ln for ln in lines if ln.startswith("nosql"))
    assert nosql.rstrip().endswith('pipx inject data-boar "data-boar[nosql]"')
    assert "..." in nosql
    assert long_missing not in nosql
    assert (
        "Other install channels (pip, clone, container /extras): "
        "see docs/DOCKER_SETUP.md and the catalog."
    ) in lines
    assert f"Catalog: {EXTRAS_CATALOG_URL}" in lines

    ok_only = format_check_extras_table(rows[1:])
    assert "Catalog:" not in ok_only
    assert "Other install channels" not in ok_only


def test_verify_extras_abi_empty_ok(tmp_path: Path) -> None:
    empty = tmp_path / "extras"
    empty.mkdir()
    verify_extras_abi(empty)  # no raise


def test_verify_extras_abi_rejects_wrong_tag(tmp_path: Path) -> None:
    root = tmp_path / "extras"
    dist = root / "fake-1.0.dist-info"
    dist.mkdir(parents=True)
    (dist / "WHEEL").write_text(
        "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: false\nTag: cp39-cp39-linux_x86_64\n",
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="ABI-incompatible"):
        verify_extras_abi(root)


def test_generate_script_writes_manifest(tmp_path: Path) -> None:
    out = tmp_path / "EXTRAS_MANIFEST.json"
    r = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts" / "generate_extras_manifest.py"),
            "--no-probe",
            "--write",
            str(out),
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "sql-community" in data["extras"]


def test_main_check_extras_exit_zero(tmp_path: Path) -> None:
    r = subprocess.run(
        [sys.executable, str(REPO / "main.py"), "--check-extras"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    assert "nosql" in r.stdout
    assert "estado" in r.stdout.lower() or "OK" in r.stdout or "AUSENTE" in r.stdout


def test_smb_and_redis_always_registered() -> None:
    import connectors.redis_connector  # noqa: F401
    import connectors.smb_connector  # noqa: F401
    from core.connector_registry import list_connector_types

    types = list_connector_types()
    assert "smb" in types
    assert "cifs" in types
    assert "redis" in types


def test_dockerfile_has_extras_runtime_extension() -> None:
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert 'VOLUME ["/extras"]' in text
    assert "ENV PYTHONPATH=/extras:/app" in text
    assert "DATA_BOAR_MACHINE_SEED" in text
    assert '"/app[sql-community,mssql,oracle,nosql]"' in text
    assert "generate_extras_manifest.py" in text
    assert "EXTRAS_MANIFEST.json" in text
    nogil = (REPO / "Dockerfile.nogil").read_text(encoding="utf-8")
    assert 'VOLUME ["/extras"]' in nogil
    assert "ENV PYTHONPATH=/extras:/app" in nogil


def test_docker_smoke_scripts_guard_in_artifact() -> None:
    sh = (REPO / "scripts" / "docker" / "docker-image-smoke.sh").read_text(
        encoding="utf-8"
    )
    ps1 = (REPO / "scripts" / "docker" / "docker-image-smoke.ps1").read_text(
        encoding="utf-8"
    )
    assert "assert_in_artifact_imports" in sh
    assert "assert_in_artifact_imports" in ps1


def test_snowflake_and_sharepoint_missing_extra_name_pipx_inject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Beyond the 5.12 spec: every target connector names pipx inject + catalog.

    The #2464 addendum asks that a target failing on a missing optional dependency
    names the extra and the pipx command; Snowflake and SharePoint had their own
    clone-only hint (``uv pip install -e ".[...]"``).
    """
    from unittest.mock import MagicMock

    import connectors.sharepoint_connector as sp
    import connectors.snowflake_connector as sf

    monkeypatch.setattr(sf, "_SNOWFLAKE_AVAILABLE", False)
    conn = sf.SnowflakeConnector(
        {"name": "sf"}, scanner=MagicMock(), db_manager=MagicMock()
    )
    with pytest.raises(RuntimeError) as ei:
        conn.connect()
    assert pipx_inject_command("bigdata") in str(ei.value)
    assert EXTRAS_CATALOG_URL in str(ei.value)

    monkeypatch.setattr(sp, "_REQUESTS_NTLM_AVAILABLE", False)
    dbm = MagicMock()
    sp.SharePointConnector(
        {"name": "sp", "site_url": "https://example.invalid"},
        scanner=MagicMock(),
        db_manager=dbm,
    ).run()
    dbm.save_failure.assert_called_once()
    _name, _reason, details = dbm.save_failure.call_args.args
    assert pipx_inject_command("shares") in details
    assert EXTRAS_CATALOG_URL in details
