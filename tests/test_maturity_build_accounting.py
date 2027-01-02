"""ADR-0073 maturity_build accounting guards (#1261).

Ensures published post rows (not preceding unpublished fix rows) anchor `N` counts.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

# Canonical anchors from docs/releases/1.7.4.post5.md (git-literal appendix).
POST4_PUBLISHED_MATURITY_BUILD = 226
POST5_FIX_COUNT = 14
POST5_MATURITY_BUILD = 240
POST6_MATURITY_BUILD = 241
POST7_MATURITY_BUILD = 245
POST8_FIX_COUNT = 5
POST8_MATURITY_BUILD = 250
POST9_FIX_COUNT = 7
POST9_MATURITY_BUILD = 257
POST10_FIX_COUNT = 4
POST10_MATURITY_BUILD = 261
POST11_FIX_COUNT = 1
POST11_MATURITY_BUILD = 262
POST12_FIX_COUNT = 1
POST12_MATURITY_BUILD = 263
# 1.8.0 beta line (ADR-0073): octet resets into beta band at cut; reconciled 2026-08-22.
LINE_180_BETA_FIX_COUNT_SINCE_CUT = 115
LINE_180_BETA_MATURITY_BUILD = 1 + LINE_180_BETA_FIX_COUNT_SINCE_CUT
# 1.8.0-rc promotion (2026-09-22): rc band floor per docs/releases/1.8.0-rc.md.
LINE_180_RC_MATURITY_BUILD = 127
# 1.8.0 GA (ADR-0073 L36): new-line GA anchor — does not continue from rc 127.
LINE_180_GA_MATURITY_BUILD = 200
# 1.8.1 post1 fix: PyPI wheel/sdist shipped without the signed integrity
# manifest (-alpha/TAMPER on install). Map: docs/releases/1.8.1.post1.md.
LINE_181_POST1_FIX_COUNT = 1
LINE_181_POST1_MATURITY_BUILD = LINE_180_GA_MATURITY_BUILD + LINE_181_POST1_FIX_COUNT
# Fixes on main after post1, one per row of docs/releases/1.8.1.post2.md.
LINE_181_POST2_FIX_COUNT = 62
LINE_181_POST2_MATURITY_BUILD = LINE_181_POST1_MATURITY_BUILD + LINE_181_POST2_FIX_COUNT
# Fixes after post2, one per row of docs/releases/1.8.1.post3.md.
LINE_181_POST3_FIX_COUNT = 21
LINE_181_POST3_MATURITY_BUILD = LINE_181_POST2_MATURITY_BUILD + LINE_181_POST3_FIX_COUNT
# Release note -> (octet before its first fix, octet of its last fix).
FIX_BANDS = {
    "1.8.1.post2": (LINE_181_POST1_MATURITY_BUILD, LINE_181_POST2_MATURITY_BUILD),
    "1.8.1.post3": (LINE_181_POST2_MATURITY_BUILD, LINE_181_POST3_MATURITY_BUILD),
}


def _load_pyproject() -> dict:
    with (Path(__file__).resolve().parents[1] / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)


def test_post5_maturity_build_accounting_uses_post4_publish_row_not_225() -> None:
    """post4 publish row is .226; .225 is the last unpublished fix before post4."""
    assert POST4_PUBLISHED_MATURITY_BUILD == 226
    assert POST4_PUBLISHED_MATURITY_BUILD + POST5_FIX_COUNT == POST5_MATURITY_BUILD
    # False baseline from conflating .225 with post4 would imply delta 15:
    assert (POST5_MATURITY_BUILD - 225) != POST5_FIX_COUNT


def test_post12_canonical_map_arithmetic_is_internally_consistent() -> None:
    """Historic 1.7.4.postN chain stays auditable after the 1.8.0 line opens."""
    assert POST11_MATURITY_BUILD + POST12_FIX_COUNT == POST12_MATURITY_BUILD
    assert POST10_MATURITY_BUILD + POST11_FIX_COUNT == POST11_MATURITY_BUILD
    assert POST9_MATURITY_BUILD + POST10_FIX_COUNT == POST10_MATURITY_BUILD
    assert POST8_MATURITY_BUILD + POST9_FIX_COUNT == POST9_MATURITY_BUILD
    assert POST7_MATURITY_BUILD + POST8_FIX_COUNT == POST8_MATURITY_BUILD


def test_pyproject_maturity_build_matches_181_post3_fixes() -> None:
    data = _load_pyproject()
    version = data.get("project", {}).get("version")
    maturity = data.get("tool", {}).get("databoar", {}).get("maturity_build")
    assert version == "1.8.1.post3"
    assert LINE_181_POST1_MATURITY_BUILD == 201
    assert LINE_181_POST2_MATURITY_BUILD == 263
    assert maturity == LINE_181_POST3_MATURITY_BUILD
    # This line restarts at its own GA anchor, and each step has a row and a
    # commit in the note of its version.
    assert LINE_180_GA_MATURITY_BUILD == 200
    assert maturity - LINE_180_GA_MATURITY_BUILD == (
        LINE_181_POST1_FIX_COUNT + LINE_181_POST2_FIX_COUNT + LINE_181_POST3_FIX_COUNT
    )
    assert maturity != LINE_180_RC_MATURITY_BUILD  # GA band reset, not rc+1
    assert maturity > LINE_180_BETA_MATURITY_BUILD
    assert maturity > LINE_180_RC_MATURITY_BUILD


@pytest.mark.parametrize("version", sorted(FIX_BANDS))
def test_release_map_has_one_row_per_fix(version: str) -> None:
    before, last = FIX_BANDS[version]
    note = Path(__file__).resolve().parents[1] / f"docs/releases/{version}.md"
    rows = re.findall(
        r"(?m)^\| \*\(fix[^|]*\| \*\*`\.(\d+)`\*\*", note.read_text("utf-8")
    )
    assert [int(r) for r in rows] == list(range(before + 1, last + 1))


@pytest.mark.parametrize("version", sorted(FIX_BANDS))
def test_release_appendix_names_a_commit_for_every_fix(version: str) -> None:
    """The octet is earned: no fix is counted without a commit behind it."""
    before, last = FIX_BANDS[version]
    note = Path(__file__).resolve().parents[1] / f"docs/releases/{version}.md"
    appendix = note.read_text("utf-8").split("## Appendix", 1)[1]
    rows = re.findall(r"(?m)^\| (`\.\d+`.*?) \| `[0-9a-f]{9}` \| .+ \|$", appendix)
    octets: set[int] = set()
    for row in rows:  # "`.224` to `.226`" is an inclusive range
        ends = [int(o) for o in re.findall(r"`\.(\d+)`", row)]
        octets.update(range(ends[0], ends[-1] + 1))
    assert octets == set(range(before + 1, last + 1))
