"""SMB connector keeps the compound archive suffix (#1447 demo).

Measured on the demo share: ``cadastro.tar.bz2`` was spooled to a temp file named
``*.bz2`` because only ``Path(filename).suffix`` was used, so the archive reader
saw a single bz2 stream instead of a tar archive and the PII inside was silently
missed (no finding, no failure).
"""

from __future__ import annotations

import bz2
import gzip
import io
import tarfile
from unittest.mock import MagicMock, patch

import pytest

from connectors.smb_connector import SMBConnector


class _DB:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str, str]] = []

    def save_failure(self, target_name: str, reason: str, details: str) -> None:
        self.failures.append((target_name, reason, details))

    def save_finding(self, *args, **kwargs) -> None:
        pass


def _tar_bytes() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = b"cpf 123.456.789-09"
        info = tarfile.TarInfo("inner.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _scan_names(filename: str, content: bytes) -> list[str]:
    seen: list[str] = []

    def _capture(**kwargs):
        seen.append(kwargs["archive_path"].name)

    mock_smb = MagicMock()
    mock_smb.walk.return_value = [("\\\\127.0.0.1\\corpus", [], [filename])]
    mock_smb.open_file.return_value.__enter__.return_value.read.return_value = content
    target = {
        "name": "smb-demo",
        "host": "127.0.0.1",
        "port": 4450,
        "share": "corpus",
        "user": "u",
        "pass": "unit-test-only",
        "allow_private_networks": True,
        "file_scan": {"scan_compressed": True},
    }
    with (
        patch("connectors.smb_connector._SMB_AVAILABLE", True),
        patch("connectors.smb_connector.smbclient", mock_smb),
        patch("connectors.smb_connector.scan_archive_at_path", side_effect=_capture),
    ):
        SMBConnector(
            target, scanner=MagicMock(), db_manager=_DB(), extensions=[".txt"]
        ).run()
    return seen


@pytest.mark.parametrize(
    ("filename", "content", "suffix"),
    [
        ("cadastro.tar.bz2", bz2.compress(_tar_bytes()), ".tar.bz2"),
        ("cadastro.tar.gz", gzip.compress(_tar_bytes()), ".tar.gz"),
        ("CADASTRO.TAR.GZ", gzip.compress(_tar_bytes()), ".tar.gz"),
        ("cadastro.tgz", gzip.compress(_tar_bytes()), ".tgz"),
        ("cadastro.zip", b"PK\x05\x06" + b"\0" * 18, ".zip"),
        ("notas.gz", gzip.compress(b"x"), ".gz"),
    ],
    # gzip bytes carry the time of day: as an id they differ in each xdist worker.
    ids=["tar.bz2", "tar.gz", "upper-tar.gz", "tgz", "zip", "gz"],
)
def test_temp_archive_keeps_compound_suffix(filename, content, suffix):
    names = _scan_names(filename, content)
    assert len(names) == 1, names
    assert names[0].endswith(suffix), names


# The config style that failed the real demo (design 2238, D2238-4/D2238-5):
# compound forms listed, the simple ones (.bz2/.gz) deliberately absent.
COMPOUND_ONLY = [".zip", ".tgz", ".tar.bz2", ".tar.gz", ".7z"]


def _scan_names_with_exts(
    filename: str, content: bytes, compressed_extensions: list[str]
) -> tuple[list[str], MagicMock, _DB]:
    """``_scan_names`` with an explicit ``compressed_extensions`` list (#2238)."""
    seen: list[str] = []

    def _capture(**kwargs):
        seen.append(kwargs["archive_path"].name)

    db = _DB()
    mock_smb = MagicMock()
    mock_smb.walk.return_value = [("\\\\127.0.0.1\\corpus", [], [filename])]
    mock_smb.open_file.return_value.__enter__.return_value.read.return_value = content
    target = {
        "name": "smb-demo",
        "host": "127.0.0.1",
        "port": 4450,
        "share": "corpus",
        "user": "u",
        "pass": "unit-test-only",
        "allow_private_networks": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": compressed_extensions,
        },
    }
    with (
        patch("connectors.smb_connector._SMB_AVAILABLE", True),
        patch("connectors.smb_connector.smbclient", mock_smb),
        patch("connectors.smb_connector.scan_archive_at_path", side_effect=_capture),
    ):
        SMBConnector(
            target, scanner=MagicMock(), db_manager=db, extensions=[".txt"]
        ).run()
    return seen, mock_smb, db


@pytest.mark.parametrize(
    ("filename", "content", "suffix"),
    [
        ("cadastro.tgz", gzip.compress(_tar_bytes()), ".tgz"),
        ("cadastro.zip", b"PK\x05\x06" + b"\0" * 18, ".zip"),
    ],
)
def test_D2238_4_compound_only_list_keeps_scanning_the_forms_that_work(
    filename, content, suffix
):
    """D2238-4 (guard): compound-only list — .tgz/.zip keep being scanned once each."""
    seen, mock_smb, db = _scan_names_with_exts(filename, content, COMPOUND_ONLY)
    assert len(seen) == 1 and seen[0].endswith(suffix), seen
    mock_smb.open_file.assert_called_once()
    assert db.failures == [], db.failures


def test_D2238_4_compound_only_list_ignores_simple_gz_in_silence():
    """D2238-4 (guard): .gz outside the list — not downloaded, no finding, no failure."""
    seen, mock_smb, db = _scan_names_with_exts(
        "notas.gz", gzip.compress(b"x"), COMPOUND_ONLY
    )
    assert seen == []
    mock_smb.open_file.assert_not_called()
    assert db.failures == [], db.failures


def test_D2238_5_double_form_list_keeps_the_compound_temp_copy():
    """D2238-5 (guard): .bz2 AND .tar.bz2 listed (demo-local style) — unchanged."""
    seen, _mock_smb, db = _scan_names_with_exts(
        "cadastro.tar.bz2", bz2.compress(_tar_bytes()), [".zip", ".bz2", ".tar.bz2"]
    )
    assert len(seen) == 1 and seen[0].endswith(".tar.bz2"), seen
    assert db.failures == [], db.failures
