"""Scope importers: GLPI CLI, semicolon exports and invalid ports."""

from __future__ import annotations

import csv
import io
import subprocess
import sys
from pathlib import Path

import pytest

from config.scope_import_csv import csv_to_fragment_yaml, parse_scope_import_csv
from config.scope_import_glpi import glpi_csv_to_canonical_csv

ROOT = Path(__file__).resolve().parents[1]


def _run_glpi_cli(source: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "scope_import_glpi.py"),
            str(source),
            *args,
        ],
        capture_output=True,
        text=True,
        cwd=source.parent,
        timeout=60,
        check=False,
    )


def test_glpi_cli_yaml_emits_a_fragment(tmp_path):
    source = tmp_path / "glpi.csv"
    source.write_text("Name,IP Address,Status\nOLD,10.0.0.9,Retired\n", "utf-8")

    out = _run_glpi_cli(source, "--yaml")

    assert out.returncode == 0, out.stderr
    assert "targets: []" in out.stdout


def test_glpi_cli_yaml_explains_what_the_export_lacks(tmp_path):
    """GLPI has no path column, so the operator must fill it before the YAML step."""
    source = tmp_path / "glpi.csv"
    source.write_text("Name,IP Address,Type\nSRV,10.0.0.1,Server\n", "utf-8")

    out = _run_glpi_cli(source, "--yaml")

    assert out.returncode == 2
    assert "Traceback" not in out.stderr
    assert "requires path" in out.stderr
    assert "scope_import_csv.py" in out.stderr


def test_glpi_semicolon_export_keeps_its_values():
    text = '"Name";"IP Address";"Type"\n"SRV-01";"10.0.0.1";"Server"\n'

    rows = list(csv.DictReader(io.StringIO(glpi_csv_to_canonical_csv(text))))

    assert [(r["name"], r["host"]) for r in rows] == [("SRV-01", "10.0.0.1")]


def test_canonical_semicolon_csv_is_parsed():
    rows = parse_scope_import_csv("type;name;path\nfilesystem;docs;/data/a,b\n")

    assert rows == [{"type": "filesystem", "name": "docs", "path": "/data/a,b"}]


def test_comma_csv_keeps_semicolons_inside_a_cell():
    rows = parse_scope_import_csv("type,path,tags\nfilesystem,/data,a;b;c;d\n")

    assert rows[0]["tags"] == "a;b;c;d"


@pytest.mark.parametrize("port", ["54x2", "0", "70000", "-1"])
def test_invalid_port_is_an_error_that_names_the_line(port):
    text = (
        "# inventory\n"
        "\n"
        "type,host,port,database\n"
        "postgresql,db1.example.test,5432,app\n"
        f"postgresql,db2.example.test,{port},app\n"
    )

    with pytest.raises(ValueError, match=r"line 5: invalid port"):
        csv_to_fragment_yaml(text)
