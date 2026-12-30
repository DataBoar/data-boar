"""Mail paging links: the documented ones are followed, anything wider is refused.

Microsoft documents that message listings page with ``$skip`` (other APIs use
``$skiptoken``) and that the link repeats the query of the first request:
https://learn.microsoft.com/en-us/graph/query-parameters#skip
https://learn.microsoft.com/en-us/graph/paging
https://learn.microsoft.com/en-us/graph/api/user-list-messages
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from connectors import m365_app_only_auth
from connectors.exchange_online_connector import message_location
from tests.m365_fake_graph import FakeDB
from tests.m365_fake_graph_app_only import Credentials, make_credentials
from tests.m365_fake_graph_mail import MailMessageSpec
from tests.test_exchange_online_connector import (
    CLEAN_TXT,
    CPF_TXT,
    MB1,
    MB2,
    MSG1,
    _mail_tenant,
)
from tests.test_exchange_online_coverage_failures import _run, _target

SELECT = "id,hasAttachments,body"
BASE = f"https://graph.microsoft.com/v1.0/users/{MB1}/messages"
FIRST = f"$select={SELECT}&$top=50"


@pytest.fixture
def creds(tmp_path: Path) -> Credentials:
    return make_credentials(tmp_path / "creds")


def _refused(url: str) -> bool:
    problem = m365_app_only_auth.check_request_allowed(
        mode="app_only",
        method="GET",
        url=httpx.URL(url),
        tenant="t",
        login_host="login.microsoftonline.com",
        graph_host="graph.microsoft.com",
        graph_prefix=b"/v1.0/",
        download_suffixes=(".sharepoint.com",),
    )
    return problem is not None


@pytest.mark.parametrize(
    "query",
    [
        FIRST,
        f"{FIRST}&$skip=50",
        f"{FIRST}&$skiptoken=opaque",
        "%24select=id%2chasAttachments%2cbody&%24top=50&%24skip=50",
    ],
)
def test_documented_paging_queries_are_accepted(query: str) -> None:
    assert not _refused(f"{BASE}?{query}")


@pytest.mark.parametrize(
    "query",
    [
        f"{FIRST}&$skip=",
        f"{FIRST}&$skip=-1",
        f"{FIRST}&$skip=1x",
        f"{FIRST}&$skip=%C2%B2",
        f"{FIRST}&$skip={'9' * 40}",
        f"{FIRST}&$skip=1&$skip=2",
        f"{FIRST}&$skip=1&$skiptoken=a",
        f"{FIRST}&$skiptoken=a&$skiptoken=b",
        f"{FIRST}&$skiptoken=",
        f"{FIRST}&$top=50",
        f"$select={SELECT}&$top=%C2%B2",
        f"$select={SELECT}&{FIRST}",
        f"{FIRST}&$expand=attachments",
        f"{FIRST}&$filter=",
        f"{FIRST}&extra",
        f"{FIRST}&$Skip=1",
        "$top=50&$skip=50",
        "$select=&$top=50&$skip=50",
        "$select=id,body&$skip=50",
        f"$select={SELECT},uniqueBody&$skip=50",
        f"$select={SELECT},subject&$skip=50",
        "$select=*&$skip=50",
        "",
    ],
)
def test_any_other_query_is_refused(query: str) -> None:
    assert _refused(f"{BASE}?{query}")


@pytest.mark.parametrize(
    "url",
    [
        BASE.replace("https", "http"),
        BASE.replace("graph.microsoft.com", "graph.evil.example"),
        BASE.replace("/v1.0/", "/beta/"),
        BASE.replace("/messages", "/mailFolders/inbox/messages"),
        BASE.replace("/messages", "/events"),
    ],
)
def test_other_scheme_host_version_or_collection_is_refused(url: str) -> None:
    assert _refused(f"{url}?{FIRST}&$skip=50")


def _scan_with_link(
    creds: Credentials, monkeypatch, link: str, mailbox: str = MB1
) -> FakeDB:
    """Page 1 of *mailbox* answers *link*; any later messages page holds one CPF mail."""
    fake = _mail_tenant(monkeypatch, creds, mailboxes={mailbox: [], MB2: []})
    pages: list[str] = []

    def intercept(request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith("/messages"):
            return None
        pages.append(str(request.url))
        if len(pages) == 1:
            return httpx.Response(200, json={"value": [], "@odata.nextLink": link})
        mail = {"id": "p2", "body": {"contentType": "text", "content": CPF_TXT}}
        return httpx.Response(200, json={"value": [mail]})

    return _run(fake, _target(creds, mailbox), intercept)


@pytest.mark.parametrize("same_case", [True, False])
def test_second_page_of_a_mailbox_is_read(same_case, creds, monkeypatch) -> None:
    mailbox = "abcdef00-0000-4000-8000-00000000000f"
    echoed = mailbox if same_case else mailbox.upper()
    link = f"{BASE.replace(MB1, echoed)}?{FIRST}&$skip=50"
    db = _scan_with_link(creds, monkeypatch, link, mailbox)
    assert db.failures == []
    assert [f["path"] for f in db.findings] == [message_location(mailbox, "p2")]


@pytest.mark.parametrize(
    "link",
    [
        f"{BASE.replace(MB1, MB2)}?{FIRST}&$skiptoken=a",
        f"{BASE}/{MSG1}/attachments?$skip=50",
        f"{BASE}?$top=50&$skip=50",
    ],
    ids=["other-user", "other-collection", "no-select"],
)
def test_link_outside_the_listing_is_not_followed(link, creds, monkeypatch) -> None:
    db = _scan_with_link(creds, monkeypatch, link)
    assert db.findings == []
    assert [reason for _t, reason, _d in db.failures] == ["scope_violation"]


def test_incomplete_attachment_rows_are_counted_once(creds, monkeypatch) -> None:
    payload = CPF_TXT.encode()
    mail = MailMessageSpec(body=CLEAN_TXT, attachments={"a.txt": payload})
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: [(MSG1, mail)]})
    rows = [
        {"id": "x1", "size": 1},
        {"name": "joao.silva.txt", "size": 1},
        {"id": "x3", "name": "maria.txt"},
        {"id": "att-0", "name": "a.txt", "size": len(payload)},
    ]
    db = _run(
        fake,
        _target(creds),
        lambda r: (
            httpx.Response(200, json={"value": rows})
            if r.url.path.endswith("/attachments")
            else None
        ),
    )
    assert [f["file_name"] for f in db.findings] == ["a.txt"]
    assert [reason for _t, reason, _d in db.failures] == ["skipped"]
    detail = db.failures[0][2]
    assert detail.startswith(f"{message_location(MB1, MSG1)}: 3 ")
    assert "joao" not in detail and "maria" not in detail


@pytest.mark.parametrize("page_key", ["$skip", "$skiptoken"])
def test_every_page_of_the_mailbox_is_read(page_key, creds, monkeypatch) -> None:
    mails = [(f"m{i}", MailMessageSpec(body=CPF_TXT)) for i in range(5)]
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: mails})
    fake.page_key = page_key
    db = _run(fake, _target(creds, page_size=2))
    assert len(db.findings) == 5
    assert db.failures == []
    assert fake.violations == []
    assert sum(page_key in r.url for r in fake.requests) == 2


GROUP = "abcdef00-0000-4000-8000-0000000000aa"
OTHER_GROUP = "abcdef00-0000-4000-8000-0000000000bb"


@pytest.mark.parametrize(
    ("path", "followed"),
    [
        (f"groups/{GROUP}/members", True),
        (f"groups/{GROUP.upper()}/members", True),
        (f"groups/{OTHER_GROUP}/members", False),
        (f"users/{MB2}/messages/{MSG1}/attachments", False),
    ],
    ids=["same-group", "same-group-upper", "other-group", "other-collection"],
)
def test_members_page_must_belong_to_the_same_group(
    path, followed, creds, monkeypatch
) -> None:
    mail = [(MSG1, MailMessageSpec(body=CPF_TXT))]
    fake = _mail_tenant(monkeypatch, creds, mailboxes={MB1: mail, MB2: mail})
    target = _target(creds)
    target["mailboxes"] = {
        "source": "group",
        "group_id": GROUP,
        "include_disabled": False,
        "max_mailboxes": 500,
    }
    link = f"https://graph.microsoft.com/v1.0/{path}?$skiptoken=2"
    second: list[str] = []

    def member(guid: str) -> dict[str, str]:
        return {"@odata.type": m365_app_only_auth.GRAPH_USER_TYPE, "id": guid}

    def intercept(request: httpx.Request) -> httpx.Response | None:
        if str(request.url) == link:
            second.append(link)
            return httpx.Response(200, json={"value": [member(MB2)]})
        if request.url.path.endswith("/members"):
            body = {"value": [member(MB1)], "@odata.nextLink": link}
            return httpx.Response(200, json=body)
        return None

    db = _run(fake, target, intercept)
    if followed:
        assert db.failures == []
        assert len(db.findings) == 2
    else:
        assert second == []
        assert [reason for _t, reason, _d in db.failures] == ["scope_violation"]
        assert "mailboxes.group_id" in db.failures[0][2]
