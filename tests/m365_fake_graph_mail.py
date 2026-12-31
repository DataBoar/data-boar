"""Simulated Graph mail routes for exchange_online connector tests.

Extends ``tests.m365_fake_graph_app_only.FakeTenant`` without editing that module.
Not a real tenant — in-process only behind ``httpx.MockTransport``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

import httpx

from tests.m365_fake_graph import GRAPH_HOST
from tests.m365_fake_graph_app_only import FakeTenant, UserSpec, _json


@dataclass
class MailMessageSpec:
    body: str
    content_type: str = "text"
    attachments: dict[str, bytes] = field(default_factory=dict)


class MailFakeTenant(FakeTenant):
    """App-only tenant with per-user message mailboxes."""

    FORBIDDEN_SELECT = frozenset(
        {
            "subject",
            "from",
            "sender",
            "toRecipients",
            "ccRecipients",
            "bccRecipients",
        }
    )

    def __init__(
        self,
        *args: Any,
        mailboxes: dict[str, list[tuple[str, MailMessageSpec]]] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.mailboxes = mailboxes or {}
        # Outlook mail pages with $skip; other Graph APIs use $skiptoken
        # (learn.microsoft.com/graph/query-parameters#skip).
        self.page_key = "$skip"

    def _graph(self, request: httpx.Request, headers: dict[str, str]) -> httpx.Response:
        if request.method != "GET":
            return super()._graph(request, headers)
        auth = headers.get("authorization", "")
        if not auth or self._access is None or auth != f"Bearer {self._access}":
            return super()._graph(request, headers)

        raw = request.url.raw_path.decode("ascii").split("?", 1)[0]
        query = request.url.query.decode("ascii")
        prefix = "/v1.0"
        if not raw.startswith(prefix + "/"):
            return super()._graph(request, headers)
        rest = raw[len(prefix) :]

        m = re.fullmatch(r"/users/([^/]+)/messages$", rest)
        if m:
            return self._list_messages(request, unquote(m.group(1)))
        m = re.fullmatch(r"/users/([^/]+)/messages/([^/]+)/attachments$", rest)
        if m:
            return self._list_attachments(unquote(m.group(1)), unquote(m.group(2)))
        m = re.fullmatch(
            r"/users/([^/]+)/messages/([^/]+)/attachments/([^/]+)/\$value$", rest
        )
        if m:
            return self._attachment_bytes(
                unquote(m.group(1)), unquote(m.group(2)), unquote(m.group(3))
            )
        if self._violates_mail_select(query):
            self.violations.append(f"forbidden mail $select in query: {query}")
            return _json(403, {"error": {"code": "accessDenied"}})
        return super()._graph(request, headers)

    def _violates_mail_select(self, query: str) -> bool:
        if "$select=" not in query:
            return False
        for part in query.split("&"):
            if part.startswith("$select="):
                fields = {f.strip().lower() for f in part.split("=", 1)[1].split(",")}
                return bool(fields & self.FORBIDDEN_SELECT)
        return False

    def _list_messages(self, request: httpx.Request, mailbox_id: str) -> httpx.Response:
        params = dict(request.url.params)
        allowed = {"$select", "$top", self.page_key}
        if set(params) - allowed:
            self.violations.append(f"messages list called with query: {sorted(params)}")
        if self._violates_mail_select(request.url.query.decode("ascii")):
            self.violations.append("messages list requested forbidden fields")
            return _json(403, {"error": {"code": "accessDenied"}})
        messages = self.mailboxes.get(mailbox_id)
        if messages is None:
            return _json(404, {"error": {"code": "itemNotFound"}})
        offset = int(params.get(self.page_key, "0"))
        page_size = int(params.get("$top", "50"))
        slice_rows = messages[offset : offset + page_size]
        value: list[dict[str, Any]] = []
        for msg_id, spec in slice_rows:
            body: dict[str, Any] = {
                "contentType": spec.content_type,
                "content": spec.body,
            }
            value.append(
                {
                    "id": msg_id,
                    "hasAttachments": bool(spec.attachments),
                    "body": body,
                }
            )
        body: dict[str, Any] = {"value": value}
        if offset + page_size < len(messages):
            body["@odata.nextLink"] = (
                f"https://{GRAPH_HOST}/v1.0/users/{mailbox_id}/messages"
                f"?$select={params.get('$select', '')}&$top={page_size}"
                f"&{self.page_key}={offset + page_size}"
            )
        return _json(200, body)

    def _list_attachments(self, mailbox_id: str, message_id: str) -> httpx.Response:
        spec = self._message_spec(mailbox_id, message_id)
        if spec is None:
            return _json(404, {"error": {"code": "itemNotFound"}})
        value = [
            {
                "id": f"att-{idx}",
                "name": name,
                "size": len(payload),
                "contentType": "application/octet-stream",
            }
            for idx, (name, payload) in enumerate(spec.attachments.items())
        ]
        return _json(200, {"value": value})

    def _attachment_bytes(
        self, mailbox_id: str, message_id: str, attachment_id: str
    ) -> httpx.Response:
        spec = self._message_spec(mailbox_id, message_id)
        if spec is None:
            return _json(404, {"error": {"code": "itemNotFound"}})
        for idx, (name, payload) in enumerate(spec.attachments.items()):
            if attachment_id == f"att-{idx}":
                return httpx.Response(200, content=payload)
        return _json(404, {"error": {"code": "itemNotFound"}})

    def _message_spec(self, mailbox_id: str, message_id: str) -> MailMessageSpec | None:
        for mid, spec in self.mailboxes.get(mailbox_id, []):
            if mid == message_id:
                return spec
        return None


def mailbox_user(enabled: bool = True) -> UserSpec:
    return UserSpec(tree={}, enabled=enabled, has_drive=False)
