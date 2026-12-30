"""
Redact secret values in config for safe display (GET /config) and merge on save
so placeholders do not overwrite real secrets (POST /config).

Used by Phase A of the secrets plan: UI never shows or writes plain secrets.
"""

from __future__ import annotations

import copy
import re
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

# Placeholder shown in UI instead of secret values; also used to detect "do not overwrite" on save
REDACTED_PLACEHOLDER = "# REDACTED - set via env or vault"

# Substrings in key names that indicate secret values (redacted for display; preserved on save
# when submitted value is placeholder). Exact match alone misses compound keys such as
# telegram_bot_token or file_passwords.
_SECRET_SUBSTRINGS = frozenset(
    {
        "password",
        "pass",
        "api_key",
        "token",
        "secret",
        "private_key",
        "credential",
        "bearer",
        "webhook",
    }
)

# Keys that contain a substring above but are not secrets (e.g. OAuth token_url is a URL).
_SECRET_KEY_ALLOWLIST = frozenset({"token_url"})
_INLINE_SECRET_PLACEHOLDER = "***"
_URL_QUERY_SECRET_SUBSTRINGS = frozenset(
    {"password", "pwd", "secret", "token", "api_key", "apikey", "pass"}
)
_GENERIC_KV_SECRET_RE = re.compile(
    r"(?i)(\b(?:password|pwd|secret|token|api_key|apikey|pass)\b\s*[:=]\s*)([^;\s,&]+)"
)


def _is_secret_key(key: str) -> bool:
    k = key.lower()
    if k in _SECRET_KEY_ALLOWLIST:
        return False
    return any(sub in k for sub in _SECRET_SUBSTRINGS)


def _is_sensitive_query_key(key: str) -> bool:
    k = key.strip().lower()
    return any(sub in k for sub in _URL_QUERY_SECRET_SUBSTRINGS)


def _redact_url_like_string(value: str) -> str:
    if "://" not in value:
        return value
    try:
        split = urlsplit(value)
        if not split.scheme:
            return value
        port = split.port
    except ValueError:
        return REDACTED_PLACEHOLDER
    out_netloc = split.netloc
    if split.username is not None and split.password is not None:
        username = quote(split.username, safe="")
        host = split.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port_part = f":{port}" if port is not None else ""
        out_netloc = f"{username}:{_INLINE_SECRET_PLACEHOLDER}@{host}{port_part}"
    pairs = parse_qsl(split.query, keep_blank_values=True)
    if pairs:
        redacted_pairs = [
            (k, _INLINE_SECRET_PLACEHOLDER if _is_sensitive_query_key(k) else v)
            for k, v in pairs
        ]
        out_query = urlencode(redacted_pairs, doseq=True)
    else:
        out_query = split.query
    return urlunsplit((split.scheme, out_netloc, split.path, out_query, split.fragment))


def _redact_generic_key_value_pairs(value: str) -> str:
    return _GENERIC_KV_SECRET_RE.sub(
        lambda m: f"{m.group(1)}{_INLINE_SECRET_PLACEHOLDER}", value
    )


def _redact_inline_string_secrets(value: str) -> str:
    url_redacted = _redact_url_like_string(value)
    return _redact_generic_key_value_pairs(url_redacted)


def _is_unquoted_secret(val: Any) -> bool:
    """YAML reads an unquoted secret as a number or date. Flags stay visible."""
    return val is not None and not isinstance(val, (str, bool, dict, list))


def _redact_value(val: Any) -> Any:
    if isinstance(val, str) and val.strip() and val.strip() != REDACTED_PLACEHOLDER:
        return REDACTED_PLACEHOLDER
    if _is_unquoted_secret(val):
        return REDACTED_PLACEHOLDER
    return val


def _redact_secret_subtree(obj: Any) -> Any:
    """Redact all non-empty leaves under a secret-named key (e.g. file_passwords map)."""
    if isinstance(obj, dict):
        return {k: _redact_secret_subtree(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_secret_subtree(i) for i in obj]
    return _redact_value(obj)


def _walk_redact(obj: Any, in_api: bool = False) -> Any:
    """Deep-copy and replace secret values with placeholder. in_api: we're under api key."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and _is_secret_key(k):
                if isinstance(v, str) and (v.strip() or not in_api):
                    out[k] = REDACTED_PLACEHOLDER
                elif isinstance(v, (dict, list)):
                    out[k] = _redact_secret_subtree(v)
                else:
                    out[k] = _redact_value(v)
            else:
                if isinstance(v, str):
                    out[k] = _redact_inline_string_secrets(v)
                else:
                    out[k] = _walk_redact(
                        v, in_api=(in_api or (isinstance(k, str) and k == "api"))
                    )
        return out
    if isinstance(obj, list):
        return [_walk_redact(i, in_api) for i in obj]
    return copy.deepcopy(obj)


def redact_config_for_display(data: dict[str, Any]) -> dict[str, Any]:
    """
    Return a deep copy of the config with secret values replaced by REDACTED_PLACEHOLDER.
    Use for GET /config so the UI never displays or transmits plain secrets.
    """
    return _walk_redact(data, in_api=False)


# Stands for "nothing in the current config pairs with this value".
_MISSING: Any = object()
_IDENTITY_KEYS = ("name", "id")


def _has_inline_mask(value: str) -> bool:
    """True when a credential inside the string is the inline mask."""
    if any(
        m.group(2) == _INLINE_SECRET_PLACEHOLDER
        for m in _GENERIC_KV_SECRET_RE.finditer(value)
    ):
        return True
    if "://" not in value:
        return False
    try:
        split = urlsplit(value)
    except ValueError:
        return False
    return split.password == _INLINE_SECRET_PLACEHOLDER or any(
        v == _INLINE_SECRET_PLACEHOLDER and _is_sensitive_query_key(k)
        for k, v in parse_qsl(split.query, keep_blank_values=True)
    )


def _identity(item: Any, key: str) -> Any:
    value = item.get(key) if isinstance(item, dict) else None
    return value if isinstance(value, (str, int)) and value != "" else None


def _only_index(values: list[Any], wanted: Any) -> int | None:
    found = [i for i, value in enumerate(values) if value == wanted]
    return found[0] if len(found) == 1 else None


def _pair_list_items(
    submitted: list[Any], current: list[Any], shown: list[Any]
) -> list[int | None]:
    """
    For each submitted item, the index of the current item it stands for, or
    None. Position alone is never proof, so a secret cannot move to another item.
    """
    if submitted == shown:
        return list(range(len(current)))
    if len(submitted) == 1 and len(current) == 1:
        ids = [
            (_identity(submitted[0], k), _identity(current[0], k))
            for k in _IDENTITY_KEYS
        ]
        renamed = any(a is not None and b is not None and a != b for a, b in ids)
        return [None if renamed else 0]

    pairs: list[int | None] = []
    for item in submitted:
        candidates: set[int] = set()
        has_identity = False
        for key in _IDENTITY_KEYS:
            wanted = _identity(item, key)
            if wanted is None:
                continue
            has_identity = True
            index = _only_index([_identity(c, key) for c in current], wanted)
            if (
                index is not None
                and _only_index([_identity(s, key) for s in submitted], wanted)
                is not None
            ):
                candidates.add(index)
        if not has_identity and _only_index(submitted, item) is not None:
            index = _only_index(shown, item)
            if index is not None:
                candidates.add(index)
        pairs.append(candidates.pop() if len(candidates) == 1 else None)
    return [i if i is None or pairs.count(i) == 1 else None for i in pairs]


def _merge_text(
    submitted: str, current: Any, shown: Any, path: str, secret: bool
) -> Any:
    text = submitted.strip()
    if current is not _MISSING and (
        text == REDACTED_PLACEHOLDER
        or (secret and not text)
        or submitted in (current, shown)
    ):
        return current
    if text == REDACTED_PLACEHOLDER or (not secret and _has_inline_mask(submitted)):
        raise ValueError(
            f"Config not saved: '{path}' still has a hidden value, and it does not "
            "match exactly one entry in the current config. Type the real value "
            "there, or keep the entry's name and address as they were."
        )
    return submitted


def _walk_merge(
    submitted: Any, current: Any, shown: Any, path: str = "", secret: bool = False
) -> Any:
    """
    Merge submitted config into current. ``shown`` is the redacted form of
    ``current``. A masked or empty secret keeps the current value, and a mask
    with no current value to stand for is refused.
    """
    if isinstance(submitted, str):
        return _merge_text(submitted, current, shown, path, secret)
    if isinstance(submitted, dict):
        # Omitted keys are deletions.
        known = current if isinstance(current, dict) else {}
        return {
            k: _walk_merge(
                v,
                known.get(k, _MISSING),
                shown[k] if k in known else _MISSING,
                f"{path}.{k}" if path else str(k),
                secret or (isinstance(k, str) and _is_secret_key(k)),
            )
            for k, v in submitted.items()
        }
    if isinstance(submitted, list):
        paired = isinstance(current, list)
        pairs = _pair_list_items(
            submitted, current if paired else [], shown if paired else []
        )
        return [
            _walk_merge(
                item,
                _MISSING if i is None else current[i],
                _MISSING if i is None else shown[i],
                f"{path}[{n}]",
                secret,
            )
            for n, (item, i) in enumerate(zip(submitted, pairs, strict=True))
        ]
    if submitted is None and not secret and current is not _MISSING:
        return current
    return submitted


def merge_config_on_save(
    submitted_data: dict[str, Any],
    current_data: dict[str, Any],
) -> dict[str, Any]:
    """
    Merge submitted config (from POST /config) with current config (from file).
    For secret keys, if the submitted value is the placeholder or empty, keep
    the current value so saving the form does not overwrite real secrets.
    List items pair by name or id, never by position. Raises ValueError when a
    mask has no unambiguous current value.
    """
    return _walk_merge(
        submitted_data, current_data, redact_config_for_display(current_data)
    )
