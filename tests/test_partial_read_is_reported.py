"""A partial read is always reported (#2731 object storage, #2732 Redis)."""

from __future__ import annotations

import io
import zipfile
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from connectors import redis_connector
from connectors.redis_connector import RedisConnector
from tests.object_storage_dev_harness import (
    CPF_TXT,
    Harness,
    executive,
    paths,
    s3_target,
)


def _zip(*members: tuple[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as package:
        for name, data in members:
            package.writestr(name, data)
    return out.getvalue()


def _one_damaged_member() -> bytes:
    body = _zip(("good.txt", CPF_TXT), ("bad.txt", b"damaged-member-content"))
    return body.replace(b"damaged-member-content", b"DAMAGED-member-content", 1)


@pytest.mark.parametrize(
    ("name", "body", "findings"),
    [
        ("cut.zip", _zip(("a.txt", CPF_TXT))[:60], 0),
        ("member.zip", _one_damaged_member(), 1),
        ("not-a-zip.zip", b"plain bytes, no archive here", 0),
        ("not-a-tar.tar", b"plain bytes, no archive here", 0),
    ],
    ids=["cut", "damaged-member", "not-a-zip", "not-a-tar"],
)
def test_archive_not_fully_read_does_not_count_as_scanned(
    monkeypatch: pytest.MonkeyPatch, name: str, body: bytes, findings: int
) -> None:
    h = Harness(monkeypatch)
    fake = h.s3({f"corpus/{name}": body, "corpus/ok.zip": _zip(("b.txt", CPF_TXT))})
    target = s3_target(file_scan={"scan_compressed": True}, report_object_names=True)
    out = h.run(fake.transport, target)
    summary = executive(out.db)
    assert summary["coverage"] != "complete"
    assert summary["objects_scanned"] == 1
    assert summary["not_scanned_by_reason"] == {"extract_failed": 1}
    assert name in out.db.details("extract_failed")[0]
    # What was found before the damage, and in the other object, is kept.
    assert sum(name in path for path in paths(out.db)) == findings
    assert any("ok.zip" in path for path in paths(out.db))


class _Redis:
    """The few commands the connector uses, over plain Python values."""

    def __init__(self, data: dict[str, Any], scan: list[str] | None = None) -> None:
        self.data, self.scan = data, scan or list(data)

    def scan_iter(self, count: int) -> Any:
        return iter(self.scan)

    def type(self, key: str) -> str:
        kinds = {str: "string", dict: "hash", list: "list", set: "set", tuple: "zset"}
        return "stream" if key.startswith("st") else kinds[type(self.data[key])]

    def getrange(self, key: str, start: int, end: int) -> str:
        raw = self.data[key].encode()[start : end + 1]
        return raw.decode(errors="replace")

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        return list(self.data[key])[start : end + 1]

    zrange = lrange

    def hscan(self, key: str, cursor: int, count: int) -> tuple[int, dict[str, str]]:
        return 0, self.data[key]

    def sscan(self, key: str, cursor: int, count: int) -> tuple[int, list[str]]:
        return 0, sorted(self.data[key])

    def xrange(self, key: str, count: int) -> list[tuple[str, dict[str, str]]]:
        return [(str(i), {"f": v}) for i, v in enumerate(self.data[key][:count])]


def _limits(
    data: dict[str, Any],
    *,
    keys: int = 100,
    values: int = 100,
    scan: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Details of each ``limit_reached``, and the keys that were examined."""
    scanner, db = MagicMock(), MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": "LOW",
        "pattern_detected": "",
    }
    conn = RedisConnector(
        {"name": "r"}, scanner, db, sample_limit=keys, value_sample_limit=values
    )
    conn._client = _Redis(data, scan)
    with (
        patch.object(redis_connector, "_REDIS_AVAILABLE", True),
        patch.object(conn, "connect"),
        patch.object(conn, "_save_inventory_snapshot"),
        patch.object(conn, "_save_crypto_controls_audit"),
        patch.object(conn, "close"),
    ):
        conn.run()
    failures = [c.args[1:] for c in db.save_failure.call_args_list]
    assert {reason for reason, _ in failures} <= {"limit_reached"}, failures
    names = [c.args[0] for c in scanner.scan_column.call_args_list]
    return [d for _, d in failures], [n for n in names if not n.endswith(":value")]


@pytest.mark.parametrize(("total", "reported"), [(4, 0), (5, 0), (6, 1)])
def test_redis_says_when_it_stops_at_the_key_limit(total: int, reported: int) -> None:
    details, examined = _limits({f"k{i}": "v" for i in range(total)}, keys=5)
    assert len(examined) == min(total, 5)
    assert len(details) == reported
    if reported:
        assert "file_scan.sample_limit (5)" in details[0]


def test_redis_key_listed_twice_by_scan_is_one_key() -> None:
    """SCAN may return the same key more than once."""
    details, examined = _limits({"a": "v", "b": "v"}, keys=2, scan=["a", "a", "b", "b"])
    assert examined == ["a", "b"]
    assert details == []


def test_redis_says_when_keys_had_no_value_read() -> None:
    details, _ = _limits({f"k{i}": "v" for i in range(5)}, values=3)
    assert len(details) == 1
    assert "2 keys without their value read" in details[0]


@pytest.mark.parametrize(
    ("whole", "cut"),
    [
        ("x" * 500, "x" * 501),
        ("\U0001f600" * 499, "\U0001f600" * 501),
        ({"a": "1", "b": "2"}, {"a": "1", "b": "2", "c": "3"}),
        (["1", "2"], ["1", "2", "3"]),
        ({"1", "2"}, {"1", "2", "3"}),
        (("1", "2"), ("1", "2", "3")),
        (["y" * 200, "y" * 200], ["y" * 300, "y" * 300]),
    ],
    ids=["string", "4-byte", "hash", "list", "set", "zset", "long-items"],
)
def test_redis_says_when_a_value_was_read_in_part(whole: Any, cut: Any) -> None:
    assert _limits({"k": whole}, values=2)[0] == []
    details, _ = _limits({"k": cut}, values=2)
    assert len(details) == 1
    assert "1 keys with only part of their value read" in details[0]


def test_redis_says_when_a_stream_was_read_in_part() -> None:
    assert _limits({"st": ["1", "2"]}, values=2)[0] == []
    assert len(_limits({"st": ["1", "2", "3"]}, values=2)[0]) == 1
