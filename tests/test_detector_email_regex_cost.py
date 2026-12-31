"""EMAIL built-in pattern: linear cost, same verdict as the original pattern.

The original ``\\b[A-Za-z0-9._%+-]+@`` retried from every word boundary, which is
quadratic on text such as ``a-a-a-``. The verdict (match or no match) must not change.
"""

from __future__ import annotations

import itertools
import random
import re
import time

import pytest

from core.detector import DEFAULT_PATTERNS
from core.regex_translate import RoutingKind, classify_pattern

_ORIGINAL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CURRENT_TEXT = DEFAULT_PATTERNS["EMAIL"][0]
_CURRENT = re.compile(_CURRENT_TEXT)

_SAMPLES = [
    "ana@example.com",
    "ana.maria+tag@mail.example.com.br",
    "x <a_b%c-d@ex-ample.org>,",
    "joão@example.com",
    "joséabc@example.com",
    "a.-@example.com",
    " .-@example.com",
    "é.@example.com",
    "_@example.com",
    "a@b",
    "a@b.c",
    "a@b.com_",
    "@example.com",
    "a@@example.com",
    "a@b.com@c.org",
    "",
]


def _corpus() -> list[str]:
    exhaustive = [
        left + "@b.co" for left in map("".join, itertools.product("a_.-é ", repeat=5))
    ]
    rng = random.Random(7)
    fuzz = [
        "".join(rng.choice("ab9_.%+-@@.é \n") for _ in range(rng.randint(1, 24)))
        for _ in range(20_000)
    ]
    return _SAMPLES + exhaustive + fuzz


def test_verdict_is_the_same_as_the_original_pattern():
    corpus = _corpus()
    different = [
        s for s in corpus if bool(_ORIGINAL.search(s)) != bool(_CURRENT.search(s))
    ]
    assert different == []
    assert sum(1 for s in corpus if _CURRENT.search(s)) > 1000


def _best_seconds(size: int) -> float:
    text = "a-" * (size // 2)
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        assert _CURRENT.search(text) is None
        best = min(best, time.perf_counter() - start)
    return best


def test_cost_does_not_grow_quadratically():
    # Quadratic growth would be about 64x for 8x the text; linear is about 8x.
    assert _best_seconds(16_000) < 24 * max(_best_seconds(2_000), 1e-5)


def test_pattern_still_runs_on_the_rust_stage_with_the_same_verdict():
    routing = classify_pattern("EMAIL", _CURRENT_TEXT)
    assert routing.kind is RoutingKind.DIRECT
    bff = pytest.importorskip("boar_fast_filter")
    if not hasattr(bff, "RegexStageEngine"):
        pytest.skip("wheel without RegexStageEngine")
    engine = bff.RegexStageEngine.compile_patterns(
        ["EMAIL"], [routing.rust_pattern], None
    )
    different = [
        s for s in _corpus() if bool(engine.match_names(s)) != bool(_ORIGINAL.search(s))
    ]
    assert different == []
