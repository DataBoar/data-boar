"""
# regression-anchor: #1411

CLI scan-path readiness: paid-tier gate, fail-soft, status JSON, scan_evidence.

Product (#1414): no skip-before-ML path. Until PLAN §0 retires the discarded
``ProScanner`` skip WIP, ``PRO_SCAN_PATH_ZERO_REGRESSION_LATCH`` stays ON so
activation never ships that design. Do not weaken this test to force skip-path
activation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core.detector import DEFAULT_PATTERNS, SensitivityDetector
from core.licensing.guard import reset_license_guard_for_tests
from core.licensing.tier_features import FEATURE_TIER_MAP, Tier
from core.pro_scan_path import (
    PRO_SCAN_PATH_ZERO_REGRESSION_LATCH,
    _build_patterns_from_config,
    get_rust_regex_stage_status,
    resolve_pro_scan_path,
)
from core.scanner import DataScanner
from pro.engine import ProScanner
from report.scan_evidence import write_scan_evidence_artifacts
from tests import hybrid_license_fixture as hlf
from tests.license_verify_pin import pin_embedded_ed25519_pem

pytestmark = pytest.mark.usefixtures(
    "hermetic_license_env"
)  # #2226: no dev license leaks in

# #1411 — probes that historically diverge when ProScanner skips non-suspects.
_PARITY_PROBES: list[tuple[str, str]] = [
    ("noise", "lorem ipsum dolor sit"),
    ("dados", "dados pessoais do titular"),
    ("consent", "personal data subject consent"),
    ("empty", ""),
    ("cpf", "390.533.447-05"),
    ("email", "a@b.co"),
    ("cnpj", "12.345.678/0001-95"),
    ("rut_shape", "12.345.678-K"),
]

_ENT_CFG = {"licensing": {"mode": "open", "effective_tier": "enterprise"}}
_CHILE = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "compliance-samples"
    / "compliance-sample-chile_privacy.yaml"
)


def _enforced_cfg(tmp_path: Path, dbtier: str) -> dict:
    """Create licensing config with enforced mode and signed JWT for given dbtier."""
    priv = Ed25519PrivateKey.generate()
    pub_pem = (
        priv.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    now = datetime.now(timezone.utc)

    token = hlf.seal_enforced_test_token(
        priv,
        jwt.encode(
            {
                "sub": "lic-prefilter-test",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(days=1)).timestamp()),
                "dbtier": dbtier,
            },
            priv,
            algorithm="EdDSA",
        ),
        mldsa_private=hlf.test_mldsa_private(),
        pin=True,
    )
    lic = tmp_path / "t.lic"
    lic.write_text(token, encoding="utf-8")
    # Pin embedded Ed25519 anchor for test verification
    pin_embedded_ed25519_pem(pub_pem)
    return {"licensing": {"mode": "enforced", "license_path": str(lic)}}


def _finding_key(result: dict) -> tuple[str | None, str | None]:
    return result.get("sensitivity_level"), result.get("pattern_detected")


def test_feature_tier_map_registers_pro_prefilter_accel() -> None:
    assert FEATURE_TIER_MAP["pro_prefilter_accel"] == Tier.PRO_PLUS


def test_zero_regression_latch_default_on() -> None:
    """Latch must stay True until the operator accepts speed vs recall."""
    assert PRO_SCAN_PATH_ZERO_REGRESSION_LATCH is True


def test_paid_tier_reports_rust_regex_stage_status() -> None:
    reset_license_guard_for_tests()
    scanner = DataScanner(licensing_config=_ENT_CFG)
    st = scanner.prefilter_status
    assert st["name"] == "rust_regex_stage"
    assert st["engine"] == "core"
    assert st["tier"] == "enterprise"
    if st["active"]:
        assert st["backend"] == "rust"
        assert st["reason"] is None
    else:
        assert st["backend"] == "python"
        assert st["reason"] in (
            "rust_extension_missing",
            "rust_compile_failed",
            "no_rust_eligible_patterns",
        )
    assert scanner._pro_scanner is None


def test_open_tier_inactive() -> None:
    reset_license_guard_for_tests()
    _, st = resolve_pro_scan_path({})
    assert st["active"] is False
    assert st["reason"] == "tier_below_pro_plus"
    assert st["engine"] == "core"


def test_open_tier_community_blocks() -> None:
    """Open mode with Community tier blocks pro scan path."""
    reset_license_guard_for_tests()
    _, st = resolve_pro_scan_path(
        {"licensing": {"mode": "open", "effective_tier": "community"}}
    )
    assert st["active"] is False
    assert st["tier"] == "community"
    assert st["reason"] == "tier_below_pro_plus"
    assert st["engine"] == "core"


def test_open_tier_std_blocks() -> None:
    """Open mode with Std tier blocks pro scan path."""
    reset_license_guard_for_tests()
    _, st = resolve_pro_scan_path(
        {"licensing": {"mode": "open", "effective_tier": "std"}}
    )
    assert st["active"] is False
    assert st["tier"] == "std"
    assert st["reason"] == "tier_below_pro_plus"
    assert st["engine"] == "core"


def test_open_tier_pro_blocks() -> None:
    """Open mode with Pro tier blocks pro scan path (requires Pro+)."""
    reset_license_guard_for_tests()
    _, st = resolve_pro_scan_path(
        {"licensing": {"mode": "open", "effective_tier": "pro"}}
    )
    assert st["active"] is False
    assert st["tier"] == "pro"
    assert st["reason"] == "tier_below_pro_plus"
    assert st["engine"] == "core"


# --- enforced mode with signed JWT (end-to-end tier gating) ---------------


def test_enforced_no_token_blocks(tmp_path: Path) -> None:
    """Enforced mode without license blocks pro scan path (fail-closed)."""
    reset_license_guard_for_tests()
    _, st = resolve_pro_scan_path({"licensing": {"mode": "enforced"}})
    assert st["active"] is False
    assert st["tier"] == "community"
    assert st["reason"] == "tier_below_pro_plus"


def test_enforced_community_blocks(tmp_path: Path) -> None:
    """Enforced mode with Community dbtier blocks pro scan path."""
    reset_license_guard_for_tests()
    cfg = _enforced_cfg(tmp_path, "community")
    _, st = resolve_pro_scan_path(cfg)
    assert st["active"] is False
    assert st["tier"] == "community"
    assert st["reason"] == "tier_below_pro_plus"


def test_enforced_pro_blocks(tmp_path: Path) -> None:
    """Enforced mode with Pro dbtier blocks pro scan path (requires Pro+)."""
    reset_license_guard_for_tests()
    cfg = _enforced_cfg(tmp_path, "pro")
    _, st = resolve_pro_scan_path(cfg)
    assert st["active"] is False
    assert st["tier"] == "pro"
    assert st["reason"] == "tier_below_pro_plus"


def test_enforced_pro_plus_allows_gate(tmp_path: Path) -> None:
    """Enforced mode with Pro+ dbtier allows pro scan path gate to pass."""
    reset_license_guard_for_tests()
    cfg = _enforced_cfg(tmp_path, "pro_plus")
    _, st = resolve_pro_scan_path(cfg)
    assert st["tier"] == "pro_plus"
    # Gate passes; active depends on latch + rust extension
    assert st["reason"] in ("zero_regression_latch", "rust_extension_missing")


def test_enforced_enterprise_allows_gate(tmp_path: Path) -> None:
    """Enforced mode with Enterprise dbtier allows pro scan path gate to pass."""
    reset_license_guard_for_tests()
    cfg = _enforced_cfg(tmp_path, "enterprise")
    _, st = resolve_pro_scan_path(cfg)
    assert st["tier"] == "enterprise"
    assert st["reason"] in ("zero_regression_latch", "rust_extension_missing")


def test_enforced_partner_allows_gate(tmp_path: Path) -> None:
    """Enforced mode with Partner dbtier allows pro scan path gate to pass."""
    reset_license_guard_for_tests()
    cfg = _enforced_cfg(tmp_path, "partner")
    _, st = resolve_pro_scan_path(cfg)
    assert st["tier"] == "partner"
    assert st["reason"] in ("zero_regression_latch", "rust_extension_missing")


def test_env_off_short_circuits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_BOAR_PREFILTER", "off")
    _, st = resolve_pro_scan_path(_ENT_CFG)
    assert st["active"] is False
    assert st["reason"] == "env_off"


def test_chile_rut_still_found_via_core_path() -> None:
    """With latch ON, compliance regex still runs on the core detector path."""
    assert _CHILE.is_file()
    scanner = DataScanner(
        licensing_config=_ENT_CFG,
        regex_overrides_path=str(_CHILE),
        ml_patterns_path=str(_CHILE),
    )
    assert "RUT_CL" in scanner.detector.patterns
    # Column name must not be the ML term "rut" — hit should be regex.
    result = scanner.scan_column("tax_id", "12.345.678-K")
    assert result["sensitivity_level"] == "HIGH"
    assert "RUT_CL" in (result["pattern_detected"] or "")


def test_ent_latched_matches_env_off_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default latched Ent path must match forced-off findings (zero regression)."""
    s_default = DataScanner(licensing_config=_ENT_CFG)
    monkeypatch.setenv("DATA_BOAR_PREFILTER", "off")
    s_off = DataScanner(licensing_config=_ENT_CFG)
    for col, sample in _PARITY_PROBES:
        assert _finding_key(s_default.scan_column(col, sample)) == _finding_key(
            s_off.scan_column(col, sample)
        ), f"parity break on {col!r}"


def test_proscanner_skip_diverges_from_full_detector_report_count() -> None:
    """
    Measured divergence if the latch were lifted (ProScanner skip active).

    Reports the count; fails if somehow zero (would mean latch can be lifted
    without operator review — update docs/probe, do not silence).
    """
    det = SensitivityDetector()

    def deep(batch: list[str]) -> list[dict]:
        out: list[dict] = []
        for text in batch:
            level, pattern, _norm, _conf = det.analyze("col", text)
            out.append(
                {
                    "sensitivity_level": level,
                    "pattern_detected": pattern,
                }
            )
        return out

    pro = ProScanner(deep_scan_fn=deep, legacy_scan_fn=deep)
    divergences = 0
    for _col, sample in _PARITY_PROBES:
        full = deep([sample])[0]
        filtered = pro.scan([sample])
        fr = (
            filtered[0]
            if filtered
            else {"sensitivity_level": "LOW", "pattern_detected": None}
        )
        if _finding_key(full) != _finding_key(fr):
            divergences += 1

    # Probe 2026-07-30: 6 divergences on this set. Keep latch ON while > 0.
    assert divergences >= 1, (
        "expected ProScanner skip vs full detector to diverge; "
        f"got {divergences} — re-check probe set before lifting the latch"
    )
    # Documented floor for operator reports; do not lower to make CI green.
    assert divergences >= 5, (
        f"measured divergences={divergences} (expected >=5 on #1411 probe set); "
        "update the operator report comment in core/pro_scan_path.py if the "
        "number changed for a real reason — do not weaken the latch"
    )


def test_fail_soft_returns_core_path(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(_cfg):
        raise RuntimeError("simulated tier failure")

    monkeypatch.setattr(
        "core.licensing.runtime_feature_tier.get_runtime_tier_for_features",
        _boom,
    )
    pro, st = resolve_pro_scan_path(_ENT_CFG)
    assert pro is None
    assert st["active"] is False
    assert st["reason"] == "fail_soft"
    assert st["engine"] == "core"


def test_engine_stamps_runtime_prefilter(tmp_path: Path) -> None:
    from core.engine import AuditEngine

    cfg = {
        **_ENT_CFG,
        "targets": [],
        "report": {"output_dir": str(tmp_path / "out")},
        "sqlite_path": str(tmp_path / "audit.db"),
        "scan": {"max_workers": 1},
    }
    engine = AuditEngine(cfg, db_path=str(tmp_path / "audit.db"))
    runtime = cfg.get("_runtime") or {}
    pf = runtime.get("prefilter") or {}
    assert pf.get("name") == "rust_regex_stage"
    assert pf.get("active") is False or pf.get("active") is True
    assert getattr(engine.scanner, "prefilter_status", {}).get("name") == (
        "rust_regex_stage"
    )


def test_scan_manifest_includes_detection_prefilter(tmp_path: Path) -> None:
    man, _md = write_scan_evidence_artifacts(
        output_dir=str(tmp_path),
        session_id="prefilter1411session",
        meta={
            "started_at": "2026-07-30T10:00:00+00:00",
            "finished_at": "2026-07-30T10:01:00+00:00",
            "config_scope_hash": "deadbeef",
        },
        about={"name": "Data Boar", "version": "0.0.0-test"},
        config={
            **_ENT_CFG,
            "targets": [],
            "file_scan": {"sample_limit": 50},
            "_runtime": {
                "prefilter": {
                    "active": False,
                    "name": "ProScanner",
                    "backend": "python",
                    "tier": "enterprise",
                    "reason": "zero_regression_latch",
                    "engine": "core",
                }
            },
        },
        db_rows=[],
        fs_rows=[],
        fail_rows=[],
        report_rows_capped=False,
    )
    loaded = yaml.safe_load(Path(man).read_text(encoding="utf-8"))
    assert "detection_prefilter" in loaded
    assert loaded["detection_prefilter"]["reason"] == "zero_regression_latch"
    assert loaded["detection_prefilter"]["active"] is False


# --- Tests for get_rust_regex_stage_status (--prefilter-status CLI) --- #2178


def test_get_rust_regex_stage_status_no_license() -> None:
    """No license (open mode) -> inactive, tier_below_pro_plus."""
    reset_license_guard_for_tests()
    st = get_rust_regex_stage_status({})
    assert st["active"] is False
    assert st["name"] == "rust_regex_stage"
    assert st["tier"] == "open"
    assert st["reason"] == "tier_below_pro_plus"
    assert st["engine"] == "core"
    assert st["backend"] == "python"


def test_get_rust_regex_stage_status_tier_below_pro_plus() -> None:
    """Tier below pro_plus (std, pro) -> inactive, tier_below_pro_plus."""
    reset_license_guard_for_tests()
    for tier in ("community", "std", "pro"):
        st = get_rust_regex_stage_status(
            {"licensing": {"mode": "open", "effective_tier": tier}}
        )
        assert st["active"] is False, f"tier={tier}"
        assert st["name"] == "rust_regex_stage"
        assert st["tier"] == tier
        assert st["reason"] == "tier_below_pro_plus"
        assert st["engine"] == "core"
        assert st["backend"] == "python"


def test_get_rust_regex_stage_status_tier_ok_no_rust_wheel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tier ok (pro_plus/enterprise/partner) but Rust wheel missing -> inactive, rust_extension_missing."""
    reset_license_guard_for_tests()

    # Mock _rust_installed to return False
    monkeypatch.setattr("core.rust_regex_stage._rust_installed", lambda: False)

    for tier in ("pro_plus", "enterprise", "partner"):
        st = get_rust_regex_stage_status(
            {"licensing": {"mode": "open", "effective_tier": tier}}
        )
        assert st["active"] is False, f"tier={tier}"
        assert st["name"] == "rust_regex_stage"
        assert st["tier"] == tier
        assert st["reason"] == "rust_extension_missing"
        assert st["engine"] == "core"
        assert st["backend"] == "python"
        assert st["rust_accelerator_installed"] is False


def test_d5_12_10_prefilter_status_hint_only_for_rust_extension_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D5.12-10: ``hint`` (not on PyPI + catalog URL) only for rust_extension_missing."""
    from core.extras_runtime import EXTRAS_CATALOG_URL

    reset_license_guard_for_tests()
    monkeypatch.setattr("core.rust_regex_stage._rust_installed", lambda: False)
    st = get_rust_regex_stage_status(
        {"licensing": {"mode": "open", "effective_tier": "pro_plus"}}
    )
    assert st["reason"] == "rust_extension_missing"
    assert "not distributed on PyPI" in st["hint"]
    assert EXTRAS_CATALOG_URL in st["hint"]

    reset_license_guard_for_tests()
    below = get_rust_regex_stage_status(
        {"licensing": {"mode": "open", "effective_tier": "pro"}}
    )
    assert below["reason"] == "tier_below_pro_plus"
    assert "hint" not in below

    reset_license_guard_for_tests()
    monkeypatch.setenv("DATA_BOAR_PREFILTER", "off")
    off = get_rust_regex_stage_status(_ENT_CFG)
    assert off["reason"] == "env_off"
    assert "hint" not in off


def test_get_rust_regex_stage_status_tier_ok_with_rust_wheel() -> None:
    """Tier ok with Rust wheel -> active true, backend=rust, reason=None."""
    pytest.importorskip(
        "boar_fast_filter", reason="Rust wheel not installed; skipping active=true test"
    )
    reset_license_guard_for_tests()
    st = get_rust_regex_stage_status(_ENT_CFG)
    assert st["active"] is True
    assert st["name"] == "rust_regex_stage"
    assert st["tier"] == "enterprise"
    assert st["reason"] is None
    assert st["engine"] == "core"
    assert st["backend"] == "rust"
    assert st["rust_accelerator_installed"] is True
    assert st["accelerated_count"] >= 0


@pytest.mark.parametrize("flag", ("off", "0", "false", " OFF ", "False"))
def test_get_rust_regex_stage_status_env_off(
    monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    """DATA_BOAR_PREFILTER aliases (0/off/false, any case) -> inactive, env_off."""
    reset_license_guard_for_tests()
    monkeypatch.setenv("DATA_BOAR_PREFILTER", flag)
    st = get_rust_regex_stage_status(_ENT_CFG)
    assert st["active"] is False
    assert st["reason"] == "env_off"
    assert st["name"] == "rust_regex_stage"
    assert st["engine"] == "core"
    assert st["tier"] is None


def test_get_rust_regex_stage_status_non_dict_config_fails_closed() -> None:
    """A non-mapping config must not crash; the stage stays inactive."""
    reset_license_guard_for_tests()
    st = get_rust_regex_stage_status("not-a-mapping")  # type: ignore[arg-type]
    assert st["active"] is False
    assert str(st["reason"]).startswith("tier_gate_error")


def test_build_patterns_omits_alphanumeric_cnpj_unless_enabled() -> None:
    default = _build_patterns_from_config({})
    enabled = _build_patterns_from_config(
        {"sensitivity_detection": {"cnpj_alphanumeric": True}}
    )
    assert "LGPD_CNPJ_ALNUM" in DEFAULT_PATTERNS
    assert "LGPD_CNPJ_ALNUM" not in default
    assert "LGPD_CNPJ_ALNUM" in enabled
    assert enabled["LGPD_CNPJ_ALNUM"] == DEFAULT_PATTERNS["LGPD_CNPJ_ALNUM"]


def test_build_patterns_loads_regex_overrides_file_and_files(tmp_path: Path) -> None:
    one = tmp_path / "one.yaml"
    two = tmp_path / "two.yaml"
    one.write_text(
        yaml.dump(
            {
                "regex": [
                    {"name": "HUB_COV_A", "pattern": "aaa[0-9]+", "norm_tag": "A"},
                ]
            }
        ),
        encoding="utf-8",
    )
    two.write_text(
        yaml.dump(
            {
                "regex": [
                    {"name": "HUB_COV_B", "pattern": "bbb[0-9]+", "norm_tag": "B"},
                ]
            }
        ),
        encoding="utf-8",
    )
    from_singular = _build_patterns_from_config({"regex_overrides_file": str(one)})
    assert from_singular["HUB_COV_A"][0] == "aaa[0-9]+"
    from_plural = _build_patterns_from_config(
        {"regex_overrides_files": [str(one), str(two)]}
    )
    assert from_plural["HUB_COV_A"][0] == "aaa[0-9]+"
    assert from_plural["HUB_COV_B"][0] == "bbb[0-9]+"
    # Plural wins when both keys are present (same as the status helper).
    both = _build_patterns_from_config(
        {
            "regex_overrides_files": [str(two)],
            "regex_overrides_file": str(one),
        }
    )
    assert "HUB_COV_B" in both
    assert "HUB_COV_A" not in both
