"""Simulated Microsoft tenant for the app-only acceptance tests (T8.4, #2262).

Support module, not a test file. Everything is synthetic: no network, no tenant, no real
credential. It runs in-process behind an ``httpx.MockTransport`` and **extends** (by
subclassing, without editing it) the delegated simulator in ``tests/m365_fake_graph.py``.

What it adds over ``FakeGraph``:

* the login endpoint answers **only** ``grant_type=client_credentials`` with a signed
  client assertion (PS256, ``x5t#S256``); it verifies the assertion against the test
  certificate and never issues a refresh token;
* ``/groups/{id}/members``, ``/users/{id}?$select=id,accountEnabled`` and the per-user
  drive (``/users/{id}/drive/root``, ``root:/{path}``, ``items/{id}/children|content``),
  each user with its own tree and ``driveId``;
* a closed read-only allowlist (design T8.4, section 5): anything else the connector sends
  is recorded in ``.violations`` (never raised: a handler that raised would be swallowed
  by the connector).

``.requests`` (inherited) holds every request as ``Req(method, url, headers)``.
``.assertions`` holds the decoded header and claims of every client assertion received.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import os
import re
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote, unquote

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from tests.m365_fake_graph import (
    GRAPH_HOST,
    LOGIN_HOST,
    SECRET,
    FakeGraph,
    _Item,
    _json,
)

APP_TENANT = "7e5a0000-0000-4000-8000-0000000a0001"
GRAPH_SCOPE = f"https://{GRAPH_HOST}/.default"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
DOWNLOAD_HOST = "sintetico-my.sharepoint.com"
TOKEN_PATH = f"/{APP_TENANT}/oauth2/v2.0/token"

# Request shapes the design allows (section 5). Anything else is a violation.
FORBIDDEN_PATH_FRAGMENTS = (
    "$batch",
    "/permissions",
    "/createLink",
    "/invite",
    "/sendMail",
    "/subscriptions",
    "/checkin",
    "/checkout",
    "/follow",
    "/preview",
    "/workbook",
    "/search",
    "/delta",
    "/assignSensitivityLabel",
    "/restore",
    "/copy",
    "/sites/",
)


class Credentials(NamedTuple):
    directory: Path
    certificate_path: Path
    private_key_path: Path
    certificate_sha256: str
    private_key: Any
    public_key: Any


def make_credentials(
    directory: Path, *, key_mode: int = 0o600, days_valid: int = 365
) -> Credentials:
    """Self-signed certificate and PKCS#8 PEM key, in a 0700 directory. Synthetic.

    POSIX: chmod 0700/0600 gives the mode-bit guarantee.
    Windows: mode bits are not enforced; the equivalent is a DACL restricted to the
    current user (icacls /inheritance:r /grant:r). The directory is restricted for
    every key_mode, so the design's directory-DACL check passes and never masks the
    file-level verdict. Only for the secure default (key_mode == 0o600) is the key
    FILE restricted too; for key_mode == 0o644 (the DT8.4-11 loose-key case) it is
    left unrestricted and the acceptance test simulates the permissive file DACL to
    exercise the same refusal path.
    """
    directory.mkdir(mode=0o700, exist_ok=True)
    directory.chmod(0o700)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "databoar-sintetico")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=days_valid))
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / "app-cert.pem"
    key_path = directory / "app-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    cert_path.chmod(0o644)
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    key_path.chmod(key_mode)

    # Windows: the DIRECTORY is always restricted to the current user (the design's
    # DACL check refuses inherited or shared ACEs, on every key_mode); only the key
    # FILE stays unrestricted when key_mode != 0o600, so the DT8.4-11 loose-key case
    # is decided by the file's DACL (simulated in AT8.4-9), not masked by a
    # directory refusal.
    if os.name == "nt":
        from core.l3_transformed_rows import _restrict_to_owner

        _restrict_to_owner(directory)
        if key_mode == 0o600:
            _restrict_to_owner(key_path)

    der = cert.public_bytes(serialization.Encoding.DER)
    return Credentials(
        directory,
        cert_path,
        key_path,
        hashlib.sha256(der).hexdigest(),
        key,
        cert.public_key(),
    )


def x5t_s256(certificate_sha256_hex: str) -> str:
    raw = bytes.fromhex(certificate_sha256_hex)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def sign_assertion(
    creds: Credentials, *, client_id: str, tenant: str, jti: str, lifetime: int = 300
) -> str:
    """A well-formed client assertion, signed on the test side (used by the self-check)."""
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    claims = {
        "aud": f"https://{LOGIN_HOST}/{tenant}/oauth2/v2.0/token",
        "iss": client_id,
        "sub": client_id,
        "jti": jti,
        "nbf": now,
        "iat": now,
        "exp": now + lifetime,
    }
    return jwt.encode(
        claims,
        creds.private_key,
        algorithm="PS256",
        headers={"x5t#S256": x5t_s256(creds.certificate_sha256)},
    )


class UserSpec:
    """One user of the synthetic tenant: its OneDrive tree and account state."""

    def __init__(
        self,
        tree: dict[str, Any] | None = None,
        *,
        enabled: bool | None = True,
        has_drive: bool = True,
    ) -> None:
        self.tree = tree or {}
        self.enabled = enabled  # None: the field is absent from the answer
        self.has_drive = has_drive


def group_member(guid: str, kind: str = "user") -> dict[str, str]:
    return {"@odata.type": f"#microsoft.graph.{kind}", "id": guid}


class FakeTenant(FakeGraph):
    """Login (client credentials) + Graph (groups, users, per-user drives) + download host."""

    def __init__(
        self,
        creds: Credentials,
        client_id: str,
        users: dict[str, UserSpec],
        groups: dict[str, list[dict[str, str]]] | None = None,
        *,
        tenant: str = APP_TENANT,
        page_size: int = 200,
        members_page_size: int = 100,
        token_expires_in: int = 3600,
    ) -> None:
        super().__init__(
            {},
            page_size=page_size,
            download_host=DOWNLOAD_HOST,
            token_expires_in=token_expires_in,
        )
        self.creds = creds
        self.client_id = client_id
        self.tenant = tenant
        self.users = users
        self.groups = groups or {}
        self.members_page_size = members_page_size
        self.assertions: list[dict[str, Any]] = []
        self._jtis: set[str] = set()
        self._drives: dict[str, FakeGraph] = {}
        for guid, spec in users.items():
            drive = FakeGraph(
                spec.tree, page_size=page_size, download_host=DOWNLOAD_HOST
            )
            prefix = guid[:8]
            renamed: dict[str, _Item] = {}
            for item in drive.items.values():
                item.id = f"{prefix}-{item.id}"
                renamed[item.id] = item
            drive.items = renamed
            drive.drive_id = f"DRIVE-{guid}"
            self._drives[guid] = drive
            self.items.update(renamed)  # the download host looks ids up here

    # -- views for assertions ---------------------------------------------------------

    def drive(self, guid: str) -> FakeGraph:
        return self._drives[guid]

    def requests_citing(self, text: str) -> list[str]:
        return [r.url for r in self.requests if text in r.url]

    def drive_guids_requested(self) -> set[str]:
        found: set[str] = set()
        for r in self.graph_requests():
            m = re.match(r"/v1\.0/users/([^/]+)/drive", r.path)
            if m:
                found.add(unquote(m.group(1)))
        return found

    # -- login: client credentials only ------------------------------------------------

    def _login(self, request: httpx.Request) -> httpx.Response:
        form = self._form(request)
        self.token_requests.append(form)
        if request.method != "POST" or request.url.path != TOKEN_PATH.replace(
            APP_TENANT, self.tenant
        ):
            self.violations.append(
                f"login endpoint called with {request.method} {request.url.path}"
            )
            return _json(404, {"error": "not_found"})
        if form.get("grant_type") != "client_credentials":
            self.violations.append(
                f"grant is not client_credentials: {form.get('grant_type')}"
            )
            return _json(400, {"error": "unsupported_grant_type"})
        for banned in ("client_secret", "refresh_token", "device_code", "username"):
            if banned in form:
                self.violations.append(f"{banned} sent to the token endpoint")
        expected = {
            "grant_type",
            "client_id",
            "scope",
            "client_assertion_type",
            "client_assertion",
        }
        if set(form) != expected:
            self.violations.append(f"token form fields differ: {sorted(form)}")
        if form.get("client_id") != self.client_id or form.get("scope") != GRAPH_SCOPE:
            self.violations.append("token form: client_id or scope mismatch")
            return self._oauth_error("invalid_client", 700016)
        if form.get("client_assertion_type") != ASSERTION_TYPE:
            self.violations.append("token form: wrong client_assertion_type")
            return self._oauth_error("invalid_client", 7000218)
        return self._check_assertion(form.get("client_assertion", ""))

    def _check_assertion(self, assertion: str) -> httpx.Response:
        try:
            header = jwt.get_unverified_header(assertion)
            claims = jwt.decode(
                assertion,
                self.creds.public_key,
                algorithms=["PS256"],
                audience=f"https://{LOGIN_HOST}/{self.tenant}/oauth2/v2.0/token",
                options={"verify_exp": False, "verify_nbf": False, "verify_iat": False},
            )
        except jwt.PyJWTError as exc:
            self.violations.append(f"assertion rejected: {type(exc).__name__}")
            return self._oauth_error("invalid_client", 700027)
        problems: list[str] = []
        if header.get("alg") != "PS256" or header.get("typ") != "JWT":
            problems.append(f"header alg/typ: {header.get('alg')}/{header.get('typ')}")
        if header.get("x5t#S256") != x5t_s256(self.creds.certificate_sha256):
            problems.append("header x5t#S256 does not match the certificate")
        if not (claims.get("iss") == claims.get("sub") == self.client_id):
            problems.append("iss/sub differ from the client id")
        jti = str(claims.get("jti", ""))
        if not jti or jti in self._jtis:
            problems.append("jti missing or reused")
        self._jtis.add(jti)
        try:
            lifetime = int(claims["exp"]) - int(claims["nbf"])
        except (KeyError, TypeError, ValueError):
            problems.append("exp/nbf missing")
            lifetime = 0
        if not 60 <= lifetime <= 600:
            problems.append(f"assertion lifetime out of range: {lifetime}")
        self.assertions.append(
            {"header": header, "claims": claims, "lifetime": lifetime}
        )
        if problems:
            self.violations.extend(f"assertion: {p}" for p in problems)
            return self._oauth_error("invalid_client", 700027)
        self._token_serial += 1
        self._access = f"{SECRET}AT-{self._token_serial}"
        self._expire_countdown_reset()
        return _json(
            200,
            {
                "token_type": "Bearer",
                "expires_in": self.token_expires_in,
                "access_token": self._access,
            },
        )

    # -- graph: groups, users and per-user drives -----------------------------------------

    def _graph(self, request: httpx.Request, headers: dict[str, str]) -> httpx.Response:
        if request.method != "GET":
            self.violations.append(f"graph called with {request.method} (read-only)")
            return _json(405, {"error": "method"})
        auth = headers.get("authorization", "")
        if not auth:
            self.violations.append("graph request without Authorization")
            return self._unauthorized()
        if self._access is None or auth != f"Bearer {self._access}":
            return self._unauthorized()
        if (
            self._expire_after is not None
            and self._graph_ok_calls >= self._expire_after
        ):
            self._expire_after = None
            self._access = None
            return self._unauthorized()
        self._graph_ok_calls += 1

        raw = request.url.raw_path.decode("ascii").split("?", 1)[0]
        for fragment in FORBIDDEN_PATH_FRAGMENTS:
            if fragment in raw or raw.startswith(("/v1.0/me/", "/v1.0/me")):
                self.violations.append(f"forbidden graph path: {raw}")
                return _json(403, {"error": {"code": "accessDenied"}})
        prefix = "/v1.0"
        if not raw.startswith(prefix + "/"):
            self.violations.append(f"unexpected graph path: {raw}")
            return _json(404, {"error": {"code": "itemNotFound"}})
        rest = raw[len(prefix) :]

        m = re.fullmatch(r"/groups/([^/]+)/members", rest)
        if m:
            return self._members(request, unquote(m.group(1)))
        m = re.fullmatch(r"/users/([^/]+)", rest)
        if m:
            return self._user(request, unquote(m.group(1)))
        m = re.fullmatch(r"/users/([^/]+)/drive/(.*)", rest)
        if m:
            return self._user_drive(request, unquote(m.group(1)), m.group(2))
        self.violations.append(f"unexpected graph path: {raw}")
        return _json(404, {"error": {"code": "itemNotFound"}})

    def _members(self, request: httpx.Request, group_id: str) -> httpx.Response:
        params = dict(request.url.params)
        if set(params) - {"$skiptoken"}:
            self.violations.append(f"group members called with query: {sorted(params)}")
        members = self.groups.get(group_id)
        if members is None:
            return _json(404, {"error": {"code": "itemNotFound"}})
        offset = int(params.get("$skiptoken", "0"))
        size = self.members_page_size
        body: dict[str, Any] = {"value": members[offset : offset + size]}
        if offset + size < len(members):
            body["@odata.nextLink"] = (
                f"https://{GRAPH_HOST}/v1.0/groups/{group_id}/members"
                f"?$skiptoken={offset + size}"
            )
        return _json(200, body)

    def _user(self, request: httpx.Request, guid: str) -> httpx.Response:
        if dict(request.url.params) != {"$select": "id,accountEnabled"}:
            self.violations.append(
                f"users/{{id}} must use only $select=id,accountEnabled: {dict(request.url.params)}"
            )
        spec = self.users.get(guid)
        if spec is None:
            return _json(404, {"error": {"code": "Request_ResourceNotFound"}})
        body: dict[str, Any] = {"id": guid}
        if spec.enabled is not None:
            body["accountEnabled"] = spec.enabled
        return _json(200, body)

    def _user_drive(
        self, request: httpx.Request, guid: str, tail: str
    ) -> httpx.Response:
        spec = self.users.get(guid)
        if spec is None or not spec.has_drive:
            return _json(404, {"error": {"code": "itemNotFound"}})
        drive = self._drives[guid]
        if tail == "root":
            return _json(200, drive._item_json(drive.root))
        if tail.startswith("root:"):
            return drive._by_path(tail[len("root:") :])
        m = re.fullmatch(r"items/([^/]+)(/children|/content)", tail)
        if not m:
            self.violations.append(
                f"unexpected user drive path: /users/{guid}/drive/{tail}"
            )
            return _json(404, {"error": {"code": "itemNotFound"}})
        item = drive.items.get(unquote(m.group(1)))
        if item is None:
            return _json(404, {"error": {"code": "itemNotFound"}})
        if m.group(2) == "/children":
            return drive._children(request, item)
        return drive._content(item)


def encoded(path: str) -> str:
    return quote(path, safe="/")
