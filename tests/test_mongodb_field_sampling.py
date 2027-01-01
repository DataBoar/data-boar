"""MongoDB sampling: collection isolation, nested fields, per-field findings (fakes only)."""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from connectors import mongodb_connector
from connectors.mongodb_connector import MongoDBConnector

CPF = "529.982.247-25"
_CPF_RE = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")


class _CpfScanner:
    """Flags a column only when its own sample holds a CPF."""

    def scan_column(self, _name: str, sample: str) -> dict[str, Any]:
        hit = bool(_CPF_RE.search(sample))
        return {
            "sensitivity_level": "HIGH" if hit else "LOW",
            "pattern_detected": "LGPD_CPF" if hit else "",
            "norm_tag": "",
            "ml_confidence": 0,
        }


class ObjectId:
    """Stand-in for ``bson.ObjectId`` (the nosql extra may be absent)."""

    def __str__(self) -> str:
        return "507f1f77bcf86cd799439011"


class _Forbidden(Exception):
    code = 13


def _run(collections: dict[str, Any]) -> tuple[list[str], MagicMock]:
    def get_collection(name: str) -> MagicMock:
        coll = MagicMock()
        docs = collections[name]
        if isinstance(docs, Exception):
            coll.find.side_effect = docs
        else:
            coll.find.return_value.limit.return_value = docs
        return coll

    fake_db = MagicMock()
    fake_db.list_collection_names.return_value = list(collections)
    fake_db.__getitem__.side_effect = get_collection
    dbm = MagicMock()
    conn = MongoDBConnector({"name": "mongo"}, _CpfScanner(), dbm, sample_limit=5)

    def connect() -> None:
        conn._db = fake_db

    with (
        patch.object(mongodb_connector, "_MONGO_AVAILABLE", True),
        patch.object(conn, "connect", connect),
    ):
        conn.run()
    found = [
        f"{c.kwargs['table_name']}.{c.kwargs['column_name']}"
        for c in dbm.save_finding.call_args_list
    ]
    return found, dbm


def test_forbidden_collection_does_not_end_the_others():
    found, dbm = _run(
        {"a": [{"cpf": CPF}], "locked": _Forbidden("no"), "z": [{"cpf": CPF}]}
    )

    assert found == ["a.cpf", "z.cpf"]
    dbm.save_failure.assert_called_once()
    target, reason, detail = dbm.save_failure.call_args.args
    assert (target, reason) == ("mongo", "permission_denied")
    assert "locked" in detail


def test_unreachable_server_ends_the_scan_once():
    lost = mongodb_connector.ServerSelectionTimeoutError("down")
    _found, dbm = _run({"a": lost, "b": lost, "c": lost})

    dbm.save_failure.assert_called_once()


def test_only_the_field_that_holds_the_finding_is_marked():
    found, _dbm = _run({"people": [{"city": "Rio", "note": CPF, "qty": 3}]})

    assert found == ["people.note"]


def test_natural_id_is_scanned_and_object_id_is_not():
    found, _dbm = _run({"by_cpf": [{"_id": CPF}], "generated": [{"_id": ObjectId()}]})
    assert found == ["by_cpf._id"]


def test_subdocument_is_scanned_past_100_characters():
    doc = {
        "contact": {"notes": "x" * 150, "ids": [{"kind": "tax", "value": CPF}]},
        "tags": ["a" * 120, CPF],
    }
    found, _dbm = _run({"people": [doc]})

    assert sorted(found) == ["people.contact.ids.value", "people.tags"]


def test_field_cap_records_a_scan_failure(monkeypatch):
    monkeypatch.setattr(mongodb_connector, "_MAX_FIELDS_PER_COLLECTION", 2)
    found, dbm = _run({"wide": [{"a": CPF, "b": CPF, "c": CPF}]})

    assert sorted(found) == ["wide.a", "wide.b"]
    dbm.save_failure.assert_called_once()
    _target, reason, detail = dbm.save_failure.call_args.args
    assert reason == "limit_reached"
    assert "wide" in detail


def _written(dbm: MagicMock) -> str:
    return f"{dbm.save_finding.call_args_list} {dbm.save_failure.call_args_list}"


@pytest.mark.parametrize(
    ("doc", "column"),
    [
        ({"contacts": {CPF: "Ana"}}, "contacts.*"),
        ({"contacts": {CPF: {"city": "Rio"}}}, "contacts.*"),
        ({CPF: "Ana"}, "*"),
        ({"ana@example.test": {"phone": CPF}}, "*.phone"),
        ({"+55 21 99999-0000": CPF}, "*"),
    ],
)
def test_personal_data_in_a_key_is_scanned_but_never_written(doc, column, caplog):
    caplog.set_level("DEBUG")
    with patch("utils.logger.log_finding") as log_finding:
        found, dbm = _run({"people": [doc]})

    assert found == [f"people.{column}"]
    assert log_finding.call_args.args[2] == f"people.{column}"
    for key in ("ana@example.test", "+55 21 99999-0000", CPF):
        assert key not in _written(dbm) + str(log_finding.call_args_list) + caplog.text


def test_masked_keys_share_one_field_and_keep_room_for_values(monkeypatch):
    """Key text has its own sample room, so it cannot crowd out the values."""
    monkeypatch.setattr(mongodb_connector, "_MAX_FIELDS_PER_COLLECTION", 1)
    keys = {f"user{n}@example.test": "x" for n in range(20)}
    found, dbm = _run({"wide": [{**keys, "last@example.test": CPF}]})

    # Values: "x" and the CPF. Without separate room, 5 keys would fill the sample.
    assert found == ["wide.*"]
    dbm.save_failure.assert_not_called()


def test_ordinary_keys_are_unchanged():
    doc = {"address2": CPF, "contact": {"cpf": CPF}, "line_10": CPF, "y12345": CPF}
    found, _dbm = _run({"people": [doc]})

    assert found == [
        "people.address2",
        "people.contact.cpf",
        "people.line_10",
        "people.y12345",
    ]


def test_decode_error_does_not_write_the_field_name():
    """bson names the offending field in its message."""
    error = mongodb_connector.InvalidBSON(f"unknown type for fieldname '{CPF}'")
    _found, dbm = _run({"people": error})

    assert dbm.save_failure.call_args.args == ("mongo", "error", "people: InvalidBSON")


def _cut_cursor(error: Exception) -> Any:
    """Two documents, then the cursor fails."""
    yield {"cpf": CPF}
    yield {"note": CPF}
    raise error


def test_documents_read_before_the_cursor_fails_are_examined():
    found, dbm = _run(
        {"cut": _cut_cursor(RuntimeError("cursor lost")), "z": [{"cpf": CPF}]}
    )
    assert sorted(found) == ["cut.cpf", "cut.note", "z.cpf"]
    dbm.save_failure.assert_called_once()
    target, reason, detail = dbm.save_failure.call_args.args
    assert (target, reason) == ("mongo", "error")
    assert "cut" in detail


def test_server_lost_in_the_middle_keeps_what_was_read_and_ends_the_scan():
    lost = mongodb_connector.ServerSelectionTimeoutError("down")
    found, dbm = _run({"cut": _cut_cursor(lost), "z": [{"cpf": CPF}]})
    assert sorted(found) == ["cut.cpf", "cut.note"]
    dbm.save_failure.assert_called_once()
