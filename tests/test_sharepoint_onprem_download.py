"""On-prem SharePoint requests: timeouts, streaming and the per-file size limit."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from connectors.sharepoint_connector import SharePointConnector
from tests.m365_fake_graph import FakeDB, RegexScanner

CPF = "123.456.789-09"


def _sharepoint(
    name: str, content: bytes, file_scan: dict[str, Any], **extra: Any
) -> tuple[FakeDB, MagicMock]:
    db, session = FakeDB(), MagicMock()

    def get(url: str, **_kw: Any) -> MagicMock:
        resp = MagicMock()
        if "GetFolderByServerRelativeUrl" in url:
            resp.json.return_value = {"d": {"results": [{"Name": name}]}}
        else:
            resp.iter_content.side_effect = lambda chunk_size: (
                content[i : i + chunk_size] for i in range(0, len(content), chunk_size)
            )
        return resp

    session.get.side_effect = get
    target = {
        "name": "t",
        "site_url": "https://127.0.0.1:8443/sites/demo",
        "auth": {"type": "basic"},
        "allow_private_networks": True,
        "file_scan": file_scan,
        **extra,
    }
    with (
        patch("connectors.sharepoint_connector._REQUESTS_NTLM_AVAILABLE", True),
        patch(
            "connectors.url_guard.build_pinned_requests_session", return_value=session
        ),
    ):
        SharePointConnector(target, RegexScanner(), db).run()
    return db, session


def test_sharepoint_requests_use_the_configured_timeouts_and_stream() -> None:
    _, session = _sharepoint(
        "a.txt", b"x", {}, connect_timeout_seconds=3, read_timeout_seconds=7
    )
    calls = session.get.call_args_list
    assert [c.kwargs["timeout"] for c in calls] == [(3.0, 7.0), (3.0, 7.0)]
    assert calls[1].kwargs["stream"] is True
    _, session = _sharepoint("a.txt", b"x", {})
    assert session.get.call_args.kwargs["timeout"] == (25.0, 90.0)


def test_sharepoint_download_above_the_cap_is_recorded_not_scanned() -> None:
    db, _ = _sharepoint("a.txt", CPF.encode() * 10, {}, max_file_bytes=100)
    assert db.failures == [("t", "skipped", "a.txt: file larger than max_file_bytes")]
    assert db.findings == []
    db, _ = _sharepoint("a.txt", CPF.encode(), {}, max_file_bytes=100)
    assert db.failures == []
    assert len(db.findings) == 1
