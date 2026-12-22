"""Black-box acceptance for task 5.30 (`docs/desenho/5.30.md`, issue #2610).

Caixa-preta: a varredura de uma pasta pela CLI, com a leitura de ``scan_failures``
no SQLite da sessão (ver a nota em ``_cli.py``).

The unreadable files are 10 KiB of seeded random bytes, per the design
("Os arquivos ilegíveis são 10 KB aleatórios com semente fixa" — seed 2610,
from ``random.Random(2610).randbytes(10240)``, the D5.30 spec's own seed).

Pending items carry the ``PENDING_5_30`` marker (``xfail(strict=True,
raises=AssertionError)`` — a *pass* fails the run, so a test can never hide as
xpassed), written the way the 5.28 acceptance file marked its items before the
dev merged. Items that already pass today stay unmarked on purpose, as
characterizations, like the 5.28/5.29 positive-control canaries.

Measured today (dev checkout, before 5.30 is implemented):

- A5.30-1/-2/-3: a corrupted ``.docx`` / ``.pptx`` / ``.msg`` leaves **no
  row at all** in ``scan_failures`` — the reader swallows the error (ADR-0049,
  item 1). PENDING.
- A5.30-4: an msoffcrypto-encrypted ``.docx`` with no ``file_passwords``
  leaves **no** ``scan_failures`` row today (only a generic ``ML_DETECTED``
  fallback finding) — PENDING until 5.30 makes the encrypted path record
  exactly one ``encrypted_no_password`` row. The assertions only rule out a
  content finding (``LGPD_CPF``): the ``ML_DETECTED`` fallback is a separate,
  always-on row that the design does not ask 5.30 to remove.
- A5.30-5: a valid ``.docx`` with a synthetic CPF already produces the
  ``LGPD_CPF`` finding and no failure — PASSES today, left unmarked as the
  regression guard.

The design keeps ``.doc`` and the data formats out of acceptance on purpose
("Ficam fora da aceitação..."), because their result depends on the optional
extras (``legacy-doc``, ``dataformats``) installed in the image; they are
covered by D5.30-4 a D5.30-7 instead.
"""

from __future__ import annotations

import io
import random
import re

import pytest

from tests.acceptance.scan_failures_5_30._cli import (
    filesystem_findings,
    run_scan,
    scan_failures,
)

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

PENDING_5_30 = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="pendente: tarefa 5.30 (#2610)"
)

_CPF = "CPF 529.982.247-25"
_ENCRYPT_PASSWORD = "pw-5304"


def _corrupt_bytes() -> bytes:
    """``random.Random(2610).randbytes(10240)``, the design's own seed."""
    data = random.Random(2610).randbytes(10240)
    assert not data.startswith(b"PK\x03\x04")
    assert not data.startswith(bytes.fromhex("D0CF11E0"))
    assert not data.startswith(b"%PDF")
    return data


def _make_valid_docx(path, content: str = _CPF) -> None:
    from docx import Document

    doc = Document()
    doc.add_paragraph(content)
    doc.save(str(path))


def _make_encrypted_docx(
    path, content: str = _CPF, password: str = _ENCRYPT_PASSWORD
) -> None:
    """msoffcrypto-encrypted OOXML (the ``_create_encrypted_docx`` shape of
    ``tests/test_filesystem_password_protected_office.py``)."""
    # OOXMLFile (not the OfficeFile factory): the factory's return type is a union
    # with the legacy .xls/.doc/.ppt readers, which pyright does not accept.
    from msoffcrypto.format.ooxml import OOXMLFile

    _make_valid_docx(path, content)
    raw = path.read_bytes()
    out = io.BytesIO()
    OOXMLFile(io.BytesIO(raw)).encrypt(password, out)
    path.write_bytes(out.read())


def _cites(row: dict, name: str) -> bool:
    """True if the row names exactly ``name`` (``quebrado.docx`` must not match ``valido.docx``)."""
    text = (row.get("target_name") or "") + " " + (row.get("details") or "")
    return re.search(re.escape(name) + r"(?![A-Za-z0-9])", text) is not None


@PENDING_5_30
def test_A5_30_1_corrupted_docx_records_archive_read_error(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "quebrado.docx").write_bytes(_corrupt_bytes())
    db = run_scan(tmp_path, data)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    problems = []
    if not any(
        f.get("reason") == "archive_read_error" and _cites(f, "quebrado.docx")
        for f in fails
    ):
        problems.append(
            f"no archive_read_error citing quebrado.docx; scan_failures={fails}"
        )
    if any(
        f.get("file_name") == "quebrado.docx"
        and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ):
        problems.append(f"unexpected LGPD_CPF finding for quebrado.docx; {finds}")
    assert not problems, problems


@PENDING_5_30
def test_A5_30_2_corrupted_pptx_records_archive_read_error(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "quebrado.pptx").write_bytes(_corrupt_bytes())
    db = run_scan(tmp_path, data)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    problems = []
    if not any(
        f.get("reason") == "archive_read_error" and _cites(f, "quebrado.pptx")
        for f in fails
    ):
        problems.append(
            f"no archive_read_error citing quebrado.pptx; scan_failures={fails}"
        )
    if any(
        f.get("file_name") == "quebrado.pptx"
        and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ):
        problems.append(f"unexpected LGPD_CPF finding for quebrado.pptx; {finds}")
    assert not problems, problems


@PENDING_5_30
def test_A5_30_3_corrupted_msg_records_archive_read_error(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "quebrado.msg").write_bytes(_corrupt_bytes())
    db = run_scan(tmp_path, data)
    fails = scan_failures(db)

    problems = []
    if not any(
        f.get("reason") == "archive_read_error" and _cites(f, "quebrado.msg")
        for f in fails
    ):
        problems.append(
            f"no archive_read_error citing quebrado.msg; scan_failures={fails}"
        )
    assert not problems, problems


@PENDING_5_30
def test_A5_30_4_encrypted_docx_without_password_records_one_row(tmp_path):
    """A5.30-4: an msoffcrypto-encrypted .docx scanned with an empty
    ``file_passwords`` must record exactly one ``encrypted_no_password`` row
    (the DEC-3 no-double-failure guard), and the content must not be read.

    Today (dev checkout) this folder records **no** ``scan_failures`` row at all
    and only a generic ``ML_DETECTED`` fallback finding — so the test is
    PENDING until 5.30 makes the encrypted path record ``encrypted_no_password``.
    We assert the absence of the ``LGPD_CPF`` content finding (the planted CPF
    must not leak through the undecrypted file), not the absence of *every*
    finding: the ``ML_DETECTED`` fallback is a separate, always-on row that the
    design does not ask 5.30 to remove.
    """
    data = tmp_path / "data"
    data.mkdir()
    _make_encrypted_docx(data / "cifrado.docx")
    db = run_scan(tmp_path, data)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    rows = [
        f
        for f in fails
        if f.get("reason") == "encrypted_no_password" and _cites(f, "cifrado.docx")
    ]
    problems = []
    if len(rows) != 1:
        problems.append(
            f"expected exactly one encrypted_no_password row for cifrado.docx; "
            f"got {len(rows)}: {fails}"
        )
    if any(
        _cites(f, "cifrado.docx") and f.get("reason") != "encrypted_no_password"
        for f in fails
    ):
        problems.append(
            f"unexpected extra scan_failures rows for cifrado.docx (DEC-3 no "
            f"double failure); {fails}"
        )
    if any(
        f.get("file_name") == "cifrado.docx" and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ):
        problems.append(f"the undecrypted file's content must not be read; {finds}")
    assert not problems, problems


def test_A5_30_5_valid_docx_finding_present_no_failure(tmp_path):
    """A5.30-5 regression: a valid .docx with a synthetic CPF yields the finding,
    and no scan_failures row for that file. Already correct today; unmarked."""
    data = tmp_path / "data"
    data.mkdir()
    _make_valid_docx(data / "valido.docx")
    db = run_scan(tmp_path, data)
    fails = scan_failures(db)
    finds = filesystem_findings(db)

    problems = []
    if not any(
        f.get("file_name") == "valido.docx" and f.get("pattern_detected") == "LGPD_CPF"
        for f in finds
    ):
        problems.append(f"expected the LGPD_CPF finding for valido.docx; got {finds}")
    if any(_cites(f, "valido.docx") for f in fails):
        problems.append(f"unexpected scan_failures row for valido.docx; {fails}")
    assert not problems, problems


def test_pending_marker_is_strict_xfail():
    """Sanity: ``PENDING_5_30`` is a *strict* xfail — if 5.30 lands before these
    tests are unmarked, an xpass must FAIL the run, not pass silently."""
    assert PENDING_5_30.kwargs.get("strict") is True
