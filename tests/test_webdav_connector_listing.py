"""WebDAV listing against the response shape of the real ``webdavclient3``.

The library is an optional extra, so ``_LibraryShapedClient`` copies the parser of
webdavclient3 3.14.7 (``WebDavXmlUtils.parse_get_list_info_response`` and the
self-entry filter of ``Client.list``) and feeds it PROPFIND XML.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import quote, unquote, urlsplit

from connectors.webdav_connector import WebDAVConnector
from tests.m365_fake_graph import FakeDB, RegexScanner

CPF_TXT = "Cliente: CPF 123.456.789-09\n"


class ListingRefused(Exception):
    """Same surface as webdav3.exceptions.ResponseErrorCode (code + body in str)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"Request failed with code {code} and message: SECRET-BODY")
        self.code = code


def _propfind_xml(entries: list[tuple[str, int | None]]) -> str:
    rows = []
    for href, size in entries:
        kind = "<d:collection/>" if size is None else ""
        length = (
            "" if size is None else f"<d:getcontentlength>{size}</d:getcontentlength>"
        )
        rows.append(
            f"<d:response><d:href>{quote(href)}</d:href><d:propstat><d:prop>"
            f"{length}<d:resourcetype>{kind}</d:resourcetype>"
            "</d:prop></d:propstat></d:response>"
        )
    return f'<d:multistatus xmlns:d="DAV:">{"".join(rows)}</d:multistatus>'


def _parse(content: str) -> list[dict[str, Any]]:
    find = {
        "created": ".//{DAV:}creationdate",
        "name": ".//{DAV:}displayname",
        "size": ".//{DAV:}getcontentlength",
        "modified": ".//{DAV:}getlastmodified",
        "etag": ".//{DAV:}getetag",
        "content_type": ".//{DAV:}getcontenttype",
    }
    infos = []
    for response in ET.fromstring(content).findall(".//{DAV:}response"):
        info: dict[str, Any] = {k: response.findtext(v) for k, v in find.items()}
        info["isdir"] = len(response.findall(".//{DAV:}collection")) > 0
        info["path"] = unquote(urlsplit(response.findtext("{DAV:}href")).path)
        infos.append(info)
    return infos


class _LibraryShapedClient:
    def __init__(
        self, base: str, files: dict[str, str], refused: dict[str, int] | None = None
    ) -> None:
        self.base = base
        self.files = files
        self.refused = refused or {}
        self.downloads: list[str] = []

    def list(self, remote_path: str, get_info: bool = False) -> list[dict[str, Any]]:
        assert get_info
        folder = remote_path.strip("/")
        if folder in self.refused:
            raise ListingRefused(self.refused[folder])
        prefix = f"{folder}/" if folder else ""
        entries: dict[str, int | None] = {f"{self.base}/{prefix}": None}
        for name, content in self.files.items():
            if not name.startswith(prefix):
                continue
            head, sep, _ = name[len(prefix) :].partition("/")
            href = f"{self.base}/{prefix}{head}{sep}"
            entries[href] = None if sep else len(content)
        # The library compares with a path that lacks the base_url path.
        own = f"/{prefix}".strip("/")
        return [
            i
            for i in _parse(_propfind_xml(list(entries.items())))
            if i["path"].strip("/") != own
        ]

    def download(self, remote_path: str, local_path: str) -> None:
        self.downloads.append(remote_path)
        Path(local_path).write_text(self.files[remote_path], encoding="utf-8")


def _scan(client: _LibraryShapedClient, **target: Any) -> FakeDB:
    db = FakeDB()
    config = {
        "name": "dav",
        "base_url": f"https://127.0.0.1:4443{client.base}",
        "allow_private_networks": True,
        **target,
    }
    with (
        patch("connectors.webdav_connector._WEBDAV_AVAILABLE", True),
        patch("connectors.webdav_connector.WebDAVClient", return_value=client),
    ):
        WebDAVConnector(config, RegexScanner(), db, extensions=[".txt"]).run()
    return db


def test_recursive_scan_reads_files_in_the_library_response_shape() -> None:
    client = _LibraryShapedClient("", {"a.txt": CPF_TXT, "sub/ficha b.txt": CPF_TXT})
    db = _scan(client)
    assert sorted(client.downloads) == ["a.txt", "sub/ficha b.txt"]
    assert sorted(f["path"] for f in db.findings) == ["a.txt", "sub/ficha b.txt"]
    assert db.failures == []


def test_base_url_path_is_not_listed_as_its_own_subfolder() -> None:
    client = _LibraryShapedClient("/dav", {"a.txt": CPF_TXT, "sub/b.txt": CPF_TXT})
    db = _scan(client)
    assert sorted(client.downloads) == ["a.txt", "sub/b.txt"]
    assert db.failures == []


def test_target_path_is_not_prefixed_twice() -> None:
    client = _LibraryShapedClient("", {"docs/a.txt": CPF_TXT, "x.txt": CPF_TXT})
    _scan(client, path="docs")
    assert client.downloads == ["docs/a.txt"]


def test_non_recursive_scan_reads_only_the_top_folder() -> None:
    client = _LibraryShapedClient("", {"docs/a.txt": CPF_TXT, "docs/s/b.txt": CPF_TXT})
    _scan(client, path="docs", recursive=False)
    assert client.downloads == ["docs/a.txt"]


def test_refused_root_listing_is_a_failure_without_the_response_body() -> None:
    db = _scan(_LibraryShapedClient("", {"a.txt": CPF_TXT}, refused={"": 401}))
    assert db.reasons() == ["auth_failed"]
    assert "401" in db.failures[0][2]
    assert "SECRET-BODY" not in db.as_text()


def test_refused_subfolder_is_a_failure_and_the_rest_is_scanned() -> None:
    client = _LibraryShapedClient(
        "", {"bad/a.txt": CPF_TXT, "ok/b.txt": CPF_TXT}, refused={"bad": 500}
    )
    db = _scan(client)
    assert client.downloads == ["ok/b.txt"]
    assert db.reasons() == ["unreachable"]
    assert "bad" in db.failures[0][2]
