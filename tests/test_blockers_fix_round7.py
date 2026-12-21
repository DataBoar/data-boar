"""Seventh review round of PR #2569 — B18 / B16 / B17 / mammoth (decrypt → library).

B18: msoffcrypto-decrypted OOXML must pass the same archive pre-check as on-disk
documents before Document / Presentation / pandas open the buffer; legacy .xls
applies the max-size ceiling to the decrypted buffer.
B16: ODF 1.4 inner package must refuse LZMA dict_size above the ceiling.
B17: ZipCrypto .pptx with a configured password must not record per-member
encrypted_no_password false failures; one failure per file otherwise.
Mammoth: ``.doc`` that is actually a ZIP (misnamed OOXML) must hit the shared
pre-check before ``mammoth.extract_raw_text``; non-ZIP OLE still reaches mammoth.
"""

from __future__ import annotations

import os
import struct
import sys
import types
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from core.archives import (
    SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
    SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD,
)
from tests.test_blockers_fix_round4 import (
    _CPF,
    _PEAK_LIMIT,
    _ZEROS,
    _build_zip,
    _docx_members,
    _odt_members,
    _run_with_peak,
)
from tests.test_blockers_fix_round6 import _HUGE_DICT, _lzma_payload, _xlsx_members

_PW = "pw-b18"
_PW_ODF = "pw-b16"
_PW_ZIP = "pw-b17"


def _pptx_members_full(tmp_path: Path) -> list[dict]:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    title = slide.shapes.title
    assert title is not None
    title.text = _CPF
    src = tmp_path / "src.pptx"
    prs.save(str(src))
    with zipfile.ZipFile(src) as z:
        members = [{"name": n, "data": z.read(n)} for n in z.namelist()]
    src.unlink()
    return members


def _encrypt_office_zip(plain_zip: bytes, password: str) -> bytes:
    from msoffcrypto import OfficeFile

    ofile = OfficeFile(BytesIO(plain_zip))
    encrypt = getattr(ofile, "encrypt", None)
    if encrypt is None:
        raise TypeError(f"OfficeFile type {type(ofile).__name__} has no encrypt")
    out = BytesIO()
    encrypt(password, out)
    return out.getvalue()


def _hostile_target(kind: str) -> str:
    if kind == "docx":
        return "word/document.xml"
    if kind == "xlsx":
        return "xl/sharedStrings.xml"
    return "ppt/slides/slide1.xml"


def _members_for(tmp_path: Path, kind: str) -> list[dict]:
    if kind == "docx":
        return _docx_members(tmp_path)
    if kind == "xlsx":
        members = _xlsx_members(tmp_path)
        target = _hostile_target(kind)
        if not any(m["name"] == target for m in members):
            # Minimal workbook may omit sharedStrings; poison the first sheet.
            return members
        return members
    return _pptx_members_full(tmp_path)


def _resolve_target(members: list[dict], kind: str) -> str:
    target = _hostile_target(kind)
    if any(m["name"] == target for m in members):
        return target
    if kind == "xlsx":
        return next(
            m["name"] for m in members if m["name"].startswith("xl/worksheets/")
        )
    if kind == "pptx":
        return next(
            m["name"]
            for m in members
            if m["name"].startswith("ppt/slides/slide") and m["name"].endswith(".xml")
        )
    return target


def _write_encrypted_office(
    path: Path, members: list[dict], password: str = _PW
) -> None:
    plain = path.with_suffix(path.suffix + ".plain")
    _build_zip(plain, members)
    path.write_bytes(_encrypt_office_zip(plain.read_bytes(), password))
    plain.unlink(missing_ok=True)


# --- B18: password-protected Office bypasses OOXML pre-check ------------------


@pytest.mark.parametrize("kind", ["docx", "xlsx", "pptx"])
@pytest.mark.parametrize(
    "mode",
    ["lying", "honest_oversize", "lzma_dict"],
    ids=["lying", "honest_oversize", "lzma_dict"],
)
def test_b18_encrypted_office_hostile_member_refused(tmp_path, kind, mode, monkeypatch):
    """After msoffcrypto decrypt, hostile OOXML must fail bounded and record."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members = _members_for(tmp_path, kind)
    target = _resolve_target(members, kind)
    for m in members:
        if m["name"] != target:
            continue
        if mode == "lying":
            m["zeros"] = _ZEROS
        elif mode == "honest_oversize":
            # Tiny STORED payload; declared size patched above the 200 MiB
            # document default so the pre-check refuses without allocating.
            m.pop("zeros", None)
            m["data"] = b"x" * 100
            m["method"] = zipfile.ZIP_STORED
        else:  # lzma_dict
            raw = m["data"]
            payload_src = (
                bytes(raw) if isinstance(raw, (bytes, bytearray)) else _CPF.encode()
            )
            m["method"] = zipfile.ZIP_LZMA
            m["raw_payload"] = _lzma_payload(
                payload_src,
                0,
                dict_size=_HUGE_DICT,
                compress_dict_size=1 << 16,
            )
        break

    if mode == "honest_oversize":
        over = (200 * 1024 * 1024) + (1024 * 1024)
        plain = data_dir / f"hostile.{kind}.plain"
        _build_zip(plain, members)
        blob = bytearray(plain.read_bytes())
        name_b = target.encode()
        for sig, size_off, name_len_off, name_off in (
            (b"PK\x03\x04", 22, 26, 30),
            (b"PK\x01\x02", 24, 28, 46),
        ):
            pos = 0
            while True:
                pos = blob.find(sig, pos)
                if pos < 0:
                    break
                nlen = struct.unpack_from("<H", blob, pos + name_len_off)[0]
                name = bytes(blob[pos + name_off : pos + name_off + nlen])
                if name == name_b:
                    struct.pack_into("<I", blob, pos + size_off, over)
                pos += 4
        plain.write_bytes(blob)
        enc_path = data_dir / f"hostile.{kind}"
        enc_path.write_bytes(_encrypt_office_zip(plain.read_bytes(), _PW))
        plain.unlink(missing_ok=True)
    else:
        _write_encrypted_office(data_dir / f"hostile.{kind}", members)

    # Bomb modes must not reach the document libraries (multi-GiB risk on red).
    # Apply only after fixtures are built; RuntimeError is swallowed by the reader.
    if mode in ("lying", "lzma_dict"):

        def _boom(*_a, **_k):
            raise RuntimeError("library must not open unchecked decrypted buffer")

        if kind == "docx":
            import docx

            monkeypatch.setattr(docx, "Document", _boom)
        elif kind == "pptx":
            import pptx

            monkeypatch.setattr(pptx, "Presentation", _boom)
        else:
            import pandas as pd

            monkeypatch.setattr(pd, "read_excel", _boom)

    yaml = f'  extensions: [".{kind}"]\n  file_passwords:\n    ".{kind}": "{_PW}"\n'
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB ({kind},{mode})"
    assert db.failures, (kind, mode, db.failures)
    assert len(db.failures) == 1, (kind, mode, db.failures)  # I1: exactly ONE failure
    assert any(
        r
        in (
            SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED,
            "zip_lzma_dict_ceiling",
            "decrypt_error",
        )
        or "dict_size" in d
        or "exceed" in d.lower()
        or "ceiling" in d.lower()
        for _, r, d in db.failures
    ), (kind, mode, db.failures)
    assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        kind,
        mode,
        db.findings,
        db.failures,
    )


@pytest.mark.parametrize("kind", ["docx", "xlsx", "pptx"])
def test_b18_encrypted_office_control_reads_without_failure(tmp_path, kind):
    """Control: honest encrypted OOXML with password yields text, no failure."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members = _members_for(tmp_path, kind)
    _write_encrypted_office(data_dir / f"ok.{kind}", members)
    yaml = f'  extensions: [".{kind}"]\n  file_passwords:\n    ".{kind}": "{_PW}"\n'
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT
    assert db.failures == [], db.failures
    assert any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        db.findings
    )


def test_b18_legacy_xls_decrypted_buffer_ceiling(tmp_path):
    """Legacy .xls after msoffcrypto: buffer above ceiling records a failure."""
    from connectors.filesystem_connector import (
        DEFAULT_MAX_DOC_INNER_SIZE,
        _check_decrypted_buffer_limits,
    )

    barriers: list[tuple[str, str]] = []
    huge = b"x" * (DEFAULT_MAX_DOC_INNER_SIZE + 1)
    ok = _check_decrypted_buffer_limits(
        huge,
        display_name="big.xls",
        max_inner_size=DEFAULT_MAX_DOC_INNER_SIZE,
        on_read_barrier=lambda r, d: barriers.append((r, d)),
    )
    assert ok is False
    assert barriers, "must record a failure when decrypted buffer exceeds ceiling"
    small = b"ok"
    barriers.clear()
    assert (
        _check_decrypted_buffer_limits(
            small,
            display_name="small.xls",
            max_inner_size=DEFAULT_MAX_DOC_INNER_SIZE,
            on_read_barrier=lambda r, d: barriers.append((r, d)),
        )
        is True
    )
    assert barriers == []


# --- B16: ODF 1.4 decrypted inner package must refuse huge LZMA dict ----------


def _guard_lzma_huge_dict(monkeypatch):
    """Prevent multi-GiB LZMA reservation on red; green refuses before allocate."""
    import lzma

    real = lzma.LZMADecompressor

    def guarded(*args, **kwargs):
        for filt in kwargs.get("filters") or ():
            if int(filt.get("dict_size") or 0) > (200 * 1024 * 1024):
                raise RuntimeError(
                    "LZMA must not allocate huge dict without ceiling check"
                )
        return real(*args, **kwargs)

    monkeypatch.setattr(lzma, "LZMADecompressor", guarded)


def _encrypt_odf14(inner_zip: bytes, password: str) -> bytes:
    """Build a minimal ODF 1.4 encrypted-package .odt around *inner_zip*.

    Start key comes from the product helper ``_odf14_start_key`` (single
    already-triaged SHA-256(password) call site); tests must not reimplement it.
    """
    import base64
    import os
    import zlib

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

    from connectors.filesystem_connector import _odf14_start_key

    compressor = zlib.compressobj(
        zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -zlib.MAX_WBITS
    )
    packed = compressor.compress(inner_zip) + compressor.flush()
    salt = os.urandom(16)
    iv = os.urandom(12)
    iterations, memory, lanes = 1, 1024, 1
    key = Argon2id(
        salt=salt,
        length=32,
        iterations=iterations,
        lanes=lanes,
        memory_cost=memory,
    ).derive(_odf14_start_key(password))
    ciphertext = AESGCM(key).encrypt(iv, packed, None)
    encrypted_blob = iv + ciphertext
    salt_b64 = base64.b64encode(salt).decode("ascii")
    iv_b64 = base64.b64encode(iv).decode("ascii")
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:'
        'xmlns:manifest:1.0" manifest:version="1.4" '
        'xmlns:loext="urn:org:documentfoundation:names:experimental:office:'
        'xmlns:loext:1.0">'
        '<manifest:file-entry manifest:full-path="encrypted-package" '
        'manifest:media-type="application/vnd.oasis.opendocument.text" '
        f'manifest:size="{len(inner_zip)}">'
        "<manifest:encryption-data>"
        '<manifest:algorithm manifest:algorithm-name="http://www.w3.org/2009/'
        f'xmlenc11#aes256-gcm" manifest:initialisation-vector="{iv_b64}"/>'
        "<manifest:start-key-generation manifest:start-key-generation-name="
        '"http://www.w3.org/2001/04/xmlenc#sha256" manifest:key-size="32"/>'
        '<manifest:key-derivation manifest:key-derivation-name="urn:org:'
        'documentfoundation:names:experimental:office:manifest:argon2id" '
        f'loext:argon2-iterations="{iterations}" '
        f'loext:argon2-memory="{memory}" loext:argon2-lanes="{lanes}" '
        f'manifest:salt="{salt_b64}" manifest:key-size="32"/>'
        "</manifest:encryption-data></manifest:file-entry></manifest:manifest>"
    ).encode()
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/vnd.oasis.opendocument.text",
            compress_type=zipfile.ZIP_STORED,
        )
        z.writestr("META-INF/manifest.xml", manifest)
        z.writestr("encrypted-package", encrypted_blob)
    return out.getvalue()


def _write_encrypted_odf14_hostile(path: Path, target: str) -> None:
    members = _odt_members()
    if target == "Pictures/x.bin":
        members.append(
            {
                "name": "Pictures/x.bin",
                "data": b"x" * 100,
                "method": zipfile.ZIP_LZMA,
                "raw_payload": _lzma_payload(
                    b"x" * 100,
                    0,
                    dict_size=_HUGE_DICT,
                    compress_dict_size=1 << 16,
                ),
            }
        )
    else:
        for m in members:
            if m["name"] != "content.xml":
                continue
            m["method"] = zipfile.ZIP_LZMA
            m["raw_payload"] = _lzma_payload(
                m["data"],
                0,
                dict_size=_HUGE_DICT,
                compress_dict_size=1 << 16,
            )
            break
    plain = path.with_suffix(".plain.zip")
    _build_zip(plain, members)
    path.write_bytes(_encrypt_odf14(plain.read_bytes(), _PW_ODF))
    plain.unlink(missing_ok=True)


@pytest.mark.parametrize("target", ["content.xml", "Pictures/x.bin"])
def test_b16_odf14_inner_lzma_dict_refused(tmp_path, target, monkeypatch):
    """After ODF 1.4 decrypt, huge LZMA dict in the inner package must refuse."""
    _guard_lzma_huge_dict(monkeypatch)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _write_encrypted_odf14_hostile(data_dir / "hostile.odt", target)
    yaml = f'  extensions: [".odt"]\n  file_passwords:\n    ".odt": "{_PW_ODF}"\n'
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT, f"peak {peak / 2**20:.1f} MiB ({target})"
    assert db.failures, (target, db.failures)
    assert any(
        target in d
        and ("dict_size" in d or "zip_lzma_dict_ceiling" in d or "ceiling" in d.lower())
        for _, _, d in db.failures
    ), (target, db.failures)
    assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        target,
        db.findings,
        db.failures,
    )


def test_b16_odf14_control_reads_without_failure(tmp_path):
    """Control: honest encrypted ODF 1.4 with password yields text, no failure."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    plain = data_dir / "ok.plain.zip"
    _build_zip(plain, _odt_members())
    (data_dir / "ok.odt").write_bytes(_encrypt_odf14(plain.read_bytes(), _PW_ODF))
    plain.unlink(missing_ok=True)
    yaml = f'  extensions: [".odt"]\n  file_passwords:\n    ".odt": "{_PW_ODF}"\n'
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT
    assert db.failures == [], db.failures
    assert any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        db.findings
    )


# --- B17: ZipCrypto encrypted_no_password once / pptx skip --------------------


def _write_zipcrypto_pptx(path: Path, password: bytes) -> int:
    """Write a real pptx with every non-dir member ZipCrypto-encrypted."""
    members = _pptx_members_full(path.parent)
    # Ensure the title slide carries the CPF canary for the control assertion.
    for m in members:
        if m["name"].startswith("ppt/slides/slide") and m["name"].endswith(".xml"):
            data = m["data"]
            if isinstance(data, str):
                data = data.encode()
            if _CPF.encode() not in data:
                m["data"] = data.replace(b"</a:t>", f"{_CPF}</a:t>".encode(), 1)
            break
    encrypted = []
    for m in members:
        if m["name"].endswith("/"):
            continue
        entry = dict(m)
        entry["password"] = password
        encrypted.append(entry)
    _build_zip(path, encrypted)
    return len(encrypted)


def test_b17_pptx_zipcrypto_with_password_no_false_failure(tmp_path):
    """ZipCrypto .pptx with the right password must not record encrypted_no_password."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    n = _write_zipcrypto_pptx(data_dir / "deck.pptx", _PW_ZIP.encode())
    assert n > 1, "fixture must encrypt more than one member"
    yaml = f'  extensions: [".pptx"]\n  file_passwords:\n    ".pptx": "{_PW_ZIP}"\n'
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT
    enc_fails = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD
    ]
    assert enc_fails == [], enc_fails
    assert any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        db.findings,
        db.failures,
    )


def test_b17_pptx_zipcrypto_without_password_one_failure(tmp_path):
    """Same ZipCrypto .pptx without password: exactly one encrypted_no_password."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    n = _write_zipcrypto_pptx(data_dir / "deck.pptx", _PW_ZIP.encode())
    assert n > 1
    db, peak = _run_with_peak(tmp_path, data_dir, '  extensions: [".pptx"]\n')
    assert peak < _PEAK_LIMIT
    enc_fails = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD
    ]
    assert len(enc_fails) == 1, enc_fails


def test_b17_docx_encrypted_member_with_password_still_fails(tmp_path):
    """docx has no ZipCrypto reader: encrypted member + password still fails once."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members = _docx_members(tmp_path)
    for m in members:
        if m["name"] == "word/document.xml":
            m["password"] = _PW_ZIP.encode()
            break
    _build_zip(data_dir / "doc.docx", members)
    yaml = f'  extensions: [".docx"]\n  file_passwords:\n    ".docx": "{_PW_ZIP}"\n'
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT
    enc_fails = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD
    ]
    assert len(enc_fails) == 1, enc_fails
    assert any("word/document.xml" in d for _, _, d in enc_fails), enc_fails


def test_b17_pptx_zipcrypto_total_slide_size_exceeds_limit(tmp_path, monkeypatch):
    """Each slide fits max_inner_size, the sum does not (#2586 item 2)."""
    import connectors.filesystem_connector as fc_module

    # C4 (#2593): with max_total_uncompressed set, the document pre-check refuses
    # the deck before the ZipCrypto reader runs. Stub it so the reader's own
    # pre-read bound is the code under test.
    monkeypatch.setattr(fc_module, "_check_ooxml_archive_limits", lambda *a, **k: True)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    members = [
        {
            "name": f"ppt/slides/slide{i}.xml",
            "data": f"<a>{os.urandom(350_000).hex()}</a>".encode(),
            "password": _PW_ZIP.encode(),
        }
        for i in (1, 2)
    ]
    _build_zip(data_dir / "deck.pptx", members)
    yaml = (
        f'  extensions: [".pptx"]\n  file_passwords:\n    ".pptx": "{_PW_ZIP}"\n'
        "  max_inner_size: 1048576\n"
        "  max_total_uncompressed: 1048576\n"
    )
    db, _peak = _run_with_peak(tmp_path, data_dir, yaml)
    over = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(over) == 1, db.failures
    assert "total slide size exceeded" in over[0][2], over[0][2]


# --- Mammoth .doc: ZIP (misnamed OOXML) must use shared pre-check --------------


def _patch_declared_size(path: Path, member_name: str, over: int) -> None:
    blob = bytearray(path.read_bytes())
    name_b = member_name.encode()
    for sig, size_off, name_len_off, name_off in (
        (b"PK\x03\x04", 22, 26, 30),
        (b"PK\x01\x02", 24, 28, 46),
    ):
        pos = 0
        while True:
            pos = blob.find(sig, pos)
            if pos < 0:
                break
            nlen = struct.unpack_from("<H", blob, pos + name_len_off)[0]
            name = bytes(blob[pos + name_off : pos + name_off + nlen])
            if name == name_b:
                struct.pack_into("<I", blob, pos + size_off, over)
            pos += 4
    path.write_bytes(blob)


def test_mammoth_doc_zip_hostile_member_refused(tmp_path, monkeypatch):
    """Misnamed OOXML .doc must refuse via shared ZIP pre-check before mammoth."""
    from connectors.filesystem_connector import (
        DEFAULT_MAX_DOC_INNER_SIZE,
        _read_text_sample,
    )

    members = _docx_members(tmp_path)
    target = "word/document.xml"
    for m in members:
        if m["name"] == target:
            m["data"] = b"x" * 100
            m["method"] = zipfile.ZIP_STORED
            break
    path = tmp_path / "hostile.doc"
    _build_zip(path, members)
    _patch_declared_size(path, target, DEFAULT_MAX_DOC_INNER_SIZE + 1024 * 1024)

    called = {"n": 0}
    fake = types.ModuleType("mammoth")

    def _extract(_fh: object) -> None:
        called["n"] += 1
        raise RuntimeError("mammoth must not open unchecked ZIP .doc")

    setattr(fake, "extract_raw_text", _extract)
    monkeypatch.setitem(sys.modules, "mammoth", fake)

    barriers: list[tuple[str, str]] = []
    text = _read_text_sample(
        path,
        ".doc",
        500,
        {},
        on_read_barrier=lambda r, d: barriers.append((r, d)),
    )
    assert text == ""
    assert called["n"] == 0, "mammoth must not run after pre-check refuse"
    assert any(r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED for r, _ in barriers), (
        barriers
    )


def test_mammoth_doc_non_zip_still_reaches_mammoth(tmp_path, monkeypatch):
    """Legacy OLE .doc (not ZIP): shared helper allows; mammoth still runs."""
    from connectors.filesystem_connector import _read_text_sample

    called = {"n": 0}
    fake = types.ModuleType("mammoth")

    def _extract(_fh: object) -> types.SimpleNamespace:
        called["n"] += 1
        return types.SimpleNamespace(value=_CPF)

    setattr(fake, "extract_raw_text", _extract)
    monkeypatch.setitem(sys.modules, "mammoth", fake)

    path = tmp_path / "legacy.doc"
    path.write_bytes(b"OLE-not-a-zip")
    barriers: list[tuple[str, str]] = []
    text = _read_text_sample(
        path,
        ".doc",
        500,
        {},
        on_read_barrier=lambda r, d: barriers.append((r, d)),
    )
    assert called["n"] == 1
    assert _CPF in text
    assert barriers == []


@pytest.mark.parametrize("value", [".inf", "-.inf", ".nan"])
def test_loader_non_finite_max_depth_falls_back_to_default(tmp_path, value):
    """A non-finite max_depth must not crash config loading (#2586 item 5)."""
    from config.loader import load_config

    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"targets:\n  - name: fs\n    type: filesystem\n    path: {tmp_path}\n"
        f"file_scan:\n  max_depth: {value}\n",
        encoding="utf-8",
    )
    assert load_config(cfg)["file_scan"]["max_depth"] is None


@pytest.mark.parametrize("ext", [".xls", ".xlsb", ".xlsx", ".xlsm"])
def test_spreadsheet_over_size_ceiling_is_refused_before_pandas(
    tmp_path, monkeypatch, ext
):
    """A file above max_inner_size never reaches read_excel (#2586 item 7)."""
    import pandas as pd

    calls = []
    monkeypatch.setattr(pd, "read_excel", lambda *a, **k: calls.append(a))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / f"big{ext}").write_bytes(os.urandom(1_200_000))
    yaml = f'  extensions: ["{ext}"]\n  max_inner_size: 1048576\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yaml)
    over = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert calls == [], "read_excel ran on an oversized file"
    assert len(over) == 1, db.failures


@pytest.mark.parametrize("ext", [".xlsx", ".xlsm"])
def test_spreadsheet_cap_ignores_a_zip_appended_to_a_non_zip(
    tmp_path, monkeypatch, ext
):
    """pandas sniffs the leading bytes, so the cap must too (#2586)."""
    import pandas as pd

    calls = []
    monkeypatch.setattr(pd, "read_excel", lambda *a, **k: calls.append(a))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    tail = BytesIO()
    with zipfile.ZipFile(tail, "w") as z:
        z.writestr("a.txt", "x")
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + os.urandom(1_200_000)
    (data_dir / f"poly{ext}").write_bytes(ole + tail.getvalue())
    yaml = f'  extensions: ["{ext}"]\n  max_inner_size: 1048576\n'
    db, _peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert calls == [], "read_excel ran on an oversized file"
    assert [f[1] for f in db.failures] == [SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED]


# --- #2592 item 5: real ZIP .xlsx over on-disk max_inner_size, members within ---
# --- the ZIP budgets still reaches pandas.read_excel ---------------------------


def test_xlsx_oversized_on_disk_within_member_budgets_reaches_pandas(
    tmp_path, monkeypatch
):
    """A real ZIP .xlsx whose ON-DISK size exceeds max_inner_size but whose
    members are each within the ZIP per-member budget still reaches
    pandas.read_excel — the on-disk cap applies only to non-ZIP payloads
    (#2592 item 5)."""
    import zipfile as _zipfile

    import pandas as pd
    from openpyxl import Workbook

    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Build a workbook whose compressed on-disk size exceeds 1048576 while every
    # member's UNCOMPRESSED size stays under that same per-member limit.
    wb = Workbook()
    wb.remove(wb.worksheets[0])
    for s in range(16):
        ws = wb.create_sheet(f"sheet{s}")
        for i in range(1000):
            for j in range(12):
                ws.cell(row=i + 1, column=j + 1, value=f"v{s}_{i}_{j}_{i * j}")
    src = data_dir / "big.xlsx"
    wb.save(str(src))

    size = src.stat().st_size
    assert size > 1_048_576, f"test needs on-disk > max_inner_size, got {size}"
    with _zipfile.ZipFile(src) as z:
        for info in z.infolist():
            if not info.is_dir():
                assert info.file_size <= 1_048_576, f"{info.filename}: {info.file_size}"

    calls: list = []
    real_read_excel = pd.read_excel

    def _spy(*args, **kwargs):
        calls.append(args[0])
        return real_read_excel(*args, **kwargs)

    monkeypatch.setattr(pd, "read_excel", _spy)

    yaml = '  extensions: [".xlsx"]\n  max_inner_size: 1048576\n'
    db, peak = _run_with_peak(tmp_path, data_dir, yaml)
    assert peak < _PEAK_LIMIT
    assert any(str(c) == str(src) for c in calls), (
        f"pandas.read_excel was not reached for {src}; failures={db.failures}"
    )
    assert not any(
        r == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED for _, r, _ in db.failures
    ), db.failures


# --- #2592 item 2: ZipCrypto .pptx pre-read bound -------------------------------


def test_b17_pptx_zipcrypto_preread_bound_refuses_before_inflating(
    tmp_path, monkeypatch
):
    """The pre-read bound refuses a deck whose declared slide sizes already
    exceed max_inner_size, without inflating the offending slide (#2592 item 2).
    S10: spy read_zip_member_bounded and assert slide2.xml is never read.
    If the pre-read check is removed, this test must FAIL."""
    import connectors.filesystem_connector as fc_module

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # Two incompressible slides (~700 KB declared each): 700 007 + 700 007 >
    # 1 048 576, while each slide alone stays under the per-member limit.
    # Random hex keeps the expansion ratio under the default ceiling so the
    # ZIP pre-check passes and the ZipCrypto reader's pre-read bound fires.
    members = [
        {
            "name": "ppt/slides/slide1.xml",
            "data": f"<a>{os.urandom(350_000).hex()}</a>".encode(),
            "password": _PW_ZIP.encode(),
        },
        {
            "name": "ppt/slides/slide2.xml",
            "data": f"<b>{os.urandom(350_000).hex()}</b>".encode(),
            "password": _PW_ZIP.encode(),
        },
    ]
    _build_zip(data_dir / "deck.pptx", members)
    yaml = (
        f'  extensions: [".pptx"]\n  file_passwords:\n    ".pptx": "{_PW_ZIP}"\n'
        "  max_inner_size: 1048576\n"
        "  max_total_uncompressed: 1048576\n"
    )

    # S10: Spy on read_zip_member_bounded where the connector looks it up
    calls: list[tuple] = []
    real_read = fc_module.read_zip_member_bounded

    def _spy(z, info, limit, pwd=None, max_dict_size=None):
        calls.append((info.filename, limit))
        return real_read(z, info, limit, pwd, max_dict_size=max_dict_size)

    monkeypatch.setattr(fc_module, "read_zip_member_bounded", _spy)
    # C4 (#2593): the document pre-check (same max_total_uncompressed) would refuse
    # the deck before the ZipCrypto reader; stub it so the pre-read bound is tested.
    monkeypatch.setattr(fc_module, "_check_ooxml_archive_limits", lambda *a, **k: True)

    db, _peak = _run_with_peak(tmp_path, data_dir, yaml)
    over = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert len(over) == 1, db.failures
    assert "total slide size exceeded" in over[0][2]
    projected = 700_007 * 2
    assert f"{projected} > 1048576" in over[0][2], over[0][2]

    # S10: Assert slide2.xml was never passed to read_zip_member_bounded
    read_names = [c[0] for c in calls]
    assert "ppt/slides/slide1.xml" in read_names, "slide1 should have been read"
    assert "ppt/slides/slide2.xml" not in read_names, (
        "slide2.xml must NOT be read by the pre-read bound"
    )


def test_b17_pptx_zipcrypto_remaining_budget_limits_each_read(tmp_path, monkeypatch):
    """D5.29-13: each slide read is capped by the REMAINING total, not part_limit."""
    import connectors.filesystem_connector as fc_module

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # 600 007 + 400 007 = 1 000 014 < 1 048 576: both slides fit the total, so
    # both are read; the second read must be capped at what is left of the total.
    members = [
        {
            "name": "ppt/slides/slide1.xml",
            "data": f"<a>{os.urandom(300_000).hex()}</a>".encode(),
            "password": _PW_ZIP.encode(),
        },
        {
            "name": "ppt/slides/slide2.xml",
            "data": f"<b>{os.urandom(200_000).hex()}</b>".encode(),
            "password": _PW_ZIP.encode(),
        },
    ]
    _build_zip(data_dir / "deck.pptx", members)
    yaml = (
        f'  extensions: [".pptx"]\n  file_passwords:\n    ".pptx": "{_PW_ZIP}"\n'
        "  max_inner_size: 4194304\n"
        "  max_total_uncompressed: 1048576\n"
    )

    calls: list[tuple] = []
    real_read = fc_module.read_zip_member_bounded

    def _spy(z, info, limit, pwd=None, max_dict_size=None):
        calls.append((info.filename, limit))
        return real_read(z, info, limit, pwd, max_dict_size=max_dict_size)

    monkeypatch.setattr(fc_module, "read_zip_member_bounded", _spy)
    monkeypatch.setattr(fc_module, "_check_ooxml_archive_limits", lambda *a, **k: True)

    db, _peak = _run_with_peak(tmp_path, data_dir, yaml)
    over = [
        f for f in db.failures if f[1] == SCAN_FAILURE_REASON_ARCHIVE_BUDGET_EXCEEDED
    ]
    assert not over, db.failures
    assert calls == [
        ("ppt/slides/slide1.xml", 1048576),
        ("ppt/slides/slide2.xml", 1048576 - 600_007),
    ], calls
