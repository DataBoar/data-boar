"""Dev TDD specification of T8.4 (docs/desenho/T8.4.md, "Especificação para o
TDD do dev"): the DT8.4 items, against the simulated tenant.

Written after the implementation (review B2 of PR #2453); the PR declares the
order. Certificate and key are generated at test time in a 0700 directory;
nothing is versioned. No network.

Covered elsewhere: DT8.4-10 is the delegated suite itself
(tests/test_sharepoint_online_*.py); DT8.4-14 is in test_m365_app_only_loader_gate.py;
DT8.4-16, 17, 24b and 26b are in test_m365_app_only_contract_b7.py; DT8.4-22 is in
test_m365_app_only_scope_integrity.py.
"""

from __future__ import annotations

import ast
import datetime as dt
import logging
import os
import re
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization

from connectors import m365_app_only_auth
from connectors import sharepoint_online_connector as spo
from core.about import get_http_user_agent
from tests.acceptance.t8_m365 import test_sharepoint_online_app_only_acceptance as A
from tests.m365_fake_graph import TEST_CLIENT_ID, install_fake_dns
from tests.m365_fake_graph_app_only import (
    DOWNLOAD_HOST,
    Credentials,
    FakeTenant,
    UserSpec,
    group_member,
    make_credentials,
)

_POSIX = os.name == "posix"
_TWO = {
    A.U1: UserSpec({"a.txt": A.CPF_TXT}),
    A.U2: UserSpec({"b.txt": A.CPF_TXT}),
}


# -- helpers ---------------------------------------------------------------------------


def _tenant(
    monkeypatch: pytest.MonkeyPatch,
    creds: Credentials,
    users: dict[str, UserSpec] | None = None,
    groups: dict[str, list[dict[str, str]]] | None = None,
    *,
    members_page_size: int = 100,
) -> FakeTenant:
    fake = FakeTenant(
        creds,
        TEST_CLIENT_ID,
        users if users is not None else _TWO,
        groups,
        members_page_size=members_page_size,
    )
    install_fake_dns(monkeypatch, fake)
    return fake


def _without(target: dict[str, object], dotted: str) -> dict[str, object]:
    out: dict[str, object] = {**target}
    node: dict[str, object] = out
    parts = dotted.split(".")
    for part in parts[:-1]:
        child = node[part]
        assert isinstance(child, dict)
        copy = dict(child)
        node[part] = copy
        node = copy
    node.pop(parts[-1])
    return out


def _with(target: dict[str, object], dotted: str, value: object) -> dict[str, object]:
    out: dict[str, object] = {**target}
    node: dict[str, object] = out
    parts = dotted.split(".")
    for part in parts[:-1]:
        child = node.get(part)
        copy = dict(child) if isinstance(child, dict) else {}
        node[part] = copy
        node = copy
    node[parts[-1]] = value
    return out


def _refused(fake: FakeTenant, target: dict[str, object]) -> list[str]:
    """Scan; the target must end with config_error and no request at all."""
    out = A.scan(fake, target)
    details = A.failure_details(out.db, "config_error")
    assert details, out.db.failures
    assert fake.requests == [], [r.url for r in fake.requests]
    return details


@pytest.fixture
def creds(tmp_path: Path) -> Credentials:
    return make_credentials(tmp_path / "creds")


# -- configuration ---------------------------------------------------------------------


@pytest.mark.parametrize("key", A.REQUIRED_KEYS)
def test_DT8_4_1_each_required_key_missing_is_config_error(
    key: str, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    details = _refused(fake, _without(A.make_app_only_target(creds), key))
    assert any(key in d for d in details), (key, details)


@pytest.mark.parametrize(
    "tenant", ["common", "consumers", "organizations", "contoso.onmicrosoft.com"]
)
def test_DT8_4_2_tenant_must_be_a_guid(
    tenant: str, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    target = _with(A.make_app_only_target(creds), "auth.tenant", tenant)
    assert _refused(fake, target)


def test_DT8_4_2_guid_tenant_is_accepted(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    A.scan_ok(fake, A.make_app_only_target(creds))


def test_DT8_4_3_other_login_host_is_refused(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    target = _with(A.make_app_only_target(creds), "auth.login_host", "login.example")
    assert any("#2007" in d for d in _refused(fake, target))


@pytest.mark.parametrize(
    "scopes",
    [
        "https://graph.microsoft.com/Files.Read.All",
        "https://graph.microsoft.com/.default offline_access",
    ],
)
def test_DT8_4_4_scope_must_be_graph_default(
    scopes: str, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    assert _refused(fake, _with(A.make_app_only_target(creds), "auth.scopes", scopes))


def test_DT8_4_5_token_cache_path_is_refused(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = _tenant(monkeypatch, creds)
    target = _with(
        A.make_app_only_target(creds), "auth.token_cache_path", str(tmp_path / "c")
    )
    assert any("token_cache_path" in d for d in _refused(fake, target))


@pytest.mark.parametrize(
    ("dotted", "value"), [("auth.mode", "delegated"), ("drive", "me")]
)
def test_DT8_4_6_drive_and_mode_must_match(
    dotted: str, value: str, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    assert _refused(fake, _with(A.make_app_only_target(creds), dotted, value))


@pytest.mark.parametrize(
    "users",
    [
        {"source": "group", "user_ids": None},
        {"source": "group", "group_id": A.GROUP},
        {"source": "list", "user_ids": None},
        {"source": "list", "group_id": A.GROUP},
        {"source": "list", "user_ids": [A.U1, A.U1]},
        {"source": "list", "user_ids": ["pessoa@exemplo.com"]},
    ],
)
def test_DT8_4_7_users_source_shape(
    users: dict[str, object], creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    assert _refused(fake, A.with_users(A.make_app_only_target(creds), **users))


@pytest.mark.parametrize(
    ("root", "exclude"),
    [("/", ["/../x"]), ("/", ["relativo"]), ("/Docs", ["/Outro"])],
)
def test_DT8_4_8_exclude_folders_must_be_inside_root(
    root: str,
    exclude: list[str],
    creds: Credentials,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _tenant(monkeypatch, creds)
    target = A.with_users(
        A.make_app_only_target(creds), root_folder=root, exclude_folders=exclude
    )
    assert _refused(fake, target)


@pytest.mark.parametrize(
    ("dotted", "value"),
    [
        ("headers", {"X-Test": "1"}),
        ("graph.headers", {"X-Test": "1"}),
        ("root_folder", "/Docs"),
        ("root_folder_id", "ITEM-1"),
    ],
)
def test_DT8_4_9_headers_and_target_level_root_are_refused(
    dotted: str, value: object, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    assert _refused(fake, _with(A.make_app_only_target(creds), dotted, value))


# -- key and certificate ---------------------------------------------------------------


def _key_never_parsed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    parsed: list[int] = []
    real = serialization.load_pem_private_key

    def spy(data: bytes, password: bytes | None = None) -> object:
        parsed.append(len(data))
        return real(data, password=password)

    monkeypatch.setattr(m365_app_only_auth.serialization, "load_pem_private_key", spy)
    return parsed


# Design T8.4 §1: "<motivo fixo>". A closed set: no OS message, mode string,
# path or account identifier can reach the failure row.
_FIXED_KEY_REASONS = {
    "it is inside a git repository",
    "its directory is a symlink or not a directory",
    "its directory must be mode 0700",
    "its directory is not owned by the current user",
    "its directory DACL is not restricted to the current user",
    "path is a symbolic link",
    "the file could not be opened",
    "the file is not private to the current user",
}


def _assert_key_refused_fixed(
    fake: FakeTenant, target: dict[str, object], parsed: list[int]
) -> None:
    details = _refused(fake, target)
    assert parsed == [], "the key was read"
    prefix = "auth.credential.private_key_path is refused: "
    assert all(d.startswith(prefix) for d in details), details
    assert {d.removeprefix(prefix) for d in details} <= _FIXED_KEY_REASONS, details


@pytest.mark.skipif(not _POSIX, reason="POSIX modes; Windows is AT8.4-9 (DACL)")
def test_DT8_4_11_loose_key_mode_is_refused_unread(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds.private_key_path.chmod(0o644)
    fake = _tenant(monkeypatch, creds)
    parsed = _key_never_parsed(monkeypatch)
    _assert_key_refused_fixed(fake, A.make_app_only_target(creds), parsed)


@pytest.mark.skipif(not _POSIX, reason="symlink creation needs privilege on Windows")
def test_DT8_4_11_symlinked_key_is_refused_unread(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = creds.private_key_path.with_name("real-key.pem")
    creds.private_key_path.rename(real)
    creds.private_key_path.symlink_to(real)
    fake = _tenant(monkeypatch, creds)
    parsed = _key_never_parsed(monkeypatch)
    _assert_key_refused_fixed(fake, A.make_app_only_target(creds), parsed)


def test_DT8_4_11_key_inside_git_repository_is_refused_unread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end: load_app_only_credential fails before reading PEM when under a REAL `.git` ancestor."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    # Create a real git repo with HEAD
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    creds = make_credentials(repo / "m365-creds")
    fake = _tenant(monkeypatch, creds)
    parsed = _key_never_parsed(monkeypatch)
    _assert_key_refused_fixed(fake, A.make_app_only_target(creds), parsed)


@pytest.mark.skipif(not _POSIX, reason="POSIX modes; Windows is the DACL test")
def test_DT8_4_11_key_directory_0755_is_refused_unread(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds.directory.chmod(0o755)
    fake = _tenant(monkeypatch, creds)
    parsed = _key_never_parsed(monkeypatch)
    _assert_key_refused_fixed(fake, A.make_app_only_target(creds), parsed)


class _OsOfAnotherAccount:
    """``os`` as one module sees it when the process runs as another account: the
    same files and the same ``stat``/``fstat`` results, only ``getuid`` differs.
    A non-root test cannot give a file to another account, so the account changes
    instead, and the real owner comparison runs on the real descriptor."""

    def __init__(self) -> None:
        self._real = os

    def __getattr__(self, name: str) -> object:
        return getattr(self._real, name)

    def getuid(self) -> int:
        return self._real.getuid() + 1


@pytest.mark.skipif(not _POSIX, reason="POSIX owner; Windows is the DACL test")
def test_DT8_4_11_key_owned_by_another_account_is_refused_unread(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key file (0600) belongs to another account; its directory passes. Only
    the owner check on the open descriptor (``verify_owner_containment_fd``) sees it."""
    import core.l3_transformed_rows as l3

    fake = _tenant(monkeypatch, creds)
    parsed = _key_never_parsed(monkeypatch)
    monkeypatch.setattr(l3, "os", _OsOfAnotherAccount())
    details = _refused(fake, A.make_app_only_target(creds))
    assert parsed == [], "the key was read"
    assert details == [
        "auth.credential.private_key_path is refused: "
        "the file is not private to the current user"
    ], details


@pytest.mark.skipif(not _POSIX, reason="POSIX owner; Windows is the DACL test")
def test_DT8_4_11_key_directory_owned_by_another_account_is_refused_unread(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    parsed = _key_never_parsed(monkeypatch)
    monkeypatch.setattr(m365_app_only_auth, "os", _OsOfAnotherAccount())
    details = _refused(fake, A.make_app_only_target(creds))
    assert parsed == [], "the key was read"
    assert details == [
        "auth.credential.private_key_path is refused: "
        "its directory is not owned by the current user"
    ], details


def test_DT8_4_11_control_same_account_key_is_used(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control for the two tests above: without the other account, the same key
    and directory are accepted and the key is read."""
    fake = _tenant(monkeypatch, creds)
    parsed = _key_never_parsed(monkeypatch)
    A.scan_ok(fake, A.make_app_only_target(creds))
    assert parsed, "the key was never read"


def test_DT8_4_12_certificate_sha256_mismatch(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    target = _with(
        A.make_app_only_target(creds), "auth.credential.certificate_sha256", "ab" * 32
    )
    assert _refused(fake, target) == [
        "auth.credential.certificate_sha256 does not match certificate_path"
    ]


def test_DT8_4_12_certificate_of_another_key(
    creds: Credentials, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = make_credentials(tmp_path / "other")
    fake = _tenant(monkeypatch, creds)
    target = A.make_app_only_target(creds)
    target = _with(
        target, "auth.credential.certificate_path", str(other.certificate_path)
    )
    target = _with(
        target, "auth.credential.certificate_sha256", other.certificate_sha256
    )
    assert _refused(fake, target) == [
        "auth.credential.certificate_sha256 does not match certificate_path"
    ]


def test_DT8_4_12_expired_certificate(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    later = dt.datetime.now(dt.UTC) + dt.timedelta(days=4000)

    class _Later(dt.datetime):
        @classmethod
        def now(cls, tz: dt.tzinfo | None = None) -> _Later:
            return cls.fromtimestamp(later.timestamp(), tz)

    monkeypatch.setattr(m365_app_only_auth, "datetime", _Later)
    fake = _tenant(monkeypatch, creds)
    assert _refused(fake, A.make_app_only_target(creds)) == [
        "certificate is outside its validity period"
    ]


def _encrypt_key(creds: Credentials, passphrase: bytes) -> None:
    creds.private_key_path.write_bytes(
        creds.private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(passphrase),
        )
    )


def test_DT8_4_13_encrypted_key_with_passphrase_signs(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    _encrypt_key(creds, b"senha-sintetica-1")
    monkeypatch.setenv("DT84_KEY_PASS", "senha-sintetica-1")
    fake = _tenant(monkeypatch, creds)
    target = _with(
        A.make_app_only_target(creds),
        "auth.credential.private_key_passphrase_from_env",
        "DT84_KEY_PASS",
    )
    A.scan_ok(fake, target)
    assert len(fake.token_requests) == 1


@pytest.mark.parametrize("env_value", [None, "senha-errada-2"])
def test_DT8_4_13_missing_or_wrong_passphrase(
    env_value: str | None, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    _encrypt_key(creds, b"senha-sintetica-1")
    if env_value is None:
        monkeypatch.delenv("DT84_KEY_PASS", raising=False)
    else:
        monkeypatch.setenv("DT84_KEY_PASS", env_value)
    fake = _tenant(monkeypatch, creds)
    target = _with(
        A.make_app_only_target(creds),
        "auth.credential.private_key_passphrase_from_env",
        "DT84_KEY_PASS",
    )
    out = A.scan(fake, target)
    assert A.failure_details(out.db, "config_error") == [
        "private key could not be opened"
    ]
    assert fake.requests == []
    assert "senha" not in repr(out.db.failures)


# -- token and assertion ---------------------------------------------------------------


def test_DT8_4_15_token_post_has_exactly_the_client_credentials_fields(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    A.scan_ok(fake, A.make_app_only_target(creds))
    assert fake.token_requests
    for form in fake.token_requests:
        assert set(form) == {
            "grant_type",
            "client_id",
            "scope",
            "client_assertion_type",
            "client_assertion",
        }
        assert form["grant_type"] == "client_credentials"
    assert fake.violations == []


def test_DT8_4_18_token_renewed_before_expiry_without_refresh_token(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder: dict[str, object] = {}

    class Ages(FakeTenant):
        def _user_drive(
            self, request: httpx.Request, guid: str, tail: str
        ) -> httpx.Response:
            if not holder.get("aged"):
                holder["aged"] = True
                clock = holder["clock"]
                assert isinstance(clock, A.FakeClock)
                clock.now += 400
            return super()._user_drive(request, guid, tail)

    fake = Ages(creds, TEST_CLIENT_ID, _TWO, token_expires_in=600)
    install_fake_dns(monkeypatch, fake)
    conn, db, clock, _stream = A._build(fake, A.make_app_only_target(creds))
    holder["clock"] = clock
    conn.run()
    A.raise_if_target_failed(db)
    assert len(fake.token_requests) == 2, fake.token_requests
    assert all("refresh_token" not in f for f in fake.token_requests)
    assert getattr(conn, "_tokens", None) is None


def test_DT8_4_19_one_401_renews_and_retries(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    fake.expire_access_after(1)
    out = A.scan_ok(fake, A.make_app_only_target(creds))
    assert len(fake.token_requests) == 2
    assert A.paths(out.db) == {
        f"onedrive:users/{A.U1}/a.txt",
        f"onedrive:users/{A.U2}/b.txt",
    }


def test_DT8_4_19_second_401_is_auth_failed(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    class AlwaysRejects(FakeTenant):
        def _graph(
            self, request: httpx.Request, headers: dict[str, str]
        ) -> httpx.Response:
            return self._unauthorized()

    fake = AlwaysRejects(creds, TEST_CLIENT_ID, _TWO)
    install_fake_dns(monkeypatch, fake)
    out = A.scan(fake, A.make_app_only_target(creds))
    assert A.failure_details(out.db, "auth_failed"), out.db.failures
    assert len(fake.token_requests) == 2


def test_DT8_4_20_runs_without_a_human_or_terminal(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    out = A.scan(fake, A.make_app_only_target(creds))
    assert A.failure_details(out.db, "auth_required") == []
    assert out.stream.getvalue() == ""
    assert A.paths(out.db)


# -- users and scope -------------------------------------------------------------------


def _g(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-{n:012x}"


def test_DT8_4_21_group_pages_only_users_are_processed(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_ids = [_g(i) for i in range(1, 247)]
    others = [
        group_member(A.NESTED_GROUP, "group"),
        group_member(_g(900), "device"),
        group_member(_g(901), "servicePrincipal"),
        group_member(_g(902), "orgContact"),
    ]
    members = [group_member(u) for u in user_ids[:120]] + others
    members += [group_member(u) for u in user_ids[120:]]
    assert len(members) == 250
    fake = _tenant(monkeypatch, creds, {}, {A.GROUP: members}, members_page_size=100)
    target = A.with_users(
        A.make_app_only_target(creds),
        source="group",
        user_ids=None,
        group_id=A.GROUP,
        include_disabled=True,
    )
    out = A.scan(fake, target)
    assert len(fake.requests_citing("/members")) == 3
    assert fake.drive_guids_requested() == set(user_ids)
    assert fake.requests_citing(A.NESTED_GROUP) == []
    skipped = A.failure_details(out.db, "skipped")
    assert any("not_a_user=4" in s for s in skipped), out.db.failures


def test_DT8_4_23_disabled_user_drive_never_asked(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = {
        A.U1: UserSpec({"a.txt": A.CPF_TXT}),
        A.U2: UserSpec({"b.txt": A.CPF_TXT}, enabled=False),
    }
    fake = _tenant(monkeypatch, creds, users)
    out = A.scan(fake, A.make_app_only_target(creds))
    assert fake.drive_guids_requested() == {A.U1}
    assert any("disabled=1" in s for s in A.failure_details(out.db, "skipped"))


def test_DT8_4_23_include_disabled_true_never_reads_account_state(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds)
    target = A.with_users(A.make_app_only_target(creds), include_disabled=True)
    A.scan_ok(fake, target)
    account_calls = [
        r.url
        for r in fake.graph_requests()
        if re.search(r"/v1\.0/users/[^/?]+(\?|$)", r.url)
    ]
    assert account_calls == []


def test_DT8_4_24_user_without_onedrive_is_counted(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = {
        A.U1: UserSpec({}, has_drive=False),
        A.U2: UserSpec({"b.txt": A.CPF_TXT}),
    }
    fake = _tenant(monkeypatch, creds, users)
    out = A.scan(fake, A.make_app_only_target(creds))
    assert A.paths(out.db) == {f"onedrive:users/{A.U2}/b.txt"}
    assert any("no_drive=1" in s for s in A.failure_details(out.db, "skipped"))


def test_DT8_4_25_forbidden_user_is_permission_denied_others_continue(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Forbids(FakeTenant):
        def _user_drive(
            self, request: httpx.Request, guid: str, tail: str
        ) -> httpx.Response:
            if guid == A.U1:
                return httpx.Response(403, json={"error": {"code": "accessDenied"}})
            return super()._user_drive(request, guid, tail)

    fake = Forbids(creds, TEST_CLIENT_ID, _TWO)
    install_fake_dns(monkeypatch, fake)
    out = A.scan(fake, A.make_app_only_target(creds))
    assert len(A.failure_details(out.db, "permission_denied")) == 1, out.db.failures
    assert A.paths(out.db) == {f"onedrive:users/{A.U2}/b.txt"}


# -- list_scope() in app-only (design T8.4 §4 item 9, DEC-A8) ----------------------------


def _user_entry(guid: str) -> spo.ScopeEntry:
    return spo.ScopeEntry(f"onedrive:users/{guid}", 0, "folder", "permission_denied")


def _u1_account_answer(answer: str) -> httpx.Response | None:
    """What ``/users/{U1}`` answers in each DT8.4-24c case (``None``: the default)."""
    if answer == "missing":
        return None
    if answer == "null":
        return httpx.Response(200, json={"id": A.U1, "accountEnabled": None})
    if answer == "text-true":
        return httpx.Response(200, json={"id": A.U1, "accountEnabled": "true"})
    if answer == "403":
        return httpx.Response(
            403, json={"error": {"code": "Authorization_RequestDenied"}}
        )
    if answer == "404":
        return httpx.Response(404, json={"error": {"code": "Request_ResourceNotFound"}})
    if answer == "not-json":
        return httpx.Response(
            200, content=b"<html>no</html>", headers={"content-type": "text/html"}
        )
    raise AssertionError(answer)


class _U1Account(FakeTenant):
    """``/users/{U1}`` answers what the test sets; the other users are the default."""

    u1_answer: str = "missing"

    def _user(self, request: httpx.Request, guid: str) -> httpx.Response:
        if guid == A.U1:
            answer = _u1_account_answer(self.u1_answer)
            if answer is not None:
                return answer
        return super()._user(request, guid)


@pytest.mark.parametrize(
    "answer", ["missing", "null", "text-true", "403", "404", "not-json"]
)
def test_DT8_4_24c_list_scope_unconfirmed_account_is_an_entry(
    answer: str, creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = {
        A.U1: UserSpec({"a.txt": A.CPF_TXT}, enabled=None),
        A.U2: UserSpec({"b.txt": A.CPF_TXT}),
    }
    fake = _U1Account(creds, TEST_CLIENT_ID, users)
    fake.u1_answer = answer
    install_fake_dns(monkeypatch, fake)
    conn, _db, _clock, _stream = A._build(fake, A.make_app_only_target(creds))

    entries = conn.list_scope()

    assert entries[0] == _user_entry(A.U1), entries
    rest = [e.display_path for e in entries[1:]]
    assert all(p.startswith(f"onedrive:users/{A.U2}") for p in rest), rest
    assert f"onedrive:users/{A.U2}/b.txt" in rest, rest
    assert fake.drive_guids_requested() == {A.U2}
    assert fake.violations == [], fake.violations


class _U1AccountServerError(FakeTenant):
    def _user(self, request: httpx.Request, guid: str) -> httpx.Response:
        if guid == A.U1:
            return httpx.Response(500, json={"error": {"code": "generalException"}})
        return super()._user(request, guid)


def test_DT8_4_24c_control_server_error_on_account_ends_list_scope(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: a 5xx that persists after the retries is a transport failure, not an
    unconfirmed account: ``list_scope()`` raises ``unreachable``."""
    fake = _U1AccountServerError(creds, TEST_CLIENT_ID, _TWO)
    install_fake_dns(monkeypatch, fake)
    conn, _db, _clock, _stream = A._build(fake, A.make_app_only_target(creds))

    with pytest.raises(spo.SharePointOnlineError) as raised:
        conn.list_scope()

    assert raised.value.reason == "unreachable"
    assert fake.drive_guids_requested() == set()


def test_DT8_4_24c_control_server_error_on_account_ends_run(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control, ``run()``: the same 5xx records ``unreachable`` and U2 is not read."""
    fake = _U1AccountServerError(creds, TEST_CLIENT_ID, _TWO)
    install_fake_dns(monkeypatch, fake)

    out = A.scan(fake, A.make_app_only_target(creds))

    assert A.failure_details(out.db, "unreachable"), out.db.failures
    assert A.failure_details(out.db, "permission_denied") == [], out.db.failures
    assert fake.drive_guids_requested() == set()
    assert A.paths(out.db) == set()


class _U1DriveForbidden(FakeTenant):
    def _user_drive(
        self, request: httpx.Request, guid: str, tail: str
    ) -> httpx.Response:
        if guid == A.U1:
            return httpx.Response(403, json={"error": {"code": "accessDenied"}})
        return super()._user_drive(request, guid, tail)


def test_DT8_4_25b_list_scope_forbidden_user_is_an_entry_others_listed(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _U1DriveForbidden(creds, TEST_CLIENT_ID, _TWO)
    install_fake_dns(monkeypatch, fake)
    conn, _db, _clock, _stream = A._build(fake, A.make_app_only_target(creds))

    entries = conn.list_scope()

    assert _user_entry(A.U1) in entries, entries
    display = [e.display_path for e in entries]
    assert f"onedrive:users/{A.U2}/b.txt" in display, display
    first_u2 = min(
        i for i, p in enumerate(display) if p.startswith(f"onedrive:users/{A.U2}")
    )
    assert entries.index(_user_entry(A.U1)) < first_u2, display


class _U1DriveUnauthorized(FakeTenant):
    def _user_drive(
        self, request: httpx.Request, guid: str, tail: str
    ) -> httpx.Response:
        if guid == A.U1:
            return httpx.Response(
                401, json={"error": {"code": "InvalidAuthenticationToken"}}
            )
        return super()._user_drive(request, guid, tail)


def test_DT8_4_25b_control_unauthorized_drive_ends_list_scope(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: a 401 that survives the token renewal ends the target (``auth_failed``)."""
    fake = _U1DriveUnauthorized(creds, TEST_CLIENT_ID, _TWO)
    install_fake_dns(monkeypatch, fake)
    conn, _db, _clock, _stream = A._build(fake, A.make_app_only_target(creds))

    with pytest.raises(spo.SharePointOnlineError) as raised:
        conn.list_scope()

    assert raised.value.reason == "auth_failed"
    assert A.U2 not in fake.drive_guids_requested()


@pytest.mark.parametrize(
    ("root", "expected_tail"), [("/", "/drive/root"), ("/Docs", "/drive/root:/Docs")]
)
def test_DT8_4_26_root_request_shape(
    root: str,
    expected_tail: str,
    creds: Credentials,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    users = {A.U1: UserSpec({"Docs": {"a.txt": A.CPF_TXT}})}
    fake = _tenant(monkeypatch, creds, users)
    target = A.with_users(
        A.make_app_only_target(creds), user_ids=[A.U1], root_folder=root
    )
    A.scan_ok(fake, target)
    paths = [httpx.URL(r.url).path for r in fake.graph_requests()]
    assert f"/v1.0/users/{A.U1}{expected_tail}" in paths, paths
    assert f"/v1.0/users/{A.U1}/drive" not in paths


def test_DT8_4_27_excluded_folder_by_segment(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = {
        "Pessoal": {"p.txt": A.CPF_TXT, "sub": {"s.txt": A.CPF_TXT}},
        "Pessoal2": {"q.txt": A.CPF_TXT},
    }
    fake = _tenant(monkeypatch, creds, {A.U1: UserSpec(tree)})
    target = A.with_users(
        A.make_app_only_target(creds), user_ids=[A.U1], exclude_folders=["/Pessoal"]
    )
    out = A.scan_ok(fake, target)
    drive = fake.drive(A.U1)
    for path in ("/Pessoal", "/Pessoal/sub"):
        item_id = drive.id_of(path)
        assert not [u for u in fake.requests_citing(item_id) if "/children" in u]
    assert A.paths(out.db) == {f"onedrive:users/{A.U1}/Pessoal2/q.txt"}


def test_DT8_4_28_user_outside_scope_is_never_cited(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = {**_TWO, A.U_OUT: UserSpec({"x.txt": A.CPF_TXT})}
    fake = _tenant(monkeypatch, creds, users)
    A.scan_ok(fake, A.make_app_only_target(creds))
    assert fake.requests_citing(A.U_OUT) == []


def test_DT8_4_29_paths_use_the_guid_and_no_identity_leaks(
    creds: Credentials,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    upn = "pessoa.sintetica@exemplo.com"

    class WithIdentity(FakeTenant):
        def _user(self, request: httpx.Request, guid: str) -> httpx.Response:
            resp = super()._user(request, guid)
            body = resp.json()
            body.update({"userPrincipalName": upn, "displayName": "Pessoa Sintetica"})
            return httpx.Response(resp.status_code, json=body)

    fake = WithIdentity(creds, TEST_CLIENT_ID, _TWO)
    install_fake_dns(monkeypatch, fake)
    with caplog.at_level(logging.DEBUG):
        out = A.scan_ok(fake, A.make_app_only_target(creds))
    assert A.paths(out.db)
    for path in A.paths(out.db):
        assert re.match(r"onedrive:users/[0-9a-f-]{36}/", path), path
    blob = repr(out.db.findings) + repr(out.db.failures) + caplog.text
    assert upn not in blob and "Pessoa Sintetica" not in blob


# -- principle 2, read-only ------------------------------------------------------------


def _allowed(method: str, url: str) -> str | None:
    return m365_app_only_auth.check_request_allowed(
        mode="app_only",
        method=method,
        url=httpx.URL(url),
        tenant=A.APP_TENANT,
        login_host="login.microsoftonline.com",
        graph_host="graph.microsoft.com",
        graph_prefix=b"/v1.0/",
        download_suffixes=(".sharepoint.com",),
    )


_G = "https://graph.microsoft.com/v1.0"


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", f"https://login.microsoftonline.com/{A.APP_TENANT}/oauth2/v2.0/token"),
        ("GET", f"{_G}/groups/{A.GROUP}/members"),
        ("GET", f"{_G}/users/{A.U1}?$select=id,accountEnabled"),
        ("GET", f"{_G}/users/{A.U1}/drive/root"),
        ("GET", f"{_G}/users/{A.U1}/drive/root:/Docs"),
        ("GET", f"{_G}/users/{A.U1}/drive/items/ITEM1/children?$top=200"),
        ("GET", f"{_G}/users/{A.U1}/drive/items/ITEM1/content"),
    ],
)
def test_DT8_4_30_allowlist_accepts_the_table(method: str, url: str) -> None:
    assert _allowed(method, url) is None


@pytest.mark.parametrize(
    ("method", "url"),
    [
        *[
            (m, f"{_G}/users/{A.U1}/drive/root")
            for m in ("PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "POST")
        ],
        ("GET", f"{_G}/$batch"),
        ("GET", f"{_G}/users/{A.U1}/drive/items/ITEM1/permissions"),
        ("GET", f"{_G}/users/{A.U1}/drive/items/ITEM1/createLink"),
        ("GET", f"{_G}/users/{A.U1}/drive/items/ITEM1/invite"),
        ("GET", f"{_G}/users/{A.U1}/sendMail"),
        ("GET", f"{_G}/subscriptions"),
        ("GET", f"{_G}/users/{A.U1}/drive/root/delta"),
        ("GET", f"{_G}/users/{A.U1}/drive/root/search(q='x')"),
        ("GET", f"{_G}/me/drive/root"),
        ("GET", f"{_G}/sites/root"),
    ],
)
def test_DT8_4_30_allowlist_refuses_everything_else(method: str, url: str) -> None:
    assert _allowed(method, url) is not None


_TABLE = [
    ("POST", re.compile(rf"/{A.APP_TENANT}/oauth2/v2\.0/token")),
    ("GET", re.compile(r"/v1\.0/groups/[^/]+/members")),
    ("GET", re.compile(r"/v1\.0/users/[^/]+")),
    ("GET", re.compile(r"/v1\.0/users/[^/]+/drive/root(:/[^:]*)?")),
    ("GET", re.compile(r"/v1\.0/users/[^/]+/drive/items/[^/]+/(children|content)")),
]


def test_DT8_4_31_full_scan_uses_only_the_table(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds, A.default_users())
    target = A.with_users(A.make_app_only_target(creds), user_ids=[A.U1, A.U2])
    A.scan_ok(fake, target)
    for req in fake.requests:
        url = httpx.URL(req.url)
        if req.host == DOWNLOAD_HOST:
            assert req.method == "GET", req
            continue
        assert any(req.method == m and rx.fullmatch(url.path) for m, rx in _TABLE), (
            req.method,
            req.url,
        )


def _module_source(module: object) -> str:
    path = getattr(module, "__file__", None)
    assert isinstance(path, str)
    return Path(path).read_text(encoding="utf-8")


_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
_VERB_CALLS = {"post", "put", "patch", "delete", "head", "options", "request"}


def _post_owners(tree: ast.Module) -> set[str]:
    """Names of the functions that hold a "POST" literal."""
    owners: set[str] = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
            for node in ast.walk(fn):
                if isinstance(node, ast.Constant) and node.value == "POST":
                    owners.add(fn.name)
    return owners


@pytest.mark.parametrize(
    ("module", "post_only_in"),
    [
        (m365_app_only_auth, {"check_request_allowed"}),
        (spo, {"_login_post"}),
    ],
)
def test_DT8_4_32_only_get_and_post_method_literals(
    module: object, post_only_in: set[str]
) -> None:
    """Static: the app-only module and the connector have no HTTP method literal
    other than GET and POST, POST lives only where the token request is built or
    checked, and no verb helper (client.put and the like) is called."""
    tree = ast.parse(_module_source(module))
    found = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and node.value in _HTTP_METHODS
    }
    assert found <= {"GET", "POST"}, found
    assert _post_owners(tree) <= post_only_in, _post_owners(tree)
    verb_calls = [
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _VERB_CALLS
    ]
    assert verb_calls == [], verb_calls


def test_DT8_4_35_no_disguise_header_literals() -> None:
    for module in (m365_app_only_auth, spo):
        source = _module_source(module)
        for literal in ("X-Forwarded-For", "X-MS-", '"Prefer"', "'Prefer'"):
            assert literal not in source, (module, literal)
        assert not re.search(r"[\"']User-Agent[\"']\s*:\s*[\"']", source), module


# -- principle 3, honest identification ------------------------------------------------


def test_DT8_4_33_34_user_agent_and_header_set(
    creds: Credentials, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _tenant(monkeypatch, creds, A.default_users())
    A.scan_ok(fake, A.make_app_only_target(creds))
    assert fake.requests
    for req in fake.requests:
        names = {k.lower() for k in req.headers}
        assert req.headers.get("user-agent") == get_http_user_agent(), req.url
        assert names <= A.ALLOWED_HEADERS, (req.url, names)
        if req.host in ("login.microsoftonline.com", DOWNLOAD_HOST):
            assert "authorization" not in names, req.url


# -- leaks and minimisation ------------------------------------------------------------


def test_DT8_4_36_no_secret_in_logs_output_failures_or_repr(
    creds: Credentials,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _encrypt_key(creds, b"senha-sintetica-36")
    monkeypatch.setenv("DT84_KEY_PASS", "senha-sintetica-36")
    users = {
        A.U1: UserSpec({"a.txt": A.CPF_TXT}),
        A.U2: UserSpec({"b.txt": A.CPF_TXT}),
    }
    fake = _tenant(monkeypatch, creds, users)
    fake.expire_access_after(1)
    fake.drive(A.U2).forbid("/b.txt")
    fake.drive(A.U1).throttle(1, retry_after=1)
    target = _with(
        A.make_app_only_target(creds),
        "auth.credential.private_key_passphrase_from_env",
        "DT84_KEY_PASS",
    )
    logging.getLogger().setLevel(logging.DEBUG)
    with caplog.at_level(logging.DEBUG):
        conn, db, _clock, stream = A._build(fake, target)
        conn.run()
    captured = capsys.readouterr()
    pem = creds.private_key_path.read_text(encoding="ascii")
    secrets = [
        "senha-sintetica-36",
        pem.splitlines()[1],
        *[f["client_assertion"] for f in fake.token_requests],
        *re.findall(r"Bearer (\S+)", repr([r.headers for r in fake.requests])),
    ]
    assert len(secrets) > 3
    blob = "\n".join(
        [
            caplog.text,
            captured.out,
            captured.err,
            stream.getvalue(),
            repr(db.failures),
            repr(db.findings),
            repr(conn),
            repr(vars(conn)),
        ]
    )
    for secret in secrets:
        assert secret not in blob


def test_DT8_4_60_finding_keeps_no_value_in_a_real_sqlite(
    creds: Credentials,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from core.database import LocalDBManager
    from core.scanner import DataScanner

    fake = _tenant(
        monkeypatch,
        creds,
        {A.U1: UserSpec({"pessoa.txt": A.CPF_TXT + A.MAIL_TXT})},
    )
    db = LocalDBManager(str(tmp_path / "audit.db"))
    db.create_session_record("dt84_60_session")
    db.set_current_session_id("dt84_60_session")
    conn = A.connector_class()(
        target_config=A.with_users(A.make_app_only_target(creds), user_ids=[A.U1]),
        scanner=DataScanner(),
        db_manager=db,
        _transport=fake.transport,
        _interactive=False,
    )
    with caplog.at_level(logging.DEBUG):
        conn.run()
    db_rows, fs_rows, app_rows, fail_rows = db.get_findings("dt84_60_session")
    db.dispose()
    assert fs_rows, fail_rows
    assert any("CPF" in str(r.get("pattern_detected")) for r in fs_rows), fs_rows
    blob = repr([db_rows, fs_rows, app_rows, fail_rows]) + caplog.text
    for value in (A.CPF_VALUE, A.CPF_DIGITS, "pessoa.teste@exemplo.com"):
        assert value not in blob, value
