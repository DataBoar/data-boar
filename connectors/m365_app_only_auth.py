"""App-only (client credentials + certificate) support for sharepoint_online (#2262)."""

from __future__ import annotations

import base64
import errno
import json
import os
import re
import stat
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, parse_qsl

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes
from connectors.microsoft_identity import assert_allowlisted_microsoft_token_url
from core.connector_registry import missing_required_keys

_GUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
_FORBIDDEN_SEGMENT_CHARS = frozenset("\\*<>?:|")
_FORBIDDEN_MAIL_SELECT = frozenset(
    {
        "subject",
        "from",
        "sender",
        "torecipients",
        "ccrecipients",
        "bccrecipients",
    }
)
_RESERVED_TENANTS = frozenset({"common", "consumers", "organizations"})
_LOGIN_HOST = "login.microsoftonline.com"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
GRAPH_USER_TYPE = "#microsoft.graph.user"
# Exchange Online mail listing (``exchange_online``): minimal body scan fields only.
GRAPH_MAIL_MESSAGES_SELECT = "id,hasAttachments,body"
_MAX_CREDENTIAL_FILE_BYTES = 1_048_576  # certificate and private key files

APP_ONLY_REQUIRED_KEYS = [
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


@dataclass(frozen=True)
class AppOnlyCredentialPaths:
    certificate_path: Path
    private_key_path: Path
    certificate_sha256: str
    assertion_lifetime_seconds: int
    passphrase_env: str | None


@dataclass(frozen=True)
class AppOnlyUserScope:
    source: Literal["group", "list"]
    group_id: str | None
    user_ids: tuple[str, ...]
    include_disabled: bool
    max_users: int
    root_folder: str
    root_segments: tuple[str, ...]
    exclude_folder_segments: tuple[tuple[str, ...], ...]


def config_error(message: str) -> ValueError:
    return ValueError(message)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _compact_json(value: dict[str, Any]) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def x5t_s256_hex(certificate_sha256_hex: str) -> str:
    raw = bytes.fromhex(certificate_sha256_hex)
    return _b64url(raw)


def target_forbids_headers(node: Any, *, _depth: int = 0) -> bool:
    """Return True if any mapping under *node* carries a ``headers`` key."""
    if isinstance(node, dict):
        if "headers" in node:
            return True
        return any(target_forbids_headers(v) for v in node.values())
    if isinstance(node, list):
        return any(target_forbids_headers(v) for v in node)
    return False


def _app_only_root_segments(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, str) or not raw.startswith("/"):
        raise config_error("users.root_folder must be an absolute folder path")
    body = raw[1:].rstrip("/")
    if not body:
        return ()
    segments = tuple(body.split("/"))
    for seg in segments:
        if (
            not seg
            or seg in (".", "..")
            or any(ch in _FORBIDDEN_SEGMENT_CHARS for ch in seg)
            or not seg.isprintable()
        ):
            raise config_error(
                "users.root_folder has an empty, relative or invalid segment"
            )
    return segments


def _exclude_folder_segments(
    entries: Any, root_segments: tuple[str, ...]
) -> tuple[tuple[str, ...], ...]:
    if not isinstance(entries, list):
        raise config_error("users.exclude_folders must be a list")
    out: list[tuple[str, ...]] = []
    for raw in entries:
        segs = _app_only_root_segments(raw)
        if root_segments and not _is_below_root(segs, root_segments):
            raise config_error(
                "users.exclude_folders entries must be absolute folder paths "
                "below users.root_folder"
            )
        if not root_segments and segs == ():
            raise config_error(
                "users.exclude_folders entries must be absolute folder paths "
                "below users.root_folder"
            )
        out.append(segs)
    return tuple(out)


def _is_below_root(path: tuple[str, ...], root: tuple[str, ...]) -> bool:
    if len(path) < len(root):
        return False
    return path[: len(root)] == root


def parse_app_only_user_scope(cfg: dict[str, Any]) -> AppOnlyUserScope:
    users = cfg.get("users")
    if not isinstance(users, dict):
        raise config_error("users must be a mapping")
    source = users.get("source")
    if source not in ("group", "list"):
        raise config_error("users.source must be group or list")
    group_id = users.get("group_id")
    user_ids_raw = users.get("user_ids")
    if source == "group":
        if not isinstance(group_id, str) or not _GUID.fullmatch(group_id):
            raise config_error(
                "users.group_id is required with source group and not allowed with source list"
            )
        if user_ids_raw is not None:
            raise config_error(
                "users.user_ids is required with source list and not allowed with source group"
            )
        user_ids: tuple[str, ...] = ()
    else:
        if group_id is not None:
            raise config_error(
                "users.group_id is required with source group and not allowed with source list"
            )
        if not isinstance(user_ids_raw, list) or not user_ids_raw:
            raise config_error(
                "users.user_ids must be a list of user object GUIDs (no e-mail or UPN)"
            )
        seen: set[str] = set()
        parsed: list[str] = []
        for raw in user_ids_raw:
            if not isinstance(raw, str) or not _GUID.fullmatch(raw) or "@" in raw:
                raise config_error(
                    "users.user_ids must be a list of user object GUIDs (no e-mail or UPN)"
                )
            lowered = raw.lower()
            if lowered in seen:
                raise config_error(
                    "users.user_ids must be a list of user object GUIDs (no e-mail or UPN)"
                )
            seen.add(lowered)
            parsed.append(raw)
        user_ids = tuple(parsed)
    include_disabled = users.get("include_disabled")
    if not isinstance(include_disabled, bool):
        raise config_error("users.include_disabled must be true or false")
    max_users = users.get("max_users")
    if (
        not isinstance(max_users, int)
        or isinstance(max_users, bool)
        or not 1 <= max_users <= 100_000
    ):
        raise config_error("users.max_users must be an integer between 1 and 100000")
    if source == "list" and len(user_ids) > max_users:
        raise config_error(
            "users.user_ids must be a list of user object GUIDs (no e-mail or UPN)"
        )
    root_folder_raw = users.get("root_folder")
    root_segments = _app_only_root_segments(root_folder_raw)
    root_folder = "/" + "/".join(root_segments) if root_segments else "/"
    exclude = _exclude_folder_segments(users.get("exclude_folders"), root_segments)
    return AppOnlyUserScope(
        source=source,
        group_id=group_id if source == "group" else None,
        user_ids=user_ids,
        include_disabled=include_disabled,
        max_users=max_users,
        root_folder=root_folder,
        root_segments=root_segments,
        exclude_folder_segments=exclude,
    )


def parse_app_only_credential(auth: dict[str, Any]) -> AppOnlyCredentialPaths:
    cred = auth.get("credential")
    if not isinstance(cred, dict):
        raise config_error("auth.credential must be a mapping")
    cred_type = cred.get("type")
    if cred_type != "certificate":
        raise config_error("auth.credential.type must be certificate")
    cert_path_raw = cred.get("certificate_path")
    key_path_raw = cred.get("private_key_path")
    if not isinstance(cert_path_raw, str) or not os.path.isabs(cert_path_raw):
        raise config_error(
            "auth.credential.certificate_path must be an absolute path to a PEM certificate"
        )
    if not isinstance(key_path_raw, str) or not os.path.isabs(key_path_raw):
        raise config_error(
            "auth.credential.private_key_path is refused: path is not absolute"
        )
    sha = cred.get("certificate_sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise config_error(
            "auth.credential.certificate_sha256 does not match certificate_path"
        )
    lifetime = cred.get("assertion_lifetime_seconds")
    if (
        not isinstance(lifetime, int)
        or isinstance(lifetime, bool)
        or not 60 <= lifetime <= 600
    ):
        raise config_error(
            "auth.credential.assertion_lifetime_seconds must be an integer between 60 and 600"
        )
    if "private_key_passphrase_from_env" not in cred:
        raise config_error(
            "required key auth.credential.private_key_passphrase_from_env is missing "
            "(sharepoint_online has no defaults)"
        )
    env_key = cred.get("private_key_passphrase_from_env")
    if env_key is not None and (not isinstance(env_key, str) or not env_key):
        raise config_error(
            "auth.credential.private_key_passphrase_from_env must be a variable name or null"
        )
    return AppOnlyCredentialPaths(
        certificate_path=Path(cert_path_raw),
        private_key_path=Path(key_path_raw),
        certificate_sha256=sha.lower(),
        assertion_lifetime_seconds=lifetime,
        passphrase_env=env_key,
    )


def validate_app_only_target(
    cfg: dict[str, Any], *, graph_host: str
) -> tuple[AppOnlyUserScope, AppOnlyCredentialPaths]:
    if target_forbids_headers(cfg):
        raise config_error(
            "headers are not allowed in sharepoint_online (no traffic disguise)"
        )
    if cfg.get("root_folder") is not None or cfg.get("root_folder_id") is not None:
        raise config_error("use users.root_folder in app_only mode")
    auth = cfg.get("auth")
    if not isinstance(auth, dict):
        raise config_error("auth must be a mapping")
    if "token_cache_path" in auth:
        raise config_error(
            "auth.token_cache_path is not allowed in app_only mode (no refresh token)"
        )
    missing = missing_required_keys(cfg, APP_ONLY_REQUIRED_KEYS)
    users = cfg.get("users")
    if isinstance(users, dict):
        source = users.get("source")
        if source == "group" and "group_id" not in users:
            missing = ["users.group_id", *missing]
        if source == "list" and "user_ids" not in users:
            missing = ["users.user_ids", *missing]
    if missing:
        raise config_error(
            f"required key {missing[0]} is missing (sharepoint_online has no defaults)"
        )
    tenant = auth.get("tenant")
    if (
        not isinstance(tenant, str)
        or not _GUID.fullmatch(tenant)
        or tenant.lower() in _RESERVED_TENANTS
    ):
        raise config_error(
            "auth.tenant must be the customer tenant GUID in app_only mode"
        )
    client_id = auth.get("client_id")
    if not isinstance(client_id, str) or not _GUID.fullmatch(client_id):
        raise config_error("auth.client_id must be a GUID")
    login_host = auth.get("login_host")
    if not isinstance(login_host, str) or login_host.lower() != _LOGIN_HOST:
        raise config_error(
            "auth.login_host must be login.microsoftonline.com in app_only mode (#2007)"
        )
    expected_scope = f"https://{graph_host}/.default"
    scopes = auth.get("scopes")
    if scopes != expected_scope:
        raise config_error(f"auth.scopes must be {expected_scope} in app_only mode")
    if cfg.get("drive") != "users":
        raise config_error("drive users requires auth.mode app_only")
    assert_allowlisted_microsoft_token_url(
        f"https://{login_host.lower()}/{tenant}/oauth2/v2.0/token"
    )
    cred_paths = parse_app_only_credential(auth)
    users_scope = parse_app_only_user_scope(cfg)
    return users_scope, cred_paths


def _private_key_refusal_from_containment(exc: Exception) -> str:
    # Fixed reason (design T8.4 §1): the containment message may carry the file
    # mode or an account identifier, and it is not repeated here.
    del exc
    return "auth.credential.private_key_path is refused: the file is not private to the current user"


def _on_windows() -> bool:
    return os.name == "nt"


def _git_ancestor_problem(path: Path) -> str | None:
    from connectors.git_utils import git_ancestor_problem as _git_ancestor

    return _git_ancestor(path)


def _private_dir_problem(path: Path) -> str | None:
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "its directory is a symlink or not a directory"
    if _on_windows():
        return _windows_private_dir_problem(path)
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        return "its directory must be mode 0700"
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return "its directory is not owned by the current user"
    return None


def _windows_private_dir_problem(path: Path) -> str | None:
    """Windows: the parent directory is proven by its DACL (design T8.4 §3), not by
    POSIX mode bits, which Windows does not carry. Reuse the repo's SID-only
    containment proof; an over-permissive or unreadable DACL fails closed."""
    from core.l3_transformed_rows import (
        L3ContainmentError,
        _windows_acl_sid_snapshot,
        classify_windows_acl_sids,
    )

    try:
        current, aces = _windows_acl_sid_snapshot(path)
        classify_windows_acl_sids(aces, current)
    except L3ContainmentError:
        return "its directory DACL is not restricted to the current user"
    return None


def load_app_only_credential(paths: AppOnlyCredentialPaths) -> rsa.RSAPrivateKey:
    """Open the private key through every file control and prove it matches the
    certificate. The caller signs and drops the key; it is never stored (design
    T8.4 §3). Every call repeats every control."""
    git_problem = _git_ancestor_problem(paths.private_key_path)
    if git_problem:
        raise config_error(
            f"auth.credential.private_key_path is refused: {git_problem}"
        )
    # Premise: the key directory belongs only to the current user (checked next),
    # so nobody else can change its ancestry or contents; the key file itself is
    # proven on the open descriptor below. All of this runs again at every signing.
    key_parent = paths.private_key_path.parent
    if os.path.lexists(key_parent):
        problem = _private_dir_problem(key_parent)
        if problem:
            raise config_error(
                f"auth.credential.private_key_path is refused: {problem}"
            )
    if not paths.certificate_path.is_file():
        raise config_error(
            "auth.credential.certificate_path must be an absolute path to a PEM certificate"
        )
    try:
        with paths.certificate_path.open("rb") as cert_file:
            cert_bytes = cert_file.read(_MAX_CREDENTIAL_FILE_BYTES + 1)
    except OSError:
        raise config_error(
            "auth.credential.certificate_path could not be opened"
        ) from None
    if len(cert_bytes) > _MAX_CREDENTIAL_FILE_BYTES:
        raise config_error("auth.credential.certificate_path is larger than 1 MiB")
    try:
        cert = x509.load_pem_x509_certificate(cert_bytes)
    except ValueError:
        raise config_error(
            "auth.credential.certificate_path must be an absolute path to a PEM certificate"
        ) from None
    digest = hashes.Hash(hashes.SHA256())
    digest.update(cert.public_bytes(serialization.Encoding.DER))
    if digest.finalize().hex() != paths.certificate_sha256.lower():
        raise config_error(
            "auth.credential.certificate_sha256 does not match certificate_path"
        )
    now = datetime.now(UTC)
    nbf = cert.not_valid_before_utc
    naf = cert.not_valid_after_utc
    if now < nbf or now > naf:
        raise config_error("certificate is outside its validity period")
    passphrase: bytes | None = None
    if paths.passphrase_env:
        raw = os.environ.get(paths.passphrase_env)
        if raw is None:
            raise config_error("private key could not be opened")
        passphrase = raw.encode()
    from core.l3_transformed_rows import L3ContainmentError, verify_owner_containment_fd

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(paths.private_key_path, flags)
    except OSError as exc:
        # Fixed reason (design T8.4 §1): never the operating system message.
        reason = (
            "path is a symbolic link"
            if exc.errno == errno.ELOOP
            else "the file could not be opened"
        )
        raise config_error(
            f"auth.credential.private_key_path is refused: {reason}"
        ) from None
    try:
        try:
            verify_owner_containment_fd(fd)
        except L3ContainmentError as exc:
            raise config_error(_private_key_refusal_from_containment(exc)) from None
        key_bytes = os.read(fd, _MAX_CREDENTIAL_FILE_BYTES)
    finally:
        os.close(fd)
    try:
        private_key = serialization.load_pem_private_key(key_bytes, password=passphrase)
    except (ValueError, TypeError):
        raise config_error("private key could not be opened") from None
    public_key = cert.public_key()
    if not isinstance(public_key, rsa.RSAPublicKey) or not isinstance(
        private_key, rsa.RSAPrivateKey
    ):
        raise config_error(
            "auth.credential.certificate_sha256 does not match certificate_path"
        )
    probe = b"databoar-app-only-probe"
    signature = private_key.sign(
        probe,
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH
        ),
        hashes.SHA256(),
    )
    try:
        public_key.verify(
            signature,
            probe,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH
            ),
            hashes.SHA256(),
        )
    except Exception:
        raise config_error(
            "auth.credential.certificate_sha256 does not match certificate_path"
        ) from None
    return private_key


def sign_client_assertion(
    paths: AppOnlyCredentialPaths,
    *,
    client_id: str,
    tenant: str,
    login_host: str,
) -> str:
    """Open the key (every control again), sign one assertion and drop the key."""
    private_key = load_app_only_credential(paths)
    try:
        return build_client_assertion(
            private_key=private_key,
            client_id=client_id,
            tenant=tenant,
            login_host=login_host,
            certificate_sha256=paths.certificate_sha256.lower(),
            lifetime_seconds=paths.assertion_lifetime_seconds,
        )
    finally:
        del private_key


def build_client_assertion(
    *,
    private_key: PrivateKeyTypes,
    client_id: str,
    tenant: str,
    login_host: str,
    certificate_sha256: str,
    lifetime_seconds: int,
) -> str:
    now = int(datetime.now(UTC).timestamp())
    claims = {
        "aud": f"https://{login_host}/{tenant}/oauth2/v2.0/token",
        "iss": client_id,
        "sub": client_id,
        "jti": str(uuid.uuid4()),
        "nbf": now,
        "iat": now,
        "exp": now + lifetime_seconds,
    }
    if not isinstance(private_key, rsa.RSAPrivateKey):
        raise config_error("private key could not be opened")
    # Design T8.4 §3: signed with cryptography only (no PyJWT, no msal):
    # PS256 = RSASSA-PSS, MGF1 with SHA-256 and a 32-byte salt.
    header = {
        "alg": "PS256",
        "typ": "JWT",
        "x5t#S256": x5t_s256_hex(certificate_sha256),
    }
    signing_input = f"{_b64url(_compact_json(header))}.{_b64url(_compact_json(claims))}"
    signature = private_key.sign(
        signing_input.encode("ascii"),
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
        hashes.SHA256(),
    )
    return f"{signing_input}.{_b64url(signature)}"


def _mail_select_ok(query: str | bytes) -> bool:
    raw = query.decode("ascii") if isinstance(query, bytes) else query
    params = parse_qs(raw)
    if set(params) - {"$select", "$top", "$skip", "$skiptoken"}:
        return False
    sel = params.get("$select", [""])[0]
    fields = {f.strip().lower() for f in sel.split(",") if f.strip()}
    if not fields or "id" not in fields:
        return False
    return not (fields & _FORBIDDEN_MAIL_SELECT)


def _graph_path_allowed(rest: str, *, allow_delta: bool = False) -> bool:
    # The client folder name after root:/ is request data, not route structure:
    # the deny fragments and the /sites/ rule apply to the structural part only,
    # so a folder legitimately named /search or /Docs/permissions stays readable
    # (T8.4 section 5). No fragment is removed.
    if allow_delta and re.fullmatch(r"/users/[^/]+/drive/root/delta", rest):
        return True
    if re.fullmatch(r"/users/[^/]+/messages", rest):
        return True
    if re.fullmatch(r"/users/[^/]+/messages/[^/]+/attachments", rest):
        return True
    if re.fullmatch(r"/users/[^/]+/messages/[^/]+/attachments/[^/]+/\$value", rest):
        return True
    root_marker = rest.find("root:")
    structural = rest if root_marker < 0 else rest[: root_marker + len("root:")]
    if structural.startswith("/me") or "/sites/" in structural:
        return False
    deny_fragments = (
        "$batch",
        "/permissions",
        "/createLink",
        "/invite",
        "/sendMail",
        "/subscriptions",
        "/search",
        "/workbook",
        "/preview",
        "/checkin",
        "/checkout",
        "/follow",
        "/assignSensitivityLabel",
        "/restore",
        "/copy",
    )
    if not allow_delta:
        deny_fragments = ("/delta", *deny_fragments)
    for fragment in deny_fragments:
        if fragment in structural:
            return False
    if re.fullmatch(r"/groups/[^/]+/members", rest):
        return True
    m = re.fullmatch(r"/users/([^/]+)", rest)
    if m:
        return True
    if re.fullmatch(r"/users/[^/]+/drive/root", rest):
        return True
    if re.fullmatch(r"/users/[^/]+/drive/root:/[^:]*", rest):
        return True
    m = re.fullmatch(r"/users/[^/]+/drive/items/[^/]+/children", rest)
    if m:
        return True
    m = re.fullmatch(r"/users/[^/]+/drive/items/[^/]+/content", rest)
    if m:
        return True
    if re.fullmatch(r"/users/[^/]+/messages", rest):
        return True
    if re.fullmatch(r"/users/[^/]+/messages/[^/]+/attachments", rest):
        return True
    if re.fullmatch(r"/users/[^/]+/messages/[^/]+/attachments/[^/]+/\$value", rest):
        return True
    return False


def _mail_messages_query_allowed(query: str) -> bool:
    """Our first request, or a next link: Outlook mail pages with ``$skip``, other
    Graph APIs with ``$skiptoken``, and the link repeats the original query
    (learn.microsoft.com/graph/paging). ``$select`` must be there: without it Graph
    returns every field."""
    pairs = parse_qsl(query, keep_blank_values=True)
    q = dict(pairs)
    if len(q) != len(pairs) or set(q) - {"$select", "$top", "$skip", "$skiptoken"}:
        return False
    if q.get("$select") != GRAPH_MAIL_MESSAGES_SELECT:
        return False
    if "$top" in q and not (
        re.fullmatch(r"[0-9]{1,4}", q["$top"]) and 1 <= int(q["$top"]) <= 1000
    ):
        return False
    if "$skip" in q and "$skiptoken" in q:
        return False
    if "$skip" in q and not re.fullmatch(r"[0-9]{1,18}", q["$skip"]):
        return False
    return q.get("$skiptoken") != ""


def _download_host_allowed(host: str, suffixes: tuple[str, ...]) -> bool:
    host = host.lower()
    for suffix in suffixes:
        s = suffix.lower()
        if not s.startswith("."):
            s = f".{s}"
        if host == s.lstrip(".") or host.endswith(s):
            return True
    return False


def check_request_allowed(
    *,
    mode: str,
    method: str,
    url: httpx.URL,
    tenant: str,
    login_host: str,
    graph_host: str,
    graph_prefix: bytes,
    download_suffixes: tuple[str, ...],
    allow_delta: bool = False,
) -> str | None:
    if mode != "app_only":
        return None
    if url.scheme != "https":
        return "request not in the read-only allowlist"
    if url.port not in (None, 443) or url.userinfo:
        return "request not in the read-only allowlist"
    method_u = method.upper()
    host = (url.host or "").lower()
    path = url.raw_path.decode("ascii").split("?", 1)[0]
    if method_u == "POST":
        if host != login_host.lower():
            return "request not in the read-only allowlist"
        expected = f"/{tenant}/oauth2/v2.0/token"
        if path != expected:
            return "request not in the read-only allowlist"
        return None
    if method_u != "GET":
        return "request not in the read-only allowlist"
    if host == login_host.lower():
        return "request not in the read-only allowlist"
    if host != graph_host.lower():
        if _download_host_allowed(host, download_suffixes):
            return None
        return "request not in the read-only allowlist"
    prefix = graph_prefix.decode("ascii").rstrip("/")
    if not path.startswith(prefix):
        return "request not in the read-only allowlist"
    rest = path[len(prefix) :] or "/"
    if not _graph_path_allowed(rest, allow_delta=allow_delta):
        return "request not in the read-only allowlist"
    if re.fullmatch(r"/users/[^/]+/messages", rest) and not _mail_select_ok(url.query):
        return "request not in the read-only allowlist"
    if re.fullmatch(r"/users/[^/]+", rest):
        q = parse_qs(url.query.decode())
        if set(q) != {"$select"} or q.get("$select") != ["id,accountEnabled"]:
            return "request not in the read-only allowlist"
    if re.fullmatch(r"/users/[^/]+/messages", rest):
        if not _mail_messages_query_allowed(url.query.decode()):
            return "request not in the read-only allowlist"
    return None


def folder_path_excluded(
    relative_segments: tuple[str, ...],
    exclude_folder_segments: tuple[tuple[str, ...], ...],
) -> bool:
    def fold(s: str) -> str:
        # NFKC normalization + casefold gives a stable form for Unicode strings.
        # This ensures NFC "Saúde" (composed) matches NFD "Saúde" (decomposed).
        return unicodedata.normalize("NFKC", s).casefold()

    folded = tuple(fold(s) for s in relative_segments)
    for excl in exclude_folder_segments:
        ex = tuple(fold(s) for s in excl)
        if len(folded) >= len(ex) and folded[: len(ex)] == ex:
            return True
    return False
