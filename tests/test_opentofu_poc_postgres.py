"""The optional POC PostgreSQL of the OpenTofu module stays local and has a password."""

from __future__ import annotations

import re
from pathlib import Path

MAIN_TF = Path(__file__).resolve().parents[1] / "deploy" / "opentofu" / "main.tf"


def _postgres_block() -> str:
    text = MAIN_TF.read_text(encoding="utf-8")
    block = text.split('resource "docker_container" "postgres"')[1]
    block = block.split("\nresource ")[0]
    code = [ln for ln in block.splitlines() if not ln.strip().startswith("#")]
    return re.sub(r"[ \t]+", " ", "\n".join(code))


def test_poc_postgres_port_is_published_on_loopback_only() -> None:
    ports = re.findall(r"ports \{(.*?)\}", _postgres_block(), re.S)
    assert len(ports) == 1
    assert 'ip = "127.0.0.1"' in ports[0]


def test_poc_postgres_refuses_an_empty_password() -> None:
    block = _postgres_block()
    match = re.search(r"precondition \{(.*?)\n \}", block, re.S)
    assert match is not None
    assert 'condition = trimspace(var.db_password) != ""' in match.group(1)
    # The value is sensitive: the message must not carry it.
    assert "${" not in match.group(1)
