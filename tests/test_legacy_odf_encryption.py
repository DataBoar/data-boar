"""ODF 1.1/1.2 per-entry encryption is not decrypted: it must record a failure (#2535).

Fixtures were written by LibreOffice (history: 15e3c010); synthetic content only.
"""

from __future__ import annotations

import shutil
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
