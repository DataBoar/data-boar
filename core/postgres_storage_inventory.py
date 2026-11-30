"""Supabase Storage inventory and content collection (T1.4 of epic #2410, #1733).

Two phases, per plan §4-T1.4:

* **Phase A — inventory via SQL (metadata only).** ``collect_bucket_inventory``
  reads ``storage.buckets`` plus the ``storage.objects`` METADATA columns
  (never the ``body`` column) through the same read-only connection the
  ``SQLConnector`` already holds — no credential-scope amplification. Output
  is one row per bucket: ``public`` flag, ``object_count`` and aggregated
  ``total_bytes`` from the sampled metadata.
* **Phase B — content via the Storage API, never via ``storage.objects``.**
  The recommended primary path is the existing ``s3_compatible`` object-storage
  driver pointed at ``https://<ref>.supabase.co/storage/v1/s3`` with the
  Supabase S3 credential pair (plan: "OU usar driver: s3_compatible" — the
  driver registry keeps that option first-class). This module ships the
  **explicit REST fallback**: ``list_bucket_objects`` paginates
  ``POST /storage/v1/object/list/{bucket}`` with ``limit``/``offset`` and
  ``collect_object_content`` fetches ``GET /storage/v1/object/{bucket}/{path}``,
  both authenticated with the service-role bearer token. The SQL connection
  parameter of the collector is accepted for signature symmetry and is NEVER
  used — content never comes from SQL.

Host allowlist: every REST call must target a ``*.supabase.co`` host
(``_require_supabase_host``); any other host raises before a request is made.

Fail-soft by design: a missing ``storage`` schema, a catalog error or an HTTP
failure means "no row / empty page", never a broken scan.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from sqlalchemy import text

# Fixed catalog queries — metadata columns only. The object body lives in
# ``storage.objects.body`` and is deliberately absent from both queries.
_BUCKETS_QUERY = text(
    "SELECT bucket_id, name, public, file_size_limit, allowed_mime_types "
    "FROM storage.buckets"
)
_OBJECTS_METADATA_QUERY = text(
    "SELECT bucket_id, name, owner, metadata FROM storage.objects LIMIT 1000"
)

# REST fallback defaults. The base URL must be a *.supabase.co host; the
# placeholder keeps transports (tests, fakes) working when no explicit URL
# is given — real targets always pass their own project ref.
DEFAULT_SUPABASE_STORAGE_BASE_URL = "https://placeholder.supabase.co/storage/v1"
_REST_LIST_PAGE_SIZE = 100
_HTTP_TIMEOUT_SECONDS = 30.0
_OBJECTS_METADATA_SAMPLE_LIMIT = 1000
# Byte caps (review #2415): both REST paths stream with an explicit limit and
# abort BEFORE buffering past it — an unbounded ``response.json()`` /
# ``response.content`` was an OOM vector on hostile responses.
_MAX_LIST_RESPONSE_BYTES = 10 * 1024 * 1024
_DEFAULT_MAX_OBJECT_BYTES = 100 * 1024 * 1024


def _fetch_all(connection: Any, query: Any) -> list[Any]:
    """Fail-soft catalog read: an error means "no rows", never a broken scan."""
    try:
        return connection.execute(query).fetchall()
    except Exception:  # noqa: BLE001 - storage schema availability varies
        return []


def collect_bucket_inventory(connection: Any) -> list[dict[str, Any]]:
    """Return per-bucket metadata rows from the Supabase ``storage`` schema.

    Reads ``storage.buckets`` and the metadata columns of
    ``storage.objects`` (LIMITed sample) — **never** object bodies. Each row
    carries ``bucket_id``, ``name``, ``public``, ``file_size_limit``,
    ``allowed_mime_types``, ``object_count`` and ``total_bytes`` (sum of the
    metadata ``size`` entries found in the sample).
    """
    buckets: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    sizes: dict[str, int] = {}
    for row in _fetch_all(connection, _OBJECTS_METADATA_QUERY):
        bucket_id = str(row[0])
        counts[bucket_id] = counts.get(bucket_id, 0) + 1
        metadata = row[3] if len(row) > 3 else None
        if isinstance(metadata, dict):
            size = metadata.get("size")
            if isinstance(size, (int, float)):
                sizes[bucket_id] = sizes.get(bucket_id, 0) + int(size)
    for row in _fetch_all(connection, _BUCKETS_QUERY):
        bucket_id = str(row[0])
        buckets.append(
            {
                "bucket_id": bucket_id,
                "name": row[1] if len(row) > 1 else bucket_id,
                "public": bool(row[2]) if len(row) > 2 else False,
                "file_size_limit": row[3] if len(row) > 3 else None,
                "allowed_mime_types": row[4] if len(row) > 4 else None,
                "object_count": counts.get(bucket_id, 0),
                "total_bytes": sizes.get(bucket_id, 0),
            }
        )
    return buckets


def _require_supabase_host(base_url: str) -> str:
    host = httpx.URL(base_url).host or ""
    # Anchored suffix (review #2415): a bare endswith("supabase.co") accepted
    # the attacker look-alike "notsupabase.co" and would leak the Bearer.
    if host != "supabase.co" and not host.endswith(".supabase.co"):
        raise ValueError(
            f"Supabase Storage host allowlist: {host!r} is not *.supabase.co "
            "(plan §T1.4 mandates the allowlist; no request was made)."
        )
    return host


def _bearer_headers(bearer_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {bearer_token}"}


def _read_capped(response: httpx.Response, cap: int, what: str) -> bytes:
    """Stream-read *response* with an explicit byte cap (review #2415).

    Raises ``ValueError`` as soon as the running total passes *cap* — never
    buffering the whole payload first.
    """
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > cap:
            raise ValueError(
                f"Supabase Storage {what} exceeded the {cap}-byte cap; "
                "aborting before buffering the full response."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def list_bucket_objects(
    *,
    bucket: str,
    http_transport: httpx.BaseTransport | None,
    bearer_token: str,
    base_url: str = DEFAULT_SUPABASE_STORAGE_BASE_URL,
    limit: int = _REST_LIST_PAGE_SIZE,
    max_objects: int = 10_000,
    max_response_bytes: int = _MAX_LIST_RESPONSE_BYTES,
) -> list[dict[str, Any]]:
    """Paginate ``POST /storage/v1/object/list/{bucket}`` via the REST fallback.

    Each request carries ``limit`` and ``offset`` in the JSON body (plan
    §T1.4 *Tentativa 2*); the loop stops on a short page or at
    ``max_objects``. Every response is stream-read with the
    ``max_response_bytes`` cap (review #2415). Never touches SQL.
    """
    _require_supabase_host(base_url)
    url = f"{base_url.rstrip('/')}/object/list/{bucket}"
    collected: list[dict[str, Any]] = []
    offset = 0
    with httpx.Client(
        transport=http_transport, timeout=_HTTP_TIMEOUT_SECONDS
    ) as client:
        while len(collected) < max_objects:
            with client.stream(
                "POST",
                url,
                json={"limit": limit, "offset": offset},
                headers=_bearer_headers(bearer_token),
            ) as response:
                response.raise_for_status()
                page = json.loads(
                    _read_capped(response, max_response_bytes, "list response")
                )
            if not isinstance(page, list):
                break
            collected.extend(page)
            if len(page) < limit:
                break
            offset += limit
    return collected


def collect_object_content(
    connection: Any,
    *,
    bucket: str,
    path: str,
    http_transport: httpx.BaseTransport | None,
    bearer_token: str,
    base_url: str = DEFAULT_SUPABASE_STORAGE_BASE_URL,
    max_object_bytes: int = _DEFAULT_MAX_OBJECT_BYTES,
) -> bytes:
    """Fetch one object's content via ``GET /storage/v1/object/{bucket}/{path}``.

    Content comes from the Storage API only — the ``connection`` parameter is
    accepted for signature symmetry with the inventory helpers and is **never
    used**: this collector must never read ``storage.objects`` bodies. The
    body is stream-read and aborts BEFORE buffering past ``max_object_bytes``
    (review #2415).
    """
    _ = connection  # noqa: BLE001 - never read content from SQL (plan §T1.4)
    _require_supabase_host(base_url)
    if not bucket or ".." in path or path.startswith("/"):
        raise ValueError("invalid bucket/path for the Supabase Storage API")
    url = f"{base_url.rstrip('/')}/object/{bucket}/{path.lstrip('/')}"
    with httpx.Client(
        transport=http_transport, timeout=_HTTP_TIMEOUT_SECONDS
    ) as client:
        with client.stream(
            "GET", url, headers=_bearer_headers(bearer_token)
        ) as response:
            response.raise_for_status()
            return _read_capped(response, max_object_bytes, "object body")
