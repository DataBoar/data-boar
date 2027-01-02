"""
Single SQLite schema for audit results: sessions, findings/failures and inventory metadata.
LocalDBManager persists findings, failures, and data-source inventory rows by session.
Session id comes from core.session (UUID + timestamp); set via set_current_session_id.
"""

import os
import re
import socket
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Integer,
    LargeBinary,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    desc,
    exists,
    func,
    insert,
    literal,
    select,
    text,
)
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool

from core.connector_origin import ConnectorOrigin
from core.extras_manifest import _module_available as module_available


class Base(DeclarativeBase):
    """Declarative base of the audit database models (typed, SQLAlchemy 2)."""


def _utc_now() -> datetime:
    """Timezone-aware UTC now for SQLAlchemy column defaults."""
    return datetime.now(UTC)


def storable_text(value: str) -> str:
    """*value* as text that SQLite accepts.

    A file name that is not valid UTF-8 reaches Python with lone surrogates; its raw
    bytes are written as ``\\xNN``. Valid text is returned unchanged, so paths
    stored by earlier sessions still match.
    """
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        try:
            raw = value.encode("utf-8", "surrogateescape")
        except UnicodeEncodeError:  # a surrogate that is not a file name byte
            raw = value.encode("utf-8", "backslashreplace")
        return raw.decode("utf-8", "backslashreplace")
    return value


def _as_sql_bytes(value: bytes | bytearray | memoryview | None) -> bytes:
    """A BLOB read back from the database. A NULL in a NOT NULL column (a corrupt
    row) fails loudly with ``TypeError``, like ``bytes(None)``; it never becomes
    ``b""``."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    raise TypeError("expected a BLOB value, got NULL")


class ScanSession(Base):
    """
    One scan run: UUID + timestamp, status.
    Optional tenant_name for customer/tenant attribution and technician_name for operator identification.
    """

    __tablename__ = "scan_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str | None] = mapped_column(
        String(20), default="running"
    )  # running, completed, failed, interrupted

    tenant_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )  # optional customer/tenant for this scan
    technician_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )  # optional technician/operator for this scan
    config_scope_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )  # optional SHA-256 of scan scope (targets, types, extensions) for audit evidence
    jurisdiction_hint: Mapped[int | None] = mapped_column(
        Integer, default=0
    )  # 1 = operator opted in to heuristic jurisdiction Report info rows for this session
    # Process liveness for orphan reaper (#1251). NULL = legacy / unknown → reapable.
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner_hostname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # See process_identity(); NULL = older row or a host that cannot tell (#2372).
    owner_process_identity: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    # Set while a resume re-reads the unread targets of a session that had ended.
    # Still set after that process died: the next resume reads only what is missing.
    retry_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


def process_identity(pid: int | None) -> str | None:
    """Tell two processes with the same PID apart, or None when the host cannot (#2372).

    A container restart gives PID 1 to a new process, so the PID alone does not say
    who owns a session. Linux: boot id plus the start time of the process.
    """
    if pid is None or int(pid) <= 0:
        return None
    try:
        stat = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8")
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8")
        # Field 22 (starttime). The command name may hold spaces and parentheses.
        start_time = stat.rpartition(")")[2].split()[19]
    except (OSError, IndexError, UnicodeDecodeError):
        return None
    return f"{boot_id.strip()}:{start_time}"


class ScanTableCheckpoint(Base):
    """Per-table SQL/Snowflake progress for ``--resume`` (#1330).

    This is **not** filesystem incremental identity (ADR-0051). A table is
    ``completed`` only after every column in that table has been sampled.
    Crash mid-table leaves ``in_progress`` so resume re-scans that table.
    """

    __tablename__ = "scan_table_checkpoints"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str] = mapped_column(String(100), nullable=False)
    schema_name: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    table_name: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="in_progress"
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)
    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "target_name",
            "schema_name",
            "table_name",
            name="uq_scan_table_checkpoints_peer",
        ),
    )


class ScanFileCheckpoint(Base):
    """Per-file filesystem/NFS progress for ``--resume`` (#1820 epic 2, extends #1330).

    One row per processed candidate file in a session, written after the file's
    findings and failures. ``(abs_path, mtime_ns, size)`` lets a resumed run skip
    unchanged files and re-scan changed ones. Not ADR-0051 cross-session identity.
    """

    __tablename__ = "scan_file_checkpoints"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str] = mapped_column(String(100), nullable=False)
    abs_path: Mapped[str] = mapped_column(Text, nullable=False)
    mtime_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)
    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "target_name",
            "abs_path",
            name="uq_scan_file_checkpoints_peer",
        ),
    )


class DatabaseFinding(Base):
    """A single finding from a database target (metadata only, no raw content)."""

    __tablename__ = "database_findings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str | None] = mapped_column(String(100))
    server_ip: Mapped[str | None] = mapped_column(String(50))
    engine_details: Mapped[str | None] = mapped_column(String(100))
    schema_name: Mapped[str | None] = mapped_column(String(100))
    table_name: Mapped[str | None] = mapped_column(String(100))
    column_name: Mapped[str | None] = mapped_column(String(100))
    data_type: Mapped[str | None] = mapped_column(String(50))
    sensitivity_level: Mapped[str | None] = mapped_column(String(20))
    pattern_detected: Mapped[str | None] = mapped_column(String(500))
    norm_tag: Mapped[str | None] = mapped_column(
        String(500)
    )  # e.g. LGPD Art. 5, GDPR Art. 4(1)
    ml_confidence: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


class FilesystemFinding(Base):
    """A single finding from a filesystem target."""

    __tablename__ = "filesystem_findings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str | None] = mapped_column(String(100))
    path: Mapped[str | None] = mapped_column(String(512))
    file_name: Mapped[str | None] = mapped_column(String(255))
    data_type: Mapped[str | None] = mapped_column(String(50))  # extension / format
    sensitivity_level: Mapped[str | None] = mapped_column(String(20))
    pattern_detected: Mapped[str | None] = mapped_column(String(500))
    norm_tag: Mapped[str | None] = mapped_column(String(500))
    ml_confidence: Mapped[int | None] = mapped_column(Integer)
    # File-identity fields for incremental scan (Phase 1 — additive, nullable).
    # NULL means the scan predates Phase 1 or stat/fingerprint collection failed.
    source_mtime_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # st_mtime_ns at scan time (nanoseconds since epoch).
    source_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # st_size at scan time (bytes).
    content_fingerprint: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # blake2s(sampled_bytes, digest_size=8).hexdigest() — change detection, not
    # cryptographic evidence. See ADR-0051.
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


class ApplicationFinding(Base):
    """Finding from API / CRM / SaaS / future ERP-style targets (not filesystem).

    Same location shape as filesystem (``path`` + ``file_name``) so report helpers
    can treat path-like rows uniformly, but a separate table and Excel sheet so
    HubSpot-only scans do not appear under **Filesystem findings** (#1613).
    """

    __tablename__ = "application_findings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str | None] = mapped_column(String(100))
    path: Mapped[str | None] = mapped_column(
        String(512)
    )  # e.g. CRM object type or API path prefix
    file_name: Mapped[str | None] = mapped_column(
        String(255)
    )  # e.g. property / field name
    data_type: Mapped[str | None] = mapped_column(String(50))
    sensitivity_level: Mapped[str | None] = mapped_column(String(20))
    pattern_detected: Mapped[str | None] = mapped_column(String(500))
    norm_tag: Mapped[str | None] = mapped_column(String(500))
    ml_confidence: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


# save_finding aliases → ApplicationFinding (#1613)
_APPLICATION_SOURCE_TYPES = frozenset({"application", "api", "crm", "saas"})


class NotificationSendLog(Base):
    """
    Append-only log of outbound notification attempts (webhooks).
    Does not store message body; error_summary is redacted/truncated for operator review only.
    """

    __tablename__ = "notification_send_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    trigger: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # scan_complete, manual
    recipient: Mapped[str] = mapped_column(
        String(16), nullable=False
    )  # operator, tenant
    channel: Mapped[str | None] = mapped_column(String(32), nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


class ScanFailure(Base):
    """Record of a target that could not be scanned (unreachable, auth, permission)."""

    __tablename__ = "scan_failures"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str | None] = mapped_column(
        String(50)
    )  # unreachable, auth_failed, permission_denied, timeout, sampling_error, error
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


# #2306 (design 2306, R6-1): reasons with a hint of their own. "error" (unexpected) stays
# on the generic hint on purpose.
_OBJECT_STORAGE_HINTS: dict[str, str] = {
    "config_error": (
        "The target configuration was refused before any request. Fix the key named in the "
        "detail (driver, bucket, region, endpoint_url, limits, timeout or auth.*_from_env) "
        "and re-run; see USAGE.md."
    ),
    "not_found": (
        "The bucket or container was not found. Check its name and region (or endpoint_url) "
        "in the target configuration."
    ),
    "throttled": (
        "The provider kept throttling the listing (SlowDown). Re-run later or off-peak, or "
        "lower max_objects to list less per run."
    ),
    "scope_violation": (
        "The destination host was refused (outbound guard or a redirect). Check the "
        "endpoint and region; for a private endpoint of an S3-compatible server set "
        "allow_private_networks: true on that target only."
    ),
    "protocol_error": (
        "The server answered something the reader could not use (malformed, oversized or "
        "looping listing). Objects listed before it were scanned; the rest was not. Check "
        "the server version and re-run."
    ),
    "limit_reached": (
        "A limit was reached, so coverage of this target is partial. The details name "
        "the limit. Object storage: raise or disable max_objects, max_download_bytes or "
        "max_object_bytes. The built-in listing page ceiling cannot be disabled; split "
        "the target by prefix. Microsoft 365: raise messages.max_pages_per_mailbox "
        "(Exchange Online) or max_depth (SharePoint Online). Redis: raise file_scan.sample_limit "
        "for more keys; what is read of each value is fixed. MongoDB, HubSpot and Datadog: "
        "the limit is built in; narrow the target where possible and review the rest by "
        "other means. See USAGE.md."
    ),
    "too_large": (
        "An object was larger than max_object_bytes and was not scanned. Raise "
        "max_object_bytes (or set it to unlimited) for this target to include it."
    ),
    "unsafe_key": (
        "An object key has a '.' or '..' segment and cannot be requested safely; it was not "
        "read. Rename the object to scan it."
    ),
    "size_mismatch": (
        "An object did not match the size the listing declared and was discarded. Re-run; if "
        "it repeats, check the object or the server."
    ),
    "download_failed": (
        "Some objects could not be downloaded (access denied, missing or a server error). "
        "Check the read permission on the objects and re-run; see the Target coverage sheet."
    ),
    "extract_failed": (
        "An object was downloaded but the file pipeline failed on it, so it was not scanned "
        "(the rest of the target was). Check the file type and the extraction options under "
        "file_scan, then re-run."
    ),
    "skipped": (
        "Some listed objects were not scanned (see the counts per reason). This is not a "
        "clean result; see the Target coverage sheet and the hints of each reason."
    ),
}


# Reasons that leave a target, or a part of it, unread because of an error. Per-file
# coverage notes (skipped, limit_reached, archive_*, encrypted_*) are not listed.
_TARGET_FAILURE_REASONS = frozenset(
    {
        "auth_failed",
        "auth_required",
        "authentication_failed",
        "config_error",
        "download_failed",
        "error",
        "extract_failed",
        "image_probe_error",
        "missing_optional_dependency",
        "not_found",
        "permission_denied",
        "protocol_error",
        "redis_error",
        "sampling_error",
        "scope_violation",
        "size_mismatch",
        "throttled",
        "tier_blocked",
        "timeout",
        "unknown_connector_type",
        "unreachable",
    }
)
# Not an error, so the session does not fail and ``--resume`` has nothing to retry, but a
# finding missing from such a target may only be beyond the limit (``diff_sessions``).
_PARTIAL_COVERAGE_REASONS = frozenset({"limit_reached"})
# Reasons also recorded per file or column, next to items that were read.
_PER_ITEM_FAILURE_REASONS = frozenset(
    {"missing_optional_dependency", "permission_denied", "sampling_error"}
)
# Recorded per column of a SQL table; the table stays open until it is read in full.
_COLUMN_FAILURE_REASONS = frozenset({"image_probe_error", "sampling_error"})
# What may differ between two readings of the same place and pattern (#2719 S12).
_COLUMNS_NOT_COMPARED = frozenset(
    {
        "id",
        "created_at",
        "content_fingerprint",
        "data_type",
        "engine_details",
        "ml_confidence",
        "server_ip",
        "source_mtime_ns",
        "source_size",
    }
)
# On a local tree a missing reader affects single files, not the target.
_LOCAL_TREE_TYPES = frozenset({"filesystem", "nfs"})


def failure_hint(reason: str) -> str:
    """
    Map a failure reason into a human-friendly next step.
    Used in reports and logs to help operators fix issues before re-running.
    """
    r = (reason or "").lower()
    if r == "unreachable":
        return (
            "Target did not respond. Check network connectivity (DNS, VPN, routing, firewall rules) "
            "and that the host/path is reachable from the audit host or container."
        )
    if r in {"auth_failed", "authentication_failed"}:
        return (
            "Authentication failed. Verify username/password, tokens or OAuth client credentials, "
            "and check for account lockouts or IP restrictions."
        )
    if r == "permission_denied":
        return (
            "Permission denied. Grant the scanner read access to this resource (filesystem/share/endpoint) "
            "or run it as a user/service account that already has permission."
        )
    if r == "timeout":
        return (
            "Operation timed out. Check for high latency, overloaded target, or too strict timeouts. "
            "Consider increasing timeout values and re-running during off-peak hours. "
            "You can set timeouts in config (timeouts.connect_seconds, timeouts.read_seconds) or per target; see USAGE.md."
        )
    if r == "sampling_error":
        return (
            "Column sampling failed (SQL syntax, permissions, or connectivity). The column was not "
            "evaluated — this is not a clean result. Check dialect-specific sampling notes, credentials, "
            "and the detailed message; fix the target or sampling plan before re-running."
        )
    if r == "image_probe_error":
        return (
            "Image/BLOB probe failed for this column (SQL dialect, permissions or connectivity). "
            "Text detection still ran, but image presence was not evaluated: not a clean result "
            "for images. Check the detailed message and the dialect notes."
        )
    if r == "encrypted_no_password":
        return (
            "File or archive member is encrypted and no password was configured. This is not a clean "
            "result — add the password under file_scan.file_passwords (or the matching extension key) "
            "and re-run, or exclude the path if decryption is out of scope."
        )
    if r == "wrong_password":
        return (
            "Password was provided but decryption failed. Verify file_scan.file_passwords for this "
            "extension; a wrong password is not a clean scan result."
        )
    hint = _OBJECT_STORAGE_HINTS.get(r)
    if hint is not None:
        return hint
    return (
        "Unexpected error. Review the detailed message and audit log, verify the target configuration "
        "(host, port, path, credentials) and test connectivity manually before re-running."
    )


class DataWipeLog(Base):
    """
    Audit log for destructive maintenance operations (e.g. wiping all scan data).
    Rows in this table are preserved when wipe_all_data() is called so that there is a trace
    of when and why previous history was cleared.
    """

    __tablename__ = "data_wipe_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wiped_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)
    reason: Mapped[str] = mapped_column(Text, nullable=False)


class AggregatedIdentificationRisk(Base):
    """
    One record per (session, target, table-or-file) where multiple quasi-identifier
    categories (gender, job_position, health, address, phone, etc.) were found together,
    indicating possible identification or re-identification risk (LGPD Art. 5, GDPR Recital 26).
    """

    __tablename__ = "aggregated_identification_risk"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str | None] = mapped_column(String(100))
    source_type: Mapped[str | None] = mapped_column(String(20))  # database | filesystem
    table_or_file: Mapped[str | None] = mapped_column(
        String(512)
    )  # schema.table or file name
    columns_involved: Mapped[str | None] = mapped_column(
        Text
    )  # comma-separated column/file names
    categories: Mapped[str | None] = mapped_column(
        Text
    )  # comma-separated category names
    explanation: Mapped[str | None] = mapped_column(Text)
    sensitivity_level: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


# ``source_type`` of a row about the scan engine itself, not about a scanned source.
_ENGINE_SOURCE_TYPE = "engine"
_DL_STEP_PRODUCT = "deep_learning_step"


class DataSourceInventory(Base):
    """
    Best-effort inventory of source technology/version/protocol for a scan target.

    Phase 1 scope: keep schema generic and additive so connectors can populate partially
    (unknown values are allowed). Hardening/CVE correlation can build on top later.
    """

    __tablename__ = "data_source_inventory"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str] = mapped_column(String(100), nullable=False)
    source_type: Mapped[str] = mapped_column(
        String(40), nullable=False
    )  # database, api, bi, share, etc.
    product: Mapped[str | None] = mapped_column(String(120), nullable=True)
    product_version: Mapped[str | None] = mapped_column(String(120), nullable=True)
    protocol_or_api_version: Mapped[str | None] = mapped_column(
        String(120), nullable=True
    )
    transport_security: Mapped[str | None] = mapped_column(String(120), nullable=True)
    raw_details: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )  # JSON/text payload from connector probe
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


class CryptoControlsAudit(Base):
    """
    Opt-in strong-crypto / controls validation results per target (Order 5 Phase 2).

    Populated only when ``scan.validate_crypto`` is enabled. Never stores PEMs,
    keys, or connection strings — only short result enums and detail summaries.
    """

    __tablename__ = "crypto_controls_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str] = mapped_column(String(100), nullable=False)
    connection_type: Mapped[str] = mapped_column(
        String(40), nullable=False
    )  # database, api, share, …
    strong_crypto_result: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # ok|warning|fail|…
    strong_crypto_details: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    inferred_controls_summary: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )  # Phase 3: count-by-category heuristics only
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)


class ScanObjectState(Base):
    """Cross-session file identity index — Phase 2 of incremental scan (ADR-0051).

    One row per (target_name, abs_path); upserted after each filesystem finding.
    Enables cross-session diff queries: "which files changed since the last scan?"
    without scanning the full corpus again.

    NULL fields mean either the column was not collected (pre-Phase-1 row) or stat
    failed at scan time.  ``updated_at`` is refreshed on every upsert.
    """

    __tablename__ = "scan_object_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    abs_path: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    last_session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # File identity collected at the last scan (mirrors FilesystemFinding Phase 1 fields).
    mtime_ns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content_fingerprint: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_sensitivity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=_utc_now, onupdate=_utc_now
    )

    __table_args__ = (
        UniqueConstraint("target_name", "abs_path", name="uq_scan_object_path"),
    )


class WebAuthnCredential(Base):
    """
    One registered WebAuthn passkey for dashboard session auth (Phase 1, vendor-neutral RP).
    Single-operator deployments typically store one row; sign_count updates on each authentication.
    """

    __tablename__ = "webauthn_credentials"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[bytes] = mapped_column(LargeBinary(64), nullable=False, index=True)
    credential_id: Mapped[bytes] = mapped_column(
        LargeBinary(512), nullable=False, unique=True
    )
    public_key: Mapped[bytes] = mapped_column(LargeBinary(2048), nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)
    # JSON array of role names, e.g. ["reports_reader","dashboard"]. NULL = use config api.rbac.default_roles.
    roles_json: Mapped[str | None] = mapped_column(String(512), nullable=True)
    session_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ScanTargetOrigin(Base):
    """
    Connector origin per target per session (T8.2, #2272).

    One row per (session_id, target_name, connector_type). The unique constraint
    prevents duplicates. The table is additive: old DBs without it are compatible
    because Base.metadata.create_all creates missing tables on open (F5).
    """

    __tablename__ = "scan_target_origins"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_name: Mapped[str] = mapped_column(String(100), nullable=False)
    connector_type: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=_utc_now, nullable=True
    )
    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "target_name",
            "connector_type",
            name="uq_scan_target_origins_peer",
        ),
    )


class MaturityAssessmentAnswer(Base):
    """
    One answer line for the organizational maturity self-assessment POC (GRC-style).
    Not scan findings; grouped by ``batch_id`` (one browser submit).
    ``row_hmac`` is HMAC-SHA256 (hex) when ``api.maturity_integrity_secret_from_env`` /
    ``DATA_BOAR_MATURITY_INTEGRITY_SECRET`` was set at write time; empty otherwise.
    """

    __tablename__ = "maturity_assessment_answers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=_utc_now)
    locale_slug: Mapped[str] = mapped_column(String(32), nullable=False)
    pack_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    question_id: Mapped[str] = mapped_column(String(128), nullable=False)
    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    row_hmac: Mapped[str] = mapped_column(String(64), nullable=False, default="")


def _names_a_table(row: ScanFailure, tables: tuple[str, ...]) -> bool:
    """True when *row* is the failure of a column of one of *tables*."""
    details = (row.details or "").removeprefix("image_probe ")
    return row.reason in _COLUMN_FAILURE_REASONS and details.startswith(tables)


def _changed_on_disk(rec: ScanFileCheckpoint) -> bool:
    """True when the file is gone or is not the one the checkpoint was written for."""
    try:
        st = os.stat(rec.abs_path)
    except OSError:
        return True
    return (st.st_mtime_ns, st.st_size) != (rec.mtime_ns, rec.size)


# Modules pandas needs for each spreadsheet; its failure does not name them.
_SPREADSHEET_READERS = {
    ".xlsx": "openpyxl",
    ".xlsm": "openpyxl",
    ".xls": "xlrd",
    ".xlsb": "pyxlsb",
}


def _reader_installed(details: str) -> bool:
    """True when the module that a "no reader installed" failure misses is here now."""
    named = re.search(r"No module named '(\w+)", details)
    ext = re.search(r"no reader installed for (\.\w+)", details)
    module = named[1] if named else None
    if module is None and ext:
        module = _SPREADSHEET_READERS.get(ext[1].lower())
    return module is not None and module_available(module)


def _file_name_in(details: str) -> str:
    """File name in "<name>: ..." or "<root>/<name>: ..."."""
    return re.split(r"[\\/]", details.split(": ")[0])[-1]


def _may_be_read_now(details: str, files: list[ScanFileCheckpoint]) -> bool:
    """True when a file left without a reader changed, or its reader was installed."""
    return bool(files) and (
        _reader_installed(details) or any(map(_changed_on_disk, files))
    )


_FINDING_MODELS: tuple[Any, ...] = (
    DatabaseFinding,
    FilesystemFinding,
    ApplicationFinding,
)


@dataclass
class RowsBeforeResume:
    """Ids of the rows a target had before a resume read it again (#2719).

    Ids, not a high-water mark: SQLite reuses the ids of deleted rows.
    """

    findings: dict[Any, set[int]] = field(default_factory=dict)
    failures: set[int] = field(default_factory=set)
    stale_failures: set[int] = field(default_factory=set)


class LocalDBManager:
    """Single SQLite DB for all audit results; session id set externally (core.session)."""

    def __init__(self, db_path: str = "audit_results.db"):
        # NullPool so each connection is closed when returned (avoids ResourceWarning on Python 3.13+)
        self.engine = create_engine(f"sqlite:///{db_path}", poolclass=NullPool)
        Base.metadata.create_all(self.engine)
        self._ensure_aggregated_table()
        self._ensure_tenant_column()
        self._ensure_technician_column()
        self._ensure_config_scope_hash_column()
        self._ensure_jurisdiction_hint_column()
        self._ensure_session_pid_columns()
        self._ensure_data_source_inventory_table()
        self._ensure_crypto_controls_audit_table()
        self._ensure_notification_send_log_table()
        self._ensure_maturity_assessment_answers_table()
        self._ensure_maturity_row_hmac_column()
        self._ensure_application_findings_table()
        self._ensure_webauthn_credentials_table()
        self._ensure_webauthn_roles_json_column()
        self._ensure_webauthn_session_epoch_column()
        self._ensure_source_mtime_ns_column()
        self._ensure_source_size_column()
        self._ensure_content_fingerprint_column()
        self._ensure_scan_table_checkpoints_table()
        self._ensure_scan_file_checkpoints_table()
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        # Earlier findings of a SQL table being read again, until it is completed.
        self._table_rows_to_replace: dict[tuple[str, str, str, str], set[int]] = {}
        self._current_session_id: str | None = None
        # Crash-recovery: mark dead-PID / legacy-NULL orphans as interrupted (#1251).
        self.reap_orphaned_running_sessions()

    def _ensure_tenant_column(self) -> None:
        """Add tenant_name column to scan_sessions if missing (migration for existing DBs)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('scan_sessions') WHERE name='tenant_name'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE scan_sessions ADD COLUMN tenant_name VARCHAR(255)"
                    )
                )
                conn.commit()

    def _ensure_technician_column(self) -> None:
        """Add technician_name column to scan_sessions if missing (migration for existing DBs)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('scan_sessions') WHERE name='technician_name'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE scan_sessions ADD COLUMN technician_name VARCHAR(255)"
                    )
                )
                conn.commit()

    def _ensure_config_scope_hash_column(self) -> None:
        """Add config_scope_hash column to scan_sessions if missing (migration for existing DBs)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('scan_sessions') WHERE name='config_scope_hash'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE scan_sessions ADD COLUMN config_scope_hash VARCHAR(64)"
                    )
                )
                conn.commit()

    def _ensure_jurisdiction_hint_column(self) -> None:
        """Add jurisdiction_hint column to scan_sessions if missing (migration)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('scan_sessions') WHERE name='jurisdiction_hint'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE scan_sessions ADD COLUMN jurisdiction_hint INTEGER DEFAULT 0"
                    )
                )
                conn.commit()

    def _ensure_session_pid_columns(self) -> None:
        """Add pid / owner_hostname for orphan reaper (#1251)."""
        with self.engine.connect() as conn:
            cols = {
                row[1]
                for row in conn.execute(
                    text("PRAGMA table_info(scan_sessions)")
                ).fetchall()
            }
            if "pid" not in cols:
                conn.execute(text("ALTER TABLE scan_sessions ADD COLUMN pid INTEGER"))
            if "owner_hostname" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE scan_sessions ADD COLUMN owner_hostname VARCHAR(255)"
                    )
                )
            if "owner_process_identity" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE scan_sessions "
                        "ADD COLUMN owner_process_identity VARCHAR(128)"
                    )
                )
            if "retry_started_at" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE scan_sessions ADD COLUMN retry_started_at DATETIME"
                    )
                )
            conn.commit()

    def _create_table_if_missing(self, model: type[Base]) -> None:
        """Create the model's table when missing (additive migration)."""
        table = model.__table__
        if not isinstance(table, Table):
            raise TypeError(f"{model.__name__} is not mapped to a table")
        table.create(self.engine, checkfirst=True)

    def _ensure_scan_file_checkpoints_table(self) -> None:
        """Create scan_file_checkpoints when missing (#1820 epic 2)."""
        self._create_table_if_missing(ScanFileCheckpoint)

    def _ensure_scan_table_checkpoints_table(self) -> None:
        """Create scan_table_checkpoints when missing (#1330)."""
        self._create_table_if_missing(ScanTableCheckpoint)

    def _ensure_aggregated_table(self) -> None:
        """Create aggregated_identification_risk table if it does not exist."""
        self._create_table_if_missing(AggregatedIdentificationRisk)

    def _ensure_application_findings_table(self) -> None:
        """Create application_findings when missing (API/CRM bucket — #1613)."""
        self._create_table_if_missing(ApplicationFinding)

    def _ensure_data_source_inventory_table(self) -> None:
        """Create data_source_inventory table if it does not exist."""
        self._create_table_if_missing(DataSourceInventory)

    def _ensure_crypto_controls_audit_table(self) -> None:
        """Create crypto_controls_audit table if it does not exist."""
        self._create_table_if_missing(CryptoControlsAudit)

    def _ensure_notification_send_log_table(self) -> None:
        """Create notification_send_log table if it does not exist (additive migration)."""
        self._create_table_if_missing(NotificationSendLog)

    def _ensure_maturity_assessment_answers_table(self) -> None:
        """Create maturity_assessment_answers table if it does not exist (additive migration)."""
        self._create_table_if_missing(MaturityAssessmentAnswer)

    def _ensure_maturity_row_hmac_column(self) -> None:
        """Add row_hmac column for tamper-evident MAC (additive migration)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('maturity_assessment_answers') "
                    "WHERE name='row_hmac'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE maturity_assessment_answers "
                        "ADD COLUMN row_hmac VARCHAR(64) DEFAULT '' NOT NULL"
                    )
                )
                conn.commit()

    def _ensure_webauthn_credentials_table(self) -> None:
        """Create webauthn_credentials table if missing (additive migration)."""
        self._create_table_if_missing(WebAuthnCredential)

    def _ensure_webauthn_roles_json_column(self) -> None:
        """Add roles_json column for RBAC (#86 Phase 2) when missing."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('webauthn_credentials') "
                    "WHERE name='roles_json'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE webauthn_credentials ADD COLUMN roles_json VARCHAR(512)"
                    )
                )
                conn.commit()

    def _ensure_webauthn_session_epoch_column(self) -> None:
        """Add session_epoch when missing (logout revocation, #2079)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('webauthn_credentials') "
                    "WHERE name='session_epoch'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE webauthn_credentials ADD COLUMN "
                        "session_epoch INTEGER NOT NULL DEFAULT 0"
                    )
                )
                conn.commit()

    def _ensure_source_mtime_ns_column(self) -> None:
        """Add source_mtime_ns to filesystem_findings if missing (Phase 1 migration)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('filesystem_findings') "
                    "WHERE name='source_mtime_ns'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE filesystem_findings "
                        "ADD COLUMN source_mtime_ns BIGINT"
                    )
                )
                conn.commit()

    def _ensure_source_size_column(self) -> None:
        """Add source_size to filesystem_findings if missing (Phase 1 migration)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('filesystem_findings') "
                    "WHERE name='source_size'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE filesystem_findings ADD COLUMN source_size BIGINT"
                    )
                )
                conn.commit()

    def _ensure_content_fingerprint_column(self) -> None:
        """Add content_fingerprint to filesystem_findings if missing (Phase 1 migration)."""
        with self.engine.connect() as conn:
            r = conn.execute(
                text(
                    "SELECT 1 FROM pragma_table_info('filesystem_findings') "
                    "WHERE name='content_fingerprint'"
                )
            )
            if r.fetchone() is None:
                conn.execute(
                    text(
                        "ALTER TABLE filesystem_findings "
                        "ADD COLUMN content_fingerprint VARCHAR(16)"
                    )
                )
                conn.commit()

    def webauthn_credential_count(self) -> int:
        """Return number of registered WebAuthn credentials."""
        session = self._session_factory()
        try:
            return int(session.query(func.count(WebAuthnCredential.id)).scalar() or 0)
        finally:
            session.close()

    def webauthn_list_credentials(self) -> list[dict[str, Any]]:
        """Return all credentials for authentication allowCredentials."""
        session = self._session_factory()
        try:
            rows = session.query(WebAuthnCredential).all()
            out: list[dict[str, Any]] = []
            for r in rows:
                out.append(
                    {
                        "credential_id": _as_sql_bytes(r.credential_id),
                        "public_key": _as_sql_bytes(r.public_key),
                        "sign_count": int(r.sign_count),
                        "user_id": _as_sql_bytes(r.user_id),
                    }
                )
            return out
        finally:
            session.close()

    def webauthn_save_credential(
        self,
        *,
        user_id: bytes,
        credential_id: bytes,
        public_key: bytes,
        sign_count: int,
    ) -> None:
        """Persist a verified registration credential."""
        uid = user_id[:64]
        cid = credential_id[:512]
        pk = public_key[:2048]
        sc = int(sign_count)
        session = self._session_factory()
        try:
            row = WebAuthnCredential(
                user_id=uid,
                credential_id=cid,
                public_key=pk,
                sign_count=sc,
            )
            session.add(row)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def webauthn_update_sign_count(self, credential_id: bytes, new_count: int) -> None:
        """Update sign_count after successful authentication."""
        cid = credential_id[:512]
        session = self._session_factory()
        try:
            row = (
                session.query(WebAuthnCredential)
                .filter(WebAuthnCredential.credential_id == cid)
                .one_or_none()
            )
            if row is None:
                return
            row.sign_count = int(new_count)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def webauthn_roles_json_for_user_id(self, user_id: bytes) -> str | None:
        """Return stored ``roles_json`` for the WebAuthn user id, or None if unknown / unset."""
        uid = user_id[:64]
        session = self._session_factory()
        try:
            row = (
                session.query(WebAuthnCredential)
                .filter(WebAuthnCredential.user_id == uid)
                .one_or_none()
            )
            if row is None:
                return None
            rj = row.roles_json
            if rj is None:
                return None
            s = str(rj).strip()
            return s if s else None
        finally:
            session.close()

    def webauthn_session_epoch_for_user_id(self, user_id: bytes) -> int | None:
        """Indexed read of this user's session epoch.

        No cache: a cached epoch would keep a logged-out cookie valid until
        the cache entry expired.
        """
        uid = user_id[:64]
        session = self._session_factory()
        try:
            value = (
                session.query(func.max(WebAuthnCredential.session_epoch))
                .filter(WebAuthnCredential.user_id == uid)
                .scalar()
            )
            if value is None:
                return None
            return int(value)
        finally:
            session.close()

    def webauthn_bump_session_epoch(self, user_id: bytes) -> None:
        """Move every credential row for this user to max+1 in one transaction."""
        uid = user_id[:64]
        session = self._session_factory()
        try:
            current = (
                session.query(func.max(WebAuthnCredential.session_epoch))
                .filter(WebAuthnCredential.user_id == uid)
                .scalar()
            )
            if current is None:
                return
            nxt = int(current) + 1
            session.query(WebAuthnCredential).filter(
                WebAuthnCredential.user_id == uid
            ).update(
                {WebAuthnCredential.session_epoch: nxt},
                synchronize_session=False,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def save_maturity_assessment_answers(
        self,
        *,
        batch_id: str,
        locale_slug: str,
        pack_version: int,
        answers: dict[str, str],
        integrity_secret: bytes | None = None,
    ) -> None:
        """Persist questionnaire answers for one submit. Skips when ``answers`` is empty."""
        if not answers:
            return
        from core.maturity_assessment.integrity import compute_answer_hmac

        bid = (batch_id or "")[:64]
        loc = (locale_slug or "")[:32]
        pv = int(pack_version)
        session = self._session_factory()
        try:
            for qid, answer_text in answers.items():
                qkey = (qid or "")[:128]
                if not qkey:
                    continue
                atext = (answer_text or "")[:4000]
                mac = ""
                if integrity_secret:
                    mac = compute_answer_hmac(
                        integrity_secret,
                        batch_id=bid,
                        locale_slug=loc,
                        pack_version=pv,
                        question_id=qkey,
                        answer_text=atext,
                    )
                row = MaturityAssessmentAnswer(
                    batch_id=bid,
                    locale_slug=loc,
                    pack_version=pv,
                    question_id=qkey,
                    answer_text=atext,
                    row_hmac=mac,
                )
                session.add(row)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def maturity_assessment_rows_for_integrity(self) -> list[dict[str, object]]:
        """Return all maturity answer rows as dicts for HMAC verification."""
        session = self._session_factory()
        try:
            rows = session.query(MaturityAssessmentAnswer).all()
            return self._maturity_rows_to_integrity_dicts(rows)
        finally:
            session.close()

    def maturity_assessment_rows_for_integrity_batch(
        self, batch_id: str
    ) -> list[dict[str, object]]:
        """Return maturity answer rows for one ``batch_id`` (submit batch) for HMAC verification."""
        bid = (batch_id or "")[:64]
        session = self._session_factory()
        try:
            rows = (
                session.query(MaturityAssessmentAnswer)
                .filter(MaturityAssessmentAnswer.batch_id == bid)
                .all()
            )
            return self._maturity_rows_to_integrity_dicts(rows)
        finally:
            session.close()

    @staticmethod
    def _maturity_rows_to_integrity_dicts(
        rows: list[MaturityAssessmentAnswer],
    ) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        for r in rows:
            out.append(
                {
                    "batch_id": r.batch_id,
                    "locale_slug": r.locale_slug,
                    "pack_version": r.pack_version,
                    "question_id": r.question_id,
                    "answer_text": r.answer_text,
                    "row_hmac": r.row_hmac or "",
                }
            )
        return out

    def verify_maturity_assessment_integrity(self, secret: bytes | None) -> dict:
        """Recompute HMACs and compare to stored ``row_hmac`` (see ``integrity.verify_maturity_assessment_rows``)."""
        from core.maturity_assessment.integrity import verify_maturity_assessment_rows

        rows = self.maturity_assessment_rows_for_integrity()
        return verify_maturity_assessment_rows(secret=secret, rows=rows)

    def count_maturity_assessment_answers(self) -> int:
        """Row count for tests / diagnostics."""
        session = self._session_factory()
        try:
            return session.query(MaturityAssessmentAnswer).count()
        finally:
            session.close()

    def maturity_assessment_batch_summaries(
        self, *, limit: int = 50
    ) -> list[dict[str, object]]:
        """
        One row per distinct ``batch_id`` (newest submit first): time, locale, pack version, answer rows.

        Used for POC dashboard history; cap ``limit`` to keep the HTML table bounded.
        """
        cap = max(1, min(int(limit), 500))
        session = self._session_factory()
        try:
            q = (
                session.query(
                    MaturityAssessmentAnswer.batch_id,
                    func.min(MaturityAssessmentAnswer.created_at).label("submitted_at"),
                    func.count(MaturityAssessmentAnswer.id).label("answer_count"),
                    func.max(MaturityAssessmentAnswer.locale_slug).label("locale_slug"),
                    func.max(MaturityAssessmentAnswer.pack_version).label(
                        "pack_version"
                    ),
                )
                .group_by(MaturityAssessmentAnswer.batch_id)
                .order_by(desc(func.min(MaturityAssessmentAnswer.created_at)))
                .limit(cap)
            )
            out: list[dict[str, object]] = []
            for row in q.all():
                out.append(
                    {
                        "batch_id": str(row.batch_id),
                        "submitted_at": row.submitted_at,
                        "answer_count": int(row.answer_count),
                        "locale_slug": str(row.locale_slug),
                        "pack_version": int(row.pack_version),
                    }
                )
            return out
        finally:
            session.close()

    def record_notification_send_log(
        self,
        *,
        session_id: str | None,
        trigger: str,
        recipient: str,
        channel: str | None,
        success: bool,
        error_message: str | None = None,
    ) -> None:
        """
        Persist one outbound notification attempt. Safe to call from notify path; failures are swallowed.
        """
        from core.validation import sanitize_log_text

        err_stored: str | None = None
        if error_message:
            err_stored = sanitize_log_text(error_message)[:500]

        session = self._session_factory()
        try:
            row = NotificationSendLog(
                session_id=session_id or None,
                trigger=trigger[:32],
                recipient=recipient[:16],
                channel=(channel[:32] if channel else None),
                success=bool(success),
                error_summary=err_stored,
            )
            session.add(row)
            session.commit()
        except Exception:
            session.rollback()
            # Do not break scan/notify flow if audit insert fails
        finally:
            session.close()

    def set_current_session_id(self, session_id: str) -> None:
        self._current_session_id = session_id

    @property
    def current_session_id(self) -> str:
        return self._current_session_id or ""

    def get_session_status(self, session_id: str) -> str | None:
        """Return scan_sessions.status for *session_id*, or None if missing."""
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanSession)
                .filter(ScanSession.session_id == session_id)
                .first()
            )
            return str(rec.status) if rec is not None else None
        finally:
            session.close()

    def killed_retry_since(self, session_id: str) -> datetime | None:
        """When a retry of an ended session began, if its process died during it."""
        session = self._session_factory()
        try:
            return (
                session.query(ScanSession.retry_started_at)
                .filter(ScanSession.session_id == session_id)
                .scalar()
            )
        finally:
            session.close()

    def settle_killed_retry(self, target_names: Iterable[str], since: datetime) -> None:
        """Drop the second copies a killed retry left in the current session (#2711)."""
        sid = self._current_session_id
        for name in set(target_names):
            before = RowsBeforeResume()
            session = self._session_factory()
            try:
                for model in (*_FINDING_MODELS, ScanFailure):
                    ids = {
                        row_id
                        for (row_id,) in session.query(model.id).filter(
                            model.session_id == sid,
                            model.target_name == name,
                            model.created_at < since,
                        )
                    }
                    if model is ScanFailure:
                        before.failures = before.stale_failures = ids
                    else:
                        before.findings[model] = ids
            finally:
                session.close()
            self.settle_resumed_target(name, before, finished=False)

    def reopen_session_for_resume(
        self, session_id: str, *, retry: bool = False
    ) -> None:
        """Mark an interrupted/failed/running session as running again (#1330).

        ``retry``: the session had ended, and only its unread targets run.
        """
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanSession)
                .filter(ScanSession.session_id == session_id)
                .first()
            )
            if rec is None:
                return
            rec.status = "running"
            rec.finished_at = None
            rec.pid = os.getpid()
            rec.owner_hostname = socket.gethostname() or None
            rec.owner_process_identity = process_identity(os.getpid())
            rec.retry_started_at = _utc_now() if retry else None
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_file_checkpoints(
        self, target_name: str
    ) -> dict[str, tuple[int | None, int | None]]:
        """Return {abs_path: (mtime_ns, size)} checkpointed in the current session."""
        sid = self._current_session_id
        if not sid:
            return {}
        session = self._session_factory()
        try:
            rows = (
                session.query(ScanFileCheckpoint)
                .filter(
                    ScanFileCheckpoint.session_id == sid,
                    ScanFileCheckpoint.target_name == target_name,
                )
                .all()
            )
            return {r.abs_path: (r.mtime_ns, r.size) for r in rows}
        finally:
            session.close()

    def persist_file_batch(
        self,
        target_name: str,
        items: list[tuple[list[tuple[str, tuple, dict]], tuple | None, bool]],
    ) -> None:
        """Persist several files' writes and checkpoints in **one** transaction.

        Each item is ``(ops, checkpoint, replace)``: ``ops`` are recorded
        ``save_finding`` / ``save_failure`` / ``upsert_object_state`` calls in
        order; ``checkpoint`` is ``(abs_path, mtime_ns, size)`` or ``None`` for a
        file that did not finish; ``replace`` drops this session's earlier
        findings of the same file first (file changed since its checkpoint).
        A crash before commit loses the whole batch, findings and checkpoints
        together, so ``--resume`` re-scans those files without duplicates.
        ``upsert_object_state`` stays best-effort, as in the per-call path.
        """
        sid = self._current_session_id
        if not sid or not items:
            return
        session = self._session_factory()
        try:
            for ops, checkpoint, replace in items:
                if replace and checkpoint is not None:
                    self._delete_file_findings(session, sid, target_name, checkpoint[0])
                for name, args, kwargs in ops:
                    if name == "save_finding":
                        kw = dict(kwargs)
                        kind = args[0] if args else kw.pop("source_type", "")
                        row = self._finding_row(sid, kind, kw)
                        if row is not None:
                            session.add(row)
                    elif name == "save_failure":
                        session.add(self._failure_row(sid, *args, **kwargs))
                    elif name == "upsert_object_state":
                        try:
                            self._apply_object_state(session, **kwargs)
                        except Exception:
                            pass  # non-fatal, as in upsert_object_state callers
                if checkpoint is not None:
                    abs_path, mtime_ns, size = checkpoint
                    abs_path = storable_text(abs_path)
                    rec = (
                        session.query(ScanFileCheckpoint)
                        .filter_by(
                            session_id=sid, target_name=target_name, abs_path=abs_path
                        )
                        .first()
                    )
                    if rec is None:
                        session.add(
                            ScanFileCheckpoint(
                                session_id=sid,
                                target_name=target_name,
                                abs_path=abs_path,
                                mtime_ns=mtime_ns,
                                size=size,
                            )
                        )
                    else:
                        rec.mtime_ns = mtime_ns
                        rec.size = size
                        rec.updated_at = _utc_now()
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _delete_file_findings(
        session: Any, sid: str, target_name: str, abs_path: str
    ) -> None:
        """Drop this session's filesystem findings for one file (and its members)."""
        abs_path = storable_text(abs_path)
        parent, name = os.path.dirname(abs_path), os.path.basename(abs_path)
        # File names often contain LIKE wildcards ("_", "%"): match them literally.
        esc = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        (
            session.query(FilesystemFinding)
            .filter(
                FilesystemFinding.session_id == sid,
                FilesystemFinding.target_name == target_name,
                FilesystemFinding.path == parent,
                (FilesystemFinding.file_name == name)
                | FilesystemFinding.file_name.like(f"{esc} | %", escape="\\")
                | FilesystemFinding.file_name.like(f"{esc}|%", escape="\\"),
            )
            .delete(synchronize_session=False)
        )

    def list_completed_sql_tables(self, target_name: str) -> set[tuple[str, str]]:
        """Return {(schema, table)} marked completed for the current session."""
        sid = self._current_session_id
        if not sid:
            return set()
        session = self._session_factory()
        try:
            rows = (
                session.query(ScanTableCheckpoint)
                .filter(
                    ScanTableCheckpoint.session_id == sid,
                    ScanTableCheckpoint.target_name == target_name,
                    ScanTableCheckpoint.status == "completed",
                )
                .all()
            )
            return {(r.schema_name or "", r.table_name or "") for r in rows}
        finally:
            session.close()

    def list_targets_with_pending_sql_tables(self) -> set[str]:
        """Return the targets of the current session with a table still in progress."""
        sid = self._current_session_id
        if not sid:
            return set()
        session = self._session_factory()
        try:
            rows = (
                session.query(ScanTableCheckpoint.target_name)
                .filter(
                    ScanTableCheckpoint.session_id == sid,
                    ScanTableCheckpoint.status == "in_progress",
                )
                .distinct()
            )
            return {name for (name,) in rows}
        finally:
            session.close()

    def list_in_progress_sql_tables(self, target_name: str) -> set[tuple[str, str]]:
        """Return {(schema, table)} started but never completed in the current session."""
        sid = self._current_session_id
        if not sid:
            return set()
        session = self._session_factory()
        try:
            rows = (
                session.query(ScanTableCheckpoint)
                .filter(
                    ScanTableCheckpoint.session_id == sid,
                    ScanTableCheckpoint.target_name == target_name,
                    ScanTableCheckpoint.status == "in_progress",
                )
                .all()
            )
            return {(r.schema_name or "", r.table_name or "") for r in rows}
        finally:
            session.close()

    def mark_sql_table_in_progress(
        self,
        target_name: str,
        schema_name: str | None,
        table_name: str,
        *,
        replace: bool = False,
    ) -> None:
        """Record that sampling of this table has started. Never demotes completed.

        ``replace`` (#1322): the table was left ``in_progress`` by an interrupted
        run of this session. Its earlier findings leave when the table is completed,
        in the same transaction, so ``--resume`` neither duplicates them nor loses
        them if this read fails too (#2719). Names are matched by equality (never
        ``LIKE``).
        """
        sid = self._current_session_id
        if not sid or not table_name:
            return
        schema = (schema_name or "").strip()
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanTableCheckpoint)
                .filter_by(
                    session_id=sid,
                    target_name=target_name,
                    schema_name=schema,
                    table_name=table_name,
                )
                .first()
            )
            if replace and (rec is None or rec.status != "completed"):
                if schema_name:
                    schema_match = DatabaseFinding.schema_name == schema_name
                else:
                    schema_match = DatabaseFinding.schema_name.is_(None) | (
                        DatabaseFinding.schema_name == ""
                    )
                self._table_rows_to_replace[(sid, target_name, schema, table_name)] = {
                    row_id
                    for (row_id,) in session.query(DatabaseFinding.id).filter(
                        DatabaseFinding.session_id == sid,
                        DatabaseFinding.target_name == target_name,
                        DatabaseFinding.table_name == table_name,
                        schema_match,
                    )
                }
            if rec is not None:
                if rec.status != "completed":
                    rec.status = "in_progress"
                    rec.updated_at = _utc_now()
                session.commit()
                return
            session.add(
                ScanTableCheckpoint(
                    session_id=sid,
                    target_name=target_name,
                    schema_name=schema,
                    table_name=table_name,
                    status="in_progress",
                    updated_at=_utc_now(),
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def mark_sql_table_completed(
        self, target_name: str, schema_name: str | None, table_name: str
    ) -> None:
        """Mark the table completed only after all columns were processed (#1330)."""
        sid = self._current_session_id
        if not sid or not table_name:
            return
        schema = (schema_name or "").strip()
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanTableCheckpoint)
                .filter_by(
                    session_id=sid,
                    target_name=target_name,
                    schema_name=schema,
                    table_name=table_name,
                )
                .first()
            )
            now = _utc_now()
            if rec is None:
                session.add(
                    ScanTableCheckpoint(
                        session_id=sid,
                        target_name=target_name,
                        schema_name=schema,
                        table_name=table_name,
                        status="completed",
                        updated_at=now,
                    )
                )
            else:
                rec.status = "completed"
                rec.updated_at = now
            key = (sid, target_name, schema, table_name)
            self._delete_rows(
                session, DatabaseFinding, self._table_rows_to_replace.get(key, ())
            )
            session.commit()
            self._table_rows_to_replace.pop(key, None)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def mark_sql_table_failed(
        self, target_name: str, schema_name: str | None, table_name: str
    ) -> None:
        """The table was not read in full: it stays ``in_progress``, and the findings
        it had before this read stay too, without a second copy (#2719)."""
        key = (
            self._current_session_id or "",
            target_name,
            (schema_name or "").strip(),
            table_name,
        )
        if key not in self._table_rows_to_replace:
            return
        session = self._session_factory()
        try:
            self._delete_new_copies(
                session,
                DatabaseFinding,
                key[0],
                target_name,
                self._table_rows_to_replace[key],
            )
            session.commit()
            self._table_rows_to_replace.pop(key, None)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # --- Helpers for rate limiting and session state ---

    def get_running_sessions_count(self) -> int:
        """Return the number of sessions currently marked as running."""
        session = self._session_factory()
        try:
            return (
                session.query(ScanSession)
                .filter(ScanSession.status == "running")
                .count()
            )
        finally:
            session.close()

    def get_last_session(self) -> dict | None:
        """
        Return the most recent session by started_at (or None).
        Dict contains session_id, started_at (datetime) and status.
        """
        session = self._session_factory()
        try:
            s = (
                session.query(ScanSession)
                .order_by(ScanSession.started_at.desc())
                .first()
            )
            if not s:
                return None
            return {
                "session_id": s.session_id,
                "started_at": s.started_at,
                "status": s.status,
            }
        finally:
            session.close()

    def save_finding(self, source_type: str, **kwargs: Any) -> None:
        sid = self._current_session_id
        if not sid:
            return
        session = self._session_factory()
        try:
            finding = self._finding_row(sid, source_type, kwargs)
            if finding is not None:
                session.add(finding)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _finding_row(sid: str, source_type: str, kwargs: dict[str, Any]) -> Any:
        """Build the ORM row for one finding (shared by save_finding and batches)."""
        kind = (source_type or "").strip().lower()
        if kind == "database":
            model: Any = DatabaseFinding
        elif kind == "filesystem":
            model = FilesystemFinding
        elif kind in _APPLICATION_SOURCE_TYPES:
            model = ApplicationFinding
        else:
            return None
        kwargs["session_id"] = sid
        return model(
            **{
                k: storable_text(v) if isinstance(v, str) else v
                for k, v in kwargs.items()
                if hasattr(model, k)
            }
        )

    def upsert_object_state(
        self,
        target_name: str,
        abs_path: str,
        session_id: str,
        mtime_ns: int | None,
        size: int | None,
        content_fingerprint: str | None,
        sensitivity_level: str | None,
    ) -> None:
        """Upsert one row in scan_object_state (cross-session file identity index).

        Uses SQLite ``INSERT OR REPLACE`` semantics: if a row with the same
        ``(target_name, abs_path)`` exists it is replaced; otherwise inserted.
        This is Phase 2 of the incremental scan plan (ADR-0051).
        """
        session = self._session_factory()
        try:
            self._apply_object_state(
                session,
                target_name=target_name,
                abs_path=abs_path,
                session_id=session_id,
                mtime_ns=mtime_ns,
                size=size,
                content_fingerprint=content_fingerprint,
                sensitivity_level=sensitivity_level,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _apply_object_state(
        session: Any,
        *,
        target_name: str,
        abs_path: str,
        session_id: str,
        mtime_ns: int | None,
        size: int | None,
        content_fingerprint: str | None,
        sensitivity_level: str | None,
    ) -> None:
        abs_path = storable_text(abs_path)
        existing = (
            session.query(ScanObjectState)
            .filter_by(target_name=target_name, abs_path=abs_path)
            .first()
        )
        if existing is not None:
            existing.last_session_id = session_id
            existing.mtime_ns = mtime_ns
            existing.size = size
            existing.content_fingerprint = content_fingerprint
            existing.last_sensitivity = sensitivity_level
            existing.updated_at = _utc_now()
        else:
            session.add(
                ScanObjectState(
                    target_name=target_name,
                    abs_path=abs_path,
                    last_session_id=session_id,
                    mtime_ns=mtime_ns,
                    size=size,
                    content_fingerprint=content_fingerprint,
                    last_sensitivity=sensitivity_level,
                )
            )

    def get_object_state(
        self,
        target_name: str,
        abs_path: str,
    ) -> dict[str, Any] | None:
        """Return the latest identity record for (target_name, abs_path), or None.

        Used by Phase 3 (short-circuit) to check if a file changed since the last scan.
        """
        session = self._session_factory()
        try:
            row = (
                session.query(ScanObjectState)
                .filter_by(target_name=target_name, abs_path=storable_text(abs_path))
                .first()
            )
            if row is None:
                return None
            return {
                "target_name": row.target_name,
                "abs_path": row.abs_path,
                "last_session_id": row.last_session_id,
                "mtime_ns": row.mtime_ns,
                "size": row.size,
                "content_fingerprint": row.content_fingerprint,
                "last_sensitivity": row.last_sensitivity,
                "updated_at": row.updated_at,
            }
        finally:
            session.close()

    def failed_target_names(
        self,
        session_id: str,
        *,
        reasons: frozenset[str] = _TARGET_FAILURE_REASONS,
    ) -> set[str]:
        """Targets of the session that an error left unread, in full or in part."""
        session = self._session_factory()
        try:
            rows = (
                session.query(ScanFailure.target_name, ScanFailure.reason)
                .filter(
                    ScanFailure.session_id == session_id,
                    ScanFailure.reason.in_(reasons),
                )
                .distinct()
                .all()
            )
        finally:
            session.close()
        origins = self.get_target_origins(session_id) if rows else {}
        failed: set[str] = set()
        for target_name, reason in rows:
            if not target_name:
                continue
            origin = origins.get(target_name)
            if (
                reason == "missing_optional_dependency"
                and origin is not None
                and origin.connector_type in _LOCAL_TREE_TYPES
            ):
                continue
            failed.add(target_name)
        return failed

    def targets_with_files_to_read_now(self, session_id: str) -> set[str]:
        """Local targets with a file that had no reader and may be read now.

        Such a file alone does not fail its target, so ``failed_target_names`` leaves
        the target out.
        """
        from core.validation import sanitize_log_text

        session = self._session_factory()
        try:
            missing: dict[str, list[str]] = {}
            for target_name, details in session.query(
                ScanFailure.target_name, ScanFailure.details
            ).filter_by(session_id=session_id, reason="missing_optional_dependency"):
                missing.setdefault(target_name or "", []).append(details or "")
            found: set[str] = set()
            for target_name, rows in missing.items():
                by_name: dict[str, list[ScanFileCheckpoint]] = {}
                for rec in session.query(ScanFileCheckpoint).filter_by(
                    session_id=session_id, target_name=target_name
                ):
                    name = re.split(r"[\\/]", sanitize_log_text(rec.abs_path))[-1]
                    by_name.setdefault(name, []).append(rec)
                if any(
                    _may_be_read_now(details, by_name.get(_file_name_in(details), []))
                    for details in rows
                ):
                    found.add(target_name)
            return found
        finally:
            session.close()

    @staticmethod
    def _failures_to_be_read_again(
        session: Any, sid: str, target_name: str, failures: list[ScanFailure]
    ) -> list[ScanFailure]:
        """Failures of a checkpointed target that its next run records again if they
        persist. The checkpoint of their file is voided here, so the run reads it
        again: a file that was denied (``chmod`` changes neither its mtime nor its
        size), a SQLite file not fully sampled, and a file without a reader that
        changed since or whose reader was installed.
        """
        from core.validation import sanitize_log_text

        files = (
            session.query(ScanFileCheckpoint)
            .filter_by(session_id=sid, target_name=target_name)
            .all()
            if any(f.reason in _PER_ITEM_FAILURE_REASONS for f in failures)
            else []
        )
        by_label: dict[str, list[ScanFileCheckpoint]] = {}
        by_name: dict[str, list[ScanFileCheckpoint]] = {}
        for rec in files:
            path = sanitize_log_text(rec.abs_path)
            name = re.split(r"[\\/]", path)[-1]
            by_label.setdefault(path, []).append(rec)
            by_name.setdefault(name, []).append(rec)
            by_label.setdefault(f"{name}: permission denied while reading", []).append(
                rec
            )
        tables_read = LocalDBManager._completed_table_prefixes(
            session, sid, target_name
        )
        again: list[ScanFailure] = []
        for row in failures:
            details = row.details or ""
            if row.reason not in _TARGET_FAILURE_REASONS:
                continue
            if row.reason == "permission_denied" and files:
                denied = by_label.get(details, [])
                if not denied and ": folder not read (" not in details:
                    continue
                for rec in denied:
                    rec.size = -1
            elif row.reason in _PER_ITEM_FAILURE_REASONS and files:
                named = by_name.get(_file_name_in(details), [])
                if not named:
                    continue
                if row.reason != "sampling_error" and not _may_be_read_now(
                    details, named
                ):
                    continue
                for rec in named:
                    rec.size = -1
            elif _names_a_table(row, tables_read):
                continue
            again.append(row)
        return again

    def rows_before_resume(
        self, target_name: str, *, with_findings: bool
    ) -> RowsBeforeResume:
        """Note the rows *target_name* has in the current session before a re-read.

        Nothing is deleted here: ``settle_resumed_target`` decides after the re-read
        (#2685, #2719). Checkpointed connectors (filesystem/NFS, SQL/Snowflake)
        replace their own findings, so the caller passes ``with_findings=False``.
        """
        rows = RowsBeforeResume()
        sid = self._current_session_id
        if not sid:
            return rows
        session = self._session_factory()
        try:
            failures = (
                session.query(ScanFailure)
                .filter_by(session_id=sid, target_name=target_name)
                .all()
            )
            rows.failures = {f.id for f in failures}
            if with_findings:
                for model in _FINDING_MODELS:
                    rows.findings[model] = {
                        row_id
                        for (row_id,) in session.query(model.id).filter_by(
                            session_id=sid, target_name=target_name
                        )
                    }
            else:
                failures = self._failures_to_be_read_again(
                    session, sid, target_name, failures
                )
            rows.stale_failures = {f.id for f in failures}
            session.commit()
            return rows
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def settle_resumed_target(
        self, target_name: str, before: RowsBeforeResume, *, finished: bool
    ) -> None:
        """Keep the earlier rows or the new ones, once *target_name* was re-read.

        Finished without a failure: the earlier findings go. Otherwise they stay as
        evidence, and only the new copies of them go. The earlier failures go when
        the re-read finished, because it recorded what is still wrong.
        """
        sid = self._current_session_id
        if not sid:
            return
        # Tables whose read was cut short, by an error or by Ctrl+C.
        for key in list(self._table_rows_to_replace):
            if key[:2] == (sid, target_name):
                self.mark_sql_table_failed(target_name, key[2], key[3])
        session = self._session_factory()
        try:
            new_failures = {
                row_id
                for (row_id,) in session.query(ScanFailure.id).filter_by(
                    session_id=sid, target_name=target_name
                )
            } - before.failures
            if finished:
                self._delete_rows(session, ScanFailure, before.stale_failures)
            else:
                # A table completed before the interruption will not be read again.
                read_now = self._completed_table_prefixes(session, sid, target_name)
                for row in session.query(ScanFailure).filter_by(
                    session_id=sid, target_name=target_name
                ):
                    if row.id in before.stale_failures and _names_a_table(
                        row, read_now
                    ):
                        session.delete(row)
                self._delete_new_copies(
                    session, ScanFailure, sid, target_name, before.failures
                )
            for model, old in before.findings.items():
                if finished and not new_failures:
                    self._delete_rows(session, model, old)
                else:
                    self._delete_new_copies(session, model, sid, target_name, old)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _completed_table_prefixes(
        session: Any, sid: str, target_name: str
    ) -> tuple[str, ...]:
        """Start of the failure details of each table read in full."""
        return tuple(
            f"{t.schema_name}.{t.table_name}." if t.schema_name else f"{t.table_name}."
            for t in session.query(ScanTableCheckpoint).filter_by(
                session_id=sid, target_name=target_name, status="completed"
            )
        )

    @staticmethod
    def _delete_rows(session: Any, model: Any, ids: Iterable[int]) -> None:
        """Delete by id, in blocks that fit the SQLite limit of bound variables."""
        pending = sorted(ids)
        for start in range(0, len(pending), 500):
            session.query(model).filter(
                model.id.in_(pending[start : start + 500])
            ).delete(synchronize_session=False)

    @classmethod
    def _delete_new_copies(
        cls, session: Any, model: Any, sid: str, target_name: str, old: set[int]
    ) -> None:
        """Delete the rows that repeat one of *old*, one for one."""
        if not old:
            return
        columns = [
            c for c in model.__table__.columns if c.name not in _COLUMNS_NOT_COMPARED
        ]
        rows = [
            (row[0], tuple(row[1:]))
            for row in session.query(model.id, *columns)
            .filter(model.session_id == sid, model.target_name == target_name)
            .order_by(model.id)
        ]
        unmatched = Counter(content for row_id, content in rows if row_id in old)
        copies: list[int] = []
        for row_id, content in rows:
            if row_id not in old and unmatched[content] > 0:
                unmatched[content] -= 1
                copies.append(row_id)
        cls._delete_rows(session, model, copies)

    def save_failure(
        self,
        target_name: str,
        reason: str,
        details: str | None = None,
        *,
        session_id: str | None = None,
    ) -> None:
        """Record a failure for *session_id* (default: the session being scanned)."""
        sid = session_id or self._current_session_id
        if not sid:
            return
        row = self._failure_row(sid, target_name, reason, details)
        session = self._session_factory()
        try:
            session.add(row)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _failure_row(
        sid: str, target_name: str, reason: str, details: str | None
    ) -> ScanFailure:
        """Redact, mirror to the audit log (best-effort) and build the failure row."""
        from core.validation import sanitize_log_text

        # Same redaction for log line and SQLite (drivers/httpx may embed SQL or bodies in str(e)).
        stored_details = sanitize_log_text(storable_text((details or "").strip()))[
            :10000
        ]
        # Best-effort logging: mirror failures into the unified audit log so operators
        # can see which target was skipped and why.
        try:
            from utils.logger import get_logger

            logger = get_logger()
            logger.error(
                "Scan failure: session=%s target=%s reason=%s details=%s",
                sid,
                target_name,
                reason,
                stored_details,
            )
        except Exception:
            # Logging must not break persistence.
            pass
        return ScanFailure(
            session_id=sid,
            target_name=target_name,
            reason=reason,
            details=stored_details,
        )

    def get_findings(
        self, session_id: str | None = None
    ) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
        """Return (database, filesystem, application, failures) for session_id or current.

        Application findings are API/CRM/SaaS-style rows (#1613), not filesystem.
        """
        sid = session_id or self._current_session_id
        if not sid:
            return [], [], [], []
        session = self._session_factory()
        try:
            db_rows = (
                session.query(DatabaseFinding)
                .filter(DatabaseFinding.session_id == sid)
                .all()
            )
            fs_rows = (
                session.query(FilesystemFinding)
                .filter(FilesystemFinding.session_id == sid)
                .all()
            )
            app_rows = (
                session.query(ApplicationFinding)
                .filter(ApplicationFinding.session_id == sid)
                .all()
            )
            fail_rows = (
                session.query(ScanFailure).filter(ScanFailure.session_id == sid).all()
            )

            def row_to_dict(r):
                return {c.key: getattr(r, c.key) for c in r.__table__.columns}

            return (
                [row_to_dict(r) for r in db_rows],
                [row_to_dict(r) for r in fs_rows],
                [row_to_dict(r) for r in app_rows],
                [row_to_dict(r) for r in fail_rows],
            )
        finally:
            session.close()

    def _session_exists(self, session_id: str) -> bool:
        sid = (session_id or "").strip()
        if not sid:
            return False
        session = self._session_factory()
        try:
            return (
                session.query(ScanSession).filter(ScanSession.session_id == sid).first()
                is not None
            )
        finally:
            session.close()

    def diff_sessions(self, session_a: str, session_b: str) -> dict[str, Any]:
        """Return new/resolved/unread/changed findings between two scan sessions.

        ``unread``: findings of *session_a* missing from *session_b* whose target
        failed in *session_b*. The target was not re-read, so they are unknown,
        not resolved.
        """
        a = (session_a or "").strip()
        b = (session_b or "").strip()
        if not self._session_exists(a):
            raise ValueError(f"Unknown session: {a}")
        if not self._session_exists(b):
            raise ValueError(f"Unknown session: {b}")

        def _db_key(f: DatabaseFinding) -> tuple:
            return (
                f.target_name,
                f.schema_name,
                f.table_name,
                f.column_name,
                f.pattern_detected,
            )

        def _fs_key(f: FilesystemFinding) -> tuple:
            return (f.target_name, f.path, f.file_name, f.pattern_detected)

        def _app_key(f: ApplicationFinding) -> tuple:
            return (f.target_name, f.path, f.file_name, f.pattern_detected)

        session = self._session_factory()
        try:
            db_a = {
                _db_key(f): f
                for f in session.query(DatabaseFinding)
                .filter(DatabaseFinding.session_id == a)
                .all()
            }
            db_b = {
                _db_key(f): f
                for f in session.query(DatabaseFinding)
                .filter(DatabaseFinding.session_id == b)
                .all()
            }
            fs_a = {
                _fs_key(f): f
                for f in session.query(FilesystemFinding)
                .filter(FilesystemFinding.session_id == a)
                .all()
            }
            fs_b = {
                _fs_key(f): f
                for f in session.query(FilesystemFinding)
                .filter(FilesystemFinding.session_id == b)
                .all()
            }
            app_a = {
                _app_key(f): f
                for f in session.query(ApplicationFinding)
                .filter(ApplicationFinding.session_id == a)
                .all()
            }
            app_b = {
                _app_key(f): f
                for f in session.query(ApplicationFinding)
                .filter(ApplicationFinding.session_id == b)
                .all()
            }
        finally:
            session.close()

        failed_targets = self.failed_target_names(
            b, reasons=_TARGET_FAILURE_REASONS | _PARTIAL_COVERAGE_REASONS
        )

        def _diff(dict_a: dict, dict_b: dict) -> tuple[dict, dict, dict, dict]:
            new = {k: dict_b[k] for k in dict_b if k not in dict_a}
            missing = {k: dict_a[k] for k in dict_a if k not in dict_b}
            # Every key starts with the target name.
            unread = {k: f for k, f in missing.items() if k[0] in failed_targets}
            resolved = {k: f for k, f in missing.items() if k not in unread}
            changed = {
                k: (dict_a[k], dict_b[k])
                for k in dict_a
                if k in dict_b
                and (dict_a[k].sensitivity_level or "")
                != (dict_b[k].sensitivity_level or "")
            }
            return new, resolved, unread, changed

        db_new, db_resolved, db_unread, db_changed = _diff(db_a, db_b)
        fs_new, fs_resolved, fs_unread, fs_changed = _diff(fs_a, fs_b)
        app_new, app_resolved, app_unread, app_changed = _diff(app_a, app_b)

        new_high_count = sum(
            1
            for f in list(db_new.values())
            + list(fs_new.values())
            + list(app_new.values())
            if (f.sensitivity_level or "").upper() == "HIGH"
        )

        return {
            "session_a": a,
            "session_b": b,
            "database": {
                "new": db_new,
                "resolved": db_resolved,
                "unread": db_unread,
                "changed": db_changed,
            },
            "filesystem": {
                "new": fs_new,
                "resolved": fs_resolved,
                "unread": fs_unread,
                "changed": fs_changed,
            },
            "application": {
                "new": app_new,
                "resolved": app_resolved,
                "unread": app_unread,
                "changed": app_changed,
            },
            "new_high_count": new_high_count,
        }

    def get_session_scan_summary_for_notification(
        self, session_id: str
    ) -> dict[str, Any]:
        """
        Aggregate counts for operator scan-complete notifications (brief text, not full export).

        sensitivity_level buckets: HIGH, MEDIUM, LOW. DOB_POSSIBLE_MINOR counts pattern_detected matches.
        """
        sid = (session_id or "").strip()
        out: dict[str, Any] = {
            "session_id": sid,
            "status": "unknown",
            "tenant_name": None,
            "technician_name": None,
            "high": 0,
            "medium": 0,
            "low": 0,
            "total_findings": 0,
            "dob_possible_minor": 0,
            "scan_failures": 0,
        }
        if not sid:
            return out
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanSession).filter(ScanSession.session_id == sid).first()
            )
            if rec:
                out["status"] = (rec.status or "unknown").strip()
                out["tenant_name"] = rec.tenant_name
                out["technician_name"] = rec.technician_name
            buckets = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
            for model in (DatabaseFinding, FilesystemFinding, ApplicationFinding):
                rows = (
                    session.query(model.sensitivity_level, func.count(model.id))
                    .filter(model.session_id == sid)
                    .group_by(model.sensitivity_level)
                    .all()
                )
                for lev, cnt in rows:
                    k = (lev or "").strip().upper()
                    if k in buckets:
                        buckets[k] += int(cnt)
            out["high"] = buckets["HIGH"]
            out["medium"] = buckets["MEDIUM"]
            out["low"] = buckets["LOW"]
            out["total_findings"] = out["high"] + out["medium"] + out["low"]
            dob_db = (
                session.query(func.count(DatabaseFinding.id))
                .filter(
                    DatabaseFinding.session_id == sid,
                    DatabaseFinding.pattern_detected.like("%DOB_POSSIBLE_MINOR%"),
                )
                .scalar()
            )
            dob_fs = (
                session.query(func.count(FilesystemFinding.id))
                .filter(
                    FilesystemFinding.session_id == sid,
                    FilesystemFinding.pattern_detected.like("%DOB_POSSIBLE_MINOR%"),
                )
                .scalar()
            )
            dob_app = (
                session.query(func.count(ApplicationFinding.id))
                .filter(
                    ApplicationFinding.session_id == sid,
                    ApplicationFinding.pattern_detected.like("%DOB_POSSIBLE_MINOR%"),
                )
                .scalar()
            )
            out["dob_possible_minor"] = (
                int(dob_db or 0) + int(dob_fs or 0) + int(dob_app or 0)
            )
            fail_n = (
                session.query(func.count(ScanFailure.id))
                .filter(ScanFailure.session_id == sid)
                .scalar()
            )
            out["scan_failures"] = int(fail_n or 0)
            return out
        finally:
            session.close()

    def save_aggregated_identification_risks(
        self,
        session_id: str,
        records: list[dict[str, Any]],
    ) -> None:
        """Replace aggregated identification risk rows for this session with the given records."""
        sess = self._session_factory()
        try:
            sess.query(AggregatedIdentificationRisk).filter(
                AggregatedIdentificationRisk.session_id == session_id,
            ).delete(synchronize_session=False)
            for rec in records:
                row = AggregatedIdentificationRisk(
                    session_id=session_id,
                    target_name=rec.get("target_name"),
                    source_type=rec.get("source_type"),
                    table_or_file=rec.get("table_or_file"),
                    columns_involved=rec.get("columns_involved"),
                    categories=rec.get("categories"),
                    explanation=rec.get("explanation"),
                    sensitivity_level=rec.get("sensitivity_level"),
                )
                sess.add(row)
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    def save_data_source_inventory(
        self,
        target_name: str,
        source_type: str,
        product: str | None = None,
        product_version: str | None = None,
        protocol_or_api_version: str | None = None,
        transport_security: str | None = None,
        raw_details: str | None = None,
    ) -> None:
        """Persist one inventory row for the current session (best effort metadata)."""
        sid = self._current_session_id
        if not sid:
            return
        sess = self._session_factory()
        try:
            sess.add(
                DataSourceInventory(
                    session_id=sid,
                    target_name=target_name,
                    source_type=source_type,
                    product=product,
                    product_version=product_version,
                    protocol_or_api_version=protocol_or_api_version,
                    transport_security=transport_security,
                    raw_details=raw_details,
                )
            )
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    def save_crypto_controls_audit(
        self,
        target_name: str,
        connection_type: str,
        strong_crypto_result: str,
        strong_crypto_details: str | None = None,
        inferred_controls_summary: str | None = None,
    ) -> None:
        """Persist one crypto/controls audit row for the current session."""
        sid = self._current_session_id
        if not sid:
            return
        sess = self._session_factory()
        try:
            sess.add(
                CryptoControlsAudit(
                    session_id=sid,
                    target_name=target_name,
                    connection_type=connection_type,
                    strong_crypto_result=strong_crypto_result,
                    strong_crypto_details=strong_crypto_details,
                    inferred_controls_summary=inferred_controls_summary,
                )
            )
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    def update_crypto_controls_inferred_summary(
        self,
        target_name: str,
        inferred_controls_summary: str | None,
    ) -> None:
        """
        Attach Phase 3 inferred-controls summary to the latest crypto audit row
        for ``(session_id, target_name)``. Fail-soft callers should catch errors.
        """
        sid = self._current_session_id
        if not sid or not target_name or not inferred_controls_summary:
            return
        text = str(inferred_controls_summary).strip()
        if not text:
            return
        # Bound persisted text (summary builder already caps; belt-and-suspenders).
        text = text[:2000]
        sess = self._session_factory()
        try:
            row = (
                sess.query(CryptoControlsAudit)
                .filter(
                    CryptoControlsAudit.session_id == sid,
                    CryptoControlsAudit.target_name == target_name,
                )
                .order_by(CryptoControlsAudit.id.desc())
                .first()
            )
            if row is None:
                return
            row.inferred_controls_summary = text
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    def get_crypto_controls_audit(self, session_id: str | None = None) -> list[dict]:
        """Return crypto_controls_audit rows for session_id or current session."""
        sid = session_id or self._current_session_id
        if not sid:
            return []
        sess = self._session_factory()
        try:
            rows = (
                sess.query(CryptoControlsAudit)
                .filter(CryptoControlsAudit.session_id == sid)
                .all()
            )
            return [
                {
                    c.key: getattr(r, c.key)
                    for c in CryptoControlsAudit.__table__.columns
                }
                for r in rows
            ]
        finally:
            sess.close()

    def record_dl_not_run(self, reason: str) -> None:
        """Record once per session that the configured DL step did not run (#2553).

        Kept apart from the scanned sources: ``get_data_source_inventory`` skips it.
        One statement, so parallel targets cannot store it twice.
        """
        sid = self._current_session_id
        if not sid:
            return
        already = exists().where(
            DataSourceInventory.session_id == sid,
            DataSourceInventory.source_type == _ENGINE_SOURCE_TYPE,
            DataSourceInventory.product == _DL_STEP_PRODUCT,
        )
        session = self._session_factory()
        try:
            session.execute(
                insert(DataSourceInventory).from_select(
                    [
                        "session_id",
                        "target_name",
                        "source_type",
                        "product",
                        "raw_details",
                    ],
                    select(
                        literal(sid),
                        literal(""),
                        literal(_ENGINE_SOURCE_TYPE),
                        literal(_DL_STEP_PRODUCT),
                        literal(reason),
                    ).where(~already),
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_dl_not_run_reason(self, session_id: str) -> str | None:
        """Reason code stored by ``record_dl_not_run`` for the session, or None."""
        session = self._session_factory()
        try:
            row = (
                session.query(DataSourceInventory.raw_details)
                .filter(
                    DataSourceInventory.session_id == session_id,
                    DataSourceInventory.source_type == _ENGINE_SOURCE_TYPE,
                    DataSourceInventory.product == _DL_STEP_PRODUCT,
                )
                .first()
            )
            return row[0] if row else None
        finally:
            session.close()

    def get_data_source_inventory(self, session_id: str | None = None) -> list[dict]:
        """Return inventory rows for session_id or current session."""
        sid = session_id or self._current_session_id
        if not sid:
            return []
        sess = self._session_factory()
        try:
            rows = (
                sess.query(DataSourceInventory)
                .filter(
                    DataSourceInventory.session_id == sid,
                    DataSourceInventory.source_type != _ENGINE_SOURCE_TYPE,
                )
                .all()
            )
            return [
                {
                    c.key: getattr(r, c.key)
                    for c in DataSourceInventory.__table__.columns
                }
                for r in rows
            ]
        finally:
            sess.close()

    def get_aggregated_identification_risks(
        self, session_id: str | None = None
    ) -> list[dict]:
        """Return aggregated identification risk rows for session_id or current session."""
        sid = session_id or self._current_session_id
        if not sid:
            return []
        sess = self._session_factory()
        try:
            rows = (
                sess.query(AggregatedIdentificationRisk)
                .filter(
                    AggregatedIdentificationRisk.session_id == sid,
                )
                .all()
            )
            return [
                {
                    c.key: getattr(r, c.key)
                    for c in AggregatedIdentificationRisk.__table__.columns
                }
                for r in rows
            ]
        finally:
            sess.close()

    def list_sessions(self) -> list[dict]:
        """List all scan sessions with summary (session_id, started_at, status, counts including scan_failures)."""
        session = self._session_factory()
        try:
            sessions = (
                session.query(ScanSession).order_by(ScanSession.started_at.desc()).all()
            )

            # One grouped query per table, whatever the number of sessions.
            def counts(column: Any) -> dict[str, int]:
                grouped = session.query(column, func.count()).group_by(column)
                return {sid: total for sid, total in grouped}

            db_counts = counts(DatabaseFinding.session_id)
            fs_counts = counts(FilesystemFinding.session_id)
            app_counts = counts(ApplicationFinding.session_id)
            fail_counts = counts(ScanFailure.session_id)
            out = []
            for s in sessions:
                sid_val = s.session_id
                out.append(
                    {
                        "session_id": sid_val,
                        "started_at": s.started_at.isoformat()
                        if s.started_at
                        else None,
                        "finished_at": s.finished_at.isoformat()
                        if s.finished_at
                        else None,
                        "status": s.status,
                        "tenant_name": getattr(s, "tenant_name", None),
                        "technician_name": getattr(s, "technician_name", None),
                        "config_scope_hash": getattr(s, "config_scope_hash", None),
                        "jurisdiction_hint": bool(getattr(s, "jurisdiction_hint", 0)),
                        "database_findings": db_counts.get(sid_val, 0),
                        "filesystem_findings": fs_counts.get(sid_val, 0),
                        "application_findings": app_counts.get(sid_val, 0),
                        "scan_failures": fail_counts.get(sid_val, 0),
                    }
                )
            return out
        finally:
            session.close()

    def get_previous_session(self, session_id: str) -> dict | None:
        """
        Return the session immediately before the given one (by started_at desc), for trend comparison.
        Returns dict with session_id, started_at, database_findings, filesystem_findings, scan_failures, or None.
        """
        prev_list = self.get_previous_sessions(session_id, limit=1)
        return prev_list[0] if prev_list else None

    def get_previous_sessions(self, session_id: str, limit: int = 3) -> list[dict]:
        """
        Return up to `limit` sessions immediately before the given one (by started_at desc), for trend comparison.
        Most recent previous session first. Each dict has session_id, started_at, database_findings,
        filesystem_findings, scan_failures.
        """
        sessions = self.list_sessions()
        for i, s in enumerate(sessions):
            if s["session_id"] == session_id:
                return sessions[i + 1 : i + 1 + limit]
        return []

    def create_session_record(
        self,
        session_id: str,
        tenant_name: str | None = None,
        technician_name: str | None = None,
        config_scope_hash: str | None = None,
        jurisdiction_hint: bool = False,
    ) -> None:
        """Create a scan_sessions row. Optional tenant_name, technician_name, config_scope_hash, jurisdiction_hint."""
        session = self._session_factory()
        try:
            session.add(
                ScanSession(
                    session_id=session_id,
                    status="running",
                    tenant_name=(tenant_name or None),
                    technician_name=(technician_name or None),
                    config_scope_hash=(config_scope_hash or None),
                    jurisdiction_hint=1 if jurisdiction_hint else 0,
                    pid=os.getpid(),
                    owner_hostname=socket.gethostname() or None,
                    owner_process_identity=process_identity(os.getpid()),
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def record_target_origin(self, target_name: str, connector_type: str) -> None:
        """Record the connector type for a target in the current session.

        No-op if there is no current session. Duplicate (session_id, target_name,
        connector_type) is ignored thanks to the unique constraint; every other
        error propagates so the caller (the engine) can warn and keep scanning
        (T8.2 design, engine section).
        """
        from core.connector_origin import origin_for_type

        origin = origin_for_type(connector_type)
        if origin is None:
            return
        sid = self._current_session_id
        if not sid:
            return
        session = self._session_factory()
        try:
            session.add(
                ScanTargetOrigin(
                    session_id=sid,
                    target_name=target_name,
                    connector_type=origin.connector_type,
                )
            )
            session.commit()
        except IntegrityError:
            session.rollback()
            # Duplicate (session_id, target_name, connector_type): the unique
            # constraint already covers it; ignore.
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_target_origins(self, session_id: str) -> dict[str, ConnectorOrigin | None]:
        """Return a dict target_name -> ConnectorOrigin for the session.

        If the same target_name has more than one connector_type in the session,
        the value is None (origin not registered, never a guess).
        """
        from core.connector_origin import origin_for_type

        session = self._session_factory()
        try:
            rows = (
                session.query(ScanTargetOrigin)
                .filter(ScanTargetOrigin.session_id == session_id)
                .all()
            )
            # Group by target_name
            by_target: dict[str, list[str]] = {}
            for r in rows:
                by_target.setdefault(r.target_name, []).append(r.connector_type)
            result: dict[str, ConnectorOrigin | None] = {}
            for target_name, types in by_target.items():
                if len(types) == 1:
                    result[target_name] = origin_for_type(types[0])
                else:
                    # Same target name, multiple types: origin is unknown (None)
                    result[target_name] = None
            return result
        finally:
            session.close()

    def get_session_origin_labels(self, session_ids: list[str]) -> dict[str, list[str]]:
        """Return distinct origin labels per session, sorted alphabetically.

        Session with no records -> empty list. Labels are product/protocol names
        and are not translated.
        """
        from core.connector_origin import origin_for_type

        session = self._session_factory()
        try:
            result: dict[str, list[str]] = {}
            for sid in session_ids:
                rows = (
                    session.query(ScanTargetOrigin)
                    .filter(ScanTargetOrigin.session_id == sid)
                    .all()
                )
                labels: set[str] = set()
                for r in rows:
                    origin = origin_for_type(r.connector_type)
                    if origin is not None:
                        labels.add(origin.connector_label)
                result[sid] = sorted(labels)
            return result
        finally:
            session.close()

    def update_session_config_scope_hash(
        self, session_id: str, config_scope_hash: str | None
    ) -> None:
        """Set or clear config_scope_hash for an existing session."""
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanSession)
                .filter(ScanSession.session_id == session_id)
                .first()
            )
            if rec and hasattr(rec, "config_scope_hash"):
                rec.config_scope_hash = config_scope_hash or None
                session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def update_session_tenant(self, session_id: str, tenant_name: str | None) -> None:
        """Set or clear tenant_name for an existing session."""
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanSession)
                .filter(ScanSession.session_id == session_id)
                .first()
            )
            if rec:
                rec.tenant_name = tenant_name or None
                session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def update_session_technician(
        self, session_id: str, technician_name: str | None
    ) -> None:
        """Set or clear technician_name for an existing session."""
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanSession)
                .filter(ScanSession.session_id == session_id)
                .first()
            )
            if rec:
                rec.technician_name = technician_name or None
                session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def finish_session(self, session_id: str, status: str = "completed") -> None:
        """Mark a session terminal. Does not overwrite a session that already left ``running`` (#1251)."""
        session = self._session_factory()
        try:
            rec = (
                session.query(ScanSession)
                .filter(ScanSession.session_id == session_id)
                .first()
            )
            if rec and rec.status == "running":
                rec.finished_at = datetime.now(UTC)
                rec.status = status
                rec.retry_started_at = None
                session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def pid_is_alive(pid: int | None) -> bool:
        """True if ``pid`` refers to a live process (PermissionError = alive other-user)."""
        if pid is None or int(pid) <= 0:
            return False
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True

    def _owner_is_running(self, rec: ScanSession) -> bool:
        """True when the process that owns *rec* may still be alive on this host."""
        if not self.pid_is_alive(rec.pid):
            return False
        current = process_identity(rec.pid)
        if current is None:
            return True  # cannot tell processes apart: never reap a live PID
        if rec.owner_process_identity:
            return rec.owner_process_identity == current
        # Row written before the identity existed. Under our own PID it cannot be
        # ours, because this process records its identity.
        return not (rec.owner_hostname and rec.pid == os.getpid())

    def reap_orphaned_running_sessions(self) -> int:
        """
        Mark ``running`` sessions as ``interrupted`` when their owner PID is dead or
        unknown (NULL legacy rows), or when the PID now belongs to another process
        (#2372). Never reap a live owner on this host (#1251).

        Uses a conditional ``UPDATE … WHERE status='running'`` so a concurrent
        ``finish_session(..., completed)`` cannot be overwritten (TOCTOU-safe).

        Sessions with ``owner_hostname`` set to a *different* host are left alone
        (shared DB / multi-host safe).
        """
        local_host = socket.gethostname() or ""
        session = self._session_factory()
        reaped = 0
        try:
            rows = (
                session.query(ScanSession).filter(ScanSession.status == "running").all()
            )
            now = datetime.now(UTC)
            for rec in rows:
                host = rec.owner_hostname
                if host and local_host and host != local_host:
                    continue
                if self._owner_is_running(rec):
                    continue
                # Atomic terminal write: skip if status already left running.
                result = session.execute(
                    text(
                        "UPDATE scan_sessions SET status = :st, finished_at = :fa "
                        "WHERE session_id = :sid AND status = 'running'"
                    ),
                    {
                        "st": "interrupted",
                        # ISO string avoids sqlite3 datetime adapter DeprecationWarning
                        # on Python 3.12+ when binding via raw text().
                        "fa": now.isoformat(),
                        "sid": rec.session_id,
                    },
                )
                if not isinstance(result, CursorResult):
                    raise TypeError("UPDATE did not return a cursor result")
                if result.rowcount:
                    reaped += 1
            if reaped:
                session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        return reaped

    def get_current_findings_count(self) -> int:
        sid = self._current_session_id
        if not sid:
            return 0
        session = self._session_factory()
        try:
            db_c = (
                session.query(DatabaseFinding)
                .filter(DatabaseFinding.session_id == sid)
                .count()
            )
            fs_c = (
                session.query(FilesystemFinding)
                .filter(FilesystemFinding.session_id == sid)
                .count()
            )
            app_c = (
                session.query(ApplicationFinding)
                .filter(ApplicationFinding.session_id == sid)
                .count()
            )
            return db_c + fs_c + app_c
        finally:
            session.close()

    def list_data_wipe_log_entries(self) -> list[dict[str, Any]]:
        """Return all rows from data_wipe_log (newest last), ISO timestamps, for audit export."""
        session = self._session_factory()
        try:
            rows = session.query(DataWipeLog).order_by(DataWipeLog.id.asc()).all()
            out: list[dict[str, Any]] = []
            for r in rows:
                wiped = r.wiped_at
                out.append(
                    {
                        "id": r.id,
                        "wiped_at": wiped.isoformat() if wiped else None,
                        "reason": r.reason,
                    }
                )
            return out
        finally:
            session.close()

    def get_scan_sessions_summary(self) -> dict[str, Any]:
        """Aggregate counts for audit export (sessions may be empty after a wipe)."""
        session = self._session_factory()
        try:
            n = session.query(ScanSession).count()
            if n == 0:
                return {
                    "count": 0,
                    "first_started_at": None,
                    "last_started_at": None,
                }
            first = (
                session.query(ScanSession)
                .order_by(ScanSession.started_at.asc())
                .first()
            )
            last = (
                session.query(ScanSession)
                .order_by(ScanSession.started_at.desc())
                .first()
            )
            fa = first.started_at if first else None
            la = last.started_at if last else None
            return {
                "count": n,
                "first_started_at": fa.isoformat() if fa else None,
                "last_started_at": la.isoformat() if la else None,
            }
        finally:
            session.close()

    def wipe_all_data(self, reason: str) -> None:
        """
        Delete all scan sessions and findings from the SQLite database, but keep an audit entry
        in data_wipe_log so there is a record of when and why the wipe happened.
        Intended to be called from maintenance/CLI tooling (e.g. --reset-data).

        Rows in ``data_wipe_log`` are **append-only** (never deleted here). Future
        integrity/audit tables (see PLAN_BUILD_IDENTITY_RELEASE_INTEGRITY) must also
        be preserved by this method unless a separate explicit maintenance flag exists.
        """
        session = self._session_factory()
        try:
            # Delete findings and failures for all sessions
            session.query(DatabaseFinding).delete(synchronize_session=False)
            session.query(FilesystemFinding).delete(synchronize_session=False)
            session.query(ApplicationFinding).delete(synchronize_session=False)
            session.query(AggregatedIdentificationRisk).delete(
                synchronize_session=False
            )
            session.query(DataSourceInventory).delete(synchronize_session=False)
            session.query(CryptoControlsAudit).delete(synchronize_session=False)
            session.query(ScanFailure).delete(synchronize_session=False)
            # Delete all scan session rows
            session.query(ScanSession).delete(synchronize_session=False)
            session.query(MaturityAssessmentAnswer).delete(synchronize_session=False)
            session.query(WebAuthnCredential).delete(synchronize_session=False)
            # Clear scan progress/state metadata (checkpoints, identity index)
            # so a wiped session cannot resume from stale rows. notification_send_log
            # is append-only (ADR-0037) and is never deleted here.
            session.query(ScanFileCheckpoint).delete(synchronize_session=False)
            session.query(ScanTableCheckpoint).delete(synchronize_session=False)
            session.query(ScanObjectState).delete(synchronize_session=False)
            session.query(ScanTargetOrigin).delete(synchronize_session=False)
            # Record the wipe event itself
            session.add(DataWipeLog(reason=reason))
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        """Release engine connections. Call when done with the manager (e.g. in tests)."""
        self.engine.dispose()
