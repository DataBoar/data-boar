"""Black-box acceptance for task 5.12: extras catalog for pipx/PyPI installs (#2464).

Source: ``docs/desenho/5.12.md``, section "Especificação para a aceitação do QA"
(A5.12-1 .. A5.12-4). The tests talk to the product only as a user would: the public
guides (``QUICKSTART.md`` / ``QUICKSTART.pt_BR.md``), the CLI (``main.py`` run in a
subprocess) and an installed wheel. No application module is imported here.

Pending marker: ``xfail(strict=True, raises=AssertionError)``. Today the guides have no
``pipx install "data-boar[...]"`` command, ``--validate-config`` prints
``pip install 'data-boar[postgres]'`` (single quotes, no pipx, no catalog URL) and
``--check-extras`` crashes on a wheel install (``FileNotFoundError: .../pyproject.toml``).
A passing marked test is ``XPASS(strict)`` and fails the run, so the marks must go in
the task PR. Setup problems (subprocess crash, probe not applied, wheel not importable)
use ``pytest.fail`` so they never pass as "expected failure".

Each test gathers every problem into one list and asserts once: the ``test-extras`` CI
job counts every xfail/skip against its skip ceiling, so cases are not parametrized.

- A5.12-1: ``test_A5_12_1_quickstart_path0_has_pipx_extra_command_and_catalog_link``
- A5.12-2: ``test_A5_12_2_validate_config_names_extra_pipx_and_catalog``
- A5.12-3: ``test_A5_12_3_check_extras_from_installed_wheel`` (live; skipped without
  ``DATA_BOAR_TEST_WHEEL``)
- A5.12-4: manual discoverability run, evidence pasted in the PR (no automated test).
"""

from __future__ import annotations

import os
import re
import site
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
MAIN_PY = REPO / "main.py"
CATALOG_URL = "https://github.com/DataBoar/data-boar/blob/main/docs/PACKAGING_EXTRAS.md"
CATALOG_MARKER = "<!-- extras-catalog:begin -->"
REPO_BLOB_PREFIX = "https://github.com/DataBoar/data-boar/blob/main/"

# Extras that enable a database target (pyproject.toml optional-dependencies).
DATABASE_EXTRAS = frozenset(
    {
        "postgres",
        "mysql",
        "mariadb",
        "mssql",
        "mssql-pymssql",
        "mssql-pyodbc",
        "oracle",
        "sql-community",
        "sql-all",
        "nosql",
    }
)

PENDING = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="pendente: tarefa 5.12 (#2464)"
)

_PIPX_EXTRA_CMD = re.compile(r'pipx install "data-boar\[([^\]"]+)\]"')
_MD_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _pyproject_extras() -> set[str]:
    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    return set(data["project"]["optional-dependencies"])


def _pipx_inject(extra: str) -> str:
    return f'pipx inject data-boar "data-boar[{extra}]"'


def _section(text: str, start_heading: str, end_heading: str) -> str | None:
    """Lines from the ``## <start_heading>`` heading up to the ``## <end_heading>`` one."""
    lines = text.splitlines()
    start = next(
        (i for i, ln in enumerate(lines) if ln.startswith(f"## {start_heading}")), None
    )
    end = next(
        (i for i, ln in enumerate(lines) if ln.startswith(f"## {end_heading}")), None
    )
    if start is None or end is None or end <= start:
        return None
    return "\n".join(lines[start:end])


def _link_target(guide: Path, href: str) -> Path | None:
    href = href.split("#", 1)[0]
    if not href:
        return None
    if href.startswith(REPO_BLOB_PREFIX):
        return REPO / href[len(REPO_BLOB_PREFIX) :]
    if "://" in href or href.startswith("mailto:"):
        return None
    return (guide.parent / href).resolve()


def _links_to_catalog(guide: Path, section: str) -> list[str]:
    hits = []
    for href in _MD_LINK.findall(section):
        target = _link_target(guide, href)
        if target is not None and target.is_file():
            if CATALOG_MARKER in target.read_text(encoding="utf-8"):
                hits.append(href)
    return hits


@PENDING
def test_A5_12_1_quickstart_path0_has_pipx_extra_command_and_catalog_link() -> None:
    """A5.12-1: Path 0 of both quickstarts shows a pipx extra command and the catalog."""
    guides = (
        (REPO / "QUICKSTART.md", "Path 0", "Path A"),
        (REPO / "QUICKSTART.pt_BR.md", "Caminho 0", "Caminho A"),
    )
    problems: list[str] = []
    for guide, start, end in guides:
        if not guide.is_file():
            pytest.fail(f"guide missing: {guide.name}")
        section = _section(guide.read_text(encoding="utf-8"), start, end)
        if section is None:
            pytest.fail(f"{guide.name}: headings '## {start}' / '## {end}' not found")
        db_commands = [
            m
            for m in _PIPX_EXTRA_CMD.findall(section)
            if DATABASE_EXTRAS & {e.strip() for e in m.split(",")}
        ]
        if not db_commands:
            problems.append(
                f'{guide.name}: no `pipx install "data-boar[...]"` with a database '
                f"extra between '## {start}' and '## {end}'"
            )
        if not _links_to_catalog(guide, section):
            problems.append(
                f"{guide.name}: no link between '## {start}' and '## {end}' resolving to "
                f"a repository file that holds the extras catalog ({CATALOG_MARKER})"
            )
    assert not problems, problems


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _validate_config_without(
    tmp_path: Path, driver: str, blocked_module: str
) -> subprocess.CompletedProcess[str]:
    work = tmp_path / blocked_module
    work.mkdir()
    cfg = work / "config.yaml"
    cfg.write_text(
        "targets:\n"
        "  - name: db_target\n"
        "    type: database\n"
        f"    driver: {driver}\n"
        "    host: db.example.com\n"
        "    port: 5432\n"
        "    database: app\n"
        "    user: reader\n"
        "    pass: example\n"
        "report:\n"
        f"  output_dir: {(work / 'out').as_posix()}\n"
        f"sqlite_path: {(work / 'audit.db').as_posix()}\n",
        encoding="utf-8",
    )
    code = (
        "import runpy, sys\n"
        f"sys.modules[{blocked_module!r}] = None\n"
        f"sys.argv = ['main.py', '--config', {cfg.as_posix()!r}, '--validate-config']\n"
        f"runpy.run_path({MAIN_PY.as_posix()!r}, run_name='__main__')\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=work,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_child_env(),
        timeout=180,
        check=False,
    )


@PENDING
def test_A5_12_2_validate_config_names_extra_pipx_and_catalog(
    tmp_path: Path, hermetic_license_env: Path
) -> None:
    """A5.12-2: missing SQL driver -> WARN with pipx inject, catalog URL, double quotes."""
    cases = (
        ("postgresql", "psycopg2", "postgres"),
        ("mssql+pyodbc", "pyodbc", "mssql-pyodbc"),
    )
    problems: list[str] = []
    for driver, blocked, extra in cases:
        proc = _validate_config_without(tmp_path, driver, blocked)
        out = proc.stdout + proc.stderr
        if proc.returncode != 0:
            pytest.fail(
                f"driver={driver}: --validate-config exit {proc.returncode}\n{out[-2000:]}"
            )
        warns = [
            ln for ln in out.splitlines() if "WARN" in ln and 'target "db_target"' in ln
        ]
        if not warns:
            pytest.fail(
                f"driver={driver}: no WARN for the target; the missing-driver probe "
                f"(sys.modules[{blocked!r}] = None) did not apply\n{out[-2000:]}"
            )
        expected = _pipx_inject(extra)
        if not any(expected in ln and CATALOG_URL in ln for ln in warns):
            problems.append(
                f"driver={driver}: no WARN line with both `{expected}` and {CATALOG_URL}; "
                f"got {warns}"
            )
        quoted = [ln for ln in warns if "'data-boar[" in ln]
        if quoted:
            problems.append(
                f"driver={driver}: single quotes around data-boar[: {quoted}"
            )
    assert not problems, problems


def _venv_tool(venv: Path, name: str) -> Path:
    if os.name == "nt":
        return venv / "Scripts" / f"{name}.exe"
    return venv / "bin" / name


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_child_env(),
        timeout=300,
        check=False,
    )


@pytest.mark.skipif(
    not os.environ.get("DATA_BOAR_TEST_WHEEL"),
    reason="live: set DATA_BOAR_TEST_WHEEL to the branch wheel (A5.12-3)",
)
@PENDING
def test_A5_12_3_check_extras_from_installed_wheel(tmp_path: Path) -> None:
    """A5.12-3: ``data-boar --check-extras`` from a wheel install lists all extras.

    Bridge (declared deviation from the design text): ``python -m venv
    --system-site-packages`` run from the test venv exposes the *base* interpreter's
    site-packages, not the test environment (measured 2026-12-07: the wheel then dies
    on ``ModuleNotFoundError``). The new venv gets a ``.pth`` listing the test env's
    site-packages instead; the wheel is installed with ``--no-deps --no-index`` and sits
    first on ``sys.path``. Nested ``.pth`` files of the test env (the editable install)
    are not processed, so the clone is not importable from the venv.
    """
    wheel = Path(os.environ["DATA_BOAR_TEST_WHEEL"]).resolve()
    if not wheel.is_file():
        pytest.fail(f"DATA_BOAR_TEST_WHEEL is not a file: {wheel}")

    venv = tmp_path / "venv"
    proc = _run([sys.executable, "-m", "venv", str(venv)], tmp_path)
    if proc.returncode != 0:
        pytest.fail(f"venv creation failed: {proc.stderr[-2000:]}")
    vpy = _venv_tool(venv, "python")
    proc = _run(
        [str(vpy), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        tmp_path,
    )
    purelib = Path(proc.stdout.strip())
    if proc.returncode != 0 or not purelib.is_dir():
        pytest.fail(f"cannot locate venv purelib: {proc.stdout} {proc.stderr}")
    (purelib / "zz_acceptance_test_env.pth").write_text(
        "\n".join(site.getsitepackages()) + "\n", encoding="utf-8"
    )
    proc = _run(
        [str(vpy), "-m", "pip", "install", "-q", "--no-deps", "--no-index", str(wheel)],
        tmp_path,
    )
    if proc.returncode != 0:
        pytest.fail(f"wheel install failed: {proc.stderr[-2000:]}")

    proc = _run(
        [
            str(vpy),
            "-c",
            "import importlib.metadata as m, core.extras_manifest as e; "
            "print(e.__file__); print(m.version('data-boar'))",
        ],
        tmp_path,
    )
    if proc.returncode != 0 or str(purelib) not in proc.stdout:
        pytest.fail(f"venv does not load the wheel copy: {proc.stdout} {proc.stderr}")

    cwd = tmp_path / "cwd"
    cwd.mkdir()
    proc = _run([str(_venv_tool(venv, "data-boar")), "--check-extras"], cwd)
    print(proc.stdout)
    print(proc.stderr, file=sys.stderr)
    if "ModuleNotFoundError" in proc.stderr or "ImportError" in proc.stderr:
        pytest.fail(f"environment problem, not the task: {proc.stderr[-2000:]}")

    problems: list[str] = []
    if proc.returncode != 0:
        problems.append(f"exit {proc.returncode}: {proc.stderr[-1500:]}")
    lines = proc.stdout.splitlines()
    extras = _pyproject_extras()
    rows: dict[str, tuple[int, str]] = {}
    for idx, line in enumerate(lines):
        tokens = line.split()
        if tokens and tokens[0] in extras:
            if tokens[0] in rows:
                problems.append(f"extra listed twice: {tokens[0]}")
            rows[tokens[0]] = (idx, line)
    missing = sorted(extras - set(rows))
    if missing:
        problems.append(f"extras from pyproject.toml not listed: {missing}")
    not_ok = {
        name: line for name, (_, line) in rows.items() if line.split()[1:2] != ["OK"]
    }
    for name, line in sorted(not_ok.items()):
        if not line.rstrip().endswith(_pipx_inject(name)):
            problems.append(f"{name}: acao is not `{_pipx_inject(name)}`: {line!r}")
    if not_ok:
        last_row = max(idx for idx, _ in rows.values())
        if f"Catalog: {CATALOG_URL}" not in [
            ln.strip() for ln in lines[last_row + 1 :]
        ]:
            problems.append(f"no `Catalog: {CATALOG_URL}` line after the table")
    assert not problems, problems
