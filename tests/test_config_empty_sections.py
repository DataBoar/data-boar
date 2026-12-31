"""An empty YAML section means "defaults"; a pattern file that is missing is announced."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import pytest

from config.loader import load_config
from config.plugin_validator import validate_plugin_file
from core.detector import _load_ml_patterns, _load_regex_overrides

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("section", ["report", "api", "scan", "targets"])
def test_empty_section_loads_like_an_absent_one(tmp_path: Path, section: str) -> None:
    empty = tmp_path / "empty.yaml"
    empty.write_text(f"sqlite_path: x.db\n{section}:\n", encoding="utf-8")
    absent = tmp_path / "absent.yaml"
    absent.write_text("sqlite_path: x.db\n", encoding="utf-8")
    assert load_config(empty)[section] == load_config(absent)[section]


@pytest.mark.parametrize(
    ("key", "plugin_type"),
    [
        ("patterns", "regex_patterns"),
        ("regex", "regex_patterns"),
        ("patterns", "ml_patterns"),
        ("terms", "ml_patterns"),
        ("patterns", "dl_patterns"),
        ("terms", "compliance"),
    ],
)
def test_empty_pattern_list_is_valid(
    tmp_path: Path, key: str, plugin_type: str
) -> None:
    path = tmp_path / "p.yaml"
    path.write_text(f"{key}:\n", encoding="utf-8")
    assert validate_plugin_file(str(path), plugin_type).valid


@pytest.mark.parametrize("key", ["patterns", "regex"])
def test_pattern_value_that_is_not_a_list_is_an_issue(tmp_path: Path, key: str) -> None:
    path = tmp_path / "p.yaml"
    path.write_text(f"{key}: 5\n", encoding="utf-8")
    result = validate_plugin_file(str(path), "regex_patterns")
    assert not result.valid
    assert "must be a list" in result.issues[0]


_FILE_KEYS = [
    "regex_overrides_file",
    "ml_patterns_file",
    "dl_patterns_file",
    "patterns_plugin_file",
]


def _config(tmp_path: Path, key: str, value: str) -> Path:
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        f"targets: []\nreport:\n  output_dir: {tmp_path.as_posix()}\n"
        f"sqlite_path: {(tmp_path / 'a.db').as_posix()}\n{key}: {value}\n",
        encoding="utf-8",
    )
    return cfg


@pytest.mark.parametrize("key", _FILE_KEYS)
def test_missing_pattern_file_warns_once_on_load(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, key: str
) -> None:
    with caplog.at_level(logging.WARNING, logger="config.loader"):
        load_config(_config(tmp_path, key, "no_such_patterns.yaml"))
    hits = [m for m in caplog.messages if "no_such_patterns.yaml" in m]
    assert len(hits) == 1
    assert key in hits[0]


@pytest.mark.parametrize("key", ["regex_overrides_files", "ml_patterns_files"])
def test_missing_file_in_a_list_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, key: str
) -> None:
    with caplog.at_level(logging.WARNING, logger="config.loader"):
        load_config(_config(tmp_path, key, "[no_such_patterns.yaml]"))
    assert [m for m in caplog.messages if "no_such_patterns.yaml" in m]


def test_existing_pattern_file_does_not_warn(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    present = tmp_path / "ok.yaml"
    present.write_text("patterns: []\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="config.loader"):
        for key in ("regex_overrides_file", "ml_patterns_file", "dl_patterns_file"):
            load_config(_config(tmp_path, key, present.as_posix()))
    assert not [m for m in caplog.messages if "ok.yaml" in m]


def test_missing_pattern_file_is_visible_in_validate_config(tmp_path: Path) -> None:
    cfg = _config(tmp_path, "regex_overrides_file", "no_such_patterns.yaml")
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "main.py"),
            "--config",
            str(cfg),
            "--validate-config",
        ],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
        check=False,
    )
    assert "no_such_patterns.yaml" in proc.stdout + proc.stderr


@pytest.mark.parametrize("key", ["patterns", "regex", "terms"])
def test_detector_accepts_an_empty_pattern_list(tmp_path: Path, key: str) -> None:
    path = tmp_path / "p.yaml"
    path.write_text(f"{key}:\n", encoding="utf-8")
    assert _load_regex_overrides(str(path)) == ({}, {})
    assert _load_ml_patterns(str(path)) == []


def test_empty_file_scan_without_targets_loads(tmp_path: Path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text("file_scan:\ndatabases:\n", encoding="utf-8")
    assert load_config(cfg)["targets"] == []
    cfg.write_text("file_scan:\n  directories:\n", encoding="utf-8")
    assert load_config(cfg)["targets"] == []


def test_pattern_files_with_a_list_at_the_root_load(tmp_path: Path) -> None:
    """The validator and the detector accept this form: the loader does too."""
    regex = tmp_path / "regex.yaml"
    regex.write_text("- name: X_ID\n  pattern: 'X[0-9]{4}'\n", encoding="utf-8")
    ml = tmp_path / "ml.yaml"
    ml.write_text("- text: codename\n  label: sensitive\n", encoding="utf-8")
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        "targets: []\nregex_overrides_file: regex.yaml\nml_patterns_file: ml.yaml\n",
        encoding="utf-8",
    )
    out = load_config(cfg)
    assert validate_plugin_file(str(regex), "regex_patterns").valid
    assert "X_ID" in _load_regex_overrides(out["regex_overrides_files"])[0]
    assert _load_ml_patterns(out["ml_patterns_files"]) == [("codename", 1)]
