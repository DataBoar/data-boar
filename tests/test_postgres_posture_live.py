"""Live PostgreSQL posture (T1.6 DT1.6-L1) — requires DATA_BOAR_TEST_PG_URL."""

from __future__ import annotations

import os

import pytest

from core.postgres_posture import collect_postgres_posture
from sqlalchemy import create_engine, text


def _pg_url() -> str | None:
    raw = os.environ.get("DATA_BOAR_TEST_PG_URL", "").strip()
    return raw or None


@pytest.mark.skipif(
    _pg_url() is None,
    reason="DATA_BOAR_TEST_PG_URL not set: live PostgreSQL posture test not run",
)
def test_dt1_6_l1_live_postgres_posture_catalog():
    url = _pg_url()
    assert url
    eng = create_engine(url, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS dt16_clients"))
        conn.execute(
            text("CREATE TABLE dt16_clients (id serial PRIMARY KEY, cpf text)")
        )
        conn.execute(text("INSERT INTO dt16_clients (cpf) VALUES ('52998224725')"))
        conn.execute(text("DROP TABLE IF EXISTS dt16_docs"))
        conn.execute(text("CREATE TABLE dt16_docs (embedding vector(3), content text)"))
    high = {("public", "dt16_clients"): 1}
    payload = collect_postgres_posture(eng, high, partial_resume=False)
    posture = payload["postgres_posture"]
    assert posture["exposure"]["status"] == "ran"
    flagged = posture["exposure"]["tables"]
    assert any(t.get("access_exposure_flag") == "public_readable" for t in flagged)
    assert posture["rag"]["status"] == "ran"
    assert any(t.get("table") == "dt16_docs" for t in posture["rag"]["tables"])
    assert posture["storage"]["status"] == "not_applicable"
    with eng.connect() as conn:
        conn.execute(text("DROP TABLE IF EXISTS dt16_clients"))
        conn.execute(text("DROP TABLE IF EXISTS dt16_docs"))
    eng.dispose()


@pytest.mark.skipif(
    _pg_url() is None,
    reason="DATA_BOAR_TEST_PG_URL not set: live PostgreSQL posture test not run",
)
def test_dt1_6_l1_storage_without_usage_observed():
    """Record storage lens status when storage schema exists without USAGE (premissa a confirmar)."""
    url = _pg_url()
    assert url
    eng = create_engine(url, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        conn.execute(text("CREATE SCHEMA IF NOT EXISTS storage"))
        conn.execute(text("DROP TABLE IF EXISTS storage.buckets"))
    payload = collect_postgres_posture(eng, {}, partial_resume=False)
    storage = payload["postgres_posture"]["storage"]
    assert storage["status"] in ("not_applicable", "unavailable", "ran")
    eng.dispose()
