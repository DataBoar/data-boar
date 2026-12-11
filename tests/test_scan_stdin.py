"""Pre-LLM text/stream scan — stdin and API endpoint for finding classes only (#2490)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import os
from pathlib import Path

from fastapi.testclient import TestClient

import api.routes as routes

# Synthetic CPF for testing (valid format, no real person)
SYNTHETIC_CPF = "123.456.789-00"
SYNTHETIC_EMAIL = "test@example.com"
SYNTHETIC_PHONE = "11 98765-4321"


def _make_client_with_config(config_yaml: str) -> tuple[TestClient, dict]:
    """Create a TestClient with the given config."""
    tmpdir = tempfile.mkdtemp()
    config_path = os.path.join(tmpdir, "config.yaml")
    with open(config_path, "w") as f:
        f.write(config_yaml.format(tmpdir=tmpdir))

    original_config_path = routes._config_path
    original_config = routes._config
    original_engine = routes._audit_engine
    routes._config_path = config_path
    routes._config = None
    routes._audit_engine = None
    client = TestClient(routes.app)
    return client, {
        "original_config_path": original_config_path,
        "original_config": original_config,
        "original_engine": original_engine,
    }


def _restore_routes(state: dict) -> None:
    routes._config_path = state["original_config_path"]
    routes._config = state["original_config"]
    routes._audit_engine = state["original_engine"]


def test_scan_stdin_cli_returns_only_finding_classes_not_values() -> None:
    """CLI --scan-stdin reads stdin, returns JSON with finding classes (never values)."""
    repo = Path(__file__).resolve().parents[1]

    # Test with synthetic PII
    input_text = f"CPF: {SYNTHETIC_CPF}, Email: {SYNTHETIC_EMAIL}"
    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--scan-stdin",
        ],
        input=input_text,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"

    result = json.loads(proc.stdout)
    assert isinstance(result, dict)
    assert "findings" in result
    assert isinstance(result["findings"], list)

    # Never include the matched values
    result_str = json.dumps(result)
    assert SYNTHETIC_CPF not in result_str
    assert SYNTHETIC_EMAIL not in result_str


def test_scan_stdin_cli_empty_input_returns_findings_array() -> None:
    """Empty input returns empty findings array."""
    repo = Path(__file__).resolve().parents[1]

    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--scan-stdin",
        ],
        input="",
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"

    result = json.loads(proc.stdout)
    assert result == {"findings": []}


def test_scan_stdin_cli_oversize_input_rejected() -> None:
    """Oversize input is rejected with appropriate error."""
    repo = Path(__file__).resolve().parents[1]

    # Generate oversize input (> 10MB)
    oversize_input = "x" * (11 * 1024 * 1024)

    proc = subprocess.run(
        [
            sys.executable,
            str(repo / "main.py"),
            "--scan-stdin",
        ],
        input=oversize_input,
        capture_output=True,
        text=True,
        timeout=30,
    )
    # Should fail with appropriate exit code
    assert proc.returncode in (1, 2, 3), f"stderr: {proc.stderr}"


def test_scan_text_api_unauthenticated_returns_401() -> None:
    """Unauthenticated POST /scan-text returns 401 (same as /scan)."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        # Without auth header
        r = client.post("/scan-text", json={"text": f"CPF: {SYNTHETIC_CPF}"})
        assert r.status_code == 401, f"Expected 401, got {r.status_code}: {r.text}"
        assert "Missing or invalid API key" in r.json().get("detail", "")
    finally:
        _restore_routes(state)


def test_scan_text_api_authenticated_returns_finding_classes_not_values() -> None:
    """Authenticated POST /scan-text returns 200 with only categories and counts (no values)."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        headers = {"X-API-Key": "test-key-123"}
        r = client.post(
            "/scan-text",
            json={"text": f"CPF: {SYNTHETIC_CPF}, Email: {SYNTHETIC_EMAIL}"},
            headers=headers,
        )
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        result = r.json()
        assert isinstance(result, dict)
        assert "findings" in result
        assert isinstance(result["findings"], list)
        # Never include the matched values
        result_str = json.dumps(result)
        assert SYNTHETIC_CPF not in result_str
        assert SYNTHETIC_EMAIL not in result_str
        # Check finding structure
        for finding in result["findings"]:
            assert "category" in finding
            assert "count" in finding
            assert isinstance(finding["count"], int)
    finally:
        _restore_routes(state)


def test_scan_text_api_authenticated_empty_returns_findings_array() -> None:
    """Authenticated POST /scan-text with empty text returns {"findings": []}."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        headers = {"X-API-Key": "test-key-123"}
        r = client.post("/scan-text", json={"text": ""}, headers=headers)
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        result = r.json()
        assert result == {"findings": []}
    finally:
        _restore_routes(state)


def test_scan_text_api_authenticated_oversize_returns_413() -> None:
    """Authenticated POST /scan-text with oversize input returns exactly 413."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        headers = {"X-API-Key": "test-key-123"}
        oversize_text = "x" * (11 * 1024 * 1024)
        r = client.post("/scan-text", json={"text": oversize_text}, headers=headers)
        assert r.status_code == 413, f"Expected 413, got {r.status_code}: {r.text}"
        # Accept both middleware 413 (string detail) and custom 413 (object detail)
        detail = r.json().get("detail")
        if isinstance(detail, dict):
            assert detail.get("error") == "payload_too_large"
            assert detail.get("max_size") == 10 * 1024 * 1024
        else:
            # Middleware 413 format
            assert "too large" in str(detail).lower()
    finally:
        _restore_routes(state)


def test_scan_text_api_disabled_returns_404() -> None:
    """POST /scan-text returns 404 when api.scan_text is false (default)."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: false
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        r = client.post("/scan-text", json={"text": "test"})
        assert r.status_code == 404, f"Expected 404, got {r.status_code}: {r.text}"
        assert "not enabled" in r.json().get("detail", "")
    finally:
        _restore_routes(state)


def test_scan_text_api_accepts_body_between_1mb_and_10mb() -> None:
    """POST /scan-text accepts a body between 1 MB and 10 MB (per-path override)."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        headers = {"X-API-Key": "test-key-123"}

        # Body ~1.2 MB (1.2 * 1024 * 1024 chars)
        text_1_2mb = "x" * (int(1.2 * 1024 * 1024))
        r = client.post("/scan-text", json={"text": text_1_2mb}, headers=headers)
        assert r.status_code == 200, (
            f"Expected 200 for 1.2 MB body, got {r.status_code}: {r.text}"
        )

        # Result should contain findings only, never matched values
        result = r.json()
        assert isinstance(result, dict)
        assert "findings" in result
        assert isinstance(result["findings"], list)
        for finding in result["findings"]:
            assert "category" in finding
            assert "count" in finding
            assert isinstance(finding["count"], int)
    finally:
        _restore_routes(state)


def test_scan_text_api_rejects_body_above_10mb_content_length() -> None:
    """POST /scan-text with Content-Length above 10 MiB returns 413."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        headers = {"X-API-Key": "test-key-123"}
        oversize_text = "x" * (11 * 1024 * 1024)
        r = client.post("/scan-text", json={"text": oversize_text}, headers=headers)
        assert r.status_code == 413, (
            f"Expected 413 for 11 MB body, got {r.status_code}: {r.text}"
        )
        detail = r.json().get("detail")
        # Accept both middleware 413 (string) and custom 413 (object)
        if isinstance(detail, dict):
            assert detail.get("error") == "payload_too_large"
            assert detail.get("max_size") == 10 * 1024 * 1024
        else:
            assert "too large" in str(detail).lower()
    finally:
        _restore_routes(state)


def test_scan_text_api_rejects_streamed_body_above_10mb() -> None:
    """POST /scan-text with streamed body above 10 MiB returns 413."""
    config_yaml = """targets: []
report:
  output_dir: {tmpdir}
api:
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
"""
    client, state = _make_client_with_config(config_yaml)
    try:
        headers = {"X-API-Key": "test-key-123"}

        def _chunks():
            # Stream chunks that total > 10 MB
            chunk_size = 2 * 1024 * 1024  # 2 MB chunks
            for _ in range(6):  # 6 * 2 MB = 12 MB > 10 MB
                yield json.dumps({"text": "x" * chunk_size}).encode("utf-8")

        r = client.post("/scan-text", content=_chunks(), headers=headers)
        assert r.status_code == 413, (
            f"Expected 413 for streamed 12 MB, got {r.status_code}: {r.text}"
        )
        detail = r.json().get("detail")
        if isinstance(detail, dict):
            assert detail.get("error") == "payload_too_large"
            assert detail.get("max_size") == 10 * 1024 * 1024
        else:
            assert "too large" in str(detail).lower()
    finally:
        _restore_routes(state)


def test_scan_text_rate_limit_returns_429_when_exceeded() -> None:
    """POST /scan-text returns 429 when rate limit for 'scan_text' source is exceeded.

    Uses the dedicated in-memory limiter (scan_text_per_minute), independent of
    scan sessions and DB-backed rate limiting.
    """
    import tempfile
    import os

    tmpdir = tempfile.mkdtemp()
    config_path = os.path.join(tmpdir, "config.yaml")
    with open(config_path, "w") as f:
        f.write(
            f"""targets: []
report:
  output_dir: {tmpdir}
api:
  port: 8088
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
scan:
  max_workers: 1
rate_limit:
  enabled: true
  scan_text_per_minute: 5
"""
        )

    original_config_path = routes._config_path
    original_config = routes._config
    original_engine = routes._audit_engine
    routes._config_path = config_path
    routes._config = None
    routes._audit_engine = None
    # Reset the rate limiter for this test
    routes._reset_scan_text_rate_limiter_for_test()
    client = TestClient(routes.app)
    headers = {"X-API-Key": "test-key-123"}

    try:
        # Make 5 requests (limit is 5 per minute)
        for i in range(5):
            r = client.post("/scan-text", json={"text": "test"}, headers=headers)
            assert r.status_code == 200, (
                f"Request {i + 1} should succeed, got {r.status_code}: {r.text}"
            )

        # The 6th request should be rate limited
        r = client.post("/scan-text", json={"text": "test"}, headers=headers)
        assert r.status_code == 429, f"Expected 429, got {r.status_code}: {r.text}"
        data = r.json()
        detail = data.get("detail")
        if isinstance(detail, dict):
            assert detail.get("error") == "rate_limited"
            assert detail.get("source") == "scan_text"
    finally:
        routes._config_path = original_config_path
        routes._config = original_config
        routes._audit_engine = original_engine


def test_scan_text_not_blocked_by_audit_in_progress() -> None:
    """POST /scan-text is not blocked when an audit is in progress.

    The in-memory rate limiter for /scan-text is independent of the
    DB-backed scan session rate limiter. An ongoing audit should not
    cause /scan-text to return 429.
    """
    import tempfile
    import os

    tmpdir = tempfile.mkdtemp()
    config_path = os.path.join(tmpdir, "config.yaml")
    with open(config_path, "w") as f:
        f.write(
            f"""targets: []
report:
  output_dir: {tmpdir}
api:
  port: 8088
  scan_text: true
  require_api_key: true
  api_key: test-key-123
sqlite_path: {tmpdir}/audit_results.db
scan:
  max_workers: 1
"""
        )

    original_config_path = routes._config_path
    original_config = routes._config
    original_engine = routes._audit_engine
    routes._config_path = config_path
    routes._config = None
    routes._audit_engine = None
    # Reset the rate limiter for this test
    routes._reset_scan_text_rate_limiter_for_test()
    client = TestClient(routes.app)
    headers = {"X-API-Key": "test-key-123"}

    try:
        # Create a running scan session (simulate audit in progress)
        engine = routes._get_engine()
        mgr = engine.db_manager
        mgr.set_current_session_id("running-scan-session")
        mgr.create_session_record("running-scan-session")

        # /scan-text should still work (not blocked by the running scan)
        r = client.post("/scan-text", json={"text": "test"}, headers=headers)
        assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text}"
        result = r.json()
        assert "findings" in result
    finally:
        routes._config_path = original_config_path
        routes._config = original_config
        routes._audit_engine = original_engine


def test_scan_text_30_requests_rate_limited_no_sessions() -> None:
    """POST /scan-text rate limited after 30 requests with NO scan sessions.

    The in-memory limiter for /scan-text defaults to 30 RPM and is
    independent of DB-backed scan session rate limiting. With no
    scan sessions in the DB, 30 requests succeed and the 31st gets 429.
    """
    import tempfile
    import os

    tmpdir = tempfile.mkdtemp()
    config_path = os.path.join(tmpdir, "config.yaml")
    with open(config_path, "w") as f:
        f.write(
            f"""targets: []
report:
  output_dir: {tmpdir}
api:
  port: 8088
  scan_text: true
  require_api_key: true
  api_key: test-key-123
  rate_limit:
    enabled: true
    scan_text_per_minute: 30
sqlite_path: {tmpdir}/audit_results.db
scan:
  max_workers: 1
"""
        )

    original_config_path = routes._config_path
    original_config = routes._config
    original_engine = routes._audit_engine
    routes._config_path = config_path
    routes._config = None
    routes._audit_engine = None
    # Reset the rate limiter for this test
    routes._reset_scan_text_rate_limiter_for_test()
    client = TestClient(routes.app)
    headers = {"X-API-Key": "test-key-123"}

    try:
        # Make 30 requests (limit is 30 per minute)
        for i in range(30):
            r = client.post("/scan-text", json={"text": "test"}, headers=headers)
            assert r.status_code == 200, (
                f"Request {i + 1} should succeed, got {r.status_code}: {r.text}"
            )

        # The 31st request should be rate limited
        r = client.post("/scan-text", json={"text": "test"}, headers=headers)
        assert r.status_code == 429, f"Expected 429, got {r.status_code}: {r.text}"
        data = r.json()
        detail = data.get("detail")
        if isinstance(detail, dict):
            assert detail.get("error") == "rate_limited"
            assert detail.get("source") == "scan_text"
    finally:
        routes._config_path = original_config_path
        routes._config = original_config
        routes._audit_engine = original_engine
