"""#2681: internal docs translated in full keep the structure of the English file."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_DOCS = Path(__file__).resolve().parents[1] / "docs"
_MIN_LINE_RATIO = 0.75

# Same structure in both languages. Extend this list; do not remove entries.
PAIRS = [
    "OPERATOR_HELP_AUDIT",
    "TOPOLOGY",
    "ops/BRANCH_AND_DOCKER_CLEANUP",
    "ops/CLOUDFLARE_GRAPHQL_OTLP_EXPORT",
    "ops/DEPENDABOT_REQUIREMENTS_SYNC",
    "ops/HOMELAB_VALIDATION",
    "ops/M365_GRAPH_APP_ONLY_RUNBOOK",
    "ops/SONARQUBE_HOME_LAB",
    "plans/PLAN_SHELL_SCRIPT_HARDENING",
    "ops/inspirations/README",
    "private.example/homelab/CREDENTIALS_AND_LAB_SECRETS",
]
# The Hub page keeps its English text inside a code fence, and the supply-chain
# note has extra pt-BR headings, so only the length is comparable.
LENGTH_ONLY = [
    "ops/DOCKER_HUB_REPOSITORY_DESCRIPTION",
    "ops/inspirations/SUPPLY_CHAIN_AND_TRUST_SIGNALS",
]


def _shape(path: Path) -> dict[str, int]:
    shape = {"headings": 0, "fences": 0, "table_rows": 0, "list_items": 0}
    fenced = False
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            shape["fences"] += 1
        elif not fenced:
            shape["headings"] += bool(re.match(r"#+ ", line))
            shape["table_rows"] += line.lstrip().startswith("|")
            shape["list_items"] += bool(re.match(r"\s*([-*]|\d+\.) ", line))
    return shape


@pytest.mark.parametrize("name", PAIRS)
def test_structure_matches(name: str) -> None:
    assert _shape(_DOCS / f"{name}.pt_BR.md") == _shape(_DOCS / f"{name}.md")


@pytest.mark.parametrize("name", PAIRS + LENGTH_ONLY)
def test_pt_br_is_not_a_summary(name: str) -> None:
    en, pt = (
        len((_DOCS / f"{name}{suffix}").read_text(encoding="utf-8-sig").splitlines())
        for suffix in (".md", ".pt_BR.md")
    )
    assert pt >= en * _MIN_LINE_RATIO, f"{name}: {pt} lines for {en} in English"
