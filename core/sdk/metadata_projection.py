"""Host-side MetadataProjection (SDK METADATA plane, #2456 / ADR-0003).

The scan ``session_id`` from ``core.session`` (hex + timestamp) stays internal.
Each projection to the metadata plan carries its own canonical UUID in
``session_id``; ``scan_session_id`` records correlation on the producer side only
(not part of the four-field SDK envelope).
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from utils.luhn_card import check_luhn

_SESSION_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_SESSION_HEX_LENS = (32, 64)
_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_]+$")
_NORM_TAG_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class MetadataProjectionError(ValueError):
    """Projection would fail SDK taint guard (refused field)."""


def new_projection_session_id() -> str:
    """Canonical UUID string (lowercase) for the metadata plan."""
    return str(uuid.uuid4())


def _looks_like_digit_only_pii(s: str) -> bool:
    if not s or not s.isascii() or not s.isdigit():
        return False
    if len(s) == 11:
        return True
    if 13 <= len(s) <= 19:
        return check_luhn(s)
    return False


def is_identifier(s: str) -> bool:
    if not s or len(s) > 128:
        return False
    if not _IDENTIFIER_RE.fullmatch(s):
        return False
    return not _looks_like_digit_only_pii(s)


def is_session_token(s: str) -> bool:
    if _SESSION_UUID_RE.fullmatch(s):
        return True
    if len(s) in _SESSION_HEX_LENS and all(c in "0123456789abcdefABCDEF" for c in s):
        return True
    return False


def is_norm_tag(s: str) -> bool:
    return bool(s) and bool(_NORM_TAG_RE.fullmatch(s))


def _refused(field: str, rule: str) -> MetadataProjectionError:
    return MetadataProjectionError(f"taint guard: `{field}` refused (rule: {rule})")


def build_metadata_projection(
    table: str,
    column: str,
    norm_tag: str,
    *,
    scan_session_id: str,
    projection_session_id: str | None = None,
) -> dict[str, Any]:
    """Build SDK MetadataProjection fields plus producer-side ``scan_session_id``."""
    table_s = (table or "").strip()
    column_s = (column or "").strip()
    norm_s = (norm_tag or "").strip()
    scan_s = (scan_session_id or "").strip()
    if not scan_s:
        raise _refused("scan_session_id", "non-empty scan correlation")
    if not is_identifier(table_s):
        raise _refused("table", "identifier")
    if not is_identifier(column_s):
        raise _refused("column", "identifier")
    if not is_norm_tag(norm_s):
        raise _refused("norm_tag", "norm tag")
    session_id = projection_session_id or new_projection_session_id()
    if not is_session_token(session_id):
        raise _refused("session_id", "session token")
    return {
        "table": table_s,
        "column": column_s,
        "session_id": session_id,
        "norm_tag": norm_s,
        "scan_session_id": scan_s,
    }


def sdk_envelope_fields(projection: dict[str, Any]) -> dict[str, str]:
    """Strip producer correlation; four-field SDK envelope only."""
    return {
        "table": str(projection["table"]),
        "column": str(projection["column"]),
        "session_id": str(projection["session_id"]),
        "norm_tag": str(projection["norm_tag"]),
    }
