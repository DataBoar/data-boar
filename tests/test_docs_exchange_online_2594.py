"""#2594: the Exchange Online example in USAGE is accepted by the real connector."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from connectors.exchange_online_connector import validate_exchange_target
from main import main

_DOCS = Path(__file__).resolve().parents[1] / "docs"


def _example(name: str) -> str:
    text = (_DOCS / name).read_text(encoding="utf-8-sig")
    blocks = [
        block
        for block in re.findall(r"^```yaml\n(.*?)^```", text, re.M | re.S)
        if "type: exchange_online" in block
    ]
    assert len(blocks) == 1, name
    return blocks[0]


@pytest.mark.parametrize("name", ["USAGE.md", "USAGE.pt_BR.md"])
def test_example_is_valid(
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(_example(name), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["main.py", "--config", str(config), "--validate-config"]
    )
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code == 0, capsys.readouterr().out

    target: dict[str, Any] = yaml.safe_load(_example(name))["targets"][0]
    validate_exchange_target(target)


def test_both_languages_show_the_same_example() -> None:
    assert yaml.safe_load(_example("USAGE.md")) == yaml.safe_load(
        _example("USAGE.pt_BR.md")
    )
