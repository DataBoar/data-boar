"""Dev TDD specification of T8.2 (docs/desenho/T8.2.md, "Especificação para o TDD
do dev", backend part): DT8.2-1 to DT8.2-9 and DT8.2-12 to DT8.2-15.

Written after the implementation (review B2 of PR #2453); the PR declares the
order. Synthetic data only; no network; ``created_at`` is never asserted.
"""

from __future__ import annotations

import importlib
import logging
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError

from core.connector_origin import (
    _ORIGINS,
    ORIGIN_FIELDS,
    ConnectorOrigin,
    origin_for_type,
    with_origin,
)
from core.database import LocalDBManager, ScanTargetOrigin
from core.engine import AuditEngine

CPF_TEXT = "Ficha sintetica: CPF 987.654.321-00\n"

# Columns of /findings before T8.2 (design T8.2, F6). Fixed here on purpose.
PREVIOUS_FIELDS = [
    "id",
    "session_id",
    "source_type",
    "target_name",
    "path",
    "file_name",
    "data_type",
    "schema_name",
    "table_name",
    "column_name",
    "sensitivity_level",
    "pattern_detected",
    "norm_tag",
    "ml_confidence",
    "source_mtime_ns",
    "source_size",
    "content_fingerprint",
    "created_at",
]


def _db(tmp_path: Path, sid: str = "sess-origin-1") -> LocalDBManager:
    mgr = LocalDBManager(str(tmp_path / "audit.db"))
    mgr.create_session_record(sid)
    mgr.set_current_session_id(sid)
    return mgr


def test_DT8_2_1_every_registered_connector_has_an_origin() -> None:
    """The lock: a connector registered without an origin label breaks this test."""
    importlib.import_module("core.engine")  # registers every connector type
    from core.connector_registry import _REGISTRY

    registered = {str(kind).strip().lower() for kind in _REGISTRY}
    assert registered, "no connector registered after importing core.engine"
    missing = sorted((registered | {"database"}) - set(_ORIGINS))
    assert missing == [], f"connector types without an origin label: {missing}"


def test_DT8_2_2_origin_for_known_types_is_normalised() -> None:
    expected = ConnectorOrigin("sharepoint_online", "cloud", "Microsoft 365")
    assert origin_for_type("sharepoint_online") == expected
    assert origin_for_type(" SharePoint_Online ") == expected
    storage = origin_for_type("object_storage")
    assert storage is not None
    assert storage.connector_family is None
    assert storage.connector_label == "Object storage"


@pytest.mark.parametrize("value", ["foo", "", None, 123])
def test_DT8_2_3_unknown_or_invalid_type_has_no_origin(value: object) -> None:
    assert origin_for_type(value) is None


def test_DT8_2_3_families_are_cloud_or_none() -> None:
    assert {family for family, _label in _ORIGINS.values()} <= {"cloud", None}


def test_DT8_2_4_record_and_read_back_one_row_per_pair(tmp_path: Path) -> None:
    mgr = _db(tmp_path)
    try:
        mgr.record_target_origin("m365", "sharepoint_online")
        mgr.record_target_origin("m365", "sharepoint_online")
        origins = mgr.get_target_origins("sess-origin-1")
    finally:
        mgr.dispose()
    assert origins == {"m365": origin_for_type("sharepoint_online")}
    with closing(sqlite3.connect(tmp_path / "audit.db")) as conn:
        (count,) = conn.execute("SELECT COUNT(*) FROM scan_target_origins").fetchone()
    assert count == 1


def test_DT8_2_5_same_name_two_types_has_no_origin(tmp_path: Path) -> None:
    mgr = _db(tmp_path)
    try:
        mgr.record_target_origin("shared-name", "sharepoint_online")
        mgr.record_target_origin("shared-name", "filesystem")
        origins = mgr.get_target_origins("sess-origin-1")
    finally:
        mgr.dispose()
    assert origins == {"shared-name": None}


def test_DT8_2_6_no_current_session_records_nothing(tmp_path: Path) -> None:
    mgr = LocalDBManager(str(tmp_path / "audit.db"))
    try:
        mgr.record_target_origin("m365", "sharepoint_online")
    finally:
        mgr.dispose()
    with closing(sqlite3.connect(tmp_path / "audit.db")) as conn:
        (count,) = conn.execute("SELECT COUNT(*) FROM scan_target_origins").fetchone()
    assert count == 0


def test_DT8_2_7_old_database_gets_the_table_and_keeps_findings(
    tmp_path: Path,
) -> None:
    """Premise F5: opening a file created before T8.2 adds the table only."""
    db_file = tmp_path / "audit.db"
    old = LocalDBManager(str(db_file))
    try:
        old.create_session_record("old-sess")
        old.set_current_session_id("old-sess")
        old.save_finding(
            "filesystem",
            target_name="fs-antigo",
            path="/dados",
            file_name="ficha.txt",
            data_type="txt",
            sensitivity_level="HIGH",
            pattern_detected="CPF",
            norm_tag="LGPD Art. 5",
        )
        old.finish_session("old-sess")
    finally:
        old.dispose()
    with closing(sqlite3.connect(db_file)) as conn:
        conn.execute("DROP TABLE scan_target_origins")

    reopened = LocalDBManager(str(db_file))
    try:
        _db_rows, fs_rows, _app_rows, _fail_rows = reopened.get_findings("old-sess")
        origins = reopened.get_target_origins("old-sess")
    finally:
        reopened.dispose()
    with closing(sqlite3.connect(db_file)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "scan_target_origins" in tables
    assert [r["file_name"] for r in fs_rows] == ["ficha.txt"]
    assert origins == {}


def test_DT8_2_8_with_origin_appends_three_fields_without_side_effects() -> None:
    rows = [
        {"target_name": "m365", "b": 1, "a": 2},
        {"target_name": "unknown", "z": 0},
    ]
    snapshot = [dict(r) for r in rows]
    out = with_origin(rows, {"m365": origin_for_type("sharepoint_online")})
    assert rows == snapshot  # input untouched
    assert list(out[0]) == ["target_name", "b", "a", *ORIGIN_FIELDS]
    assert [out[0][k] for k in ("target_name", "b", "a")] == ["m365", 1, 2]
    assert [out[0][k] for k in ORIGIN_FIELDS] == [
        "sharepoint_online",
        "cloud",
        "Microsoft 365",
    ]
    assert [out[1][k] for k in ORIGIN_FIELDS] == [None, None, None]


def test_DT8_2_9_unified_fields_keep_the_old_order_and_end_with_origin() -> None:
    from api.routes import _FINDINGS_UNIFIED_FIELDS

    assert list(_FINDINGS_UNIFIED_FIELDS[:-3]) == PREVIOUS_FIELDS
    assert tuple(_FINDINGS_UNIFIED_FIELDS[-3:]) == ORIGIN_FIELDS


def _engine(tmp_path: Path, tier: str | None = None) -> AuditEngine:
    cfg: dict[str, object] = {
        "sqlite_path": str(tmp_path / "audit.db"),
        "targets": [],
    }
    if tier is not None:
        cfg["licensing"] = {"mode": "open", "effective_tier": tier}
    engine = AuditEngine(cfg, db_path=str(tmp_path / "audit.db"))
    engine.db_manager.create_session_record("eng-sess")
    engine.db_manager.set_current_session_id("eng-sess")
    return engine


def _fs_target(tmp_path: Path) -> dict[str, object]:
    data = tmp_path / "dados"
    data.mkdir()
    (data / "ficha.txt").write_text(CPF_TEXT, encoding="utf-8")
    return {"name": "fs-real", "type": "filesystem", "path": str(data)}


def test_DT8_2_12_engine_records_only_resolved_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _engine(tmp_path)
    recorded: list[tuple[str, str]] = []
    real = engine.db_manager.record_target_origin

    def spy(name: str, kind: str) -> None:
        recorded.append((name, kind))
        real(name, kind)

    monkeypatch.setattr(engine.db_manager, "record_target_origin", spy)
    engine._run_target(_fs_target(tmp_path))
    engine._run_target({"name": "nao-resolvido", "type": "carrier_pigeon"})
    engine.db_manager.dispose()
    assert recorded == [("fs-real", "filesystem")]


def test_DT8_2_12_tier_blocked_target_is_not_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.licensing.guard import reset_license_guard_for_tests

    reset_license_guard_for_tests()
    monkeypatch.delenv("DATA_BOAR_LICENSE_PUBLIC_KEY_PEM", raising=False)
    engine = _engine(tmp_path, tier="community")
    blocked: list[str] = []
    monkeypatch.setattr(
        engine.db_manager,
        "save_failure",
        lambda name, step, err, **kw: blocked.append(step),
    )
    recorded: list[str] = []
    monkeypatch.setattr(
        engine.db_manager,
        "record_target_origin",
        lambda name, kind: recorded.append(name),
    )
    try:
        engine._run_target({"name": "bi-corp", "type": "powerbi"})
    finally:
        engine.db_manager.dispose()
        reset_license_guard_for_tests()
    assert blocked == ["tier_blocked"]
    assert recorded == []


def test_DT8_2_13_origin_failure_does_not_block_the_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    engine = _engine(tmp_path)

    def boom(name: str, kind: str) -> None:
        raise RuntimeError("detalhe-interno-que-nao-vai-para-o-log")

    monkeypatch.setattr(engine.db_manager, "record_target_origin", boom)
    with caplog.at_level(logging.WARNING):
        engine._run_target(_fs_target(tmp_path))
    _db_rows, fs_rows, _app_rows, _fail = engine.db_manager.get_findings("eng-sess")
    engine.db_manager.dispose()
    assert any(r["target_name"] == "fs-real" for r in fs_rows), fs_rows
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("fs-real" in w and "RuntimeError" in w for w in warnings), warnings
    assert not any("detalhe-interno" in w for w in warnings)


class _OriginCommitBoom:
    """Proxy session whose commit raises OperationalError for a ScanTargetOrigin.

    Delegates everything else to the real session, so the rest of the scan keeps
    using the real database (save_finding, save_failure, checkpoints, ...).
    """

    def __init__(self, real: Session) -> None:
        self._real = real
        self._boom = False

    def __getattr__(self, name: str) -> object:
        return getattr(self._real, name)

    def add(self, obj: object) -> None:
        if isinstance(obj, ScanTargetOrigin):
            self._boom = True
        self._real.add(obj)

    def commit(self) -> None:
        if self._boom:
            raise OperationalError(
                "INSERT INTO scan_target_origins ...",
                {},
                Exception("simulated disk failure"),
            )
        self._real.commit()


def test_DT8_2_13b_origin_save_propagates_operational_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Duplicate origin saves are swallowed; every other commit error propagates."""
    mgr = _db(tmp_path)
    factory = mgr._session_factory

    def boom_factory() -> _OriginCommitBoom:
        return _OriginCommitBoom(factory())

    monkeypatch.setattr(mgr, "_session_factory", boom_factory)
    try:
        with pytest.raises(OperationalError):
            mgr.record_target_origin("fs-real", "filesystem")
    finally:
        mgr.dispose()


def test_DT8_2_13c_engine_warns_on_operational_error_and_keeps_scanning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A real LocalDBManager commit failure must produce the engine warning
    (target + exception class) and must not cost the target's findings (T8.2 §3)."""
    engine = _engine(tmp_path)
    mgr = engine.db_manager
    factory = mgr._session_factory

    def boom_factory() -> _OriginCommitBoom:
        return _OriginCommitBoom(factory())

    monkeypatch.setattr(mgr, "_session_factory", boom_factory)
    with caplog.at_level(logging.WARNING):
        engine._run_target(_fs_target(tmp_path))
    _db_rows, fs_rows, _app_rows, _fail = mgr.get_findings("eng-sess")
    mgr.dispose()
    assert any(r["target_name"] == "fs-real" for r in fs_rows), fs_rows
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("fs-real" in w and "OperationalError" in w for w in warnings), warnings


def test_DT8_2_14_two_threads_record_two_rows(tmp_path: Path) -> None:
    mgr = _db(tmp_path)
    barrier = threading.Barrier(2)

    def record(name: str, kind: str) -> None:
        barrier.wait()
        mgr.record_target_origin(name, kind)

    threads = [
        threading.Thread(target=record, args=("m365", "sharepoint_online")),
        threading.Thread(target=record, args=("fs", "filesystem")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    try:
        origins = mgr.get_target_origins("sess-origin-1")
    finally:
        mgr.dispose()
    assert set(origins) == {"m365", "fs"}


def test_DT8_2_15_session_labels_sorted_and_empty_for_old_sessions(
    tmp_path: Path,
) -> None:
    mgr = _db(tmp_path)
    try:
        mgr.record_target_origin("m365", "sharepoint_online")
        mgr.record_target_origin("fs-a", "filesystem")
        mgr.record_target_origin("fs-b", "filesystem")
        mgr.create_session_record("sess-sem-registro")
        labels = mgr.get_session_origin_labels(["sess-origin-1", "sess-sem-registro"])
    finally:
        mgr.dispose()
    assert labels == {
        "sess-origin-1": ["Filesystem", "Microsoft 365"],
        "sess-sem-registro": [],
    }


def test_DT8_2_11_report_finding_sheets_end_with_the_origin_columns(
    tmp_path: Path,
) -> None:
    """Premise [T]: the three finding sheets end with the three origin columns."""
    import pandas as pd

    from report.generator import generate_report

    mgr = _db(tmp_path, "dt82_11_session")
    try:
        mgr.record_target_origin("m365", "sharepoint_online")
        common = {"sensitivity_level": "HIGH", "pattern_detected": "CPF"}
        mgr.save_finding(
            "filesystem",
            target_name="m365",
            path="onedrive:users/u1",
            file_name="ficha.txt",
            data_type="txt",
            norm_tag="LGPD Art. 5",
            **common,
        )
        mgr.save_finding(
            "database",
            target_name="db-local",
            schema_name="public",
            table_name="pessoas",
            column_name="cpf",
            norm_tag="LGPD Art. 5",
            ml_confidence=0,
            **common,
        )
        mgr.save_finding(
            "crm",
            target_name="crm-local",
            path="contacts",
            file_name="cpf",
            data_type="application/json",
            norm_tag="LGPD",
            ml_confidence=75,
            **common,
        )
        mgr.finish_session("dt82_11_session")
        out = generate_report(
            mgr, "dt82_11_session", output_dir=str(tmp_path), config={}
        )
    finally:
        mgr.dispose()
    assert out
    with pd.ExcelFile(out) as xl:
        sheets = {
            name: pd.read_excel(xl, sheet_name=name)
            for name in (
                "Filesystem findings",
                "Database findings",
                "Application findings",
            )
        }
    for name, frame in sheets.items():
        assert tuple(frame.columns[-3:]) == ORIGIN_FIELDS, (name, list(frame.columns))
    fs = sheets["Filesystem findings"].iloc[0]
    assert fs["connector_label"] == "Microsoft 365"
    assert fs["connector_family"] == "cloud"
