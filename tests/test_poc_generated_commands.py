"""Commands and config keys that the POC generators print must exist (#2682)."""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from config.loader import normalize_config
from connectors.sql_connector import SQLConnector
import core.engine  # noqa: F401  (registers the connectors)
from core.connector_registry import connector_for_target, missing_required_keys
from core.demo import synthetic_corpus as sc
from scripts.populate_poc_database import DBConfig, write_scan_config

REPO_ROOT = Path(__file__).resolve().parents[1]
_SOURCES = ["core/demo/synthetic_corpus.py", "scripts/populate_poc_database.py"]


@pytest.mark.parametrize("source", _SOURCES)
def test_no_unknown_option_or_key_in_generated_text(source: str) -> None:
    text = (REPO_ROOT / source).read_text(encoding="utf-8")
    assert not re.findall(r"--(?:scan|target|report)(?![\w-])", text)
    assert not re.findall(r"\bzip_passwords?\b|\bocr\.enabled\b", text)


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
@pytest.mark.parametrize(("exit_code", "verdict"), [(3, "PASS"), (0, "FAIL")])
def test_config_error_script_reads_the_scan_exit_code(
    tmp_path: Path, exit_code: int, verdict: str
) -> None:
    corpus = tmp_path / "a corpus"
    with contextlib.redirect_stdout(io.StringIO()):
        sc.gen_config_errors(corpus)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.txt"
    fake = bin_dir / "uv"
    # Prints more lines than the script shows, then exits like the scan would.
    fake.write_text(
        '#!/bin/bash\nprintf "%s\\n" "$*" >> "$CALLS"\n'
        '[ -f "$5" ] || echo "no config: $5" >> "$CALLS"\n'
        f"for i in $(seq 40); do echo line; done\nexit {exit_code}\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    proc = subprocess.run(
        ["bash", str(corpus / "9_config_errors" / "run_error_tests.sh")],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "CALLS": str(calls),
        },
        timeout=60,
        check=False,
    )
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert not [line for line in lines if line.startswith("no config")]
    assert lines
    totals = {"PASS": 0, "FAIL": 0, verdict: len(lines)}
    assert (
        f"PASS={totals['PASS']}  FAIL={totals['FAIL']}" in proc.stdout.splitlines()[-2]
    )


@pytest.mark.parametrize("db_type", ["postgres", "mariadb"])
def test_written_scan_config_is_understood_by_the_engine(
    tmp_path: Path, db_type: str
) -> None:
    path = tmp_path / "poc.yaml"
    with contextlib.redirect_stdout(io.StringIO()):
        write_scan_config(
            DBConfig(db_type, "localhost", 5432, "poc", "poc_user", "poc_pass"),
            str(path),
        )
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert "scan" not in raw or set(raw["scan"]) <= {"max_workers"}
    assert raw["report"]["formats"] == ["xlsx"]
    target = normalize_config(raw)["targets"][0]
    resolved = connector_for_target(target)
    assert resolved is not None
    assert resolved[0] is SQLConnector
    assert not list(missing_required_keys(target, resolved[1]))


def test_config_error_scenarios_use_known_target_types(tmp_path: Path) -> None:
    """Only the scenario about an unknown type may use one."""
    with contextlib.redirect_stdout(io.StringIO()):
        sc.gen_config_errors(tmp_path)
    unknown = []
    for path in sorted((tmp_path / "9_config_errors").glob("config_*.yaml")):
        if path.stem == "config_malformed_yaml":
            continue
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        for target in raw.get("targets", []):
            if connector_for_target(target) is None:
                unknown.append(path.stem)
    assert unknown == ["config_invalid_target_type"]


@pytest.mark.parametrize("suffix", ["", ".pt_BR"])
def test_troubleshooting_matrix_names_existing_keys(suffix: str) -> None:
    text = (REPO_ROOT / "docs" / f"TROUBLESHOOTING_MATRIX{suffix}.md").read_text(
        encoding="utf-8"
    )
    assert "`file_scan.scan_image_ocr: true`" in text
    assert "ocr.enabled" not in text
    assert "`file_scan.scan_compressed: true`" in text
    assert "scan_archives" not in text
