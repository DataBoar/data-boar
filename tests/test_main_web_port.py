"""Port of ``main.py --web``: explicit --port, then api.port, then 8088."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
# Runs the real CLI in a child process, but prints the port instead of serving.
CHILD = (
    "import sys, uvicorn, main\n"
    "uvicorn.run = lambda app, **kw: print('BOUND', kw['port'])\n"
    "sys.argv = ['main.py', *sys.argv[1:]]\n"
    "main.main()\n"
)


@pytest.mark.parametrize(
    ("api_port", "cli_port", "expected"),
    [(9191, 9292, 9292), (9191, 8088, 8088), (9191, None, 9191), (None, None, 8088)],
)
def test_web_port_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    api_port: int | None,
    cli_port: int | None,
    expected: int,
) -> None:
    monkeypatch.delenv("CONFIG_PATH", raising=False)
    config = tmp_path / "config.yaml"
    api = f"api:\n  port: {api_port}\n" if api_port else ""
    config.write_text(
        f"targets: []\nreport:\n  output_dir: {tmp_path}\n"
        f"sqlite_path: {tmp_path / 'audit.db'}\n{api}",
        encoding="utf-8",
    )
    argv = ["--config", str(config), "--web", "--allow-insecure-http"]
    if cli_port:
        argv += ["--port", str(cli_port)]
    result = subprocess.run(
        [sys.executable, "-c", CHILD, *argv],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert f"BOUND {expected}" in result.stdout


@pytest.mark.parametrize("name", ["Dockerfile", "Dockerfile.nogil"])
def test_image_command_leaves_the_port_to_the_config(name: str) -> None:
    lines = (REPO / name).read_text(encoding="utf-8").splitlines()
    command = [line for line in lines if line.startswith('CMD ["main.py"')]
    assert len(command) == 1
    assert "--port" not in command[0]
