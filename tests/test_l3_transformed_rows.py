"""L3 transformed_rows producer — grant scope, ephemerality, no-value audit (#1334)."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from core.database import LocalDBManager
from core.sdk.metadata_projection import is_session_token
from core.l3_transformed_rows import (
    CONTAINMENT_NOT_ENFORCED,
    CONTAINMENT_OWNER_ONLY,
    CONTAINMENT_OWNER_PLUS_PRIVILEGED,
    L3_FEATURE,
    SID_BUILTIN_ADMINISTRATORS,
    SID_CREATOR_OWNER,
    SID_NT_AUTHORITY_SYSTEM,
    SID_OWNER_RIGHTS,
    L3ContainmentError,
    L3GrantMissingError,
    L3ScopeError,
    assert_l3_contract,
    build_l3_transformed_rows,
    classify_windows_acl_sids,
    dumps_l3_audit,
    dumps_l3_rows,
    load_grant_file,
    parse_grant_document,
    persist_l3_body,
    resolve_projection_columns,
    verify_owner_containment,
    verify_owner_containment_fd,
)
from core.licensing.errors import FeatureTierBlockedError
from core.licensing.feature_gate import require_feature
from core.licensing.guard import reset_license_guard_for_tests
from core.licensing.tier_features import FEATURE_TIER_MAP, Tier

CELL_A = "l3-synth-cell-alpha"
CELL_B = "l3-synth-cell-beta"
OUT_OF_SCOPE = "criminal_records"


def _seed_target_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE users (email TEXT, cpf TEXT, criminal_records TEXT)")
    conn.execute(
        "INSERT INTO users VALUES (?, ?, ?)",
        (CELL_A, CELL_B, "must-never-be-projected"),
    )
    conn.commit()
    conn.close()


def _seed_session(audit_db: str, *, target_name: str = "lab-sql") -> str:
    sid = "l3-sess-01"
    mgr = LocalDBManager(audit_db)
    try:
        mgr.create_session_record(sid)
        mgr.set_current_session_id(sid)
        mgr.save_finding(
            "database",
            target_name=target_name,
            schema_name="main",
            table_name="users",
            column_name="email",
            sensitivity_level="HIGH",
            pattern_detected="EMAIL",
            norm_tag="LGPD Art. 5(I)",
        )
        mgr.finish_session(sid)
    finally:
        mgr.dispose()
    return sid


def _grant_doc(**overrides: object) -> dict:
    base: dict = {
        "grant_id": "grn-lab-001",
        "target": "lab-sql",
        "table": "users",
        "columns": ["email", "cpf"],
    }
    base.update(overrides)
    return base


def _write_grant(tmp_path: Path, doc: dict) -> Path:
    path = tmp_path / "grant.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _config_yaml(
    tmp_path: Path,
    *,
    target_db: Path,
    audit_db: Path,
    tier: str | None = None,
) -> Path:
    lines = [
        f"sqlite_path: {str(audit_db).replace(chr(92), '/')}",
        "report:",
        f"  output_dir: {str(tmp_path / 'reports').replace(chr(92), '/')}",
        "targets:",
        "  - name: lab-sql",
        "    type: database",
        "    driver: sqlite",
        f"    database: {str(target_db).replace(chr(92), '/')}",
    ]
    if tier is not None:
        lines.extend(
            [
                "licensing:",
                "  mode: open",
                f"  effective_tier: {tier}",
            ]
        )
    cfg = tmp_path / "config.yaml"
    cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cfg


def test_feature_is_paid_not_community() -> None:
    assert FEATURE_TIER_MAP[L3_FEATURE] == Tier.STD
    reset_license_guard_for_tests()
    with pytest.raises(FeatureTierBlockedError):
        require_feature(
            {"licensing": {"mode": "open", "effective_tier": "community"}},
            L3_FEATURE,
        )
    reset_license_guard_for_tests()
    require_feature(
        {"licensing": {"mode": "open", "effective_tier": "std"}},
        L3_FEATURE,
    )
    reset_license_guard_for_tests()


def test_star_and_empty_columns_are_scope_errors() -> None:
    with pytest.raises(L3ScopeError):
        parse_grant_document(_grant_doc(columns=["*"]))
    with pytest.raises(L3ScopeError):
        parse_grant_document(_grant_doc(columns=[]))
    with pytest.raises(L3ScopeError):
        parse_grant_document(_grant_doc(table="*"))


def test_request_column_outside_grant_is_exit_4_shape() -> None:
    grant = parse_grant_document(_grant_doc())
    with pytest.raises(L3ScopeError, match="outside the grant"):
        resolve_projection_columns(grant, [OUT_OF_SCOPE])
    with pytest.raises(L3ScopeError):
        parse_grant_document(_grant_doc(request_columns=["email", OUT_OF_SCOPE]))


def test_missing_grant_file(tmp_path: Path) -> None:
    with pytest.raises(L3GrantMissingError):
        load_grant_file(tmp_path / "nope.json")


def test_projection_skips_out_of_grant_column(tmp_path: Path) -> None:
    target_db = tmp_path / "target.db"
    audit_db = tmp_path / "audit.db"
    _seed_target_db(target_db)
    sid = _seed_session(str(audit_db))
    grant = parse_grant_document(_grant_doc())
    mgr = LocalDBManager(str(audit_db))
    try:
        rows, audit = build_l3_transformed_rows(
            mgr,
            session_id=sid,
            grant=grant,
            config={
                "targets": [
                    {
                        "name": "lab-sql",
                        "type": "database",
                        "driver": "sqlite",
                        "database": str(target_db),
                    }
                ]
            },
            projection_columns=("email", "cpf"),
            max_rows=10,
        )
    finally:
        mgr.dispose()
    values = [r["value"] for r in rows]
    assert CELL_A in values
    assert CELL_B in values
    assert "must-never-be-projected" not in values
    assert audit["grant_id"] == "grn-lab-001"
    assert audit["columns"] == ["email", "cpf"]
    assert audit["row_count"] == 2
    assert audit["scan_session_id"] == sid
    assert "session_id" not in audit
    proj_by_col = {p["column"]: p for p in audit["metadata_plane_projections"]}
    assert proj_by_col["email"]["norm_tag"] == "lgpd_art_5_i"
    assert proj_by_col["cpf"]["norm_tag"] == "grant_scoped"
    for projection in audit["metadata_plane_projections"]:
        assert is_session_token(projection["session_id"])
        assert projection["session_id"] != sid
    assert "value" not in audit
    audit_line = dumps_l3_audit(audit)
    assert CELL_A not in audit_line
    assert CELL_B not in audit_line
    assert_l3_contract(rows)


def test_persist_sets_owner_containment(tmp_path: Path) -> None:
    dest = tmp_path / "out" / "l3.json"
    label = persist_l3_body(dest, "[]\n")
    verified = verify_owner_containment(dest)
    if os.name == "nt":
        assert label in {
            CONTAINMENT_OWNER_ONLY,
            CONTAINMENT_OWNER_PLUS_PRIVILEGED,
        }
        assert verified == label
    else:
        assert label == CONTAINMENT_OWNER_ONLY
        mode = dest.stat().st_mode
        assert mode & (stat.S_IRWXG | stat.S_IRWXO) == 0
        assert verified == CONTAINMENT_OWNER_ONLY


_OWNER_SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
_STRANGER_SID = "S-1-5-21-1111111111-2222222222-3333333333-1002"


def test_windows_sid_classifier_owner_rights_is_owner_not_privileged() -> None:
    label = classify_windows_acl_sids(
        [
            (SID_OWNER_RIGHTS, False),
            (_OWNER_SID, False),
        ],
        _OWNER_SID,
    )
    assert label == CONTAINMENT_OWNER_ONLY
    owner_rights_only = classify_windows_acl_sids(
        [(SID_OWNER_RIGHTS, False)],
        _OWNER_SID,
    )
    assert owner_rights_only == CONTAINMENT_OWNER_ONLY
    label_creator = classify_windows_acl_sids(
        [
            (SID_CREATOR_OWNER, False),
            (_OWNER_SID, False),
        ],
        _OWNER_SID,
    )
    assert label_creator == CONTAINMENT_OWNER_ONLY
    with pytest.raises(L3ContainmentError, match="unprivileged SID"):
        classify_windows_acl_sids(
            [
                (SID_OWNER_RIGHTS, False),
                (_OWNER_SID, False),
                (_STRANGER_SID, False),
            ],
            _OWNER_SID,
        )


def test_windows_sid_classifier_ignores_localized_display_names() -> None:
    """Allowlist is SID-only. Localized icacls names must not change the verdict."""
    en_rows = (
        {
            "sid": SID_NT_AUTHORITY_SYSTEM,
            "display": r"NT AUTHORITY\SYSTEM",
            "inherited": False,
        },
        {
            "sid": SID_BUILTIN_ADMINISTRATORS,
            "display": r"BUILTIN\Administrators",
            "inherited": False,
        },
        {
            "sid": SID_OWNER_RIGHTS,
            "display": "OWNER RIGHTS",
            "inherited": False,
        },
        {"sid": _OWNER_SID, "display": r"WIN-CI\runneradmin", "inherited": False},
    )
    pt_rows = (
        {
            "sid": SID_NT_AUTHORITY_SYSTEM,
            "display": r"NT AUTHORITY\SISTEMA",
            "inherited": False,
        },
        {
            "sid": SID_BUILTIN_ADMINISTRATORS,
            "display": r"BUILTIN\Administradores",
            "inherited": False,
        },
        {
            "sid": SID_OWNER_RIGHTS,
            "display": "DIREITOS DO PROPRIETÁRIO",
            "inherited": False,
        },
        {"sid": _OWNER_SID, "display": r"WIN-CI\usuario", "inherited": False},
    )
    assert [r["display"] for r in en_rows] != [r["display"] for r in pt_rows]

    def _aces(rows: tuple[dict[str, object], ...]) -> list[tuple[str, bool]]:
        return [(str(r["sid"]), bool(r["inherited"])) for r in rows]

    assert classify_windows_acl_sids(_aces(en_rows), _OWNER_SID) == (
        CONTAINMENT_OWNER_PLUS_PRIVILEGED
    )
    assert classify_windows_acl_sids(_aces(pt_rows), _OWNER_SID) == (
        CONTAINMENT_OWNER_PLUS_PRIVILEGED
    )


def test_windows_sid_classifier_rejects_inherited() -> None:
    with pytest.raises(L3ContainmentError, match="inherited ACE"):
        classify_windows_acl_sids(
            [
                ("S-1-5-32-545", True),
                (_OWNER_SID, False),
            ],
            _OWNER_SID,
        )


def test_windows_acl_snapshot_fail_closed_when_sid_json_unparseable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Translate/JSON failure stays exit-5 class. Never fall back to display names."""

    def _fake_ps(_script: str, **_kwargs: object) -> str:
        return "NT AUTHORITY\\SISTEMA\nOWNER RIGHTS"

    monkeypatch.setattr("core.l3_transformed_rows._run_powershell", _fake_ps)
    from core.l3_transformed_rows import _windows_acl_sid_snapshot

    with pytest.raises(L3ContainmentError, match="not parseable"):
        _windows_acl_sid_snapshot(tmp_path / "l3.json")


def test_persist_fail_closed_unlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "l3.json"
    payload = "L3-RAW-MUST-NOT-LAND\n"

    def boom(_fd: int) -> str:
        raise L3ContainmentError("simulated containment failure")

    monkeypatch.setattr("core.l3_transformed_rows.verify_owner_containment_fd", boom)
    with pytest.raises(L3ContainmentError, match="simulated"):
        persist_l3_body(dest, payload)
    assert not dest.exists()
    leftovers = list(tmp_path.glob("*l3persist*")) + list(tmp_path.glob(".*l3persist*"))
    for leftover in leftovers:
        assert payload not in leftover.read_text(encoding="utf-8")


def test_persist_allow_unprotected_keeps_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "l3.json"

    def boom(_fd: int) -> str:
        raise L3ContainmentError("simulated containment failure")

    monkeypatch.setattr("core.l3_transformed_rows.verify_owner_containment_fd", boom)
    label = persist_l3_body(dest, "[]\n", allow_unprotected=True)
    assert dest.is_file()
    assert dest.read_text(encoding="utf-8") == "[]\n"
    assert label == CONTAINMENT_NOT_ENFORCED


def test_persist_refuses_foreign_owner_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "l3.json"
    dest.write_text("FOREIGN-OWNER-BYTES", encoding="utf-8")
    payload = "L3-RAW-MUST-NOT-LAND\n"
    if os.name == "nt":
        monkeypatch.setattr(
            "core.l3_transformed_rows._windows_path_owner_sid",
            lambda _path: _STRANGER_SID,
        )
        monkeypatch.setattr(
            "core.l3_transformed_rows._windows_current_user_sid",
            lambda: _OWNER_SID,
        )
    else:
        foreign_uid = os.lstat(dest).st_uid + 1
        monkeypatch.setattr(os, "getuid", lambda: foreign_uid)
    with pytest.raises(L3ContainmentError, match="not owned"):
        persist_l3_body(dest, payload)
    assert dest.read_text(encoding="utf-8") == "FOREIGN-OWNER-BYTES"


def test_persist_refuses_symlink_destination(tmp_path: Path) -> None:
    target = tmp_path / "real.json"
    target.write_text("SYMLINK-TARGET", encoding="utf-8")
    dest = tmp_path / "l3.json"
    dest.symlink_to(target)
    payload = "L3-RAW-MUST-NOT-LAND\n"
    with pytest.raises(L3ContainmentError, match="symlink"):
        persist_l3_body(dest, payload)
    assert dest.is_symlink()
    assert target.read_text(encoding="utf-8") == "SYMLINK-TARGET"


def test_persist_unlink_failure_after_containment_fail_is_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "l3.json"
    payload = "L3-RAW-MUST-NOT-LAND\n"

    def boom(_fd: int) -> str:
        raise L3ContainmentError("simulated containment failure")

    monkeypatch.setattr("core.l3_transformed_rows.verify_owner_containment_fd", boom)

    def unlink_denied(path: str | os.PathLike[str]) -> None:
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(os, "unlink", unlink_denied)
    with pytest.raises(L3ContainmentError, match="failed to remove uncommitted"):
        persist_l3_body(dest, payload)
    assert (not dest.exists()) or dest.read_text(encoding="utf-8") != payload
    for leftover in tmp_path.iterdir():
        if leftover.is_file() and not leftover.is_symlink():
            assert payload not in leftover.read_text(encoding="utf-8")


def test_persist_verify_happens_on_fd_before_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "l3.json"
    seen: list[int] = []

    real = verify_owner_containment_fd

    def wrapped(fd: int) -> str:
        seen.append(fd)
        st = os.fstat(fd)
        assert st.st_size == 0
        return real(fd)

    monkeypatch.setattr("core.l3_transformed_rows.verify_owner_containment_fd", wrapped)
    label = persist_l3_body(dest, "[]\n")
    assert seen
    assert dest.read_text(encoding="utf-8") == "[]\n"
    if os.name == "nt":
        assert label in {
            CONTAINMENT_OWNER_ONLY,
            CONTAINMENT_OWNER_PLUS_PRIVILEGED,
        }
    else:
        assert label == CONTAINMENT_OWNER_ONLY


def test_cli_stdout_ephemeral_and_audit_has_no_cells(tmp_path: Path) -> None:
    target_db = tmp_path / "target.db"
    audit_db = tmp_path / "audit.db"
    _seed_target_db(target_db)
    sid = _seed_session(str(audit_db))
    grant_path = _write_grant(tmp_path, _grant_doc())
    cfg = _config_yaml(tmp_path, target_db=target_db, audit_db=audit_db)
    repo = Path(__file__).resolve().parents[1]
    surprise = tmp_path / "should-not-exist.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--config",
            str(cfg),
            "--export-l3",
            sid,
            "--l3-grant",
            str(grant_path),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert isinstance(payload, list)
    assert {row["value"] for row in payload} == {CELL_A, CELL_B}
    assert not surprise.exists()
    assert CELL_A not in proc.stderr
    assert CELL_B not in proc.stderr
    audit = json.loads(proc.stderr.strip().splitlines()[-1])
    assert audit["event"] == "l3_export_audit"
    assert audit["row_count"] == 2
    assert audit["persisted"] is False
    assert "value" not in audit


def test_cli_persist_requires_flag(tmp_path: Path) -> None:
    target_db = tmp_path / "target.db"
    audit_db = tmp_path / "audit.db"
    _seed_target_db(target_db)
    sid = _seed_session(str(audit_db))
    grant_path = _write_grant(tmp_path, _grant_doc())
    cfg = _config_yaml(tmp_path, target_db=target_db, audit_db=audit_db)
    dest = tmp_path / "explicit-l3.json"
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--config",
            str(cfg),
            "--export-l3",
            sid,
            "--l3-grant",
            str(grant_path),
            "--l3-persist",
            str(dest),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert dest.is_file()
    payload = json.loads(dest.read_text(encoding="utf-8"))
    assert {row["value"] for row in payload} == {CELL_A, CELL_B}
    audit = json.loads(proc.stderr.strip().splitlines()[-1])
    assert audit["persisted"] is True
    assert audit["containment"] in {
        CONTAINMENT_OWNER_ONLY,
        CONTAINMENT_OWNER_PLUS_PRIVILEGED,
    }
    assert CELL_A not in proc.stderr


def test_cli_column_outside_grant_exit_4(tmp_path: Path) -> None:
    target_db = tmp_path / "target.db"
    audit_db = tmp_path / "audit.db"
    _seed_target_db(target_db)
    sid = _seed_session(str(audit_db))
    grant_path = _write_grant(tmp_path, _grant_doc())
    cfg = _config_yaml(tmp_path, target_db=target_db, audit_db=audit_db)
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--config",
            str(cfg),
            "--export-l3",
            sid,
            "--l3-grant",
            str(grant_path),
            "--l3-column",
            OUT_OF_SCOPE,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 4, proc.stderr
    assert CELL_A not in proc.stdout
    assert "must-never-be-projected" not in proc.stdout


def test_cli_missing_grant_exit_3(tmp_path: Path) -> None:
    audit_db = tmp_path / "audit.db"
    sid = _seed_session(str(audit_db))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"sqlite_path: {str(audit_db).replace(chr(92), '/')}\n"
        "targets: []\n"
        "report:\n  output_dir: reports\n",
        encoding="utf-8",
    )
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--config",
            str(cfg),
            "--export-l3",
            sid,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 3, proc.stderr


def test_cli_community_tier_exit_3(tmp_path: Path) -> None:
    target_db = tmp_path / "target.db"
    audit_db = tmp_path / "audit.db"
    _seed_target_db(target_db)
    sid = _seed_session(str(audit_db))
    grant_path = _write_grant(tmp_path, _grant_doc())
    cfg = _config_yaml(
        tmp_path, target_db=target_db, audit_db=audit_db, tier="community"
    )
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--config",
            str(cfg),
            "--export-l3",
            sid,
            "--l3-grant",
            str(grant_path),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 3, proc.stderr
    assert CELL_A not in proc.stdout


def test_dumps_l3_audit_refuses_value_key() -> None:
    with pytest.raises(Exception, match="value"):
        dumps_l3_audit({"event": "x", "value": CELL_A})
    dumps_l3_rows([])
