"""Password-protected ODF (.odt/.ods/.odp) is decrypted in memory and scanned (#2459).

Fixtures in ``tests/fixtures/odf_encrypted/`` were saved with a password by a real
LibreOffice through UNO (``generate_with_libreoffice.py``); text is synthetic only.
"""

from __future__ import annotations

import builtins
import io
import os
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest

from connectors.filesystem_connector import (
    FilesystemConnector,
    _is_odf_encrypted,
    _odf_inflate_bounded,
    _read_password_protected_odf,
    _read_text_sample,
)
from core.archives import (
    SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD,
    SCAN_FAILURE_REASON_WRONG_PASSWORD,
)
from core.scanner import DataScanner

FIXTURES = Path(__file__).parent / "fixtures" / "odf_encrypted"
PASSWORD = "odf-test-pass"
MARKER = "SYNTHETIC ODF CANARY 2459"
DECRYPT_ERROR = "decrypt_error"

AES_FILES = [
    "encrypted_aes256cbc.odt",
    "encrypted_aes256cbc.ods",
    "encrypted_aes256cbc.odp",
]
BLOWFISH_FILE = "encrypted_blowfish.odt"
# ODF 1.4 "encrypted-package" (AES-256-GCM + Argon2id): LibreOffice 24.2+ default.
UNSUPPORTED_FILE = "encrypted_default.odt"
ALL_FILES = [*AES_FILES, BLOWFISH_FILE, UNSUPPORTED_FILE]


def _read(path: Path, passwords: dict[str, str]) -> tuple[str, list[tuple[str, str]]]:
    calls: list[tuple[str, str]] = []
    text = _read_text_sample(
        path,
        path.suffix,
        10_000,
        passwords,
        on_read_barrier=lambda reason, details: calls.append((reason, details)),
    )
    return text, calls


@pytest.mark.parametrize("name", ALL_FILES)
def test_real_libreoffice_odf_is_detected_as_encrypted(name: str) -> None:
    """Real LibreOffice output puts encryption-data on content.xml (text/xml)."""
    assert _is_odf_encrypted(FIXTURES / name) is True


@pytest.mark.parametrize("name", [*AES_FILES, BLOWFISH_FILE])
def test_correct_password_decrypts_and_text_is_scanned(name: str) -> None:
    text, calls = _read(FIXTURES / name, {"default": PASSWORD})
    assert MARKER in text
    assert calls == []


def test_extension_specific_password_key_is_used() -> None:
    text, calls = _read(FIXTURES / "encrypted_aes256cbc.ods", {".ods": PASSWORD})
    assert MARKER in text
    assert calls == []


@pytest.mark.parametrize("name", [*AES_FILES, BLOWFISH_FILE])
def test_wrong_password_records_wrong_password(name: str) -> None:
    text, calls = _read(FIXTURES / name, {"default": "not-the-password"})
    assert text == ""
    assert [c[0] for c in calls] == [SCAN_FAILURE_REASON_WRONG_PASSWORD]
    assert "not-the-password" not in calls[0][1]


@pytest.mark.parametrize("name", [*AES_FILES, BLOWFISH_FILE])
def test_missing_password_records_encrypted_no_password(name: str) -> None:
    text, calls = _read(FIXTURES / name, {})
    assert text == ""
    assert [c[0] for c in calls] == [SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD]


@pytest.mark.parametrize("passwords", [{"default": PASSWORD}, {}])
def test_unsupported_algorithm_records_decrypt_error(
    passwords: dict[str, str],
) -> None:
    """AES-GCM/Argon2id package: failure 'unsupported', with or without password."""
    text, calls = _read(FIXTURES / UNSUPPORTED_FILE, passwords)
    assert text == ""
    assert [c[0] for c in calls] == [DECRYPT_ERROR]
    assert "unsupported" in calls[0][1].lower()
    assert PASSWORD not in calls[0][1]


def _rewrite_manifest(src: Path, dst: Path, old: bytes, new: bytes) -> None:
    """Copy a real fixture, changing one attribute of its manifest only."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "META-INF/manifest.xml":
                assert old in data
                data = data.replace(old, new)
            zout.writestr(info, data)


def test_hostile_iteration_count_is_refused(tmp_path: Path) -> None:
    """A huge PBKDF2 iteration count (CPU DoS) is refused, never run."""
    hostile = tmp_path / "hostile.odt"
    _rewrite_manifest(
        FIXTURES / "encrypted_aes256cbc.odt",
        hostile,
        b'manifest:iteration-count="100000"',
        b'manifest:iteration-count="999999999999"',
    )
    text, calls = _read(hostile, {"default": PASSWORD})
    assert text == ""
    assert [c[0] for c in calls] == [DECRYPT_ERROR]


def test_inflate_is_bounded() -> None:
    bomb = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = bomb.compress(b"\0" * 2_000_000) + bomb.flush()
    with pytest.raises(ValueError):
        _odf_inflate_bounded(data, 1_000_000)
    assert _odf_inflate_bounded(data, 2_000_000) == b"\0" * 2_000_000


def test_helper_returns_none_for_plain_odf(tmp_path: Path) -> None:
    from odf.opendocument import OpenDocumentText
    from odf.text import P

    doc = OpenDocumentText()
    # odfpy creates the office:text element as a runtime attribute.
    getattr(doc, "text").addElement(P(text="plain synthetic"))
    plain = tmp_path / "plain.odt"
    doc.save(str(plain))
    assert _read_password_protected_odf(plain, PASSWORD, 1000, None) is None
    text, calls = _read(plain, {})
    assert "plain synthetic" in text
    assert calls == []


def test_decrypted_content_is_never_written_to_disk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No file is opened for writing and no temp file is created while decrypting."""
    real_open = builtins.open
    real_os_open = os.open
    writes: list[str] = []

    def guarded_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if any(m in mode for m in ("w", "a", "x", "+")):
            writes.append(f"open {file!r} {mode}")
            raise AssertionError("write attempted")
        return real_open(file, mode, *args, **kwargs)

    def guarded_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND):
            writes.append(f"os.open {path!r}")
            raise AssertionError("write attempted")
        return real_os_open(path, flags, *args, **kwargs)

    def no_temp(*args: Any, **kwargs: Any) -> Any:
        writes.append("tempfile")
        raise AssertionError("temp file attempted")

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    for name in (
        "NamedTemporaryFile",
        "TemporaryFile",
        "SpooledTemporaryFile",
        "mkstemp",
        "mkdtemp",
        "TemporaryDirectory",
    ):
        monkeypatch.setattr(tempfile, name, no_temp)

    for name in [*AES_FILES, BLOWFISH_FILE]:
        text = _read_password_protected_odf(FIXTURES / name, PASSWORD, 10_000, None)
        assert text is not None and MARKER in text
    assert writes == []


class _Sink:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str, str]] = []
        self.findings: list[dict[str, Any]] = []

    def save_failure(self, target_name: str, reason: str, details: str) -> None:
        self.failures.append((target_name, reason, details))

    def save_finding(self, *args: Any, **kwargs: Any) -> None:
        self.findings.append(kwargs)


def _run_connector(root: Path, passwords: dict[str, str]) -> _Sink:
    sink = _Sink()
    target = {"name": "FS", "type": "filesystem", "path": str(root), "recursive": True}
    FilesystemConnector(
        target,
        DataScanner(),
        sink,
        extensions=[".odt", ".ods", ".odp"],
        scan_sqlite_as_db=False,
        sample_limit=5000,
        file_passwords=passwords,
    ).run()
    return sink


def _copy_fixtures(dst: Path, names: list[str]) -> None:
    for name in names:
        (dst / name).write_bytes((FIXTURES / name).read_bytes())


def test_connector_finds_pii_inside_encrypted_odf(tmp_path: Path) -> None:
    _copy_fixtures(tmp_path, [*AES_FILES, BLOWFISH_FILE])
    sink = _run_connector(tmp_path, {"default": PASSWORD})
    assert sink.failures == []
    # The CPF only exists inside the encrypted content.xml, never in the name.
    found = {
        f.get("file_name")
        for f in sink.findings
        if "LGPD_CPF" in str(f.get("pattern_detected"))
    }
    assert found == {*AES_FILES, BLOWFISH_FILE}


@pytest.mark.parametrize(
    ("passwords", "name", "reason"),
    [
        ({}, "encrypted_aes256cbc.odt", SCAN_FAILURE_REASON_ENCRYPTED_NO_PASSWORD),
        (
            {"default": "nope"},
            "encrypted_aes256cbc.odt",
            SCAN_FAILURE_REASON_WRONG_PASSWORD,
        ),
        ({"default": PASSWORD}, UNSUPPORTED_FILE, DECRYPT_ERROR),
    ],
)
def test_connector_never_reports_encrypted_odf_as_clean(
    tmp_path: Path, passwords: dict[str, str], name: str, reason: str
) -> None:
    _copy_fixtures(tmp_path, [name])
    sink = _run_connector(tmp_path, passwords)
    assert [f[1] for f in sink.failures] == [reason]
    assert name in sink.failures[0][2]


def _replace_manifest(src: Path, dst: Path, manifest: bytes) -> None:
    """Copy a real fixture, replacing META-INF/manifest.xml entirely."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "META-INF/manifest.xml":
                data = manifest
            zout.writestr(info, data)


@pytest.mark.parametrize(
    "manifest",
    [
        pytest.param(b"<manifest:manifest", id="truncated"),
        pytest.param(b"\x00\xff not xml at all", id="garbage"),
        pytest.param(
            b'<?xml version="1.0"?><!DOCTYPE m [<!ENTITY e "x">]>'
            b"<manifest:manifest xmlns:manifest="
            b'"urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">&e;'
            b"</manifest:manifest>",
            id="dtd-entity",
        ),
    ],
)
@pytest.mark.parametrize("passwords", [{"default": PASSWORD}, {}])
def test_unreadable_manifest_records_failure_never_clean(
    tmp_path: Path, manifest: bytes, passwords: dict[str, str]
) -> None:
    """Encrypted ODF whose manifest cannot be parsed is a scan failure, not clean."""
    broken = tmp_path / "broken.odt"
    _replace_manifest(FIXTURES / "encrypted_aes256cbc.odt", broken, manifest)
    text, calls = _read(broken, passwords)
    assert text == ""
    assert [c[0] for c in calls] == [DECRYPT_ERROR]
    assert "manifest" in calls[0][1].lower()


def test_connector_unreadable_manifest_records_failure(tmp_path: Path) -> None:
    _replace_manifest(
        FIXTURES / "encrypted_aes256cbc.odt", tmp_path / "broken.odt", b"<oops"
    )
    sink = _run_connector(tmp_path, {"default": PASSWORD})
    assert [f[1] for f in sink.failures] == [DECRYPT_ERROR]


@pytest.mark.parametrize("passwords", [{"default": PASSWORD}, {}])
def test_truncated_odf_package_records_failure_never_clean(
    tmp_path: Path, passwords: dict[str, str]
) -> None:
    """A real encrypted ODF cut in half is not a readable ZIP: failure, not clean."""
    truncated = tmp_path / "truncated.odt"
    data = (FIXTURES / "encrypted_aes256cbc.odt").read_bytes()
    truncated.write_bytes(data[: len(data) // 2])
    text, calls = _read(truncated, passwords)
    assert text == ""
    assert [c[0] for c in calls] == [DECRYPT_ERROR]


def test_unreadable_plain_odf_without_manifest_records_failure(
    tmp_path: Path,
) -> None:
    """No manifest (so no declared encryption) and unparsable content: not clean."""
    odd = tmp_path / "odd.odt"
    with zipfile.ZipFile(odd, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr("content.xml", b"\x00\x01 not xml")
    text, calls = _read(odd, {})
    assert text == ""
    assert [c[0] for c in calls] == [DECRYPT_ERROR]


def test_connector_truncated_odf_records_failure(tmp_path: Path) -> None:
    data = (FIXTURES / "encrypted_aes256cbc.odp").read_bytes()
    (tmp_path / "truncated.odp").write_bytes(data[: len(data) // 2])
    sink = _run_connector(tmp_path, {"default": PASSWORD})
    assert [f[1] for f in sink.failures] == [DECRYPT_ERROR]
