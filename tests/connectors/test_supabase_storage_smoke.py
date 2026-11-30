"""Black-box acceptance tests for the Supabase Storage driver (T1.4, epic #2410).

Source: ``docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`` §4 (T1.4) and issue #1733.
Two phases:

* **Fase A — Inventory via SQL** (metadata only, no content). Connects via the
  ``SQLConnector`` (already on origin/main at 2026-11-30) and reads the
  ``storage.buckets`` + ``storage.objects`` schema. The dev MUST NOT read
  object contents in this phase.
* **Fase B — Content collection** via the Storage API. Either the
  ``s3_compatible`` driver pointing at ``https://<ref>.supabase.co/storage/v1/s3``
  (with explicit Supabase S3 credentials) OR the REST fallback
  (``GET /storage/v1/object/{bucket}/{path}``, ``POST /storage/v1/object/list/{bucket}``)
  authenticated with the service-role bearer token. The driver MUST refuse to
  touch ``storage.objects`` directly.

What this acceptance suite checks (oracle per case, run before the dev lands T1.4):

- **A2410-T1.4-DRIVER-REGISTERED** — a ``supabase_storage`` driver is
  registered in ``connectors/object_storage_driver.py``'s ``register_driver``
  registry (OR ``s3_compatible`` is documented to be the recommended driver —
  plan §4-T1.4 says "OU ... usar driver: s3_compatible"; the QA oracle picks
  one of the two and accepts both).
- **A2410-T1.4-INVENTORY-READS-METADATA** — Phase A uses a SQL connection
  that returns fake ``storage.buckets`` and ``storage.objects`` rows; the
  inventory function exposes ``public``, ``object_count``, ``total_bytes``
  per bucket, and NEVER downloads object bodies.
- **A2410-T1.4-NO-STORAGE-OBJECTS-DIRECT** — Phase B (the content collector)
  never runs a ``SELECT body FROM storage.objects`` query. The fake SQL
  connection records every query and the test asserts no such query was
  ever issued.
- **A2410-T1.4-REST-FALLBACK-AUTH** — Phase B fallback (when S3-compat is
  not used) speaks HTTP to a loopback httpx mock transport with
  ``Authorization: Bearer <service-role-key>`` and the
  ``*.supabase.co`` host allowlist.
- **A2410-T1.4-REST-LIST-PAGINATION** — Phase B fallback paginates the
  ``POST /storage/v1/object/list/{bucket}`` call with ``limit`` + ``offset``
  per plan §4-T1.4 *Tentativa 2 — REST (fallback)*.

How it talks to the system:

* Phase A: a fake SQLAlchemy ``Engine`` whose ``.connect()`` returns a fake
  connection that answers catalog queries deterministically (no real
  Postgres).
* Phase B: ``httpx.MockTransport`` at a loopback URL — no network, no
  Supabase account. The transport answers 200 with synthetic bodies.

Pending marker: ``xfail(strict=True, raises=AssertionError)``. Today the
``supabase_storage`` driver is not registered, the inventory helper does not
exist, and the REST fallback is not implemented — every assertion fails for
the right reason. The dev removes the marks when shipping.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from connectors.object_storage_driver import _REGISTRY as _DRIVER_REGISTRY


def pending(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"2410 T1.4 pending: {case} (Supabase Storage driver not shipped yet)",
    )


def _import_inventory():
    """Import the inventory helper or raise AssertionError (xfail match).

    Today the module does not exist; the import raises ``ModuleNotFoundError``
    which is NOT an ``AssertionError`` — pytest would surface the test as a
    real failure rather than a clean xfail. The wrap turns the missing-module
    state into the same AssertionError the other cases raise, matching the
    #2400 contract.
    """
    try:
        import core.postgres_storage_inventory as inv

        return inv
    except (ModuleNotFoundError, ImportError) as exc:
        raise AssertionError(
            f"T1.4: core/postgres_storage_inventory.py is missing ({exc!s}); "
            "plan §4-T1.4 *Saídas* requires this module."
        ) from exc


# ----------------------------------------------------------------------------
# A2410-T1.4-DRIVER-REGISTERED — either "supabase_storage" is in the driver
# registry, or the dev chose the documented alternative: a target with
# ``driver: s3_compatible`` + ``endpoint`` pointing at the Supabase S3 URL is
# accepted by ``destination_host`` validation. Both options satisfy the plan
# §4-T1.4 *OU ...*.
#
# This test is a **guard** (not a pending implementation): the s3_compatible
# fallback already works on origin/main, so it passes today and must keep
# passing after T1.4. The dev may ALSO add a first-class ``supabase_storage``
# driver — that is fine, this test still passes either way. There is no
# xfail mark because the assertion is satisfied by existing code; the user's
# "no eternal xfail" rule forbids marking it.
# ----------------------------------------------------------------------------


def test_a2410_t1_4_supabase_storage_driver_registered_or_s3_compatible_accepted():
    drivers = set(_DRIVER_REGISTRY)
    has_supabase = "supabase_storage" in drivers
    # The other acceptable choice is s3_compatible already on origin/main —
    # we just assert it is still there and accepts the supabase.co host.
    assert "s3_compatible" in drivers or has_supabase, (
        "T1.4: the storage driver registry lost 's3_compatible' (the fallback "
        "the plan §4-T1.4 allows as an alternative to a first-class "
        "'supabase_storage' driver)."
    )
    if not has_supabase:
        # The s3_compatible driver is the fallback. Assert its destination_host
        # accepts the Supabase URL shape (no host rejection).
        from connectors.object_storage_driver import StorageDriver

        # Locate the s3_compatible factory.
        factory = _DRIVER_REGISTRY["s3_compatible"]
        driver: StorageDriver = factory()
        cfg = {
            "name": "supabase-bucket",
            "type": "object_storage",
            "driver": "s3_compatible",
            "endpoint_url": "https://abcdefgh.supabase.co",
            "bucket": "docs",
            "region": "sa-east-1",
        }
        host = driver.destination_host(cfg)
        assert host, (
            "T1.4: s3_compatible driver.destination_host returned '' for a "
            "valid Supabase config — the cfg is missing a required key."
        )
        assert "supabase.co" in host, (
            f"T1.4: s3_compatible driver did not surface the Supabase host "
            f"({host!r}); plan §4-T1.4 mandates S3-compat works at "
            "https://<ref>.supabase.co."
        )


# ----------------------------------------------------------------------------
# A2410-T1.4-INVENTORY-READS-METADATA — Phase A. The inventory helper accepts
# a SQL connection and returns a per-bucket dict with public, object_count,
# total_bytes. Object contents are NEVER downloaded. The fake connection
# records every query so we can assert no body read.
# ----------------------------------------------------------------------------


class _RecordingConn:
    """Fake SQLAlchemy connection: records every executed query string."""

    def __init__(self, script: dict[str, list[tuple]]) -> None:
        self._script = script
        self.calls: list[str] = []

    def execute(self, stmt: Any, params: dict | None = None):
        sql = str(stmt)
        self.calls.append(sql)
        sql_lower = sql.lower()
        for prefix, rows in self._script.items():
            if sql_lower.startswith(prefix):
                return _FakeResult(rows)
        return _FakeResult([])

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


def test_a2410_t1_4_inventory_returns_metadata_without_object_bodies():
    postgres_storage_inventory = _import_inventory()

    conn = _RecordingConn(
        {
            "select bucket_id, name, public, file_size_limit": [
                ("docs", "docs", True, 50 * 1024 * 1024),
                ("private", "private", False, 50 * 1024 * 1024),
            ],
            "select bucket_id, name, owner, metadata from storage.objects": [
                ("docs", "a.txt", "user-a", {}),
                ("docs", "b.txt", "user-b", {}),
                ("docs", "sub/c.txt", "user-a", {}),
                ("private", "internal.json", "user-c", {}),
            ],
        }
    )

    inventory = postgres_storage_inventory.collect_bucket_inventory(conn)

    # Per-bucket metadata, no body access.
    by_bucket = {row["bucket_id"]: row for row in inventory}
    assert by_bucket["docs"]["public"] is True, (
        "T1.4: inventory must surface the bucket 'public' flag from "
        "storage.buckets (plan §4-T1.4 *Fase A*)."
    )
    assert by_bucket["docs"]["object_count"] == 3, (
        f"T1.4: docs bucket should report 3 objects, got "
        f"{by_bucket['docs']['object_count']}; inventory must aggregate the "
        "LIMIT-N sample from storage.objects (metadata only)."
    )
    assert by_bucket["private"]["public"] is False
    assert by_bucket["private"]["object_count"] == 1

    # Critical: metadata-only queries — the ``body`` column must never appear
    # (review #2415 LOW: "SELECT body FROM storage.objects" would have passed
    # the old decode/::bytea assertions).
    for q in conn.calls:
        assert "body" not in q.lower(), (
            f"T1.4: inventory query must never touch the body column: {q!r}."
        )


# ----------------------------------------------------------------------------
# A2410-T1.4-NO-STORAGE-OBJECTS-DIRECT — Phase B NEVER uses the
# ``storage.objects`` table to fetch content. This test asserts the content
# collector's code path does not issue such a query (the inventory helper
# may, but the collector must not).
# ----------------------------------------------------------------------------


def test_a2410_t1_4_content_collector_never_reads_storage_objects_directly():
    postgres_storage_inventory = _import_inventory()

    conn = _RecordingConn(
        {
            # The collector must NOT issue any query against storage.objects.
            # If it does, we record it.
            "select bucket_id, name, public, file_size_limit": [],
            "select bucket_id, name, owner, metadata from storage.objects": [],
        }
    )

    # The collector function reads bytes by HTTP only; it must not touch the
    # SQL connection at all when called for content.
    if hasattr(postgres_storage_inventory, "collect_object_content"):
        # Provide a fake HTTP transport; if the collector tries to query SQL,
        # the recording connection will catch it.
        try:
            postgres_storage_inventory.collect_object_content(
                conn,
                bucket="docs",
                path="a.txt",
                http_transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200,
                        content=b"hello world",
                        headers={"content-type": "text/plain"},
                    )
                ),
                bearer_token="synthetic-bearer-token-for-tests-only",
            )
        except Exception:
            # The collector may not exist yet — that itself is the RED state.
            pytest.fail(
                "T1.4: collect_object_content raised (likely missing); "
                "see the recording below for any SQL leak."
            )

        bad = [
            q
            for q in conn.calls
            if "storage.objects" in q.lower() and "metadata" not in q.lower()
        ]
        assert not bad, (
            "T1.4: content collector queried storage.objects directly: "
            f"{bad!r}; plan §4-T1.4 forbids this — content must come from "
            "the Storage API (S3-compat or REST)."
        )


# ----------------------------------------------------------------------------
# A2410-T1.4-REST-FALLBACK-AUTH — Phase B REST fallback authenticates with
# ``Authorization: Bearer <service-role-key>`` and hits a host inside
# ``*.supabase.co`` (plan §4-T1.4 *Tentativa 2 — REST (fallback)*).
# ----------------------------------------------------------------------------


def test_a2410_t1_4_rest_fallback_uses_bearer_token_and_supabase_host():
    """A loopback httpx transport records the request; the collector must
    hit a supabase.co host with the right bearer token."""
    postgres_storage_inventory = _import_inventory()

    seen_requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_requests.append(req)
        # Answer 200 with synthetic listing JSON.
        if req.url.path.endswith("/object/list/docs"):
            return httpx.Response(
                200,
                json=[{"name": "a.txt"}, {"name": "b.txt"}],
                headers={"content-type": "application/json"},
            )
        # Object download.
        return httpx.Response(
            200,
            content=b"synthetic body",
            headers={"content-type": "text/plain"},
        )

    if not hasattr(postgres_storage_inventory, "collect_object_content"):
        pytest.fail(
            "T1.4: core/postgres_storage_inventory.py does not define "
            "collect_object_content; the REST fallback is not implemented."
        )

    try:
        postgres_storage_inventory.collect_object_content(
            None,  # no SQL connection needed for the REST path
            bucket="docs",
            path="a.txt",
            http_transport=httpx.MockTransport(handler),
            bearer_token="synthetic-bearer-token-for-tests-only",
            base_url="https://abcdefgh.supabase.co/storage/v1",
        )
    except Exception as exc:  # pragma: no cover — the dev may raise on bad config
        pytest.fail(
            f"T1.4: REST fallback collector raised: {exc!r}; expected to "
            "speak to the loopback transport with bearer auth."
        )

    assert seen_requests, (
        "T1.4: REST fallback did not issue any HTTP request against the "
        "loopback transport; the collector is not actually contacting the "
        "Storage API."
    )
    for req in seen_requests:
        assert req.url.host.endswith("supabase.co"), (
            f"T1.4: REST fallback hit a non-Supabase host: {req.url.host!r}; "
            "plan §4-T1.4 mandates the *.supabase.co allowlist."
        )
        auth = req.headers.get("authorization", "")
        assert auth.startswith("Bearer "), (
            f"T1.4: REST fallback did not send a Bearer Authorization header; "
            f"got {auth!r}."
        )
        assert "synthetic-bearer-token-for-tests-only" in auth, (
            "T1.4: REST fallback used a different bearer token than the one "
            "passed in (service_role key drift)."
        )


# ----------------------------------------------------------------------------
# A2410-T1.4-REST-LIST-PAGINATION — the REST fallback paginates the listing
# with limit + offset (plan §4-T1.4 *Tentativa 2 — REST (fallback)*).
# ----------------------------------------------------------------------------


def test_a2410_t1_4_rest_fallback_paginates_with_limit_and_offset():
    postgres_storage_inventory = _import_inventory()

    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        # Return an empty list every time — the test only cares about the
        # pagination shape, not the data.
        return httpx.Response(
            200, json=[], headers={"content-type": "application/json"}
        )

    if not hasattr(postgres_storage_inventory, "list_bucket_objects"):
        pytest.fail(
            "T1.4: list_bucket_objects helper missing — REST fallback "
            "pagination is not implemented."
        )

    try:
        # The dev's helper signature is up to them; the test calls the
        # simplest variant (no extra args) and verifies the loopback saw
        # ``limit`` and ``offset`` in the body of the POST.
        postgres_storage_inventory.list_bucket_objects(
            bucket="docs",
            http_transport=httpx.MockTransport(handler),
            bearer_token="synthetic-bearer-token-for-tests-only",
            base_url="https://abcdefgh.supabase.co/storage/v1",
        )
    except TypeError:
        # The helper exists with a different signature — that's fine for
        # the contract; the test still asserts the pagination shape on
        # whatever requests the loopback saw.
        pass

    list_requests = [r for r in seen if r.url.path.endswith("/object/list/docs")]
    assert list_requests, (
        "T1.4: REST fallback did not POST to /storage/v1/object/list/docs."
    )
    body = list_requests[0].content.decode("utf-8", "replace").lower()
    assert "limit" in body and "offset" in body, (
        "T1.4: REST fallback list request body missing 'limit' and/or 'offset' "
        f"parameters: {body!r}."
    )


# ----------------------------------------------------------------------------
# A2410-T1.4-REVIEW-2415-HIGH (Hermes finding: host allowlist bypass) —
# ``host.endswith("supabase.co")`` accepted the ATTACKER domain
# ``notsupabase.co``, leaking the service-role Bearer to a foreign host. The
# allowlist must anchor the suffix with a dot (or the exact apex).
# ----------------------------------------------------------------------------


def test_a2410_t1_4_review_2415_host_allowlist_rejects_attacker_domain():
    """Review #2415: ``notsupabase.co`` raises BEFORE any request is made."""
    postgres_storage_inventory = _import_inventory()

    import pytest as _pytest

    # The attacker look-alike must be rejected before the Bearer leaves.
    with _pytest.raises(ValueError):
        postgres_storage_inventory.collect_object_content(
            None,
            bucket="docs",
            path="a.txt",
            http_transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=b"leaked")
            ),
            bearer_token="synthetic-bearer-token-for-tests-only",
            base_url="https://notsupabase.co/storage/v1",
        )

    # The two legitimate hosts keep passing (project ref + apex).
    ok_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, content=b"hello world")
    )
    postgres_storage_inventory.collect_object_content(
        None,
        bucket="docs",
        path="a.txt",
        http_transport=ok_transport,
        bearer_token="synthetic-bearer-token-for-tests-only",
        base_url="https://abcdefgh.supabase.co/storage/v1",
    )
    postgres_storage_inventory.collect_object_content(
        None,
        bucket="docs",
        path="a.txt",
        http_transport=ok_transport,
        bearer_token="synthetic-bearer-token-for-tests-only",
        base_url="https://supabase.co/storage/v1",
    )


# ----------------------------------------------------------------------------
# A2410-T1.4-REVIEW-2415-MEDIUM (Hermes findings: unbounded reads) —
# ``response.json()`` / ``response.content`` loaded the WHOLE payload with no
# byte cap (OOM vector), and the object collector buffered any object size.
# Both paths must stream with an explicit cap and abort BEFORE buffering past
# the limit.
# ----------------------------------------------------------------------------


def test_a2410_t1_4_review_2415_object_bytes_cap_aborts_before_buffering():
    """Review #2415 (MEDIUM 2): an object larger than max_object_bytes raises."""
    postgres_storage_inventory = _import_inventory()

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 64)

    with pytest.raises(ValueError):
        postgres_storage_inventory.collect_object_content(
            None,
            bucket="docs",
            path="big.bin",
            http_transport=httpx.MockTransport(handler),
            bearer_token="synthetic-bearer-token-for-tests-only",
            base_url="https://abcdefgh.supabase.co/storage/v1",
            max_object_bytes=16,
        )


def test_a2410_t1_4_review_2415_list_response_cap_stops_reading():
    """Review #2415 (MEDIUM 1): the listing response obeys a byte cap."""
    postgres_storage_inventory = _import_inventory()

    big_names = [{"name": f"file-{i}.txt"} for i in range(20)]

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=big_names)

    with pytest.raises(ValueError):
        postgres_storage_inventory.list_bucket_objects(
            bucket="docs",
            http_transport=httpx.MockTransport(handler),
            bearer_token="synthetic-bearer-token-for-tests-only",
            base_url="https://abcdefgh.supabase.co/storage/v1",
            max_response_bytes=16,
        )
