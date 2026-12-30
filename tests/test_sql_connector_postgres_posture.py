"""SQLConnector ↔ postgres posture wiring (T1.6 DT1.6-14..21)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from connectors.sql_connector import SQLConnector
from core.database import LocalDBManager

pytestmark = pytest.mark.usefixtures("hermetic_license_env")


def _stub_connector_basics(
    connector: SQLConnector, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connector, "connect", lambda: None)
    monkeypatch.setattr(connector, "close", lambda: None)
    monkeypatch.setattr(connector, "_save_inventory_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(connector, "_save_crypto_controls_audit", lambda *a, **k: None)
    monkeypatch.setattr(
        connector, "_save_inferred_controls_summary", lambda *a, **k: None
    )
    connector.engine = MagicMock()
    connector.engine.dialect.name = "postgresql"


def _discover_two_tables() -> list[dict[str, Any]]:
    return [
        {
            "schema": "public",
            "table": "t_high",
            "columns": [{"name": "c1", "type": "text", "udt_name": "text"}],
        },
        {
            "schema": "public",
            "table": "t_med",
            "columns": [{"name": "c2", "type": "text", "udt_name": "text"}],
        },
    ]


def test_dt1_6_14_posture_after_findings(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    captured: dict[str, Any] = {}
    inventory_calls: list[dict[str, Any]] = []

    def fake_collect(
        engine, high_tables, *, partial_resume, inter_query_delay_s=0.0, **_extra
    ):
        captured["high_tables"] = dict(high_tables)
        captured["partial_resume"] = partial_resume
        events.append("collect")
        return {"executive": {}, "technical": {}, "postgres_posture": {}}

    monkeypatch.setattr("core.postgres_posture.collect_postgres_posture", fake_collect)

    db = MagicMock()

    def track_inventory(**kwargs: Any) -> None:
        inventory_calls.append(kwargs)

    db.save_data_source_inventory.side_effect = track_inventory

    target = {
        "name": "pg-wire",
        "type": "database",
        "driver": "postgresql",
        "_postgres_posture": True,
    }
    scanner = MagicMock()

    scan_results = [
        {
            "sensitivity_level": "HIGH",
            "pattern_detected": "LGPD_CPF",
            "ml_confidence": 90,
        },
        {
            "sensitivity_level": "MEDIUM",
            "pattern_detected": "SUGGESTED",
            "ml_confidence": 10,
        },
    ]
    scanner.scan_column.side_effect = scan_results
    connector = SQLConnector(target, scanner, db)
    _stub_connector_basics(connector, monkeypatch)
    monkeypatch.setattr(connector, "discover", _discover_two_tables)
    monkeypatch.setattr(connector, "sample", lambda *a, **k: "529.982.247-25")

    real_process = connector._process_one_finding

    def wrapped_process(*args: Any, **kwargs: Any) -> None:
        events.append("finding")
        return real_process(*args, **kwargs)

    monkeypatch.setattr(connector, "_process_one_finding", wrapped_process)
    connector.run()

    assert events.count("finding") >= 2
    assert events.index("collect") > max(
        i for i, e in enumerate(events) if e == "finding"
    )
    assert captured["high_tables"] == {("public", "t_high"): 1}
    assert captured["partial_resume"] is False
    posture_inv = [
        c for c in inventory_calls if c.get("product") == "postgresql_posture"
    ]
    assert posture_inv
    assert posture_inv[0]["protocol_or_api_version"] == "postgres_posture_v1"


def test_dt1_6_15_posture_disabled_no_collect(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        "core.postgres_posture.collect_postgres_posture",
        lambda *a, **k: calls.append(1) or {},
    )
    db = MagicMock()
    target = {
        "name": "pg-off",
        "type": "database",
        "driver": "postgresql",
    }
    connector = SQLConnector(target, MagicMock(), db)
    _stub_connector_basics(connector, monkeypatch)
    monkeypatch.setattr(connector, "discover", _discover_two_tables)
    monkeypatch.setattr(connector, "sample", lambda *a, **k: "x")
    connector.run()
    assert not calls


def test_dt1_6_16_non_postgres_engine_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        "core.postgres_posture.collect_postgres_posture",
        lambda *a, **k: calls.append(1) or {},
    )
    db = MagicMock()
    for driver, dialect in (("sqlite", "sqlite"), ("mysql", "mysql")):
        target = {
            "name": f"db-{driver}",
            "type": "database",
            "driver": driver,
            "_postgres_posture": True,
        }
        connector = SQLConnector(target, MagicMock(), db)
        _stub_connector_basics(connector, monkeypatch)
        assert connector.engine is not None
        connector.engine.dialect.name = dialect
        monkeypatch.setattr(
            connector,
            "discover",
            lambda: [
                {
                    "schema": "",
                    "table": "t",
                    "columns": [{"name": "c", "type": "TEXT"}],
                }
            ],
        )
        monkeypatch.setattr(connector, "sample", lambda *a, **k: "x")
        connector.run()
    assert not calls


def test_dt1_6_17_sample_error_skips_posture(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        "core.postgres_posture.collect_postgres_posture",
        lambda *a, **k: calls.append(1) or {},
    )
    db = MagicMock()
    target = {
        "name": "pg-err",
        "type": "database",
        "driver": "postgresql",
        "_postgres_posture": True,
    }
    connector = SQLConnector(target, MagicMock(), db)
    _stub_connector_basics(connector, monkeypatch)
    monkeypatch.setattr(connector, "discover", _discover_two_tables)

    def boom_sample(*_a: Any, **_k: Any) -> str:
        raise RuntimeError("sample broke")

    monkeypatch.setattr(connector, "sample", boom_sample)
    scanner = MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": "HIGH",
        "pattern_detected": "X",
        "ml_confidence": 1,
    }
    connector.scanner = scanner
    connector.run()
    assert db.save_failure.called
    assert not calls


def test_dt1_6_18_pool_high_tables_match_serial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collected: list[dict[tuple[str, str], int]] = []

    def fake_collect(
        _eng, high_tables, *, partial_resume, inter_query_delay_s=0.0, **_extra
    ):
        collected.append(dict(high_tables))

    monkeypatch.setattr("core.postgres_posture.collect_postgres_posture", fake_collect)
    db = MagicMock()
    discover = [
        {
            "schema": "public",
            "table": f"t{i}",
            "columns": [{"name": "c", "type": "text", "udt_name": "text"}],
        }
        for i in range(8)
    ]

    call_idx = {"n": 0}

    def scan_by_call(*_a: Any, **_k: Any) -> dict[str, Any]:
        call_idx["n"] += 1
        if call_idx["n"] % 2 == 0:
            return {
                "sensitivity_level": "HIGH",
                "pattern_detected": "LGPD_CPF",
                "ml_confidence": 90,
            }
        return {
            "sensitivity_level": "LOW",
            "pattern_detected": "LOW",
            "ml_confidence": 1,
        }

    for workers in (1, 4):
        target = {
            "name": f"pg-pool-{workers}",
            "type": "database",
            "driver": "postgresql",
            "_postgres_posture": True,
            "_intra_target_workers": workers,
        }
        scanner = MagicMock()
        scanner = MagicMock()
        scanner.scan_column.side_effect = scan_by_call
        connector = SQLConnector(target, scanner, db)
        _stub_connector_basics(connector, monkeypatch)
        monkeypatch.setattr(connector, "discover", lambda d=discover: d)
        monkeypatch.setattr(connector, "sample", lambda *a, **k: "529.982.247-25")
        call_idx["n"] = 0
        connector.run()

    assert len(collected) == 2
    assert collected[0] == collected[1]


def test_dt1_6_19_partial_resume_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = LocalDBManager(str(tmp_path / "resume.db"))
    captured: dict[str, Any] = {}

    def fake_collect(
        _eng, high_tables, *, partial_resume, inter_query_delay_s=0.0, **_extra
    ):
        captured["partial_resume"] = partial_resume
        captured["high_tables"] = dict(high_tables)

    monkeypatch.setattr("core.postgres_posture.collect_postgres_posture", fake_collect)
    try:
        db.create_session_record("sess-p")
        db.set_current_session_id("sess-p")
        db.mark_sql_table_completed("pg-resume", "public", "done_tbl")
        target = {
            "name": "pg-resume",
            "type": "database",
            "driver": "postgresql",
            "_postgres_posture": True,
        }
        scanner = MagicMock()
        scanner.scan_column.return_value = {
            "sensitivity_level": "HIGH",
            "pattern_detected": "LGPD_CPF",
            "ml_confidence": 90,
        }
        connector = SQLConnector(target, scanner, db)
        _stub_connector_basics(connector, monkeypatch)
        monkeypatch.setattr(
            connector,
            "discover",
            lambda: [
                {
                    "schema": "public",
                    "table": "done_tbl",
                    "columns": [{"name": "c", "type": "text"}],
                },
                {
                    "schema": "public",
                    "table": "fresh_tbl",
                    "columns": [{"name": "c", "type": "text"}],
                },
            ],
        )
        monkeypatch.setattr(connector, "sample", lambda *a, **k: "529.982.247-25")
        connector.run()
        assert captured["partial_resume"] is True
        assert captured["high_tables"] == {("public", "fresh_tbl"): 1}
    finally:
        db.dispose()


def test_dt1_6_20_collect_exception_logs_no_save_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "core.postgres_posture.collect_postgres_posture",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom-SECRET")),
    )
    db = MagicMock()
    target = {
        "name": "pg-boom",
        "type": "database",
        "driver": "postgresql",
        "_postgres_posture": True,
    }
    connector = SQLConnector(target, MagicMock(), db)
    _stub_connector_basics(connector, monkeypatch)
    monkeypatch.setattr(connector, "discover", _discover_two_tables)
    monkeypatch.setattr(connector, "sample", lambda *a, **k: "x")
    connector.scanner.scan_column.return_value = {
        "sensitivity_level": "HIGH",
        "pattern_detected": "X",
        "ml_confidence": 1,
    }
    closed = {"ok": False}
    monkeypatch.setattr(connector, "close", lambda: closed.__setitem__("ok", True))
    with caplog.at_level("WARNING"):
        connector.run()
    assert closed["ok"]
    assert (
        not any(c for c in db.save_failure.call_args_list if c)
        or db.save_failure.call_count == 0
    )
    assert "postgres_posture_failed" in caplog.text
    assert "boom-SECRET" not in caplog.text


def test_dt1_6_21_second_run_resets_high_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshots: list[dict[tuple[str, str], int]] = []

    def fake_collect(
        _eng, high_tables, *, partial_resume, inter_query_delay_s=0.0, **_extra
    ):
        snapshots.append(dict(high_tables))

    monkeypatch.setattr("core.postgres_posture.collect_postgres_posture", fake_collect)
    db = MagicMock()
    target = {
        "name": "pg-twice",
        "type": "database",
        "driver": "postgresql",
        "_postgres_posture": True,
    }
    scanner = MagicMock()
    scanner.scan_column.return_value = {
        "sensitivity_level": "HIGH",
        "pattern_detected": "X",
        "ml_confidence": 1,
    }
    connector = SQLConnector(target, scanner, db)
    _stub_connector_basics(connector, monkeypatch)
    monkeypatch.setattr(
        connector,
        "discover",
        lambda: [
            {
                "schema": "public",
                "table": "only_run",
                "columns": [{"name": "c", "type": "text"}],
            }
        ],
    )
    monkeypatch.setattr(connector, "sample", lambda *a, **k: "529.982.247-25")
    connector.run()
    connector.run()
    assert len(snapshots) == 2
    assert snapshots[0] == snapshots[1] == {("public", "only_run"): 1}
