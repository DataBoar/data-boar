"""Redis: ACL user on connect and bounded string reads (fakes only)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from connectors import redis_connector
from connectors.redis_connector import RedisConnector
from connectors.url_guard import OPT_IN_KEY


def _connect_kwargs(config: dict[str, Any], *, pooled: bool) -> dict[str, Any]:
    fake_redis = MagicMock()
    pool_cls = MagicMock()
    conn = RedisConnector(
        {"name": "r", "host": "127.0.0.1", OPT_IN_KEY: True, **config},
        MagicMock(),
        MagicMock(),
    )
    with (
        patch.object(redis_connector, "_REDIS_AVAILABLE", True),
        patch.object(redis_connector, "redis", fake_redis),
        patch.object(
            redis_connector, "_RedisConnectionPool", pool_cls if pooled else None
        ),
        patch.object(redis_connector, "_RedisConnection", object if pooled else None),
    ):
        conn.connect()
    return dict((pool_cls if pooled else fake_redis.Redis).call_args.kwargs)


@pytest.mark.parametrize("pooled", [True, False])
@pytest.mark.parametrize("key", ["user", "username"])
def test_configured_acl_user_reaches_the_client(key, pooled):
    kwargs = _connect_kwargs({key: "auditor", "pass": "synthetic"}, pooled=pooled)

    assert kwargs["username"] == "auditor"
    assert kwargs["password"] == "synthetic"


@pytest.mark.parametrize("pooled", [True, False])
def test_no_user_keeps_password_only_auth(pooled):
    assert _connect_kwargs({"pass": "synthetic"}, pooled=pooled)["username"] is None


@pytest.mark.parametrize("pooled", [True, False])
def test_cut_multibyte_text_does_not_abort_decoding(pooled):
    """A byte-range read may end inside a character."""
    assert _connect_kwargs({}, pooled=pooled)["encoding_errors"] == "replace"


def test_string_value_is_read_by_range():
    client = MagicMock()
    client.scan_iter.return_value = iter(["blob"])
    client.type.return_value = "string"
    client.getrange.return_value = "x" * 10
    scanner = MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": "LOW",
        "pattern_detected": "",
    }
    conn = RedisConnector({"name": "r"}, scanner, MagicMock())
    conn._client = client
    with (
        patch.object(redis_connector, "_REDIS_AVAILABLE", True),
        patch.object(conn, "connect"),
    ):
        conn.run()

    client.get.assert_not_called()
    key, start, end = client.getrange.call_args.args
    assert (key, start) == ("blob", 0)
    # Enough bytes for the 500-character preview even with 4-byte characters.
    assert end == 1999
    assert scanner.scan_column.call_args.args == ("blob:value", "x" * 10)
