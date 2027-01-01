"""
Unified configuration loader for the LGPD/GDPR/CCPA audit application.
Loads YAML or JSON config; validates required keys; returns normalized dict.
Used by both CLI (main.py) and API.

Encoding: config file is read with auto-detection (UTF-8, UTF-8-sig, cp1252, latin_1)
so it works in multilingual and legacy Windows environments. Pattern files
(regex_overrides_file, ml_patterns_file, dl_patterns_file) use the optional
pattern_files_encoding key (default utf-8) with errors=replace to avoid crashes.
"""

import contextvars
import logging
import math
import re
import warnings
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from config.scan_defaults import clamp_file_sample_max_chars
from connectors.url_guard import OPT_IN_KEY, strict_opt_in
from utils.audit_log_display import assign_unique_audit_log_names
from utils.file_encoding import read_text_auto_encoding

# Optional JSON support without requiring top-level json for YAML-first flow
try:
    import json
except ImportError:
    json = None

import os

_logger = logging.getLogger(__name__)


def _warn_if_env_from_key_unset_or_empty(
    env_var_name: str, config_descriptor: str
) -> None:
    """
    Emit UserWarning when a config *_from_env key is set but the env var is missing or blank.

    Operators still get non-fatal fallback to inline ``pass``, ``user``, ``token``, etc. (issue #508).
    """
    if (os.environ.get(env_var_name) or "").strip():
        return
    warnings.warn(
        (
            f"Environment variable {env_var_name!r} is unset or empty; "
            f"{config_descriptor} falls back to inline or default values when present."
        ),
        UserWarning,
        stacklevel=3,
    )


# Same env-name prefixes as the REST credential gate (#1977 / #2086).
CREDENTIAL_ENV_PREFIXES = ("DATA_BOAR_", "REST_API_", "API_")
_CREDENTIAL_ENV_TAG = "#1977"
_REST_TARGET_TYPES = frozenset({"api", "rest", "rest_api", "http", "https"})
# Login and Graph hosts come from the target YAML (2206.1, #2261).
_M365_GRAPH_KINDS = frozenset({"sharepoint_online", "exchange_online"})

# Connectors that fall back to a default env name when the YAML names none.
_DEFAULT_ENV_CREDENTIALS: dict[str, tuple[tuple[str, str], ...]] = {
    "datadog": (
        ("api_key_from_env", "DATADOG_API_KEY"),
        ("app_key_from_env", "DATADOG_APP_KEY"),
    ),
    "hubspot": (("token_from_env", "HUBSPOT_PRIVATE_APP_TOKEN"),),
}

# Names this process reads for its own secrets or security controls.
# A target credential must not copy them. The prefix list is unchanged.
BOAR_INTERNAL_ENV_NAMES = frozenset(
    {
        "DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS",
        "DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED",
        "DATA_BOAR_CREDENTIAL_STRICT",
        "DATA_BOAR_API_KEY",
        "DATA_BOAR_CONTAINER_PYTHON",
        "DATA_BOAR_DASHBOARD_INSECURE_OPT_IN",
        "DATA_BOAR_DASHBOARD_TRANSPORT",
        "DATA_BOAR_EXPECTED_BUILD_DIGEST",
        "DATA_BOAR_HTML_CSRF_SECRET",
        "DATA_BOAR_HTTPS_CERT_FILE",
        "DATA_BOAR_HTTPS_KEY_FILE",
        "DATA_BOAR_LICENSE_ISSUER_MLDSA_PRIVATE_KEY_PEM",
        "DATA_BOAR_LICENSE_ISSUER_MLDSA_PRIVATE_KEY_PEM_FILE",
        "DATA_BOAR_LICENSE_ISSUER_PRIVATE_KEY_PASSWORD",
        "DATA_BOAR_LICENSE_ISSUER_PRIVATE_KEY_PEM",
        "DATA_BOAR_LICENSE_ISSUER_PRIVATE_KEY_PEM_FILE",
        "DATA_BOAR_LICENSE_MACHINE_STRICT",
        "DATA_BOAR_LICENSE_MLDSA_PUBLIC_KEY_PATH",
        "DATA_BOAR_LICENSE_MLDSA_PUBLIC_KEY_PEM",
        "DATA_BOAR_LICENSE_MODE",
        "DATA_BOAR_LICENSE_PATH",
        "DATA_BOAR_LICENSE_PUBLIC_KEY_PATH",
        "DATA_BOAR_LICENSE_PUBLIC_KEY_PEM",
        "DATA_BOAR_LICENSE_REVOCATION_PATH",
        "DATA_BOAR_MACHINE_SEED",
        "DATA_BOAR_MATURITY_INTEGRITY_SECRET",
        "DATA_BOAR_RELEASE_MANIFEST_PATH",
        "DATA_BOAR_TLS_POSTURE",
        "DATA_BOAR_WEBAUTHN_TOKEN_SECRET",
    }
)
# DATA_BOAR_* reads that are operational knobs, not process secrets.
# The source scan requires every read to sit in exactly one of these sets.
OPERATIONAL_ENV_NAMES = frozenset(
    {
        "DATA_BOAR_BASE",
        "DATA_BOAR_DL_ALLOW_DOWNLOAD",
        "DATA_BOAR_EXTRAS_DIR",
        "DATA_BOAR_IMAGE_VARIANT",
        "DATA_BOAR_OTEL_ENABLED",
        "DATA_BOAR_PREFILTER",
        "DATA_BOAR_SAMPLE_STATEMENT_TIMEOUT_MS",
        "DATA_BOAR_SDK_SCHEMA_CHECK",
        "DATA_BOAR_SQL_SAMPLE_LIMIT",
    }
)
_WEBAUTHN_TOKEN_ENV_DEFAULT = "DATA_BOAR_WEBAUTHN_TOKEN_SECRET"
_OPERATOR_HOSTS_ENV = "DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS"
_OPERATOR_HOSTS_UNRESTRICTED_ENV = "DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED"
_OPERATOR_STRICT_ENV = "DATA_BOAR_CREDENTIAL_STRICT"
_OPERATOR_HOSTS_TRUTHY = frozenset({"1", "true", "yes", "on"})
_credential_env_root: contextvars.ContextVar[dict[str, Any] | None] = (
    contextvars.ContextVar("credential_env_root", default=None)
)


def _nonempty_env_name(value: Any) -> str:
    return str(value or "").strip()


def internal_secret_env_names(config: dict[str, Any] | None) -> frozenset[str]:
    """Static reserved names plus names this config points at internal secrets.

    Defaults count when the config omits the key. A name resolved from an
    internal ``*_from_env`` key is reserved for this process too.
    """
    names = set(BOAR_INTERNAL_ENV_NAMES)
    names.add(_WEBAUTHN_TOKEN_ENV_DEFAULT)
    root = config if isinstance(config, dict) else _credential_env_root.get()
    api = root.get("api") if isinstance(root, dict) else None
    if not isinstance(api, dict):
        return frozenset(names)
    for key in ("api_key_from_env", "maturity_integrity_secret_from_env"):
        resolved = _nonempty_env_name(api.get(key))
        if resolved:
            names.add(resolved)
    webauthn = api.get("webauthn")
    token_name = _WEBAUTHN_TOKEN_ENV_DEFAULT
    if isinstance(webauthn, dict):
        token_name = _nonempty_env_name(
            webauthn.get("token_secret_from_env") or _WEBAUTHN_TOKEN_ENV_DEFAULT
        )
    if token_name:
        names.add(token_name)
    return frozenset(names)


def _reject_reserved_credential_env_name(env_name: str, label: str) -> None:
    """Fail closed when a credential name is reserved for this process.

    Comparison is case-insensitive so a platform that folds environment
    names cannot skip the reserved set.
    """
    folded = env_name.strip().casefold()
    if not folded:
        return
    reserved = {name.casefold() for name in internal_secret_env_names(None)}
    if folded not in reserved:
        return
    raise ValueError(
        f"{label} must not name an environment variable reserved for this "
        f"process ({_CREDENTIAL_ENV_TAG})."
    )


def _reject_reserved_interpolation(value: Any, label: str) -> None:
    """Refuse a reserved name inside a ``${...}`` credential value.

    Does not apply the prefix rule. Unprefixed vendor names stay valid.
    """
    if not isinstance(value, str):
        return
    text = value.strip()
    if not (text.startswith("${") and text.endswith("}") and len(text) > 3):
        return
    _reject_reserved_credential_env_name(text[2:-1].strip(), label)


def assert_credential_env_name(env_name: str, label: str) -> None:
    """Fail closed unless the name uses a #1977 prefix and is not reserved.

    A reserved process name is refused even when it has an allowed prefix.
    The prefix tuple itself does not change.
    """
    _reject_reserved_credential_env_name(env_name, label)
    name = env_name.strip()
    if any(name.startswith(prefix) for prefix in CREDENTIAL_ENV_PREFIXES):
        return
    raise ValueError(
        f"{label} must use one of the prefixes "
        f"{', '.join(CREDENTIAL_ENV_PREFIXES)} ({_CREDENTIAL_ENV_TAG})."
    )


def _explicit_allowed_hosts(cfg: dict[str, Any]) -> set[str]:
    raw = cfg.get("allowed_hosts")
    if not raw and isinstance(cfg.get("auth"), dict):
        raw = cfg["auth"].get("allowed_hosts") or []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return set()
    return {str(host).lower().strip() for host in raw if str(host).strip()}


def _hostname_of(value: str) -> str:
    raw = value.strip()
    if not raw:
        return ""
    if "://" in raw:
        return (urlparse(raw).hostname or "").lower()
    return raw.split("/")[0].split(":")[0].lower()


def _credential_target_kind(cfg: dict[str, Any]) -> str:
    kind = str(cfg.get("type") or "").strip().lower()
    if kind != "database":
        return kind
    return str(cfg.get("driver") or "").split("+")[0].strip().lower() or "database"


# Explicit destination key per non-REST type (#2086). Not a fallback chain.
# Kinds absent here fail closed when an env credential is set.
_HOST_DESTINATION_KINDS = frozenset(
    {
        "database",
        "postgresql",
        "postgres",
        "mysql",
        "mariadb",
        "mssql",
        "sqlserver",
        "oracle",
        "mongodb",
        "mongo",
        "redis",
        "smb",
        "cifs",
    }
)


def _credential_destination_groups(cfg: dict[str, Any]) -> list[set[str]] | None:
    """Places the secret is sent, each as a set of aliases.

    ``None`` means a vendor allowlist already binds the destination
    (#1607 HubSpot, #2007 Power BI default token host).

    Two semantics (#2086):

    * Aliases of the **same** destination (Snowflake account or
      ``<account>.snowflakecomputing.com``) share one set. One match is enough.
    * **Distinct** destinations (Dataverse/Power Apps ``org_url`` and
      ``token_url``; a custom Power BI ``token_url``) are separate sets.
      Every set must intersect ``allowed_hosts``.

    An empty set fails closed.
    """
    kind = _credential_target_kind(cfg)
    raw_auth = cfg.get("auth")
    auth = raw_auth if isinstance(raw_auth, dict) else {}
    token_url = str(auth.get("token_url") or "").strip()

    def _one(host: str) -> list[set[str]]:
        return [{host}] if host else [set()]

    if kind == "hubspot":
        return None
    if kind == "datadog":
        return None
    if kind in _M365_GRAPH_KINDS:
        # Login and Graph hosts come from the target YAML (2206.1, #2261); the
        # operator list approves them (see _vendor_fixed_destination_groups).
        return None
    if kind == "powerbi":
        if not token_url:
            return None
        return _one(_hostname_of(token_url))
    if kind in {"dataverse", "powerapps"}:
        org = str(cfg.get("org_url") or cfg.get("environment_url") or "")
        groups = _one(_hostname_of(org))
        if token_url:
            groups.extend(_one(_hostname_of(token_url)))
        return groups
    if kind == "snowflake":
        account = str(cfg.get("account") or "").strip().lower()
        if not account:
            return [set()]
        derived = (
            account
            if account.endswith(".snowflakecomputing.com")
            else f"{account}.snowflakecomputing.com"
        )
        return [{account, derived}]
    if kind == "sharepoint":
        host = _hostname_of(str(cfg.get("site_url") or cfg.get("base_url") or ""))
        return _one(host)
    if kind == "webdav":
        host = _hostname_of(
            str(cfg.get("base_url") or cfg.get("url") or cfg.get("host") or "")
        )
        return _one(host)
    if kind == "nfs":
        host = str(cfg.get("host") or cfg.get("server") or "").strip().lower()
        return _one(host)
    if kind == "object_storage":
        # The single connected host comes from the target's driver (#2306, section 3).
        # Imported here to avoid an import cycle. Unknown driver: empty group (fail closed).
        from connectors.object_storage_driver import get_driver

        try:
            driver = get_driver(str(cfg.get("driver") or ""))
        except KeyError:
            return [set()]
        return _one(driver.destination_host(cfg))
    if kind in _HOST_DESTINATION_KINDS:
        host = str(cfg.get("host") or "").strip().lower()
        if not host:
            host = _hostname_of(str(cfg.get("url") or cfg.get("base_url") or ""))
        return _one(host)
    return [set()]


_operator_hosts_unrestricted_logged = False
_operator_strict_logged = False


def _credential_host_gate_strict() -> bool:
    """True only when the operator opts into the #2103 fail-closed host gate."""
    global _operator_strict_logged
    flag = os.environ.get(_OPERATOR_STRICT_ENV, "")
    if flag.strip().casefold() not in _OPERATOR_HOSTS_TRUTHY:
        return False
    if not _operator_strict_logged:
        _operator_strict_logged = True
        _logger.warning(
            "%s is set; credential host gate is fail-closed (#2103).",
            _OPERATOR_STRICT_ENV,
        )
    return True


def _operator_host_key(value: str) -> str:
    """Host key: no scheme, no port, case-insensitive.

    Bracketed IPv6 keeps the address inside the brackets. An unbracketed value
    with more than one colon is an IPv6 literal and has no port.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" in text:
        return (urlparse(text).hostname or "").casefold()
    if text.startswith("["):
        end = text.find("]")
        inner = text[1:end] if end != -1 else text[1:]
        return inner.casefold()
    if text.count(":") == 1:
        host, _, port = text.partition(":")
        if port.isdigit():
            return host.casefold()
    return text.casefold()


def _operator_credential_hosts() -> set[str] | None:
    """Operator host keys, or None when the lab opt-out is set."""
    global _operator_hosts_unrestricted_logged
    flag = os.environ.get(_OPERATOR_HOSTS_UNRESTRICTED_ENV, "")
    if flag.strip().casefold() in _OPERATOR_HOSTS_TRUTHY:
        if not _operator_hosts_unrestricted_logged:
            _operator_hosts_unrestricted_logged = True
            _logger.warning(
                "%s is set; env-credential hosts are unrestricted (lab only).",
                _OPERATOR_HOSTS_UNRESTRICTED_ENV,
            )
        return None
    listed = os.environ.get(_OPERATOR_HOSTS_ENV, "")
    return {key for item in listed.split(",") if (key := _operator_host_key(item))}


class OperatorCredentialHostError(ValueError):
    """Host gate refusal. The message is written by us: no host value, no secret."""


def require_operator_credential_host(destinations: list[set[str]], label: str) -> None:
    """Accept env-credential destinations only when the operator listed them.

    Fail-closed regardless of DATA_BOAR_CREDENTIAL_STRICT: an unset or empty
    list refuses, unless DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED=1 (lab only,
    logged once).
    """
    allowed = _operator_credential_hosts()
    if allowed is None:
        return
    if not allowed:
        raise OperatorCredentialHostError(
            f"{label} uses an environment credential but "
            f"{_OPERATOR_HOSTS_ENV} is unset. Set a comma-separated host list "
            f"(host without port; bracket an IPv6 address) or set "
            f"{_OPERATOR_HOSTS_UNRESTRICTED_ENV}=1 for a lab process "
            f"({_CREDENTIAL_ENV_TAG})."
        )
    if not destinations:
        raise OperatorCredentialHostError(
            f"{label} destination is outside {_OPERATOR_HOSTS_ENV} "
            f"({_CREDENTIAL_ENV_TAG})."
        )
    for group in destinations:
        if not group:
            raise OperatorCredentialHostError(
                f"{label} destination is outside {_OPERATOR_HOSTS_ENV} "
                f"({_CREDENTIAL_ENV_TAG})."
            )
        for host in group:
            key = _operator_host_key(str(host or ""))
            if not key or key not in allowed:
                raise OperatorCredentialHostError(
                    f"{label} destination is outside {_OPERATOR_HOSTS_ENV}. "
                    f"allowed_hosts can only narrow that list "
                    f"({_CREDENTIAL_ENV_TAG})."
                )


def enforce_operator_credential_host_gate(
    destinations: list[set[str]], label: str
) -> None:
    """1.7.x contract: the operator host list applies only in strict mode."""
    if not _credential_host_gate_strict():
        return
    require_operator_credential_host(destinations, label)


def _assert_yaml_hosts_within_operator(cfg: dict[str, Any], label: str) -> None:
    """YAML allowed_hosts may only narrow the operator list."""
    if not _credential_host_gate_strict():
        return
    allowed = _operator_credential_hosts()
    if not allowed:
        return
    for host in _explicit_allowed_hosts(cfg):
        if _operator_host_key(host) in allowed:
            continue
        raise ValueError(
            f"{label} lists a host outside {_OPERATOR_HOSTS_ENV}. "
            f"allowed_hosts can only narrow that list ({_CREDENTIAL_ENV_TAG})."
        )


def _vendor_fixed_destination_groups(cfg: dict[str, Any]) -> list[set[str]]:
    """Hosts a vendor allowlist binds when YAML allowed_hosts is optional."""
    kind = _credential_target_kind(cfg)
    raw_auth = cfg.get("auth")
    auth = raw_auth if isinstance(raw_auth, dict) else {}
    if kind == "hubspot":
        raw = str(cfg.get("base_url") or "https://api.hubapi.com")
        return [{_operator_host_key(raw)}]
    if kind == "datadog":
        raw = str(cfg.get("base_url") or "https://api.datadoghq.com")
        return [{_operator_host_key(raw)}]
    if kind == "powerbi" and not str(auth.get("token_url") or "").strip():
        return [{"login.microsoftonline.com"}]
    if kind in _M365_GRAPH_KINDS:
        # Two distinct destinations, both from the YAML: the bearer token goes to
        # the Graph host and the device code exchange to the login host. An
        # absent host is an empty group, so strict mode fails closed.
        raw_graph = cfg.get("graph")
        graph = raw_graph if isinstance(raw_graph, dict) else {}
        login = _operator_host_key(str(auth.get("login_host") or ""))
        graph_host = _operator_host_key(str(graph.get("base_url") or ""))
        return [{login} if login else set(), {graph_host} if graph_host else set()]
    return [set()]


def _rest_env_destinations(target: dict[str, Any]) -> list[set[str]]:
    raws: list[Any] = [target.get("base_url"), target.get("url")]
    raw_auth = target.get("auth")
    auth = raw_auth if isinstance(raw_auth, dict) else {}
    raws.append(auth.get("token_url"))
    groups: list[set[str]] = []
    for raw in raws:
        key = _operator_host_key(str(raw or ""))
        if key:
            groups.append({key})
    discover = str(target.get("discover_url") or "").strip()
    if discover:
        key = _operator_host_key(discover) if "://" in discover else ""
        groups.append({key} if key else set())
    return groups


def assert_explicit_destination_allowlisted(cfg: dict[str, Any], label: str) -> None:
    """Fail closed unless every credential destination is explicitly allowlisted.

    Default load is 1.7.x-compatible (no host list). With
    DATA_BOAR_CREDENTIAL_STRICT=1 the process env
    DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS is the operator authority. YAML
    allowed_hosts can only narrow that set. Unset or empty then fails
    closed unless DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED=1 (lab only).
    """
    if not _credential_host_gate_strict():
        return
    groups = _credential_destination_groups(cfg)
    if groups is None:
        vendor = _vendor_fixed_destination_groups(cfg)
        enforce_operator_credential_host_gate(vendor, label)
        _assert_yaml_hosts_within_operator(cfg, label)
        yaml_keys = {_operator_host_key(h) for h in _explicit_allowed_hosts(cfg)}
        if yaml_keys and not all(group <= yaml_keys for group in vendor):
            raise ValueError(
                f"{label} requires an explicit allowed_hosts entry "
                f"for every destination ({_CREDENTIAL_ENV_TAG})."
            )
        return
    enforce_operator_credential_host_gate(groups, label)
    _assert_yaml_hosts_within_operator(cfg, label)
    allowed = _explicit_allowed_hosts(cfg)
    if groups and all(group & allowed for group in groups):
        return
    raise ValueError(
        f"{label} requires an explicit allowed_hosts entry "
        f"for every destination ({_CREDENTIAL_ENV_TAG})."
    )


def assert_non_rest_env_credential(
    cfg: dict[str, Any], env_name: str, label: str
) -> None:
    """Reserved-name plus optional destination allowlist for non-REST env credentials.

    The #1977 prefix applies only to REST targets (#2164). Non-REST names stay
    free, as they were before a50cb022. A reserved process name is still refused.
    Destination lists apply only when DATA_BOAR_CREDENTIAL_STRICT=1.
    """
    _reject_reserved_credential_env_name(env_name, label)
    assert_explicit_destination_allowlisted(cfg, label)


def _gate_non_rest_env_credential(
    target: dict[str, Any], env_name: str, label: str
) -> None:
    # Reserved names apply to REST and non-REST. The #1977 prefix stays on
    # REST only (connector). Non-REST checks reserved + destination here.
    _reject_reserved_credential_env_name(env_name, label)
    kind = str(target.get("type") or "").strip().lower()
    if kind in _REST_TARGET_TYPES:
        enforce_operator_credential_host_gate(_rest_env_destinations(target), label)
        _assert_yaml_hosts_within_operator(target, label)
        return
    assert_non_rest_env_credential(target, env_name, label)


def _gate_object_storage_credentials(target: dict[str, Any]) -> None:
    """Credential gate of an ``object_storage`` target (#2306, design section 3).

    1. Inline credential keys are refused (name only, never the value): at the target
       level the common list, the driver list and the driver's credential key names; in
       ``auth`` the same minus the driver's credential key names.
    2. The driver's required ``auth.*_from_env`` names must be non-empty strings.
    3. Each name uses a #1977 prefix and is not a reserved process name.
    4. Destination allowlist (only with DATA_BOAR_CREDENTIAL_STRICT=1).
    5. Warning when a referenced variable is unset or empty.

    No value is read into the dict: the connector reads the environment in ``run()``.
    An unknown driver does not fail the load (the connector records ``config_error``),
    but the common list still applies and strict mode fails closed (empty group).
    """
    from connectors.object_storage_driver import (
        COMMON_FORBIDDEN_INLINE_KEYS,
        get_driver,
    )

    prefix = f"object_storage target '{target.get('name', '?')}'"
    auth_raw = target.get("auth")
    auth: dict[str, Any] = auth_raw if isinstance(auth_raw, dict) else {}
    try:
        driver = get_driver(str(target.get("driver") or ""))
    except KeyError:
        driver = None

    credential_names: frozenset[str] = frozenset()
    driver_forbidden: frozenset[str] = frozenset()
    if driver is not None:
        credential_names = frozenset(key for key, _required in driver.credential_keys)
        driver_forbidden = frozenset(driver.forbidden_inline_keys)
    at_target = COMMON_FORBIDDEN_INLINE_KEYS | driver_forbidden | credential_names
    in_auth = (COMMON_FORBIDDEN_INLINE_KEYS | driver_forbidden) - credential_names
    for where, keys, forbidden in (("", target, at_target), ("auth.", auth, in_auth)):
        for key in sorted(str(k) for k in keys):
            if key in forbidden:
                raise ValueError(
                    f"{prefix}: {where}{key} is not accepted; "
                    f"use auth.<credential>_from_env (#2306)"
                )
    if driver is None:
        assert_explicit_destination_allowlisted(target, "object_storage target")
        return

    names: list[tuple[str, str]] = []
    for key, required in driver.credential_keys:
        if key not in auth:
            if required:
                raise ValueError(f"{prefix}: auth.{key} is required (#2306)")
            continue
        value = auth.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"{prefix}: auth.{key} must name an environment variable (#2306)"
            )
        label = f"{prefix} auth.{key}"
        assert_credential_env_name(value.strip(), label)
        names.append((key, value.strip()))
    assert_explicit_destination_allowlisted(target, "object_storage target")
    for key, env_name in names:
        _warn_if_env_from_key_unset_or_empty(env_name, f"auth.{key}")


def _notification_env_value(
    val: Any, *, interpolate: bool = True, label: str = "notification"
) -> str | None:
    """
    Resolve optional notification secrets: inline string or ${ENV_VAR} from the environment.

    ``${VAR}`` names must use the #1977 credential prefixes. ``public_base_url``
    is display text and never expands an environment variable (#2087).
    """
    if val is None:
        return None
    if not isinstance(val, str):
        return None
    t = val.strip()
    if not t:
        return None
    if t.startswith("${") and t.endswith("}"):
        if not interpolate:
            raise ValueError(
                f"{label} must not interpolate environment variables (#2087)."
            )
        var = t[2:-1].strip()
        assert_credential_env_name(var, label)
        return (os.environ.get(var) or "").strip() or None
    return t


def _normalize_vector_probe(raw: Any) -> dict[str, Any]:
    """Opt-in pgvector exposure probe (#2488). Default off."""
    defaults: dict[str, Any] = {
        "enabled": False,
        "embedding_url": "",
        "max_sample_rows": 200,
        "time_budget_seconds": 30,
    }
    if not isinstance(raw, dict):
        return dict(defaults)
    out = dict(defaults)
    out["enabled"] = bool(raw.get("enabled", False))
    url = raw.get("embedding_url")
    out["embedding_url"] = url.strip() if isinstance(url, str) else ""
    if (
        out["enabled"]
        and out["embedding_url"]
        and not out["embedding_url"].startswith("stub://")
    ):
        raise ValueError(
            "vector_probe.embedding_url must use stub:// for the built-in probe "
            "(HTTPS embedding endpoints are not implemented); "
            "set embedding_url to stub://<dim> or leave empty for V1-only."
        )
    try:
        mr = int(raw.get("max_sample_rows", defaults["max_sample_rows"]))
    except (TypeError, ValueError):
        mr = int(defaults["max_sample_rows"])
    out["max_sample_rows"] = max(1, min(10_000, mr))
    try:
        tb = float(raw.get("time_budget_seconds", defaults["time_budget_seconds"]))
    except (TypeError, ValueError):
        tb = float(defaults["time_budget_seconds"])
    out["time_budget_seconds"] = max(1.0, min(600.0, tb))
    return out


def _normalize_sql_sampling(raw: Any) -> dict[str, Any]:
    """
    Optional ``sql_sampling`` block: hierarchical ``sample_limit`` overrides for SQL targets.

    Shape::

        sql_sampling:
          overrides:
            targets:
              <target_name>:
                sample_limit: 5
                tables:
                  "schema.table": 50
                  bare_table: 20
            patterns:
              "*_audit": 100
    """
    if not isinstance(raw, dict):
        return {"overrides": {"targets": {}, "patterns": {}}}
    ov = raw.get("overrides") or {}
    if not isinstance(ov, dict):
        return {"overrides": {"targets": {}, "patterns": {}}}
    targets_raw = ov.get("targets") or {}
    if not isinstance(targets_raw, dict):
        targets_raw = {}
    patterns_raw = ov.get("patterns") or {}
    if not isinstance(patterns_raw, dict):
        patterns_raw = {}

    def _lim(val: Any) -> int | None:
        try:
            n = int(val)
        except (TypeError, ValueError):
            return None
        if n < 1:
            return None
        return min(n, 10_000)

    targets_norm: dict[str, dict[str, Any]] = {}
    for tname, tcfg in targets_raw.items():
        if not isinstance(tcfg, dict):
            continue
        name = str(tname).strip()
        if not name:
            continue
        entry: dict[str, Any] = {}
        sl = _lim(tcfg.get("sample_limit"))
        if sl is not None:
            entry["sample_limit"] = sl
        tbls = tcfg.get("tables") or {}
        if isinstance(tbls, dict):
            te: dict[str, int] = {}
            for k, v in tbls.items():
                key = str(k).strip()
                if not key:
                    continue
                lim = _lim(v)
                if lim is not None:
                    te[key] = lim
            if te:
                entry["tables"] = te
        if entry:
            targets_norm[name] = entry

    patterns_norm: dict[str, int] = {}
    for pat, v in patterns_raw.items():
        p = str(pat).strip()
        if not p:
            continue
        lim = _lim(v)
        if lim is not None:
            patterns_norm[p] = lim

    return {"overrides": {"targets": targets_norm, "patterns": patterns_norm}}


def _resolve_path_relative_to_config(base_dir: Path, rel: str) -> Path:
    """Resolve a fragment path; reject anything that does not stay under ``base_dir``.

    Relative ``..`` escapes and **absolute** paths outside the config directory
    are both rejected (GitHub #1550). An absolute path that resolves *inside*
    ``base_dir`` is allowed so operators can spell a full path next to the config.
    """
    raw = Path(rel.strip())
    base = base_dir.resolve()
    combined = raw.resolve() if raw.is_absolute() else (base / raw).resolve()
    if not combined.is_relative_to(base):
        raise ValueError(f"sql_sampling path escapes config directory: {rel!r}")
    return combined


_YAML_JSON_PARSE_ERRORS: tuple[type[BaseException], ...] = (yaml.YAMLError,)
if json is not None:
    _YAML_JSON_PARSE_ERRORS = (yaml.YAMLError, json.JSONDecodeError)


def _load_yaml_mapping(
    path: Path, *, kind: str = "sql_sampling fragment", allow_list: bool = False
) -> dict[str, Any]:
    """Root mapping of a YAML or JSON file; with *allow_list*, a list root gives {}."""
    text = read_text_auto_encoding(path)
    suffix = path.suffix.lower()
    try:
        if suffix in (".yaml", ".yml"):
            loaded = yaml.safe_load(text)
        elif suffix == ".json":
            if json is None:
                raise RuntimeError("JSON fragment requires stdlib json")
            loaded = json.loads(text)
        else:
            raise ValueError(f"Unsupported {kind} format: {path.name}")
    except _YAML_JSON_PARSE_ERRORS:
        # ``from None``: PyYAML/json include file snippets in the message; clean_error
        # walks ``__cause__`` into HTTP config-save banners (#1550).
        fmt = "JSON" if suffix == ".json" else "YAML"
        raise ValueError(f"{kind} is not valid {fmt}: {path.name}") from None
    if loaded is None or (allow_list and isinstance(loaded, list)):
        return {}
    if not isinstance(loaded, dict):
        raise ValueError(f"{kind} must be a mapping: {path.name}")
    return loaded


def _extract_sql_sampling_fragment(root: dict[str, Any]) -> dict[str, Any]:
    """Accept ``sql_sampling:`` wrapper or bare ``overrides:`` at file root."""
    if "sql_sampling" in root and isinstance(root["sql_sampling"], dict):
        return dict(root["sql_sampling"])
    if "overrides" in root and isinstance(root["overrides"], dict):
        return {"overrides": dict(root["overrides"])}
    return {}


def _merge_target_override_blocks(
    base: dict[str, Any], overlay: dict[str, Any]
) -> dict[str, Any]:
    """Deep-merge one target overrides block; ``overlay`` wins on conflicts."""
    out = dict(base)
    for k, v in overlay.items():
        if k == "tables" and isinstance(v, dict):
            prev = out.get("tables")
            if isinstance(prev, dict):
                out["tables"] = {**prev, **v}
            else:
                out["tables"] = dict(v)
        else:
            out[k] = v
    return out


def _deep_merge_sql_sampling_blocks(
    base: dict[str, Any], overlay: dict[str, Any]
) -> dict[str, Any]:
    """Merge two raw ``sql_sampling`` dicts (pre-``_normalize_sql_sampling``); ``overlay`` wins."""
    if not base:
        return dict(overlay) if overlay else {}
    if not overlay:
        return dict(base)
    bo = base.get("overrides") or {}
    oo = overlay.get("overrides") or {}
    if not isinstance(bo, dict):
        bo = {}
    if not isinstance(oo, dict):
        oo = {}
    bt = bo.get("targets") or {}
    ot = oo.get("targets") or {}
    if not isinstance(bt, dict):
        bt = {}
    if not isinstance(ot, dict):
        ot = {}
    merged_targets: dict[str, Any] = dict(bt)
    for name, tcfg in ot.items():
        if not isinstance(tcfg, dict):
            merged_targets[name] = tcfg
            continue
        if name in merged_targets and isinstance(merged_targets[name], dict):
            merged_targets[name] = _merge_target_override_blocks(
                merged_targets[name], tcfg
            )
        else:
            merged_targets[name] = dict(tcfg)
    bp = bo.get("patterns") or {}
    op = oo.get("patterns") or {}
    if not isinstance(bp, dict):
        bp = {}
    if not isinstance(op, dict):
        op = {}
    merged_patterns = {**bp, **op}
    return {"overrides": {"targets": merged_targets, "patterns": merged_patterns}}


def _merge_sql_sampling_from_files(data: dict[str, Any], config_path: Path) -> None:
    """
    Merge optional ``sql_sampling_file`` / ``sql_sampling_files`` fragments into ``data['sql_sampling']``.

    Later sources win: files in order, then inline ``sql_sampling`` in the root config.
    Mutates ``data`` in place.
    """
    paths: list[str] = []
    s1 = data.get("sql_sampling_file")
    if isinstance(s1, str) and s1.strip():
        paths.append(s1.strip())
    s2 = data.get("sql_sampling_files")
    if isinstance(s2, list):
        for x in s2:
            if isinstance(x, str) and x.strip():
                paths.append(x.strip())
    if not paths:
        return
    base_dir = config_path.parent
    merged: dict[str, Any] = {}
    for rel in paths:
        frag_path = _resolve_path_relative_to_config(base_dir, rel)
        frag_root = _load_yaml_mapping(frag_path)
        block = _extract_sql_sampling_fragment(frag_root)
        if block:
            merged = _deep_merge_sql_sampling_blocks(merged, block)
    existing = data.get("sql_sampling")
    if isinstance(existing, dict) and existing:
        data["sql_sampling"] = _deep_merge_sql_sampling_blocks(merged, existing)
    elif merged:
        data["sql_sampling"] = merged


_COMPLIANCE_FRAMEWORK_SLUG_RE = re.compile(r"^[A-Za-z0-9_]+$")
_REPO_ROOT = Path(__file__).resolve().parent.parent
_COMPLIANCE_SAMPLES_DIR = _REPO_ROOT / "docs" / "compliance-samples"


def _as_nonempty_str_list(value: Any) -> list[str]:
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    if isinstance(value, list):
        return [str(x).strip() for x in value if isinstance(x, str) and str(x).strip()]
    return []


def _dedupe_paths_preserve_order(paths: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in paths:
        p = Path(raw)
        try:
            key = str(p.resolve()) if p.exists() else raw
        except OSError:
            key = raw
        if key in seen:
            continue
        seen.add(key)
        out.append(key if p.exists() else raw)
    return out


def _resolve_compliance_framework_file(slug: str) -> Path:
    raw = str(slug).strip()
    if not _COMPLIANCE_FRAMEWORK_SLUG_RE.fullmatch(raw):
        raise ValueError(f"Invalid compliance_frameworks entry: {slug!r}")
    candidate = _COMPLIANCE_SAMPLES_DIR / f"compliance-sample-{raw}.yaml"
    if not candidate.is_file():
        raise ValueError(
            f"Unknown compliance framework {raw!r}: expected {candidate.name} "
            "under docs/compliance-samples/"
        )
    return candidate


def _resolve_existing_pattern_path(rel: str, config_path: Path | None) -> str:
    raw = rel.strip()
    if not raw:
        return raw
    p = Path(raw)
    try:
        if p.is_file():
            return str(p.resolve())
    except OSError:
        pass
    if config_path is not None:
        alt = Path(config_path).parent / raw
        try:
            if alt.is_file():
                return str(alt.resolve())
        except OSError:
            pass
    return raw


def _merge_recommendation_override_rows(
    base: list[Any], overlay: list[Any]
) -> list[dict[str, Any]]:
    """Additive list merge; later row with the same ``norm_tag_pattern`` wins."""
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for src in (base, overlay):
        for row in src:
            if not isinstance(row, dict):
                continue
            key = str(row.get("norm_tag_pattern") or "").strip()
            if not key:
                continue
            copied = dict(row)
            if key not in by_key:
                order.append(key)
            by_key[key] = copied
    return [by_key[k] for k in order]


def _recommendation_overrides_from_sample_file(path: Path) -> list[dict[str, Any]]:
    # A plain list of patterns is a valid pattern file: it has no overrides.
    root = _load_yaml_mapping(path, kind="compliance sample", allow_list=True)
    raw = root.get("recommendation_overrides")
    if not isinstance(raw, list):
        return []
    return [dict(row) for row in raw if isinstance(row, dict)]


def _warn_missing_pattern_files(out: dict[str, Any]) -> None:
    """The scan runs without a pattern file it cannot find: say so on load."""
    for key, label in (
        ("patterns_plugin_file", "patterns_plugin_file"),
        ("regex_overrides_files", "regex_overrides_file(s)"),
        ("ml_patterns_files", "ml_patterns_file(s)"),
        ("dl_patterns_file", "dl_patterns_file"),
    ):
        for path in _as_nonempty_str_list(out.get(key)):
            if not os.path.isfile(path):
                _logger.warning(
                    "%s: pattern file not found: %s. Its patterns are not applied.",
                    label,
                    path,
                )


def _compose_pattern_file_lists(
    data: dict[str, Any],
    out: dict[str, Any],
    *,
    config_path: Path | None,
) -> None:
    """
    Build ``regex_overrides_files`` / ``ml_patterns_files`` and inject sample
    ``recommendation_overrides`` (later sources win on the same key).

    Order matches ``sql_sampling_file`` then ``sql_sampling_files``: named
    frameworks first, then the singular path, then the plural list. Inline
    ``report.recommendation_overrides`` is applied last.
    """
    cfg_path = Path(config_path) if config_path is not None else None
    frameworks = _as_nonempty_str_list(data.get("compliance_frameworks"))
    out["compliance_frameworks"] = frameworks
    fw_paths = [str(_resolve_compliance_framework_file(s)) for s in frameworks]

    regex_paths = list(fw_paths)
    regex_paths.extend(
        _resolve_existing_pattern_path(rel, cfg_path)
        for rel in _as_nonempty_str_list(out.get("regex_overrides_file"))
    )
    regex_paths.extend(
        _resolve_existing_pattern_path(rel, cfg_path)
        for rel in _as_nonempty_str_list(data.get("regex_overrides_files"))
    )
    out["regex_overrides_files"] = _dedupe_paths_preserve_order(regex_paths)

    ml_paths = list(fw_paths)
    ml_paths.extend(
        _resolve_existing_pattern_path(rel, cfg_path)
        for rel in _as_nonempty_str_list(out.get("ml_patterns_file"))
    )
    ml_paths.extend(
        _resolve_existing_pattern_path(rel, cfg_path)
        for rel in _as_nonempty_str_list(data.get("ml_patterns_files"))
    )
    out["ml_patterns_files"] = _dedupe_paths_preserve_order(ml_paths)

    rec_from_files: list[dict[str, Any]] = []
    for sample in _dedupe_paths_preserve_order(
        [*out["regex_overrides_files"], *out["ml_patterns_files"]]
    ):
        p = Path(sample)
        if not p.is_file():
            continue
        rec_from_files = _merge_recommendation_override_rows(
            rec_from_files, _recommendation_overrides_from_sample_file(p)
        )
    inline = out.get("report", {}).get("recommendation_overrides")
    inline_list = list(inline) if isinstance(inline, list) else []
    if "report" not in out or not isinstance(out["report"], dict):
        out["report"] = {}
    out["report"]["recommendation_overrides"] = _merge_recommendation_override_rows(
        rec_from_files, inline_list
    )


def _normalize_operator_channel_block(d: dict[str, Any]) -> dict[str, Any]:
    """One webhook target: Slack, Teams, Telegram pair, or generic URL."""
    return {
        "generic_webhook_url": _notification_env_value(d.get("generic_webhook_url")),
        "slack_webhook_url": _notification_env_value(d.get("slack_webhook_url")),
        "teams_webhook_url": _notification_env_value(d.get("teams_webhook_url")),
        "telegram_bot_token": _notification_env_value(d.get("telegram_bot_token")),
        "telegram_chat_id": _notification_env_value(d.get("telegram_chat_id")),
    }


# --- RoPA evidence export (#837) and findings push (#838) ------------------

_ROPA_TOP_KEYS = frozenset({"controller", "defaults", "activities"})
_ROPA_CONTROLLER_KEYS = (
    "name",
    "contact",
    "representative",
    "dpo_name",
    "dpo_contact",
)
_ROPA_LIST_KEYS = (
    "data_subject_categories",
    "purposes",
    "legal_basis",
    "recipients",
    "transfers",
    "security_measures",
)
_ROPA_SCALAR_KEYS = ("retention",)
_ROPA_ACTIVITY_KEYS = _ROPA_LIST_KEYS + _ROPA_SCALAR_KEYS
_ROPA_MAX_TEXT = 2000
_ROPA_MAX_ITEMS = 100
_ROPA_MAX_ACTIVITIES = 500


def _ropa_text(value: Any, label: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{label} must be a string")
    text = str(value).strip()
    if len(text) > _ROPA_MAX_TEXT:
        raise ValueError(f"{label} is longer than {_ROPA_MAX_TEXT} characters")
    return text


def _ropa_text_list(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    items = [value] if isinstance(value, (str, int, float)) else value
    if not isinstance(items, list) or isinstance(value, bool):
        raise ValueError(f"{label} must be a string or a list of strings")
    if len(items) > _ROPA_MAX_ITEMS:
        raise ValueError(f"{label} has more than {_ROPA_MAX_ITEMS} items")
    out = [_ropa_text(v, f"{label}[]") for v in items]
    return [v for v in out if v]


def _ropa_activity_fields(raw: dict[str, Any], label: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in _ROPA_LIST_KEYS:
        out[key] = _ropa_text_list(raw.get(key), f"{label}.{key}")
    for key in _ROPA_SCALAR_KEYS:
        out[key] = _ropa_text(raw.get(key), f"{label}.{key}")
    return out


def normalize_ropa_block(raw: Any) -> dict[str, Any]:
    """Validate the optional ``ropa:`` block (Art. 30(1) fields the scan cannot know).

    Everything is optional: missing values are exported as ``A COMPLETAR``.
    Unknown keys fail loudly so a typo cannot silently drop a declared field.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("ropa must be a mapping")
    unknown = sorted(set(raw) - _ROPA_TOP_KEYS)
    if unknown:
        raise ValueError(
            f"ropa has unknown key(s) {unknown}; allowed: {sorted(_ROPA_TOP_KEYS)}"
        )

    c_raw = raw.get("controller")
    if c_raw is None:
        c_raw = {}
    if not isinstance(c_raw, dict):
        raise ValueError("ropa.controller must be a mapping")
    bad = sorted(set(c_raw) - set(_ROPA_CONTROLLER_KEYS))
    if bad:
        raise ValueError(
            f"ropa.controller has unknown key(s) {bad}; "
            f"allowed: {list(_ROPA_CONTROLLER_KEYS)}"
        )
    controller = {
        k: _ropa_text(c_raw.get(k), f"ropa.controller.{k}")
        for k in _ROPA_CONTROLLER_KEYS
    }

    d_raw = raw.get("defaults")
    if d_raw is None:
        d_raw = {}
    if not isinstance(d_raw, dict):
        raise ValueError("ropa.defaults must be a mapping")
    bad = sorted(set(d_raw) - set(_ROPA_ACTIVITY_KEYS))
    if bad:
        raise ValueError(
            f"ropa.defaults has unknown key(s) {bad}; "
            f"allowed: {list(_ROPA_ACTIVITY_KEYS)}"
        )
    defaults = _ropa_activity_fields(d_raw, "ropa.defaults")

    a_raw = raw.get("activities")
    if a_raw is None:
        a_raw = []
    if not isinstance(a_raw, list):
        raise ValueError("ropa.activities must be a list")
    if len(a_raw) > _ROPA_MAX_ACTIVITIES:
        raise ValueError(f"ropa.activities has more than {_ROPA_MAX_ACTIVITIES} items")
    activities: list[dict[str, Any]] = []
    for i, item in enumerate(a_raw):
        label = f"ropa.activities[{i}]"
        if not isinstance(item, dict):
            raise ValueError(f"{label} must be a mapping")
        bad = sorted(set(item) - set(_ROPA_ACTIVITY_KEYS) - {"target", "name"})
        if bad:
            raise ValueError(
                f"{label} has unknown key(s) {bad}; "
                f"allowed: {['target', 'name', *_ROPA_ACTIVITY_KEYS]}"
            )
        target = _ropa_text(item.get("target"), f"{label}.target")
        if not target:
            raise ValueError(f"{label}.target is required (a scan target name)")
        activities.append(
            {
                "target": target,
                "name": _ropa_text(item.get("name"), f"{label}.name"),
                **_ropa_activity_fields(item, label),
            }
        )
    return {"controller": controller, "defaults": defaults, "activities": activities}


_PUSH_FORMATS = ("json", "sarif")
_PUSH_ADAPTERS = ("webhook", "splunk_hec", "slack")
_PUSH_SCOPES = ("new", "all")
# A token written in the file is refused outright: auth is by env var NAME only.
_PUSH_LITERAL_SECRET_KEYS = frozenset(
    {
        "token",
        "auth_token",
        "authorization",
        "password",
        "pass",
        "secret",
        "api_key",
        "apikey",
        "bearer_token",
        "hec_token",
    }
)
_PUSH_KNOWN_KEYS = frozenset(
    {
        "enabled",
        "url",
        "format",
        "adapter",
        "auth_env",
        "auth_header",
        "auth_scheme",
        "findings_scope",
        "max_findings",
        "max_payload_bytes",
        "timeout_seconds",
        "max_attempts",
        "allow_private_networks",
        "hec_index",
        "hec_source",
        "hec_sourcetype",
        "payload_template",
        "webhook_env",
    }
)
_PUSH_TEMPLATE_SECTIONS = ("session", "finding")
_PUSH_TEMPLATE_OUT_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_PUSH_TEMPLATE_SESSION_SOURCES = frozenset(
    {
        "session_id",
        "previous_session_id",
        "new_findings_count",
        "resolved_count",
        "delta_available",
        "findings_scope",
        "findings_included",
        "findings_truncated",
        "total_findings",
        "high",
        "medium",
        "low",
        "scan_failures",
    }
)
_PUSH_TEMPLATE_FINDING_SOURCES = frozenset(
    {
        "fingerprint",
        "source_type",
        "target",
        "location",
        "patterns",
        "sensitivity",
        "norm_tag",
        "is_new",
        "derived_from_pii",
        "v2_score",
        "v2_rows_sampled",
    }
)
_PUSH_HEADER_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_PUSH_SCHEME_RE = re.compile(r"^[A-Za-z0-9._~+-]{0,32}$")
_PUSH_HEC_LABEL_RE = re.compile(r"^[A-Za-z0-9_.:-]{0,64}$")
_LOOPBACK_NAMES = frozenset({"localhost", "localhost."})


def _is_loopback_host_literal(host: str) -> bool:
    """True for ``localhost`` or a loopback IP literal (no DNS involved)."""
    import ipaddress

    h = (host or "").strip().strip("[]").lower()
    if h in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _normalize_payload_template(
    raw: Any, *, label: str, fmt: str
) -> dict[str, dict[str, str]] | None:
    """Optional consumer field map for the generic webhook adapter (#2487)."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{label}.payload_template must be a mapping")
    extra = sorted(set(raw) - set(_PUSH_TEMPLATE_SECTIONS))
    if extra:
        raise ValueError(
            f"{label}.payload_template has unknown section(s) {extra}; "
            f"allowed sections: {list(_PUSH_TEMPLATE_SECTIONS)}"
        )
    if fmt != "json":
        raise ValueError(f"{label}.payload_template requires format json (not {fmt!r})")

    def _section(
        section_raw: Any, section: str, allow: frozenset[str]
    ) -> dict[str, str]:
        if section_raw is None:
            return {}
        if not isinstance(section_raw, dict):
            raise ValueError(f"{label}.payload_template.{section} must be a mapping")
        out: dict[str, str] = {}
        for out_key, src in section_raw.items():
            ok = str(out_key).strip()
            if not _PUSH_TEMPLATE_OUT_KEY_RE.fullmatch(ok):
                raise ValueError(
                    f"{label}.payload_template.{section} has invalid output key "
                    f"{out_key!r}"
                )
            source = str(src).strip()
            if source not in allow:
                raise ValueError(
                    f"{label}.payload_template.{section}.{ok} source {source!r} "
                    "is not allowlisted"
                )
            out[ok] = source
        return out

    finding = _section(raw.get("finding"), "finding", _PUSH_TEMPLATE_FINDING_SOURCES)
    if not finding:
        raise ValueError(
            f"{label}.payload_template.finding is required and must be non-empty"
        )
    session = _section(raw.get("session"), "session", _PUSH_TEMPLATE_SESSION_SOURCES)
    return {"session": session, "finding": finding}


def validate_findings_push_url(url: str) -> None:
    """Syntactic URL rules for the findings push (no DNS, no secrets in output).

    ``https`` is required; plain ``http`` only for a loopback host. A URL that
    embeds ``user:pass@`` credentials is refused. Error text never echoes the URL.
    """
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("notifications.findings_push.url must be an http(s) URL")
    if not parsed.hostname:
        raise ValueError("notifications.findings_push.url must include a host")
    if (
        parsed.username is not None
        or parsed.password is not None
        or "@" in (parsed.netloc or "")
    ):
        raise ValueError(
            "notifications.findings_push.url must not embed credentials "
            "(use auth_env for the token)"
        )
    if parsed.fragment:
        raise ValueError("notifications.findings_push.url must not have a fragment")
    if scheme == "http" and not _is_loopback_host_literal(parsed.hostname):
        raise ValueError(
            "notifications.findings_push.url must use https "
            "(plain http is accepted only for a loopback host)"
        )
    try:
        parsed.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError as exc:
        raise ValueError("notifications.findings_push.url has an invalid port") from exc


def _push_int(raw: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    val = raw.get(key)
    if val in (None, ""):
        return default
    if isinstance(val, bool):
        raise ValueError(f"notifications.findings_push.{key} must be an integer")
    try:
        n = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"notifications.findings_push.{key} must be an integer"
        ) from exc
    return max(lo, min(n, hi))


def normalize_findings_push(raw: Any) -> dict[str, Any]:
    """Validate ``notifications.findings_push`` (SIEM / webhook push, #838)."""
    label = "notifications.findings_push"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{label} must be a mapping")
    literal = sorted(k for k in raw if str(k).lower() in _PUSH_LITERAL_SECRET_KEYS)
    if literal:
        raise ValueError(
            f"{label} must not contain a literal secret ({literal}); "
            "set auth_env to the NAME of an environment variable instead"
        )
    unknown = sorted(set(raw) - _PUSH_KNOWN_KEYS)
    if unknown:
        raise ValueError(
            f"{label} has unknown key(s) {unknown}; allowed: {sorted(_PUSH_KNOWN_KEYS)}"
        )

    enabled = bool(raw.get("enabled", False))
    fmt = str(raw.get("format") or "json").strip().lower()
    if fmt not in _PUSH_FORMATS:
        raise ValueError(f"{label}.format must be one of {list(_PUSH_FORMATS)}")
    adapter = str(raw.get("adapter") or "webhook").strip().lower()
    if adapter not in _PUSH_ADAPTERS:
        raise ValueError(f"{label}.adapter must be one of {list(_PUSH_ADAPTERS)}")
    scope = str(raw.get("findings_scope") or "new").strip().lower()
    if scope not in _PUSH_SCOPES:
        raise ValueError(f"{label}.findings_scope must be one of {list(_PUSH_SCOPES)}")

    webhook_env = str(raw.get("webhook_env") or "").strip()
    if webhook_env and adapter != "slack":
        raise ValueError(f"{label}.webhook_env is only valid when adapter is slack")
    if adapter == "slack" and webhook_env:
        assert_credential_env_name(webhook_env, f"{label}.webhook_env")

    auth_env = str(raw.get("auth_env") or "").strip()
    if auth_env:
        assert_credential_env_name(auth_env, f"{label}.auth_env")
    if adapter == "slack" and auth_env:
        raise ValueError(f"{label}.auth_env is not used when adapter is slack")

    header = str(raw.get("auth_header") or "").strip()
    scheme_raw = raw.get("auth_scheme")
    if adapter == "slack":
        if fmt != "json":
            raise ValueError(f"{label}.format must be json when adapter is slack")
        if raw.get("payload_template"):
            raise ValueError(
                f"{label}.payload_template is not supported when adapter is slack"
            )
        for hec_key in ("hec_index", "hec_source", "hec_sourcetype"):
            if str(raw.get(hec_key) or "").strip():
                raise ValueError(f"{label}.{hec_key} is not used when adapter is slack")
    if adapter == "splunk_hec":
        # Fixed by the adapter; the normalized form carries the fixed values, so
        # re-normalizing an already-normalized block stays valid (idempotent).
        if (header and header != "Authorization") or (
            scheme_raw is not None and str(scheme_raw).strip() not in ("", "Splunk")
        ):
            raise ValueError(
                f"{label}.auth_header / auth_scheme are fixed by adapter splunk_hec "
                "(Authorization: Splunk <token>)"
            )
        header, scheme_raw = "Authorization", "Splunk"
    if not header:
        header = "Authorization"
    if not _PUSH_HEADER_RE.fullmatch(header):
        raise ValueError(f"{label}.auth_header is not a valid header name")
    scheme = "Bearer" if scheme_raw is None else str(scheme_raw).strip()
    if not _PUSH_SCHEME_RE.fullmatch(scheme):
        raise ValueError(f"{label}.auth_scheme is not a valid scheme token")

    url = ""
    if adapter == "slack":
        if _notification_env_value(raw.get("url"), label=f"{label}.url"):
            raise ValueError(
                f"{label}.url must not be set when adapter is slack "
                f"(use {label}.webhook_env for the environment variable name)"
            )
        if enabled and not webhook_env:
            raise ValueError(
                f"{label}.webhook_env is required when adapter is slack and enabled"
            )
    else:
        url = _notification_env_value(raw.get("url"), label=f"{label}.url") or ""
        if url:
            validate_findings_push_url(url)
            if auth_env:
                enforce_operator_credential_host_gate(
                    [{_operator_host_key(url)}], f"{label}.auth_env"
                )
        elif enabled:
            raise ValueError(f"{label}.url is required when {label}.enabled is true")

    hec: dict[str, str] = {}
    for key in ("hec_index", "hec_source", "hec_sourcetype"):
        val = str(raw.get(key) or "").strip()
        if not _PUSH_HEC_LABEL_RE.fullmatch(val):
            raise ValueError(f"{label}.{key} contains unsupported characters")
        hec[key] = val

    payload_template = None
    if adapter != "slack":
        payload_template = _normalize_payload_template(
            raw.get("payload_template"), label=label, fmt=fmt
        )

    return {
        "enabled": enabled,
        "url": url,
        "webhook_env": webhook_env,
        "format": fmt,
        "adapter": adapter,
        "auth_env": auth_env,
        "auth_header": header,
        "auth_scheme": scheme,
        "findings_scope": scope,
        "max_findings": _push_int(raw, "max_findings", 5000, 1, 100_000),
        "max_payload_bytes": _push_int(
            raw, "max_payload_bytes", 5 * 1024 * 1024, 4096, 50 * 1024 * 1024
        ),
        "timeout_seconds": _push_int(raw, "timeout_seconds", 15, 1, 120),
        "max_attempts": _push_int(raw, "max_attempts", 3, 1, 5),
        "allow_private_networks": strict_opt_in(raw.get("allow_private_networks")),
        "payload_template": payload_template,
        **hec,
    }


_ITSM_PROVIDERS = ("jira", "servicenow")
_ITSM_SCOPES = ("new", "all")
_ITSM_ON_DUPLICATE = ("comment", "skip")
_ITSM_LITERAL_SECRET_KEYS = _PUSH_LITERAL_SECRET_KEYS
_ITSM_KNOWN_KEYS = frozenset(
    {
        "enabled",
        "provider",
        "base_url",
        "auth_env",
        "user_env",
        "auth_scheme",
        "project_key",
        "issue_type",
        "findings_scope",
        "on_duplicate",
        "timeout_seconds",
        "max_attempts",
        "max_findings",
        "allow_private_networks",
        "dedupe_db_path",
        "dedupe_secret_env",
    }
)


def _itsm_int(raw: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    label = "notifications.itsm"
    val = raw.get(key)
    if val in (None, ""):
        return default
    if isinstance(val, bool):
        raise ValueError(f"{label}.{key} must be an integer")
    try:
        n = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}.{key} must be an integer") from exc
    return max(lo, min(n, hi))


def normalize_itsm(raw: Any) -> dict[str, Any]:
    """Validate ``notifications.itsm`` (Jira / ServiceNow incidents, #2487)."""
    label = "notifications.itsm"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{label} must be a mapping")
    literal = sorted(k for k in raw if str(k).lower() in _ITSM_LITERAL_SECRET_KEYS)
    if literal:
        raise ValueError(
            f"{label} must not contain a literal secret ({literal}); "
            "set auth_env to the NAME of an environment variable instead"
        )
    unknown = sorted(set(raw) - _ITSM_KNOWN_KEYS)
    if unknown:
        raise ValueError(
            f"{label} has unknown key(s) {unknown}; allowed: {sorted(_ITSM_KNOWN_KEYS)}"
        )

    enabled = bool(raw.get("enabled", False))
    provider = str(raw.get("provider") or "jira").strip().lower()
    if provider not in _ITSM_PROVIDERS:
        raise ValueError(f"{label}.provider must be one of {list(_ITSM_PROVIDERS)}")

    scope = str(raw.get("findings_scope") or "new").strip().lower()
    if scope not in _ITSM_SCOPES:
        raise ValueError(f"{label}.findings_scope must be one of {list(_ITSM_SCOPES)}")

    on_dup = str(raw.get("on_duplicate") or "comment").strip().lower()
    if on_dup not in _ITSM_ON_DUPLICATE:
        raise ValueError(
            f"{label}.on_duplicate must be one of {list(_ITSM_ON_DUPLICATE)}"
        )

    auth_env = str(raw.get("auth_env") or "").strip()
    if auth_env:
        assert_credential_env_name(auth_env, f"{label}.auth_env")

    user_env = str(raw.get("user_env") or "").strip()
    if user_env:
        assert_credential_env_name(user_env, f"{label}.user_env")

    scheme_raw = raw.get("auth_scheme")
    scheme = "Bearer" if scheme_raw is None else str(scheme_raw).strip()
    if scheme and not _PUSH_SCHEME_RE.fullmatch(scheme):
        raise ValueError(f"{label}.auth_scheme is not a valid scheme token")
    if scheme.lower() == "basic":
        scheme = "Basic"
    if user_env and scheme == "Bearer":
        scheme = "Basic"

    base_url = (
        _notification_env_value(raw.get("base_url"), label=f"{label}.base_url") or ""
    )
    if base_url:
        validate_findings_push_url(base_url)
        if auth_env:
            enforce_operator_credential_host_gate(
                [{_operator_host_key(base_url)}], f"{label}.auth_env"
            )
    elif enabled:
        raise ValueError(f"{label}.base_url is required when {label}.enabled is true")

    project_key = str(raw.get("project_key") or "").strip()
    issue_type = str(raw.get("issue_type") or "Task").strip()
    if enabled and provider == "jira":
        if not project_key:
            raise ValueError(
                f"{label}.project_key is required when provider is jira and enabled"
            )
        if not issue_type:
            raise ValueError(f"{label}.issue_type must be non-empty for jira")

    if enabled and not auth_env:
        raise ValueError(f"{label}.auth_env is required when {label}.enabled is true")
    if enabled and provider == "servicenow" and scheme == "Basic" and not user_env:
        raise ValueError(
            f"{label}.user_env is required for servicenow Basic auth when enabled"
        )
    if enabled and provider == "jira" and scheme == "Basic" and not user_env:
        raise ValueError(
            f"{label}.user_env is required for jira Basic auth when enabled"
        )

    dedupe_db_path = str(raw.get("dedupe_db_path") or "").strip()
    dedupe_secret_env = str(raw.get("dedupe_secret_env") or "").strip()
    if dedupe_secret_env:
        assert_credential_env_name(dedupe_secret_env, f"{label}.dedupe_secret_env")

    return {
        "enabled": enabled,
        "provider": provider,
        "base_url": base_url,
        "auth_env": auth_env,
        "user_env": user_env,
        "auth_scheme": scheme,
        "project_key": project_key,
        "issue_type": issue_type,
        "findings_scope": scope,
        "on_duplicate": on_dup,
        "max_findings": _itsm_int(raw, "max_findings", 100, 1, 10_000),
        "timeout_seconds": _itsm_int(raw, "timeout_seconds", 15, 1, 120),
        "max_attempts": _itsm_int(raw, "max_attempts", 3, 1, 5),
        "allow_private_networks": strict_opt_in(raw.get("allow_private_networks")),
        "dedupe_db_path": dedupe_db_path,
        "dedupe_secret_env": dedupe_secret_env,
    }


def peek_sqlite_path(path: str | Path) -> str:
    """Read ``sqlite_path`` without validating target credentials (#2164)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    raw = read_text_auto_encoding(path)
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        data = yaml.safe_load(raw)
    elif suffix == ".json":
        if json is None:
            raise RuntimeError("JSON config requires stdlib json")
        data = json.loads(raw)
    else:
        raise ValueError(f"Unsupported config format: {suffix}. Use .yaml or .json")
    if not isinstance(data, dict):
        raise ValueError("Config root must be a dict")
    return str(data.get("sqlite_path") or "audit_results.db")


def load_config(path: str | Path) -> dict[str, Any]:
    """
    Load configuration from a YAML or JSON file.
    Supports unified schema: targets[], file_scan, report, api, sqlite_path, scan,
    ml_patterns_file, dl_patterns_file, regex_overrides_file (and plural list keys),
    optional compliance_frameworks, sensitivity_detection, learned_patterns,
    optional sql_sampling_file / sql_sampling_files (YAML fragments merged into
    sql_sampling before normalize).
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    raw = read_text_auto_encoding(path)
    suffix = path.suffix.lower()

    if suffix in (".yaml", ".yml"):
        data = yaml.safe_load(raw)
    elif suffix == ".json":
        if json is None:
            raise RuntimeError("JSON config requires stdlib json")
        data = json.loads(raw)
    else:
        raise ValueError(f"Unsupported config format: {suffix}. Use .yaml or .json")

    if not isinstance(data, dict):
        raise ValueError("Config root must be a dict")

    return normalize_config(data, config_path=path)


def normalize_config(
    data: dict[str, Any], *, config_path: str | Path | None = None
) -> dict[str, Any]:
    """Normalize config. See ``_normalize_config_body`` for the schema contract."""
    if not isinstance(data, dict):
        raise ValueError("Config root must be a dict")
    token = _credential_env_root.set(data)
    try:
        return _normalize_config_body(data, config_path=config_path)
    finally:
        _credential_env_root.reset(token)


def _normalize_config_body(
    data: dict[str, Any], *, config_path: str | Path | None = None
) -> dict[str, Any]:
    """
    Normalize config to unified schema. Accepts legacy shapes (e.g. databases[] from config.json).

    When ``config_path`` is set, optional ``sql_sampling_file`` / ``sql_sampling_files`` entries
    are loaded relative to that file's directory and merged into ``sql_sampling`` (inline wins).
    Optional ``regex_overrides_files`` / ``ml_patterns_files`` / ``compliance_frameworks`` are
    composed the same way (later sources win on the same pattern name / term / norm_tag_pattern);
    sample ``recommendation_overrides`` are merged into ``report.recommendation_overrides``.

    Emits a logging WARNING (and stderr via default/lastResort handlers) when the obsolete
    ``scan_scope:`` key is detected (produces no targets). The canonical key is ``targets:``
    — see workspace fact in AGENTS.md.
    """
    if "scan_scope" in data:
        _logger.warning(
            "[data-boar] config key 'scan_scope:' is obsolete and will be ignored. "
            "Use 'targets:' instead. See docs/USAGE.md for the canonical config format."
        )

    if not isinstance(data, dict):
        raise ValueError("Config root must be a dict")
    data = dict(data)
    if config_path is not None:
        _merge_sql_sampling_from_files(data, Path(config_path))

    out: dict[str, Any] = {}

    # Targets: prefer 'targets'; fallback: build from 'databases' + file_scan
    if "targets" in data:
        out["targets"] = list(data["targets"] or [])
    else:
        out["targets"] = []
        for db in data.get("databases") or []:
            out["targets"].append(
                {
                    "name": db.get("name", "unknown"),
                    "type": "database",
                    "driver": db.get("driver", "postgresql+psycopg2"),
                    "host": db.get("host", "localhost"),
                    "port": int(db.get("port", 5432)),
                    "user": db.get("user", ""),
                    "pass": db.get("password", db.get("pass", "")),
                    "database": db.get("database", ""),
                }
            )
        fs = data.get("file_scan") or {}
        for directory in fs.get("directories") or []:
            out["targets"].append(
                {
                    "name": Path(directory).name or "filesystem",
                    "type": "filesystem",
                    "path": directory,
                    "recursive": fs.get("recursive", True),
                }
            )

    # File scan defaults: all compatible extensions when not specified (see connectors.filesystem_connector.SUPPORTED_EXTENSIONS)
    def _normalize_file_passwords(pw: Any) -> dict[str, str]:
        """Normalize file_passwords to dict mapping extension or 'default' to password string. Used for password-protected PDF/ZIP/PPTX."""
        if not pw or not isinstance(pw, dict):
            return {}
        out: dict[str, str] = {}
        for k, v in pw.items():
            if v is None or not isinstance(v, str):
                continue
            key = (k or "").strip().lower()
            if key == "default":
                out["default"] = v
            elif key.startswith("."):
                out[key] = v
            else:
                out[f".{key}"] = v
        return out

    # Per-archive inner size cap: valid range 1 MB–500 MB; invalid/missing -> None.
    _MIN_MAX_INNER = 1_000_000
    _MAX_MAX_INNER = 500_000_000

    def _normalize_max_inner_size(val: Any) -> int | None:
        if val is None:
            return None
        try:
            n = int(val)
        except (TypeError, ValueError):
            return None
        if n < _MIN_MAX_INNER:
            return _MIN_MAX_INNER
        if n > _MAX_MAX_INNER:
            return _MAX_MAX_INNER
        return n

    # Aggregate archive budgets (#1233); invalid/missing -> None (connector defaults).
    _MIN_MAX_MEMBERS = 1
    _MAX_MAX_MEMBERS = 100_000
    _MIN_MAX_TOTAL_UNCOMPRESSED = 1_000_000
    _MAX_MAX_TOTAL_UNCOMPRESSED = 50_000_000_000
    _MIN_MAX_EXPANSION_RATIO = 1.0
    _MAX_MAX_EXPANSION_RATIO = 10_000.0

    def _normalize_max_members(val: Any) -> int | None:
        if val is None:
            return None
        try:
            n = int(val)
        except (TypeError, ValueError):
            return None
        if n < _MIN_MAX_MEMBERS:
            return _MIN_MAX_MEMBERS
        if n > _MAX_MAX_MEMBERS:
            return _MAX_MAX_MEMBERS
        return n

    def _normalize_max_total_uncompressed(val: Any) -> int | None:
        if val is None:
            return None
        try:
            n = int(val)
        except (TypeError, ValueError):
            return None
        if n < _MIN_MAX_TOTAL_UNCOMPRESSED:
            return _MIN_MAX_TOTAL_UNCOMPRESSED
        if n > _MAX_MAX_TOTAL_UNCOMPRESSED:
            return _MAX_MAX_TOTAL_UNCOMPRESSED
        return n

    def _normalize_max_expansion_ratio(val: Any) -> float | None:
        if val is None:
            return None
        try:
            n = float(val)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(n):
            return None
        if n < _MIN_MAX_EXPANSION_RATIO:
            return _MIN_MAX_EXPANSION_RATIO
        if n > _MAX_MAX_EXPANSION_RATIO:
            return _MAX_MAX_EXPANSION_RATIO
        return n

    # Max recursion depth for nested archives (0 = disable nested scanning).
    _MIN_MAX_DEPTH = 0
    _MAX_MAX_DEPTH = 10

    def _normalize_max_depth(val: Any) -> int | None:
        if val is None:
            return None
        try:
            n = int(val)
        except (TypeError, ValueError, OverflowError):
            return None
        if n < _MIN_MAX_DEPTH:
            return _MIN_MAX_DEPTH
        if n > _MAX_MAX_DEPTH:
            return _MAX_MAX_DEPTH
        return n

    _default_extensions = [
        ".txt",
        ".csv",
        ".pdf",
        ".doc",
        ".docx",
        ".odt",
        ".ods",
        ".odp",
        ".xls",
        ".xlsx",
        ".xlsm",
        ".xlsb",
        ".ppt",
        ".pptx",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".json",
        ".jsonl",
        ".xml",
        ".html",
        ".htm",
        ".md",
        ".yml",
        ".yaml",
        ".log",
        ".ini",
        ".cfg",
        ".conf",
        ".env",
        ".sql",
        ".rtf",
        ".eml",
        ".msg",
        ".tex",
        ".bib",
        ".srt",
        ".vtt",
        ".ass",
        ".ssa",
        ".epub",
        ".parquet",
        ".feather",
        ".orc",
        ".avro",
        ".dbf",
    ]
    fs_cfg = data.get("file_scan", {}) or {}
    out["file_scan"] = {
        "extensions": fs_cfg.get("extensions", _default_extensions),
        "recursive": fs_cfg.get("recursive", True),
        "scan_sqlite_as_db": fs_cfg.get("scan_sqlite_as_db", True),
        "sample_limit": fs_cfg.get("sample_limit", 5),
        # Max UTF-8 characters read per plain-text file (.txt, .md, …) on filesystem/shares.
        # Separate from sample_limit (rows / TOPN for DBs and Power BI / Dataverse).
        "file_sample_max_chars": clamp_file_sample_max_chars(
            fs_cfg.get("file_sample_max_chars")
        ),
        # Optional: scan inside compressed files (zip, tar, gz, bz2, xz, 7z, …)
        # This flag is deliberately conservative: default False so existing configs
        # keep current behaviour until explicitly opted-in.
        "scan_compressed": bool(fs_cfg.get("scan_compressed", False)),
        # Optional: per-archive inner-bytes safety cap (bytes). Valid range 1 MB–500 MB;
        # invalid or missing -> None (connector uses default).
        "max_inner_size": _normalize_max_inner_size(
            fs_cfg.get("max_inner_size") or fs_cfg.get("scan_compressed_max_inner_size")
        ),
        # Aggregate budgets (#1233): member count, declared uncompressed sum, expansion ratio.
        # Invalid/missing -> None (scan_archive_at_path applies connector defaults).
        "max_members": _normalize_max_members(fs_cfg.get("max_members")),
        "max_total_uncompressed": _normalize_max_total_uncompressed(
            fs_cfg.get("max_total_uncompressed")
        ),
        "max_expansion_ratio": _normalize_max_expansion_ratio(
            fs_cfg.get("max_expansion_ratio")
        ),
        # Optional: restrict which archive types to open; if omitted, engine/connector
        # will use a sensible default Tier 1 + Tier 2 list (see PLAN_COMPRESSED_FILES.md).
        "compressed_extensions": fs_cfg.get("compressed_extensions"),
        # Optional: max recursion depth for nested archives (0 = disable nested scanning).
        # Valid range 0–10; invalid/missing -> None (connector uses default).
        "max_depth": _normalize_max_depth(fs_cfg.get("max_depth")),
        "file_passwords": _normalize_file_passwords(fs_cfg.get("file_passwords")),
        # Optional: magic-byte inference for renamed/cloaked files (PDF + rich media)
        # when filesystem/share connectors enable it. See docs/USAGE.md.
        "use_content_type": bool(fs_cfg.get("use_content_type", False)),
        # Rich media: optional EXIF / ID3 / ffprobe metadata and optional image OCR (see docs/USAGE.md).
        "scan_rich_media_metadata": bool(fs_cfg.get("scan_rich_media_metadata", False)),
        "scan_image_ocr": bool(fs_cfg.get("scan_image_ocr", False)),
        "ocr_lang": str(fs_cfg.get("ocr_lang") or "eng").strip() or "eng",
    }
    try:
        _ocr_md = int(fs_cfg.get("ocr_max_dimension", 2000))
    except (TypeError, ValueError):
        _ocr_md = 2000
    out["file_scan"]["ocr_max_dimension"] = max(256, min(8000, _ocr_md))
    out["file_scan"]["scan_for_stego"] = bool(fs_cfg.get("scan_for_stego", False))
    # Normalize extensions to list of suffixes (e.g. "*.pdf" -> ".pdf")
    exts = out["file_scan"]["extensions"]
    out["file_scan"]["extensions"] = [
        e if e.startswith(".") else f".{e.lstrip('*')}" for e in exts
    ]

    out["sql_sampling"] = _normalize_sql_sampling(data.get("sql_sampling"))
    out["vector_probe"] = _normalize_vector_probe(data.get("vector_probe"))

    # Resolve credential-from-env for targets (Phase A: secrets in env, not in config)
    for t in out.get("targets") or []:
        if not isinstance(t, dict):
            continue
        if OPT_IN_KEY in t:
            t[OPT_IN_KEY] = strict_opt_in(t[OPT_IN_KEY])
        if _credential_target_kind(t) == "object_storage":
            # Driver-generic branch (#2306, section 3): runs before the generic branches
            # and never copies a credential value into the target dict.
            _gate_object_storage_credentials(t)
            continue
        if (m365_kind := _credential_target_kind(t)) in _M365_GRAPH_KINDS:
            # No env secret, but a runtime bearer token: the operator host list
            # approves the YAML login and Graph hosts (#2103 semantics, 2206.1).
            assert_explicit_destination_allowlisted(t, f"{m365_kind} target")
            # Design T8.4 §2: the key passphrase name goes through the same gate
            # as other non-REST names; the value is read by the connector only
            # when it opens the key, never copied into the config.
            auth = t.get("auth")
            cred = auth.get("credential") if isinstance(auth, dict) else None
            passphrase_env = (
                cred.get("private_key_passphrase_from_env")
                if isinstance(cred, dict)
                else None
            )
            if isinstance(passphrase_env, str) and passphrase_env.strip():
                _gate_non_rest_env_credential(
                    t,
                    passphrase_env.strip(),
                    "auth.credential.private_key_passphrase_from_env",
                )
        env_pass_key = (
            t.get("pass_from_env") or t.get("password_from_env") or ""
        ).strip()
        if env_pass_key:
            pass_label = (
                "pass_from_env" if t.get("pass_from_env") else "password_from_env"
            )
            _gate_non_rest_env_credential(t, env_pass_key, pass_label)
            _warn_if_env_from_key_unset_or_empty(env_pass_key, pass_label)
            t["pass"] = (
                (os.environ.get(env_pass_key) or "").strip()
                or t.get("pass")
                or t.get("password")
                or ""
            )
        env_user_key = (t.get("user_from_env") or "").strip()
        if env_user_key:
            _gate_non_rest_env_credential(t, env_user_key, "user_from_env")
            _warn_if_env_from_key_unset_or_empty(env_user_key, "user_from_env")
            t["user"] = (
                (os.environ.get(env_user_key) or "").strip()
                or t.get("user")
                or t.get("username")
                or ""
            )
        auth = t.get("auth")
        if isinstance(auth, dict):
            token_env = (auth.get("token_from_env") or "").strip()
            if token_env:
                _gate_non_rest_env_credential(t, token_env, "auth.token_from_env")
                _warn_if_env_from_key_unset_or_empty(token_env, "auth.token_from_env")
                auth["token"] = (
                    (os.environ.get(token_env) or "").strip() or auth.get("token") or ""
                )
            cs_env = (auth.get("client_secret_from_env") or "").strip()
            if cs_env:
                _gate_non_rest_env_credential(t, cs_env, "auth.client_secret_from_env")
                _warn_if_env_from_key_unset_or_empty(
                    cs_env, "auth.client_secret_from_env"
                )
                auth["client_secret"] = (
                    (os.environ.get(cs_env) or "").strip()
                    or auth.get("client_secret")
                    or ""
                )
            for key in ("api_key_from_env", "app_key_from_env"):
                env_name = (auth.get(key) or "").strip()
                if env_name:
                    _gate_non_rest_env_credential(t, env_name, f"auth.{key}")
                    _warn_if_env_from_key_unset_or_empty(env_name, f"auth.{key}")
            _reject_reserved_interpolation(
                auth.get("client_secret"), "auth.client_secret"
            )
        kind = str(t.get("type") or "").strip().lower()
        if kind == "datadog":
            from connectors.datadog_connector import _reject_inline_credentials

            _reject_inline_credentials(t)
        auth_cfg = auth if isinstance(auth, dict) else {}
        for key, default_env in _DEFAULT_ENV_CREDENTIALS.get(kind, ()):
            root_name = t.get(key) if kind == "hubspot" else None
            env_name = str(auth_cfg.get(key) or root_name or default_env).strip()
            _gate_non_rest_env_credential(t, env_name, f"auth.{key}")
        env_cs_key = (t.get("client_secret_from_env") or "").strip()
        if env_cs_key:
            _gate_non_rest_env_credential(t, env_cs_key, "client_secret_from_env")
            _warn_if_env_from_key_unset_or_empty(env_cs_key, "client_secret_from_env")
            t["client_secret"] = (
                (os.environ.get(env_cs_key) or "").strip()
                or t.get("client_secret")
                or ""
            )
        _reject_reserved_interpolation(t.get("client_secret"), "client_secret")

    # Detection: configuration toggles for detector behaviour (regex/ML/DL options)
    det_cfg = data.get("detection", {}) or {}
    # CNPJ alphanumeric: when true, the detector keeps LGPD_CNPJ_ALNUM active as a built-in pattern.
    # When false or omitted, only the legacy numeric LGPD_CNPJ pattern is used unless re-enabled via
    # regex_overrides_file. This avoids surprising behaviour changes when operators have not yet
    # reviewed or agreed with the newer format.
    out["detection"] = {
        **det_cfg,
        "cnpj_alphanumeric": bool(det_cfg.get("cnpj_alphanumeric", False)),
    }

    # Report
    out["report"] = data.get("report") or {}
    if "output_dir" not in out["report"]:
        out["report"]["output_dir"] = "."
    raw_formats = out["report"].get("formats")
    if not isinstance(raw_formats, list) or not raw_formats:
        out["report"]["formats"] = ["xlsx"]
    else:
        allowed = {"xlsx", "ods"}
        seen: list[str] = []
        for item in raw_formats:
            key = str(item).strip().lower()
            if key in allowed and key not in seen:
                seen.append(key)
        out["report"]["formats"] = seen or ["xlsx"]
    # Optional: list of { norm_tag_pattern, base_legal, risk, recommendation, priority, relevant_for } for recommendations
    overrides = out["report"].get("recommendation_overrides")
    out["report"]["recommendation_overrides"] = (
        list(overrides) if isinstance(overrides, list) else []
    )
    if "include_executive_summary" not in out["report"]:
        out["report"]["include_executive_summary"] = False
    else:
        out["report"]["include_executive_summary"] = bool(
            out["report"]["include_executive_summary"]
        )
    if "min_sensitivity" not in out["report"]:
        out["report"]["min_sensitivity"] = "LOW"
    else:
        v = (out["report"].get("min_sensitivity") or "LOW").upper()
        out["report"]["min_sensitivity"] = (
            v if v in ("HIGH", "MEDIUM", "LOW") else "LOW"
        )
    if "include_suggested_review_sheet" not in out["report"]:
        out["report"]["include_suggested_review_sheet"] = True
    else:
        out["report"]["include_suggested_review_sheet"] = bool(
            out["report"]["include_suggested_review_sheet"]
        )
    out["report"]["include_internal_inventory_details"] = bool(
        out["report"].get("include_internal_inventory_details", False)
    )

    # Optional heuristic jurisdiction hints (Report info sheet; not legal conclusions)
    jh_raw = out["report"].get("jurisdiction_hints")
    if not isinstance(jh_raw, dict):
        jh_raw = {}

    def _jh_int(key: str, default: int) -> int:
        try:
            return int(jh_raw.get(key, default))
        except (TypeError, ValueError):
            return default

    out["report"]["jurisdiction_hints"] = {
        "enabled": bool(jh_raw.get("enabled", False)),
        "us_ca": bool(jh_raw.get("us_ca", True)),
        "us_co": bool(jh_raw.get("us_co", True)),
        "jp": bool(jh_raw.get("jp", True)),
        "min_score_us_ca": _jh_int("min_score_us_ca", 4),
        "min_score_us_co": _jh_int("min_score_us_co", 4),
        "min_score_jp": _jh_int("min_score_jp", 3),
    }

    # API
    out["api"] = data.get("api") or {}
    if "port" not in out["api"]:
        out["api"]["port"] = 8088
    if "workers" not in out["api"]:
        out["api"]["workers"] = (
            1  # only 1 is supported: the scan slot lives in the process
        )
    # Optional API key (enterprise): when require_api_key is true, API checks X-API-Key or Authorization: Bearer
    out["api"]["require_api_key"] = bool(out["api"].get("require_api_key", False))
    out["api"]["api_key"] = (out["api"].get("api_key") or "").strip() or None
    api_key_env = (out["api"].get("api_key_from_env") or "").strip()
    if api_key_env and not out["api"]["api_key"]:
        out["api"]["api_key"] = (os.environ.get(api_key_env) or "").strip() or None
    out["api"]["api_key_from_env"] = api_key_env or None
    out["api"]["maturity_self_assessment_poc_enabled"] = bool(
        out["api"].get("maturity_self_assessment_poc_enabled", False)
    )
    out["api"]["maturity_assessment_pack_path"] = str(
        out["api"].get("maturity_assessment_pack_path") or ""
    ).strip()
    out["api"]["maturity_integrity_secret_from_env"] = (
        str(out["api"].get("maturity_integrity_secret_from_env") or "").strip() or None
    )

    wa_raw = out["api"].get("webauthn")
    if not isinstance(wa_raw, dict):
        wa_raw = {}
    out["api"]["webauthn"] = {
        "enabled": bool(wa_raw.get("enabled", False)),
        "rp_id": str(wa_raw.get("rp_id") or "localhost").strip() or "localhost",
        "rp_name": str(wa_raw.get("rp_name") or "Data Boar").strip() or "Data Boar",
        "origin": str(wa_raw.get("origin") or "http://127.0.0.1:8088").strip(),
        "user_display_name": str(wa_raw.get("user_display_name") or "operator").strip()
        or "operator",
        "token_secret_from_env": str(
            wa_raw.get("token_secret_from_env") or "DATA_BOAR_WEBAUTHN_TOKEN_SECRET"
        ).strip()
        or "DATA_BOAR_WEBAUTHN_TOKEN_SECRET",
        "user_id_hex": str(wa_raw.get("user_id_hex") or "").strip(),
        "additional_origins": wa_raw.get("additional_origins"),
    }

    rb_raw = out["api"].get("rbac")
    if not isinstance(rb_raw, dict):
        rb_raw = {}
    _default_rbac_roles = [
        "dashboard",
        "scanner",
        "reports_reader",
        "config_admin",
    ]
    out["api"]["rbac"] = {
        "enabled": bool(rb_raw.get("enabled", False)),
        "default_roles": list(rb_raw.get("default_roles") or _default_rbac_roles),
        "api_key_roles": list(rb_raw.get("api_key_roles") or _default_rbac_roles),
    }
    # Safe-by-default for POST /scan_database: ad-hoc targets are opt-in.
    out["api"]["allow_adhoc_targets"] = strict_opt_in(
        out["api"].get("allow_adhoc_targets", False)
    )
    # Private or loopback hosts in ad-hoc targets need their own opt-in.
    out["api"]["allow_adhoc_private_networks"] = strict_opt_in(
        out["api"].get("allow_adhoc_private_networks", False)
    )
    # Trust forwarded proto headers only from explicitly trusted reverse proxies.
    tpc_raw = out["api"].get("trusted_proxy_cidrs")
    if isinstance(tpc_raw, list):
        tpc_norm = [str(x).strip() for x in tpc_raw if str(x).strip()]
    elif isinstance(tpc_raw, str) and tpc_raw.strip():
        tpc_norm = [tpc_raw.strip()]
    else:
        tpc_norm = []
    out["api"]["trusted_proxy_cidrs"] = tpc_norm
    # Audit log download endpoint posture.
    audit_logs_raw = out["api"].get("audit_logs")
    if not isinstance(audit_logs_raw, dict):
        audit_logs_raw = {}
    out["api"]["audit_logs"] = {
        "enabled": bool(audit_logs_raw.get("enabled", False)),
        "directory": str(audit_logs_raw.get("directory") or "").strip() or None,
    }

    # Optional external pattern files (ML/DL training terms: list of { text, label } with label "sensitive"|1 or "non_sensitive"|0)
    out["ml_patterns_file"] = data.get("ml_patterns_file") or ""
    out["regex_overrides_file"] = data.get("regex_overrides_file") or ""
    out["dl_patterns_file"] = data.get("dl_patterns_file") or ""

    # Unified plugin file (ADR-0052): a single YAML with optional sections
    # regex_patterns, ml_patterns, dl_patterns.  Takes precedence over the
    # corresponding legacy keys when both are non-empty.
    _ppf = (data.get("patterns_plugin_file") or "").strip()
    out["patterns_plugin_file"] = _ppf
    if _ppf:
        import warnings

        from config.plugin_validator import (
            PluginValidationWarning,
            validate_plugin_file,
        )

        pv = validate_plugin_file(_ppf, plugin_type="unified_plugin_file")
        for issue in pv.issues:
            warnings.warn(
                f"patterns_plugin_file '{_ppf}': {issue}",
                PluginValidationWarning,
                stacklevel=2,
            )
        # If valid, override the matching legacy keys so callers need not repeat paths.
        if pv.valid:
            import yaml
            from pathlib import Path as _Path

            try:
                _unified_raw = (
                    yaml.safe_load(_Path(_ppf).read_text(encoding="utf-8")) or {}
                )
            except Exception:  # noqa: BLE001
                _unified_raw = {}
            if "regex_patterns" in _unified_raw and not out["regex_overrides_file"]:
                out["regex_overrides_file"] = _ppf
            if "ml_patterns" in _unified_raw and not out["ml_patterns_file"]:
                out["ml_patterns_file"] = _ppf
            if "dl_patterns" in _unified_raw and not out["dl_patterns_file"]:
                out["dl_patterns_file"] = _ppf
    _raw_sf = data.get("sql_sampling_file")
    out["sql_sampling_file"] = _raw_sf.strip() if isinstance(_raw_sf, str) else ""
    _sfl = data.get("sql_sampling_files")
    out["sql_sampling_files"] = (
        [str(x).strip() for x in _sfl if isinstance(x, str) and str(x).strip()]
        if isinstance(_sfl, list)
        else []
    )

    _compose_pattern_file_lists(
        data,
        out,
        config_path=Path(config_path) if config_path is not None else None,
    )
    _warn_missing_pattern_files(out)

    # Encoding for pattern files (regex_overrides_file, ml_patterns_file, dl_patterns_file). Default utf-8.
    # Use utf-8, utf-8-sig, cp1252, latin_1, or iso-8859-1 for legacy/multilingual environments.
    _enc = (
        (data.get("pattern_files_encoding") or data.get("file_encoding") or "utf-8")
        .strip()
        .lower()
    )
    out["pattern_files_encoding"] = _enc if _enc else "utf-8"

    # Inline sensitivity-detection terms (override or supplement file-based terms when provided)
    sens = data.get("sensitivity_detection") or {}
    mct = sens.get("medium_confidence_threshold", 40)
    try:
        mct_int = int(mct)
    except (TypeError, ValueError):
        mct_int = 40
    # MEDIUM band must stay strictly below HIGH (70) in the detector.
    mct_int = max(1, min(69, mct_int))
    fcm_min = sens.get("fuzzy_column_match_min_confidence", 25)
    fcm_max = sens.get("fuzzy_column_match_max_confidence", 45)
    fcm_ratio = sens.get("fuzzy_column_match_min_ratio", 85)
    try:
        fcm_min_i = int(fcm_min)
    except (TypeError, ValueError):
        fcm_min_i = 25
    try:
        fcm_max_i = int(fcm_max)
    except (TypeError, ValueError):
        fcm_max_i = 45
    try:
        fcm_ratio_i = int(fcm_ratio)
    except (TypeError, ValueError):
        fcm_ratio_i = 85
    fcm_min_i = max(0, min(100, fcm_min_i))
    fcm_max_i = max(0, min(100, fcm_max_i))
    fcm_ratio_i = max(50, min(100, fcm_ratio_i))

    out["sensitivity_detection"] = {
        "ml_terms": sens.get("ml_terms") or [],
        "dl_terms": sens.get("dl_terms") or [],
        "medium_confidence_threshold": mct_int,
        # When true, fold accents and normalize separators on column names for ML/DL input only.
        "column_name_normalize_for_ml": bool(
            sens.get("column_name_normalize_for_ml", False)
        ),
        # Optional typo-tolerant column name vs sensitive terms (requires rapidfuzz).
        "fuzzy_column_match": bool(sens.get("fuzzy_column_match", False)),
        "fuzzy_column_match_min_confidence": fcm_min_i,
        "fuzzy_column_match_max_confidence": fcm_max_i,
        "fuzzy_column_match_min_ratio": fcm_ratio_i,
    }

    # Detection options (e.g. possible minor data)
    detection_cfg = data.get("detection") or {}
    minor_age = detection_cfg.get("minor_age_threshold", 18)
    try:
        minor_age_int = int(minor_age)
    except (TypeError, ValueError):
        minor_age_int = 18
    minor_full_scan_limit = detection_cfg.get("minor_full_scan_limit", 100)
    try:
        minor_full_scan_limit = max(1, int(minor_full_scan_limit))
    except (TypeError, ValueError):
        minor_full_scan_limit = 100
    agg_min = detection_cfg.get("aggregated_min_categories", 2)
    try:
        agg_min = max(1, int(agg_min))
    except (TypeError, ValueError):
        agg_min = 2
    quasi = detection_cfg.get("quasi_identifier_mapping")
    # Merge onto earlier detection dict (preserves cnpj_alphanumeric and any passthrough keys).
    out["detection"] = {
        **(out.get("detection") or {}),
        "minor_age_threshold": minor_age_int,
        "minor_full_scan": bool(detection_cfg.get("minor_full_scan", False)),
        "minor_full_scan_limit": minor_full_scan_limit,
        "minor_cross_reference": bool(detection_cfg.get("minor_cross_reference", True)),
        "aggregated_identification_enabled": bool(
            detection_cfg.get("aggregated_identification_enabled", True)
        ),
        "aggregated_min_categories": agg_min,
        "quasi_identifier_mapping": list(quasi) if isinstance(quasi, list) else [],
        # When true, SQL connector persists LOW columns whose names look like identifiers
        # (see core.suggested_review) for the "Suggested review (LOW)" report sheet.
        "persist_low_id_like_for_review": bool(
            detection_cfg.get("persist_low_id_like_for_review", False)
        ),
    }
    from core.image_blob import normalize_image_blob_config

    det_merged = out.get("detection") or {}
    out["detection"] = {
        **det_merged,
        "image_blob": normalize_image_blob_config(detection_cfg.get("image_blob")),
    }

    # Rate limiting / safety
    rate_cfg = data.get("rate_limit") or {}
    # Enabled default: True, but with conservative defaults so existing behaviour is effectively unchanged
    enabled_default = True
    enabled = rate_cfg.get("enabled", enabled_default)
    env_enabled = os.environ.get("RATE_LIMIT_ENABLED")
    if env_enabled is not None:
        enabled = env_enabled.strip().lower() in ("1", "true", "yes", "on")

    max_concurrent = rate_cfg.get("max_concurrent_scans", 1)
    env_max = os.environ.get("RATE_LIMIT_MAX_CONCURRENT_SCANS")
    if env_max is not None:
        try:
            max_concurrent = int(env_max)
        except ValueError:
            pass
    try:
        max_concurrent = max(1, int(max_concurrent))
    except (TypeError, ValueError):
        max_concurrent = 1

    min_interval = rate_cfg.get("min_interval_seconds", 0)
    env_min = os.environ.get("RATE_LIMIT_MIN_INTERVAL_SECONDS")
    if env_min is not None:
        try:
            min_interval = int(env_min)
        except ValueError:
            pass
    try:
        min_interval = max(0, int(min_interval))
    except (TypeError, ValueError):
        min_interval = 0

    grace = rate_cfg.get("grace_for_running_status", 0)
    env_grace = os.environ.get("RATE_LIMIT_GRACE_FOR_RUNNING_STATUS")
    if env_grace is not None:
        try:
            grace = int(env_grace)
        except ValueError:
            pass
    try:
        grace = max(0, int(grace))
    except (TypeError, ValueError):
        grace = 0

    # scan_text rate limit (requests per minute for POST /scan-text)
    # Independent of scan sessions and DB-backed rate limiting.
    scan_text_rpm = rate_cfg.get("scan_text_per_minute", 30)
    env_scan_text_rpm = os.environ.get("RATE_LIMIT_SCAN_TEXT_PER_MINUTE")
    if env_scan_text_rpm is not None:
        try:
            scan_text_rpm = int(env_scan_text_rpm)
        except ValueError:
            pass
    try:
        scan_text_rpm = max(1, int(scan_text_rpm))
    except (TypeError, ValueError):
        scan_text_rpm = 30

    out["rate_limit"] = {
        "enabled": bool(enabled),
        "max_concurrent_scans": max_concurrent,
        "min_interval_seconds": min_interval,
        "grace_for_running_status": grace,
        "scan_text_per_minute": scan_text_rpm,
    }

    # Timeouts for data source connections (global defaults; per-target overrides applied below)
    timeout_cfg = data.get("timeouts") or {}
    _connect = timeout_cfg.get("connect_seconds", 25)
    _read = timeout_cfg.get("read_seconds", 90)
    try:
        _connect = max(1, int(_connect))
    except (TypeError, ValueError):
        _connect = 25
    try:
        _read = max(1, int(_read))
    except (TypeError, ValueError):
        _read = 90
    out["timeouts"] = {"connect_seconds": _connect, "read_seconds": _read}

    # Per-target timeout overrides: merge global timeouts with optional target.connect_timeout,
    # target.read_timeout, or target.timeout (single value for both). Target overrides global when set.
    global_connect = out["timeouts"]["connect_seconds"]
    global_read = out["timeouts"]["read_seconds"]
    for t in out.get("targets") or []:
        if not isinstance(t, dict):
            continue
        target_connect = t.get("connect_timeout_seconds") or t.get("connect_timeout")
        target_read = t.get("read_timeout_seconds") or t.get("read_timeout")
        single = t.get("timeout")
        if single is not None:
            try:
                single = max(1, int(single))
            except (TypeError, ValueError):
                single = None
        if single is not None:
            if target_connect is None:
                target_connect = single
            if target_read is None:
                target_read = single
        for _name, _val in (
            ("connect_timeout_seconds", target_connect),
            ("read_timeout_seconds", target_read),
        ):
            if _val is not None:
                try:
                    _val = max(1, int(_val))
                except (TypeError, ValueError):
                    _val = (
                        global_connect
                        if _name == "connect_timeout_seconds"
                        else global_read
                    )
            else:
                _val = (
                    global_connect
                    if _name == "connect_timeout_seconds"
                    else global_read
                )
            t[_name] = _val

    # Parallel/sequential
    out["scan"] = data.get("scan") or {}
    if "max_workers" not in out["scan"]:
        out["scan"]["max_workers"] = 1  # 1 = sequential; >1 = parallel
    # Clamp max_workers to a safe range to avoid accidental huge parallelism
    raw_max_workers = out["scan"].get("max_workers", 1)
    try:
        mw = int(raw_max_workers)
    except (TypeError, ValueError):
        mw = 1
    if mw < 1:
        mw = 1
    # Hard upper cap to avoid runaway parallelism from misconfiguration
    if mw > 32:
        mw = 32
    out["scan"]["max_workers"] = mw
    out["scan"]["adaptive_rate_limit"] = bool(
        out["scan"].get("adaptive_rate_limit", False)
    )
    try:
        tlm = float(out["scan"].get("target_latency_ms", 200.0))
    except (TypeError, ValueError):
        tlm = 200.0
    out["scan"]["target_latency_ms"] = max(1.0, min(tlm, 60_000.0))

    # SQLite path for audit results
    out["sqlite_path"] = data.get("sqlite_path", "audit_results.db")

    # Learned patterns (optional): write terms classified sensitive to a file for merging into ml_patterns_file
    out["learned_patterns"] = data.get("learned_patterns") or {}
    lp = out["learned_patterns"]
    if "enabled" not in lp:
        lp["enabled"] = False
    if "output_file" not in lp:
        lp["output_file"] = "learned_patterns.yaml"
    if "min_sensitivity" not in lp:
        lp["min_sensitivity"] = "HIGH"
    if "min_confidence" not in lp:
        lp["min_confidence"] = 70
    if "min_term_length" not in lp:
        lp["min_term_length"] = 3
    if "require_pattern" not in lp:
        lp["require_pattern"] = True
    if "append" not in lp:
        lp["append"] = True
    if "exclude_if_in_ml_patterns" not in lp:
        lp["exclude_if_in_ml_patterns"] = True

    # Optional commercial licensing (default: open — no enforcement). See docs/LICENSING_SPEC.md.
    lic = data.get("licensing") or {}
    if not isinstance(lic, dict):
        lic = {}
    mode = str(lic.get("mode", "open")).strip().lower()
    if mode not in ("open", "enforced"):
        mode = "open"
    out["licensing"] = {
        "mode": mode,
        "public_key_path": str(lic.get("public_key_path") or "").strip(),
        "mldsa_public_key_path": str(lic.get("mldsa_public_key_path") or "").strip(),
        "rotation_attestation_path": str(
            lic.get("rotation_attestation_path") or ""
        ).strip(),
        "license_path": str(lic.get("license_path") or "").strip(),
        "revocation_list_path": str(lic.get("revocation_list_path") or "").strip(),
        "manifest_path": str(lic.get("manifest_path") or "").strip(),
        "machine_bind_strict": bool(lic.get("machine_bind_strict", False)),
        # Dev/lab: simulate tier for feature gates (community | pro | enterprise). Not a JWT claim.
        "effective_tier": str(lic.get("effective_tier") or "").strip().lower(),
    }

    # Optional operator notifications (webhooks; default off). Secrets via ${VAR} or env-only docs.
    n_raw = data.get("notifications")
    if not isinstance(n_raw, dict):
        n_raw = {}
    op_raw = n_raw.get("operator")
    if not isinstance(op_raw, dict):
        op_raw = {}
    channels_list: list[dict[str, Any]] = []
    raw_ch = op_raw.get("channels")
    if isinstance(raw_ch, list):
        for item in raw_ch:
            if isinstance(item, dict):
                channels_list.append(_normalize_operator_channel_block(item))

    t_raw = n_raw.get("tenant")
    if not isinstance(t_raw, dict):
        t_raw = {}
    by_tenant: dict[str, dict[str, Any]] = {}
    raw_map = t_raw.get("by_tenant") or t_raw.get("tenants")
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if not isinstance(k, str):
                continue
            key = k.strip().lower()
            if not key:
                continue
            if isinstance(v, str):
                u = _notification_env_value(v)
                if u:
                    by_tenant[key] = {"generic_webhook_url": u}
            elif isinstance(v, dict):
                by_tenant[key] = _normalize_operator_channel_block(v)

    default_tenant_generic = _notification_env_value(
        t_raw.get("default_generic_webhook_url") or t_raw.get("default_webhook_url")
    )
    default_tenant_slack = _notification_env_value(
        t_raw.get("default_slack_webhook_url")
    )

    out["notifications"] = {
        "enabled": bool(n_raw.get("enabled", False)),
        "on_scan_complete": bool(n_raw.get("on_scan_complete", True)),
        "notify_only_if_high_or_critical": bool(
            n_raw.get("notify_only_if_high_or_critical", False)
        ),
        "notify_on_failure": bool(n_raw.get("notify_on_failure", True)),
        "public_base_url": _notification_env_value(
            n_raw.get("public_base_url"),
            interpolate=False,
            label="public_base_url",
        ),
        "dedupe_scan_complete_per_session": bool(
            n_raw.get("dedupe_scan_complete_per_session", True)
        ),
        "notify_audit_log": bool(n_raw.get("notify_audit_log", True)),
        "operator": {
            "channels": channels_list,
            "generic_webhook_url": _notification_env_value(
                op_raw.get("generic_webhook_url")
            ),
            "slack_webhook_url": _notification_env_value(
                op_raw.get("slack_webhook_url")
            ),
            "teams_webhook_url": _notification_env_value(
                op_raw.get("teams_webhook_url")
            ),
            "telegram_bot_token": _notification_env_value(
                op_raw.get("telegram_bot_token")
            ),
            "telegram_chat_id": _notification_env_value(op_raw.get("telegram_chat_id")),
        },
        "tenant": {
            "default_generic_webhook_url": default_tenant_generic,
            "default_slack_webhook_url": default_tenant_slack,
            "by_tenant": by_tenant,
        },
        "findings_push": normalize_findings_push(n_raw.get("findings_push")),
        "itsm": normalize_itsm(n_raw.get("itsm")),
    }

    # Optional RoPA evidence-export inputs (#837): controller/purposes/etc. that a
    # scan cannot observe. Validated here so --validate-config reports typos.
    out["ropa"] = normalize_ropa_block(data.get("ropa"))

    # Unique, sanitized audit log labels per target (text logs only; DB keeps config ``name``).
    assign_unique_audit_log_names(out.get("targets") or [])

    # Dashboard HTML locale (path-prefixed UI; see docs/plans/completed/PLAN_DASHBOARD_I18N.md)
    loc_raw = data.get("locale") or {}
    if not isinstance(loc_raw, dict):
        loc_raw = {}
    default_loc = str(loc_raw.get("default_locale") or "en").strip()
    if default_loc.lower() in ("pt-br", "pt_br"):
        default_loc = "pt-BR"
    supported_raw = loc_raw.get("supported_locales")
    if not isinstance(supported_raw, list) or not supported_raw:
        supported_norm = ["en", "pt-BR"]
    else:
        supported_norm = []
        for x in supported_raw:
            s = str(x).strip()
            if s.lower() in ("pt-br", "pt_br"):
                s = "pt-BR"
            supported_norm.append(s)
    if default_loc not in supported_norm:
        default_loc = supported_norm[0]
    cookie_name = str(loc_raw.get("cookie_name") or "db_locale").strip() or "db_locale"
    try:
        cookie_max_age = int(loc_raw.get("cookie_max_age_seconds", 31536000))
    except (TypeError, ValueError):
        cookie_max_age = 31536000
    cookie_max_age = max(60, min(cookie_max_age, 63072000))
    out["locale"] = {
        "default_locale": default_loc,
        "supported_locales": supported_norm,
        "cookie_name": cookie_name,
        "cookie_max_age_seconds": cookie_max_age,
    }

    from config.governance_map_loader import DEFAULT_GOVERNANCE_MAP_FILE

    gov_raw = data.get("governance") or {}
    if not isinstance(gov_raw, dict):
        gov_raw = {}
    gov_tier = str(gov_raw.get("tier") or "pro").strip().lower()
    if gov_tier not in ("pro", "enterprise"):
        gov_tier = "pro"
    map_file = str(gov_raw.get("map_file") or DEFAULT_GOVERNANCE_MAP_FILE).strip()
    out["governance"] = {
        "enabled": bool(gov_raw.get("enabled", False)),
        "tier": gov_tier,
        "map_file": map_file or DEFAULT_GOVERNANCE_MAP_FILE,
    }

    hub_raw = data.get("hub") or {}
    if not isinstance(hub_raw, dict):
        hub_raw = {}
    hub_nodes: list[dict[str, str]] = []
    for item in hub_raw.get("nodes") or []:
        if isinstance(item, dict):
            hub_nodes.append(
                {
                    "id": str(item.get("id") or "").strip(),
                    "url": str(item.get("url") or "").strip(),
                    "api_key_from_env": str(item.get("api_key_from_env") or "").strip(),
                }
            )
    try:
        hub_timeout = float(hub_raw.get("timeout_seconds") or 0)
    except (TypeError, ValueError):
        hub_timeout = 0.0
    try:
        hub_max_bytes = int(hub_raw.get("max_bytes") or 0)
    except (TypeError, ValueError):
        hub_max_bytes = 0
    out["hub"] = {
        "nodes": hub_nodes,
        "timeout_seconds": hub_timeout,
        "max_bytes": hub_max_bytes,
    }

    sink_raw = data.get("findings_sink") or {}
    if not isinstance(sink_raw, dict):
        sink_raw = {}
    sink_type = str(sink_raw.get("type") or "").strip().lower()
    conflict = str(sink_raw.get("on_conflict") or "upsert").strip().lower()
    if conflict not in ("upsert", "skip", "fail"):
        conflict = "upsert"
    try:
        sink_port = sink_raw.get("port")
        sink_port_n = int(sink_port) if sink_port not in (None, "") else None
    except (TypeError, ValueError):
        sink_port_n = None
    out["findings_sink"] = {
        "enabled": bool(sink_raw.get("enabled", False)),
        "type": sink_type,
        "host": str(sink_raw.get("host") or "").strip(),
        "port": sink_port_n,
        "database": str(sink_raw.get("database") or "").strip(),
        "schema": str(sink_raw.get("schema") or "").strip(),
        "user": str(sink_raw.get("user") or "").strip(),
        "pass": str(sink_raw.get("pass") or "").strip(),
        "user_from_env": str(sink_raw.get("user_from_env") or "").strip(),
        "pass_from_env": str(sink_raw.get("pass_from_env") or "").strip(),
        "sqlite_path": str(
            sink_raw.get("sqlite_path") or sink_raw.get("path") or ""
        ).strip(),
        "on_conflict": conflict,
        "include_sample_content": bool(sink_raw.get("include_sample_content", False)),
        "allow_private_networks": strict_opt_in(sink_raw.get("allow_private_networks")),
    }
    for env_key in ("user_from_env", "pass_from_env"):
        sink_env_name = _nonempty_env_name(out["findings_sink"].get(env_key))
        if sink_env_name:
            _reject_reserved_credential_env_name(sink_env_name, env_key)

    return out
