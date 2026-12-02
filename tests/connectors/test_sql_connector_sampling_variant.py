"""T1.7 — variant redshift|citus reaches T1.2 sampling branches (#2433)."""

from __future__ import annotations

from unittest.mock import MagicMock

from connectors.sql_connector import SQLConnector


def test_effective_sampling_dialect_maps_variant():
    conn = SQLConnector(
        {
            "name": "pg",
            "type": "database",
            "driver": "postgresql",
            "variant": "redshift",
        },
        db_manager=MagicMock(),
        scanner=MagicMock(),
        detection_config={},
    )
    conn.engine = MagicMock()
    conn.engine.dialect.name = "postgresql"
    assert conn._effective_sampling_dialect() == "redshift"
    conn.config["variant"] = "citus"
    assert conn._effective_sampling_dialect() == "citus"
    conn.config.pop("variant", None)
    assert conn._effective_sampling_dialect() == "postgresql"
