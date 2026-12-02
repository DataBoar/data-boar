"""Live PostgreSQL posture (T1.6 DT1.6-L1) — requires DATA_BOAR_TEST_PG_URL."""

from __future__ import annotations

import os
import secrets
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import NotSupportedError, ProgrammingError

from core.postgres_posture import collect_postgres_posture

# Excluded from default collection (pyproject addopts); run with `pytest -m pg_live` (#2451).
pytestmark = pytest.mark.pg_live

DT16_ISOLATED_STORAGE_TABLE = "dt16_hygiene_buckets"
DT16_NO_STORAGE_ROLE = "dt16_posture_no_storage_usage"


def _pg_url() -> str | None:
    raw = os.environ.get("DATA_BOAR_TEST_PG_URL", "").strip()
    return raw or None


def install_vector_extension_or_skip(conn: Any) -> None:
    """Install pgvector for the live RAG fixture, or skip when unavailable."""
    avail = conn.execute(
        text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector' LIMIT 1")
    ).scalar()
    if not avail:
        pytest.skip("pgvector extension not available on this PostgreSQL server")
    try:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except (ProgrammingError, NotSupportedError) as exc:
        # ProgrammingError covers SQLSTATE class 42 (42501 insufficient_privilege,
        # but also e.g. 42601 syntax error); NotSupportedError covers 0A000.
        # A missing package is caught by the pg_available_extensions check above;
        # connection errors (OperationalError) and other DBAPI errors propagate.
        pytest.skip(
            "cannot CREATE EXTENSION vector "
            f"(missing privilege or unsupported feature): {type(exc).__name__}: {exc}"
        )


def prepare_storage_schema_isolated(conn: Any) -> tuple[bool, bool]:
    """Ensure storage schema exists for USAGE tests without touching real buckets.

    Returns (created_schema, created_table): what this call created, so the
    teardown drops only objects the test itself made (#2439 S3 hygiene).
    """
    schema_existed = bool(
        conn.execute(
            text("SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'storage')")
        ).scalar()
    )
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS storage"))
    try:
        buckets_exists = conn.execute(
            text("SELECT to_regclass('storage.buckets') IS NOT NULL")
        ).scalar()
        if buckets_exists:
            return (not schema_existed, False)
        table_existed = bool(
            conn.execute(
                text("SELECT to_regclass(:qname) IS NOT NULL").bindparams(
                    qname=f"storage.{DT16_ISOLATED_STORAGE_TABLE}"
                )
            ).scalar()
        )
        conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS storage.{DT16_ISOLATED_STORAGE_TABLE} (id serial PRIMARY KEY)"
            )
        )
    except BaseException:
        # The caller never receives the flags on failure, so its teardown cannot
        # drop the schema: undo it here, but only if this call created it (#2450 N2).
        if not schema_existed:
            conn.execute(text("DROP SCHEMA IF EXISTS storage"))
        raise
    return (not schema_existed, not table_existed)


def _cleanup_storage_isolated(
    conn: Any, created_schema: bool, created_table: bool
) -> None:
    """Drop only what prepare_storage_schema_isolated created in this run."""
    if created_table:
        conn.execute(
            text(f"DROP TABLE IF EXISTS storage.{DT16_ISOLATED_STORAGE_TABLE}")
        )
    if created_schema:
        conn.execute(text("DROP SCHEMA IF EXISTS storage"))


def _current_database(conn: Any) -> str:
    return str(conn.execute(text("SELECT current_database()")).scalar())


def _role_can_create_roles(conn: Any) -> bool:
    row = conn.execute(
        text(
            "SELECT COALESCE(rolsuper, false) OR COALESCE(rolcreaterole, false) "
            "FROM pg_roles WHERE rolname = current_user"
        )
    ).scalar()
    return bool(row)


def _url_for_role(base_url: str, username: str, password: str) -> str:
    return (
        make_url(base_url)
        .set(username=username, password=password)
        .render_as_string(hide_password=False)
    )


def _drop_role_without_storage_usage(conn: Any) -> None:
    """Drop the scan role, revoking its database grant first (a role with privileges cannot be dropped)."""
    exists = conn.execute(
        text("SELECT 1 FROM pg_roles WHERE rolname = :r").bindparams(
            r=DT16_NO_STORAGE_ROLE
        )
    ).scalar()
    if not exists:
        return
    dbname = _current_database(conn)
    conn.execute(text(f'REVOKE ALL ON DATABASE "{dbname}" FROM {DT16_NO_STORAGE_ROLE}'))
    conn.execute(text(f"DROP ROLE {DT16_NO_STORAGE_ROLE}"))


def _setup_role_without_storage_usage(conn: Any, password: str) -> None:
    _drop_role_without_storage_usage(conn)
    conn.execute(
        text(f"CREATE ROLE {DT16_NO_STORAGE_ROLE} LOGIN PASSWORD :pw").bindparams(
            pw=password
        )
    )
    dbname = _current_database(conn)
    conn.execute(
        text(f'GRANT CONNECT ON DATABASE "{dbname}" TO {DT16_NO_STORAGE_ROLE}')
    )
    conn.execute(text(f"REVOKE USAGE ON SCHEMA storage FROM {DT16_NO_STORAGE_ROLE}"))


def _drop_dt16_live_fixtures(conn: Any) -> None:
    conn.execute(text("DROP POLICY IF EXISTS dt16_p_all ON dt16_permissive"))
    conn.execute(text("DROP TABLE IF EXISTS dt16_clients"))
    conn.execute(text("DROP TABLE IF EXISTS dt16_permissive"))
    conn.execute(text("DROP TABLE IF EXISTS dt16_docs"))


@pytest.mark.skipif(
    _pg_url() is None,
    reason="DATA_BOAR_TEST_PG_URL not set: live PostgreSQL posture test not run",
)
def test_dt1_6_l1_live_postgres_posture_catalog():
    url = _pg_url()
    assert url
    eng = create_engine(url, isolation_level="AUTOCOMMIT")
    try:
        with eng.connect() as conn:
            install_vector_extension_or_skip(conn)
            conn.execute(text("DROP TABLE IF EXISTS dt16_clients"))
            conn.execute(
                text("CREATE TABLE dt16_clients (id serial PRIMARY KEY, cpf text)")
            )
            conn.execute(text("INSERT INTO dt16_clients (cpf) VALUES ('52998224725')"))
            conn.execute(text("DROP TABLE IF EXISTS dt16_permissive"))
            conn.execute(text("CREATE TABLE dt16_permissive (email text)"))
            conn.execute(text("ALTER TABLE dt16_permissive ENABLE ROW LEVEL SECURITY"))
            conn.execute(
                text(
                    "CREATE POLICY dt16_p_all ON dt16_permissive FOR SELECT USING (true)"
                )
            )
            conn.execute(text("DROP TABLE IF EXISTS dt16_docs"))
            conn.execute(
                text("CREATE TABLE dt16_docs (embedding vector(3), content text)")
            )
        high = {("public", "dt16_clients"): 1, ("public", "dt16_permissive"): 1}
        payload = collect_postgres_posture(eng, high, partial_resume=False)
        posture = payload["postgres_posture"]
        assert posture["exposure"]["status"] == "ran"
        flagged = posture["exposure"]["tables"]
        by_table = {t["table"]: t for t in flagged}
        assert by_table["dt16_clients"]["access_exposure_flag"] == "public_readable"
        assert by_table["dt16_permissive"]["policy_risk"] == "permissive_no_tenant"
        assert posture["rag"]["status"] == "ran"
        assert any(t.get("table") == "dt16_docs" for t in posture["rag"]["tables"])
        assert posture["storage"]["status"] == "not_applicable"
    finally:
        with eng.connect() as conn:
            _drop_dt16_live_fixtures(conn)
        eng.dispose()


@pytest.mark.skipif(
    _pg_url() is None,
    reason="DATA_BOAR_TEST_PG_URL not set: live PostgreSQL posture test not run",
)
def test_dt1_6_l1_storage_schema_without_usage_is_unavailable():
    """Storage schema present but scan role lacks USAGE → unavailable (ProgrammingError)."""
    url = _pg_url()
    assert url
    admin_eng = create_engine(url, isolation_level="AUTOCOMMIT")
    role_password = f"dt16_{secrets.token_hex(16)}"
    try:
        with admin_eng.connect() as conn:
            if not _role_can_create_roles(conn):
                pytest.skip(
                    "database user cannot CREATE ROLE for storage USAGE isolation test"
                )
            created_schema = created_table = False
            try:
                created_schema, created_table = prepare_storage_schema_isolated(conn)
                _setup_role_without_storage_usage(conn, role_password)
                scan_url = _url_for_role(url, DT16_NO_STORAGE_ROLE, role_password)
                scan_eng = create_engine(scan_url, isolation_level="AUTOCOMMIT")
                try:
                    payload = collect_postgres_posture(
                        scan_eng, {}, partial_resume=False
                    )
                finally:
                    scan_eng.dispose()
                storage = payload["postgres_posture"]["storage"]
                assert storage["status"] == "unavailable"
                assert storage["error"] == "ProgrammingError"
            finally:
                _drop_role_without_storage_usage(conn)
                _cleanup_storage_isolated(conn, created_schema, created_table)
    finally:
        admin_eng.dispose()
