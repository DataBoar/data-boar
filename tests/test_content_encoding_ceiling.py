"""Ceiling on the decoded size of objects stored with a ``Content-Encoding``.

The archive budgets of ``file_scan`` (``max_total_uncompressed`` and
``max_expansion_ratio``) also apply here, so there is always a ceiling, even with
``max_object_bytes: unlimited``.
"""

from __future__ import annotations

import gzip
import os
import zlib
from collections.abc import Callable
from typing import Any

import pytest

from tests.object_storage_dev_harness import (
    CPF_TXT,
    Harness,
    Outcome,
    connector_module,
    executive,
    paths,
    s3_target,
)

# The lowest max_total_uncompressed that the clamp accepts.
MIN_TOTAL = 1_000_000
ENCODERS = [
    pytest.param(gzip.compress, "gzip", id="gzip"),
    pytest.param(zlib.compress, "deflate", id="deflate"),
]


@pytest.fixture
def h(monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(monkeypatch)


def _run(h: Harness, body: bytes, encoding: str, **target: Any) -> Outcome:
    """Scan the encoded object and a plain one that comes after it."""
    fake = h.s3({"corpus/a.txt": body, "corpus/b.txt": CPF_TXT})
    fake.content_encodings["corpus/a.txt"] = encoding
    return h.run(fake.transport, s3_target(report_object_names=True, **target))


def _assert_refused(out: Outcome, limit: str) -> None:
    assert [p.rsplit("/", 1)[-1] for p in paths(out.db)] == ["b.txt"]
    row = executive(out.db)
    assert row["not_scanned_by_reason"] == {"too_large": 1}
    assert row["objects_scanned"] == 1
    assert row["coverage"] == "partial"
    assert any(limit in d for d in out.db.details("too_large")), out.db.failures


@pytest.mark.parametrize(("encode", "encoding"), ENCODERS)
@pytest.mark.parametrize("object_limit", ["unlimited", 50_000_000])
def test_total_budget_applies(
    h: Harness,
    encode: Callable[[bytes], bytes],
    encoding: str,
    object_limit: int | str,
) -> None:
    out = _run(
        h,
        encode(CPF_TXT + b"a" * MIN_TOTAL),
        encoding,
        max_object_bytes=object_limit,
        file_scan={"max_total_uncompressed": MIN_TOTAL, "max_expansion_ratio": 10_000},
    )
    _assert_refused(out, "max_total_uncompressed")


@pytest.mark.parametrize(("encode", "encoding"), ENCODERS)
@pytest.mark.parametrize("object_limit", ["unlimited", 50_000_000])
def test_ratio_budget_applies(
    h: Harness,
    encode: Callable[[bytes], bytes],
    encoding: str,
    object_limit: int | str,
) -> None:
    out = _run(
        h,
        encode(CPF_TXT + b"a" * MIN_TOTAL),
        encoding,
        max_object_bytes=object_limit,
        file_scan={"max_expansion_ratio": 2},
    )
    _assert_refused(out, "max_expansion_ratio")


@pytest.mark.parametrize("file_scan", [{}, {"max_expansion_ratio": float("inf")}])
def test_default_ratio_applies_without_configuration(
    h: Harness, file_scan: dict[str, Any]
) -> None:
    out = _run(
        h,
        gzip.compress(CPF_TXT + b"a" * 2_000_000),
        "gzip",
        max_object_bytes="unlimited",
        file_scan=file_scan,
    )
    _assert_refused(out, "max_expansion_ratio")


def test_default_total_applies_without_configuration(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default is 1 GB, so it is lowered here to keep the body small."""
    import connectors.filesystem_connector as fs

    monkeypatch.setattr(fs, "DEFAULT_MAX_TOTAL_UNCOMPRESSED", MIN_TOTAL)
    out = _run(
        h,
        gzip.compress(CPF_TXT + b"a" * MIN_TOTAL),
        "gzip",
        max_object_bytes="unlimited",
        file_scan={"max_expansion_ratio": 10_000},
    )
    _assert_refused(out, "max_total_uncompressed")


@pytest.mark.parametrize(("encode", "encoding"), ENCODERS)
def test_decoding_stops_at_the_ceiling(
    h: Harness,
    monkeypatch: pytest.MonkeyPatch,
    encode: Callable[[bytes], bytes],
    encoding: str,
) -> None:
    mod = connector_module()
    produced: list[int] = []
    real_gzip, real_inflate = gzip.GzipFile.read, mod._inflate

    def gzip_read(self: gzip.GzipFile, size: int | None = -1) -> bytes:
        data = real_gzip(self, size)
        produced.append(len(data))
        return data

    def inflate(source: Any) -> Any:
        for chunk in real_inflate(source):
            produced.append(len(chunk))
            yield chunk

    body = encode(b"a" * 5_000_000)
    monkeypatch.setattr(gzip.GzipFile, "read", gzip_read)
    monkeypatch.setattr(mod, "_inflate", inflate)
    made = h.spy_mkdtemp()
    out = _run(
        h,
        body,
        encoding,
        max_object_bytes="unlimited",
        file_scan={"max_total_uncompressed": MIN_TOTAL, "max_expansion_ratio": 10_000},
    )
    _assert_refused(out, "max_total_uncompressed")
    assert MIN_TOTAL < sum(produced) <= MIN_TOTAL + mod._DECODE_CHUNK
    assert made and not any(os.path.exists(d) for d in made)


@pytest.mark.parametrize(("encode", "encoding"), ENCODERS)
def test_small_repetitive_text_is_read_with_the_defaults(
    h: Harness, encode: Callable[[bytes], bytes], encoding: str
) -> None:
    out = _run(h, encode(CPF_TXT * 200), encoding, max_object_bytes="unlimited")
    assert len(paths(out.db)) == 2
    assert out.db.details("too_large") == []
    assert executive(out.db)["objects_scanned"] == 2


@pytest.mark.parametrize(("encode", "encoding"), ENCODERS)
def test_one_repeated_line_is_read_with_the_defaults(
    h: Harness, encode: Callable[[bytes], bytes], encoding: str
) -> None:
    text = CPF_TXT * 1000
    body = encode(text)
    assert len(text) > 200 * len(body), "the body must be over the default ratio"
    out = _run(h, body, encoding)
    assert len(paths(out.db)) == 2
    assert executive(out.db)["coverage"] == "complete"


@pytest.mark.parametrize(("extra", "read"), [(0, True), (1, False)])
def test_ratio_applies_only_above_the_floor(h: Harness, extra: int, read: bool) -> None:
    text = CPF_TXT.ljust(MIN_TOTAL + extra, b"a")
    out = _run(h, gzip.compress(text), "gzip", file_scan={"max_expansion_ratio": 1})
    if read:
        assert len(paths(out.db)) == 2
        assert executive(out.db)["coverage"] == "complete"
    else:
        _assert_refused(out, "max_expansion_ratio")


def test_the_lowest_limit_is_the_one_named(h: Harness) -> None:
    out = _run(
        h,
        gzip.compress(CPF_TXT * 50),
        "gzip",
        max_object_bytes=1000,
        file_scan={"max_expansion_ratio": 100},
    )
    _assert_refused(out, "max_object_bytes")
