"""Config editor redaction and merge (#2093)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from config.redact_config import (
    REDACTED_PLACEHOLDER,
    merge_config_on_save,
    redact_config_for_display,
)


def test_malformed_userinfo_url_does_not_reveal_password() -> None:
    shown = redact_config_for_display({"note": "http://user:senha@host:portaruim/path"})
    blob = str(shown)
    assert "senha" not in blob
    assert shown["note"] == REDACTED_PLACEHOLDER


def test_malformed_url_does_not_reveal_secrets(tmp_path: Path) -> None:
    import api.routes as routes

    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        'api:\n  api_key: dummy-key-123\nnote: "http://[x"\n',
        encoding="utf-8",
    )
    prev = routes._config_path
    routes._config_path = str(cfg)
    try:
        shown = routes._get_config_yaml_for_display()
    finally:
        routes._config_path = prev
    assert "dummy-key-123" not in shown


def test_merge_drops_omitted_non_secret_keys_and_list_items() -> None:
    shortened = merge_config_on_save(
        {"api": {"trusted_proxy_cidrs": ["10.0.0.0/8"]}},
        {"api": {"trusted_proxy_cidrs": ["10.0.0.0/8", "192.0.2.0/24"]}},
    )
    assert shortened["api"]["trusted_proxy_cidrs"] == ["10.0.0.0/8"]

    roles = merge_config_on_save(
        {"api": {"rbac": {"default_roles": ["dashboard", "scanner"]}}},
        {
            "api": {
                "rbac": {
                    "default_roles": [
                        "dashboard",
                        "scanner",
                        "reports_reader",
                        "config_admin",
                    ]
                }
            }
        },
    )
    assert roles["api"]["rbac"]["default_roles"] == ["dashboard", "scanner"]

    dropped = merge_config_on_save(
        {"api": {"require_api_key": True}},
        {"api": {"require_api_key": True, "x_extra": 1}},
    )
    assert "x_extra" not in dropped["api"]

    targets = merge_config_on_save(
        {"targets": [{"name": "b"}]},
        {"targets": [{"name": "a", "pass": "p1", "host": "h1"}, {"name": "b"}]},
    )
    assert targets["targets"] == [{"name": "b"}]


def test_webhook_urls_are_redacted_for_display() -> None:
    shown = redact_config_for_display(
        {
            "notifications": {
                "operator": {
                    "slack_webhook_url": "https://hooks.slack.com/services/T000/B000/XXXXXXXX",
                    "teams_webhook_url": "https://example.invalid/webhook/abc123",
                    "telegram_bot_token": "dummy-token",
                }
            }
        }
    )
    op = shown["notifications"]["operator"]
    assert op["slack_webhook_url"] == REDACTED_PLACEHOLDER
    assert op["teams_webhook_url"] == REDACTED_PLACEHOLDER
    assert op["telegram_bot_token"] == REDACTED_PLACEHOLDER
    assert "XXXXXXXX" not in str(shown)
    assert "abc123" not in str(shown)


def _two_targets() -> dict[str, Any]:
    return {
        "targets": [
            {"name": "a", "host": "a.example", "pass": "secret-a"},
            {"name": "b", "host": "b.example", "pass": "secret-b"},
        ]
    }


def test_removing_a_list_item_keeps_each_secret_with_its_owner() -> None:
    current = _two_targets()
    submitted = redact_config_for_display(current)
    del submitted["targets"][0]
    assert merge_config_on_save(submitted, current)["targets"] == [
        current["targets"][1]
    ]


def test_reordering_and_inserting_items_keeps_each_secret_with_its_owner() -> None:
    current = _two_targets()
    submitted = redact_config_for_display(current)
    submitted["targets"].reverse()
    submitted["targets"].insert(0, {"name": "c", "host": "c.example", "pass": "new"})
    assert merge_config_on_save(submitted, current)["targets"] == [
        {"name": "c", "host": "c.example", "pass": "new"},
        current["targets"][1],
        current["targets"][0],
    ]


def test_items_are_matched_by_id_when_there_is_no_name() -> None:
    current = {
        "hub": {
            "nodes": [
                {"id": "n1", "api_key_from_env": "DATA_BOAR_N1"},
                {"id": "n2", "api_key_from_env": "DATA_BOAR_N2"},
            ]
        }
    }
    submitted = redact_config_for_display(current)
    submitted["hub"]["nodes"].reverse()
    merged = merge_config_on_save(submitted, current)
    assert merged["hub"]["nodes"] == list(reversed(current["hub"]["nodes"]))


@pytest.mark.parametrize(
    "current",
    [
        {"targets": [{"name": "same", "pass": "p1"}, {"name": "same", "pass": "p2"}]},
        {"channels": [{"slack_webhook_url": "u1"}, {"slack_webhook_url": "u2"}]},
        {"channels": [{"kind": "ops", "slack_webhook_url": "u1"}]},
        {"file_passwords": {".pdf": "p1", "default": 1234}},
        {"api": {"api_key_roles": ["dashboard", "scanner"], "require_api_key": True}},
        {"targets": [{"name": "a", "url": "https://h/x?token=t1&b=a b"}]},
    ],
)
def test_unchanged_document_round_trips(current: dict[str, Any]) -> None:
    assert merge_config_on_save(redact_config_for_display(current), current) == current


def test_single_item_without_identity_can_be_edited() -> None:
    current = {"channels": [{"kind": "ops", "slack_webhook_url": "u1"}]}
    submitted = redact_config_for_display(current)
    submitted["channels"][0]["kind"] = "oncall"
    assert merge_config_on_save(submitted, current)["channels"] == [
        {"kind": "oncall", "slack_webhook_url": "u1"}
    ]


def _rename(doc: dict[str, Any]) -> None:
    doc["targets"][0]["name"] = "renamed"


def _add_copy(doc: dict[str, Any]) -> None:
    doc["targets"].append({"name": "c", "pass": REDACTED_PLACEHOLDER})


def _duplicate_name(doc: dict[str, Any]) -> None:
    doc["targets"][1]["name"] = "a"


def _masked_url_in_new_item(doc: dict[str, Any]) -> None:
    doc["targets"].append({"name": "c", "url": "postgresql://u:***@c.example/db"})


def _masked_query_in_new_item(doc: dict[str, Any]) -> None:
    doc["targets"].append({"name": "c", "url": "https://c.example/x?token=%2A%2A%2A"})


def _new_secret_key(doc: dict[str, Any]) -> None:
    doc["targets"][0]["client_secret"] = REDACTED_PLACEHOLDER


@pytest.mark.parametrize(
    "edit",
    [
        _rename,
        _add_copy,
        _duplicate_name,
        _masked_url_in_new_item,
        _masked_query_in_new_item,
        _new_secret_key,
    ],
)
def test_mask_without_an_unambiguous_match_is_refused(edit: Any) -> None:
    current = _two_targets()
    submitted = redact_config_for_display(current)
    edit(submitted)
    with pytest.raises(ValueError, match="hidden value") as err:
        merge_config_on_save(submitted, current)
    assert "secret-" not in str(err.value)


def test_edited_masked_url_is_refused_instead_of_saving_the_mask() -> None:
    current = {"targets": [{"name": "a", "url": "postgresql://u:pw@a.example/db"}]}
    submitted = redact_config_for_display(current)
    submitted["targets"][0]["url"] = "postgresql://u:***@other.example/db"
    with pytest.raises(ValueError, match="hidden value"):
        merge_config_on_save(submitted, current)


def test_asterisks_outside_a_credential_are_kept() -> None:
    doc = {"targets": [{"name": "a", "path": "/data/***/x", "url": "https://h/***"}]}
    assert merge_config_on_save(doc, {"targets": []}) == doc


def test_nested_secret_map_keeps_values_and_accepts_changes() -> None:
    current = {"file_passwords": {".pdf": "p1", ".zip": "p2"}}
    submitted = redact_config_for_display(current)
    submitted["file_passwords"][".zip"] = "new"
    assert merge_config_on_save(submitted, current) == {
        "file_passwords": {".pdf": "p1", ".zip": "new"}
    }


def test_numeric_secrets_are_masked_and_flags_stay_visible() -> None:
    current = {
        "api": {"require_api_key": True, "api_key": 987654321},
        "targets": [{"name": "a", "port": 5432, "pass": 12345678, "token": 1.5}],
        "file_passwords": {"default": 4321},
    }
    shown = redact_config_for_display(current)
    assert shown["api"] == {"require_api_key": True, "api_key": REDACTED_PLACEHOLDER}
    assert shown["targets"] == [
        {
            "name": "a",
            "port": 5432,
            "pass": REDACTED_PLACEHOLDER,
            "token": REDACTED_PLACEHOLDER,
        }
    ]
    assert shown["file_passwords"] == {"default": REDACTED_PLACEHOLDER}
    assert merge_config_on_save(shown, current) == current


def test_refused_save_leaves_the_file_and_shows_the_reason(tmp_path: Path) -> None:
    import re

    import yaml
    from fastapi.testclient import TestClient

    import api.routes as routes

    cfg = tmp_path / "config.yaml"
    doc = {
        **_two_targets(),
        "report": {"output_dir": str(tmp_path)},
        "sqlite_path": str(tmp_path / "audit.db"),
        "api": {"port": 8088},
    }
    cfg.write_text(yaml.safe_dump(doc), encoding="utf-8")
    before = cfg.read_text(encoding="utf-8")
    prev = (routes._config_path, routes._config, routes._audit_engine)
    routes._config_path, routes._config, routes._audit_engine = str(cfg), None, None
    try:
        client = TestClient(routes.app)
        page = client.get("/en/config")
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        assert token
        edited = redact_config_for_display(doc)
        _rename(edited)
        resp = client.post(
            "/en/config",
            data={"csrf_token": token.group(1), "yaml": yaml.safe_dump(edited)},
            follow_redirects=False,
        )
    finally:
        routes._config_path, routes._config, routes._audit_engine = prev
    assert resp.status_code == 200
    assert "targets[0].pass" in resp.text
    assert "hidden value" in resp.text
    assert "secret-a" not in resp.text
    assert cfg.read_text(encoding="utf-8") == before
