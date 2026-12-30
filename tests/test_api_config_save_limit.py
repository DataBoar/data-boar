"""Explicit size bound for the config editor YAML (POST /{locale}/config).

Second correction round of PR #2453 (issue #2262): the route read the uploaded
yaml with no bound of its own. The body middleware (MAX_REQUEST_BODY_BYTES)
caps the whole request, but the route must reject an oversized yaml field with
the editor error page — without saving and without echoing the payload — and
must keep doing so if the middleware ever changes. Offline route tests only:
TestClient against a patched config path; no network, no scan.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.routes as routes

_CSRF_TOKEN_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


@pytest.fixture()
def config_editor_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Out-of-box client: no WebAuthn gate, CSRF on (fail closed)."""
    monkeypatch.setenv("DATA_BOAR_HTML_CSRF_SECRET", "unit-test-html-csrf-secret")
    cfg = tmp_path / "config.yaml"
    db = tmp_path / "audit.db"
    cfg.write_text(
        f"""targets: []
report:
  output_dir: {tmp_path}
sqlite_path: {db}
api:
  port: 8088
scan:
  max_workers: 1
""",
        encoding="utf-8",
    )
    prev_path = routes._config_path
    prev_cfg = routes._config
    prev_eng = routes._audit_engine
    routes._config_path = str(cfg)
    routes._config = None
    routes._audit_engine = None
    client = TestClient(routes.app)
    yield client, cfg
    routes._config_path = prev_path
    routes._config = prev_cfg
    routes._audit_engine = prev_eng
    monkeypatch.delenv("DATA_BOAR_HTML_CSRF_SECRET", raising=False)


def _csrf_token(client: TestClient) -> str:
    page = client.get("/en/config")
    assert page.status_code == 200
    m = _CSRF_TOKEN_RE.search(page.text)
    assert m, "expected csrf_token hidden field on config GET"
    return m.group(1)


def test_oversized_yaml_field_is_rejected_without_saving(config_editor_client):
    client, cfg_path = config_editor_client
    limit = routes.CONFIG_YAML_MAX_BYTES
    marker = "OVERSIZE-MARKER-7f3a"
    big = f"targets: []\n# {marker}\n" + "# pad\n" * 1 + "x" * (limit + 1_000)
    assert len(big.encode("utf-8")) > limit
    r = client.post(
        "/en/config",
        data={"yaml": big, "csrf_token": _csrf_token(client)},
        follow_redirects=False,
    )
    assert r.status_code == 200
    assert "too large" in r.text.lower()
    on_disk = cfg_path.read_text(encoding="utf-8")
    assert marker not in on_disk
    assert "targets: []" in on_disk  # the saved config is untouched
    assert marker not in r.text  # the oversized payload is not echoed back


def test_oversized_yaml_upload_file_is_rejected_without_saving(config_editor_client):
    client, cfg_path = config_editor_client
    limit = routes.CONFIG_YAML_MAX_BYTES
    marker = "OVERSIZE-UPLOAD-MARKER-9c1d"
    payload = (f"targets: []\n# {marker}\n" + "x" * (limit + 1_000)).encode("utf-8")
    assert len(payload) > limit
    r = client.post(
        "/en/config",
        data={"csrf_token": _csrf_token(client)},
        files={"yaml": ("config.yaml", payload, "text/yaml")},
        follow_redirects=False,
    )
    assert r.status_code == 200
    assert "too large" in r.text.lower()
    on_disk = cfg_path.read_text(encoding="utf-8")
    assert marker not in on_disk
    assert "targets: []" in on_disk


def test_yaml_within_the_limit_still_saves(config_editor_client):
    client, cfg_path = config_editor_client
    yaml_text = "targets: []\n# " + "x" * (routes.CONFIG_YAML_MAX_BYTES - 100) + "\n"
    assert len(yaml_text.encode("utf-8")) <= routes.CONFIG_YAML_MAX_BYTES
    r = client.post(
        "/en/config",
        data={"yaml": yaml_text, "csrf_token": _csrf_token(client)},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "/en/config?saved=1" in r.headers.get("location", "")


def test_oversized_yaml_still_requires_csrf(config_editor_client):
    """The bound never bypasses the CSRF check: no token is still a refusal."""
    client, cfg_path = config_editor_client
    big = "x" * (routes.CONFIG_YAML_MAX_BYTES + 1_000)
    r = client.post("/en/config", data={"yaml": big}, follow_redirects=False)
    assert r.status_code == 403
    assert "x" * 100 not in cfg_path.read_text(encoding="utf-8")
