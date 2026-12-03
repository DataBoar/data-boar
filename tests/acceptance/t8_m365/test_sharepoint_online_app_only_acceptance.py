"""Black-box acceptance for T8.4 (#2262): ``sharepoint_online`` in ``auth.mode: app_only``.

Source: ``docs/desenho/T8.4.md``, section "Especificacao para a aceitacao do QA"
(cases AT8.4-1 .. AT8.4-12). Written before the implementation.

STATE OF THE FEATURE: planned, **not validated, no tenant**. These tests prove behaviour
against the simulated tenant in ``tests/m365_fake_graph_app_only.py`` only. They prove
nothing about a real Microsoft 365 tenant. The proofs the design lists in "O que so um
tenant de trabalho prova" (P-1 .. P-11: PS256 assertion accepted by Entra, ``Files.Read.All``
reading ``/users/{id}/drive``, the audit log showing the app, invisibility to the file owner,
the real download host, ``Sites.Selected``, ``GroupMember.ReadBasic.All``, ``accountEnabled``
needing ``User.Read.All``, real throttling, ``parentReference.driveId`` on the drive root,
and 404 for an unprovisioned OneDrive) have **no test here, no skip and no mock**: they stay
"not validated" until a work tenant exists. Nothing in this file may be read as evidence
that the Boar reads a work tenant.

Black-box rules: the connector is driven only through its public contract (config ->
``run()`` / ``list_scope()``, findings, failures, logs) against the simulator. No network,
no real credential, only synthetic data (certificate and key generated at test time in a
0700 temporary directory; nothing versioned).

Pending marker, as the design fixes it (today ``auth.mode app_only`` ends the target with
``config_error`` "auth.mode app_only is not available yet (#2262)"):

* AT8.4-1..7, 10 and 11 expect success. ``run()`` never raises, so after it returns the
  helper ``raise_if_target_failed`` turns a recorded ``config_error``/``auth_failed``/
  ``auth_required`` into ``SharePointOnlineError``; mark: ``xfail(strict=True,
  raises=SharePointOnlineError)``.
* AT8.4-8 and AT8.4-9 use plain ``assert`` only (no ``pytest.raises`` / ``pytest.fail``):
  ``xfail(strict=True, raises=AssertionError)``.
* AT8.4-12 has no mark: it passes today (the delegated reader, through the same harness).

``test_A2206_1_17_app_only_ainda_nao_existe`` (2206.1 suite) is not touched here; it stops
holding when app-only exists and the design says these cases replace it (the dev declares the
swap in the PR). The dev removes each mark when the test passes (a passing marked test is
``XPASS(strict)`` and fails the run).
"""

from __future__ import annotations

import io
import logging
import os
import re
import stat
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from connectors.sharepoint_online_connector import SharePointOnlineError
from tests.m365_fake_graph import (
    LOGIN_HOST,
    TEST_CLIENT_ID,
    FakeClock,
    FakeDB,
    FakeGraph,
    RegexScanner,
    TtyStream,
    install_fake_dns,
    make_target,
)
from tests.m365_fake_graph_app_only import (
    APP_TENANT,
    FORBIDDEN_PATH_FRAGMENTS,
    GRAPH_SCOPE,
    Credentials,
    FakeTenant,
    UserSpec,
    group_member,
    make_credentials,
    sign_assertion,
)

# Synthetic object ids of users (GUID shape; the design refuses e-mail and UPN).
U1 = "11111111-0000-4000-8000-000000000001"
U2 = "22222222-0000-4000-8000-000000000002"
U3 = "33333333-0000-4000-8000-000000000003"
U_OUT = "99999999-0000-4000-8000-000000000009"  # exists in the tenant, never in scope
U_OFF = "44444444-0000-4000-8000-000000000004"  # disabled account
U_NODRIVE = "55555555-0000-4000-8000-000000000005"  # no OneDrive (404 on the root)
GROUP = "aaaaaaaa-0000-4000-8000-00000000000a"
NESTED_GROUP = "bbbbbbbb-0000-4000-8000-00000000000b"

CPF_TXT = "Funcionario: CPF 987.654.321-00, matricula 12.\n"
CPF_VALUE = "987.654.321-00"
CPF_DIGITS = "98765432100"
MAIL_TXT = "contato: pessoa.teste@exemplo.com\n"
CLEAN_TXT = "Ata da reuniao: revisar o cronograma do galpao.\n"

ALLOWED_HEADERS = {
    "authorization",
    "user-agent",
    "accept",
    "content-type",
    "host",
    "content-length",
    "accept-encoding",
    "connection",
}

# Design section 1: required keys of the app-only mode, without defaults.
REQUIRED_KEYS = [
    "name",
    "auth.mode",
    "auth.tenant",
    "auth.client_id",
    "auth.login_host",
    "auth.scopes",
    "auth.credential.type",
    "auth.credential.certificate_path",
    "auth.credential.private_key_path",
    "auth.credential.private_key_passphrase_from_env",
    "auth.credential.certificate_sha256",
    "auth.credential.assertion_lifetime_seconds",
    "graph.base_url",
    "download_host_suffixes",
    "drive",
    "users.source",
    "users.include_disabled",
    "users.max_users",
    "users.root_folder",
    "users.exclude_folders",
    "include_names",
    "max_depth",
    "max_file_bytes",
    "page_size",
    "max_pages_per_folder",
    "http_timeout_seconds",
    "throttle_max_wait_seconds",
]


def pending_success(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=SharePointOnlineError,
        reason=f"pendente: T8.4 (#2262) {case}: auth.mode app_only ainda nao existe",
    )


def pending_assert(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"pendente: T8.4 (#2262) {case}: auth.mode app_only ainda nao existe",
    )


# ----------------------------------------------------------------------------
# Harness
# ----------------------------------------------------------------------------


class Outcome(NamedTuple):
    db: FakeDB
    clock: FakeClock
    stream: io.StringIO
    connector: Any


def connector_class() -> type:
    import connectors.sharepoint_online_connector as mod

    return mod.SharePointOnlineConnector


def make_app_only_target(creds: Credentials, **overrides: Any) -> dict[str, Any]:
    """A valid app-only target with every key spelled out (no default anywhere)."""
    target: dict[str, Any] = {
        "name": "m365-onedrive-sintetico",
        "type": "sharepoint_online",
        "auth": {
            "mode": "app_only",
            "tenant": APP_TENANT,
            "client_id": TEST_CLIENT_ID,
            "login_host": LOGIN_HOST,
            "scopes": GRAPH_SCOPE,
            "credential": {
                "type": "certificate",
                "certificate_path": str(creds.certificate_path),
                "private_key_path": str(creds.private_key_path),
                "private_key_passphrase_from_env": None,
                "certificate_sha256": creds.certificate_sha256,
                "assertion_lifetime_seconds": 300,
            },
        },
        "graph": {"base_url": "https://graph.microsoft.com/v1.0"},
        "download_host_suffixes": [".sharepoint.com"],
        "drive": "users",
        "users": {
            "source": "list",
            "user_ids": [U1, U2],
            "include_disabled": False,
            "max_users": 500,
            "root_folder": "/",
            "exclude_folders": [],
        },
        "include_names": [],
        "max_depth": 32,
        "max_file_bytes": 100 * 1024 * 1024,
        "page_size": 200,
        "max_pages_per_folder": 10_000,
        "http_timeout_seconds": 30,
        "throttle_max_wait_seconds": 120,
    }
    target.update(overrides)
    return target


def with_users(target: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """Copy of ``target`` with ``users`` keys changed (``None`` removes the key)."""
    users = {**target["users"], **changes}
    return {**target, "users": {k: v for k, v in users.items() if v is not None}}


def _build(
    fake: FakeGraph,
    target: dict[str, Any],
    *,
    with_sinks: bool = True,
    delegated: bool = False,
) -> tuple[Any, FakeDB, FakeClock, io.StringIO]:
    db = FakeDB()
    clock = FakeClock()
    stream: io.StringIO = TtyStream() if delegated else io.StringIO()
    conn = connector_class()(
        target_config=target,
        scanner=RegexScanner() if with_sinks else None,
        db_manager=db if with_sinks else None,
        _transport=fake.transport,
        _sleep=clock.sleep,
        _monotonic=clock.monotonic,
        _prompt_stream=stream,
        _interactive=delegated,  # app-only runs with no human and no terminal
    )
    return conn, db, clock, stream


def raise_if_target_failed(db: FakeDB) -> None:
    """``run()`` records failures and returns: turn the ones that end a target into errors."""
    for _target, reason, detail in db.failures:
        if reason in {"config_error", "auth_failed", "auth_required"}:
            raise SharePointOnlineError(reason, detail)


def scan(fake: FakeGraph, target: dict[str, Any]) -> Outcome:
    conn, db, clock, stream = _build(fake, target)
    conn.run()
    return Outcome(db, clock, stream, conn)


def scan_ok(fake: FakeGraph, target: dict[str, Any]) -> Outcome:
    """``scan`` that fails with ``SharePointOnlineError`` if the target did not start."""
    out = scan(fake, target)
    raise_if_target_failed(out.db)
    return out


def paths(db: FakeDB) -> set[str]:
    return {f["path"] for f in db.findings}


def user_paths(db: FakeDB, guid: str) -> set[str]:
    return {p for p in paths(db) if p.startswith(f"onedrive:users/{guid}/")}


def failure_details(db: FakeDB, reason: str) -> list[str]:
    return [d for _t, r, d in db.failures if r == reason]


@pytest.fixture
def creds(tmp_path: Path) -> Credentials:
    return make_credentials(tmp_path / "m365-creds")


@pytest.fixture
def make_tenant(monkeypatch: pytest.MonkeyPatch, creds: Credentials):
    made: list[FakeTenant] = []

    def factory(
        users: dict[str, UserSpec],
        groups: dict[str, list[dict[str, str]]] | None = None,
        **kw: Any,
    ) -> FakeTenant:
        fake = FakeTenant(creds, TEST_CLIENT_ID, users, groups, **kw)
        install_fake_dns(monkeypatch, fake)
        made.append(fake)
        return fake

    yield factory
    for fake in made:
        # Off-allowlist request, bad assertion, secret to login, Authorization to the
        # download host: the simulator records, never raises.
        assert fake.violations == [], fake.violations


def default_users() -> dict[str, UserSpec]:
    return {
        U1: UserSpec({"ficha.txt": CPF_TXT, "ata.txt": CLEAN_TXT}),
        U2: UserSpec({"contato.txt": MAIL_TXT, "sub": {"cadastro.txt": CPF_TXT}}),
        U3: UserSpec({"outro.txt": CPF_TXT}),
        U_OUT: UserSpec({"fora.txt": CPF_TXT}),
    }


# ----------------------------------------------------------------------------
# Fixture self-check (not an acceptance case): the simulator itself is sound
# ----------------------------------------------------------------------------


def test_fake_tenant_selfcheck_issues_token_and_serves_user_drive(
    make_tenant, creds: Credentials
):
    """Guard for the simulator: a correct client gets a token and reads a user OneDrive."""
    import httpx

    fake = make_tenant({U1: UserSpec({"a.txt": CPF_TXT})})
    with httpx.Client(transport=fake.transport) as http:
        token = http.post(
            f"https://{LOGIN_HOST}/{APP_TENANT}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": TEST_CLIENT_ID,
                "scope": GRAPH_SCOPE,
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": sign_assertion(
                    creds,
                    client_id=TEST_CLIENT_ID,
                    tenant=APP_TENANT,
                    jti="selfcheck-1",
                ),
            },
        )
        assert token.status_code == 200, token.text
        assert "refresh_token" not in token.json()
        auth = {"Authorization": f"Bearer {token.json()['access_token']}"}
        root = http.get(
            f"https://graph.microsoft.com/v1.0/users/{U1}/drive/root", headers=auth
        )
        assert root.status_code == 200, root.text
        kids = http.get(
            f"https://graph.microsoft.com/v1.0/users/{U1}/drive/items/{root.json()['id']}/children",
            headers=auth,
        )
        assert [c["name"] for c in kids.json()["value"]] == ["a.txt"]
    assert fake.violations == []
    assert len(fake.assertions) == 1


# ----------------------------------------------------------------------------
# Behavioural cases (success expected; SharePointOnlineError-pending)
# ----------------------------------------------------------------------------


def test_AT8_4_1_sem_humano_le_a_lista_sem_login_consentimento_ou_aviso(
    make_tenant, creds
):
    """AT8.4-1 (principio 1): no terminal, no prompt, only the allowlisted requests."""
    fake = make_tenant(default_users())
    out = scan_ok(fake, make_app_only_target(creds))

    assert out.stream.getvalue() == ""  # nothing shown to a human, no login prompt
    assert fake.device_requests == []
    assert out.clock.sleeps == []
    assert "auth_required" not in {r for _t, r, _d in out.db.failures}
    assert user_paths(out.db, U1) and user_paths(out.db, U2)
    # Only: token POST, GET /users/{id}, drive root / children / content, download host.
    for r in fake.graph_requests():
        assert r.method == "GET", r
        assert re.match(rf"/v1\.0/users/({U1}|{U2})(/drive/.*)?$", r.path), r.path


def test_AT8_4_2_so_get_e_o_post_do_token_sem_endpoint_de_escrita(make_tenant, creds):
    """AT8.4-2 (principio 2): a full scan of two users sends only GET and the token POST."""
    fake = make_tenant(default_users())
    out = scan_ok(fake, make_app_only_target(creds))

    assert out.db.findings, "a scan with no findings proves nothing"
    methods = {r.method for r in fake.requests}
    assert methods <= {"GET", "POST"}, methods
    posts = [r for r in fake.requests if r.method == "POST"]
    assert posts, "no token request seen"
    assert all(
        r.host == LOGIN_HOST and r.path == f"/{APP_TENANT}/oauth2/v2.0/token"
        for r in posts
    ), [r.url for r in posts]
    assert all(
        r.method == "GET" for r in fake.graph_requests() + fake.download_requests()
    )
    for r in fake.requests:
        for fragment in FORBIDDEN_PATH_FRAGMENTS:
            assert fragment not in r.url, (fragment, r.url)
        assert not r.path.startswith(("/v1.0/me", "/v1.0/sites")), r.path


def test_AT8_4_3_user_agent_do_boar_sem_cabecalho_extra_e_headers_do_yaml_recusado(
    make_tenant, creds
):
    """AT8.4-3 (principio 3): honest User-Agent, only the allowed headers, no ``headers`` key."""
    fake = make_tenant(default_users())
    out = scan_ok(fake, make_app_only_target(creds))

    assert out.db.findings
    agents = {r.headers.get("user-agent", "") for r in fake.requests}
    assert len(agents) == 1, agents  # login, Graph and download send the same one
    (agent,) = agents
    assert "DataBoar" in agent and "mozilla" not in agent.lower(), agent
    for r in fake.requests:
        assert set(r.headers) <= ALLOWED_HEADERS, set(r.headers) - ALLOWED_HEADERS
    for r in fake.requests_to(LOGIN_HOST) + fake.download_requests():
        assert "authorization" not in r.headers, r.url

    # A ``headers`` key (any level of the target) is refused, with no request at all.
    fake2 = make_tenant(default_users())
    base = make_app_only_target(creds)
    for bad in (
        {**base, "headers": {"User-Agent": "Mozilla/5.0"}},
        {**base, "graph": {**base["graph"], "headers": {"X-Test": "1"}}},
    ):
        out2 = scan(fake2, bad)
        assert "config_error" in out2.db.reasons(), bad
        assert fake2.requests == []


def test_AT8_4_4_achado_sem_o_valor_do_cpf_em_achado_falha_ou_log(
    make_tenant, creds, caplog, capsys
):
    """AT8.4-4 (principio 4, minimizacao): the finding exists, the CPF value appears nowhere."""
    caplog.set_level(logging.DEBUG)
    fake = make_tenant({U1: UserSpec({"ficha.txt": CPF_TXT + MAIL_TXT})})
    target = with_users(make_app_only_target(creds), user_ids=[U1])
    out = scan_ok(fake, target)

    assert len(out.db.findings) == 1
    assert out.db.findings[0]["pattern_detected"]
    shown = capsys.readouterr()
    haystack = "\n".join(
        [out.db.as_text(), caplog.text, shown.out, shown.err, out.stream.getvalue()]
    )
    for secret in (CPF_VALUE, CPF_DIGITS, "pessoa.teste@exemplo.com"):
        assert secret not in haystack, secret


def test_AT8_4_5_grupo_le_so_os_tres_usuarios_e_ignora_o_grupo_aninhado(
    make_tenant, creds
):
    """AT8.4-5 (principio 4, grupo): three direct users are read, the nested group is not."""
    hidden = "cccccccc-0000-4000-8000-00000000000c"
    users = {**default_users(), hidden: UserSpec({"escondido.txt": CPF_TXT})}
    fake = make_tenant(
        users,
        {
            GROUP: [
                group_member(U1),
                group_member(U2),
                group_member(U3),
                group_member(NESTED_GROUP, "group"),
            ],
            NESTED_GROUP: [group_member(hidden)],
        },
    )
    target = with_users(
        make_app_only_target(creds), source="group", group_id=GROUP, user_ids=None
    )
    out = scan_ok(fake, target)

    assert fake.drive_guids_requested() == {U1, U2, U3}
    assert {p.split("/")[1] for p in paths(out.db)} == {U1, U2, U3}
    assert fake.requests_citing(NESTED_GROUP) == []
    assert fake.requests_citing(hidden) == []
    assert fake.requests_citing(U_OUT) == []


def test_AT8_4_6_lista_le_so_os_dois_guids_mesmo_com_outros_usuarios_no_tenant(
    make_tenant, creds
):
    """AT8.4-6 (principio 4, lista): only the two listed OneDrives; nobody else is requested."""
    fake = make_tenant(default_users())
    out = scan_ok(fake, make_app_only_target(creds))

    assert fake.drive_guids_requested() == {U1, U2}
    assert {p.split("/")[1] for p in paths(out.db)} == {U1, U2}
    for other in (U3, U_OUT):
        assert fake.requests_citing(other) == []
    assert all("/groups/" not in r.url for r in fake.requests)


def test_AT8_4_7_pasta_excluida_nunca_e_listada_nem_gera_achado(make_tenant, creds):
    """AT8.4-7 (principio 4, exclusao): /Pessoal is skipped by segment; /Pessoal2 is not."""
    tree = {
        "Docs": {"ok.txt": CPF_TXT},
        "Pessoal": {"cpf.txt": CPF_TXT, "sub": {"fundo.txt": CPF_TXT}},
        "Pessoal2": {"vizinha.txt": CPF_TXT},
    }
    fake = make_tenant({U1: UserSpec(tree)})
    target = with_users(
        make_app_only_target(creds), user_ids=[U1], exclude_folders=["/Pessoal"]
    )
    out = scan_ok(fake, target)

    drive = fake.drive(U1)
    skipped_ids = drive.ids_under("/Pessoal")
    assert [r.url for r in fake.requests if any(i in r.url for i in skipped_ids)] == []
    found = paths(out.db)
    assert found, "no findings: the test would prove nothing"
    assert not any("/Pessoal/" in p or p.endswith("/Pessoal") for p in found), found
    assert any(p.endswith("/Docs/ok.txt") for p in found), found
    assert any(p.endswith("/Pessoal2/vizinha.txt") for p in found), found


def test_AT8_4_8_cada_chave_obrigatoria_ausente_e_config_error_sem_requisicao(
    make_tenant, creds
):
    """AT8.4-8: for each required key removed, config_error naming the key, zero requests."""
    problems: list[str] = []
    for key in REQUIRED_KEYS + ["users.user_ids"]:
        target = make_app_only_target(creds)
        node = target
        *parents, leaf = key.split(".")
        for part in parents:
            node = node[part]
        del node[leaf]
        fake = make_tenant(default_users())
        out = scan(fake, target)
        details = failure_details(out.db, "config_error")
        if not details or not any(key in d for d in details):
            problems.append(f"{key}: details={details}")
        if fake.requests:
            problems.append(f"{key}: {len(fake.requests)} request(s) sent")
        if out.db.findings:
            problems.append(f"{key}: findings were written")
    assert problems == [], problems

    # source: group needs group_id.
    fake = make_tenant(default_users())
    target = with_users(make_app_only_target(creds), source="group", user_ids=None)
    out = scan(fake, target)
    assert any("users.group_id" in d for d in failure_details(out.db, "config_error"))
    assert fake.requests == []


def test_AT8_4_9_chave_privada_0644_e_config_error_sem_post_de_token(
    make_tenant, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AT8.4-9: a private key readable by others is refused before any token request.

    POSIX: ``chmod(0o644)`` produces exact mode 0644 (420) → the assertion is exact.
    Windows: ``chmod`` has no group/other bits; it only toggles the read-only
    attribute. ``chmod(0o644)`` leaves the file writable and ``st_mode`` reads
    0o666 (438). DT8.4-11 prescribes that on Windows the loose-key refusal is
    exercised by simulating a permissive DACL (same refusal reason), so this
    precondition asserts the documented Windows ``chmod`` effect (438) and the
    test injects the permissive DACL below.
    """
    loose = make_credentials(tmp_path / "m365-loose", key_mode=0o644)
    mode = stat.S_IMODE(loose.private_key_path.stat().st_mode)
    if os.name == "posix":
        assert mode == 0o644
    else:
        # Windows: documented chmod semantics for a file made writable.
        assert mode == 0o666
        # DT8.4-11: simulate the loose key on Windows by feeding a permissive DACL
        # to the fd-based classifier (Everyone = S-1-1-0, non-owner unprivileged).
        # This exercises the real verify_owner_containment_fd -> classify path.

        def permissive_dacl(fd: int):
            # owner (real current user SID from the real fd reader would be here)
            # we supply a fake owner + Everyone ACE; classify_windows_acl_sids
            # raises "non-owner unprivileged SID S-1-1-0".
            owner = "S-1-5-21-1000-1"
            return owner, [(owner, False), ("S-1-1-0", False)]

        import core.l3_transformed_rows as l3_mod

        monkeypatch.setattr(l3_mod, "_windows_acl_sids_from_fd", permissive_dacl)
    fake = make_tenant(default_users())
    out = scan(fake, make_app_only_target(loose))

    details = failure_details(out.db, "config_error")
    assert details, out.db.failures
    assert any("auth.credential.private_key_path" in d for d in details), details
    assert not any("not available yet" in d for d in details), details
    assert [r for r in fake.requests if r.method == "POST"] == []
    assert fake.requests == []
    assert out.db.findings == []


def test_AT8_4_10_token_vencido_no_meio_renova_com_nova_assercao_sem_refresh(
    make_tenant, creds
):
    """AT8.4-10: the token stops working mid-scan; scan ends with a new assertion, no refresh."""
    fake = make_tenant(default_users())
    fake.expire_access_after(3)  # the token dies after three good Graph calls
    out = scan_ok(fake, make_app_only_target(creds))

    assert "auth_failed" not in {r for _t, r, _d in out.db.failures}
    assert len(fake.token_requests) >= 2, "the token was not renewed"
    for form in fake.token_requests:
        assert form["grant_type"] == "client_credentials"
        assert "refresh_token" not in form
    jtis = [a["claims"]["jti"] for a in fake.assertions]
    assert len(jtis) == len(set(jtis)) >= 2, jtis  # a fresh assertion each time
    # Nothing was lost: both users are fully read.
    assert user_paths(out.db, U1) and user_paths(out.db, U2)
    # ficha.txt (CPF), contato.txt (e-mail) and sub/cadastro.txt (CPF); ata.txt is clean.
    assert len(paths(out.db)) == 3


def test_AT8_4_11_usuario_sem_onedrive_e_desabilitado_sao_pulados_com_contagens(
    make_tenant, creds
):
    """AT8.4-11: a user with no OneDrive and a disabled one are skipped; one ``skipped`` row."""
    users = {
        U1: UserSpec({"ficha.txt": CPF_TXT}),
        U_OFF: UserSpec({"desligado.txt": CPF_TXT}, enabled=False),
        U_NODRIVE: UserSpec({}, has_drive=False),
        U2: UserSpec({"cadastro.txt": CPF_TXT}),
    }
    fake = make_tenant(users)
    target = with_users(
        make_app_only_target(creds),
        user_ids=[U1, U_OFF, U_NODRIVE, U2],
        include_disabled=False,
    )
    out = scan_ok(fake, target)

    assert user_paths(out.db, U1) and user_paths(out.db, U2)
    assert user_paths(out.db, U_OFF) == set() and user_paths(out.db, U_NODRIVE) == set()
    assert fake.drive_guids_requested() == {U1, U2, U_NODRIVE}  # never the disabled one
    skipped = failure_details(out.db, "skipped")
    assert len(skipped) == 1, out.db.failures
    assert re.search(r"disabled\D{0,5}1\b", skipped[0]), skipped[0]
    assert re.search(r"no_drive\D{0,5}1\b", skipped[0]), skipped[0]
    for guid in (U_OFF, U_NODRIVE):
        assert guid not in skipped[0]  # counts only, no identity


# ----------------------------------------------------------------------------
# AT8.4-12: delegated mode intact (no mark: passes today)
# ----------------------------------------------------------------------------


def test_AT8_4_12_delegado_continua_igual(monkeypatch: pytest.MonkeyPatch):
    """AT8.4-12: a delegated scan through the same harness is unchanged.

    One representative case only. The full guarantee is the 2206.1 acceptance suite
    (``tests/test_sharepoint_online_acceptance.py``), which must stay green except
    ``test_A2206_1_17_app_only_ainda_nao_existe`` (replaced by these cases).
    """
    root = "/DataBoar-Sintetico"
    tree = {
        "DataBoar-Sintetico": {
            "a.txt": "Cliente: CPF 123.456.789-09, ficha 77.\n",
            "b.txt": CLEAN_TXT,
        },
        "Documentos": {"pessoal.txt": CPF_TXT},
    }
    fake = FakeGraph(tree)
    install_fake_dns(monkeypatch, fake)
    conn, db, _clock, stream = _build(fake, make_target(), delegated=True)
    conn.run()

    assert db.failures == []
    assert paths(db) == {f"onedrive:{root}/a.txt"}
    assert all(f["source_type"] == "filesystem" for f in db.findings)
    assert fake.violations == []
