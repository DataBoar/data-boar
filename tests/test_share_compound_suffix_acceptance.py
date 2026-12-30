"""Black-box acceptance tests for the share compound-suffix filter (#2238).

Source: ``docs/desenho/2238.md``, section "Especificação para a aceitação do
QA" — requirement #2238 mapped to case A2238-1 — and the explicit
non-regressions of contract §1. Written before the implementation.

Root cause under test (issue #2238): when a config lists only the compound
form (``.tar.bz2``, without ``.bz2``) — the style the real demo uses — every
share connector still filters archive candidates by the LAST suffix only
(``Path.suffix``), so ``cadastro.tar.bz2`` is silently skipped: no finding, no
failure. The filesystem connector already matches the compound OR the simple
suffix; the four share connectors (SMB, WebDAV, SharePoint on-prem, SharePoint
Online) must honor the same contract.

Black-box rules: each connector is driven only through its public contract
(target config + constructor -> ``run()``) against a fake server at the
protocol boundary (``smbclient``, the WebDAV client, the SharePoint REST
session, the fake Graph). No network (loopback literals only, never dialed),
no real credential, synthetic PII only. The observable is what a client sees:
findings and failures in the database manager, plus whether the download
happened. ``scan_archive_at_path`` runs for real — the expected value is the
finding itself (``archive|member`` naming), not an interception.

Pending marker: the cases marked ``pending(...)`` are
``xfail(strict=True, raises=AssertionError)`` — today the compound-suffixed
file is skipped in silence, so the finding assertions fail for the right
reason. The dev removes each mark when the task lands (a passing marked test
is ``XPASS(strict)`` and fails the run). The guard tests are NOT pending:
they pass today and must keep passing. The full local rehearsal (A2238-1
"ensaio local": containerized demo with the repository config listing only
``.tar.bz2``, ``rehearsal.sh`` over the SMB compressed target) runs with the
PM at stage validation and is recorded on issue #2238; LGPD_CPF plus EMAIL
for ``cadastro.tar.bz2`` on top of the existing tgz/zip/7z findings.
"""

from __future__ import annotations

import tarfile
import zipfile
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from connectors.sharepoint_connector import SharePointConnector
from connectors.sharepoint_online_connector import SharePointOnlineConnector
from connectors.smb_connector import SMBConnector
from connectors.webdav_connector import WebDAVConnector
from tests.m365_fake_graph import (
    FakeDB,
    FakeClock,
    FakeGraph,
    RegexScanner,
    TtyStream,
    install_fake_dns,
    make_target,
)

CPF_TXT = "Cliente cadastrado: CPF 123.456.789-09, ficha 77.\n"
# The config style that failed the real demo: compound forms listed, the
# simple ones (.bz2/.gz) deliberately absent (design D2238-1).
COMPOUND_ONLY = [".zip", ".tgz", ".tar.bz2", ".tar.gz", ".7z"]


def pending(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"2238 pending: {case} (share filter still matches the last suffix only)",
    )


def _tar_bytes(compression: str) -> bytes:
    """Real ``tar.<compression>`` archive holding one synthetic CPF member."""
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode=f"w:{compression}") as tf:
        data = CPF_TXT.encode("utf-8")
        info = tarfile.TarInfo("inner.txt")
        info.size = len(data)
        tf.addfile(info, BytesIO(data))
    return buf.getvalue()


TAR_BZ2 = _tar_bytes("bz2")
TAR_GZ = _tar_bytes("gz")


def _zip_bytes() -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("inner.txt", CPF_TXT)
    return buf.getvalue()


# ----------------------------------------------------------------------------
# Harnesses (one per connector, mirroring the repo's existing mock patterns)
# ----------------------------------------------------------------------------


def _smb_scan(filename: str, content: bytes) -> tuple[FakeDB, MagicMock]:
    """Run SMBConnector against a fake smbclient share (pattern of #1447 tests)."""
    db = FakeDB()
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
            "compressed_extensions": COMPOUND_ONLY,
        },
    }
    with (
        patch("connectors.smb_connector._SMB_AVAILABLE", True),
        patch("connectors.smb_connector.smbclient", mock_smb),
    ):
        SMBConnector(
            target, scanner=RegexScanner(), db_manager=db, extensions=[".txt"]
        ).run()
    return db, mock_smb


def _webdav_scan(
    items: list[dict[str, Any]], content: bytes
) -> tuple[FakeDB, MagicMock]:
    """Run WebDAVConnector against a fake webdav3 client (loopback, never dialed)."""
    db = FakeDB()
    fake_client = MagicMock()
    fake_client.list.return_value = items

    def _write_download(_remote: str, temp_path: str) -> None:
        with open(temp_path, "wb") as handle:
            handle.write(content)

    fake_client.download.side_effect = _write_download
    target = {
        "name": "webdav-demo",
        "base_url": "https://127.0.0.1:4443/dav",
        "user": "u",
        "pass": "unit-test-only",
        "allow_private_networks": True,
        "recursive": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": COMPOUND_ONLY,
        },
    }
    with (
        patch("connectors.webdav_connector._WEBDAV_AVAILABLE", True),
        patch("connectors.webdav_connector.WebDAVClient", return_value=fake_client),
    ):
        WebDAVConnector(
            target, scanner=RegexScanner(), db_manager=db, extensions=[".txt"]
        ).run()
    return db, fake_client


def _sharepoint_scan(
    entries: list[dict[str, Any]], content: bytes
) -> tuple[FakeDB, MagicMock]:
    """Run SharePointConnector (on-prem) against a fake REST session."""
    db = FakeDB()
    session = MagicMock()

    def _get(url: str, **_kw: Any) -> MagicMock:
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if "GetFolderByServerRelativeUrl" in url:
            resp.json.return_value = {"d": {"results": entries}}
        else:
            resp.iter_content.return_value = [content]
        return resp

    session.get.side_effect = _get
    target = {
        "name": "sp-demo",
        "site_url": "https://127.0.0.1:8443/sites/demo",
        "user": "u",
        "pass": "unit-test-only",
        "auth": {"type": "basic"},
        "allow_private_networks": True,
        "file_scan": {
            "scan_compressed": True,
            "compressed_extensions": COMPOUND_ONLY,
        },
    }
    with (
        patch("connectors.sharepoint_connector._REQUESTS_NTLM_AVAILABLE", True),
        patch(
            "connectors.url_guard.build_pinned_requests_session",
            return_value=session,
        ),
    ):
        SharePointConnector(
            target, scanner=RegexScanner(), db_manager=db, extensions=[".txt"]
        ).run()
    return db, session


def _sharepoint_online_scan(
    monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes]
) -> tuple[FakeDB, FakeGraph]:
    """Run SharePointOnlineConnector against the fake Graph (pattern D2206.1-49)."""
    db = FakeDB()
    clock = FakeClock()
    stream = TtyStream()
    fake = FakeGraph({"DataBoar-Sintetico": files})
    install_fake_dns(monkeypatch, fake)
    target = make_target(
        file_scan={
            "scan_compressed": True,
            "compressed_extensions": COMPOUND_ONLY,
        }
    )
    conn = SharePointOnlineConnector(
        target,
        RegexScanner(),
        db,
        _transport=fake.transport,
        _sleep=clock.sleep,
        _monotonic=clock.monotonic,
        _prompt_stream=stream,
        _interactive=True,
    )
    conn.run()
    return db, fake


def _assert_archive_finding(db: FakeDB, archive_name: str) -> None:
    """The client-visible contract: one CPF finding, archive-named, no failure."""
    assert db.findings, f"{archive_name} was silently skipped: no finding, no failure"
    assert [f["file_name"] for f in db.findings] == [f"{archive_name}|inner.txt"]
    assert {f["pattern_detected"] for f in db.findings} == {"LGPD_CPF"}
    assert db.failures == [], db.failures


# ----------------------------------------------------------------------------
# SMB — the connector the real demo measured (issue #2238)
# ----------------------------------------------------------------------------


def test_A2238_1a_smb_tar_bz2_com_sufixo_composto_listado_deixa_achado():
    """A2238-1 (SMB): ``.tar.bz2`` listed as compound cannot be silently skipped."""
    db, mock_smb = _smb_scan("cadastro.tar.bz2", TAR_BZ2)
    mock_smb.open_file.assert_called_once()  # the download happened
    _assert_archive_finding(db, "cadastro.tar.bz2")


def test_A2238_1b_smb_tar_gz_com_sufixo_composto_listado_deixa_achado():
    """A2238-1 (SMB): same for ``.tar.gz`` with no ``.gz`` in the list."""
    db, mock_smb = _smb_scan("cadastro.tar.gz", TAR_GZ)
    mock_smb.open_file.assert_called_once()
    _assert_archive_finding(db, "cadastro.tar.gz")


def test_A2238_1c_smb_tar_bz2_maiusculas_deixa_achado():
    """A2238-1 (SMB): upper-case ``CADASTRO.TAR.BZ2`` matches the same way."""
    db, mock_smb = _smb_scan("CADASTRO.TAR.BZ2", TAR_BZ2)
    mock_smb.open_file.assert_called_once()
    _assert_archive_finding(db, "CADASTRO.TAR.BZ2")


# ----------------------------------------------------------------------------
# The same root cause in the other three share connectors (PM decision DEC-2)
# ----------------------------------------------------------------------------


def test_A2238_1d_webdav_tar_bz2_com_sufixo_composto_listado_deixa_achado():
    """A2238-1 (WebDAV): compound-suffix candidate is downloaded and archived."""
    db, fake_client = _webdav_scan(
        [
            {
                "name": None,
                "size": "123",
                "isdir": False,
                "path": "/dav/cadastro.tar.bz2",
            }
        ],
        TAR_BZ2,
    )
    fake_client.download.assert_called_once()
    _assert_archive_finding(db, "cadastro.tar.bz2")


def test_A2238_1e_sharepoint_onprem_tar_bz2_deixa_achado():
    """A2238-1 (SharePoint on-prem): same over the ``results`` loop."""
    db, session = _sharepoint_scan(
        [
            {
                "Name": "cadastro.tar.bz2",
                "ServerRelativeUrl": "/sites/demo/Shared Documents/cadastro.tar.bz2",
            }
        ],
        TAR_BZ2,
    )
    assert session.get.call_count == 2  # list + download
    _assert_archive_finding(db, "cadastro.tar.bz2")


def test_A2238_1f_sharepoint_online_tar_bz2_deixa_achado(monkeypatch):
    """A2238-1 (SharePoint Online): same through the fake Graph reader."""
    db, fake = _sharepoint_online_scan(monkeypatch, {"pacote.tar.bz2": TAR_BZ2})
    assert any(str(r.url).endswith("/content") for r in fake.requests), (
        "the item was never downloaded"
    )
    _assert_archive_finding(db, "pacote.tar.bz2")


# ----------------------------------------------------------------------------
# Guards — pass today and must keep passing (contract §1 non-regressions)
# ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("cadastro.tgz", TAR_GZ),
        ("cadastro.zip", _zip_bytes()),
    ],
    ids=["tgz", "zip"],
)
def test_guard_2238_smb_formas_que_funcionam_continuam_deixando_achado(
    filename, content
):
    """A2238-1 non-regression: the archive forms that already work keep working."""
    db, mock_smb = _smb_scan(filename, content)
    mock_smb.open_file.assert_called_once()
    _assert_archive_finding(db, filename)


def test_guard_2238_smb_sufixo_fora_das_listas_continua_ignorado_em_silencio():
    """A2238-1 non-regression: config exclusion still holds (no finding, no failure)."""
    db, mock_smb = _smb_scan("dados.rar", b"Rar!\x1a\x07\x00not-really")
    mock_smb.open_file.assert_not_called()
    assert db.findings == []
    assert db.failures == []
