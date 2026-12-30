# Database compatibility matrix — engines served by the SQL connector

Source of truth for what the scanner's `SQLConnector` (`connectors/sql_connector.py`)
actually supports per engine family, and what is **assumed** vs **measured**. Facts
verified in `origin/main` on 2026-11-30 (`docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md` §1):

- `DRIVER_MAP` resolves `postgresql` → `postgresql+psycopg2`; the same map carries the
  base dialects of the other families below.
- `connectors/sql_sampling.py` plans sampling per dialect: PostgreSQL emits
  `TABLESAMPLE SYSTEM (p) … LIMIT n` for large tables (percent via
  `DATA_BOAR_PG_TABLESAMPLE_SYSTEM_PERCENT`); DuckDB and CockroachDB use plain `LIMIT`.
- `connectors/sql_table_row_estimate.py` reads `pg_class.reltuples` for PostgreSQL;
  other dialects have their own branch.
- `core/findings_sink.py` treats `postgresql` as a target type (`postgres` alias
  included); `core/connector_registry.py` maps it; `core/extras_runtime.py` requires
  the `postgres` extra (`psycopg2-binary`).

This matrix is the **B-axis layer inside the family** (per variant); the sparse
A×B platform × engine grid lives in `docs/plans/PLAN_DATABASE_COMPAT_MATRIX.md`
(internal plan file — linked from `docs/README.md`, not from external-tier docs).

## Status vocabulary (closed set)

Every cell carries exactly one status token — no others are allowed:

| Token | Meaning |
| ----- | ------- |
| `tested` | A smoke of this capability ran against a real instance (container or lab) and passed; the run is recorded on the issue. |
| `assumed-wire-compat` | The dialect is resolved by the connector's driver map (or documented wire-compatible), but no smoke has run yet — the assumption is explicit, never silent. |
| `not-tested` | No environment was exercised; compatibility is neither confirmed nor denied. Do not upgrade this token without a recorded smoke. |
| `not-supported` | The capability is known to fail or not exist on this variant; the documented fallback applies. |

**Policy — never silent:** a variant without a recorded smoke stays `not-tested`; a
capability that fails on a variant is recorded with its fallback (never hidden), and
smoke results upgrade cells one at a time.

## PostgreSQL family (epic #2410, plan `docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md` — internal)

**T1 posture lenses (exposure, RAG catalog, Supabase Storage phase A)** are **wired into the main
`SQLConnector` PostgreSQL scan path** when Enterprise licensing allows (`postgres_exposure_lens`).
Operator-facing behavior and tier gates:
[TECH_GUIDE.md — T1 PostgreSQL features](TECH_GUIDE.md#t1-postgresql-features-posture-storage-inventory-rag-detector),
[USAGE.md — T1 PostgreSQL features](USAGE.md#t1-postgresql-features-posture-storage-inventory-rag-detector).
Portuguese mirrors:
[TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md#t1-postgresql-features-posture-storage-inventory-rag-detector),
[USAGE.pt_BR.md](USAGE.pt_BR.md#t1-postgresql-features-posture-storage-inventory-rag-detector).

Baseline facts (verified in `origin/main`, 2026-11-30): every `type: database` target
with `driver: postgresql` (alias `postgres`) already flows through the `SQLConnector`
with hostaddr guard pins, per-session `statement_timeout`, `TABLESAMPLE SYSTEM`
sampling for large tables, and the `pg_class.reltuples` row estimator. No parallel
connector exists or is planned. Premise smokes pending per the plan §4-T1.1; the lab
farm is out of scope for this document, so every unexercised cell below is explicitly
`not-tested`.

| Variant | Wire protocol confirmed | Smoke test run | Connection modes tested | Known gotchas |
| ------- | ----------------------- | -------------- | ----------------------- | ------------- |
| Postgres vanilla | `assumed-wire-compat` (canonical `postgresql+psycopg2` driver map) | `not-tested` | `not-tested` (direct) | None known; baseline for the whole family. |
| CockroachDB ([#1361](https://github.com/DataBoar/data-boar/issues/1361)) | `assumed-wire-compat` (PG wire) | `not-tested` | `not-tested` | Sampling is plain `LIMIT` (no `TABLESAMPLE`) — already the behavior of `connectors/sql_sampling.py`. |
| Aurora PG ([#1361](https://github.com/DataBoar/data-boar/issues/1361)) | `assumed-wire-compat` (PG wire) | `not-tested` | `not-tested` | None recorded beyond the family baseline. |
| Supabase ([#1731](https://github.com/DataBoar/data-boar/issues/1731)) | `assumed-wire-compat` (PG wire) | `not-tested` | `not-tested` — direct / session pooler / **transaction pooler** | **Transaction pooler gotcha (plan §T1.1 [V]):** the transaction pooler may reject **prepared statements** and persistent sessions; the `SQLConnector` sets `SET LOCAL statement_timeout` per transaction, which can fail there. Safe strategy in that mode: plain `LIMIT` sampling via `connectors/sql_sampling.py` (no `TABLESAMPLE`) — never raise silently. The three connection modes are an explicit smoke premise of #1731. |
| Neon ([#1731](https://github.com/DataBoar/data-boar/issues/1731)) | `assumed-wire-compat` (PG wire) | `not-tested` | `not-tested` | Serverless branching; same pooler class as Supabase to confirm by smoke. |
| AlloyDB ([#1731](https://github.com/DataBoar/data-boar/issues/1731)) | `assumed-wire-compat` (PG wire) | `not-tested` | `not-tested` | None recorded beyond the family baseline. |
| Redshift ([#2403](https://github.com/DataBoar/data-boar/issues/2403)) | `assumed-wire-compat` (PG wire, divergent dialect) | `not-tested` | `not-tested` | **`TABLESAMPLE` is not supported** (AWS docs, raised in #2403) → sampling must be plain `LIMIT` (planned branch in `sql_sampling.py`, task T1.2). **`pg_class.reltuples` is unavailable** → the row estimator falls back to `SVV_TABLE_INFO` or `None` with a recorded `row_estimate_unavailable` (task T1.2). |
| Timescale ([#2403](https://github.com/DataBoar/data-boar/issues/2403)) | `not-tested` | `not-tested` | `not-tested` | TimescaleDB extension layer; confirm `TABLESAMPLE` and `pg_class.reltuples` on the test image (plan §T1.1 premise). |
| Greenplum ([#2403](https://github.com/DataBoar/data-boar/issues/2403)) | `not-tested` | `not-tested` | `not-tested` | Confirm `TABLESAMPLE` and `pg_class.reltuples` with the image version (plan §T1.1 premise); distributed tables may behave differently. |
| YugabyteDB ([#2403](https://github.com/DataBoar/data-boar/issues/2403)) | `not-tested` | `not-tested` | `not-tested` | Confirm `TABLESAMPLE` and `pg_class.reltuples` with the image version (plan §T1.1 premise). |
| Citus ([#2403](https://github.com/DataBoar/data-boar/issues/2403)) | `not-tested` | `not-tested` | `not-tested` | `TABLESAMPLE` on distributed tables is a premise to confirm on real images (task T1.2 marks it); plain `LIMIT` until then. |
| Cloud SQL for PostgreSQL ([#2403](https://github.com/DataBoar/data-boar/issues/2403)) | `not-tested` | `not-tested` | `not-tested` | Google Cloud SQL (PostgreSQL edition); no environment exercised yet. |
| Lakebase ([#2403](https://github.com/DataBoar/data-boar/issues/2403), [#2298](https://github.com/DataBoar/data-boar/issues/2298)) | `not-tested` | `not-tested` | `not-tested` | Databricks Lakebase; PostgreSQL-compatible surface to confirm by smoke. |
| EDB ([#2403](https://github.com/DataBoar/data-boar/issues/2403)) | `not-tested` | `not-tested` | `not-tested` | EnterpriseDB Postgres; no environment exercised yet. |

Capability reading per variant follows the columns above: **connects** = wire
protocol cell, **discovers** = catalog visibility (covered by the family baseline
`information_schema` walk), **samples** = the `TABLESAMPLE`/`LIMIT` strategy recorded
in the gotchas, **estimates** = the `pg_class.reltuples` (or documented fallback)
behavior recorded in the gotchas.

## MySQL / MariaDB family

Base dialects resolved by `DRIVER_MAP` (`mysql`, `mariadb` — extras `mysql` /
`mariadb` in `pyproject.toml`). Per-variant smoke pending; grid-level coverage stays
in `docs/plans/PLAN_DATABASE_COMPAT_MATRIX.md` (internal plan file).

| Variant | Wire protocol confirmed | Smoke test run | Connection modes tested | Known gotchas |
| ------- | ----------------------- | -------------- | ----------------------- | ------------- |
| MySQL | `assumed-wire-compat` (driver map) | `not-tested` | `not-tested` | None recorded. |
| MariaDB | `assumed-wire-compat` (driver map) | `not-tested` | `not-tested` | None recorded. |

## MSSQL family

Base dialect resolved by `DRIVER_MAP` (`mssql` → `mssql+pymssql`, with the `pyodbc`
optional spelling — extras `mssql` / `mssql-pyodbc`).

| Variant | Wire protocol confirmed | Smoke test run | Connection modes tested | Known gotchas |
| ------- | ----------------------- | -------------- | ----------------------- | ------------- |
| SQL Server | `assumed-wire-compat` (driver map) | `not-tested` | `not-tested` | `pymssql` is the default spelling; `pyodbc` requires the explicit extra/driver. |

## Oracle family

Base dialect resolved by `DRIVER_MAP` (extra `oracle` — `oracledb`).

| Variant | Wire protocol confirmed | Smoke test run | Connection modes tested | Known gotchas |
| ------- | ----------------------- | -------------- | ----------------------- | ------------- |
| Oracle | `assumed-wire-compat` (driver map) | `not-tested` | `not-tested` | None recorded. |

## Maintenance

Upgrading a cell from `not-tested` (or `assumed-wire-compat`) to `tested` requires a
recorded smoke (container or lab) referenced from the variant's issue; anything else
stays as declared — never silent. Sampling-dialect changes land with their matrix row
edit in the same change (task T1.2 of `docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`,
internal plan file).
