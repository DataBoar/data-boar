"""#2587 / docs/desenho/5.26.md: each CI matrix job proves which interpreter ran.

``interpreter_matches`` is a pure function: given the Python version the job
announces (``DATA_BOAR_CI_PYTHON``, e.g. ``"3.12"`` or ``"3.14t"``) and the
interpreter actually running (``sys.version_info`` + whether the GIL is
disabled), it says whether they match. The CI matrix (D5.26-0/C1) sets
``UV_PYTHON`` *and* ``DATA_BOAR_CI_PYTHON`` at the job level so ``uv run``
cannot silently fall back to a different interpreter (#1427-style drift).
"""

from __future__ import annotations

import os
import re
import sys
import sysconfig

import pytest

_VERSION_RE = re.compile(r"^3\.(\d+)(t)?$")


def interpreter_matches(
    expected: str, version: tuple[int, int], gil_disabled: bool
) -> tuple[bool, str]:
    """Compare the announced CI matrix Python (``expected``) against reality.

    ``expected`` is ``"3.N"`` or ``"3.Nt"`` (the ``t`` suffix is the
    free-threaded/no-GIL build and requires ``gil_disabled=True``).
    """
    match = _VERSION_RE.match(expected)
    if match is None:
        return False, f"unparseable DATA_BOAR_CI_PYTHON='{expected}'"

    expected_minor = int(match.group(1))
    expected_gil_disabled = match.group(2) == "t"
    running = f"{version[0]}.{version[1]}" + (" (no GIL)" if gil_disabled else " (GIL)")

    if (version[0], version[1]) != (3, expected_minor):
        return False, f"expected {expected}, running {running}"

    if expected_gil_disabled != gil_disabled:
        return False, f"expected {expected}, running {running}"

    return True, f"expected {expected}, running {running}"


@pytest.mark.parametrize(
    ("expected", "version", "gil_disabled", "expect_ok"),
    [
        ("3.12", (3, 12), False, True),  # D5.26-1
        ("3.12", (3, 13), False, False),  # D5.26-2
        ("3.14t", (3, 14), False, False),  # D5.26-3a: GIL still on, mismatch
        ("3.14t", (3, 14), True, True),  # D5.26-3b: free-threaded, matches
    ],
)
def test_interpreter_matches_table(
    expected: str, version: tuple[int, int], gil_disabled: bool, expect_ok: bool
) -> None:
    ok, _message = interpreter_matches(expected, version, gil_disabled)
    assert ok is expect_ok


def test_interpreter_matches_mismatch_message_cites_expected_and_found() -> None:
    ok, message = interpreter_matches("3.12", (3, 13), False)
    assert ok is False
    assert "expected 3.12" in message
    assert "3.13" in message


def test_interpreter_matches_gil_mismatch_message_cites_gil() -> None:
    ok, message = interpreter_matches("3.14t", (3, 14), False)
    assert ok is False
    assert "GIL" in message


@pytest.mark.parametrize(
    "value",
    ["", "3", "3.x", "py3.12"],  # D5.26-4
)
def test_interpreter_matches_unparseable_fails_closed(value: str) -> None:
    ok, message = interpreter_matches(value, (3, 12), False)
    assert ok is False
    assert f"unparseable DATA_BOAR_CI_PYTHON='{value}'" in message


def test_interpreter_matches_ci_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    """D5.26-5: with the env var unset, skip with the exact declared reason."""
    expected = os.environ.get("DATA_BOAR_CI_PYTHON")
    if expected is None:
        monkeypatch.delenv("DATA_BOAR_CI_PYTHON", raising=False)
        pytest.skip("outside the CI matrix: DATA_BOAR_CI_PYTHON unset")

    gil_disabled = sysconfig.get_config_var("Py_GIL_DISABLED") == 1
    ok, message = interpreter_matches(expected, sys.version_info[:2], gil_disabled)
    assert ok, message
