"""ODF 1.1/1.2 per-entry encryption is not decrypted: it must record a failure (#2535).

Fixtures were written by LibreOffice (history: 15e3c010); synthetic content only.
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

import pytest

from connectors.filesystem_connector import FilesystemConnector
from core.scanner import DataScanner

FIXTURES = Path(__file__).parent / "fixtures" / "odf_encrypted"
NAMES = [
    "encrypted_aes256cbc.odt",
    "encrypted_aes256cbc.ods",
    "encrypted_aes256cbc.odp",
    "encrypted_blowfish.odt",
]


class _Sink:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str]] = []
        self.findings: list[dict] = []

    def save_failure(self, target_name: str, reason: str, details: str) -> None:
        self.failures.append((reason, details))

    def save_finding(self, *args, **kwargs) -> None:
        self.findings.append(kwargs)


@pytest.mark.parametrize(
    "passwords",
    [{}, {"default": "not-the-password"}, {"default": "odf-test-pass"}],
    ids=["no-password", "wrong-password", "right-password"],
)
@pytest.mark.parametrize("name", NAMES)
def test_legacy_encrypted_odf_always_records_a_failure(
    tmp_path: Path, name: str, passwords: dict[str, str]
) -> None:
    shutil.copy(FIXTURES / name, tmp_path / name)
    sink = _Sink()
    FilesystemConnector(
        {"name": "FS", "type": "filesystem", "path": str(tmp_path)},
        DataScanner(),
        sink,
        extensions=[Path(name).suffix],
        file_passwords=passwords,
    ).run()
    assert [reason for reason, _ in sink.failures] == ["decrypt_error"]
    assert name in sink.failures[0][1]
    # Unread content must never produce a finding (#2646).
    assert sink.findings == []


def _scan(root: Path, suffix: str, **file_scan) -> _Sink:
    sink = _Sink()
    FilesystemConnector(
        {
            "name": "FS",
            "type": "filesystem",
            "path": str(root),
            "file_scan": file_scan,
        },
        DataScanner(),
        sink,
        extensions=[suffix],
    ).run()
    return sink


def test_odf14_without_password_has_no_finding(tmp_path: Path) -> None:
    shutil.copy(FIXTURES / "encrypted_default.odt", tmp_path)
    sink = _scan(tmp_path, ".odt")
    assert [reason for reason, _ in sink.failures] == ["encrypted_no_password"]
    assert sink.findings == []


@pytest.mark.parametrize("name", ["encrypted_blowfish.odt", "encrypted_default.odt"])
def test_encrypted_odf_inside_zip_has_no_finding(tmp_path: Path, name: str) -> None:
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as zf:
        zf.write(FIXTURES / name, name)
    sink = _scan(tmp_path, ".odt", scan_compressed=True)
    assert len(sink.failures) == 1
    assert sink.findings == []


def test_failure_message_describes_the_legacy_layout(tmp_path: Path) -> None:
    """The message described the opposite case: entries that are not encrypted (#2646)."""
    shutil.copy(FIXTURES / NAMES[0], tmp_path / NAMES[0])
    sink = _Sink()
    FilesystemConnector(
        {"name": "FS", "type": "filesystem", "path": str(tmp_path)},
        DataScanner(),
        sink,
        extensions=[".odt"],
    ).run()
    detail = sink.failures[0][1]
    assert "each entry encrypted on its own, ODF 1.0 to 1.3" in detail
    assert "not encrypted per entry" not in detail
