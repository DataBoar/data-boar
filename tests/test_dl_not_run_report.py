"""The report says that the configured DL step did not run, and why (#2553)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
import yaml
from openpyxl import load_workbook

import core.detector as detector_mod
import core.dl_backend as dl
from core.database import LocalDBManager
from core.engine import AuditEngine
from report.dl_status import DL_NOT_RUN_TEXTS
from report.generator import generate_report
from report.session_export import export_session_formats

_TERMS = [
    {"text": "passport number", "label": "sensitive"},
    {"text": "sunny weather", "label": "non_sensitive"},
]
_FIELD = "Deep learning step"


class _NoModel:
    def __init__(self, name: str, **kwargs: Any) -> None:
        raise OSError("/home/user/.cache/model is missing")


class _Embedder:
    def __init__(self, name: str, **kwargs: Any) -> None:
        pass

    def encode(self, texts: list[str], convert_to_numpy: bool = True) -> Any:
        import numpy as np

        return np.array([[float(len(t)), 1.0] for t in texts])


@pytest.fixture
def no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    _library(monkeypatch, _NoModel)


def _library(monkeypatch: pytest.MonkeyPatch, embedder: type) -> None:
    from sklearn.linear_model import LogisticRegression

    monkeypatch.setattr(dl, "_DL_AVAILABLE", True)
    monkeypatch.setattr(dl, "_SentenceTransformer", embedder)
    monkeypatch.setattr(dl, "_LogisticRegression", LogisticRegression)


def _config(tmp_path: Path, targets: int = 1, **extra: Any) -> dict[str, Any]:
    root = tmp_path / "data"
    root.mkdir(exist_ok=True)
    (root / "a.txt").write_text("CPF 529.982.247-25\n", encoding="utf-8")
    return {
        "targets": [
            {"name": f"fs{i}", "type": "filesystem", "path": str(root)}
            for i in range(targets)
        ],
        "file_scan": {"extensions": [".txt"]},
        "report": {"output_dir": str(tmp_path / "out")},
        "sqlite_path": str(tmp_path / "a.db"),
        "sensitivity_detection": {"dl_terms": _TERMS},
        **extra,
    }


def _engine(cfg: dict[str, Any]) -> AuditEngine:
    return AuditEngine(cfg, db_path=cfg["sqlite_path"])


def _info(path: str | None) -> dict[str, Any]:
    assert path is not None
    sheet = load_workbook(path)["Report info"]
    return {str(r[0]): r[1] for r in sheet.iter_rows(values_only=True) if r[0]}


def _scan_and_report(cfg: dict[str, Any]) -> dict[str, Any]:
    engine = _engine(cfg)
    sid = engine.start_audit()
    return _info(engine.generate_final_reports(sid))


def _recorded(db: str) -> int:
    con = sqlite3.connect(db)
    try:
        return con.execute(
            "SELECT COUNT(*) FROM data_source_inventory WHERE source_type = 'engine'"
        ).fetchone()[0]
    finally:
        con.close()


def test_report_states_the_reason_and_what_to_do(
    tmp_path: Path, no_model: None
) -> None:
    value = _scan_and_report(_config(tmp_path))[_FIELD]
    assert value.startswith("DID NOT RUN")
    assert "DATA_BOAR_DL_ALLOW_DOWNLOAD=1" in value
    assert "/home" not in value


def test_missing_package_is_the_stated_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dl, "_DL_AVAILABLE", False)
    assert "optional" in _scan_and_report(_config(tmp_path))[_FIELD]


def test_unsupported_cpu_is_the_stated_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(detector_mod, "_dl_available", lambda: False)
    det = detector_mod.SensitivityDetector(dl_terms_inline=_TERMS)
    assert det.dl_not_run_reason == "package_missing"
    monkeypatch.setattr(detector_mod, "warn_if_numpy_unsafe", lambda: False)
    det = detector_mod.SensitivityDetector(dl_terms_inline=_TERMS)
    assert det.dl_not_run_reason == "cpu_unsupported"


def test_terms_that_cannot_train_are_the_stated_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library(monkeypatch, _Embedder)
    cfg = _config(tmp_path, sensitivity_detection={"dl_terms": _TERMS[:1]})
    assert "non_sensitive" in _scan_and_report(cfg)[_FIELD]


def test_missing_terms_file_is_the_stated_reason(
    tmp_path: Path, no_model: None
) -> None:
    cfg = _config(
        tmp_path,
        sensitivity_detection={},
        dl_patterns_file=str(tmp_path / "gone.yaml"),
    )
    value = _scan_and_report(cfg)[_FIELD]
    assert "dl_patterns_file" in value
    assert str(tmp_path) not in value


def test_nothing_is_stated_when_dl_was_not_requested(
    tmp_path: Path, no_model: None
) -> None:
    empty = tmp_path / "empty.yaml"
    empty.write_text("patterns:\n", encoding="utf-8")
    cfg = _config(tmp_path, sensitivity_detection={})
    assert _FIELD not in _scan_and_report(cfg)
    cfg["dl_patterns_file"] = str(empty)
    assert _FIELD not in _scan_and_report(cfg)
    assert _recorded(cfg["sqlite_path"]) == 0


def test_nothing_is_stated_when_dl_ran(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library(monkeypatch, _Embedder)
    assert _FIELD not in _scan_and_report(_config(tmp_path))


def test_a_report_made_later_still_states_it(tmp_path: Path, no_model: None) -> None:
    """Another process, with a config that no longer asks for DL."""
    cfg = _config(tmp_path)
    sid = _engine(cfg).start_audit()
    later = {**cfg, "sensitivity_detection": {}}
    cfg_path = tmp_path / "c.yaml"
    cfg_path.write_text(yaml.safe_dump(later), encoding="utf-8")
    mgr = LocalDBManager(cfg["sqlite_path"])
    try:
        path = generate_report(mgr, sid, output_dir=str(tmp_path / "o2"), config=later)
    finally:
        mgr.dispose()
    assert _info(path)[_FIELD].startswith("DID NOT RUN")
    written = export_session_formats(
        config_path=cfg_path, session_id=sid, formats=["md", "json"]
    )
    markdown = written["md"].read_text(encoding="utf-8")
    assert "Etapa de deep learning não executada" in markdown
    assert '"reason": "model_unavailable"' in written["json"].read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("workers", [1, 4])
def test_recorded_once_per_session_also_on_resume(
    tmp_path: Path, no_model: None, workers: int
) -> None:
    cfg = _config(tmp_path, targets=4, scan={"max_workers": workers})
    engine = _engine(cfg)
    sid = engine.start_audit()
    engine.db_manager.reopen_session_for_resume(sid)
    engine._run_audit_targets()
    assert _recorded(cfg["sqlite_path"]) == 1


def test_interrupted_scan_states_it(
    tmp_path: Path, no_model: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _config(tmp_path, targets=2)
    engine = _engine(cfg)
    original = engine._run_target_inner

    def _second_is_interrupted(target: dict[str, Any]) -> None:
        if target["name"] == "fs1":
            raise KeyboardInterrupt
        original(target)

    monkeypatch.setattr(engine, "_run_target_inner", _second_is_interrupted)
    with pytest.raises(KeyboardInterrupt):
        engine.start_audit()
    sid = engine.db_manager.current_session_id
    assert engine.db_manager.get_session_status(sid) == "interrupted"
    assert _FIELD in _info(engine.generate_final_reports(sid))


def test_error_while_recording_does_not_stop_the_scan(
    tmp_path: Path, no_model: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _engine(_config(tmp_path))

    def _broken(reason: str) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(engine.db_manager, "record_dl_not_run", _broken)
    sid = engine.start_audit()
    assert engine.db_manager.get_session_status(sid) == "completed"
    assert engine.db_manager.get_findings(sid)[1]


def test_scan_does_not_look_failed(tmp_path: Path, no_model: None) -> None:
    """No failure, no extra data source, no change of session status."""
    cfg = _config(tmp_path)
    engine = _engine(cfg)
    sid = engine.start_audit()
    mgr = engine.db_manager
    assert _recorded(cfg["sqlite_path"]) == 1
    assert mgr.get_session_status(sid) == "completed"
    assert mgr.get_findings(sid)[3] == []
    assert mgr.get_data_source_inventory(sid) == []
    assert set(mgr.get_target_origins(sid)) == {"fs0"}
    assert mgr.list_sessions()[0]["scan_failures"] == 0
    assert mgr.get_session_scan_summary_for_notification(sid)["scan_failures"] == 0
    path = engine.generate_final_reports(sid)
    assert path is not None
    book = load_workbook(path)
    assert "Scan failures" not in book.sheetnames
    cells = [
        str(c)
        for r in book["Data source inventory"].iter_rows(values_only=True)
        for c in r
    ]
    assert not [c for c in cells if "deep" in c.lower() or c == "engine"]


def test_wipe_removes_the_record(tmp_path: Path, no_model: None) -> None:
    cfg = _config(tmp_path)
    engine = _engine(cfg)
    engine.start_audit()
    engine.db_manager.wipe_all_data("test")
    assert _recorded(cfg["sqlite_path"]) == 0


def test_texts_have_no_paths() -> None:
    for english, portuguese in DL_NOT_RUN_TEXTS.values():
        assert "/" not in english + portuguese
