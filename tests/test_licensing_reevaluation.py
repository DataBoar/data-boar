"""A long-lived process notices when the licence expires.

The licence is evaluated at the start of each scan and of each report. A scan that
is already running finishes with the tier it started with, and so does its report.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import openpyxl
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import core.licensing.guard as guard_module
from core.engine import AuditEngine
from core.licensing import LicenseBlockedError, reset_license_guard_for_tests
from core.licensing.guard import LicenseGuard, get_license_guard
from core.licensing.tier_features import Tier
from tests.license_verify_pin import pin_embedded_ed25519_pem
from tests.test_licensing_enforcement_no_bypass import _make_token, _pem_public
from tests.test_web_exposure_hardening_1202 import (
    _LOOPBACK_BODY,
    _setup_client,
    _teardown,
)

pytestmark = pytest.mark.usefixtures("hermetic_license_env")

_DAY = 86400


@pytest.fixture(autouse=True)
def _fresh_guard():
    reset_license_guard_for_tests()
    yield
    reset_license_guard_for_tests()


@pytest.fixture
def clock(monkeypatch):
    """Days added to the licence clock."""
    offset = {"days": 0.0}
    monkeypatch.setattr(
        guard_module, "utc_now_ts", lambda: time.time() + offset["days"] * _DAY
    )
    return offset


@pytest.fixture
def cfg(tmp_path: Path, monkeypatch) -> dict:
    priv = Ed25519PrivateKey.generate()
    pin_embedded_ed25519_pem(_pem_public(priv))
    lic = tmp_path / "license.lic"
    lic.write_text(_make_token(priv, extra={"dbtier": "pro"}), encoding="utf-8")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.txt").write_text("cpf 529.982.247-25\n", encoding="utf-8")
    return {
        "licensing": {"mode": "enforced", "license_path": str(lic)},
        "targets": [{"name": "fs", "type": "filesystem", "path": str(corpus)}],
        "file_scan": {"extensions": [".txt"], "recursive": True},
        "sqlite_path": str(tmp_path / "audit.db"),
        "report": {"output_dir": str(tmp_path)},
        "scan": {"max_workers": 1},
    }


def _report_text(path: str) -> str:
    book = openpyxl.load_workbook(path, read_only=True)
    try:
        return "\n".join(
            str(cell)
            for row in book["Report info"].iter_rows(values_only=True)
            for cell in row
            if cell is not None
        )
    finally:
        book.close()


def test_next_scan_is_refused_after_expiry(cfg, clock) -> None:
    engine = AuditEngine(cfg)
    engine.start_audit()
    clock["days"] = 30
    with pytest.raises(LicenseBlockedError) as blocked:
        engine.start_audit()
    assert "EXPIRED" in str(blocked.value)
    assert not engine.is_running


def test_renewed_licence_is_accepted_without_restart(cfg, clock) -> None:
    clock["days"] = 30
    engine = AuditEngine(cfg)
    with pytest.raises(LicenseBlockedError):
        engine.start_audit()
    clock["days"] = 0
    assert engine.start_audit()


def test_running_scan_keeps_its_tier_and_report_shows_expired(
    cfg, clock, monkeypatch
) -> None:
    engine = AuditEngine(cfg)
    seen: list[Tier] = []
    original = AuditEngine._run_target

    def expire_midway(self, target):
        clock["days"] = 30
        guard = get_license_guard()
        guard.reevaluate()  # e.g. a report of another session, asked for meanwhile
        assert guard.context.state == "EXPIRED"
        seen.append(guard.product_tier_for_features())
        original(self, target)

    monkeypatch.setattr(AuditEngine, "_run_target", expire_midway)
    during_report: list[Tier] = []
    import report.generator as generator

    real_write = generator._write_excel_sheets

    def spy(*args, **kwargs):
        during_report.append(get_license_guard().product_tier_for_features())
        return real_write(*args, **kwargs)

    monkeypatch.setattr(generator, "_write_excel_sheets", spy)

    session = engine.start_audit()
    path = engine.generate_final_reports(session)

    assert seen == [Tier.PRO]
    assert during_report == [Tier.PRO]
    assert path and os.path.isfile(path)
    assert "EXPIRED" in _report_text(path)
    # Nothing else keeps the paid tier once the scan and its report are done.
    assert get_license_guard().product_tier_for_features() == Tier.COMMUNITY


def test_report_of_an_older_session_follows_the_current_licence(cfg, clock) -> None:
    engine = AuditEngine(cfg)
    old = engine.start_audit()
    newer = engine.start_audit()
    clock["days"] = 30
    guard = get_license_guard()
    with guard.report_scope(old):
        assert guard.product_tier_for_features() == Tier.COMMUNITY
    with guard.report_scope(newer):
        assert guard.product_tier_for_features() == Tier.PRO


def test_revoked_licence_does_not_keep_the_tier(cfg, clock, monkeypatch) -> None:
    engine = AuditEngine(cfg)
    session = engine.start_audit()
    monkeypatch.setattr(guard_module, "load_revocation_ids", lambda *_a, **_k: {"k1"})
    guard = get_license_guard()
    with guard.report_scope(session):
        assert guard.context.state == "REVOKED"
        assert guard.product_tier_for_features() == Tier.COMMUNITY


def test_reevaluation_keeps_the_mode_and_the_config(cfg, clock) -> None:
    guard = LicenseGuard(cfg)
    guard.reevaluate()
    assert (guard.mode, guard.context.state) == ("enforced", "VALID")


def test_scan_database_keeps_its_tier_while_it_runs(
    cfg, clock, tmp_path, monkeypatch
) -> None:
    cfg["api"] = {
        "port": 8088,
        "allow_adhoc_targets": True,
        "allow_adhoc_private_networks": True,
    }
    routes, client, previous = _setup_client(tmp_path, cfg)
    seen: list[Tier] = []

    def expire_midway(_target) -> None:
        clock["days"] = 30
        guard = get_license_guard()
        guard.reevaluate()
        assert guard.context.state == "EXPIRED"
        seen.append(guard.product_tier_for_features())

    try:
        monkeypatch.setattr(routes._get_engine(), "_run_target", expire_midway)
        body = {**_LOOPBACK_BODY, "allow_private_networks": True}
        response = client.post("/scan_database", json=body)
        assert response.status_code == 200, response.text
        guard = get_license_guard()
        with guard.report_scope(response.json()["session_id"]):
            seen.append(guard.product_tier_for_features())
        assert seen == [Tier.PRO, Tier.PRO]
        assert guard.product_tier_for_features() == Tier.COMMUNITY
    finally:
        _teardown(routes, previous)
