"""Black-box acceptance tests for the RAG/pgvector table detector (T1.5, epic #2410).

Source: ``docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`` §4 (T1.5) and issue #1734.
The detector follows the plan §T1.5 heuristic:

* A table is a **RAG table** when ``information_schema.columns`` has a column
  with ``udt_name = 'vector'`` **and** an additional text/varchar/bytea column
  on the same table (the "embedding + content" pattern).
* The text/chunk column is scanned via ``scanner.scan_column`` — **no** change
  to detection logic, no scanning of the ``vector`` column itself.
* The isolation check **reuses** ``core/postgres_exposure_lens.py`` from T1.3
  for the RLS / permissive-policy signal.

What this acceptance suite checks (oracle per case, run before the dev lands T1.5):

- **A2410-T1.5-DETECTOR-MODULE-EXISTS** — ``core/rag_table_detector.py`` exists
  and exposes ``detect_rag_tables(connection) -> list[dict]`` (or any public
  symbol with that shape; the QA oracle imports the module).
- **A2410-T1.5-POSITIVE-CASE** — given a fake schema where ``documents`` has
  columns ``embedding vector(1536)`` and ``content text``, the detector flags
  it as a RAG table.
- **A2410-T1.5-NEGATIVE-CASE** — a table with only ``vector`` columns and no
  text/varchar/bytea column is **not** flagged (e.g. an embeddings-only
  lookup table).
- **A2410-T1.5-NO-VECTOR-COLUMN** — a table with text/varchar but **no**
  ``vector`` column is not flagged (the heuristic requires both, per plan §T1.5).
- **A2410-T1.5-TEXT-COLUMN-IS-SCAN-TARGET** — when the detector returns a RAG
  table, it also identifies the **text column** (the one that goes to
  ``scan_column``). The detector never returns the ``vector`` column as the
  scan target.
- **A2410-T1.5-REUSES-LENS** — the RAG detector calls the T1.3 lens for the
  isolation check (plan §T1.5 *Checagem de isolamento*: "**reusa**
  core/postgres_exposure_lens.py de T1.3"). The QA oracle checks that the
  detector's public surface takes the lens as a dependency (constructor
  injection or default import) so it cannot drift away from T1.3.

How it talks to the system: a fake SQLAlchemy connection answering the
``information_schema.columns`` query deterministically. No real Postgres. The
isolation lens is **injected** by the QA test (so we never depend on the
T1.3 module being shipped — T1.5 is independent in the test path even though
the production code reuses T1.3).

Pending marker: ``xfail(strict=True, raises=AssertionError)``. Today the
module does not exist — once the dev ships it, each mark is removed. A
passing marked test is ``XPASS(strict)`` and fails the run, exactly the
#2400 contract.
"""

from __future__ import annotations

from typing import Any

import pytest


def pending(case: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=f"2410 T1.5 pending: {case} (rag_table_detector not shipped yet)",
    )


def _import_detector():
    """Import the detector or raise AssertionError (xfail match).

    Today the module does not exist; the import raises ``ModuleNotFoundError``
    which is NOT an ``AssertionError`` — pytest would surface the test as a
    real failure rather than a clean xfail. The wrap turns the missing-module
    state into the same AssertionError the other cases raise, matching the
    #2400 contract.
    """
    try:
        import core.rag_table_detector as detector

        return detector
    except ModuleNotFoundError as exc:
        raise AssertionError(
            f"T1.5: core/rag_table_detector.py is missing ({exc!s}); plan "
            "§4-T1.5 *Saídas* requires this module."
        ) from exc


class _FakeResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeConn:
    """Routes a single ``information_schema.columns`` SELECT to a row set."""

    def __init__(self, columns_rows: list[tuple]) -> None:
        self._rows = columns_rows
        self.calls: list[str] = []

    def execute(self, stmt: Any, params: dict | None = None) -> _FakeResult:
        sql = str(stmt).lower()
        self.calls.append(sql)
        if "information_schema.columns" in sql:
            return _FakeResult(self._rows)
        return _FakeResult([])

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _columns(rows: list[tuple]) -> _FakeConn:
    """Convenience: a connection that answers only the columns query."""
    return _FakeConn(rows)


# ----------------------------------------------------------------------------
# A2410-T1.5-DETECTOR-MODULE-EXISTS — the module is importable and exports
# the public detector function.
# ----------------------------------------------------------------------------


def test_a2410_t1_5_rag_table_detector_module_imports():
    detector = _import_detector()

    public_callables = [
        name
        for name in dir(detector)
        if not name.startswith("_")
        and callable(getattr(detector, name, None))
        and name not in {"annotations"}
    ]
    assert public_callables, (
        "T1.5: core/rag_table_detector.py must export at least one public "
        "callable (the detector)."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-POSITIVE-CASE — embedding + content on the same table → flag.
# ----------------------------------------------------------------------------


def test_a2410_t1_5_table_with_vector_and_text_column_is_flagged_as_rag():
    detector = _import_detector()

    conn = _columns(
        [
            # schema, table, column, udt_name
            ("public", "documents", "embedding", "vector"),
            ("public", "documents", "content", "text"),
            ("public", "documents", "id", "uuid"),
        ]
    )
    rag_tables = detector.detect_rag_tables(conn)
    names = [
        t.get("table") if isinstance(t, dict) else getattr(t, "table", None)
        for t in rag_tables
    ]
    assert "documents" in names, (
        "T1.5: 'documents' (vector + text columns) must be flagged as a RAG "
        "table; the plan §T1.5 heuristic requires both columns."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-NEGATIVE-CASE — vector without text is not a RAG table.
# ----------------------------------------------------------------------------


def test_a2410_t1_5_table_with_only_vector_columns_is_not_rag():
    detector = _import_detector()

    conn = _columns(
        [
            # Embeddings-only lookup table (no text/varchar/bytea).
            ("public", "embedding_lookup", "id", "uuid"),
            ("public", "embedding_lookup", "vec", "vector"),
        ]
    )
    rag_tables = detector.detect_rag_tables(conn)
    names = [
        t.get("table") if isinstance(t, dict) else getattr(t, "table", None)
        for t in rag_tables
    ]
    assert "embedding_lookup" not in names, (
        "T1.5: a vector-only table must NOT be flagged as RAG (plan §T1.5: "
        "the heuristic requires a text/varchar/bytea sibling)."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-NO-VECTOR-COLUMN — text-only table is not RAG either.
# ----------------------------------------------------------------------------


def test_a2410_t1_5_table_with_only_text_columns_is_not_rag():
    detector = _import_detector()

    conn = _columns(
        [
            ("public", "articles", "id", "uuid"),
            ("public", "articles", "body", "text"),
        ]
    )
    rag_tables = detector.detect_rag_tables(conn)
    names = [
        t.get("table") if isinstance(t, dict) else getattr(t, "table", None)
        for t in rag_tables
    ]
    assert "articles" not in names, (
        "T1.5: a table with only text columns must NOT be flagged as RAG "
        "(plan §T1.5: the heuristic requires the vector column)."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-TEXT-COLUMN-IS-SCAN-TARGET — when the detector flags a RAG
# table, the text column is the one scan_column would scan, not the
# vector column.
# ----------------------------------------------------------------------------


def test_a2410_t1_5_detected_rag_table_names_its_text_column_for_scan():
    detector = _import_detector()

    conn = _columns(
        [
            ("public", "documents", "embedding", "vector"),
            ("public", "documents", "content", "text"),
            ("public", "documents", "raw", "bytea"),
        ]
    )
    rag_tables = detector.detect_rag_tables(conn)
    documents = next(
        (
            t
            for t in rag_tables
            if (t.get("table") if isinstance(t, dict) else getattr(t, "table", None))
            == "documents"
        ),
        None,
    )
    assert documents is not None, "T1.5: documents missing from RAG detection."
    text_col = (
        documents.get("text_column")
        if isinstance(documents, dict)
        else getattr(documents, "text_column", None)
    )
    assert text_col in {"content", "raw"}, (
        f"T1.5: detector must name a non-vector column (content/raw) as the "
        f"scan target; got {text_col!r}. Plan §T1.5 forbids scanning the "
        "vector column."
    )
    assert text_col != "embedding", (
        "T1.5: detector returned 'embedding' (the vector column) as the "
        "scan target — plan §T1.5 forbids this."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-REUSES-LENS — the detector takes the T1.3 lens as a dependency
# so the isolation check cannot drift from the canonical exposure logic.
# ----------------------------------------------------------------------------


def test_a2410_t1_5_detector_accepts_injected_exposure_lens_dependency():
    detector = _import_detector()

    sentinel_lens = object()  # identity check below.

    # The detector must accept the lens as a parameter (or expose a
    # constructor / module-level setter) so the QA test can inject a stub.
    injectables = []
    for name in ("__init__", "detect_rag_tables", "with_lens", "set_lens"):
        attr = getattr(detector, name, None)
        if attr is None:
            continue
        try:
            import inspect

            sig = inspect.signature(attr)
            for pname in sig.parameters:
                if "lens" in pname.lower():
                    injectables.append((name, pname))
        except (TypeError, ValueError):
            pass

    assert injectables, (
        "T1.5: detector does not accept an exposure-lens dependency at all; "
        "plan §T1.5 mandates reuse of core/postgres_exposure_lens.py from T1.3."
    )

    # Call the detector with the sentinel lens as the dependency and verify
    # the sentinel was the one used (the dev may store it on the instance
    # or pass it through). We accept any of: instance attribute
    # ``self._lens``, ``self.lens``; module attribute ``detector.lens``.
    method = detector.detect_rag_tables
    try:
        # Try to invoke with the lens kwarg; the dev's signature decides
        # the kwarg name, so we try a few.
        for _, pname in injectables:
            try:
                method(_columns([]), **{pname: sentinel_lens})
                break
            except TypeError:
                continue
    except Exception:
        # We only care about the shape, not the result.
        pass

    found = (
        getattr(detector, "lens", None) is sentinel_lens
        or getattr(detector, "_lens", None) is sentinel_lens
    )
    assert found, (
        "T1.5: detector accepted a lens parameter but did not retain the "
        "dependency (no module-level 'lens' / '_lens' attribute); the QA "
        "test cannot inject a stub lens, which means the production code "
        "can drift away from T1.3 silently."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-REVIEW-2416-HIGH (Hermes finding: unbounded catalog read) —
# ``_fetch_columns`` used ``fetchall()`` with no LIMIT/cap on
# ``information_schema.columns``: a hostile catalog is an OOM vector. The
# detector must process at most MAX_CATALOG_ROWS (query LIMIT + hard slice).
# ----------------------------------------------------------------------------


def test_a2410_t1_5_review_2416_catalog_read_is_capped():
    """Review #2416: 15000 catalog rows never yield more than the cap."""
    detector = _import_detector()

    rows: list[tuple] = []
    for i in range(7500):
        rows.append(("public", f"t{i}", "embedding", "vector"))
        rows.append(("public", f"t{i}", "content", "text"))
    rag_tables = detector.detect_rag_tables(_columns(rows))

    max_rows = getattr(detector, "MAX_CATALOG_ROWS", None)
    assert max_rows, "T1.5 review #2416: detector must expose MAX_CATALOG_ROWS."
    assert len(rag_tables) == max_rows // 2, (
        f"T1.5 review #2416: with {len(rows)} catalog rows the detector "
        f"processed more than the {max_rows}-row cap (got {len(rag_tables)} "
        "RAG tables); _fetch_columns must LIMIT the catalog read."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-REVIEW-2416-MEDIUM (Hermes finding: global lens mutation) —
# every ``detect_rag_tables(exposure_lens=...)`` call overwrote the module
# global, so concurrent scans could pick each other's lens. The injected lens
# must be CALL-SCOPED: a call without the parameter always uses the canonical
# default module, never the lens a previous call left behind.
# ----------------------------------------------------------------------------


class _CountingLens:
    def __init__(self) -> None:
        self.calls = 0

    def correlate_exposure_for_table(self, connection, findings):
        self.calls += 1
        return findings


class _SchemaCapturingLens:
    def __init__(self) -> None:
        self.last_findings: list[dict] | None = None

    def correlate_exposure_for_table(self, connection, findings):
        self.last_findings = list(findings)
        return findings


def test_rag_isolation_probe_passes_table_schema_to_exposure_lens():
    """Non-public RAG tables must scope the T1.3 lens probe by schema, not default public."""
    detector = _import_detector()
    lens = _SchemaCapturingLens()
    conn = _columns(
        [
            ("app", "documents", "embedding", "vector"),
            ("app", "documents", "content", "text"),
        ]
    )
    detector.detect_rag_tables(conn, exposure_lens=lens)
    assert lens.last_findings is not None, "exposure lens must run for RAG isolation"
    assert lens.last_findings[0].get("schema") == "app"
    assert lens.last_findings[0].get("table") == "documents"


def test_a2410_t1_5_review_2416_injected_lens_is_call_scoped():
    """Review #2416: a later call without the parameter never reuses it."""
    detector = _import_detector()

    counting = _CountingLens()
    conn = _columns(
        [
            ("public", "documents", "embedding", "vector"),
            ("public", "documents", "content", "text"),
        ]
    )
    detector.detect_rag_tables(conn, exposure_lens=counting)
    assert counting.calls == 1, (
        "T1.5 review #2416: the injected lens must be used by its own call."
    )

    # The next call WITHOUT the parameter must use the canonical default
    # lens, not the lens left behind by the previous call.
    detector.detect_rag_tables(conn)
    assert counting.calls == 1, (
        "T1.5 review #2416: a call without exposure_lens reused the lens "
        "injected by a previous call — the module-level mutation leaks "
        "between concurrent scans."
    )


# ----------------------------------------------------------------------------
# A2410-T1.5-REVIEW-2416-LOW (Hermes findings) —
# (a) the broad ``except Exception`` around the catalog read swallowed
#     programming errors: a broken connection must PROPAGATE (only genuine
#     database errors keep the fail-soft contract);
# (b) ``text_columns[0]`` was an undocumented arbitrary pick — the heuristic is
#     now documented (first sibling by catalog order) and an optional
#     ``preferred_text_column`` lets the caller pin the scan target.
# ----------------------------------------------------------------------------


def test_a2410_t1_5_review_2416_programming_errors_propagate():
    """Review #2416: an ``AttributeError`` from the connection propagates."""
    detector = _import_detector()

    class _BrokenConn:
        def execute(self, stmt, params=None):
            raise AttributeError("broken connection — programming error")

    with pytest.raises(AttributeError):
        detector.detect_rag_tables(_BrokenConn())


def test_a2410_t1_5_review_2416_preferred_text_column_is_honoured():
    """Review #2416: ``preferred_text_column`` pins the scan target."""
    detector = _import_detector()

    conn = _columns(
        [
            ("public", "documents", "embedding", "vector"),
            ("public", "documents", "content", "text"),
            ("public", "documents", "raw", "bytea"),
        ]
    )
    rag_tables = detector.detect_rag_tables(conn, preferred_text_column="raw")
    documents = next(
        (
            t
            for t in rag_tables
            if (t.get("table") if isinstance(t, dict) else getattr(t, "table", None))
            == "documents"
        ),
        None,
    )
    assert documents is not None
    text_col = (
        documents.get("text_column")
        if isinstance(documents, dict)
        else getattr(documents, "text_column", None)
    )
    assert text_col == "raw", (
        f"T1.5 review #2416: preferred_text_column='raw' must win over the "
        f"catalog-order pick; got {text_col!r}."
    )
