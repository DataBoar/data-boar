"""Black-box acceptance for the tracked-file gate inventory (#2305, second half).

Source: ``docs/desenho/2238.md``, contract §2 ("Testes do gate enumeram
rastreados") and section "Especificação para a aceitação do QA" — case
A2238-2 (plants) plus the permanent guard D2238-13. Written before the
implementation.

Root cause under test (issue #2305): the XLSX writer inventory still
enumerates the working tree with ``REPO_ROOT.rglob("*.py")`` and a hand-made
exclusion list, so files that are merely present-but-untracked (e.g. under
the gitignored ``.hypothesis/``) are counted as sources and the gate fails on
the dirty canonical tree even when the code is right. The enumeration must
switch to ``git ls-files`` (tracked files only) with NO assertion change.
The sibling test ``test_no_secret_is_tracked`` was already fixed that way
(commit ``6655f904``) and must stay fixed.

Black-box rules: the gate tests are exercised exactly as a client runs them
— imported and executed with the plant present. Every plant lives in a
gitignored path, is created and restored by the test itself (``finally``,
idempotent — running twice in a row passes) and leaves no dirt behind.

Pending marker: A2238-2a is ``xfail(strict=True, raises=AssertionError)`` —
today the planted untracked ``to_excel(`` source IS counted by ``rglob``, so
the inventory assertion fails for the right reason. The dev removes the mark
when the enumeration switches to ``git ls-files`` (a passing marked test is
``XPASS(strict)`` and fails the run). The planted ``.pyc`` guard (D2238-13)
is a permanent guard, NOT pending: it passes today and must keep passing —
the original red was the issue's own reproduction, already seen at
``6655f904``.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PLANTED_PY = REPO_ROOT / ".hypothesis" / "planted_to_excel.py"
PLANTED_PYC = REPO_ROOT / "deploy" / "demo" / "__pycache__" / "x.pyc"
# Bytes that decode as UTF-8 never: the original gate failure read a binary
# .pyc as strict UTF-8 and died with UnicodeDecodeError.
BINARY_NOT_UTF8 = b"\x80\x03binary-pyc\x00\xff"


@contextmanager
def _planted(path: Path, content: bytes):
    """Plant *content* at gitignored *path*, then restore the prior state."""
    before = path.read_bytes() if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    try:
        yield path
    finally:
        if before is None:
            path.unlink(missing_ok=True)
            try:
                path.parent.rmdir()  # only removes the dir when we left it empty
            except OSError:
                pass
        else:
            path.write_bytes(before)


def pending(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"2238 pending: {case} (xlsx inventory still walks the working tree)",
    )


@pending("A2238-2a")
def test_A2238_2a_planta_nao_rastreada_com_to_excel_fica_fora_do_inventario():
    """A2238-2a (plants, D2238-11/D2238-12): untracked source is not inventory."""
    from tests.test_xlsx_writers_formula_safety import (
        _XLSX_WRITER_CASES,
        _discover_xlsx_writer_sources,
    )

    with _planted(
        PLANTED_PY,
        b'import pandas as pd\npd.DataFrame().to_excel("planted.xlsx")\n',
    ):
        discovered = _discover_xlsx_writer_sources()

    assert ".hypothesis/planted_to_excel.py" not in discovered, (
        "untracked planted to_excel source counted by the working-tree walk"
    )
    assert discovered == {case[1] for case in _XLSX_WRITER_CASES}


def test_D2238_13_guarda_pyc_plantado_em_deploy_demo_continua_passando():
    """D2238-13 (permanent guard): untracked binary under deploy/demo stays green."""
    from tests.test_deploy_demo_contract import test_no_secret_is_tracked

    with _planted(PLANTED_PYC, BINARY_NOT_UTF8):
        # Passes today because the secret test enumerates git-tracked files
        # only (commit 6655f904); red again if that ever regresses.
        test_no_secret_is_tracked()
