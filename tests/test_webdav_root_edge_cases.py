"""WebDAV answers with one single folder: an empty root, or a root with one subfolder?

Two servers send the same answer: one with an empty root mounted under another path,
and one that leaves the listed folder out and has a single subfolder. The first must
record no failure. The second must be read, or must record a failure.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest

from connectors.webdav_connector import WebDAVConnector
from tests.m365_fake_graph import FakeDB, RegexScanner
from tests.test_webdav_connector_listing import (
    CPF_TXT,
    ListingRefused,
    _LibraryShapedClient,
    _propfind_xml,
    _scan,
)


class _Client(_LibraryShapedClient):
    """Adds ``info`` of the library and a server that leaves the listed folder out."""

    def __init__(
        self, *args: Any, omits_self: bool = False, info_code: int = 0, **kw: Any
    ) -> None:
        super().__init__(*args, **kw)
        self.omits_self = omits_self
        self.info_code = info_code

    def list(self, remote_path: str, get_info: bool = False) -> list[dict[str, Any]]:
        own = f"{self.server_base}/{remote_path}".strip("/")
        return [
            item
            for item in super().list(remote_path, get_info)
            if not (self.omits_self and item["path"].strip("/") == own)
        ]

    def info(self, remote_path: str) -> dict[str, Any]:
        """Like the library: fail unless the answer names the requested path."""
        if self.info_code:
            raise ListingRefused(self.info_code)
        if self.omits_self or self.server_base != self.base:
            raise ListingRefused(404)
        return {"name": remote_path}


@pytest.mark.parametrize("target", [{}, {"recursive": False}])
@pytest.mark.parametrize(
    ("public", "server"),
    [("", "/dav"), ("", "/remote.php/dav/user"), ("/files", "/dav"), ("/a", "/a/b")],
)
def test_empty_root_under_another_path_is_not_a_failure(
    public: str, server: str, target: dict[str, Any]
) -> None:
    client = _Client(public, {}, server_base=server)
    db = _scan(client, **target)
    assert client.downloads == []
    assert db.failures == []


@pytest.mark.parametrize("target", [{}, {"path": "docs"}])
@pytest.mark.parametrize(
    ("public", "server"),
    [("/files", "/remote.php/dav/user"), ("", "/dav"), ("", ""), ("/dav", "/dav")],
)
def test_single_subfolder_is_read_when_the_server_leaves_the_root_out(
    public: str, server: str, target: dict[str, str]
) -> None:
    files = {"docs/sub/a.txt": CPF_TXT, "docs/sub/deep/b.txt": CPF_TXT}
    client = _Client(public, files, server_base=server, omits_self=True)
    db = _scan(client, **target)
    assert sorted(client.downloads) == sorted(files)
    assert db.failures == []


@pytest.mark.parametrize("code", [403, 500])
def test_single_subfolder_that_is_refused_is_a_failure(code: int) -> None:
    client = _Client(
        "/files",
        {"docs/a.txt": CPF_TXT},
        refused={"docs": code},
        server_base="/dav",
        omits_self=True,
    )
    db = _scan(client)
    assert len(db.failures) == 1
    assert "/docs:" in db.failures[0][2]


@pytest.mark.parametrize("info_code", [0, 500])
def test_listed_subfolder_answered_as_not_found_is_a_failure(info_code: int) -> None:
    """The root has the expected path, or cannot be asked: do not call it empty."""
    client = _Client(
        "", {"docs/a.txt": CPF_TXT}, refused={"docs": 404}, info_code=info_code
    )
    db = _scan(client)
    assert len(db.failures) == 1
    assert "/docs:" in db.failures[0][2]


def test_missing_folder_below_the_single_subfolder_is_a_failure() -> None:
    client = _Client(
        "/files",
        {"docs/gone/a.txt": CPF_TXT, "docs/b.txt": CPF_TXT},
        refused={"docs/gone": 404},
        server_base="/dav",
        omits_self=True,
    )
    db = _scan(client)
    assert client.downloads == ["docs/b.txt"]
    assert len(db.failures) == 1
    assert "/docs/gone:" in db.failures[0][2]


# The same cases with the real library, against a small local server.

Serve = Callable[..., str]


@pytest.fixture
def serve() -> Iterator[Serve]:
    pytest.importorskip("webdav3.client")
    servers: list[ThreadingHTTPServer] = []

    def start(
        files: dict[str, str],
        *,
        mount: str,
        omits_self: bool = False,
        head_status: int = 200,
        get_status: int = 200,
        cut_short: bool = False,
        page: tuple[int, str] | None = None,
    ) -> str:
        """*page*: status and body of every listing, whatever the folder."""
        tree = _LibraryShapedClient("", files)

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, body: str = "") -> None:
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def do_HEAD(self) -> None:
                self._send(head_status)

            def do_GET(self) -> None:
                text = files[unquote(self.path).strip("/")]
                if not cut_short:
                    self._send(get_status, text)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(text) + 100))
                self.end_headers()
                self.wfile.write(text.encode())

            def do_PROPFIND(self) -> None:
                if page:
                    self._send(*page)
                    return
                path = unquote(self.path).strip("/")
                own = f"{mount}/{path}".rstrip("/")
                if path in files:
                    self._send(207, _propfind_xml([(own, len(files[path]))]))
                    return
                try:
                    items = tree.list(path, get_info=True)
                except ListingRefused as exc:
                    self._send(exc.code)
                    return
                entries: list[tuple[str, int | None]] = [
                    (mount + i["path"], None if i["isdir"] else int(i["size"]))
                    for i in items
                ]
                if not omits_self:
                    entries.insert(0, (f"{own}/", None))
                self._send(207, _propfind_xml(entries))

            def log_message(self, format: str, *args: Any) -> None:
                """Keep the test output clean."""

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _scan_url(url: str) -> FakeDB:
    db = FakeDB()
    config = {"name": "dav", "base_url": url, "allow_private_networks": True}
    WebDAVConnector(config, RegexScanner(), db, extensions=[".txt"]).run()
    return db


def test_library_is_available_when_warnings_are_errors(tmp_path: Path) -> None:
    """The library has invalid escapes, which Python reports only when it compiles it."""
    pytest.importorskip("webdav3.client")
    code = "import connectors.webdav_connector as w; print(w._WEBDAV_AVAILABLE)"
    done = subprocess.run(
        [sys.executable, "-W", "error::SyntaxWarning", "-c", code],
        env={**os.environ, "PYTHONPYCACHEPREFIX": str(tmp_path)},
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.stdout.strip() == "True", done.stderr


def test_real_library_empty_root_under_another_path(serve: Serve) -> None:
    db = _scan_url(serve({}, mount="/dav"))
    assert db.failures == []
    assert db.findings == []


def test_real_library_reads_the_single_subfolder(serve: Serve) -> None:
    db = _scan_url(
        serve({"docs/a.txt": CPF_TXT}, mount="/remote.php/dav", omits_self=True)
    )
    assert [f["path"] for f in db.findings] == ["docs/a.txt"]
    assert db.failures == []


def test_real_library_server_without_head_is_read(serve: Serve) -> None:
    """A refused HEAD must not look like a folder that does not exist."""
    db = _scan_url(serve({"docs/a.txt": CPF_TXT}, mount="", head_status=404))
    assert [f["path"] for f in db.findings] == ["docs/a.txt"]
    assert db.failures == []


def test_real_library_reads_every_folder_under_a_rewritten_path(serve: Serve) -> None:
    names = [
        "a.txt",
        "docs/b.txt",
        "docs/sub/c.txt",
        "Ações 2026/ficha nº 1 #2 50%.txt",
    ]
    db = _scan_url(serve(dict.fromkeys(names, CPF_TXT), mount="/remote.php/dav"))
    assert sorted(f["path"] for f in db.findings) == sorted(names)
    assert db.failures == []


@pytest.mark.parametrize("status", [204, 404, 500])
def test_real_library_refused_download_is_a_failure(serve: Serve, status: int) -> None:
    db = _scan_url(serve({"a.txt": CPF_TXT}, mount="/dav", get_status=status))
    assert db.findings == []
    assert len(db.failures) == 1
    assert db.failures[0][2].startswith("a.txt:")
    assert "123.456" not in db.as_text()


def test_real_library_refused_download_hides_the_response_body(serve: Serve) -> None:
    db = _scan_url(serve({"a.txt": CPF_TXT}, mount="", get_status=500))
    assert [f[2] for f in db.failures] == ["a.txt: HTTP 500"]


def test_real_library_download_cut_short_is_not_scanned(serve: Serve) -> None:
    db = _scan_url(serve({"a.txt": CPF_TXT}, mount="/dav", cut_short=True))
    assert db.findings == []
    assert len(db.failures) == 1
    assert db.failures[0][2].startswith("a.txt:")


@pytest.mark.parametrize("status", [200, 207])
@pytest.mark.parametrize(
    "body",
    [
        "<!DOCTYPE html><html><body>Login SECRET-BODY<br></body></html>",
        "<html><body>Login SECRET-BODY</body></html>",
        "",
        '<d:multistatus xmlns:d="DAV:"/>',
    ],
    ids=["html", "html-valid-xml", "no-body", "no-entry"],
)
def test_real_library_root_answer_without_entries_is_one_failure(
    serve: Serve, status: int, body: str
) -> None:
    db = _scan_url(serve({}, mount="", page=(status, body)))
    assert db.reasons() == ["error"]
    assert "not a WebDAV listing" in db.failures[0][2]
    assert "SECRET-BODY" not in db.as_text()


def test_real_library_empty_folders_are_not_failures(serve: Serve) -> None:
    """The library hides the entry of the listed folder, so its list is empty too."""
    assert _scan_url(serve({}, mount="")).failures == []
    assert _scan_url(serve({"empty/": "", "b/": ""}, mount="")).failures == []
