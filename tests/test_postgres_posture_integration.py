"""DT1.6-I1 — integration placeholder until full harness lands."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="2410 T1.6-I1 pending",
)


def test_dt1_6_i1_placeholder():
    raise AssertionError("T1.6-I1: wire AuditEngine + fake SQL boundary in follow-up.")
