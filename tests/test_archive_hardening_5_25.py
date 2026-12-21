"""Unit tests for the 5.25 archive-hardening items (docs/desenho/5.25.md, issue #2586).

Tests D5.25-1 through D5.25-11, as specified in the design document. Their purpose
is to pin the behaviour before the product changes are made.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from connectors.filesystem_connector import (
    _read_password_protected_odf14,
)
from core.archives import (
    ZipMemberCrcMismatch,
    ZipMemberWrongPassword,
    classify_zip_member_read_failure,
)
from tests.acceptance.archives_hardening._odf14 import build_odf14_encrypted_odt
from tests.acceptance.archives_hardening._zipcrypto import (
    build_zip,
    INVALID_DEFLATE_STREAM,
)

_CPF = "CPF 529.982.247-25"
_PASSWORD = "odf-test-pass-5253"

# ---------------------------------------------------------------------------
# D5.25-1 / D5.25-2: OOXML pre-check with many members
# ---------------------------------------------------------------------------


def _build_xlsx_with_n_members(path: Path, extra_members: int) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheets><sheet name="S1" sheetId="1" r:id="rId1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></sheets>'
            "</workbook>",
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>{_CPF}</t></is></c></row></sheetData>'
            "</worksheet>",
        )
        for i in range(extra_members):
            z.writestr(f"xl/media/image{i}.bin", b"x")


def _scan_xlsx(tmp_path: Path, extra_members: int, yaml_extra: str) -> tuple:
    from tests.test_blockers_fix_round4 import _run_from_config
    import pandas as pd

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "big.xlsx"
    _build_xlsx_with_n_members(path, extra_members)

    calls: list = []
    real_read_excel = pd.read_excel

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return real_read_excel(*args, **kwargs)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(pd, "read_excel", spy)
    yaml = f'  extensions: [".xlsx"]\n{yaml_extra}'
    db = _run_from_config(tmp_path, data_dir, yaml)
    return db, calls


def test_D5_25_1_xlsx_1500_members_exceeds_budget_and_skips_read_excel(tmp_path):
    """A .xlsx with 1500 members records archive_budget_exceeded and never reaches pandas.read_excel."""
    db, calls = _scan_xlsx(tmp_path, extra_members=1495, yaml_extra="")
    assert calls == [], (
        "pandas.read_excel must not be called when the budget is exceeded"
    )
    assert any(
        reason == "archive_budget_exceeded" and "max_members" in (details or "")
        for _t, reason, details in db.failures
    ), f"Expected a max_members archive_budget_exceeded failure; got {db.failures}"
    assert not any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        f"Expected no finding when the file was rejected; got {db.findings}"
    )


def test_D5_25_2_xlsx_1500_members_with_raised_max_members_finds_cpf(tmp_path):
    """The same file with file_scan.max_members: 2000 no longer records a failure and yields the CPF."""
    db, _calls = _scan_xlsx(
        tmp_path, extra_members=1495, yaml_extra="  max_members: 2000\n"
    )
    assert not any(
        reason == "archive_budget_exceeded" for _t, reason, _d in db.failures
    ), f"Expected no archive_budget_exceeded failure; got {db.failures}"
    assert any(f.get("pattern_detected") == "LGPD_CPF" for f in db.findings), (
        f"Expected the planted CPF to be found; got {db.findings}"
    )


# ---------------------------------------------------------------------------
# D5.25-3 / D5.25-4 / D5.25-5: ODF 1.4 reader member handling
# ---------------------------------------------------------------------------


def _odf14_call(
    path: Path,
    password: str,
    *,
    max_inner_size: int | None = None,
    max_members: int | None = None,
    max_total_uncompressed: int | None = None,
    max_expansion_ratio: float | int | None = None,
) -> tuple[str, list[tuple[str, str]]]:
    barriers: list[tuple[str, str]] = []
    text = _read_password_protected_odf14(
        path,
        password,
        1000,
        lambda reason, detail: barriers.append((reason, detail)),
        max_inner_size=max_inner_size,
        max_members=max_members,
        max_total_uncompressed=max_total_uncompressed,
        max_expansion_ratio=max_expansion_ratio,
    )
    assert text is not None, "the fixture is not an ODF 1.4 encrypted package"
    return text, barriers


def test_D5_25_3_odf14_encrypted_corrupt_sibling_member_yields_archive_read_error_and_content(
    tmp_path,
):
    data = tmp_path / "data"
    data.mkdir()
    build_odf14_encrypted_odt(
        data / "secret.odt",
        marker=_CPF,
        password=_PASSWORD,
        extra_invalid_deflate_member="Thumbnails/thumbnail.png",
    )
    text, barriers = _odf14_call(data / "secret.odt", _PASSWORD)
    assert _CPF in text, f"Expected the document marker to be readable; got {text!r}"
    archive_errors = [
        (reason, detail)
        for reason, detail in barriers
        if reason == "archive_read_error"
    ]
    assert len(archive_errors) == 1, (
        f"Expected exactly one archive_read_error; got {archive_errors}"
    )
    assert "Thumbnails/thumbnail.png" in archive_errors[0][1], archive_errors
    assert not any(reason == "decrypt_error" for reason, _ in barriers), (
        f"Expected no decrypt_error; got {barriers}"
    )


def test_D5_25_4_odf14_encrypted_package_corrupted_yields_decrypt_error(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    # The outer encrypted-package member is an undecodable DEFLATE stream, so the
    # outer read aborts with decrypt_error "unreadable ODF 1.4 package".
    path = data / "secret.odt"
    members = [
        {"name": "mimetype", "data": b"application/vnd.oasis.opendocument.text"},
        {"name": "META-INF/manifest.xml", "data": b"<manifest/>"},
        {
            "name": "encrypted-package",
            "raw": INVALID_DEFLATE_STREAM,
            "compress_type": 8,
            "declared_size": 4,
        },
    ]
    build_zip(path, members)
    text, barriers = _odf14_call(path, _PASSWORD)
    assert text == ""
    assert any(
        reason == "decrypt_error" and "unreadable ODF 1.4 package" in detail
        for reason, detail in barriers
    ), f"Expected an unreadable ODF 1.4 package decrypt_error; got {barriers}"


def test_D5_25_5_odf14_decrypted_inner_corrupt_member_records_archive_read_error(
    tmp_path,
):
    data = tmp_path / "data"
    data.mkdir()
    # Build an ODF 1.4 whose *inner* decrypted package contains a corrupted
    # member (Thumbnails/thumbnail.png). The content.xml is still readable.
    path = data / "secret.odt"
    _build_odf14_with_inner_corruption(path, marker=_CPF, password=_PASSWORD)
    text, barriers = _odf14_call(path, _PASSWORD)
    assert _CPF in text, f"Expected the document marker to be readable; got {text!r}"
    archive_errors = [
        detail for reason, detail in barriers if reason == "archive_read_error"
    ]
    assert any(
        "decrypted" in d and "Thumbnails/thumbnail.png" in d for d in archive_errors
    ), (
        f"Expected an archive_read_error citing the inner corrupted member; got {barriers}"
    )


def _build_odf14_with_inner_corruption(
    path: Path, *, marker: str, password: str
) -> None:
    """Write an ODF 1.4 encrypted .odt whose decrypted inner package has a corrupt member."""
    import base64
    import hashlib
    import random
    import zlib

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

    inner_zip = path.with_suffix(".inner")
    inner_members = [
        {"name": "mimetype", "data": b"application/vnd.oasis.opendocument.text"},
        {
            "name": "content.xml",
            "data": (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.3">\n'
                "  <office:body><office:text>"
                f"<text:p>{marker}</text:p>\n"
                "  </office:text></office:body>\n"
                "</office:document-content>\n"
            ).encode(),
        },
        {
            "name": "META-INF/manifest.xml",
            "data": (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
                'manifest:version="1.3">\n'
                '  <manifest:file-entry manifest:full-path="/" manifest:version="1.3"\n'
                '   manifest:media-type="application/vnd.oasis.opendocument.text"/>\n'
                '  <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>\n'
                "</manifest:manifest>\n"
            ).encode(),
        },
        {
            "name": "Thumbnails/thumbnail.png",
            "raw": INVALID_DEFLATE_STREAM,
            "compress_type": zlib.DEFLATED,
            "declared_size": 64,
        },
    ]
    build_zip(inner_zip, inner_members)
    plain_package = inner_zip.read_bytes()

    compressor = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
    packed = compressor.compress(plain_package) + compressor.flush()

    rng = random.Random(20250525)
    salt = rng.randbytes(16)
    iv = rng.randbytes(12)
    start_key = hashlib.sha256(password.encode("utf-8")).digest()
    key = Argon2id(
        salt=salt, length=32, iterations=3, lanes=4, memory_cost=65536
    ).derive(start_key)
    ciphertext = AESGCM(key).encrypt(iv, packed, None)

    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<manifest:manifest xmlns:manifest="
        '"urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.4" '
        'xmlns:loext="urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0">\n'
        ' <manifest:file-entry manifest:full-path="encrypted-package" '
        'manifest:media-type="application/vnd.oasis.opendocument.text" '
        f'manifest:size="{len(plain_package)}">\n'
        "  <manifest:encryption-data>\n"
        "   <manifest:algorithm manifest:algorithm-name="
        '"http://www.w3.org/2009/xmlenc11#aes256-gcm" '
        f'manifest:initialisation-vector="{base64.b64encode(iv).decode()}"/>\n'
        "   <manifest:start-key-generation "
        'manifest:start-key-generation-name="http://www.w3.org/2001/04/xmlenc#sha256" '
        'manifest:key-size="32"/>\n'
        "   <manifest:key-derivation manifest:key-derivation-name="
        '"urn:org:documentfoundation:names:experimental:office:manifest:argon2id" '
        'loext:argon2-iterations="3" loext:argon2-memory="65536" '
        'loext:argon2-lanes="4" '
        f'manifest:salt="{base64.b64encode(salt).decode()}" manifest:key-size="32"/>\n'
        "  </manifest:encryption-data>\n"
        " </manifest:file-entry>\n"
        "</manifest:manifest>\n"
    ).encode("utf-8")

    members = [
        {"name": "mimetype", "data": b"application/vnd.oasis.opendocument.text"},
        {"name": "encrypted-package", "data": ciphertext},
        {"name": "META-INF/manifest.xml", "data": manifest},
    ]
    build_zip(path, members)
    inner_zip.unlink()


# ---------------------------------------------------------------------------
# D5.25-6 / D5.25-7: classification by exception type
# ---------------------------------------------------------------------------


def test_D5_25_6_classify_wrong_password_or_crc_with_password_yields_wrong_password():
    assert (
        classify_zip_member_read_failure(
            ZipMemberWrongPassword("Bad password for file 'x'"),
            encrypted=True,
            password_provided=True,
        )
        == "wrong_password"
    )
    assert (
        classify_zip_member_read_failure(
            ZipMemberCrcMismatch("Bad CRC-32 for file 'x'"),
            encrypted=True,
            password_provided=True,
        )
        == "wrong_password"
    )


def test_D5_25_7_classify_plain_runtime_error_yields_archive_read_error():
    assert (
        classify_zip_member_read_failure(
            RuntimeError("Bad password for file 'x'"),
            encrypted=True,
            password_provided=True,
        )
        == "archive_read_error"
    )


# ---------------------------------------------------------------------------
# D5.25-8: ZipCrypto end to end (classification by exception type)
# ---------------------------------------------------------------------------


def _scan_zip_reasons(zip_path: Path, password: str | None) -> list[str]:
    from unittest.mock import MagicMock

    from connectors.filesystem_connector import scan_archive_at_path
    from tests.test_archives_scan_failures import _DummyDB

    db = _DummyDB()
    scanner = MagicMock()
    scanner.scan_file_content.return_value = None
    scan_archive_at_path(
        archive_path=zip_path,
        archive_display_name=zip_path.name,
        target_name="T",
        path_display=str(zip_path.parent),
        scanner=scanner,
        db_manager=db,
        extensions={".txt"},
        max_inner_size=1_000_000,
        file_passwords={".zip": password} if password else {},
        file_sample_max_chars=5000,
    )
    return [f[1] for f in db.failures]


def test_D5_25_8_zipcrypto_wrong_password_yields_wrong_password(tmp_path):
    from tests.test_blockers_fix_round4 import _build_zip

    path = tmp_path / "locked.zip"
    _build_zip(
        path,
        [
            {
                "name": "inner.txt",
                "data": b"hello",
                "method": zipfile.ZIP_STORED,
                "password": b"right",
            }
        ],
    )
    assert "wrong_password" in _scan_zip_reasons(path, "wrong")


def test_D5_25_8_zipcrypto_right_password_tampered_crc_yields_wrong_password(tmp_path):
    from tests.test_blockers_fix_round4 import _build_zip

    path = tmp_path / "locked.zip"
    _build_zip(
        path,
        [
            {
                "name": "inner.txt",
                "data": b"hello",
                "method": zipfile.ZIP_STORED,
                "password": b"right",
                "raw_payload": b"HELLO",
            }
        ],
    )
    # ZipCrypto cannot tell a wrong password from a bad CRC: same as before this task.
    assert "wrong_password" in _scan_zip_reasons(path, "right")


def test_D5_25_8_plain_member_tampered_crc_yields_archive_read_error(tmp_path):
    from tests.test_blockers_fix_round4 import _build_zip

    path = tmp_path / "plain.zip"
    _build_zip(
        path,
        [
            {
                "name": "inner.txt",
                "data": b"hello",
                "method": zipfile.ZIP_STORED,
                "raw_payload": b"HELLO",
            }
        ],
    )
    reasons = _scan_zip_reasons(path, None)
    assert "archive_read_error" in reasons
    assert "wrong_password" not in reasons


# ---------------------------------------------------------------------------
# D5.25-9 / D5.25-10 / D5.25-11: ODF 1.4 ceilings follow the configuration downward only
# ---------------------------------------------------------------------------


def _odf14_with_declared_package(path: Path, declared_size: int) -> None:
    build_zip(
        path,
        [
            {"name": "mimetype", "data": b"application/vnd.oasis.opendocument.text"},
            {"name": "META-INF/manifest.xml", "data": b"<manifest/>"},
            {
                "name": "encrypted-package",
                "raw": b"\x00",
                "compress_type": 0,
                "declared_size": declared_size,
            },
        ],
    )


def test_D5_25_9_odf14_max_inner_size_lowers_encrypted_package_ceiling_without_argon2(
    tmp_path, monkeypatch
):
    import cryptography.hazmat.primitives.kdf.argon2 as argon2_module

    argon2_calls: list[int] = []
    monkeypatch.setattr(
        argon2_module, "Argon2id", lambda *a, **k: argon2_calls.append(1)
    )
    path = tmp_path / "big.odt"
    _odf14_with_declared_package(path, 2 * 1024 * 1024)
    text, barriers = _odf14_call(path, _PASSWORD, max_inner_size=1048576)
    assert text == ""
    assert any(
        reason == "decrypt_error" and "exceeds limit 1048576" in detail
        for reason, detail in barriers
    ), barriers
    assert argon2_calls == []


def test_D5_25_10_odf14_max_inner_size_never_raises_the_64_mib_ceiling(tmp_path):
    path = tmp_path / "huge.odt"
    _odf14_with_declared_package(path, 65 * 1024 * 1024)
    text, barriers = _odf14_call(path, _PASSWORD, max_inner_size=524288000)
    assert text == ""
    assert any(
        reason == "decrypt_error" and "exceeds limit 67108864" in detail
        for reason, detail in barriers
    ), barriers


def test_D5_25_11_odf14_max_total_uncompressed_bounds_the_decrypted_package(tmp_path):
    path = tmp_path / "inflated.odt"
    build_odf14_encrypted_odt(
        path, marker=_CPF, password=_PASSWORD, pad_chars=2 * 1024 * 1024
    )
    text, barriers = _odf14_call(path, _PASSWORD, max_total_uncompressed=1048576)
    assert _CPF not in text
    assert any(reason == "archive_budget_exceeded" for reason, _ in barriers), barriers
