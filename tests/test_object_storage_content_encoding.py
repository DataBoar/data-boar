"""Objects stored with a ``Content-Encoding`` (#2519, seen on MinIO and Garage)."""

from __future__ import annotations

import gzip
import io
import tarfile
import zlib

import pytest

from tests.object_storage_dev_harness import (
    CPF_TXT,
    Harness,
    executive,
    paths,
    s3_target,
)


@pytest.fixture
def h(monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(monkeypatch)


def _tar_gz() -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        info = tarfile.TarInfo("inside.txt")
        info.size = len(CPF_TXT)
        tar.addfile(info, io.BytesIO(CPF_TXT))
    return out.getvalue()


@pytest.mark.parametrize(
    ("body", "encoding"),
    [
        (gzip.compress(CPF_TXT * 5), "gzip"),
        (gzip.compress(CPF_TXT * 5), "GZIP"),
        (gzip.compress(b"nothing here\n") + gzip.compress(CPF_TXT), "gzip"),
        (zlib.compress(CPF_TXT * 5), "deflate"),
        (CPF_TXT, "aws-chunked"),
        (CPF_TXT, "identity"),
    ],
    ids=["gzip", "upper-case", "two-members", "deflate", "aws-chunked", "identity"],
)
def test_encoded_object_is_read(h: Harness, body: bytes, encoding: str) -> None:
    fake = h.s3({"corpus/a.txt": body})
    fake.content_encodings["corpus/a.txt"] = encoding
    out = h.run(fake.transport, s3_target())
    assert len(paths(out.db)) == 1
    assert out.db.failures == []
    assert executive(out.db)["coverage"] == "complete"


@pytest.mark.parametrize(
    ("body", "encoding"),
    [
        (CPF_TXT, "gzip"),
        (gzip.compress(CPF_TXT * 50)[:-20], "gzip"),
        (zlib.compress(CPF_TXT * 50)[:-10], "deflate"),
        (b"\x00\x01compressed", "br"),
    ],
    ids=["not-gzip", "cut", "cut-deflate", "unsupported"],
)
def test_object_that_cannot_be_decoded_does_not_end_the_target(
    h: Harness, body: bytes, encoding: str
) -> None:
    fake = h.s3({"corpus/a.txt": body, "corpus/b.txt": CPF_TXT})
    fake.content_encodings["corpus/a.txt"] = encoding
    out = h.run(fake.transport, s3_target(report_object_names=True))
    assert [p.rsplit("/", 1)[-1] for p in paths(out.db)] == ["b.txt"]
    assert executive(out.db)["not_scanned_by_reason"] == {"extract_failed": 1}
    assert "content encoding" in out.db.details("extract_failed")[0]


def test_archive_labelled_as_gzip_is_still_opened_as_an_archive(h: Harness) -> None:
    """Some upload tools label ``.tar.gz`` this way, although the file is the archive."""
    fake = h.s3({"corpus/pack.tar.gz": _tar_gz()})
    fake.content_encodings["corpus/pack.tar.gz"] = "gzip"
    out = h.run(
        fake.transport,
        s3_target(file_scan={"scan_compressed": True}),
    )
    assert len(paths(out.db)) == 1
    assert executive(out.db)["coverage"] == "complete"


def test_decoded_size_respects_the_object_limit(h: Harness) -> None:
    fake = h.s3({"corpus/a.txt": gzip.compress(b"a" * 5_000_000)})
    fake.content_encodings["corpus/a.txt"] = "gzip"
    out = h.run(fake.transport, s3_target(max_object_bytes=100_000))
    assert paths(out.db) == set()
    assert executive(out.db)["not_scanned_by_reason"] == {"too_large": 1}


def test_stored_size_is_still_checked_for_an_encoded_object(h: Harness) -> None:
    body = gzip.compress(CPF_TXT)
    fake = h.s3({"corpus/a.txt": body})
    fake.content_encodings["corpus/a.txt"] = "gzip"
    fake.lie_size("corpus/a.txt", len(body) + 7, len(body))
    out = h.run(fake.transport, s3_target())
    assert executive(out.db)["not_scanned_by_reason"] == {"size_mismatch": 1}
