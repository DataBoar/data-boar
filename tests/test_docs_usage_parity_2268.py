"""#2268: USAGE keeps one section structure in both languages; TECH_GUIDE links resolve."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

_DOCS = Path(__file__).resolve().parents[1] / "docs"
_HEADING = re.compile(r"(#{1,6}) +(.+)")
_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _prose_lines(path: Path) -> list[str]:
    """Lines outside fenced code blocks."""
    out: list[str] = []
    fenced = False
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            out.append(line)
    assert not fenced, f"{path.name}: unclosed code fence"
    return out


def _headings(path: Path) -> list[tuple[int, str]]:
    matches = (_HEADING.match(line) for line in _prose_lines(path))
    return [(len(m[1]), m[2]) for m in matches if m]


def test_usage_heading_levels_match_in_both_languages() -> None:
    en = _headings(_DOCS / "USAGE.md")
    pt = _headings(_DOCS / "USAGE.pt_BR.md")
    for (en_level, en_title), (pt_level, pt_title) in zip(en, pt, strict=False):
        assert en_level == pt_level, f"first difference: {en_title!r} x {pt_title!r}"
    assert len(en) == len(pt)


@pytest.mark.parametrize("name", ["TECH_GUIDE.md", "TECH_GUIDE.pt_BR.md"])
def test_tech_guide_relative_links_resolve(name: str) -> None:
    broken = []
    for line in _prose_lines(_DOCS / name):
        for target in _LINK.findall(line):
            path = unquote(target.partition("#")[0])
            if not path or re.match(r"[a-z][a-z0-9+.-]*:", path):
                continue
            if not (_DOCS / path).exists():
                broken.append(target)
    assert not broken, f"{name}: {broken}"
