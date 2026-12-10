"""Engine injects _postgres_posture (T1.6 DT1.6-22)."""

from __future__ import annotations

from typing import Any

import pytest

from core.engine import AuditEngine


def test_dt1_6_22_engine_injects_postgres_posture(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    sentinel = object()
    monkeypatch.setattr("core.engine.postgres_posture_allowed", lambda _cfg: sentinel)

    captured: dict[str, Any] = {}

    class CaptureConnector:
        def __init__(self, config: dict[str, Any], *_a: object, **_k: object) -> None:
            captured["config"] = config

        def run(self) -> None:
            pass

    monkeypatch.setattr(
        "core.engine.connector_for_target",
        lambda _t: (CaptureConnector, []),
    )

    cfg = {
        "vector_probe": {"enabled": True, "embedding_url": "stub://8"},
        "targets": [
            {
                "name": "pg-inject",
                "type": "database",
                "driver": "postgresql",
                "host": "db.example.com",
            }
        ],
        "file_scan": {"sample_limit": 5},
        "detection": {},
    }
    eng = AuditEngine(cfg, db_path=str(tmp_path / "inj.db"))
    eng._run_target(cfg["targets"][0])
    assert captured["config"].get("_postgres_posture") is sentinel
    assert captured["config"].get("_vector_probe", {}).get("enabled") is True
