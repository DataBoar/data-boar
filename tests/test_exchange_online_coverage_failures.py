"""``exchange_online``: what is not read is recorded, and one bad item ends only itself.

Simulated tenant only (``tests/m365_fake_graph_mail.py``), not tested against a real tenant.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from connectors.exchange_online_connector import (
    ExchangeOnlineConnector,
    message_location,
)
from tests.m365_fake_graph import GRAPH_HOST, FakeClock, FakeDB, RegexScanner
from tests.m365_fake_graph_app_only import Credentials, make_credentials
from tests.m365_fake_graph_mail import MailFakeTenant, MailMessageSpec, mailbox_user
from tests.test_exchange_online_connector import (
    CLEAN_TXT,
    CPF_TXT,
    MB1,
    MB2,
    MSG1,
    _mail_tenant,
    make_exchange_target,
)

MB3 = "33333333-0000-4000-8000-000000000003"
MB4 = "44444444-0000-4000-8000-000000000004"
MSG2 = "msg-0002"
Intercept = Callable[[httpx.Request], "httpx.Response | None"]


@pytest.fixture
def creds(tmp_path: Path) -> Credentials:
    return make_credentials(tmp_path / "creds")


def _target(creds: Credentials, *mailboxes: str, **messages: int) -> dict[str, Any]:
    target = make_exchange_target(creds)
    target["mailboxes"]["mailbox_ids"] = list(mailboxes or (MB1,))
    target["messages"].update(messages)
    return target


def _run(
    fake: MailFakeTenant,
    target: dict[str, Any],
    intercept: Intercept = lambda _request: None,
    *,
    clock: FakeClock | None = None,
    scanner: Any = None,
) -> FakeDB:
    def handler(request: httpx.Request) -> httpx.Response:
        resp = intercept(request)
        return fake.transport.handle_request(request) if resp is None else resp

    db, clock = FakeDB(), clock or FakeClock()
    ExchangeOnlineConnector(
        target,
        scanner or RegexScanner(),
        db,
        _transport=httpx.MockTransport(handler),
        _sleep=clock.sleep,
        _monotonic=clock.monotonic,
    ).run()
    return db


def _reasons(db: FakeDB) -> list[str]:
    return [reason for _target, reason, _detail in db.failures]


def _paths(db: FakeDB) -> set[str]:
    return {f["path"] for f in db.findings}


def _cpf_mails(count: int) -> list[tuple[str, MailMessageSpec]]:
    return [(f"msg-{i}", MailMessageSpec(body=CPF_TXT)) for i in range(count)]


def _with_attachments(**files: bytes) -> list[tuple[str, MailMessageSpec]]:
    named = {name.replace("_", "."): data for name, data in files.items()}
    return [(MSG1, MailMessageSpec(body=CLEAN_TXT, attachments=named))]


# -- message listing (page limit, next link) ----------------------------------


def test_page_limit_is_recorded_as_partial_coverage(creds, monkeypatch) -> None:
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: _cpf_mails(3)})
    db = _run(fake, _target(creds, page_size=1, max_pages_per_mailbox=2))
    assert len(db.findings) == 2
    assert _reasons(db) == ["limit_reached"]
    assert MB1 in db.failures[0][2]
    assert "messages.max_pages_per_mailbox" in db.failures[0][2]


def test_mailbox_that_ends_on_the_last_allowed_page_is_complete(
    creds, monkeypatch
) -> None:
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: _cpf_mails(2)})
    db = _run(fake, _target(creds, page_size=1, max_pages_per_mailbox=2))
    assert len(db.findings) == 2
    assert db.failures == []


@pytest.mark.parametrize(
    "body",
    [
        {"value": [], "@odata.nextLink": "https://evil.example/v1.0/users/x/messages"},
        {"unexpected": True},
    ],
    ids=["foreign-next-link", "no-value-list"],
)
def test_unusable_message_listing_is_recorded(body, creds, monkeypatch) -> None:
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: _cpf_mails(1)})
    db = _run(
        fake,
        _target(creds),
        lambda r: (
            httpx.Response(200, json=body) if r.url.path.endswith("/messages") else None
        ),
    )
    assert _reasons(db) == ["scope_violation"]
    assert MB1 in db.failures[0][2]


# -- one mailbox or message does not end the target ---------------------------


def test_missing_mailbox_does_not_end_the_target(creds, monkeypatch) -> None:
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB2: _cpf_mails(1)},
        users={MB1: mailbox_user(), MB2: mailbox_user()},
    )
    db = _run(fake, _target(creds, MB1, MB2))
    assert _paths(db) == {message_location(MB2, "msg-0")}
    assert _reasons(db) == ["permission_denied"]
    assert MB1 in db.failures[0][2]


def test_failed_attachment_listing_does_not_end_the_mailbox(creds, monkeypatch) -> None:
    mails = [*_with_attachments(a_txt=b"x"), (MSG2, MailMessageSpec(body=CPF_TXT))]
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: mails})
    db = _run(
        fake,
        _target(creds),
        lambda r: httpx.Response(403) if r.url.path.endswith("/attachments") else None,
    )
    assert _paths(db) == {message_location(MB1, MSG2)}
    assert _reasons(db) == ["permission_denied"]


def test_unresponsive_service_still_ends_the_target(creds, monkeypatch) -> None:
    ids = (MB1, MB2, MB3, MB4)
    fake = _mail_tenant(monkeypatch, creds, mailboxes={m: _cpf_mails(1) for m in ids})
    asked: list[str] = []

    def down(request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith("/messages"):
            return None
        asked.append(request.url.path)
        return httpx.Response(500)

    target = _target(creds, *ids)
    target["mailboxes"]["include_disabled"] = True
    db = _run(fake, target, down)
    assert _reasons(db) == ["unreachable"] * 3
    assert not any(MB4 in path for path in asked)


# -- access token --------------------------------------------------------------


def test_rejected_token_is_renewed_and_the_scan_goes_on(creds, monkeypatch) -> None:
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: _cpf_mails(2)})
    fake._expire_after = 0  # the account check is the first plain Graph call
    db = _run(fake, _target(creds, page_size=1))
    assert len(db.findings) == 2
    assert db.failures == []
    assert len(fake.assertions) == 2


def test_token_is_renewed_before_it_expires(creds, monkeypatch) -> None:
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: _cpf_mails(2)})
    clock = FakeClock()

    class SlowScanner(RegexScanner):
        def scan_file_content(self, content: str, file_path: Any) -> Any:
            clock.sleep(3500)
            return super().scan_file_content(content, file_path)

    db = _run(fake, _target(creds, page_size=1), clock=clock, scanner=SlowScanner())
    assert len(db.findings) == 2
    assert len(fake.assertions) == 2


def test_token_rejected_twice_ends_the_target(creds, monkeypatch) -> None:
    fake = _mail_tenant(
        monkeypatch, creds, mailboxes={MB1: _cpf_mails(1), MB2: _cpf_mails(1)}
    )
    db = _run(
        fake,
        _target(creds, MB1, MB2),
        lambda r: httpx.Response(401) if r.url.host == GRAPH_HOST else None,
    )
    assert _reasons(db) == ["auth_failed"]


# -- attachments and accounts that are not read ---------------------------------


def test_oversized_attachment_is_recorded(creds, monkeypatch) -> None:
    fake = _mail_tenant(
        monkeypatch, creds, mailboxes={MB1: _with_attachments(big_txt=b"x" * 64)}
    )
    db = _run(fake, _target(creds, max_attachment_bytes=32))
    assert _reasons(db) == ["skipped"]
    assert "big.txt" in db.failures[0][2]
    assert "messages.max_attachment_bytes" in db.failures[0][2]


def test_refused_attachment_is_recorded_and_the_next_one_is_read(
    creds, monkeypatch
) -> None:
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB1: _with_attachments(a_txt=b"x", b_txt=CPF_TXT.encode())},
    )
    db = _run(
        fake,
        _target(creds),
        lambda r: httpx.Response(403) if r.url.path.endswith("/att-0/$value") else None,
    )
    assert _reasons(db) == ["permission_denied"]
    assert "a.txt" in db.failures[0][2]
    assert [f["file_name"] for f in db.findings] == ["b.txt"]


def _paged_attachments(second: dict[str, Any]) -> Intercept:
    def intercept(request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith("/attachments"):
            return None
        if "$skiptoken" in request.url.params:
            return httpx.Response(200, json=second)
        link = f"https://{GRAPH_HOST}{request.url.path}?$skiptoken=1"
        return httpx.Response(200, json={"value": [], "@odata.nextLink": link})

    return intercept


def test_attachment_listing_follows_the_next_page(creds, monkeypatch) -> None:
    payload = CPF_TXT.encode()
    fake = _mail_tenant(
        monkeypatch, creds, mailboxes={MB1: _with_attachments(a_txt=payload)}
    )
    row = {"id": "att-0", "name": "a.txt", "size": len(payload)}
    db = _run(fake, _target(creds), _paged_attachments({"value": [row]}))
    assert [f["file_name"] for f in db.findings] == ["a.txt"]
    assert db.failures == []


def test_attachment_listing_without_value_is_recorded(creds, monkeypatch) -> None:
    fake = _mail_tenant(
        monkeypatch, creds, mailboxes={MB1: _with_attachments(a_txt=b"x")}
    )
    db = _run(fake, _target(creds), _paged_attachments({}))
    assert _reasons(db) == ["scope_violation"]


def test_unconfirmed_accounts_are_recorded_once_with_the_count(
    creds, monkeypatch
) -> None:
    ids = (MB1, MB2, MB3)
    fake = _mail_tenant(monkeypatch, creds, mailboxes={m: _cpf_mails(1) for m in ids})
    db = _run(
        fake,
        _target(creds, *ids),
        lambda r: httpx.Response(403) if r.url.path.endswith((MB1, MB2)) else None,
    )
    assert _paths(db) == {message_location(MB3, "msg-0")}
    assert _reasons(db) == ["permission_denied"]
    assert "2 mailboxes" in db.failures[0][2]


def test_disabled_account_is_still_skipped_by_design(creds, monkeypatch) -> None:
    fake = _mail_tenant(
        monkeypatch,
        creds,
        mailboxes={MB1: _cpf_mails(1)},
        users={MB1: mailbox_user(enabled=False)},
    )
    db = _run(fake, _target(creds))
    assert db.findings == []
    assert db.failures == []


# -- memory and disk -------------------------------------------------------------


class _CountedBody(httpx.SyncByteStream):
    def __init__(self, chunks: int) -> None:
        self.chunks = chunks
        self.sent = 0

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(self.chunks):
            self.sent += 1
            yield b"x" * 1024


def test_attachment_download_stops_at_the_limit(creds, monkeypatch) -> None:
    fake = _mail_tenant(
        monkeypatch, creds, mailboxes={MB1: _with_attachments(a_txt=b"x")}
    )
    body = _CountedBody(1000)
    db = _run(
        fake,
        _target(creds, max_attachment_bytes=4096),
        lambda r: (
            httpx.Response(200, stream=body) if r.url.path.endswith("/$value") else None
        ),
    )
    assert body.sent < 10
    assert _reasons(db) == ["skipped"]


def test_attachment_listing_does_not_ask_for_the_content(creds, monkeypatch) -> None:
    fake = _mail_tenant(
        monkeypatch, creds, mailboxes={MB1: _with_attachments(a_txt=b"x")}
    )
    selects: list[str | None] = []

    def watch(request: httpx.Request) -> None:
        if request.url.path.endswith("/attachments"):
            selects.append(request.url.params.get("$select"))

    _run(fake, _target(creds), watch)
    assert selects == ["id,name,size"]


def test_each_temporary_copy_is_removed_after_its_attachment(
    creds, monkeypatch, tmp_path
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(
        "connectors.exchange_online_connector.tempfile.mkdtemp", lambda **_kw: str(work)
    )
    files = {f"f{i}_txt": CPF_TXT.encode() for i in range(5)}
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: _with_attachments(**files)})
    held: list[int] = []

    class Counting(RegexScanner):
        def scan_file_content(self, content: str, file_path: Any) -> Any:
            held.append(len(os.listdir(work)))
            return super().scan_file_content(content, file_path)

    db = _run(fake, _target(creds), scanner=Counting())
    assert len(db.findings) == 5
    assert max(held) <= 1


@pytest.mark.parametrize("att_id", ["AAMk/abc==", "A" * 400], ids=["slash", "long"])
def test_attachment_id_is_never_a_file_name(att_id, creds, monkeypatch) -> None:
    payload = CPF_TXT.encode()
    fake = _mail_tenant(
        monkeypatch, creds, mailboxes={MB1: _with_attachments(a_txt=payload)}
    )

    def intercept(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/attachments"):
            row = {"id": att_id, "name": "a.txt", "size": len(payload)}
            return httpx.Response(200, json={"value": [row]})
        if re.search(r"/\$value$", request.url.path):
            return httpx.Response(200, content=payload)
        return None

    db = _run(fake, _target(creds), intercept)
    assert [f["file_name"] for f in db.findings] == ["a.txt"]
    assert db.failures == []
