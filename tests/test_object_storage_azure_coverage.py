"""Azure Blob: one unreadable blob ends only itself, and the listed size is read.

Simulated service only (``httpx.MockTransport``), not tested against a real account.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from connectors.object_storage_azure import AzureBlobDriver
from tests.object_storage_dev_harness import GOOD_IP, Harness
from tests.test_object_storage_azure import (
    ACCOUNT,
    SUFFIX,
    _cfg,
    _synthetic_account_key,
)

CPF_TXT = b"Cliente: CPF 123.456.789-09, ficha 77.\n"


def _blob(name: str, size: int, extra: str = "") -> str:
    # Element names as in the List Blobs response (Content-Length since 2009-09-19).
    return (
        f"<Blob><Name>{name}</Name><Properties>"
        f"<Content-Length>{size}</Content-Length>{extra}</Properties></Blob>"
    )


def _listing(*blobs: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?><EnumerationResults>'
        f"<Blobs>{''.join(blobs)}</Blobs><NextMarker/></EnumerationResults>"
    ).encode()


def _error(code: str) -> bytes:
    return f"<Error><Code>{code}</Code><Message>m</Message></Error>".encode()


def _scan(
    monkeypatch: pytest.MonkeyPatch, bad: httpx.Response, **limits: Any
) -> tuple[Any, list[str]]:
    harness = Harness(monkeypatch)
    harness.dns(f"{ACCOUNT}.blob.{SUFFIX}", GOOD_IP)
    monkeypatch.setenv("DATA_BOAR_DEV_AZ_ACCOUNT", ACCOUNT)
    monkeypatch.setenv("DATA_BOAR_DEV_AZ_KEY", _synthetic_account_key())
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("comp") == "list":
            rows = [_blob(f"p/{n}.txt", len(CPF_TXT)) for n in ("a", "b", "c")]
            return httpx.Response(200, content=_listing(*rows))
        asked.append(request.url.path)
        if request.url.path.endswith("/a.txt"):
            return bad
        return httpx.Response(200, stream=httpx.ByteStream(CPF_TXT))

    target = _cfg(
        prefix="p/",
        auth={
            "account_name_from_env": "DATA_BOAR_DEV_AZ_ACCOUNT",
            "account_key_from_env": "DATA_BOAR_DEV_AZ_KEY",
        },
        **limits,
    )
    return harness.run(httpx.MockTransport(handler), target), asked


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (404, _error("BlobNotFound")),
        (404, b""),
        (409, _error("BlobArchived")),
        (409, b""),
    ],
)
def test_one_unreadable_blob_does_not_end_the_target(status, body, monkeypatch) -> None:
    out, _asked = _scan(monkeypatch, httpx.Response(status, content=body))
    found = {f["path"].rsplit("/", 1)[-1] + f["file_name"] for f in out.db.findings}
    assert len(found) == 2, out.db.failures
    reasons = {reason for _t, reason, _d in out.db.failures}
    assert reasons == {"skipped"}
    assert any("download_failed=1" in d for _t, _r, d in out.db.failures)


def test_missing_container_still_ends_the_target(monkeypatch) -> None:
    bad = httpx.Response(404, content=_error("ContainerNotFound"))
    out, asked = _scan(monkeypatch, bad)
    assert len(asked) == 1
    assert "not_found" in {reason for _t, reason, _d in out.db.failures}


@pytest.mark.parametrize("status", [404, 409])
def test_listing_error_still_ends_the_target(status: int) -> None:
    got = AzureBlobDriver().classify_error(status, {}, b"", during="list")
    assert got.ends_target is True


def test_listed_size_is_read() -> None:
    page = AzureBlobDriver().parse_list(_listing(_blob("a.txt", 51)))
    assert page.entries[0].size == 51


def test_oversized_blob_is_never_requested(monkeypatch) -> None:
    out, asked = _scan(monkeypatch, httpx.Response(200), max_object_bytes=8)
    assert asked == []
    assert any("too_large=3" in d for _t, _r, d in out.db.failures)


def test_size_of_an_encoded_blob_stays_unknown() -> None:
    """The body is decoded on download, so the stored size would never match it."""
    blob = _blob("a.txt", 51, "<Content-Encoding>gzip</Content-Encoding>")
    plain = _blob("b.txt", 7, "<Content-Encoding />")
    page = AzureBlobDriver().parse_list(_listing(blob, plain))
    assert [e.size for e in page.entries] == [None, 7]
