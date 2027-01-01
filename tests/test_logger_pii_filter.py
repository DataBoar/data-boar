"""#1722: logging Filter on get_logger + anti-str(e) log-call gate."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import logging
import time

import pytest

from tests.str_e_callsite_gate import (
    SCAN_DIRS,
    classify_str_e_in_source,
    scan_tree,
)
from utils.logger import (
    SANITIZE_LOG_FILTER_NAME,
    configure_audit_log_directory,
    get_logger,
)

REPO = Path(__file__).resolve().parents[1]

# Justified remaining log-call sites: Filter redacts; ADR-0036 decision 4.
LOG_STR_E_ALLOWLIST: dict[tuple[str, str], str] = {
    ("core/detector.py", "_predict_ml_confidence"): (
        "ML fallback warning; SanitizeLogFilter redacts exception text"
    ),
}

# Snapshot of the #1722 survey (connectors/core/app/api). Counts, not line numbers.
# persist = save_failure (sanitized in LocalDBManager); logger = log call;
# inert = raise/print/UI/dict/control-flow — not a log or SQLite details sink.
EXPECTED_STR_E_COUNTS: Counter[tuple[str, str, str]] = Counter(
    {
        ("api/routes.py", "scan_database", "inert"): 1,
        ("app/dashboard.py", "main", "inert"): 1,
        ("connectors/dataverse_connector.py", "run", "persist"): 2,
        ("connectors/hubspot_connector.py", "run", "persist"): 1,
        ("connectors/mongodb_connector.py", "run", "persist"): 2,
        ("connectors/mongodb_connector.py", "_save_inventory_snapshot", "inert"): 1,
        ("connectors/powerbi_connector.py", "run", "persist"): 2,
        ("connectors/redis_connector.py", "run", "persist"): 2,
        ("connectors/redis_connector.py", "_save_inventory_snapshot", "inert"): 1,
        ("connectors/rest_connector.py", "run", "persist"): 1,
        ("connectors/sharepoint_connector.py", "run", "persist"): 1,
        # +1 (#1447): walk onerror records permission_denied via save_failure,
        # which runs sanitize_log_text before logging and storing (core/database.py).
        ("connectors/smb_connector.py", "_run_registered_session", "persist"): 3,
        ("connectors/snowflake_connector.py", "run", "persist"): 2,
        ("connectors/sql_connector.py", "run", "persist"): 2,
        # -1: a listing failure stores the exception type and HTTP status, never str(e)
        # (webdavclient3 puts the response body in the message).
        ("connectors/webdav_connector.py", "run", "persist"): 1,
        ("core/archives.py", "normalize_compressed_extensions", "inert"): 1,
        ("core/archives.py", "_norm_content_extensions", "inert"): 1,
        ("core/archives.py", "classify_7z_member_read_failure", "inert"): 1,
        ("core/detector.py", "_predict_ml_confidence", "logger"): 1,
        ("core/engine.py", "_compute_config_scope_hash", "inert"): 1,
        # The text of _ConnectError is always one of two fixed reasons.
        ("core/itsm_outbound.py", "_call_with_retry", "inert"): 1,
        # Moved from start_audit: CLI and API share prepare_run (#2685). Still a re-raise.
        ("core/engine.py", "prepare_run", "inert"): 1,
        ("core/findings_sink.py", "push_session_to_sink", "inert"): 1,
        ("core/findings_sink.py", "maybe_push_findings_sink", "persist"): 1,
        (
            "core/sdk/boar_fast_filter_dogfood.py",
            "filter_batch_with_mutual_attestation",
            "inert",
        ): 2,
        # NodeError text is a fixed safe category (never a URL, token or path); it goes to the
        # workbook Summary sheet and the CLI summary line, not to a logger or SQLite.
        ("core/report_hub.py", "fetch_snapshot", "inert"): 1,
    }
)

DSN_WITH_PASSWORD = "postgresql://user:hunter2secret@db.example.com:5432/app"


@pytest.fixture
def audit_log_dir(tmp_path: Path):
    configure_audit_log_directory(tmp_path)
    yield tmp_path
    configure_audit_log_directory(None)


def test_get_logger_warning_redacts_dsn_password(audit_log_dir: Path, caplog) -> None:
    logger = get_logger()
    assert any(
        getattr(f, "name", None) == SANITIZE_LOG_FILTER_NAME for f in logger.filters
    )
    with caplog.at_level(logging.WARNING, logger="LGPDAudit"):
        # Intentional DSN-shaped arg: Filter must redact before emit (AC #1722).
        logger.warning("%s", DSN_WITH_PASSWORD)  # lgtm[py/clear-text-logging-sensitive-data]  # fmt: skip
    assert "hunter2secret" not in caplog.text
    assert "***REDACTED***" in caplog.text
    log_files = list(audit_log_dir.glob("audit_*.log"))
    assert log_files
    body = log_files[0].read_text(encoding="utf-8")
    assert "hunter2secret" not in body
    assert "***REDACTED***" in body


def test_get_logger_warning_redacts_exception_arg(audit_log_dir: Path, caplog) -> None:
    """Exception objects in args must not bypass the Filter (#1722 HIGH)."""
    logger = get_logger()
    with caplog.at_level(logging.WARNING, logger="LGPDAudit"):
        logger.warning("%s", RuntimeError(DSN_WITH_PASSWORD))  # lgtm[py/clear-text-logging-sensitive-data]  # fmt: skip
    assert "hunter2secret" not in caplog.text
    assert "***REDACTED***" in caplog.text
    body = next(audit_log_dir.glob("audit_*.log")).read_text(encoding="utf-8")
    assert "hunter2secret" not in body


def test_get_logger_exception_redacts_exc_info(audit_log_dir: Path, caplog) -> None:
    """logger.exception traceback (engine worker path) must be redacted."""
    logger = get_logger()
    with caplog.at_level(logging.ERROR, logger="LGPDAudit"):
        try:
            raise ConnectionError(DSN_WITH_PASSWORD)
        except ConnectionError:
            logger.exception("Parallel target worker failed")  # lgtm[py/clear-text-logging-sensitive-data]  # fmt: skip
    assert "hunter2secret" not in caplog.text
    assert "***REDACTED***" in caplog.text
    body = next(audit_log_dir.glob("audit_*.log")).read_text(encoding="utf-8")
    assert "hunter2secret" not in body
    assert "***REDACTED***" in body


def test_get_logger_warning_redacts_bytes_arg(audit_log_dir: Path, caplog) -> None:
    logger = get_logger()
    with caplog.at_level(logging.WARNING, logger="LGPDAudit"):
        logger.warning("%s", DSN_WITH_PASSWORD.encode("utf-8"))  # lgtm[py/clear-text-logging-sensitive-data]  # fmt: skip
    assert "hunter2secret" not in caplog.text
    assert "***REDACTED***" in caplog.text


def test_get_logger_warning_redacts_object_str(audit_log_dir: Path, caplog) -> None:
    class _Carrier:
        def __str__(self) -> str:
            return DSN_WITH_PASSWORD

    logger = get_logger()
    with caplog.at_level(logging.WARNING, logger="LGPDAudit"):
        logger.warning("%s", _Carrier())  # lgtm[py/clear-text-logging-sensitive-data]  # fmt: skip
    assert "hunter2secret" not in caplog.text
    assert "***REDACTED***" in caplog.text


def test_sanitize_filter_overhead_measured(audit_log_dir: Path) -> None:
    """Measured cost (not a guess). Generous CI bound; ADR records the lab number."""
    logger = get_logger()
    n = 400
    t0 = time.perf_counter()
    for _ in range(n):
        logger.warning("dsn=%s", DSN_WITH_PASSWORD)  # lgtm[py/clear-text-logging-sensitive-data]  # fmt: skip
    elapsed_s = time.perf_counter() - t0
    per_call_us = (elapsed_s / n) * 1_000_000
    # Lab (Linux primary, 2026-09-12): ~80–200 µs/call including FileHandler I/O.
    # Fail only if the Filter+I/O path becomes pathologically slow (seconds).
    assert per_call_us < 50_000, (
        f"sanitize filter path too slow: {per_call_us:.1f} µs/call"
    )
    assert elapsed_s > 0


def test_str_e_survey_matches_snapshot() -> None:
    sites = scan_tree(REPO, SCAN_DIRS)
    got = Counter((s.path, s.func, s.kind) for s in sites)
    assert got == EXPECTED_STR_E_COUNTS, (
        "str(e) survey drifted — update EXPECTED_STR_E_COUNTS with justification. "
        f"only_in_got={got - EXPECTED_STR_E_COUNTS} "
        f"only_in_expected={EXPECTED_STR_E_COUNTS - got}"
    )
    kind_totals = Counter(s.kind for s in sites)
    assert kind_totals["logger"] == 1
    assert kind_totals["persist"] == 20  # -1 WebDAV listing keeps type and status only
    assert (
        kind_totals["inert"] == 14
    )  # +1 the fixed connection reasons of the ITSM retry loop


def test_logger_str_e_sites_are_allowlisted() -> None:
    sites = scan_tree(REPO, SCAN_DIRS)
    logger_keys = {(s.path, s.func) for s in sites if s.kind == "logger"}
    extra = logger_keys - set(LOG_STR_E_ALLOWLIST)
    missing = set(LOG_STR_E_ALLOWLIST) - logger_keys
    assert not extra, f"new logger str(e) without allowlist justification: {extra}"
    assert not missing, f"allowlist stale (site gone): {missing}"


def test_gate_detects_logger_str_e_and_ignores_save_failure() -> None:
    """Self-test of the gate (precedent: tests/test_commit_no_tool_coauthorship.py)."""
    log_src = "def boom(e):\n    get_logger().warning('%s', str(e))\n"
    persist_src = "def boom(e):\n    db.save_failure('t', 'error', str(e))\n"
    log_sites = classify_str_e_in_source(log_src, rel_path="fake/mod.py")
    persist_sites = classify_str_e_in_source(persist_src, rel_path="fake/mod.py")
    assert [s.kind for s in log_sites] == ["logger"]
    assert [s.kind for s in persist_sites] == ["persist"]
    assert ("fake/mod.py", "boom") not in LOG_STR_E_ALLOWLIST
