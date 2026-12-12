"""ASGI cap on request body bytes (Content-Length and chunked transfer)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

# JSON/config and scan-start bodies: bound memory before the framework parses them.
MAX_REQUEST_BODY_BYTES = 1_000_000  # 1 MB global limit
REQUEST_BODY_TOO_LARGE_DETAIL = "Request body too large. Maximum size is 1 MB."

# Per-path overrides: path -> max bytes (e.g. /scan-text allows 10 MB)
MAX_BYTES_BY_PATH = {
    "/scan-text": 10 * 1024 * 1024,  # 10 MB for pre-LLM text scan
}

_SCOPE = dict[str, Any]
_Receive = Callable[[], Awaitable[dict[str, Any]]]
_Send = Callable[[dict[str, Any]], Awaitable[None]]


def _content_length(scope: _SCOPE) -> int | None:
    for key, value in scope.get("headers") or []:
        if key.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def send_413(send: _Send, detail: str | None = None) -> None:
    """Emit HTTP 413 JSON matching the historic dashboard error body."""
    message = detail or REQUEST_BODY_TOO_LARGE_DETAIL
    payload = ('{"detail":"' + message + '"}').encode("ascii")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class RequestBodySizeLimitMiddleware:
    """
    Outermost ASGI gate: reject bodies over ``max_bytes``.

    ``Content-Length`` over the cap returns 413 without calling the app.
    Chunked (or missing length) requests accumulate real ``http.request``
    bytes and abort at the same cap so Starlette never buffers an unbounded body.

    Supports per-path overrides via ``MAX_BYTES_BY_PATH`` (e.g. /scan-text 10 MB).
    The /scan-text override is only applied when api.scan_text is enabled.
    """

    def __init__(
        self,
        app: Callable[..., Awaitable[None]],
        max_bytes: int = MAX_REQUEST_BODY_BYTES,
        scan_text_enabled: Callable[[], bool] = lambda: False,
    ):
        self.app = app
        self.max_bytes = max_bytes
        self._scan_text_enabled = scan_text_enabled

    def _get_limit_for_path(self, path: str) -> int:
        """Return the body limit for the given path, falling back to global default.

        The /scan-text override is only applied when api.scan_text is enabled.
        """
        if path == "/scan-text":
            if self._scan_text_enabled():
                return MAX_BYTES_BY_PATH.get(path, self.max_bytes)
            # When disabled, use global default (1 MB)
            return self.max_bytes
        return MAX_BYTES_BY_PATH.get(path, self.max_bytes)

    async def __call__(self, scope: _SCOPE, receive: _Receive, send: _Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        limit = self._get_limit_for_path(path)

        # Custom 413 message for /scan-text when override applies
        detail = None
        if path == "/scan-text" and self._scan_text_enabled():
            detail = "Request body too large. Maximum size is 10 MB."

        declared = _content_length(scope)
        if declared is not None and declared > limit:
            await send_413(send, detail)
            return

        received = 0
        oversized = False
        response_started = False

        async def limited_receive() -> dict[str, Any]:
            nonlocal received, oversized
            if oversized:
                return {"type": "http.disconnect"}
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    oversized = True
                    # Do not raise: Starlette maps receive errors to HTTP 400.
                    return {"type": "http.disconnect"}
            return message

        async def gated_send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if oversized:
                if (
                    message.get("type") == "http.response.start"
                    and not response_started
                ):
                    response_started = True
                    # Use appropriate detail message
                    detail = None
                    if path == "/scan-text" and self._scan_text_enabled():
                        detail = "Request body too large. Maximum size is 10 MB."
                    await send_413(send, detail)
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        await self.app(scope, limited_receive, gated_send)
        if oversized and not response_started:
            detail = None
            if path == "/scan-text" and self._scan_text_enabled():
                detail = "Request body too large. Maximum size is 10 MB."
            await send_413(send, detail)
