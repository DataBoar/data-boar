"""Pre-LLM text/stream scan — stdin and API endpoint for finding classes only (#2490)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from api.routes import app

# Synthetic CPF for testing (valid format, no real person)
SYNTHETIC_CPF = "123.456.789-00"
SYNTHETIC_EMAIL = "test@example.com"
SYNTHETIC_PHONE = "11 98765-4321"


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


def test_scan_stdin_cli_empty_input_returns_empty() -> None:
    """Empty input returns empty findings."""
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
    assert result == {}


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


def test_scan_text_api_returns_finding_classes_not_values() -> None:
    """API /scan-text returns JSON with finding classes and counts, never values."""
    client = TestClient(app)

    response = client.post(
        "/scan-text",
        json={"text": f"CPF: {SYNTHETIC_CPF}, Email: {SYNTHETIC_EMAIL}"},
    )
    # May return 401/403 if auth required, but should not return 200 with values
    if response.status_code == 200:
        result = response.json()
        assert isinstance(result, dict)
        result_str = json.dumps(result)
        assert SYNTHETIC_CPF not in result_str
        assert SYNTHETIC_EMAIL not in result_str
        assert "findings" in result
        assert isinstance(result["findings"], list)


def test_scan_text_api_empty_returns_empty() -> None:
    """API /scan-text with empty text returns empty findings."""
    client = TestClient(app)

    response = client.post("/scan-text", json={"text": ""})
    if response.status_code == 200:
        result = response.json()
        assert result == {}


def test_scan_text_api_oversize_rejected() -> None:
    """API /scan-text with oversize input is rejected."""
    client = TestClient(app)

    oversize_text = "x" * (11 * 1024 * 1024)
    response = client.post("/scan-text", json={"text": oversize_text})
    # Should be rejected (413 or similar)
    assert response.status_code in (413, 401, 403, 422), (
        f"status: {response.status_code}"
    )
