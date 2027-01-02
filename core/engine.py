"""
Data Boar core engine — risk discovery and governance orchestration.

AuditEngine: orchestrates targets from config via connector registry; uses LocalDBManager and DataScanner.
Supports sequential or parallel (max_workers) scan; start_audit(), generate_final_reports(session_id).
Exposes db_manager, is_running, try_claim_running/clear_running, get_current_findings_count() for API.
One engine instance per process (API singleton): overlapping scans are rejected, not interleaved.
"""

import hashlib
import logging
import threading
from dataclasses import dataclass
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from pathlib import Path
from typing import Any

from config.scan_defaults import DEFAULT_FILE_SAMPLE_MAX_CHARS


# Target types whose connector walks a mounted tree via FilesystemConnector (#1820).
# SQLConnector targets (any type) get the per-table pool of #1322.
_INTRA_TARGET_POOL_TYPES = frozenset({"filesystem", "nfs"})


def _intra_target_worker_budget(max_workers: int, concurrent_targets: int) -> int:
    """Per-target worker pool size (#1820, #1322) inside the clamped ``max_workers`` budget.

    ``max_workers`` is the value after the licensing clamp in ``start_audit``
    (#551 ``worker_cap`` / ``dbmax_workers`` claim, #856 open-mode clamp); no new
    cap is introduced here. The budget is split across the targets that run at
    the same time, so ``outer * inner <= max_workers`` and a pool of pools never
    exceeds the tier cap. ``max_workers <= 1`` keeps every target serial.
    """
    budget = max(1, int(max_workers))
    outer = max(1, min(budget, int(concurrent_targets)))
    return max(1, budget // outer)


def _compute_config_scope_hash(config: dict[str, Any]) -> str:
    """
    Compute a non-reversible digest of the scan scope (target names, types, file_scan.extensions only).

    **Why PBKDF2, not SHA-256 / BLAKE2:** CodeQL ``py/weak-sensitive-data-hashing`` treats
    configuration-derived strings (including target ``name``) as potentially sensitive and flags
    *fast* digests (MD5/SHA/BLAKE2, etc.) as unsafe “password hashing.” This value is **not** a
    password store—it is audit metadata only—but we use **PBKDF2-HMAC-SHA256** with a fixed salt
    and high iteration count so the query suite is satisfied without changing semantics beyond the
    digest function.

    No secrets or credentials are included in the scope material.
    """
    parts: list[str] = []
    for t in config.get("targets", []):
        name = (t.get("name") or "").strip()
        typ = (t.get("type") or "").strip()
        if name or typ:
            parts.append(f"{name}:{typ}")
    exts = config.get("file_scan", {}).get("extensions", [])
    if exts:
        parts.append("extensions:" + ",".join(sorted(str(e) for e in exts)))
    blob = "\n".join(sorted(parts)).encode("utf-8")
    # Fixed application salt (not secret); iteration count is the work factor for CodeQL / KDF posture.
    salt = b"data-boar|config-scope|v1"
    derived = hashlib.pbkdf2_hmac("sha256", blob, salt, 120_000, dklen=32)
    return derived.hex()


# Import connectors so they register themselves
import connectors.filesystem_connector
from connectors.sql_connector import SQLConnector

try:
    import connectors.mongodb_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.redis_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.rest_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.smb_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.webdav_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.sharepoint_connector
except ImportError:
    pass  # optional connector not installed
import connectors.exchange_online_connector  # noqa: F401 - Graph mail (M365 epic)
import connectors.sharepoint_online_connector  # noqa: F401 - httpx only (2206.1)
import connectors.object_storage_connector  # httpx and defusedxml only (2306.2)

try:
    import connectors.nfs_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.powerbi_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.dataverse_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.datadog_connector
except ImportError:
    pass  # optional connector not installed
try:
    import connectors.hubspot_connector  # noqa: F401
except ImportError:
    pass  # optional connector not installed

from core.connector_registry import connector_for_target
from core.postgres_posture import postgres_posture_allowed
from core.crypto_audit import (
    StrongCryptoSignal,
    summarize_crypto_from_connection_info,
    validate_crypto_enabled,
)
from core.database import LocalDBManager, RowsBeforeResume
from core.sampling import SamplingPolicy
from core.scan_progress import scan_progress_from_config
from core.scanner import DataScanner
from core.session import new_session_id
from core.throttler import BoarThrottler
from utils.logger import configure_audit_log_directory

_CONNECTOR_SAMPLING_POLICY_BASES: tuple[type, ...] = (SQLConnector,)
try:
    from connectors.snowflake_connector import SnowflakeConnector

    _CONNECTOR_SAMPLING_POLICY_BASES = (SQLConnector, SnowflakeConnector)
except ImportError:
    pass  # optional Snowflake connector not installed


def _checkpoint_target_name(target: dict[str, Any]) -> str:
    """Name the SQL and Snowflake connectors store in the table checkpoints."""
    snowflake = str(target.get("driver") or "").strip().lower() == "snowflake"
    return str(target.get("name") or ("Snowflake" if snowflake else "database"))


def _is_sql_connector_class(connector_class: type[Any]) -> bool:
    """True for SQLConnector subclasses (#1322). A plain ``bool``, not a type guard:
    the caller keeps the registry's constructor type for the kwargs of each branch."""
    return isinstance(connector_class, type) and issubclass(
        connector_class, SQLConnector
    )


def _target_has_checkpoints(target: dict[str, Any]) -> bool:
    """True when the target's connector keeps per-file/per-table checkpoints and
    replaces its own findings on resume: filesystem/NFS trees and SQL/Snowflake
    tables (#2685)."""
    if target.get("type") in _INTRA_TARGET_POOL_TYPES:
        return True
    resolved = connector_for_target(target)
    if not resolved:
        return False
    # SQLConnector and SnowflakeConnector checkpoint tables; they happen to be the
    # same classes that take a SamplingPolicy (see _CONNECTOR_SAMPLING_POLICY_BASES).
    return issubclass(resolved[0], _CONNECTOR_SAMPLING_POLICY_BASES)


@dataclass
class _ResumedTarget:
    """A target name a resume reads again, and the rows it had before."""

    rows: RowsBeforeResume
    to_run: int
    started: bool = False


class AuditEngine:
    def __init__(
        self,
        config: dict[str, Any],
        db_path: str | None = None,
        config_path: str | None = None,
    ):
        self.config = config
        self._configure_audit_log_directory(config_path=config_path)
        self._sampling_policy = SamplingPolicy.from_config(config)
        self.db_path = db_path or config.get("sqlite_path", "audit_results.db")
        self.db_manager = LocalDBManager(self.db_path)
        sens = config.get("sensitivity_detection") or {}
        detection = dict(config.get("detection") or {})
        # ML/DL MEDIUM band threshold lives under sensitivity_detection; detector reads flat keys.
        if "medium_confidence_threshold" in sens:
            detection["medium_confidence_threshold"] = sens[
                "medium_confidence_threshold"
            ]
        if "column_name_normalize_for_ml" in sens:
            detection["column_name_normalize_for_ml"] = sens[
                "column_name_normalize_for_ml"
            ]
        for _fuzzy_key in (
            "fuzzy_column_match",
            "fuzzy_column_match_min_confidence",
            "fuzzy_column_match_max_confidence",
            "fuzzy_column_match_min_ratio",
        ):
            if _fuzzy_key in sens:
                detection[_fuzzy_key] = sens[_fuzzy_key]
        self.scanner = DataScanner(
            regex_overrides_path=config.get("regex_overrides_files")
            or config.get("regex_overrides_file")
            or None,
            ml_patterns_path=config.get("ml_patterns_files")
            or config.get("ml_patterns_file")
            or None,
            ml_terms_inline=sens.get("ml_terms") or None,
            dl_patterns_path=config.get("dl_patterns_file") or None,
            dl_terms_inline=sens.get("dl_terms") or None,
            detection_config=detection,
            file_encoding=config.get("pattern_files_encoding", "utf-8"),
            licensing_config=config,
        )
        # #1412 — expose detection_prefilter status (name/backend/tier/reason) to scan_manifest.
        runtime = config.setdefault("_runtime", {})
        if isinstance(runtime, dict):
            runtime["prefilter"] = dict(
                getattr(self.scanner, "prefilter_status", {}) or {}
            )
        self._is_running = False
        self._run_gate = threading.Lock()
        self._last_report_path: str | None = None
        scan_raw = config.get("scan")
        scan_cfg: dict[str, Any] = scan_raw if isinstance(scan_raw, dict) else {}
        self._requested_workers = int(scan_cfg.get("max_workers", 1))
        # Effective value: ``prepare_run`` works it out again for each run.
        self._max_workers = self._requested_workers
        self._adaptive_rate_limit = bool(scan_cfg.get("adaptive_rate_limit", False))
        try:
            self._target_latency_ms = float(scan_cfg.get("target_latency_ms", 200.0))
        except (TypeError, ValueError):
            self._target_latency_ms = 200.0
        self._target_latency_ms = max(1.0, self._target_latency_ms)
        fs_raw = config.get("file_scan")
        fs_cfg: dict[str, Any] = fs_raw if isinstance(fs_raw, dict) else {}
        self._extensions = fs_cfg.get("extensions", [])
        # Internal: best-effort strong-crypto signals collected per-target during this run.
        # Phase 1: populated for database-style targets only; not yet persisted or exposed.
        self._crypto_signals: list[tuple[str, set[StrongCryptoSignal]]] = []
        # Declarative sampling / SRE posture for API ``audit_log`` (refreshed after each scan).
        self._scan_audit_log: dict[str, Any] | None = None
        # Targets being read again by a resume, by name (#2719).
        self._resumed: dict[str, _ResumedTarget] = {}
        self._resume_lock = threading.Lock()
        self._scan_progress = scan_progress_from_config(config)
        self._target_seq = 0
        self._target_seq_lock = threading.Lock()
        # #1820: per-target filesystem pool size; set per run in _run_audit_targets.
        self._intra_target_workers = 1

    def _next_target_index(self) -> int:
        with self._target_seq_lock:
            self._target_seq += 1
            return self._target_seq

    def _configure_audit_log_directory(self, *, config_path: str | None) -> None:
        """
        Align logger write destination with ``api.audit_logs.directory`` when configured.

        Relative directories are resolved against the config file parent when available.
        """
        api_raw = self.config.get("api")
        api_cfg: dict[str, Any] = api_raw if isinstance(api_raw, dict) else {}
        audit_raw = api_cfg.get("audit_logs")
        audit_cfg: dict[str, Any] = audit_raw if isinstance(audit_raw, dict) else {}
        directory = str(audit_cfg.get("directory") or "").strip()
        if not directory:
            configure_audit_log_directory(None)
            return
        resolved = Path(directory)
        if not resolved.is_absolute() and config_path:
            resolved = (Path(config_path).resolve().parent / resolved).resolve()
        else:
            resolved = resolved.resolve()
        configure_audit_log_directory(resolved)

    @property
    def is_running(self) -> bool:
        return self._is_running

    def try_claim_running(self) -> bool:
        """Atomically claim the process-wide run slot (#415).

        Returns True if this caller now owns the slot (``is_running`` becomes True).
        Returns False if a scan is already in progress — callers must not start
        another run. Pair with ``clear_running`` in ``finally``.

        The API claims at request time (before scheduling a background task) so
        overlapping ``POST /scan`` / ``POST /scan_database`` cannot both pass a
        stale ``is_running`` check. Holding the slot until the run finishes also
        serializes run-local overlays on the shared ``engine.config`` dict.
        """
        with self._run_gate:
            if self._is_running:
                return False
            self._is_running = True
            return True

    def clear_running(self) -> None:
        """Release the process-wide run slot claimed by ``try_claim_running``."""
        with self._run_gate:
            self._is_running = False

    def get_current_findings_count(self) -> int:
        return self.db_manager.get_current_findings_count()

    @property
    def crypto_signals(self) -> list[tuple[str, set[StrongCryptoSignal]]]:
        """
        Read-only view of best-effort strong-crypto signals collected for this run.

        Each entry is (target_name, {StrongCryptoSignal, ...}). Currently populated
        only for database-style targets and not persisted or exposed via API/CLI.
        """

        return list(self._crypto_signals)

    def get_scan_audit_log(self) -> dict[str, Any]:
        """
        JSON-serializable security/sampling posture for the current config.

        After at least one ``_run_audit_targets`` completion, reflects the same snapshot
        captured at end-of-run; before that, returns a fresh build from ``self.config``.
        """
        from core.scan_audit_log import build_scan_audit_log

        if self._scan_audit_log is not None:
            return dict(self._scan_audit_log)
        return build_scan_audit_log(self.config)

    def prepare_run(self) -> None:
        """
        Checks and caps every scan needs before it runs, whatever starts it.

        Creates the output directories, applies the licensing gate and clamps
        ``_max_workers`` (#551, #856). CLI (``start_audit``) and API call this same
        method. Raises ``OSError`` or ``LicenseBlockedError``.
        """
        from core.output_paths import OutputPathError, ensure_config_output_directories

        try:
            ensure_config_output_directories(self.config, sqlite_path=self.db_path)
        except OutputPathError as e:
            raise OSError(str(e)) from e

        from core.licensing import LicenseBlockedError, get_license_guard

        guard = get_license_guard(self.config)
        guard.reevaluate()
        if not guard.allows_scan():
            c = guard.context
            raise LicenseBlockedError(
                c.state,
                f"Licensing blocks scan: state={c.state} detail={c.detail}",
            )

        # #551: licensing worker cap — effective = min(scan.max_workers, tier cap).
        # Enforced mode only (open mode returns None = no cap). Fail-soft: a cap
        # resolution error must never abort a scan the license gate already
        # allowed — warn and run uncapped instead.

        try:
            cap = guard.worker_cap()
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).warning(
                "Licensing worker cap resolution failed (fail-soft, no cap): %s", e
            )
            cap = None
        self._max_workers = self._requested_workers
        if cap is not None and self._max_workers > cap:
            from core.licensing.audit import audit_enforcement_event

            c = guard.context
            audit_enforcement_event(
                "workers_clamped",
                mode=c.mode,
                state=c.state,
                allowed=False,
                detail=f"requested={self._max_workers} cap={cap}",
                level=logging.WARNING,
            )
            self._max_workers = cap

        # #856: open-mode worker clamp (behaviour-critical — part of the
        # integrity manifest; removing this block tints the build -alpha).
        # Open mode runs at most OPEN_MODE_WORKER_CAP parallel workers; paid
        # tiers raise the ceiling via licensing (#551 above).
        if guard.context.mode != "enforced":
            from core.integrity_anchor import OPEN_MODE_WORKER_CAP
            from core.licensing.audit import audit_enforcement_event

            if self._max_workers > OPEN_MODE_WORKER_CAP:
                audit_enforcement_event(
                    "workers_clamped",
                    mode=guard.context.mode,
                    state=guard.context.state,
                    allowed=False,
                    detail=(
                        f"requested={self._max_workers} "
                        f"cap={OPEN_MODE_WORKER_CAP} (open-mode clamp #856)"
                    ),
                    level=logging.WARNING,
                )
                self._max_workers = OPEN_MODE_WORKER_CAP

    def open_session(
        self,
        *,
        tenant_name: str | None = None,
        technician_name: str | None = None,
        jurisdiction_hint: bool = False,
        targets: list[dict[str, Any]] | None = None,
    ) -> str:
        """Create the session row (with its scope hash), make it current, return its id.

        ``targets`` replaces the configured targets for a one-off run.
        """
        scope = self.config if targets is None else {**self.config, "targets": targets}
        session_id = new_session_id()
        self.db_manager.set_current_session_id(session_id)
        self.db_manager.create_session_record(
            session_id,
            tenant_name=tenant_name,
            technician_name=technician_name,
            config_scope_hash=_compute_config_scope_hash(scope),
            jurisdiction_hint=jurisdiction_hint,
        )
        return session_id

    def start_audit(
        self,
        tenant_name: str | None = None,
        technician_name: str | None = None,
        jurisdiction_hint: bool = False,
        resume_session_id: str | None = None,
    ) -> str:
        """
        Run audit for all targets (sequential or parallel). Returns session_id (UUID + timestamp).

        ``resume_session_id`` (#1330): reuse an existing session, skip SQL/Snowflake
        tables already marked completed. In a session that ended (``completed`` or
        ``completed_errors``) only the targets that failed or were not fully read run
        again; without one it is a safe no-op (no target run). The same applies when
        the process was killed during such a resume. Unknown ids raise ``ValueError``.
        """
        if not self.try_claim_running():
            raise RuntimeError("Audit already in progress.")
        # True until _run_audit_targets takes ownership of the slot (its finally).
        slot_owned_here = True
        try:
            self.prepare_run()
            if resume_session_id:
                status = self.db_manager.get_session_status(resume_session_id)
                if status is None:
                    raise ValueError(
                        f"Unknown scan session for --resume: {resume_session_id!r} "
                        "(#1330)."
                    )
                self.db_manager.set_current_session_id(resume_session_id)
                targets = list(self.config.get("targets") or [])
                killed_since = self.db_manager.killed_retry_since(resume_session_id)
                retry = (
                    status in ("completed", "completed_errors")
                    or killed_since is not None
                )
                if retry:
                    unread = (
                        self.db_manager.list_targets_with_pending_sql_tables()
                        | self.db_manager.failed_target_names(resume_session_id)
                        | self.db_manager.targets_with_files_to_read_now(
                            resume_session_id
                        )
                    )
                    targets = [
                        t for t in targets if _checkpoint_target_name(t) in unread
                    ]
                    if killed_since is not None:
                        self.db_manager.settle_killed_retry(
                            map(_checkpoint_target_name, targets), killed_since
                        )
                    elif not targets:
                        return resume_session_id
                self.db_manager.reopen_session_for_resume(
                    resume_session_id, retry=retry
                )
                self._resumed = self._rows_before_resume(targets)
                slot_owned_here = False
                self._run_audit_targets(targets, retry=retry)
                return resume_session_id
            session_id = self.open_session(
                tenant_name=tenant_name,
                technician_name=technician_name,
                jurisdiction_hint=jurisdiction_hint,
            )
            slot_owned_here = False
            self._run_audit_targets()
            return session_id
        finally:
            if slot_owned_here:
                self.clear_running()

    def _record_parallel_worker_failure(
        self,
        *,
        target: dict[str, Any],
        exc: BaseException,
        session_id: str | None,
    ) -> None:
        """Log and persist uncaught worker failures (parallel target runs)."""
        tname = target.get("name", "unknown") if isinstance(target, dict) else "unknown"
        try:
            from utils.logger import get_logger

            get_logger().exception(
                "Parallel target worker failed: session=%s",
                session_id,
            )
        except Exception as log_err:
            _ = str(log_err)
        try:
            from core.validation import clean_error

            self.db_manager.save_failure(
                tname,
                "error",
                f"Uncaught worker error: {clean_error(exc)}",
            )
        except Exception as save_err:
            _ = str(save_err)

    def _run_audit_targets_adaptive(self, targets: list[dict[str, Any]]) -> str:
        """
        Run targets with BoarThrottler feedback (#1320).

        Effective concurrency is ``throttler.current_workers`` (1 .. scan.max_workers),
        already clamped to licensing tier in ``start_audit``.
        """
        final_status = "completed"
        throttler = BoarThrottler(
            target_latency_ms=self._target_latency_ms,
            max_workers=max(1, self._max_workers),
        )
        session_id = self.db_manager.current_session_id

        def _timed_run(target: dict[str, Any]) -> float:
            started = time.perf_counter()
            self._run_target(target)
            return time.perf_counter() - started

        pending = list(targets)
        in_flight: dict[Any, dict[str, Any]] = {}
        pool_cap = max(1, self._max_workers)

        with ThreadPoolExecutor(max_workers=pool_cap) as ex:
            while pending or in_flight:
                limit = max(1, int(throttler.current_workers))
                while pending and len(in_flight) < limit:
                    tgt = pending.pop(0)
                    fut = ex.submit(_timed_run, tgt)
                    in_flight[fut] = tgt

                if not in_flight:
                    break

                done, _ = wait(tuple(in_flight.keys()), return_when=FIRST_COMPLETED)
                for fut in done:
                    tgt = in_flight.pop(fut)
                    try:
                        elapsed = float(fut.result())
                    except Exception as e:
                        self._record_parallel_worker_failure(
                            target=tgt, exc=e, session_id=session_id
                        )
                        final_status = "completed_errors"
                        elapsed = 0.0
                    throttler.record_latency(elapsed)
                    cool = throttler.get_sleep_time()
                    if cool > 0:
                        time.sleep(cool)
        return final_status

    def _rows_before_resume(
        self, targets: list[dict[str, Any]]
    ) -> dict[str, "_ResumedTarget"]:
        """Note, per name, what *targets* left in the session before any of them runs.

        Targets may share a name: their rows cannot be told apart, so they are
        settled together, after the last one ran (#2685).
        """
        groups: dict[str, list[dict[str, Any]]] = {}
        for target in targets:
            groups.setdefault(_checkpoint_target_name(target), []).append(target)
        return {
            name: _ResumedTarget(
                rows=self.db_manager.rows_before_resume(
                    name,
                    with_findings=not any(_target_has_checkpoints(t) for t in group),
                ),
                to_run=len(group),
            )
            for name, group in groups.items()
        }

    def _settle_resumed(self, target: dict[str, Any]) -> None:
        """Count one finished run; after the last of its name, drop what it replaced."""
        name = _checkpoint_target_name(target)
        with self._resume_lock:
            resumed = self._resumed.get(name)
            if resumed is None:
                return
            resumed.to_run -= 1
            if resumed.to_run:
                return
            del self._resumed[name]
        self.db_manager.settle_resumed_target(name, resumed.rows, finished=True)

    def _run_audit_targets(
        self, targets: list[dict[str, Any]] | None = None, *, retry: bool = False
    ) -> None:
        """Run *targets* (default: all configured); caller must open the session before.

        ``retry``: *targets* are the unread ones of a session that had ended. If this
        run is interrupted, those not read again keep their rows, and the next resume
        returns to them only.
        """
        with self._run_gate:
            self._is_running = True
        session_id = self.db_manager.current_session_id
        run_targets: list[dict[str, Any]] = (
            targets if targets is not None else self.config.get("targets", [])
        )
        self._target_seq = 0
        self._intra_target_workers = _intra_target_worker_budget(
            self._max_workers, len(run_targets)
        )
        self._scan_progress.start_run(len(run_targets))
        final_status = "completed"
        from core.licensing import get_license_guard

        guard = get_license_guard(self.config)
        guard.scan_started(session_id)
        try:
            if self._adaptive_rate_limit:
                final_status = self._run_audit_targets_adaptive(run_targets)
            elif self._max_workers <= 1:
                for target in run_targets:
                    self._run_target(target)
            else:
                with ThreadPoolExecutor(
                    max_workers=min(self._max_workers, len(run_targets) or 1)
                ) as ex:
                    futures = {ex.submit(self._run_target, t): t for t in run_targets}
                    for fut in as_completed(futures):
                        try:
                            fut.result()
                        except Exception as e:
                            tgt = futures.get(fut) or {}
                            self._record_parallel_worker_failure(
                                target=tgt if isinstance(tgt, dict) else {},
                                exc=e,
                                session_id=session_id,
                            )
                            final_status = "completed_errors"
            # Connectors record their own failures and return normally.
            if session_id and self.db_manager.failed_target_names(session_id):
                final_status = "completed_errors"
        except KeyboardInterrupt:
            # Ctrl+C / SIGTERM→KeyboardInterrupt: terminal "interrupted", not orphan running (#1251).
            final_status = "interrupted"
            raise
        finally:
            guard.scan_finished()
            self.clear_running()
            from core.scan_audit_log import build_scan_audit_log

            self._scan_audit_log = build_scan_audit_log(self.config)
            try:
                if self._keep_unsettled(retry=retry):
                    final_status = "completed_errors"
            finally:
                if session_id:
                    self.db_manager.finish_session(session_id, final_status)

    def _keep_unsettled(self, *, retry: bool) -> bool:
        """Keep what the targets not read to the end had before (#2719).

        True when a retry left some of them: the session still has unread targets.
        """
        unsettled, self._resumed = self._resumed, {}
        for name, resumed in unsettled.items():
            if not resumed.started:
                continue
            self.db_manager.settle_resumed_target(name, resumed.rows, finished=False)
            if retry:
                self.db_manager.save_failure(
                    name, "error", "Resume stopped while this target was being read."
                )
        return retry and bool(unsettled)

    def _run_target(self, target: dict[str, Any]) -> None:
        """Run one target: resolve connector, instantiate, run()."""

        target_index = self._next_target_index()
        target_name_for_progress = str(target.get("name") or "unknown")
        self._scan_progress.begin_target(target_index, target_name_for_progress)
        try:
            # #2553: here, not at the end, so every scan path records it, also when
            # the scan is interrupted. The database keeps one record per session.
            detector = getattr(self.scanner, "detector", None)
            dl_reason = getattr(detector, "dl_not_run_reason", None)
            if dl_reason:
                self.db_manager.record_dl_not_run(dl_reason)
        except Exception as e:
            # Metadata for the report; an error must not block the scan.
            logging.getLogger(__name__).warning(
                "Failed to record that the DL step did not run: %s", type(e).__name__
            )
        try:
            resumed = self._resumed.get(_checkpoint_target_name(target))
            if resumed is not None:
                resumed.started = True
            self._run_target_inner(target)
            self._settle_resumed(target)
        finally:
            self._scan_progress.end_target(target_name_for_progress)

    def _run_target_inner(self, target: dict[str, Any]) -> None:
        from core.connector_registry import require_connector_allowed
        from core.licensing.errors import FeatureTierBlockedError

        # Connector tier gate (#843): fail-loud + scan_failures row in enforced
        # mode; free in Tier.OPEN and for open-core connectors.
        try:
            require_connector_allowed(self.config, target)
        except FeatureTierBlockedError as exc:
            tname = target.get("name", "unknown")
            self.db_manager.save_failure(tname, "tier_blocked", exc.reason)
            return

        resolved = connector_for_target(target)
        if not resolved:
            from core.extras_runtime import unresolved_connector_failure

            tname = target.get("name", "unknown")
            reason, detail = unresolved_connector_failure(target)
            self.db_manager.save_failure(tname, reason, detail)
            return
        connector_class, _ = resolved
        t = target.get("type")

        # Record connector origin for this target (T8.2, #2272)
        # After tier gate passes and connector type is resolved, before instantiation.
        try:
            from core.connector_origin import origin_for_type

            origin = origin_for_type(t)
            if origin is not None:
                tname = target.get("name", "")
                if tname:
                    self.db_manager.record_target_origin(tname, origin.connector_type)
        except Exception as e:
            # Origin recording is metadata; a failure must not block the scan.
            import logging

            logger = logging.getLogger(__name__)
            logger.warning(
                "Failed to record target origin: target=%s error=%s",
                target.get("name", "unknown"),
                type(e).__name__,
            )

        fs_config = self.config.get("file_scan", {})
        # Inject file_scan into target so connectors (filesystem, shares) see scan_compressed, etc.
        # _validate_crypto: opt-in Phase 2 strong-crypto probe inside connectors.
        target_with_fs = {
            **target,
            "file_scan": fs_config,
            "_scan_progress": self._scan_progress,
            "_validate_crypto": validate_crypto_enabled(self.config),
            "_postgres_posture": postgres_posture_allowed(self.config),
            "_vector_probe": dict(self.config.get("vector_probe") or {}),
        }
        if t in _INTRA_TARGET_POOL_TYPES:
            # #1820: local/NFS-mounted trees get a pool inside the tier budget.
            target_with_fs["_intra_target_workers"] = self._intra_target_workers
        elif _is_sql_connector_class(connector_class):
            # #1322: per-table pool inside the same budget. Adaptive throttling
            # (#1320) measures per-target latency, so it keeps tables serial.
            target_with_fs["_intra_target_workers"] = (
                1 if self._adaptive_rate_limit else self._intra_target_workers
            )
        scan_sqlite_as_db = fs_config.get("scan_sqlite_as_db", True)
        sample_limit = fs_config.get("sample_limit", 5)
        file_sample_max_chars = int(
            fs_config.get("file_sample_max_chars", DEFAULT_FILE_SAMPLE_MAX_CHARS)
        )
        file_passwords = fs_config.get("file_passwords") or {}
        ext = fs_config.get("extensions")
        from core.validation import clean_error

        try:
            if t == "filesystem":
                if ext is not None:
                    connector = connector_class(
                        target_with_fs,
                        self.scanner,
                        self.db_manager,
                        extensions=ext,
                        scan_sqlite_as_db=scan_sqlite_as_db,
                        sample_limit=sample_limit,
                        file_sample_max_chars=file_sample_max_chars,
                        file_passwords=file_passwords,
                    )
                else:
                    connector = connector_class(
                        target_with_fs,
                        self.scanner,
                        self.db_manager,
                        scan_sqlite_as_db=scan_sqlite_as_db,
                        sample_limit=sample_limit,
                        file_sample_max_chars=file_sample_max_chars,
                        file_passwords=file_passwords,
                    )
            elif t in (
                "sharepoint",
                "sharepoint_online",
                "exchange_online",
                "webdav",
                "smb",
                "cifs",
                "nfs",
                "object_storage",
            ):
                connector = connector_class(
                    target_with_fs,
                    self.scanner,
                    self.db_manager,
                    extensions=ext,
                    scan_sqlite_as_db=scan_sqlite_as_db,
                    sample_limit=sample_limit,
                    file_sample_max_chars=file_sample_max_chars,
                    file_passwords=file_passwords,
                )
            elif t in ("powerbi", "dataverse", "powerapps", "hubspot"):
                connector = connector_class(
                    target_with_fs,
                    self.scanner,
                    self.db_manager,
                    sample_limit=sample_limit,
                    detection_config=self.config.get("detection"),
                )
            else:
                # Database targets (postgresql, mysql, sqlite, mssql, oracle, mongodb, etc.): pass
                # sample_limit from file_scan (row/doc caps) and detection config for optional probes.
                extra_kw: dict[str, Any] = {}
                if issubclass(connector_class, _CONNECTOR_SAMPLING_POLICY_BASES):
                    extra_kw["sampling_policy"] = self._sampling_policy
                connector = connector_class(
                    target_with_fs,
                    self.scanner,
                    self.db_manager,
                    sample_limit=sample_limit,
                    detection_config=self.config.get("detection"),
                    **extra_kw,
                )
                # Opt-in only (scan.validate_crypto): coarse crypto/transport hints.
                if validate_crypto_enabled(self.config):
                    name = (target.get("name") or "").strip() or "database"
                    driver = (target.get("driver") or "").strip()
                    dsn = (target.get("dsn") or "").strip()
                    sslmode = (target.get("sslmode") or "").strip()
                    conn_info = {
                        "type": "database",
                        "name": name,
                        "driver": driver,
                        "dsn": dsn,
                        "sslmode": sslmode,
                    }
                    signals = summarize_crypto_from_connection_info(conn_info)
                    if signals:
                        self._crypto_signals.append((name, signals))
            connector.run()
        except Exception as e:
            self.db_manager.save_failure(
                target.get("name", "unknown"), "error", clean_error(e)
            )

    def generate_final_reports(
        self,
        session_id: str | None = None,
        *,
        config: dict[str, Any] | None = None,
    ) -> str | None:
        """
        Build Excel (+ optional ODS) and heatmap from SQLite for session_id (or current).
        Return primary report file path (xlsx when present) or None.
        If learned_patterns.enabled, also writes learned_patterns.yaml from findings.
        """
        from report.generator import generate_report

        sid = session_id or self.db_manager.current_session_id
        if not sid:
            return None
        cfg = config if config is not None else self.config
        out_dir = cfg.get("report", {}).get("output_dir", ".")
        path = generate_report(
            self.db_manager,
            sid,
            output_dir=out_dir,
            config=cfg,
        )
        if path:
            self._last_report_path = path
        # Optional: write learned patterns for merging into ml_patterns_file (2.2)
        from core.learned_patterns import write_learned_patterns

        learned_path = write_learned_patterns(self.db_manager, sid, self.config)
        if learned_path:
            from utils.logger import get_logger

            get_logger().info(
                "Learned patterns written to %s (merge into ml_patterns_file for next run)",
                learned_path,
            )
        from core.findings_sink import maybe_push_findings_sink

        maybe_push_findings_sink(self.config, self.db_manager, sid)
        return path

    def get_last_report_path(self) -> str | None:
        return self._last_report_path
