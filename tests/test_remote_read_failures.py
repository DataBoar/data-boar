"""Remote connectors record a file they could not read, naming the remote file (#2618)."""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from docx import Document
from msoffcrypto.format.ooxml import OOXMLFile
from openpyxl import Workbook

from connectors.sharepoint_online_connector import SharePointOnlineConnector
from connectors.smb_connector import SMBConnector
from connectors.webdav_connector import WebDAVConnector
from tests import test_exchange_online_connector as exo
from tests.m365_fake_graph import (
    FakeClock,
    FakeDB,
    FakeGraph,
    RegexScanner,
    TtyStream,
    install_fake_dns,
    make_target,
)
from tests.object_storage_dev_harness import Harness, s3_target
from tests.test_sharepoint_onprem_download import _sharepoint

CPF = "123.456.789-09"
Scan = Callable[[str, bytes, dict[str, Any]], FakeDB]


def _encrypted_xlsx() -> bytes:
    plain, out = BytesIO(), BytesIO()
    Workbook().save(plain)
    OOXMLFile(plain).encrypt("senha-sintetica", out)
    return out.getvalue()


def _docx() -> bytes:
    out = BytesIO()
    doc = Document()
    doc.add_paragraph(CPF)
    doc.save(out)
    assert len(zipfile.ZipFile(out).namelist()) > 2
    return out.getvalue()


def _smb(name: str, content: bytes, file_scan: dict[str, Any]) -> FakeDB:
    db, smb = FakeDB(), MagicMock()
    smb.walk.return_value = [("\\\\127.0.0.1\\corpus", [], [name])]
    smb.open_file.return_value.__enter__.return_value.read.return_value = content
    target = {
        "name": "t",
        "host": "127.0.0.1",
        "share": "corpus",
        "user": "u",
        "pass": "unit-test-only",
        "allow_private_networks": True,
        "file_scan": file_scan,
    }
    with (
        patch("connectors.smb_connector._SMB_AVAILABLE", True),
        patch("connectors.smb_connector.smbclient", smb),
    ):
        SMBConnector(target, RegexScanner(), db).run()
    return db


def _webdav(name: str, content: bytes, file_scan: dict[str, Any]) -> FakeDB:
    db, client = FakeDB(), MagicMock()
    client.list.return_value = [{"path": f"/{name}", "isdir": False, "size": "9"}]
    client.download.side_effect = lambda _r, local: Path(local).write_bytes(content)
    target = {
        "name": "t",
        "base_url": "https://127.0.0.1:4443",
        "allow_private_networks": True,
        "file_scan": file_scan,
    }
    with (
        patch("connectors.webdav_connector._WEBDAV_AVAILABLE", True),
        patch("connectors.webdav_connector.WebDAVClient", return_value=client),
    ):
        WebDAVConnector(target, RegexScanner(), db).run()
    return db


@pytest.fixture(params=["smb", "webdav", "sharepoint", "sharepoint_online", "exchange"])
def scan(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Scan:
    def online(name: str, content: bytes, file_scan: dict[str, Any]) -> FakeDB:
        db, clock = FakeDB(), FakeClock()
        fake = FakeGraph({"DataBoar-Sintetico": {name: content}})
        install_fake_dns(monkeypatch, fake)
        SharePointOnlineConnector(
            make_target(file_scan=file_scan),
            RegexScanner(),
            db,
            _transport=fake.transport,
            _sleep=clock.sleep,
            _monotonic=clock.monotonic,
            _prompt_stream=TtyStream(),
            _interactive=True,
        ).run()
        return db

    def exchange(name: str, content: bytes, file_scan: dict[str, Any]) -> FakeDB:
        creds = exo.make_credentials(tmp_path / "creds")
        mail = exo.MailMessageSpec(body="ok", attachments={name: content})
        fake = exo._mail_tenant(
            monkeypatch, creds, mailboxes={exo.MB1: [(exo.MSG1, mail)]}
        )
        return exo._scan(fake, exo.make_exchange_target(creds, file_scan=file_scan))

    return {
        "smb": _smb,
        "webdav": _webdav,
        "sharepoint": lambda *a: _sharepoint(*a)[0],
        "sharepoint_online": online,
        "exchange": exchange,
    }[request.param]


def test_unreadable_remote_file_is_recorded_by_its_remote_name(scan: Scan) -> None:
    db = scan("folha.xlsx", _encrypted_xlsx(), {})
    assert db.reasons() == ["encrypted_no_password"]
    assert "folha.xlsx" in db.failures[0][2]
    assert "/tmp" not in db.failures[0][2]
    assert db.findings == []


def test_unreadable_remote_sqlite_is_recorded(
    scan: Scan, request: pytest.FixtureRequest
) -> None:
    db = scan("base.db", b"not a database, long enough to be read" * 40, {})
    if "exchange" in request.node.name:
        # Attachments are never opened as databases.
        assert db.failures == []
        return
    assert db.reasons() == ["archive_read_error"]
    assert "base.db: unreadable SQLite file" in db.failures[0][2]


def test_file_scan_limits_reach_the_reader(scan: Scan) -> None:
    db = scan("a.docx", _docx(), {"max_members": 2})
    assert db.reasons() == ["archive_budget_exceeded"]
    assert db.findings == []
    assert [f["pattern_detected"] for f in scan("a.docx", _docx(), {}).findings] == [
        "LGPD_CPF"
    ]


@pytest.mark.parametrize(
    ("name", "content", "file_scan"),
    [
        ("folha.xlsx", _encrypted_xlsx(), {}),
        ("a.docx", _docx(), {"max_members": 2}),
        ("base.db", b"not a database, long enough to be read" * 40, {}),
    ],
)
@pytest.mark.parametrize("names", [False, True])
def test_object_storage_counts_the_object_as_not_scanned(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    content: bytes,
    file_scan: dict[str, Any],
    names: bool,
) -> None:
    h = Harness(monkeypatch)
    fake = h.s3({f"corpus/{name}": content})
    out = h.run(
        fake.transport, s3_target(file_scan=file_scan, report_object_names=names)
    )
    # Names stay out of the failures unless report_object_names is on.
    assert (name in out.db.as_text()) is names
    summary = [d for _, r, d in out.db.failures if r == "skipped"]
    assert len(summary) == 1
    assert "extract_failed=1" in summary[0]
    assert ("extract_failed" in out.db.reasons()) is names
