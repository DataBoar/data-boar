"""
Tests for the findings export endpoints (unified JSON + CSV).

Endpoints under test:
  GET /findings              → latest session findings as JSON
  GET /findings/csv          → latest session findings as CSV download
  GET /findings/{session_id} → specific session findings as JSON
  GET /findings/{session_id}/csv → specific session findings as CSV download

The tests use the ``api.routes`` TestClient pattern established in
``tests/test_api_scan.py`` with a minimal config + tmp SQLite DB.
Phase 1 identity fields (``source_mtime_ns``, ``source_size``,
``content_fingerprint``) must appear in the response (Phase 1, ADR-0051).
"""

import csv
import html
import io
import re

import pytest

from fastapi.testclient import TestClient


def _make_config_and_client(tmp_path, targets=None):
    """Create a minimal config.yaml and return a TestClient + engine reset context."""
    import api.routes as routes

    out_dir = str(tmp_path).replace("\\", "/")
    config_yaml = f"""targets: {targets or []}
file_scan:
  extensions: [.txt]
  recursive: true
  scan_sqlite_as_db: false
  sample_limit: 2
report:
  output_dir: {out_dir}
api:
  port: 8088
sqlite_path: {out_dir}/audit_results.db
scan:
  max_workers: 1
"""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(config_yaml, encoding="utf-8")

    original_config_path = routes._config_path
    original_config = routes._config
    original_engine = routes._audit_engine
    routes._config_path = str(config_path)
    routes._config = None
    routes._audit_engine = None

    app = routes.app
    client = TestClient(app)
    return client, routes, original_config_path, original_config, original_engine


def test_get_findings_no_sessions_returns_404(tmp_path):
    """GET /findings returns 404 when no scans have been run yet."""
    client, routes, ocp, oc, oe = _make_config_and_client(tmp_path)
    try:
        resp = client.get("/findings")
        assert resp.status_code == 404
    finally:
        routes._config_path = ocp
        routes._config = oc
        routes._audit_engine = oe


def test_get_findings_csv_no_sessions_returns_404(tmp_path):
    """GET /findings/csv returns 404 when no scans have been run yet."""
    client, routes, ocp, oc, oe = _make_config_and_client(tmp_path)
    try:
        resp = client.get("/findings/csv")
        assert resp.status_code == 404
    finally:
        routes._config_path = ocp
        routes._config = oc
        routes._audit_engine = oe


def test_get_findings_after_scan_returns_json(tmp_path):
    """After a scan, GET /findings returns JSON with expected keys and Phase 1 fields."""
    client, routes, ocp, oc, oe = _make_config_and_client(tmp_path)
    try:
        scan_resp = client.post("/scan", json={})
        assert scan_resp.status_code == 200
        session_id = scan_resp.json().get("session_id")
        assert session_id

        resp = client.get("/findings")
        assert resp.status_code == 200
        body = resp.json()
        assert "session_id" in body
        assert "count" in body
        assert isinstance(body.get("findings"), list)
        assert body["count"] == len(body["findings"])

        for item in body["findings"]:
            # Unified schema: required keys present
            assert "source_type" in item
            assert item["source_type"] in {"filesystem", "database"}
            assert "sensitivity_level" in item
            assert "pattern_detected" in item
            # Phase 1 identity fields must be present as keys (may be None if no findings)
            assert "source_mtime_ns" in item
            assert "source_size" in item
            assert "content_fingerprint" in item
    finally:
        routes._config_path = ocp
        routes._config = oc
        routes._audit_engine = oe


def test_get_findings_by_session_json(tmp_path):
    """GET /findings/{session_id} returns unified JSON for that session."""
    client, routes, ocp, oc, oe = _make_config_and_client(tmp_path)
    try:
        scan_resp = client.post("/scan", json={})
        assert scan_resp.status_code == 200
        session_id = scan_resp.json().get("session_id")

        resp = client.get(f"/findings/{session_id}")
        # May be 200 (findings exist) or 404 (no findings for empty scan).
        # With targets=[] the scan produces no findings → 404.
        assert resp.status_code in {200, 404}
        if resp.status_code == 200:
            body = resp.json()
            assert body.get("session_id") == session_id
            assert isinstance(body.get("findings"), list)
    finally:
        routes._config_path = ocp
        routes._config = oc
        routes._audit_engine = oe


def test_get_findings_csv_content_type(tmp_path):
    """GET /findings/csv (after scan) has text/csv content-type and valid CSV header."""
    client, routes, ocp, oc, oe = _make_config_and_client(tmp_path)
    try:
        scan_resp = client.post("/scan", json={})
        assert scan_resp.status_code == 200

        resp = client.get("/findings/csv")
        if resp.status_code == 404:
            return  # Empty scan, acceptable
        assert resp.status_code == 200
        assert "text/csv" in resp.headers.get("content-type", "")
        assert "attachment" in resp.headers.get("content-disposition", "")

        reader = csv.DictReader(io.StringIO(resp.text))
        header = reader.fieldnames or []
        # Phase 1 identity fields must be in CSV header
        assert "source_mtime_ns" in header
        assert "source_size" in header
        assert "content_fingerprint" in header
        assert "sensitivity_level" in header
        assert "source_type" in header
    finally:
        routes._config_path = ocp
        routes._config = oc
        routes._audit_engine = oe


def test_get_findings_by_session_csv_content_type(tmp_path):
    """GET /findings/{session_id}/csv has text/csv content-type and valid CSV structure."""
    client, routes, ocp, oc, oe = _make_config_and_client(tmp_path)
    try:
        scan_resp = client.post("/scan", json={})
        assert scan_resp.status_code == 200
        session_id = scan_resp.json().get("session_id")

        resp = client.get(f"/findings/{session_id}/csv")
        assert resp.status_code == 200
        assert "text/csv" in resp.headers.get("content-type", "")
        assert "attachment" in resp.headers.get("content-disposition", "")
        assert session_id[:10] in resp.headers.get("content-disposition", "")

        reader = csv.DictReader(io.StringIO(resp.text))
        header = reader.fieldnames or []
        assert "source_mtime_ns" in header
        assert "source_size" in header
        assert "content_fingerprint" in header
    finally:
        routes._config_path = ocp
        routes._config = oc
        routes._audit_engine = oe


def test_get_findings_invalid_session_returns_validation_error(tmp_path):
    """GET /findings/{session_id} with invalid session_id returns 4xx."""
    client, routes, ocp, oc, oe = _make_config_and_client(tmp_path)
    try:
        # A path traversal attempt should be rejected by _validate_session_id
        resp = client.get("/findings/../etc/passwd")
        assert resp.status_code in {400, 404, 422}
    finally:
        routes._config_path = ocp
        routes._config = oc
        routes._audit_engine = oe


def test_build_findings_csv_sanitizes_formula_prefixes() -> None:
    """CSV export must neutralize formula-leading cells (parity with XLSX #547 / #1723)."""
    from api.routes import _FINDINGS_UNIFIED_FIELDS, _build_findings_csv

    payload = 'HYPERLINK("http://evil.example","x")'
    row = dict.fromkeys(_FINDINGS_UNIFIED_FIELDS)
    row["file_name"] = f"={payload}"
    row["table_name"] = "+cmd"
    row["column_name"] = "@SUM(A1)"
    row["path"] = "-1+1"
    csv_text = _build_findings_csv([row])
    reader = csv.DictReader(io.StringIO(csv_text))
    out = next(reader)
    assert out["file_name"] == f"'={payload}"
    assert out["table_name"] == "'+cmd"
    assert out["column_name"] == "'@SUM(A1)"
    assert out["path"] == "'-1+1"


@pytest.fixture
def routes_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    """Snapshot the module globals the helper replaces; pytest puts them back."""
    import api.routes as routes

    for name in ("_config_path", "_config", "_audit_engine"):
        monkeypatch.setattr(routes, name, getattr(routes, name))


def _seed_origin_sessions(db_path: str) -> tuple[str, str]:
    """An old session with no origin record, then a newer one with a registered target."""
    from core.database import LocalDBManager

    mgr = LocalDBManager(db_path)
    try:
        for sid, register in (("dt82_old_session", False), ("dt82_new_session", True)):
            mgr.create_session_record(sid)
            mgr.set_current_session_id(sid)
            if register:
                mgr.record_target_origin("m365", "sharepoint_online")
            mgr.save_finding(
                "filesystem",
                target_name="m365",
                path="onedrive:users/u1",
                file_name="ficha.txt",
                data_type="txt",
                sensitivity_level="HIGH",
                pattern_detected="CPF",
                norm_tag="LGPD Art. 5",
            )
            mgr.finish_session(sid)
    finally:
        mgr.dispose()
    return "dt82_old_session", "dt82_new_session"


def test_DT8_2_10_findings_routes_carry_origin_or_null(tmp_path, routes_restored):
    """DT8.2-10: the four /findings routes end with the three origin fields: filled
    for a registered target, null (empty in CSV) for a session with no record."""
    origin_fields = ["connector_type", "connector_family", "connector_label"]
    filled = ["sharepoint_online", "cloud", "Microsoft 365"]
    client, _routes, _ocp, _oc, _oe = _make_config_and_client(tmp_path)
    old_sid, new_sid = _seed_origin_sessions(str(tmp_path / "audit_results.db"))
    for url, expected in (
        ("/findings", filled),
        (f"/findings/{new_sid}", filled),
        (f"/findings/{old_sid}", [None, None, None]),
    ):
        resp = client.get(url)
        assert resp.status_code == 200, (url, resp.text)
        items = resp.json()["findings"]
        assert items, url
        for item in items:
            assert list(item)[-3:] == origin_fields, url
            assert [item[k] for k in origin_fields] == expected, url
    for url, expected in (
        ("/findings/csv", filled),
        (f"/findings/{new_sid}/csv", filled),
        (f"/findings/{old_sid}/csv", ["", "", ""]),
    ):
        resp = client.get(url)
        assert resp.status_code == 200, (url, resp.text)
        rows = list(csv.reader(io.StringIO(resp.text)))
        assert rows[0][-3:] == origin_fields, url
        assert len(rows) > 1, url
        for row in rows[1:]:
            assert row[-3:] == expected, url


def _cells(row: str) -> list[str]:
    return [c.strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]


@pytest.mark.parametrize(
    ("slug", "technician", "header", "db"),
    [
        ("en", "Technician / Operator", "Sources", "DB findings"),
        ("pt-br", "Técnico / operador", "Origens", "Achados BD"),
    ],
)
def test_DT8_2_16_reports_page_shows_origins_column(
    tmp_path, routes_restored, slug, technician, header, db
):
    """DT8.2-16: /reports shows the new header between technician and DB findings,
    "Microsoft 365" on the registered session and an em dash on the old one."""
    client, _routes, _ocp, _oc, _oe = _make_config_and_client(tmp_path)
    old_sid, new_sid = _seed_origin_sessions(str(tmp_path / "audit_results.db"))
    resp = client.get(f"/{slug}/reports")
    assert resp.status_code == 200, resp.text
    page = html.unescape(resp.text)
    heads = [h.strip() for h in re.findall(r"<th[^>]*>(.*?)</th>", page, re.S)]
    assert header in heads, heads
    at = heads.index(header)
    assert heads[at - 1] == technician and heads[at + 1] == db, heads
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S)
    new_row = next(r for r in rows if new_sid in r)
    old_row = next(r for r in rows if old_sid in r)
    assert _cells(new_row)[at] == "Microsoft 365", _cells(new_row)
    assert _cells(old_row)[at] == "\u2014", _cells(old_row)
