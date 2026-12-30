"""One unreadable Power BI dataset is recorded and the others are scanned."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from connectors.powerbi_connector import PowerBIConnector
from tests.m365_fake_graph import FakeDB, RegexScanner

CPF = "123.456.789-09"


class _ColumnScanner(RegexScanner):
    def scan_column(
        self, name: str, sample: str, connector_data_type: str | None = None
    ) -> dict[str, Any]:
        found = self.scan_file_content(sample, name)
        return found or {"sensitivity_level": "LOW", "pattern_detected": ""}


def _run(
    monkeypatch: pytest.MonkeyPatch,
    replies: dict[str, tuple[int, Any]],
    columns: list[dict[str, str]],
) -> FakeDB:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        for part, (status, body) in replies.items():
            if part in path:
                return httpx.Response(status, json=body)
        if path.endswith("/groups"):
            return httpx.Response(200, json={"value": [{"id": "g1"}, {"id": "g2"}]})
        if path.endswith("/datasets"):
            group = path.split("/")[-2]
            rows = [{"id": f"{group}d{i}", "name": f"{group}-set{i}"} for i in (1, 2)]
            return httpx.Response(200, json={"value": rows})
        if path.endswith("/tables"):
            table = {"name": "People", "columns": columns}
            return httpx.Response(200, json={"value": [table]})
        rows = [{"People[doc]": CPF}]
        return httpx.Response(200, json={"results": [{"tables": [{"rows": rows}]}]})

    def connect(self: PowerBIConnector) -> None:
        self._client = httpx.Client(
            base_url="https://pbi.invalid", transport=httpx.MockTransport(handle)
        )

    monkeypatch.setattr(PowerBIConnector, "connect", connect)
    db = FakeDB()
    db_manager = MagicMock(wraps=db, spec=["save_finding", "save_failure"])
    PowerBIConnector({"name": "pbi"}, _ColumnScanner(), db_manager).run()
    return db


BODY = {"message": f"quoted cell {CPF}"}
SETS = ["g1-set1", "g1-set2", "g2-set1", "g2-set2"]


@pytest.mark.parametrize("columns", [[], [{"name": "doc", "dataType": "string"}]])
@pytest.mark.parametrize(
    ("replies", "failed", "reason"),
    [
        ({}, [], None),
        ({"/g1d1/tables": (404, BODY)}, ["g1-set1"], "error"),
        ({"/g1d1/executeQueries": (400, BODY)}, ["g1-set1"], "sampling_error"),
        (
            {"/g1d1/executeQueries": (200, {"results": [{"error": BODY}]})},
            ["g1-set1"],
            "sampling_error",
        ),
        ({"/g1/datasets": (403, BODY)}, ["g1-set1", "g1-set2"], "error"),
    ],
)
def test_failed_dataset_is_one_failure_and_the_rest_is_scanned(
    monkeypatch: pytest.MonkeyPatch,
    columns: list[dict[str, str]],
    replies: dict[str, tuple[int, Any]],
    failed: list[str],
    reason: str | None,
) -> None:
    if "/g1/datasets" in replies:
        # Only the listing itself fails, not the paths below it.
        replies = {"/groups/g1/datasets": replies["/g1/datasets"]}
    db = _run(monkeypatch, replies, columns)
    assert [f["schema_name"] for f in db.findings] == [
        s for s in SETS if s not in failed
    ]
    assert db.reasons() == ([reason] if reason else [])
    assert CPF not in str(db.failures)
