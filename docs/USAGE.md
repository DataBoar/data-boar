# Data Boar: Enterprise Data Discovery & Risk Governance Engine

This page is the **operator usage guide**: **CLI**, **web API and dashboard**, **configuration** (targets, sampling, detection, credentials), and **deliverables** (Excel, heatmap, executive Markdown, evidence manifest — current and previous sessions). It complements the [technical guide](TECH_GUIDE.md) and the [root README](../README.md). Install identity and PyPI **`data-boar`**: [CONTRIBUTING.md](../CONTRIBUTING.md#repository-and-install-identity-data-boar).

**Data Boar** is **compliance-aware discovery and mapping** of personal and sensitive data across databases, files, APIs, and shares (**LGPD**, **GDPR**, **CCPA**, **GLBA**, and configurable frameworks — not LGPD-only). Deliverables are **GRC-adjacent** (executive narrative, APG-style priorities, evidence manifests): they support **risk assessment** and **compliance discovery** workflows; they do **not** replace legal counsel or a full enterprise GRC platform. The repository still ships the historical **`lgpd_crawler`** Python package for imports — implementation detail, not the product name.

**Warehouse and enterprise SQL:** The same engine covers **SQLAlchemy** database targets (**Microsoft SQL Server**, **PostgreSQL**, **MySQL/MariaDB**, **Oracle**, …) and optional **Snowflake** (install with ``uv sync --extra bigdata`` — [Snowflake (optional)](#snowflake-optional-bigdata)). Sampling uses **per-engine timeouts** and documented hints (e.g. MySQL **`/*+ MAX_EXECUTION_TIME(N) */`** and PostgreSQL **`SET LOCAL statement_timeout`** — see **SRE sampling** under global options). If **your** DBA policy uses **read-uncommitted** reads (for example **`NOLOCK`** hints in connector SQL), record that in **runbooks** and in **`scan_manifest_*.yaml`** / evidence text so stakeholders see **attributed posture**, not silent isolation semantics.

**Português (Brasil):** [USAGE.pt_BR.md](USAGE.pt_BR.md)

---

## 1. Command-line interface (CLI)

The main entry point is `main.py`.

### Arguments

<!-- markdownlint-disable MD060 -->
| Argument                | Default           | Description                                                                                                                                                                                                                                                                         |
| ---                     | ---               | ---                                                                                                                                                                                                                                                                                 |
| `--demo`                | *(flag)*          | **Zero-config demo:** creates a temp workspace under `/tmp/data_boar_demo/` (or the OS temp dir) with `demo.config.yaml`, a synthetic filesystem corpus, reports, SQLite DB, and `api.audit_logs` under that tree; runs an initial scan and starts the dashboard on loopback. **Ignores `config.yaml` in the current working directory.** Implies `--web` and `--allow-insecure-http`. Temp files are removed on exit. Incompatible with `--validate-config`, `--reset-data`, `--export-audit-trail`, `--export-dsar`, and `--diff`. |
| `--config`              | `config.yaml`     | Path to the configuration file (YAML or JSON). Used for both one-shot audit and to resolve `api.port` / `api.host` when starting the web server.                                                                                                                                    |
| `--web`                 | *(flag)*          | Start the REST API server instead of running a one-shot audit.                                                                                                                                                                                                                      |
| `--port`                | `8088`            | Port for the API when `--web` is set. Can be overridden by `api.port` in config unless you pass `--port` explicitly. Ignored in one-shot mode.                                                                                                                                      |
| `--host`                | *(resolved)*      | Bind address when `--web` is set (e.g. `127.0.0.1`, `0.0.0.0`). **Overrides** `api.host` and `API_HOST`. If omitted: `api.host` → `API_HOST` → default **`127.0.0.1`**. Ignored in one-shot mode. See §2.                                                                           |
| `--https-cert-file`     | *(none)*          | PEM certificate path for TLS when `--web` is set; requires `--https-key-file` (or `api.https_cert_file` / `api.https_key_file`). TLS **≥ 1.2**. Without both files, startup **fails** unless you pass `--allow-insecure-http`. Optional `api.https_cert_fingerprint_sha256` (hex scalar or list) allow-lists the leaf cert SHA-256; omit = observe-only; any list match OK (rotation). |
| `--https-key-file`      | *(none)*          | PEM private key path for TLS when `--web` is set; paired with `--https-cert-file` or config keys above.                                                                                                                                                                             |
| `--allow-insecure-http` | *(flag)*          | **Explicit risk acceptance:** serve the dashboard over **plaintext HTTP** (sniffing/tampering risk). Prefer TLS or a reverse proxy in production. Same effect as `api.allow_insecure_http: true`. The default **Docker** `CMD` passes this so the image runs without mounted certs. |
| `--validate-config`     | *(flag)*          | Pre-flight: parse config, check each target’s connector type/driver and required keys; **WARN** on unset `*_from_env` vars and missing optional SQL driver packages (offline import probe; e.g. `psycopg2` / `data-boar[postgres]`). Also **WARN**/OK for rust-regex-stage / accelerator readiness (#1411 / #1414); on paid tiers, **WARN** if `boar_fast_filter` is missing (same class as optional SQL drivers; PyPI uses pure-Python fallback). **Creates** missing directories for `report.output_dir`, the parent of `sqlite_path`, and (when `learned_patterns.enabled`) the parent of `learned_patterns.output_file` **only when the config is valid**. On **`[INVALID]`** (unknown connector, missing required keys, …) those directories, the SQLite file, and the integrity-anchor tables are **not** created. No network or scan DB on the invalid path. Exit **0** with `[OK]` or **1** with `[INVALID]`. Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--export-dsar`, `--regenerate-report`, and `--prefilter-status`. |
| `--plan`                | *(flag)*          | **Scan plan (dry-run):** enumerate SQL/Snowflake **catalog** (tables/columns — `discover()` / Snowflake `_list_tables`+`_get_columns`; **no** `sample()` / no findings), TCP-connect **RTT** to each target `host`:`port` (one handshake; not a port scan) **only after** the same outbound SSRF guard as a live scan (`resolve_and_validate_outbound_url` / `allow_private_networks` — loopback, RFC1918, and link-local are **skipped and reported**, not probed, unless the target opts in; TCP connect uses the **guard-pinned IP**, not a second DNS lookup), classify **local** (loopback or RTT **< 5 ms**) / **lan** (5–20 ms) / **remote** (RTT **≥ 20 ms**), and print an **RTT-floor** time estimate. Cost model matches the engine: **1 sample query per column** + **1 `estimate_table_rows` per table** (SQLAlchemy) + catalog `get_columns` per table; Snowflake has no row-estimate query. Floor = `round_trips × RTT` + `inter_query_delay_ms` per column. **Warns** (does **not** abort) when the floor is **≥ 10 min**, or the target is **remote** with RTT **≥ 50 ms** and **≥ 200** columns. Wall-clock is usually higher (query time). Incompatible with `--web`, `--validate-config`, `--reset-data`, exports, `--diff`, `--prefilter-status`, and `--resume`. Exit **0**. |
| `--resume`              | `SESSION`         | Resume an **interrupted** SQL/Snowflake scan session (UUID in `scan_sessions`): skip tables already **completed** in that session, continue the rest (#1330). Does **not** use filesystem content fingerprints (ADR-0051). In a session that ended (**`completed`** or **`completed_errors`**), only the targets that failed or were not fully read run again; without one, it is a **no-op** (does not re-scan). A file that had no reader counts as not read once it changes or the reader is installed. Unknown UUID → exit **2**. Incompatible with `--plan`, `--web`, `--reset-data`, `--validate-config`, `--diff`, and `--prefilter-status`. |
| `--check-extras`        | *(flag)*          | List optional extras × status × origin (image site-packages vs `/extras` mount) and exit. **First troubleshooting step** when a connector fails for missing dependencies. Which extra enables what: [extras catalog](PACKAGING_EXTRAS.md); container: [DOCKER_SETUP.md](DOCKER_SETUP.md) (*Extras and pool licensing*). |
| `--prefilter-status`    | *(flag)*          | Print Rust accelerator / regex-stage readiness JSON (`active`, `name`, `backend` rust\|python, `tier`, `reason`, `engine`, `rust_accelerator_installed`) and exit. Observability only — does **not** change findings (#1411 / #1414). Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--export-dsar`, `--regenerate-report`, `--diff`, and `--validate-config`. |
| `--diff`                | `SESSION_A SESSION_B` | Compare findings between two scan session UUIDs in SQLite; prints new, resolved, and severity-changed rows. Findings of a target that failed or stopped at a limit (`limit_reached`) in `SESSION_B` are printed as `NOT READ`, not as resolved. Exit **0** unless `--fail-on-new-high` and new **HIGH** findings exist (exit **1**). Unknown session UUID → exit **2**. Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, and `--validate-config`. |
| `--fail-on-new-high`    | *(flag)*          | With `--diff`: exit **1** when `SESSION_B` has any new **HIGH** finding vs `SESSION_A` (CI regression gate). |
| `--export-dsar`         | `SESSION_ID`      | Export findings for one scan session as DSAR-oriented JSON (metadata-first; LGPD Art. 18 / GDPR Art. 15 framing). The SDK has no schema for this JSON; its version is the `schema_version` field. Print to **stdout** or use `--dsar-output PATH`. Unknown or empty session → empty `findings_by_source`, exit **0**. Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-l1`, and `--export-l3`. |
| `--dsar-output`         | `PATH`            | Write DSAR JSON to `PATH` instead of stdout. Requires `--export-dsar`. |
| `--dsar-include-samples`| *(flag)*          | With `--export-dsar`: include raw sample fields from stored finding rows when present (SQLite stores metadata only by default). |
| `--export-ropa`         | `SESSION_ID`      | **Pro+.** Export a Record of Processing Activities (RoPA) **evidence** workbook (`ropa_<session>.xlsx`) and JSON (`ropa_<session>.json`) for one session (GDPR Art. 30 / LGPD Art. 37 inputs). Built from scan metadata (data categories detected, where, sensitivity, norm tags); Art. 30(1)(a)–(g) fields the scan cannot know come from the optional `ropa:` config block, else `A COMPLETAR`. Evidence, not a legal conclusion; metadata only. Output directory: `--ropa-output` (default `report.output_dir`). Unknown session or a tier below Pro+ → exit **2**. See [§5.3](#53-ropa-evidence-export-pro). Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar`, `--export-sarif`, and the other export modes. |
| `--ropa-output`         | `DIR`             | Directory for the RoPA files. Requires `--export-ropa`. |
| `--export-sarif`        | `SESSION_ID`      | **Pro+.** Export findings for one session as **SARIF 2.1.0** (one rule per detector, level from sensitivity, locations from path/file or `schema.table.column`, stable fingerprint per finding; `baselineState` when a previous comparable session exists). Metadata only. Print to **stdout** or `--sarif-output PATH`. Unknown session or a tier below Pro+ → exit **2**. Incompatible with the same modes as `--export-ropa`. |
| `--sarif-output`        | `PATH`            | Write SARIF to `PATH` instead of stdout. Requires `--export-sarif`. |
| `--export-l1`           | `SESSION_ID`      | Export findings for one scan session as an export level L1 **metadata_manifest** JSON (SDK contract pin; metadata only — never raw samples). Reads existing SQLite (no re-scan). Print to **stdout** or `--l1-output PATH`. Unknown or empty session → empty `findings`, exit **0**. Contract violation → abort, exit **1** (fail-closed). Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar`, `--export-l3`, and `--export-findings-sink`. |
| `--l1-output`           | `PATH`            | Write L1 metadata_manifest JSON to `PATH` instead of stdout. Requires `--export-l1`. |
| `--export-findings-sink`| `SESSION_ID`      | Echo findings for one session from local SQLite to the configured **findings_sink** (SQL = Pro, MongoDB = Enterprise). Metadata-only by default. If `findings_sink.include_sample_content: true`, also pass `--allow-sample-export` (LGPD Art. 46) or exit **1**. Sink errors on the CLI exit **1**; missing tier exits **2**. Incompatible with `--web`, `--reset-data`, and other export modes. |
| `--allow-sample-export` | *(flag)*          | With `--export-findings-sink`: operator acknowledgement to include `sample_content` when YAML opts in. Never implied. |
| `--export-l3`           | `SESSION_ID`      | Export grant-scoped, export level L3 **transformed_rows** JSON (SDK pin; INPUT rows carry raw `value`). Requires `--l3-grant`. Default is **ephemeral stdout/pipe**; disk write only with **`--l3-persist PATH`**. POSIX persist is owner-only mode `0600`. Windows: apply with `icacls`, verify with well-known SIDs (locale-independent). **SYSTEM** (`S-1-5-18`) and **Administrators** (`S-1-5-32-544`) typically remain — that is **not** POSIX `0600`. **OWNER RIGHTS** (`S-1-3-4`) is owner-equivalent. Unproven containment (including failed SID translation) → exit **5** (file removed) unless **`--l3-allow-unprotected`** (audit `containment`: `not_enforced`). Paid (not Community) — Community or missing grant → exit **3**. Column outside the grant → exit **4**. Per-column cap `--l3-max-rows` (default 100, hard max 10000). Audit JSON on **stderr** (grant id, columns, counts, optional `containment` — never cells). Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar`, and `--export-l1`. |
| `--l3-grant`            | `PATH`            | JSON grant for `--export-l3`: `grant_id`, `target`, `table`, `columns` (never `*` / whole table). Optional `request_columns` must be a subset. |
| `--l3-persist`          | `PATH`            | Explicitly persist L3 JSON (raw values) to `PATH`. Omitted = stdout only. Requires `--export-l3`. Not a default. POSIX: `0600`. Windows: apply with `icacls`; verify with well-known SIDs (locale-independent — not display names). Privileged SYSTEM/Administrators (`S-1-5-18` / `S-1-5-32-544`) may remain; OWNER RIGHTS (`S-1-3-4`) counts as the owner. Containment not proven → exit **5**. |
| `--l3-allow-unprotected`| (flag)            | With `--l3-persist`: keep the file if containment cannot be proven; stderr audit sets `containment` to `not_enforced`. Declared degradation — never silent. Requires `--export-l3` and `--l3-persist`. |
| `--l3-column`           | `NAME`            | Repeatable. Project only this grant column. A name outside the grant is refused (exit **4**). |
| `--l3-max-rows`         | `N`               | Per-column row cap for `--export-l3` (default **100**, hard max **10000**). |
| `--regenerate-report`   | `SESSION_ID`      | Regenerate Excel workbook + heatmap PNG for an existing session from SQLite (also writes `learned_patterns` when enabled). No re-scan, no `--web`. Unknown session → exit **2**. Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar`, and `--governance-report`. |
| `--governance-report`   | `[PATH]`          | Write a Governance Lens GRC Markdown report from SQLite (pandoc-ready). Optional `PATH`; default under `report.output_dir`. Use `--session` to pick a session; otherwise the latest session is used. Requires `governance.enabled: true` and Pro+ tier. Prints output path on stdout. No re-scan. Incompatible with `--web` and other export modes (exit **2**). |
| `--session`             | `SESSION_ID`      | Scan session UUID for session-scoped exports. Required with `--export-remediation-manifest`; optional with `--governance-report`. |
| `--export-remediation-manifest` | `PATH`    | Write a remediation-plugin JSON manifest (schema v1) for `--session` to `PATH`. Metadata only: no raw PII, no credentials. Enterprise feature (open in `licensing.mode` off / OPEN). Incompatible with `--web`, `--reset-data`, `--export-audit-trail`, `--export-dsar`, `--validate-config`, `--diff`, and `--regenerate-report`. |
| `--hub-report`          | `OUTPUT.xlsx`     | Multi-instance hub (Enterprise): write one consolidated Excel report from the nodes in `hub.nodes`. Exit **0** all nodes, **2** partial, **1** none. See the hub section below. |
| `--hub-overwrite`       | *(flag)*          | With `--hub-report`: replace `OUTPUT.xlsx` if it already exists. |
| `--progress`            | *(flag)*          | Emit periodic scan progress to stderr. When omitted, `scan.progress` in config decides (on unless disabled). |
| `--no-progress`         | *(flag)*          | Turn off the progress lines for this run. |
| `--version`             | *(flag)*          | Show the product version and exit; no scan and no API. |
| `--reset-data`          | *(flag)*          | Dangerous maintenance operation: wipe all scan sessions, findings and failures from SQLite, delete generated reports/heatmaps under `report.output_dir`, and record the wipe in `data_wipe_log`. Does not start a scan.                                                             |
| `--reconcile-integrity-anchor` | *(flag)* | After an official `pip`/`pipx` upgrade, re-baseline SQLite integrity hashes. **Requires** `--confirm-upgrade-to=<installed-version>` matching the running package version. Does **not** auto-reconcile when `release_label` changes (bypass surface). Hash mismatch without this command stays `tampered`/`-alpha`. Incompatible with `--web`, `--reset-data`, scans, and exports. |
| `--confirm-upgrade-to`  | `VERSION`         | Installed version string the operator confirms with `--reconcile-integrity-anchor` (must equal `_package_version()`). Either both flags or neither. |
| `--export-audit-trail`  | *(optional path)* | Export a JSON audit trail from SQLite (`data_wipe_log`, session summary, `dashboard_transport`, canonical **`trust_state`** / **`trust_reasons`** / **`output_confidence`**, **`enterprise_surface`**, **`maturity_assessment_integrity`** when the maturity POC has stored rows — same counts as **`GET /status`**). Omit path or use `-` for **stdout**; otherwise write to the given file. Does **not** modify the DB. Cannot be combined with `--web` or `--reset-data`.                             |
| `--tenant`              | *(none)*          | Optional customer/tenant name for the scan in CLI mode. Stored on the session and surfaced on dashboard and reports.                                                                                                                                                                |
| `--technician`          | *(none)*          | Optional technician/operator responsible for the scan in CLI mode. Stored on the session and surfaced on dashboard and reports.                                                                                                                                                     |
| `--scan-compressed`     | *(flag)*          | One-shot override: enable archive scanning as if `file_scan.scan_compressed` were true (zip, tar, 7z, …).                                                                                                                                                                           |
| `--content-type-check`  | *(flag)*          | One-shot override: enable magic-byte / content-type inference as if `file_scan.use_content_type` were true (extension vs true format — simple cloaking). Does **not** dispatch compressed archives; a lying archive extension still records `archive_type_mismatch` instead of expanding. |
| `--scan-stego`          | *(flag)*          | One-shot override: enable rich-media stego **hints** as if `file_scan.scan_for_stego` were true (byte-entropy heuristic on image/audio/video — not proof of hidden data). May increase reads on those files.                                                                                                |
| `--scan-stdin`          | *(flag)*          | Opt-in pre-LLM text scan: read text from stdin and emit JSON with finding classes and counts only (never matched values). Max input size: 10MB. Prints `{"findings": []}` if no PII is detected. Not compatible with `--web`. |
| `--jurisdiction-hint`   | *(flag)*          | Opt-in for this run: enable heuristic jurisdiction notes on the Excel **Report info** sheet (e.g. US-CA CCPA/CPRA, Colorado, Japan APPI) when metadata signals suggest possible relevance. Not a legal conclusion. Same effect as `report.jurisdiction_hints.enabled: true` for this process; stores the opt-in on the session. |
| `--validate-crypto`     | *(flag)*          | Opt-in for this run: enable strong-crypto / controls validation wiring (`scan.validate_crypto`). Off by default. Phase 1 wires the flag and gates existing coarse crypto-signal collection; full per-connector TLS checks and anonymisation heuristics land in later phases. CLI overrides config when this flag is set. Same opt-in via dashboard checkbox or `POST /scan` / `POST /scan_database` with `"validate_crypto": true`. |
<!-- markdownlint-enable MD060 -->

**Note:** The `datadog` target reads logs from the Datadog Logs API v2 ([#2521](https://github.com/DataBoar/data-boar/issues/2521)); Dynatrace log connectors are NOT implemented. `--scan-stdin` reads standard input only.

### Optional licensing tamper-evidence (enforced installs)

Some enterprise deployments require explicit **tamper-evidence hooks** beside `licensing.mode: enforced`:

- **`DATA_BOAR_EXPECTED_BUILD_DIGEST`** — compares to the embedded line in **`core/licensing/_build_digest.txt`** (generated at build time via **`scripts/generate_build_digest.py`** — see **`docs/RELEASE_INTEGRITY.md`**). Mismatch ⇒ **TAMPERED** (blocks scans when enforcement is active).
- **`DATA_BOAR_RELEASE_MANIFEST_PATH`** or **`licensing.manifest_path`** — optional SHA-256 manifest JSON verified at startup when provided (**same doc**).

**Roadmap:** **SQLite anchor**, **startup re-verify**, and **trust-level downgrade** unrelated to licensing-only checks remain **planned** (**`docs/plans/PLAN_BUILD_IDENTITY_RELEASE_INTEGRITY.md`** — Phase **E.11** JSON export ✅; anchors ⬜).

## T1 PostgreSQL features (posture, storage inventory, RAG detector)

These features ship in epic **#2410** and are described in the design **`docs/desenho/T1.6.md`** and the plan **`docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`**.

**Configuration today:** the lenses run **automatically on the main SQL scan path** for `postgresql` / `postgres` targets when licensing allows — set `licensing.mode: open` (default in lab) or `licensing.effective_tier: enterprise` (or OPEN-tier equivalent). There is **no** separate `scan.postgres_*` YAML block yet. Deep-dive: [TECH_GUIDE.md — T1 PostgreSQL features](TECH_GUIDE.md#t1-postgresql-features-posture-storage-inventory-rag-detector) ([pt-BR](TECH_GUIDE.pt_BR.md#t1-postgresql-features-posture-storage-inventory-rag-detector)).

**PostgreSQL variants:** on a `postgresql` target you may set `variant: redshift` or `variant: citus`. `variant: redshift` and `variant: citus` both sample with `LIMIT` only. The SQLAlchemy driver stays `postgresql`; `SET LOCAL statement_timeout` still applies on the pooled connection.

**pgvector columns:** Columns with `udt_name = 'vector'` are not sampled and produce no finding. If the type cannot be read from the catalog, the column is not skipped, unless its declared type is `vector`.

### Posture / exposure lens (Enterprise)

The **posture lens** (`core/postgres_posture.py`) runs after a SQL scan and enriches `data_source_inventory.raw_details` with three sub‑payloads: **exposure** (tables with RLS flagged `public_readable`), **RAG** (tables with `vector` + `text` columns), and **Storage phase A** (Supabase bucket metadata). It is **read‑only on the PostgreSQL catalog**: it queries `pg_class`, `pg_policies`, `pg_proc`, and `information_schema.table_privileges` using the same read‑only driver the `SQLConnector` already holds — no credential amplification, no schema change, no migration.

- **Enterprise tier:** the key `postgres_exposure_lens` is set to `Tier.ENTERPRISE` in `core/licensing/tier_features.py`; the feature is on by default in mode `open` and gated by effective tier in restricted tiers.
- **`public_readable` marker:** when a table has `relrowsecurity = false` (RLS off, the Postgres default) and a HIGH‑sensitivity finding, the lens flags `access_exposure_flag = public_readable`. A table with RLS and a permissive policy (`USING (true)`) gets `policy_risk = permissive_no_tenant`. A `SECURITY DEFINER` function whose grantee role is broad gets `security_definer_exposed`. A `PUBLIC` grant in `table_privileges` produces the same `public_readable` flag (re‑using the primitive from issue #1083).
- **Fail‑soft contract:** every lens query lives in its own `try/except Exception`; a failure turns the status to `unavailable` with `error` set to the exception class name (never the cell message, per the #2370 pattern). The other two lenses continue unaffected.
- **Catalog queries only:** the lens never reads user data — it reads only catalog metadata (`pg_class.relrowsecurity`, `pg_policies.qual`, `information_schema.table_privileges.grantee = 'PUBLIC'`). The `public_readable` flag means “row‑level security is off or the `PUBLIC` role holds a grant: any role with access reads every row. It is internet exposure only where an API layer (for example Supabase PostgREST) serves the table. This report is evidence, not a legal conclusion.” (fixed note in the report sheet).

**Current behaviour:** the marker is called `public_readable` on every PostgreSQL target, Supabase or not. The posture step runs whenever the license allows it. On a resumed scan, tables finished before the interruption are not covered again, and the result says so (`partial_resume`).

### Supabase Storage inventory (Enterprise)

Phase A of Supabase Storage inventory (`core/postgres_storage_inventory.py`) reads `storage.buckets` metadata columns and a sample of `storage.objects` metadata — **never** object bodies. It is **fail‑soft by design**: a missing `storage` schema, a catalog error or an HTTP failure means “no row / empty page”, never a broken scan. Phase B (content via the Storage API) is out of scope for this acceptance suite.

- **Enterprise tier:** the feature is behind the `postgres_exposure_lens` Enterprise key; the SQL query and REST fallback both require a `*.supabase.co` host allowlist (review #2415).
- **Buckets catalog query:** `_BUCKETS_QUERY` selects `id`, `name`, `public`, `file_size_limit`, and `allowed_mime_types` from `storage.buckets` (matches current Supabase schema; acceptance fixtures aligned on this branch). Phase B object-body collection via the Storage API remains outside posture phase A.
- **Fail‑soft contract:** `_fetch_all` catches any exception and returns `[]`; `_require_supabase_host` raises `ValueError` if the host is not `*.supabase.co`; REST paths stream-read with byte caps (review #2415) and abort before buffering past the cap.

### RAG / pgvector table detector (Enterprise)

The RAG detector (`core/rag_table_detector.py`) flags tables that have both a `vector` column (`udt_name = 'vector'`) and a text/varchar/bytea sibling column on the same table (the “embedding + content” pattern). It reuses `core/postgres_exposure_lens.py` for the RLS / permissive-policy signal. The detector is **call‑scoped**: every invocation without the `exposure_lens` parameter always uses the canonical default module, never the lens a previous call left behind (review #2416).

- **Enterprise tier:** the feature is behind the `postgres_exposure_lens` Enterprise key; in mode `open` it runs by default; in restricted tiers it is gated by `effective_tier`.
- **Positive case:** a table with columns `embedding vector(1536)` and `content text` is flagged as a RAG table; the detector also identifies the text column (the one that goes to `scan_column`), never the vector column.
- **Negative cases:** a vector‑only table (no text sibling) is not flagged; a text‑only table (no vector column) is not flagged.
- **Call‑scope dependency injection:** the detector accepts an `exposure_lens` parameter (or a constructor / module‑level setter) so the QA test can inject a stub; a call without the parameter always uses the canonical default module, never the lens left behind by a previous call.

### Vector exposure probe (opt-in, issue #2488)

Root YAML block `vector_probe:` is **off by default** (`enabled: false`). When enabled, the postgres posture step (after column findings are stored for the same target) augments each **RAG** row in `postgres_posture.rag.tables` and the **PostgreSQL exposure** Excel sheet:

| Signal | Meaning |
| ------ | ------- |
| **Derived from PII** (V1) | A MEDIUM/HIGH database finding existed on the **text** sibling column for that table in this scan target. |
| **V2 score / row ids** | Read‑only canary embeddings compared against a bounded `SELECT` sample of the vector column (`max_sample_rows`, `time_budget_seconds`). Only numeric scores and row identifiers are emitted — never vector literals or text column values. |

Set `embedding_url: stub://8` for lab/demo without HTTP. HTTPS embedding endpoints are operator‑side; the product does not ship vendor credentials.

**Evidence, not conclusion:** a high similarity score does not prove sensitive data in embeddings; a low score does **not** certify a “clean” vector column. See `core/vector_exposure_probe.py` disclaimer. Demo: `scripts/demo_vector_probe.py` with `DATABASE_URL` after applying `tests/fixtures/pgvector_synthetic/schema.sql`.

### Enterprise remediation plugin (optional)

Opt-in YAML `remediation:` loads a partner `RemediationPlugin` after report generation (**Enterprise** feature `remediation_plugin`, or **OPEN** lab). Fail-graceful: plugin errors never abort the scan. Partner authoring guide: **[PLUGIN_SDK.md](PLUGIN_SDK.md)** ([pt-BR](PLUGIN_SDK.pt_BR.md)). Example block: `deploy/config.example.yaml`.

### YAML pattern plugins (optional)

Operator YAML files inject extra regex / ML / DL **terms** into the detector (`patterns_plugin_file`, or legacy `regex_overrides_file` / `ml_patterns_file` / `dl_patterns_file`). They do **not** run code. Author guide: **[PLUGIN_AUTHOR_GUIDE.md](PLUGIN_AUTHOR_GUIDE.md)** ([pt-BR](PLUGIN_AUTHOR_GUIDE.pt_BR.md)). Schema: `config/plugin_schema.yaml`. Field-level how-to: [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md#custom-regex-patterns-detecting-new-personalsensitive-values).

## Multi-instance report hub (Enterprise)

One central instance can **pull** the findings of several Data Boar instances and write ONE consolidated Excel report. Every row keeps its node, version and session, and identical findings inside one node and session are deduplicated. The report is technical evidence to support a review, not a legal conclusion. Enterprise tier (`multi_instance_hub`).

```yaml
hub:
  timeout_seconds: 30
  nodes:
    - id: site-a
      url: https://boar-a.example.internal:8088
      api_key_from_env: DATA_BOAR_HUB_KEY_SITE_A   # only if that node requires an API key
    - id: site-b
      url: https://boar-b.example.internal:8088
```

```bash
uv run python main.py --config config.yaml --hub-report hub.xlsx
```

- Only the newest **completed** session of each node is consolidated; if the newest one is still running or failed, the hub uses the newest completed one and says so in the Summary sheet.
- The workbook has a **Summary** sheet (status per node), a **Findings** sheet with a per-node filter and a **Notes** sheet.
- Exit code `0`: every node consolidated; `2`: only some nodes (or the license does not allow the feature); `1`: nothing consolidated, and no file is written. Use `--hub-overwrite` to replace an existing output file.
- Tokens come only from the environment variable named by `api_key_from_env` (name must start with `DATA_BOAR_`, `REST_API_` or `API_`; **the node host must always be in `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS`, not only with `STRICT=1`**). A node that reports a session id with unexpected characters is marked failed. `https` is required except for loopback; redirects are never followed; URLs and tokens are never printed.
- File paths and host names are sensitive even as metadata: the output file is created with mode `0600`; store and share it accordingly.

## Findings sink (Pro/Enterprise)

Optional **post-scan echo** of the same metadata-oriented finding rows already stored in local SQLite. It does **not** replace SQLite. Object storage (S3 / Azure Blob / GCS) is out of scope here.

**Tiers:** SQL (`postgresql`, `mysql`, `mssql`, plus lab `sqlite`) → `findings_sink_sql` (**Pro**). MongoDB → `findings_sink_mongodb` (**Enterprise**). Lab `licensing.effective_tier` / OPEN still applies the usual bypass.

**PII:** the default schema has **no** `sample_content`. Setting `include_sample_content: true` without `--allow-sample-export` on the CLI exits **1** (LGPD Art. 46). The automatic post-scan hook never writes sample columns even when the YAML flag is true.

**Failure posture:** a sink error after a scan is a **warning** plus `save_failure(..., reason=sink_error)` — the session still completes.

Customer DDL: [findings_sink_schema.sql](deploy/findings_sink_schema.sql) and [findings_sink_schema_mongodb.js](deploy/findings_sink_schema_mongodb.js).

```yaml
findings_sink:
  enabled: true
  type: postgresql              # postgresql | mysql | mssql | mongodb | sqlite (lab)
  host: db.example.com
  allowed_hosts: ["db.example.com"]
  port: 5432
  database: data_governance_db
  user_from_env: DATA_BOAR_SINK_DB_USER
  pass_from_env: DATA_BOAR_SINK_DB_PASS
  schema: data_boar             # documented for PostgreSQL; unused by the echo client today
  on_conflict: upsert           # upsert | skip | fail
  include_sample_content: false
  allow_private_networks: false # same SSRF opt-in as connectors (#832)
```

Manual echo (same as `uv run python scripts/export_findings_to_sink.py SESSION`):

```bash
python main.py --config config.yaml --export-findings-sink <session_id>
```

## Zero-config demo (`--demo`)

```bash
data-boar --demo
# or from a clone:
uv run python main.py --demo
```

- **Not** a config-driven one-shot audit: `--demo` **does not** read `config.yaml` from the current working directory.
- Prepares `/tmp/data_boar_demo/` (platform temp dir + `data_boar_demo/`) with `demo.config.yaml`, synthetic corpus, `reports/`, `audit_logs/`, and `audit_results.db`, then runs an initial scan and keeps the dashboard on **`127.0.0.1`** with plaintext HTTP.
- **Audit trail (#1190):** with RBAC inactive (demo default), `GET /logs/{session_id}` is reachable like `/findings` — no per-run API key. To lock downloads, set `api.require_api_key: true` (any tier) or enable Pro+ `api.rbac` with `audit_logs.read`.
- **Output:** Console banner with workspace path and dashboard URL (default port **8088**). Temp tree is removed when the process exits.
- See also [QUICKSTART.md](../QUICKSTART.md) (*Path 0*) and `man 1 data-boar` (`--demo`).

## One-shot audit (no `--web`)

```bash
# Minimal run
python main.py --config config.yaml

# Tag scan with tenant and technician metadata
python main.py --config config.yaml --tenant "Acme Corp" --technician "Alice V."
```

- Loads config, runs a full audit of all targets (databases, filesystems, APIs, shares as configured).
- Creates a new session (UUID + timestamp), writes findings to the local SQLite DB (including optional `tenant_name` and `technician_name`), then generates the Excel report (and heatmap) for that session.
- **Output:** Console prints runtime trust `INFO` lines (stdout + stderr), then `Scan session: <session_id>` and `Report written: <path>` (or "No findings to report."). If trust is unexpected, the CLI explicitly warns: **THERE IS SOMETHING DIFFERENT AND UNEXPECTED IN THIS RUNTIME**.
- Report path is under `report.output_dir` from config (default: current directory). The folder is created if it does not exist. File name: `Relatorio_Auditoria_<session_id>.xlsx` (and `heatmap_<session_id>.png`).
- Report now includes a **Data source inventory** sheet with best-effort source metadata (target, source type, product/version, API/protocol hint, transport security hint, raw details).

### Optional OpenTelemetry (opt-in)

When **`DATA_BOAR_OTEL_ENABLED`** is `1` / `true` / `yes` / `on` and the optional **`[otel]`** extra is installed (`uv sync --extra otel`), Data Boar exports traces, metrics, and logs via OTLP (`OTEL_EXPORTER_OTLP_ENDPOINT`, default `http://127.0.0.1:4317`). The same gate covers **`--web`**, **oneshot CLI**, **`--demo`** scan, and export/regenerate flags (`--export-dsar`, `--export-l1`, `--export-l3`, `--export-findings-sink`, `--export-remediation-manifest`, `--regenerate-report`, `--export-audit-trail`). **`--version`** and **`--check-extras`** stay uninstrumented.

## REST API server (`--web`)

**Transport:** you must either use **HTTPS** (PEM cert + key on the CLI or under `api` in config) or **explicitly** accept plaintext with **`--allow-insecure-http`** (or `api.allow_insecure_http: true`). Otherwise `main.py --web` exits with code **2** and an error on stderr. **`GET /status`** includes a `dashboard_transport` object (`mode`, `tls_active`, `summary`, etc.), an **`enterprise_surface`** object (transport + license trust + global API-key posture; optional per-route RBAC is summarized under **`enterprise_surface.access_surface.rbac`** — **`enabled`** when `api.rbac` is on and the tier allows **`dashboard_rbac`**, otherwise **`not_implemented`**), and canonical **`trust_state`** / **`trust_reasons`** / **`output_confidence`** (license + integrity + transport combined — plaintext opt-in is never a clean `trusted`); plaintext mode shows a **banner** on dashboard pages. **`GET /status`** also includes **`detection_prefilter`** (rust-regex-stage readiness: `active`, `name`, `backend`, `tier`, `reason`, `engine`) next to **`runtime_trust`** — observability only; it does not change findings (#1411 / #1412).

```bash
# TLS (example paths; keep keys out of git)
python main.py --config config.yaml --web --https-cert-file server.crt --https-key-file server.key --port 8088

# Plaintext — lab / loopback only (explicit opt-in)
python main.py --config config.yaml --web --allow-insecure-http --port 8088

# Listen on all interfaces (overrides config / API_HOST; use only with network controls):
python main.py --config config.yaml --web --allow-insecure-http --host 0.0.0.0 --port 8088
```

- Loads config and starts the FastAPI server on **`<bind>:<port>`**. Default bind is **`127.0.0.1`** unless you set `api.host`, `API_HOST`, or **`--host`** (CLI wins). The official Docker image sets `API_HOST=0.0.0.0` and passes **`--allow-insecure-http`** in `CMD` so the container starts without mounted certificates; mount cert/key and override `CMD` for HTTPS. **Non-loopback bind refuses to start (exit 2) unless `api.require_api_key: true` and a key is resolved** (#1714) — a key sitting in YAML unused is not enough. **Loopback first (no key), then the key:** the recommended container path shares the host network (`--network host -e API_HOST=127.0.0.1`, Linux) or publishes the port through the Caddy proxy sidecar ([deploy/DEPLOY.md](deploy/DEPLOY.md) §3.1); to expose the API beyond loopback, require an API key — every literal refusal message and the key how-to are in [TROUBLESHOOTING_DOCKER_DEPLOYMENT.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md) ([pt-BR](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md)).
- **Host header allow-list:** Starlette **`TrustedHostMiddleware`** is applied at **process import** from `trusted_api_hosts()` (`core/host_resolution.py`). The set always includes **`127.0.0.1`**, **`localhost`**, and **`testserver`** (Starlette TestClient). It also includes **`api.host`** when that string is set, plus extras in **`api.trusted_hosts`** (string or list). Entries that contain **`*`** are **ignored** (no wildcard Host matching). Binding **`0.0.0.0`** does **not** add a public DNS name. An untrusted `Host` header returns **HTTP 400**. Saving YAML in the dashboard **does not** rebuild this list — **restart** the `--web` process. See **[SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md)** ([pt-BR](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md)).
- **Outcome:** Server runs until interrupted. No scan runs automatically; you trigger scans and download reports via the API (see below).
- **Note:** The API process loads its own config at startup from the **`CONFIG_PATH`** environment variable, or `config.yaml` in the current working directory. To use a different file when running the server, set `CONFIG_PATH`:

  ```bash
  set CONFIG_PATH=production.yaml   # Windows
  export CONFIG_PATH=production.yaml   # Linux/macOS
  python main.py --web --port 8088
  ```

### Configuration file (first run)

**Prefer YAML** (`.yaml` / `.yml`) for new projects: you can add comments, review diffs, and merge changes safely. **`--config`** defaults to **`config.yaml`** in the current working directory; that file name is **gitignored** at the repo root so you do not accidentally commit LAN paths or secrets — use a **copy** of a tracked sample in a private path or set **`CONFIG_PATH`**.

| What to copy | Use when |
| ------------ | -------- |
| **[`deploy/samples/config.starter-lgpd-eval.yaml`](../deploy/samples/config.starter-lgpd-eval.yaml)** | **Recommended** first lab or evaluation: two fictional filesystem folders, one PostgreSQL-style target with `pass_from_env`, `scan.max_workers`, timeouts, **`rate_limit`**, minimal ML/DL terms, and **commented** optional blocks (compressed archives, `file_passwords`, `learned_patterns`, pattern files, `detection.cnpj_alphanumeric`, `connector_format_id_hint`, API key, jurisdiction hints). Replace paths and set env vars — values use **RFC 5737** documentation IPs and placeholder paths only. |
| **[`deploy/config.example.yaml`](../deploy/config.example.yaml)** | **Smallest** valid file for Docker (`targets: []`, `/data` paths). |
| **Legacy JSON** in [`config/config.json`](../config/README.md) | Loader still accepts the old **`databases`** + **`file_scan.directories`** shape; **new work should use YAML** — see [`config/README.md`](../config/README.md). |

**Hub (same links from `docs/`):** [samples/README.md](samples/README.md) ([pt-BR](samples/README.pt_BR.md)). **Build targets from a spreadsheet:** [deploy/scope_import.example.csv](../deploy/scope_import.example.csv) and [ops/SCOPE_IMPORT_QUICKSTART.md](ops/SCOPE_IMPORT_QUICKSTART.md) ([pt-BR](ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md)) — written for counsel, DPOs, and programme leads who are **not** full-time infra staff.

---

## 2. Deploying and accessing the web API

### Deploying the server

### Automated deployment with Ansible (two paths)

For reproducible, one-command deployments on Debian/Ubuntu servers, Data Boar ships
Ansible playbooks under `deploy/ansible/`. Two paths are available:

**Path A — Simple (Docker Compose, existing Docker install):**

```bash
# 1. Install Ansible on your control machine
sudo apt install ansible
ansible-galaxy collection install community.docker

# 2. Clone the repo
git clone https://github.com/DataBoar/data-boar.git
cd data-boar/deploy/ansible

# 3. Configure your inventory
cp inventory/hosts.ini.example inventory/hosts.ini
# Edit hosts.ini: add your server IP and SSH user

# 4. Dry-run, then apply
ansible-playbook site.yml --check
ansible-playbook site.yml
```

**Path B — Full stack (Docker CE + Swarm + ctop + Data Boar service, fresh server):**

```bash
# Steps 1-3 same as Path A, then:
ansible-playbook site-full.yml --check
ansible-playbook site-full.yml
```

This installs Docker CE from the official repository, initialises a single-node Swarm,
installs `ctop` for container monitoring, and deploys Data Boar as a Swarm service.

After either path, Data Boar is reachable at `http://<server>:8088`.
See `deploy/ansible/README.md` for variables, multi-node Swarm, and troubleshooting.

## Option: run from Docker (no Git clone)

Pre-built images are on Docker Hub: `fabioleitao/data_boar:latest` ([hub.docker.com/r/fabioleitao/data_boar](https://hub.docker.com/r/fabioleitao/data_boar)). Pull and run with a mounted config at `/data/config.yaml` (see README “Deploy with Docker” and [docs/deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md))). You can use this instanced container instead of installing from source.

1. **Install** the application and optional dependencies (e.g. `.[sql-community]` for open-core SQL drivers, `.[sql-all]` for every SQL driver including MSSQL/Oracle, `.[nosql]`, `.[shares]`) as in the README and [TECH_GUIDE.md](TECH_GUIDE.md) (*Supported databases*). Installing a driver extra does not grant tier access — Pro-gated database targets still require the appropriate license tier.
1. **Cross-distro `pipx` / `[noavx]` (Linux):** `[noavx]` is **not** a PyPI extra — it means install via the hosted wheelhouse ([#929](https://github.com/DataBoar/data-boar/issues/929): tag `wheelhouse-x86-64-v1-2026-07-29`, two-step `gh release download` then `pip install --no-index --find-links` / `pipx runpip`). Recipe (no new copy): [TROUBLESHOOTING.md](TROUBLESHOOTING.md) *x86-64-v1 / wheelhouse install*. Before rollout on RHEL/Void/musl/no-AVX fleets, also read the matrix in [ops/OS_COMPATIBILITY_TESTING_MATRIX.md](ops/OS_COMPATIBILITY_TESTING_MATRIX.md) (RHEL 8/9 explicit Python 3.12 step; RHEL/CentOS 7 Docker-only). Docker remains a fallback deployment option, not the primary wheelhouse route.
1. **Void native `xbps` (Enterprise channel, when built):** overlay under `packaging/void/` — `xbps-src` in a **Podman Void** container, runit at `/etc/sv/data-boar/run`. The product does not call `systemctl`. Operator steps: [VOID_XBPS_PACKAGING.md](ops/VOID_XBPS_PACKAGING.md) ([pt-BR](ops/VOID_XBPS_PACKAGING.pt_BR.md)).
1. **macOS Homebrew (own tap):** `brew tap DataBoar/databoar && brew install data-boar`. Host `python@3.13` + pip (not the Linux embedded-CPython channel). Operator steps: [HOMEBREW_TAP.md](ops/HOMEBREW_TAP.md) ([pt-BR](ops/HOMEBREW_TAP.pt_BR.md)).
1. **Prepare** a config file (e.g. `config.yaml`) with `targets`, `file_scan`, `report`, and optionally `api.port`.
1. **Set config path** (optional):

   `CONFIG_PATH=/etc/data-boar/config.yaml` (or your path) so the API loads that file regardless of working directory.

1. **Run the server:**

   ```bash
   python main.py --config config.yaml --web --port 8088
   ```

   Or with uvicorn directly (config is still read from `CONFIG_PATH` or `config.yaml` in the process working directory):

   ```bash
   uvicorn api.routes:app --host 0.0.0.0 --port 8088
   ```

1. **Binding:** `python main.py --web` uses the same resolution as above (`--host`, then `api.host`, then `API_HOST`, then **`127.0.0.1`**). Direct **uvicorn** defaults differ by version; pass **`--host`** explicitly if you need a specific interface.
1. **Production:** Run behind a reverse proxy (nginx, Traefik, Caddy, or similar), use a process manager (runit, systemd, supervisord), or a container; ensure `CONFIG_PATH` and `report.output_dir` are set appropriately and that the process can write to the output directory and the SQLite path. The application behaves correctly behind NAT, load balancers, and reverse proxies: when TLS is terminated at the proxy, set **X-Forwarded-Proto: https** so security headers (e.g. HSTS) and scheme detection work. See [SECURITY.md](../SECURITY.md) for HTTP security headers.

### Base URL and accessing the API

- **Base URL:** `http://<host>:<port>/`

  Example: `<http://localhost:8088>/` or `<http://your-server:8088>/`

- **OpenAPI docs (interactive):**
- Swagger UI: `<http://localhost:8088/doc>s`
- ReDoc: `<http://localhost:8088/redo>c`
- **Authentication:** By default the API does not require authentication; secure it at the reverse proxy or network level if exposed. You can optionally enable a shared API key: set `api.require_api_key: true` and either `api.api_key` (avoid committing secrets) or `api.api_key_from_env: "VAR"` with the variable set **before** process start — see **[API_KEY_FROM_ENV_OPERATOR_STEPS.md](ops/API_KEY_FROM_ENV_OPERATOR_STEPS.md)**. **Step-by-step (key + HTTPS, Let’s Encrypt, lab certs):** **[SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md)** ([pt-BR](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md)). **For production we recommend `require_api_key: true` plus `api_key_from_env`** so the secret never lives in tracked YAML.
- **Auth failure throttle (#2078):** with `require_api_key` on, failed attempts from one client address are limited. The default is 5 failures in 60 seconds (`api.auth_failure_throttle.max_failures` and `window_seconds`). `enabled: false` turns the limit off. Over the limit the response is **429** with `Retry-After`. Every **401** and **429** is an Audit Trail record: time, method, path, source, and reason. The record does not include the key. `main.py --web` refuses a configured key shorter than 32 characters (`openssl rand -hex 32`). The source address is the direct peer unless that peer is listed in `api.trusted_proxy_cidrs`. When a peer outside that list sends `X-Forwarded-For` or `X-Forwarded-Proto`, the log gets one warning per address (up to 32 addresses), without header values. If it is your reverse proxy, add its address; otherwise, do not.
- **WebAuthn session cookie (#2079), default change:** the cookie lasts **12 hours** and uses `SameSite=Strict`. A cookie-authenticated `POST`, `PUT`, `PATCH`, or `DELETE` must send `Origin` equal to `api.webauthn.origin` (plus optional `api.webauthn.additional_origins`) or `Sec-Fetch-Site: same-origin`. `X-API-Key` and Bearer skip that check. Logout invalidates every session for that user.
- **WebAuthn unfinished requests:** a registration or sign-in that was started stays valid for 5 minutes, or until the server restarts. Unfinished requests use no server memory and have no limit, so users behind one address (a shared NAT, or a proxy missing from `api.trusted_proxy_cidrs`) do not block each other. Each request can finish once. The server remembers the finished ones for those 5 minutes, up to 4096 per kind (registration and sign-in are counted apart). Over that, a request that is finishing gets **HTTP 429** with `Retry-After`. These values are fixed, not config keys.
- **WebAuthn (optional — Phase 1 JSON API + Phase 1b HTML session):** When **`api.webauthn.enabled: true`**, set the environment variable named by **`api.webauthn.token_secret_from_env`** (default **`DATA_BOAR_WEBAUTHN_TOKEN_SECRET`**) **before** starting the process; startup fails if the secret is missing. This enables **vendor-neutral** passkey registration/authentication JSON endpoints under **`/auth/webauthn/`** (open-source **`webauthn`** library on PyPI — not Bitwarden- or Microsoft-specific). **`api.require_api_key` does not apply** to these paths or to **`GET /{locale}/login`** (so you can open the sign-in page when a global API key is on). **First passkey bootstrap (#1553):** registering the **first** credential **always** requires a valid **`X-API-Key`** / Bearer (configure **`api.api_key`** or **`api.api_key_from_env`**). There is no loopback key-free exemption — same-host reverse proxies commonly present every client as **`127.0.0.1`**. Authentication ceremonies (sign-in after a passkey exists) stay key-free on these paths. Align **`api.webauthn.origin`** and **`api.webauthn.rp_id`** with the browser URL (HTTPS recommended). Credentials persist in SQLite (`webauthn_credentials`); **`--reset-data` / wipe** clears them. **After at least one passkey is registered**, locale-prefixed dashboard pages (**`/`, `/config`, `/reports`, `/assessment`, …**) require a valid WebAuthn session cookie unless you only visit **`help`**, **`about`**, or **`login`** (GET). Use **`/{locale}/login`** in the browser ( **`/static/webauthn-login.js`** ) to register or sign in; mutating HTML forms (**`POST …/config`**, **`POST …/assessment`**) **always** require a signed **CSRF** synchronizer token (**#1231** — independent of whether the WebAuthn gate is active; optional stable key via **`DATA_BOAR_HTML_CSRF_SECRET`**, else the WebAuthn token secret when set, else a process-ephemeral secret). Optional **per-route RBAC** (next bullet; **#86** Phase **2**) layers on top when enabled. See **[ADR 0033](adr/ADR-0033-webauthn-open-relying-party-json-endpoints.md)**.
- **RBAC (optional — Phase 2, Pro+ `dashboard_rbac`):** When **`api.rbac.enabled: true`** and the effective tier allows **`dashboard_rbac`** (`licensing.effective_tier` in YAML, or JWT **`dbtier`** when enforcement is on — same as other tier-gated features), protected routes require **named roles**: `admin` (all), `dashboard`, `scanner`, `reports_reader`, `config_admin`, and **`audit_logs.read`** for **`GET /logs`** / **`GET /logs/{session_id}`**. **`GET`/`POST /{locale}/config`** requires **`config_admin`** or **`admin`** (#414). The **global API key** (when present and matching) receives **`api.rbac.api_key_roles`**; WebAuthn sessions use the **`roles_json`** column on the matching `webauthn_credentials` row (JSON array of role names), or **`api.rbac.default_roles`** when **`roles_json`** is unset. **401** if no principal; **403** if roles are insufficient. When RBAC is **not** active, `/logs` follows the same posture as `/findings` / `/report` (still gated by `api.audit_logs.enabled` / directory, and by **`api.require_api_key`** when that flag is on). **`GET /status`** and **`GET /health`** include **`enterprise_surface.access_surface.rbac`** (`enabled` vs `not_implemented`). **Community** tier cannot enable in-product RBAC; use **`require_api_key`**, reverse-proxy, or network controls. See the internal plan file **`PLAN_DASHBOARD_REPORTS_ACCESS_CONTROL.md`** (listed under **Internal and reference** in `docs/README.md`; GitHub **#86**); enterprise **SSO/OIDC** remains Phase **3**.
- **Recommended practice for the configuration page (optional):** if your team has separate roles, give `config_admin` to the people who already look after the targets and their credentials, and use a read-only account for each target. When the address of a target changes, review its saved password too: a masked password is kept on save, and the next scan uses it with the new address. None of this is required. A small team, or one person doing everything, can use the product without it.
- **Hidden values on the configuration page:** secrets appear as `# REDACTED - set via env or vault`, including an unquoted secret that YAML reads as a number or a date. On save, a value left hidden or blank keeps the current secret. Entries in a list are matched by `name` or `id`, never by position. If a hidden value does not match exactly one current entry (for example, after you rename an entry), the save is refused with *Config not saved* and the path of the key. Type the real value there, or restore the entry's original name.
- **`GET /health` (always public):** Intended for load balancers and orchestrators. The body is exactly `{"status":"ok"}` (#2077). **No** `X-API-Key` / Bearer header is required or checked. License, `dashboard_transport`, `enterprise_surface`, canonical **`trust_state`** / **`trust_reasons`** / **`output_confidence`**, and **`integrity`** are on authenticated **`GET /status`**. When the anchor cannot be read, **`integrity.error`** is the **exception class name only** (`type(e).__name__` — #1721); `str(e)` stays in the operator log via **`SanitizeLogFilter`**.
- **All other HTTP routes** (HTML pages, `GET /status`, `POST /scan`, locale-prefixed dashboard paths such as `GET /en/config`, OpenAPI `/docs`, etc.): when `require_api_key` is true and a key is configured, send **X-API-Key** or **Authorization: Bearer &lt;key&gt;**. **401** = missing or invalid key. **503** = `require_api_key` is true but no key could be resolved (fix config/env). **`main.py --web` refuses to start (exit code 2)** in that misconfiguration so you do not accidentally expose an open dashboard.
- **Rollout:** Inventory API clients (scripts, cron, CI, probes), enable **staging** first with TLS + API key where applicable, then production with a short compatibility window if needed — **[SECURE_BY_DEFAULT_BLOCKERS_AND_MIGRATION.md](ops/SECURE_BY_DEFAULT_BLOCKERS_AND_MIGRATION.md)**. After enabling HTTPS or plaintext HTTP explicitly, use **`GET /status`** and **`--export-audit-trail`** (`dashboard_transport` in the JSON) to verify posture. **`GET /health`** only reports liveness.
- See also [SECURITY.md](../SECURITY.md#optional-api-key-enterprise) and the Configuration section below.

### Web dashboard {#web-dashboard}

When the API server is running, a **simple web dashboard** is available in the browser. **HTML pages use a locale prefix** (`/en/…`, `/pt-br/…` by default). Visiting `/`, `/config`, `/reports`, `/help`, or `/about` without a prefix **redirects** to the best match: **`db_locale` cookie** (if valid), then **`Accept-Language`**, then **`locale.default_locale`** in config (see `locale` block below). **JSON API routes** (`/status`, `/scan`, `/reports/{session_id}`, …) stay **without** a locale prefix.

**Walkthrough (non-technical, first run):**

1. **Open** the dashboard in a browser: `http://127.0.0.1:8088/en/` (or `/pt-br/`). It must be running first — see [REST API server (`--web`)](#rest-api-server---web) (plaintext needs `--allow-insecure-http`; off-loopback use TLS).

   ![Dashboard home — scan form](img/dashboard/en/scan-start.png)

2. **(Optional) Tag the run:** type a **tenant/customer** and **technician/operator** in the form fields — these appear on the report's **Report info** sheet.
3. **Check targets (optional):** open **Configuration** and confirm databases, filesystems, or other targets are listed — the next scan uses exactly that file.

   ![Configuration page — YAML targets](img/dashboard/en/config.png)

4. **Start scan:** click **Start scan**. The page polls status while the audit runs (`POST /scan` under the hood).
5. **Open Reports:** when the scan finishes, go to the **Reports** page (`/en/reports` or `/pt-br/reports`).
6. **Download:** click **Download** on the session row to get the Excel report (and heatmap). No shell or API call needed.

   ![Reports — Download button per session](img/dashboard/en/reports-download.png)

| Page              | URL (examples)                            | Description                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| ---               | ---                                       | ---                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| **Dashboard**     | `http://<host>:<port>/en/`               | Scan status (running/idle, current session, findings count), quantity/quality summary (DB findings, FS findings, failures, total), **“Progress over time” chart** (total findings + risk score per session), form inputs for **tenant/customer** and **technician/operator** before starting a scan, and a “Start scan” button. Recent sessions table shows session ID, started date, tenant, technician, findings, failures, and a download link. |
| **Reports**       | `http://<host>:<port>/en/reports`         | List of all scan sessions (session ID, started/finished, status, tenant, technician, DB/FS/failures counts) with a “Download” link per session (regenerates and downloads the Excel report).                                                                                                                                                                                                                                                       |
| **Configuration** | `http://<host>:<port>/en/config`         | Edit the scan configuration (YAML) in the browser. “Save configuration” writes to the config file (see `CONFIG_PATH` or `config.yaml`). Changes apply to the next scan.                                                                                                                                                                                                                                                                            |
| **Help**          | `http://<host>:<port>/en/help`           | Quickstart, config examples, and links to README/USAGE.                                                                                                                                                                                                                                                                                                                                                                                             |
| **Sign in (WebAuthn)** | `http://<host>:<port>/en/login`     | Browser passkey registration and sign-in when **`api.webauthn.enabled`**; static **`webauthn-login.js`**. If WebAuthn is off, the page explains that fact. When **no** passkey is registered yet, the HTML dashboard stays reachable without this page (bootstrap). After **one or more** passkeys exist, unauthenticated visitors are redirected here from other dashboard URLs.                                                                  |
| **About**         | `http://<host>:<port>/en/about`          | Application name, version, author, and license (same as repository LICENSE).                                                                                                                                                                                                                                                                                                                                                                        |
| **Self-assessment (POC)** | `http://<host>:<port>/en/assessment` | Optional placeholder when **`api.maturity_self_assessment_poc_enabled`** is on; **404** when off. **Tier:** `licensing.effective_tier` in YAML for lab, or **`dbtier`** in the JWT when `licensing.mode: enforced` (**Pro+** needed for this feature). When enforcement is on and the license JWT is valid, **`dbtier` overrides YAML `effective_tier`** for this gate (same rule as other tier-gated dashboard features). Optional **`api.maturity_assessment_pack_path`** points to a YAML questionnaire pack (`core/maturity_assessment/pack.py`); optional per-answer **`scores`** in YAML drive a **rubric total** on the post-submit summary. Optional **`DATA_BOAR_MATURITY_INTEGRITY_SECRET`** (or **`api.maturity_integrity_secret_from_env`**) enables **HMAC-SHA256 per row** (tamper-evident; not encryption). **`GET /status`** includes **`maturity_assessment_integrity`** when you need to demo integrity. After **POST** submit, the redirect includes **`saved=1`** and **`batch=`** (submit id); the HTML shows a **submission summary** (rows stored, rubric score when configured, HMAC counts) and, when any answers exist in SQLite, a **recent submissions** table grouped by **batch** (newest first). **Export:** `GET /{locale}/assessment/export?batch=<id>&format=csv` or `format=md` returns an **attachment** (download); there is no separate on-disk export path—save via browser or redirect `curl` to a file. When **`api.require_api_key`** is on, send **`X-API-Key`** or **`Authorization: Bearer`** like other dashboard routes. No proprietary questionnaire text in the public repo. |

**Locale configuration (optional):** under top-level `locale`: `default_locale` (e.g. `en`), `supported_locales` (e.g. `[en, pt-BR]`), `cookie_name` (default `db_locale`), `cookie_max_age_seconds`. UI strings are loaded from `api/locales/<tag>.json` (no gettext in v1). Maintainer-facing architecture notes: ``docs/plans/completed/PLAN_DASHBOARD_I18N.md`` (not linked from product-only reading paths per ADR 0004).

The **Start scan** button sends `POST /scan` and triggers a **full audit of all targets** in the current configuration (the same databases, filesystems, APIs, and options defined in your config file). Saving the Configuration page updates the config used for the next scan. The dashboard uses the same API under the hood (`/status`, `/scan`, `/list`, `/reports/{session_id}`). Status polls automatically when a scan is running. No separate frontend build (Python + Jinja2 + minimal CSS/JS).

### API endpoints (summary)

| Method  | Endpoint                            | Purpose                                                                                                                                                |
| ---     | ---                                 | ---                                                                                                                                                    |
| `POST`  | `/scan` or `/start`                 | Start a full audit in the background. Returns `session_id`. **Requires** `Content-Type: application/json` (empty `{}` is enough) — otherwise **HTTP 415**. `Sec-Fetch-Site: cross-site` → **HTTP 403**. Optional JSON body: `tenant`, `technician` (text) and the run-local booleans `scan_compressed`, `content_type_check`, `scan_for_stego`, `jurisdiction_hint`, `validate_crypto` (turns on `scan.validate_crypto` for this run) and `scheduled` (marks a scheduler-triggered scan; needs the Pro+ feature `scheduled_scans`, otherwise the request is refused). **HTTP 409** if a scan is already running in this process. |
| `POST`  | `/scan_database`                    | One-off scan of a single database (body: name, host, port, user, password, database, driver, optional tenant/technician, optional `jurisdiction_hint`). Returns `session_id`. **HTTP 409** if a scan is already running in this process. |
| `POST`  | `/scan-text`                        | Pre-LLM text scan. JSON body: `{"text": "..."}`. Returns finding classes and counts only (never matched values), e.g. `{"findings": [{"category": "EMAIL", "count": 2}]}`, or `{"findings": []}` when nothing is found. **Off by default:** set `api.scan_text: true`, otherwise **HTTP 404**. **Requires** `Content-Type: application/json` (**HTTP 415** otherwise). **HTTP 413** above 10 MB and **HTTP 429** above `rate_limit.scan_text_per_minute` (default 30). Creates no scan session. |
| `POST`  | `/scan_pdf`                         | Pro+ executive PDF export gate (`report_pdf` feature). Reads no request body. Requires a license tier with `report_pdf` (**HTTP 403** otherwise). Returns **HTTP 202** with `{"status": "accepted", "feature": "report_pdf"}`; it does **not generate a PDF** yet. |
| `GET`   | `/status`                           | Current run state: `running`, `current_session_id`, `findings_count`, plus canonical **`trust_state`** / **`trust_reasons`** / **`output_confidence`**, `runtime_trust`, **`detection_prefilter`** (#1411), `dashboard_transport`, `enterprise_surface`, and **`maturity_assessment_integrity`** (HMAC summary for POC questionnaire rows when configured). |
| `GET`   | `/report`                           | Download the **last generated** Excel report (or generate from last session if none).                                                                  |
| `GET`   | `/heatmap`                          | Download the **last generated** heatmap PNG (sensitivity/risk heatmap for the most recent session).                                                    |
| `GET`   | `/logs`                             | Download the most recent `audit_YYYYMMDD.log` file with connection/finding entries.                                                                    |
| `GET`   | `/list`                             | List past sessions (JSON). For the HTML list, use `/en/reports` or `/pt-br/reports` (locale prefix). Each entry includes tenant/technician when set.   |
| `GET`   | `/reports/{session_id}`             | **Regenerate** and download the Excel report for that session.                                                                                         |
| `GET`   | `/heatmap/{session_id}`             | **Regenerate** the report (if needed) and download the heatmap PNG for that session.                                                                   |
| `GET`   | `/logs/{session_id}`                | Download the audit log for that `session_id` (content match first; UTC-day fallback to `audit_YYYYMMDD.log` when needed), for session-level trace analysis. |
| `POST`  | `/auth/webauthn/registration/options` | **Optional.** When **`api.webauthn.enabled`**, returns WebAuthn creation options JSON plus opaque `state` (see ADR 0033). |
| `POST`  | `/auth/webauthn/registration/verify` | **Optional.** Verify registration response; stores passkey in SQLite; sets session cookie. |
| `POST`  | `/auth/webauthn/authentication/options` | **Optional.** Authentication options JSON + `state`. |
| `POST`  | `/auth/webauthn/authentication/verify` | **Optional.** Verify authentication; refreshes cookie. |
| `GET`   | `/auth/webauthn/status`             | **Optional.** `{ enabled, registered_credentials, session_authenticated }` when WebAuthn is enabled. |
| `POST`  | `/auth/webauthn/logout`             | **Optional.** Clear WebAuthn session cookie. |
| `PATCH` | `/sessions/{session_id}`            | Set or clear tenant/customer name for an existing session. Body: `{ "tenant": "..." }`.                                                                |
| `PATCH` | `/sessions/{session_id}/technician` | Set or clear technician/operator name for an existing session. Body: `{ "technician": "..." }`.                                                        |
| `GET`   | `/about`                            | About page (HTML): application name, version, author, license.                                                                                         |
| `GET`   | `/about/json`                       | Machine-readable about info (name, version, author, license, copyright).                                                                               |
| `GET`   | `/findings`                         | Latest session: unified JSON array of database + filesystem findings.                                                                                |
| `GET`   | `/findings/csv`                     | Same session as UTF-8 CSV. String cells that start with `=`, `+`, `-`, `@`, TAB, or CR get a leading `'` (`excel_sanitize_cell`, CWE-1236 / #1723). |
| `GET`   | `/findings/{session_id}`          | Same JSON schema for a specific session.                                                                                                           |
| `GET`   | `/findings/{session_id}/csv`      | CSV attachment for that session (same sanitization as `/findings/csv`).                                                                              |
| `GET`   | `/health`                           | Liveness for Docker and Kubernetes. Public body is exactly `{"status":"ok"}` (#2077). Posture is on `GET /status`.                                  |

One process holds **one** `AuditEngine`. `POST /scan`, `/start`, and `/scan_database` claim that slot **when the request is accepted**, not when the background task later starts. A second overlapping start returns **HTTP 409** (`Audit already in progress.`). **HTTP 429** from `rate_limit` is a separate DB-backed cap. Parallel scans need separate instances (`api.workers` above 1 is not supported). Saving the configuration during a scan does not free the slot: the running scan finishes with its old configuration and the next one uses the new file. API scans apply the same licensing worker cap as the CLI. A session ends as `completed_errors` when an error left a target unread, in full or in part (for example `unreachable`, `auth_failed` or `error`). A limit (`limit_reached`) is not an error: the session still ends as `completed`.

---

## 3. Using the API (examples)

**For automation / scripting** — use the `curl` examples below when you need CI, cron jobs, or integrations. For DPO, legal, and other non-technical users, prefer the [web dashboard walkthrough](#web-dashboard) and [Downloading reports (web)](#downloading-reports-web) first.

### Start a full audit

```bash
# Minimal: JSON Content-Type is required even with an empty body (HTTP 415 without it)
curl -X POST http://localhost:8088/scan \
  -H "Content-Type: application/json" \
  -d '{}'

# Start a scan tagged with tenant/customer and technician/operator
curl -X POST http://localhost:8088/scan \
  -H "Content-Type: application/json" \
  -d '{ "tenant": "Acme Corp", "technician": "Alice V." }'
```

Browsers that send `Sec-Fetch-Site: cross-site` on these two paths get **HTTP 403**. Same-origin dashboard `POST`s already send JSON.

## Response (200)

```json
{
  "status": "started",
  "session_id": "a1b2c3d4-20250301_143022"
}
```

- Use `session_id` to download that session’s report later (see “Download reports” below).

### Check status

```bash
curl http://localhost:8088/status
```

## Response (200) — GET /status

```json
{
  "running": true,
  "current_session_id": "a1b2c3d4-20250301_143022",
  "findings_count": 42
}
```

- When `running` is `false`, the audit for `current_session_id` has finished.

### One-off database scan

```bash
curl -X POST http://localhost:8088/scan_database \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Ad-hoc Postgres",
    "host": "db.example.com",
    "port": 5432,
    "user": "audit",
    "password": "secret",
    "database": "mydb",
    "driver": "postgresql+psycopg2",
    "tenant": "Acme Corp",
    "technician": "Alice V."
  }'
```

**Response (200):** Same as `/scan`: `{"status": "started", "session_id": "..."}`.

A body that does not match a configured database target in full needs `api.allow_adhoc_targets: true` (default `false`, **HTTP 403** otherwise). Two more rules protect the network and the files of the server:

- **Private or loopback hosts:** `"allow_private_networks": true` in the body is only a request. It is accepted when the matching configured target has `allow_private_networks: true`, or when the operator sets `api.allow_adhoc_private_networks: true` (default `false`). Otherwise the answer is **HTTP 400**.
- **File-path drivers (`sqlite`, `duckdb`):** accepted only when the body matches a configured target in full. Otherwise the answer is **HTTP 400**.

```yaml
api:
  allow_adhoc_targets: true
  allow_adhoc_private_networks: true   # only if ad-hoc scans must reach private hosts
```

### List past sessions (to choose a report)

```bash
curl http://localhost:8088/list
```

## Response (200) — GET /list

```json
{
  "sessions": [
    {
      "session_id": "a1b2c3d4-20250301_143022",
      "started_at": "2025-03-01LAB-NODE-01:30:22",
      "finished_at": "2025-03-01LAB-NODE-01:35:10",
      "status": "completed",
      "tenant_name": "Acme Corp",
      "technician_name": "Alice V.",
      "database_findings": 12,
      "filesystem_findings": 30,
      "scan_failures": 0
    }
  ]
}
```

Use any `session_id` to download that session’s report (see below).

### Download current (last) report

```bash
curl -o report.xlsx http://localhost:8088/report
```

- Returns the **last generated** Excel file.
- If no report exists, the server may try to generate one from the current or most recent session; if none exists, you get **404** with body like: `{"detail": "Report not available. Run a scan first."}`.

### Download current (last) audit log

```bash
curl -o audit.log http://localhost:8088/logs
```

- Returns the most recent `audit_YYYYMMDD.log` file written by the application.
- If no log file is found, you get **404** with `{"detail": "No log files found."}`.

**Audit log line format (read this before interpreting paths):** Lines look like `Finding: source | target_label | location | sensitivity | pattern` and `Connected: target_label (type) at location`. The **`target_label`** is a **sanitized, unique** per-target name derived from config (`audit_log_name`), not necessarily identical to the raw `name` string. For **filesystem** targets, **`location`** is usually a **POSIX path relative to the resolved scan root** (no drive letter or home directory). The scan root itself is logged as `folder_name?8_hex` (not a full absolute path). If a file **resolves outside** the scan root (e.g. symlink), **`location`** becomes `target_label?12_hex` instead of leaking an absolute path—use the SQLite/Excel row for the authoritative path. Remote share connectors that scan archives via a temp file keep archive-style locations like `archive.zip|inner/path.txt` in the log.

### Download current (last) heatmap PNG

```bash
curl -o heatmap.png http://localhost:8088/heatmap
```

- Returns the **last generated** heatmap PNG for the most recent session (creating it along with the report if needed).
- If no suitable session exists, you get **404** with a message like `{"detail": "Heatmap not available. Run a scan first."}`.

### Download report for a specific (previous) session

```bash
curl -o report_20250301.xlsx "http://localhost:8088/reports/a1b2c3d4-20250301_143022"
```

- **Regenerates** the Excel (and heatmap) for that `session_id` and returns the file.
- If the session has no data or generation fails, you get **404** with `{"detail": "No data for session ... or report generation failed."}`.

### Download heatmap for a specific (previous) session

```bash
curl -o heatmap_20250301.png "http://localhost:8088/heatmap/a1b2c3d4-20250301_143022"
```

- Regenerates the report (and heatmap) for that `session_id` if needed and returns the PNG.
- If no heatmap is available for that session (e.g. no findings), you get **404** with `{"detail": "Heatmap not available for session ..."`}.

### Download audit log that contains a specific session

```bash
curl -o audit_20250301.log "http://localhost:8088/logs/a1b2c3d4-20250301_143022"
```

- Scans available `audit_YYYYMMDD.log` files (newest first) and returns the first one whose content contains that `session_id`.
- If no such log file is found, you get **404** with `{"detail": "No log file contains session_id ..."`}.

## Typical workflow

1. `POST /scan` → get `session_id`.
1. Poll `GET /status` until `running` is `false`.
1. Download last report: `GET /report` → save as Excel.
1. Or list sessions: `GET /list`, then download a specific one: `GET /reports/<session_id>`.

---

## 4. Configuration: targets and credentials

The application uses a **single** config file (YAML or JSON). The API loads it from:

- Environment variable **`CONFIG_PATH`**, or
- **`config.yaml`** in the process working directory.

CLI uses the path you pass with `--config` (e.g. `config.yaml`). For the **web server**, ensure the process either has `CONFIG_PATH` set or is started in a directory that contains `config.yaml` (or the path you use).

### Config file location and shape

- **Location:** Any path; typical names: `config.yaml`, `config/config.json`. Legacy `config/config.json` with `databases` and `file_scan.directories` is normalized automatically.
- **Root keys:** `targets`, `file_scan`, `report`, `api`, `sqlite_path`, `scan`, **`rate_limit`**, **`timeouts`**, optional **`sql_sampling`** (hierarchical row caps for SQL/Snowflake targets), optional `ml_patterns_file`, `ml_patterns_files`, `dl_patterns_file`, `regex_overrides_file`, `regex_overrides_files`, `compliance_frameworks`, `sensitivity_detection`, `learned_patterns`, **`pattern_files_encoding`**, optional **`findings_sink`**, optional **`notifications.findings_push`** (Pro+ SIEM/webhook push, [§5.2](#52-findings-push-to-a-siem-or-webhook-pro)), optional **`ropa`** (RoPA evidence inputs, [§5.3](#53-ropa-evidence-export-pro)).

### Starter config (copy-paste) and where to look first {#starter-config-samples}

If you are **new to the product** (counsel, DPO, audit lead, or anyone validating what the scanner can do) and need **one file** to align with IT without reading every guide first:

1. Open the **hub** **[docs/samples/README.md](samples/README.md)** ([pt-BR](samples/README.pt_BR.md)) — it links the starter YAML, the minimal Docker template, the scope CSV, and explains **`config/config.json`** (legacy JSON only).
1. Copy **[deploy/samples/config.starter-lgpd-eval.yaml](../deploy/samples/config.starter-lgpd-eval.yaml)** to your machine as **`config.yaml`** (any writable folder). The file is **Runnable defaults** (two folders + one database + rate limit + ML/DL terms) plus **commented optional** sections (e.g. `scan_compressed`, `file_passwords`, `learned_patterns`, external pattern files) so you can enable features gradually.
1. Replace the **fictitious** paths (`/opt/lgpd-demo/...`) and the database host **`192.0.2.10`** (documentation-only TEST-NET) with your lab paths and hostname.
1. Set the environment variable referenced by **`pass_from_env`** (example: `DATA_BOAR_DEMO_DB_PASSWORD`) **before** starting the process — do not paste real passwords into YAML for production. REST names use a `DATA_BOAR_` / `REST_API_` / `API_` prefix; a non-REST database target may keep the operator’s existing name. The starter already lists `192.0.2.10` in `allowed_hosts` (needed only with `DATA_BOAR_CREDENTIAL_STRICT=1`).
1. Run a one-shot scan: `uv run python main.py --config config.yaml` or start the dashboard with the same `--config` path.

The starter is **not** as exhaustive as **`docs/compliance-samples/`** (those are for **framework-specific** tuning).

For **Docker**, start from **[deploy/config.example.yaml](../deploy/config.example.yaml)** (`targets: []`, `/data` paths) and merge sections from the starter if you need a fuller lab profile.

**Legacy JSON:** The repo’s **`config/config.json`** illustrates the old `databases` + `file_scan.directories` layout only — see **[config/README.md](../config/README.md)**. **YAML is preferred** for new projects.

By default the web API binds to **`127.0.0.1` (loopback)** when started via the CLI (`python main.py --web ...`). The official Docker image sets `API_HOST=0.0.0.0`, so a plain `docker run -p 8088:8088` listens on every interface and **refuses to start** (exit 2) unless you require an API key. The recommended container path keeps Data Boar on **`127.0.0.1` with no key**: run with `--network host -e API_HOST=127.0.0.1` (Linux) or publish the port through the Caddy proxy sidecar ([deploy/DEPLOY.md](deploy/DEPLOY.md) §3.1). Every literal refusal message, the `/data` permission fix (UID 65532), and the API key how-to (why, when, generate, configure, use, change, gains/losses) are in [TROUBLESHOOTING_DOCKER_DEPLOYMENT.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md) ([pt-BR](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md)).

If you run behind a reverse proxy or have special network constraints, you can still override with `api.host` in the config (e.g. `0.0.0.0` / `127.0.0.1`)—but keep the safe loopback default unless the runtime is explicitly fenced. **`api.host` is also a Host-header name**, not only a bind address: clients that call the dashboard as `https://dashboard.example.com` need that name (or an **`api.trusted_hosts`** extra) even when the process binds `127.0.0.1` behind a proxy. Wildcards in `trusted_hosts` are ignored. Restart `--web` after changing the list.

### Scope import from CSV (config fragment) {#scope-import-from-csv-config-fragment}

You can **bootstrap `targets`** from a **canonical CSV** (for example an export from a spreadsheet) and emit a **YAML fragment** to paste under `targets:` or save as a separate file for review. This does **not** live-merge into an existing config file; operators merge manually or with their own tooling.

- **Script:** `uv run python scripts/scope_import_csv.py <file.csv>` writes YAML to stdout; `-o out.yaml` writes a file. `--no-merge-hint` omits the leading comment block.
- **Required column:** `type` (e.g. `filesystem`, `postgresql`, `mysql`, `database`, `smb`, `nfs`). Header names are matched case-insensitively; spaces become underscores. The separator may be `,` or `;`, detected from the header row. An invalid `port` stops the import and names the line.
- **Common columns:** `name`, `path`, `host`, `port`, `database`, `driver`, `user`, `pass_from_env`, `user_from_env`, `share`, `domain`, `export_path`, `recursive`, plus optional breadcrumbs: `asset_id`, `hostname`, `ip`, `tags` (use `|` or `;` to separate multiple values), `path_hints`, `port_hints`, `source_system`, `source_export_type`, `confidence`. Optional metadata is stored under each target’s `scope_import` key.
- **Secrets:** Prefer `pass_from_env` / `user_from_env` in the CSV; **do not** put live passwords in the CSV file.
- **Privacy:** Exports may contain sensitive infrastructure metadata—handle like config (permissions, no accidental commits). See [SECURITY.md](../SECURITY.md).
- **Example:** [`deploy/scope_import.example.csv`](../deploy/scope_import.example.csv).
- **Non-technical path:** [docs/ops/SCOPE_IMPORT_QUICKSTART.md](ops/SCOPE_IMPORT_QUICKSTART.md) ([pt-BR](ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md)) — build the CSV from a spreadsheet or memory when no CMDB export exists yet.

Full behaviour is implemented in `config/scope_import_csv.py` (v1 focuses on `filesystem`, `database` / SQL aliases, `smb`, `nfs`).

### File encoding (config and pattern files)

Config and compliance sample files can use different character sets. The application supports this so multilingual terms (e.g. Japanese, Arabic, French) and legacy environments do not break in production.

- **Config file:** Read with **auto-detection**: UTF-8, UTF-8 with BOM, Windows ANSI (cp1252), and Latin-1 are tried in order. No need to set encoding for the main config file.
- **Pattern files** (`regex_overrides_file`, `regex_overrides_files`, `ml_patterns_file`, `ml_patterns_files`, `dl_patterns_file`): Read with the encoding set by **`pattern_files_encoding`** (default **`utf-8`**). Use this when your YAML/JSON is saved in another encoding (e.g. `cp1252`, `latin_1`, `utf-8-sig`). Invalid bytes are replaced so a single bad character does not crash the scan. List keys merge in order (later file wins on the same regex `name` or ML `text`), same idea as **`sql_sampling_files`**. Optional **`compliance_frameworks: [lgpd, pci_dss, …]`** resolves to `docs/compliance-samples/compliance-sample-<id>.yaml`. Each referenced sample’s **`recommendation_overrides`** are merged into **`report.recommendation_overrides`** automatically (inline rows still win on the same `norm_tag_pattern`).
- **Recommendation:** Save all config and sample files in **UTF-8** for best compatibility with multilingual content (compliance samples for APAC, EMEA, etc.). The Excel report and heatmap output support Unicode.

Example in config:

```yaml
pattern_files_encoding: utf-8   # default; or cp1252, latin_1, utf-8-sig for legacy
regex_overrides_file: docs/compliance-samples/compliance-sample-uk_gdpr.yaml
ml_patterns_file: docs/compliance-samples/compliance-sample-pipeda.yaml
```

> **Optional (opt-in) toggle:** The `file_scan` block also accepts a boolean `use_content_type` key. When enabled, the scanner consults a small content-type helper (**magic bytes**) so **simple cloaking** does not win by default: the **filename extension** may suggest one kind of file (e.g. `.txt` or a non-text extension such as `.mp3`) while the **first bytes** reveal another (e.g. `%PDF-...`). That mismatch only fools **extension-only** routing; with this flag on, filesystem and share targets (SMB/WebDAV/SharePoint) apply a **narrow PDF slice** (treat as PDF when the header is PDF) plus **rich-media remapping** where implemented—see [TECH_GUIDE.md](TECH_GUIDE.md). The default remains extension-based; leave this off if you prefer the original behaviour and lowest I/O.
>
> **Compressed archives (this flag does not dispatch them):** `use_content_type` / **`--content-type-check`** does **not** choose archive format from magic. When **`scan_compressed`** is on, a file whose **extension** looks like a supported archive but whose **magic** disagrees (e.g. gzip bytes named `.tar.bz2`) is **not** expanded. **Filesystem** targets record **`scan_failures`** with reason **`archive_type_mismatch`**. SMB/WebDAV/SharePoint skip expansion without that failure (SMB skips; WebDAV/SharePoint can fall through to plain-file sampling). Expanding by magic instead (option (a) in [#1354](https://github.com/DataBoar/data-boar/issues/1354)) remains deferred.
>
> **One-shot overrides (same run only):** CLI **`--content-type-check`** sets `use_content_type: true` for that process (like **`--scan-compressed`** for archives). The dashboard **Start scan** checkbox and **`POST /scan`** / **`POST /start`** JSON field **`content_type_check: true`** do the same for that API-triggered run only; the on-disk config is unchanged after the scan finishes.
>
> **Rich media (opt-in, Pro when licensing is enforced):** With **`file_scan.scan_rich_media_metadata: true`**, the scanner reads **bounded** text samples from image EXIF (Pillow), audio tags (**mutagen** — install `uv pip install -e ".[richmedia]"`), and video container/format tags via **ffprobe** when the `ffprobe` binary is on `PATH`. With **`file_scan.scan_image_ocr: true`**, it also runs **Tesseract** on a downscaled image (`pytesseract` in `.[richmedia]` plus system **`tesseract-ocr`**). Both flags map to **`FEATURE_TIER_MAP`** keys `rich_media_metadata` / `ocr_images` (**Pro or higher**). Lab `licensing.mode: open` (default) still runs them. **Privacy:** OCR processes **visible pixels**; only enable on paths you are allowed to read at that depth. Defaults for both flags are **false** to avoid surprise I/O and CPU.
>
> **`ocr_lang`** (default `eng`) and **`ocr_max_dimension`** (default `2000`, clamped 256–8000) tune OCR. When **`use_content_type`** is on, magic bytes can remap a **misleading extension** to image/audio/video (in addition to the PDF slice) so metadata/OCR runs on files whose **name** does not match the **real** container.
>
> **Subtitles (default):** Sidecar **`.srt`**, **`.vtt`**, **`.ass`**, **`.ssa`** are in the default `file_scan.extensions` list and are read as UTF-8 text (timing cues normalized) like other text files—no extra flag.
>
> **Additional formats (Tier 1 “data soup”):** **`.epub`** (ZIP/XHTML, stdlib) stays Community. Sampling **`.parquet`**, **`.feather`**, **`.orc`**, **`.avro`**, **`.dbf`** (`uv pip install -e ".[dataformats]"`) requires feature **`data_soup_formats`** (**Pro or higher** when licensing is enforced; OPEN lab bypasses). Without extras or without that tier, extraction returns empty content for those binary types (path/name analysis still applies). Add these extensions to `file_scan.extensions` if you use an explicit allow-list.
>
> **Steganography hints (opt-in):** **`file_scan.scan_for_stego: true`**, CLI **`--scan-stego`**, dashboard checkbox, or **`scan_for_stego: true`** on **`POST /scan`** appends a short **byte-entropy** line for image/audio/video paths to help spot unusually high-entropy payloads. This is a **weak heuristic**, not stego extraction. Same run-local restore pattern as `scan_compressed` / `use_content_type`.

### Credentials from environment (secrets not in config)

To keep secrets **out of the config file**, use **`*_from_env`** keys so the application reads values from environment variables at load time. This is the recommended pattern for production and for config files that may be shared or versioned.

**Stable contract:** YAML holds **variable names**; the process environment holds **values**. Operator vaults (Bitwarden today; Phase B `@vault:` / enterprise vaults later) should **inject into that same env layer** — see [OPERATOR_CREDENTIALS_FROM_ENV.md](ops/OPERATOR_CREDENTIALS_FROM_ENV.md) ([pt-BR](ops/OPERATOR_CREDENTIALS_FROM_ENV.pt_BR.md)). Optional local files under `~/.config/databoar/*.env` plus `scripts/databoar-env-load.sh` / `.ps1` are a convenience bridge, not a second product API.

**Requesting access from IT:** When you need to ask the IT team for permissions (e.g. shared folders, database accounts, API tokens), use the **minimal** access required. See [OPERATOR_IT_REQUIREMENTS.md](ops/OPERATOR_IT_REQUIREMENTS.md) for a per-source checklist of what to ask for (read-only, no admin), what we do *not* need, and a short justification so the request aligns with zero-trust or strict IAM. ([pt-BR](ops/OPERATOR_IT_REQUIREMENTS.pt_BR.md))

- **API key:** `api.api_key_from_env: "AUDIT_API_KEY"` (see Authentication above).
- **Targets (databases, REST, Power BI, etc.):** two checks run at load (#2086 / #2164). On **REST** targets the env **name** must start with **`DATA_BOAR_`**, **`REST_API_`**, or **`API_`** (#1977). Non-REST targets keep the name the operator already uses. A reserved process name is refused on every type. Default load matches 1.7.x (no host list). `DATA_BOAR_CREDENTIAL_STRICT=1` adds the fail-closed host gate: destination in **`allowed_hosts`** (or `auth.allowed_hosts`) and in `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS`. A REST name outside the prefix, or a destination that is not on the list when strict, raises `ValueError` and the secret is not copied.
- **Password:** `pass_from_env: "DATA_BOAR_DB_PASS"` or `password_from_env: "DATA_BOAR_DB_PASS"`.
- **User:** `user_from_env: "DATA_BOAR_DB_USER"`.
- **REST / OAuth:** In the target’s `auth` block: `token_from_env: "API_REST_TOKEN"`, `client_secret_from_env: "API_CLIENT_SECRET"`, plus `allowed_hosts` for the API host and the token host.
- **Power BI / Dataverse:** `client_secret_from_env: "API_PBI_SECRET"`. Power BI’s default token host is already vendor-allowlisted; Dataverse still needs `allowed_hosts` for `org_url` / `environment_url`.
- **Example (database):**

```yaml
- name: payroll
  type: database
  driver: postgresql+psycopg2
  host: db.example.com
  allowed_hosts: ["db.example.com"]
  user: reader
  pass_from_env: DATA_BOAR_DB_PASS
```

Default load does not require `allowed_hosts` or `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS`. With `DATA_BOAR_CREDENTIAL_STRICT=1`, YAML `allowed_hosts` only narrows the process env `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (host without port); unset or empty then fails closed. Lab opt-out while strict: `DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED=1`. See [SECURITY.md](SECURITY.md).

When a `*_from_env` key is set, the resolved value is used for the connection; the config file can omit the literal secret. Restrict config file permissions and **do not commit** config files that contain credentials; see [SECURITY.md](../SECURITY.md) (Config file and secrets). Bitwarden as human source of truth: [OPERATOR_SECRETS_BITWARDEN.md](ops/OPERATOR_SECRETS_BITWARDEN.md).

### Sensitivity detection: ML and DL training terms

You can set the **training words for ML and DL** in the main config (inline) or in separate YAML/JSON files. The pipeline is **hybrid**: regex → ML (TF-IDF + RandomForest) → optional DL (sentence embeddings + classifier). ML/DL terms use the same format: a list of `{ text, label }` with `label` = `sensitive` or `non_sensitive`.

**Rust regex-stage acceleration (#1414 / observability #1411–#1412):** product direction is that `boar_fast_filter` **executes the same regex matching stage** as `SensitivityDetector` (built-ins + YAML / plugins) with equivalent verdicts where engines match — **not** a prefilter that skips non-suspect batches before ML/DL, and **not** a zero-regression latch (no skip → latch does not apply). Accept form **B** ([ADR 0083](adr/ADR-0083-rust-regex-stage-superset-accept-form-b.md)): ``findings(Rust) ⊇ findings(Python)`` with attributable extras. On paid tiers, when the wheel is absent the path falls back to pure-Python OpenCore (PyPI never ships the Rust extension; see [TROUBLESHOOTING.md](TROUBLESHOOTING.md)). **Deterministic regex** (built-in + `regex_overrides_file` / compliance samples) remains the open-domain catalogue under [compliance-samples/](compliance-samples/). Check engine readiness with ``--prefilter-status``, ``--validate-config`` WARN/OK lines, ``GET /status`` → ``detection_prefilter``, or ``detection_prefilter`` in ``scan_manifest_*.yaml`` (#1412). Those surfaces are **observability only** — they do not change findings by themselves.

- **Files:** `ml_patterns_file`, `dl_patterns_file` – paths to YAML/JSON with a list of `{ text, label }`.
- **Inline:** `sensitivity_detection.ml_terms`, `sensitivity_detection.dl_terms` – same structure; when non-empty they override the corresponding file.
- **DL backend:** Optional; install with `uv pip install -e ".[dl]"`. When installed and DL terms are provided, confidence is combined with ML for better semantic detection. GitHub Actions job **`test-dl`** installs `--extra dl` and runs a real `SentenceTransformer.encode()` path through `core/dl_backend.py` (not import-only). Default pytest and **`test-extras`** do not install this extra.
- **FN reduction (optional):** `sensitivity_detection.medium_confidence_threshold` (default 40, range 1–69) tunes how aggressively ML/DL borderline scores map to **MEDIUM**; `detection.persist_low_id_like_for_review` (default false) makes the SQL connector persist identifier-like **LOW** columns for the Excel sheet **Suggested review (LOW)**. See [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md#suggested-review-low-and-medium-threshold-fn-reduction).

**Full description and examples:** [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) (English) · [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md) (Português – Brasil).

#### CNPJ formats (legacy numeric and alphanumeric)

For Brazilian **CNPJ**, the detector ships with two built-in regex patterns:

- `LGPD_CNPJ` – legacy **numeric-only** format (14 digits, optional `./-/` punctuation: `XX.XXX.XXX/XXXX-XX`).
- `LGPD_CNPJ_ALNUM` – an **alphanumeric** format where the first 12 positions may contain `A–Z` or `0–9`, and the last two positions remain numeric digits; punctuation is optional in the same places.

Both patterns share the same `norm_tag` (`LGPD Art. 5`). At this stage detection is **format-based only** (no checksum); see [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md#cnpj-formats-brazil-legacy-numeric-and-alphanumeric) for details.

By default only the legacy numeric pattern (`LGPD_CNPJ`) is active; to enable the alphanumeric pattern at runtime set:

```yaml
detection:
  cnpj_alphanumeric: true
```

in your config. To **enable alphanumeric CNPJ via overrides only** (for example, on older installs or for experimentation), you can copy the `LGPD_CNPJ_ALNUM` example from `config/regex_overrides.example.yaml` or from [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md#yaml-example-regex-overrides) into your own `regex_overrides_file`.

#### Image or document bytes in SQL columns (`detection.image_blob`)

When you enable **`detection.image_blob`**, the SQL connector reports **MEDIUM** findings if a column sample looks like it stores an image or PDF—either in a **binary** column (BLOB, BYTEA, VARBINARY, IMAGE, and similar types) or as **base64** (and data-URI wrappers) in text columns. The scan reads at most a **prefix** of each cell (magic bytes only). It does **not** run OCR and does **not** persist decoded bytes in logs or in the audit database. Full pixel or document reading is tracked separately (**#2363**).

**Default:** `enabled: false` (no extra SQL prefix probes; text sampling unchanged).

```yaml
detection:
  image_blob:
    enabled: false          # set true to probe binary columns and decode base64 prefixes
    sampling_rows: 5        # 1–50 rows per binary column (prefix probe only)
    base64_min_chars: 100   # 64–150; minimum visible base64 length in a text sample
```

**Patterns:** `IMAGE_BLOB_IN_COLUMN` (binary prefix), `IMAGE_BASE64_IN_COLUMN` (decoded prefix from the existing text sample). **`norm_tag`** lists detected kinds (`jpeg`, `png`, `pdf`, …) and states that content was not read.

**Engines:** prefix SQL is implemented for SQLite, PostgreSQL, MySQL/MariaDB, Microsoft SQL Server, and Oracle. The lab smoke stack seeds `lab_image_blob` on PostgreSQL, MariaDB, MSSQL, and Oracle XE (`deploy/lab-smoke-stack/init/*/04_lab_image_blob.sql`). **MySQL** (non-MariaDB) uses the same SQL builder as MariaDB in unit tests but is not part of the default lab compose stack.

**Synthetic SQLite corpus (no container):** `uv run python scripts/generate_synthetic_image_blob_db.py --output /path/to/synth.sqlite --force` then point a `sqlite` target at that file with `detection.image_blob.enabled: true`.

**Demo local:** `deploy/demo-local/config.demo-local.yaml` enables this flag for the bundled PostgreSQL lab target; see `deploy/demo-local/rehearsal.py` keys `lab_image_blob.foto_documento` and `lab_image_blob.foto_b64`.

### Custom regex patterns (new personal/sensitive values)

To detect **new possibly personal or sensitive values** (e.g. RG, vehicle plate, health plan ID), add custom regex patterns. In the main config set **`regex_overrides_file`** to the path of a YAML or JSON file with a list of `{ name, pattern, norm_tag }`. The detector matches each pattern against the column name and sample text; any match is reported with HIGH sensitivity. Your file adds to or overrides built-in patterns (CPF, CNPJ, email, phone, SSN, credit card, dates). **Format and examples:** [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md#custom-regex-patterns-detecting-new-personalsensitive-values) (EN) · [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md#padrões-regex-customizados-detectar-novos-dados-pessoaissensíveis) (pt-BR). For **multiple regulations and sample configuration** (built-in: LGPD, GDPR, CCPA, HIPAA, GLBA; extensibility for UK GDPR, PIPEDA, POPIA, APPI, PCI-DSS, or custom), and for assistance with tuning, see [COMPLIANCE_FRAMEWORKS.md](COMPLIANCE_FRAMEWORKS.md) ([pt-BR](COMPLIANCE_FRAMEWORKS.pt_BR.md)).

**Other regulations and compliance samples:** Ready-to-use sample configs for **UK GDPR**, **EU GDPR**, **Benelux**, **PIPEDA**, **POPIA**, **APPI**, **PCI-DSS**, and other regions are in [compliance-samples/](compliance-samples/). Set `regex_overrides_file` / `ml_patterns_file`, the plural list keys, or `compliance_frameworks`. Sample `recommendation_overrides` are injected into `report.recommendation_overrides` automatically. Full list, what goes where, and how to use: [COMPLIANCE_FRAMEWORKS.md – Compliance samples](COMPLIANCE_FRAMEWORKS.md#compliance-samples) ([pt-BR](COMPLIANCE_FRAMEWORKS.pt_BR.md#amostras-de-conformidade)).

**Checklist when using a compliance sample file:**

1. **Confirm** `report.recommendation_overrides` after load includes the sample rows (automatic). Add extra inline rows only if you need different wording — otherwise the **Recommendations** sheet used to fall back to generic text when this copy-paste step was skipped.
1. **Review** optional `regex` entries; regional digit patterns can be noisy on unconstrained text (see [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md#generic-digit-patterns-and-false-positive-scope)).
1. **Order** extra inline `recommendation_overrides` so **more specific** `norm_tag_pattern` strings appear **before** broader substrings (e.g. **UK GDPR** before **GDPR**). The matcher uses **first match** (substring semantics). For several frameworks, list more specific ids first in `compliance_frameworks` when tags can overlap as substrings.

### Rate limiting and safe concurrency

To avoid accidental DoS or overload when the tool is misused (for example, many scans in a row or too many workers), you can configure a dedicated `rate_limit` block:

```yaml
rate_limit:
  enabled: true                     # default true when block is present
  max_concurrent_scans: 1           # maximum running scans at the same time (API)
  min_interval_seconds: 0           # minimum seconds between scan starts
  grace_for_running_status: 0       # optional extra grace when status still reports running
  scan_text_per_minute: 30          # max POST /scan-text requests per minute (default 30)
```

- When `rate_limit.enabled` is true, the API endpoints that start scans (`POST /scan`, `POST /start`, `POST /scan_database`) **and** the pre-LLM text scan endpoint (`POST /scan-text`) may return **HTTP 429** with a JSON body like:

  ```json
  {
    "detail": {
      "error": "rate_limited",
      "reason": "too_many_running_scans",
      "running_scans": 2,
      "max_concurrent_scans": 1,
      "source": "scan"
    }
  }
  ```

  The 429 from `POST /scan-text` has this body (`rate_limit.scan_text_per_minute` sets the limit; the window is global to the process, not per API key):

  ```json
  {
    "detail": {
      "error": "rate_limited",
      "reason": "Too many /scan-text requests. Wait before sending more.",
      "retry_after_seconds": 12,
      "source": "scan_text"
    }
  }
  ```

- The CLI uses the same logic only to print **warnings** (it never exits with 429). This lets you keep existing scripts working while seeing when your policies would reject extra scans if called via API or dashboard.
- Settings can also be overridden with environment variables: `RATE_LIMIT_ENABLED`, `RATE_LIMIT_MAX_CONCURRENT_SCANS`, `RATE_LIMIT_MIN_INTERVAL_SECONDS`, `RATE_LIMIT_GRACE_FOR_RUNNING_STATUS`, `RATE_LIMIT_SCAN_TEXT_PER_MINUTE`.
- **Production:** Rate limiting is the first line of defense against scan abuse and overload. Disabling or relaxing rate limits (e.g. high `max_concurrent_scans` or zero `min_interval_seconds`) increases the risk of abuse and resource exhaustion; keep limits enabled with conservative values in production.

### Timeouts for data source connections

You can configure connection and read timeouts (in seconds) used when opening and reading from databases, APIs, or other targets. Global defaults apply to all targets; individual targets can override them.

```yaml
timeouts:
  connect_seconds: 25   # default: 25 — max time to establish a connection
  read_seconds: 90      # default: 90 — max time to wait for read/response
```

- **Per-target overrides:** On any target you can set `connect_timeout`, `read_timeout`, or a single `timeout` (used for both connect and read when the other is not set). Target values override the global timeouts when present. Values are in seconds and are clamped to at least 1.

Example (global defaults plus one slower target):

```yaml
timeouts:
  connect_seconds: 25
  read_seconds: 90

targets:

- name: fast-db

    type: database
    # uses 25 / 90
- name: slow-api

    type: api
    connect_timeout: 60
    read_timeout: 120

- name: legacy

    type: database
    timeout: 45   # 45 for both connect and read
```

Connectors use the merged values (global or per-target) when opening connections and performing I/O; see the config schema and connector documentation for details.

### Timeouts and load

Recommendations so scans stay robust without overloading targets or waiting forever:

1. **Don’t wait forever:** Set connect and read timeouts so one stuck target does not block the whole scan. Use report failure hints to spot timeout failures and which target failed.
1. **Don’t be too aggressive:** Too-low timeouts cause false timeouts on busy or slow networks (e.g. during backup). If you see many timeouts, **increase** `connect_seconds` and `read_seconds` (or per-target `connect_timeout` / `read_timeout`) and consider re-running during off-peak.
1. **Avoid DoS and "too much, too fast":** Use **rate_limit** (e.g. `max_concurrent_scans: 1`, `min_interval_seconds: 5`) and **scan.max_workers: 1** (or 2) so the scanner does not open many connections at once. This reduces load on targets and avoids amplifying slowness or causing DoS. For fragile production databases where fixed workers are either too aggressive or too slow, prefer **adaptive rate limiting (ARL)** — see [Adaptive rate limiting (ARL)](#adaptive-rate-limiting-arl) below instead of guessing a static `max_workers`.
1. **Backup or maintenance windows:** If scans run during backup or maintenance, increase timeouts and keep parallelism low; or schedule scans outside those windows.
1. **Per-target overrides:** For one slow database or API, set `connect_timeout` / `read_timeout` (or `timeout`) on that target instead of raising global defaults for everyone.

### Adaptive rate limiting (ARL)

**Default:** `scan.adaptive_rate_limit: false` — the engine uses a fixed `scan.max_workers` pool (unchanged behaviour).

When **enabled**, the production `--config` scan path (`core/engine.py`) uses `BoarThrottler` to adjust **effective** parallel target workers from observed per-target latency:

| Signal | Action |
| ------ | ------ |
| Moving average latency **&lt; 80%** of `target_latency_ms` | Increase workers by 1 (up to `scan.max_workers`) |
| Average **&gt;** `target_latency_ms` | Decrease workers by 1 (minimum 1) |
| Average **&gt; 2×** `target_latency_ms` | Halve workers (minimum 1) + optional cool-off sleep |

**Config (under `scan:`):**

```yaml
scan:
  max_workers: 4              # ceiling for ARL and fixed mode
  adaptive_rate_limit: true   # default false — opt-in
  target_latency_ms: 200      # default 200; feedback target in milliseconds
  # validate_crypto: false    # optional: strong-crypto / controls validation wiring (off by default)
```

**Strong crypto / controls (`scan.validate_crypto`, `--validate-crypto`):** Opt-in only. When `false` or absent, crypto/controls validation logic is skipped (no behaviour change). When enabled via config, CLI **`--validate-crypto`**, dashboard checkbox, or API body **`validate_crypto: true`**, the engine runs strong-crypto validation for that run. CLI / API / dashboard override config for that run.

**Phase 2 + Phase 3 (SQL / Mongo / Redis / SMB / REST / Power BI / Dataverse):** After a successful connect, Data Boar probes transport crypto best-effort. **SQL:** PostgreSQL `pg_stat_ssl`, MySQL/MariaDB `Ssl_version` / `Ssl_cipher` when available; SQLite → `not_applicable`; otherwise config `sslmode` fallback. **MongoDB / Redis:** honor target `tls` / `ssl` (and `mongodb+srv://` / `rediss://` / allowlisted `tls=true` URI flags) on connect; probe live socket / client options when exposed; cert posture via allowlisted tokens only (`ssl_cert_reqs`, `tls_insecure` / `tlsAllowInvalidCertificates`). **SMB/CIFS:** honor optional `encrypt` / `smb_encrypt` and `require_signing` / `smb_signing` on `smbclient.register_session`; probe session dialect + signing + encryption when `smbprotocol` exposes them (else `not_available`). **REST / Power BI / Dataverse:** honor optional `verify` / `verify_ssl` on `httpx.Client` (and token POSTs); probe HTTPS scheme + live TLS version/cipher from an open stream socket when available (`http` → fail; `https` with TLS ≥ 1.2 → ok; `verify: false` maps to `sslmode=require` → warning). **Phase 3 (SQL / MongoDB / Redis):** when the flag is on, after discovery Data Boar infers possible anonymization/control *hints* from identifier **name patterns only** (e.g. `*_hash`, `*_masked`, `anon_*`) and stores a short **count-by-category** summary in **`inferred_controls_summary`** / sheet column **Inferred controls** — **no** sample values and **no** list of real column/field/key names. Inference is heuristic only, **not** a compliance certification, and **requires human review**. Results go to SQLite **`crypto_controls_audit`** and the Excel sheet **Crypto & controls** (`ok` / `warning` / `fail` / `not_available` / `not_applicable`, short allowlisted details — **no** certificates, passwords, Bearer tokens, URLs/query strings, UNC paths, or connection strings). Criteria: prefer TLS ≥ 1.2 (SQL/NoSQL/HTTPS); SMB 3.x with signing+encryption → ok; signed without encryption → warning; signing disabled → fail. Probe/inference failures never fail the scan.

**Interactions:**

- **Licensing worker cap (#551):** `guard.worker_cap()` still clamps `scan.max_workers` before the scan starts; ARL never exceeds that hard ceiling.
- **`rate_limit`:** API/dashboard scan-start throttling is orthogonal — it limits how many **scan sessions** start; ARL limits how many **targets** run in parallel inside one session.
- **Manual freio:** Fixed `max_workers: 1` (or 2) remains valid when you want a static cap; ARL is for when latency feedback should tune concurrency automatically.

**When to use:** Production SQL Server / RDS / other fragile hosts without swap, where `max_workers: 8` risks overload but `max_workers: 1` wastes wall-clock on healthy latency.

See also [TECH_GUIDE.md](TECH_GUIDE.md) (detection / performance) and [TROUBLESHOOTING_CONNECTIVITY.md](TROUBLESHOOTING_CONNECTIVITY.md) (timeouts and load).

### Live scan progress (stderr, #1328)

Long database scans can run for tens of minutes. Data Boar emits **periodic progress lines** to **stderr** (and the audit log when configured) so operators do not need to reverse-engineer table order from logs.

**Format (example):** `target 2/5 (prod-rds) · table 120/450 (public.users) · ~27% · ETA ~12 min`

- **Target X/Y** — position among configured `targets` in this session.
- **Table N/M** — after SQL discovery lists tables for the current target (`SQLConnector.discover()` / Snowflake `_list_tables()`). **M is known only after discovery** for that target — not from `tables_override_count` in audit logs.
- **~Z%** and **ETA** — linear estimate from elapsed time per table **after at least two tables** on that target. Omitted when the table total is not yet known (non-SQL targets show `table N` without percent/ETA).

**Enable / tune:**

| Knob | Default | Meaning |
| ---- | ------- | ------- |
| `scan.progress` | `true` | Master switch |
| `scan.progress_interval_seconds` | `30` | Minimum seconds between lines |
| `scan.progress_interval_tables` | `5` | Also emit every N tables |
| `--progress` / `--no-progress` | (config) | CLI override for one run |

Progress is **observability only** — it does not change findings, sampling, or reports.

### Remote database latency (cross-region)

When the scanner and the database are in **different regions** (e.g. Brazil workstation → `us-east-1` RDS), wall-clock time is often dominated by **network round-trip time (RTT)**, not CPU on the server.

- **Cost model:** Each column sample pays at least **one RTT** (often more). Total time scales roughly with **(queries × RTT)**, not link throughput.
- **Symptoms:** CloudWatch **CPUUtilization** low (e.g. ~7%), **ReadLatency** near idle (~1 ms on the server), but the scan still takes tens of minutes — the client spends time **waiting on the network**.
- **Not GIL / not “server overloaded”:** Python GIL does not explain multi-minute SQL scans with idle server CPU; check client-side wait and RTT first.
- **Recommendation #1:** **Co-locate** the scanner with the database — same **VPC/region** as RDS (jump host, CI runner, or lab VM in that region).
- **`scan.max_workers` (SQLAlchemy SQL, [#1322](https://github.com/DataBoar/data-boar/issues/1322)):** the same budget (after the licensing cap) is also used **inside** one SQLAlchemy database target: each worker samples **one table**, with one pooled connection per worker. The engine splits the budget across targets that run at the same time (`outer × inner ≤ max_workers`). Findings persist in table-discovery order. The pool stays at **1** when `max_workers: 1`, when `scan.adaptive_rate_limit: true` (ARL measures per-target latency), when `inter_query_delay_ms` is set, or when the SQLAlchemy pool is not a `QueuePool` (SQLite `:memory:`). Snowflake is a different connector and does **not** get this pool. Column sampling inside a table stays serial. Follow-ups (batch `SELECT`, column-level pool, Snowflake, real-DB numbers): [#2251](https://github.com/DataBoar/data-boar/issues/2251).
- **Filesystem and NFS targets ([#1820](https://github.com/DataBoar/data-boar/issues/1820)):** the same `scan.max_workers` budget (after the licensing cap) is also used **inside** a `filesystem` or `nfs` target: files are read and checked by a pool of threads, split across the targets that run at the same time, so the total never exceeds the cap. Findings are saved in the same order as a sequential scan. With the standard (GIL) Python runtime the threads only overlap file I/O waits, so a local disk scan is not faster; CPU-parallel detection needs a free-threaded runtime. `max_workers: 1` keeps the scan sequential.
- **How to measure:** Client concurrency `ss -tn dst :<port>`; server **DatabaseConnections**, **ReadLatency**, **CPUUtilization** (CloudWatch or equivalent); baseline **TCP RTT** (`ping` / `mtr` — interpret with care through firewalls).

See [TROUBLESHOOTING_CONNECTIVITY.md](TROUBLESHOOTING_CONNECTIVITY.md) § *Remote database latency* and [TECH_GUIDE.md](TECH_GUIDE.md).

### API and security (CSP, headers)

The web API and dashboard send **security headers** on every response (see [SECURITY.md](../SECURITY.md)): X-Content-Type-Options, X-Frame-Options, **Content-Security-Policy (CSP)**, Referrer-Policy, Permissions-Policy, and HSTS when the request is considered HTTPS.

- **CSP defaults:** Scripts and styles are allowed from the app origin (`'self'`). The dashboard loads Chart.js from the **jsDelivr CDN** (`<https://cdn.jsdelivr.ne>t`), which is allowed by default so the "Progress over time" chart works without extra config. A minimal amount of inline script is used for data passed to the chart; the rest of the dashboard logic lives in `/static/dashboard.js`.
- **Stricter CSP:** To remove `'unsafe-inline'` (e.g. for a high-security profile), you can set a stricter CSP at the **reverse proxy** (override the app's header) or use an env/config toggle if the application adds one in a future version. With a stricter CSP, all script and style must be from allowed origins (e.g. `'self'` and the CDN); any remaining inline script in templates would need to be refactored into external files. See [SECURITY.md](../SECURITY.md) and [docs/deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md)) (Security and hardening) for deployment hardening (Docker, Kubernetes, reverse proxy).

### Targets: databases

Each target is an object in `targets` with at least `name` and `type`. For SQL databases use `type: database` and the appropriate `driver`. Match the driver string to the optional extra: default MSSQL is `mssql` or `mssql+pymssql` with `data-boar[mssql]` (alias `data-boar[mssql-pymssql]`); use `mssql+pyodbc` with `data-boar[mssql-pyodbc]` when ODBC is required. Every `driver` and its extra, with the system dependency: [extras catalog](PACKAGING_EXTRAS.md). **Scan payload:** There is no hard limit on the number of targets per scan; very large lists (e.g. hundreds of databases or APIs) may increase scan duration and memory use. Consider a reasonable scope per scan for your environment to avoid resource exhaustion.

```yaml
targets:

- name: "Produção_Postgres"

    type: database
    driver: postgresql+psycopg2
    host: 10.0.0.50
    port: 5432
    user: audit_user
    pass: secure_password
    database: customers_db
```

Credentials: `user`, `pass` (or `password`). Optional: `url` to pass a full SQLAlchemy URL instead of host/port/user/database.

## Snowflake (optional, .[bigdata])

```yaml
targets:

- name: "Warehouse_LGPD"

    type: database
    driver: snowflake
    account: "xy12345.us-east-1"
    user: "AUDIT_USER"
    pass: "secret"
    database: "COMPLIANCE_DB"
    schema: "PUBLIC"
    warehouse: "AUDIT_WH"
    role: "ANALYST"   # optional
```

Install the optional dependency with:

```bash
uv pip install -e ".[bigdata]"
```

The Snowflake connector uses the same pattern as other SQL engines: discover tables/columns, sample rows (no raw storage), run sensitivity detection, and save findings as database metadata (schema, table, column, data type, sensitivity, pattern, norm tag, confidence).

## Redis (optional, .[nosql])

```yaml
targets:

- name: "Cache_LGPD"

    type: database
    driver: redis
    host: "127.0.0.1"
    port: 6379
    # pass: "secret"                 # optional AUTH
    # user: "scanner"                # optional ACL user (Redis 6+)
    allow_private_networks: true     # required for loopback / RFC1918 (same SSRF guard as other TCP targets)
```

Install the optional extra: `uv pip install -e ".[nosql]"`.

**What is scanned:** `SCAN` collects up to **`file_scan.sample_limit`** keys (engine default **5** when the YAML key is omitted). Key **names** in that window are joined as **shared** context for name-based detection (cross-key co-occurrence). If a key name stays **LOW** (and is not `SUGGESTED_REVIEW`), the connector samples the **payload** by Redis **`TYPE`**: **string** `GETRANGE` (first 2000 bytes), **hash** `HSCAN`, **list** `LRANGE`, **set** `SSCAN`, **zset** `ZRANGE`, **stream** `XRANGE`. Other types are **not** treated as `unreachable`; they increment **`scan_failures`** with reason **`redis_value_not_sampled`** and a JSON detail (`keys_discovered`, `keys_name_classified`, `values_sampled`, `value_not_sampled_by_type`). Value preview is `str(raw)[:500]`. With more keys than the limit, `scan_failures` gets **`limit_reached`**. So it does when a value was read only in part (more than 500 characters or 100 items) or not read (after 100 values). `--diff` then shows old findings of this target as `NOT READ`. Raise `file_scan.sample_limit` to read more keys; the limits of each value are fixed. Findings use `table_name="keys"` and `column_name=<key>`.

**Constraint:** there is **no YAML key** for `value_sample_limit`. The engine passes `sample_limit` from `file_scan` and leaves payload sampling at the connector constructor default (**100**). TCP/SSRF pinning is the same as other outbound connectors.

**MongoDB (`driver: mongodb`, same extra):** each field is scanned with its own values only, including nested fields and list items, reported by dotted path (`address.city`). A key that is itself data, such as an e-mail or a long number, appears as `*` in the path and its text is scanned. At most **1000** fields are read per collection; above that, `scan_failures` gets `limit_reached`. A collection that cannot be read is recorded (`permission_denied` or `error`) and the scan goes on with the next one.

### Targets: filesystem

```yaml

- name: "Documentos_LGPD"

    type: filesystem
    path: /home/user/Documents/LGPD
    recursive: true
```

No credentials. Uses `file_scan` settings (extensions, recursive, scan_sqlite_as_db, `sample_limit`, `file_sample_max_chars`) from config.

**What is recorded when a file cannot be read:** each case becomes a row in `scan_failures`, so it never looks like a clean result. Unreadable or corrupted content records `archive_read_error`; a missing reader records `missing_optional_dependency`; a path the process cannot read records `permission_denied`; encrypted files record `encrypted_no_password` or `wrong_password`. See [TROUBLESHOOTING.md](TROUBLESHOOTING.md) (*Quick hints by failure reason*).

### Targets: APIs (REST) – Basic, Bearer, OAuth2, custom

Use `type: api` or `type: rest`. Required: `name`, `base_url` (or `url`). Optional: `paths` or `endpoints`, `discover_url`, `timeout`, `headers`, and an `auth` block.

**SSRF guard:** `base_url`, `discover_url`, and `auth.token_url` pointing at link-local (cloud metadata `169.254.0.0/16`), loopback, or private (RFC1918/ULA) hosts are rejected by default. To scan internal infrastructure, add `allow_private_networks: true` to the target. The same guard applies to SharePoint (`site_url`), WebDAV (`base_url`), and Power BI (`auth.token_url`) targets.

**Credential host allowlist (#1977 / #2006):** Before the connector attaches Basic, Bearer, OAuth client secrets, or custom `Authorization` / `X-API-Key` / `api-key` headers, it checks every credential endpoint host (`base_url` / `url` and `auth.token_url`). Matching is the **exact hostname** (lowercased). No wildcards, no ports, no path.

- **Secrets from the environment** (`auth.token_from_env`, `auth.client_secret_from_env`, `client_secret: "${VAR}"`, **or** target-level `pass_from_env` / `password_from_env` / `user_from_env`) **require** an explicit list: `auth.allowed_hosts` (or top-level `allowed_hosts`). Include **both** the API host and the OAuth token host when they differ. The config loader may copy the env value into `pass` / `user`; the connector still treats the target as env-loaded while those `*_from_env` keys remain (#2006).
- On **REST** targets, names in `token_from_env`, `client_secret_from_env`, `client_secret: "${VAR}"`, `pass_from_env`, `password_from_env`, and `user_from_env` must start with **`API_`**, **`REST_API_`**, or **`DATA_BOAR_`** (#1977). Other REST names fail closed (`ValueError` containing `#1977`) and the secret is not copied. Non-REST targets keep the env name the operator already uses (#2164). A name this process reserves for itself is refused on every target type. The process env `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` plus YAML `allowed_hosts` apply only when `DATA_BOAR_CREDENTIAL_STRICT=1`. Example: `pass_from_env: DATABOAR_PG_PASSWORD` with `allowed_hosts: ["db.example.com"]`.
- **Inline** tokens/passwords (no env keys) default to the hosts already in `base_url` / `auth.token_url` on the **same** target. An explicit list still wins and can reject a mismatched `base_url`.
- Failure is connect-time **`ValueError`**. Scan failures usually show reason **`error`** with `#1977` in **Details** — not a remote 401. See [TROUBLESHOOTING_CREDENTIALS_AND_AUTH.md](TROUBLESHOOTING_CREDENTIALS_AND_AUTH.md).

```yaml

- name: "Internal API"

    type: api
    base_url: "http://10.0.0.5:8080"
    paths: ["/users"]
    allow_private_networks: true  # explicit opt-in for private/loopback hosts
```

## Basic auth

```yaml

- name: "Legacy API"

    type: api
    base_url: "https://api.example.com"
    paths: ["/users", "/contacts"]
    auth:
      type: basic
      username: "audit_user"
      password: "your_password"
```

Target-level `user` + `pass_from_env` (no `auth` block) also sends Basic. Env-loaded passwords **require** `allowed_hosts` and an `API_` / `REST_API_` / `DATA_BOAR_` prefix:

```yaml

- name: "API with env password"

    type: api
    base_url: "https://api.example.com"
    paths: ["/users"]
    user: "audit_user"
    pass_from_env: "API_REST_PASS"
    allowed_hosts: ["api.example.com"]
```

## Bearer token (static or from environment)

```yaml

- name: "API with bearer"

    type: api
    base_url: "https://api.example.com"
    paths: ["/data"]
    auth:
      type: bearer
      token: "eyJhbGc..."   # or use token_from_env: "API_TOKEN" to read from env
      allowed_hosts: ["api.example.com"]  # required for token_from_env (#1977)
```

## OAuth2 client credentials (machine-to-machine)

```yaml

- name: "Internal Users API"

    type: api
    base_url: "https://api.example.com"
    paths: ["/users", "/profiles"]
    auth:
      type: oauth2_client
      token_url: "https://auth.example.com/oauth/token"
      client_id: "audit-client"
      client_secret: "${API_OAUTH_SECRET}"   # or literal secret
      scope: "read:users"
      allowed_hosts: ["api.example.com", "auth.example.com"]  # required for ${…} / *_from_env
```

Set the env var (e.g. `API_OAUTH_SECRET`) in the environment where the app runs. `${VAR}` and `*_from_env` both count as environment secrets: list **every** host that receives the secret (API + token endpoint).

## Custom headers (e.g. API key or Negotiate)

```yaml

- name: "API with custom header"

    type: api
    base_url: "https://api.example.com"
    paths: ["/export"]
    auth:
      type: custom
      headers:
        Authorization: "Bearer ..."
        X-API-Key: "your-api-key"
```

If you omit `auth` but set `user`/`username` and `pass`/`password` on the target, **basic** auth is applied.

### Targets: Datadog Logs (read-only)

The `datadog` connector reads log events from the Datadog Logs API v2 with up to 5 `GET` requests to the list-events endpoint (paginated). A required `query` and a `now-1h`/`now` window (`time_from` / `time_to`) bound the read. The connector accepts only official Datadog API hosts over `https`, through the same host-pinning guard as other outbound connectors. It sends `DD-API-KEY` and `DD-APPLICATION-KEY` headers with values that it reads from environment variables named in config (`auth.api_key_from_env`, `auth.app_key_from_env`; defaults `DATADOG_API_KEY`, `DATADOG_APP_KEY`); the loader refuses inline keys. The application key requires the read-only `logs_read_data` permission, and the connector uses no write scope.

```yaml
targets:
  - name: datadog-logs
    type: datadog
    query: "service:synthetic-audit"
    auth:
      api_key_from_env: DATADOG_API_KEY
      app_key_from_env: DATADOG_APP_KEY
```

**What the connector scans:** only `data[].attributes.message`, up to 500 characters per event, up to `file_scan.sample_limit` messages (default 5, hard cap 100) and at most 5 pages. When a cap stops pagination, the engine records `limit_reached` in `scan_failures`, so the report shows partial coverage instead of a silent "no findings". Findings land in **Application findings** with `path=logs/events` and `file_name=message` and carry metadata only: the connector does not persist raw log values in findings, failures, or reports.

**What the connector does not read:** log indexes, dashboards, monitors, APM/RUM/traces, metrics, attachments, `tags`, `host`, `service`, and the other event attributes; error response bodies; events beyond the sample cap, outside the time window, or outside `query`. The connector writes, creates, deletes, and reconfigures nothing in Datadog.

**Not tested against the real Datadog service:** the test suite exercises a simulated API only.

### Targets: Power BI and Power Apps (Dataverse)

**Power BI** and **Dataverse (Power Apps)** use Azure AD OAuth2 client credentials. No extra package is required (httpx is already a dependency).

## Power BI (`type: powerbi`)

- Required: `name`, `tenant_id`, `client_id`, `client_secret` (or under `auth:`).
- Optional: `workspace_ids` or `group_ids` (list of workspace GUIDs) to limit scan; omit to use “My workspace” and all workspaces.
- Azure AD app must have Power BI permission `Dataset.Read.All` or `Dataset.ReadWrite.All`. If using a service principal, enable “Allow service principals to use Power BI APIs” in the Power BI admin portal.

```yaml

- name: "Power BI Compliance"

    type: powerbi
    tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
    client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
    client_secret: "${POWERBI_CLIENT_SECRET}"
    # workspace_ids: ["group-guid-1"]
```

## Dataverse / Power Apps (`type: dataverse` or `type: powerapps`)

- Required: `name`, `org_url` (or `environment_url`, e.g. `<https://myorg.crm.dynamics.co>m`), `tenant_id`, `client_id`, `client_secret` (or under `auth:`).
- Azure AD app needs application permission to Dataverse (admin consent). Scope is derived from `org_url`.

```yaml

- name: "Dataverse HR"

    type: dataverse
    org_url: "https://myorg.crm.dynamics.com"
    tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
    client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
    client_secret: "${DATAVERSE_CLIENT_SECRET}"
```

Findings from Power BI and Dataverse appear in the **Database findings** sheet. Sampling uses `file_scan.sample_limit` (default 5). Inventory metadata for these connectors (API version hints and transport) appears in the **Data source inventory** sheet.

### Targets: shared content (SMB, WebDAV, SharePoint, NFS)

Install optional deps: `uv pip install -e ".[shares]"`.

## SMB/CIFS

```yaml

- name: "FileServer HR"

    type: smb
    host: "fileserver.company.local"
    share: "HR"
    path: "Documents"
    user: "audit_user"
    pass: "***"
    domain: "COMPANY"   # optional
    port: 445
    recursive: true
    # Lab / RFC1918 hosts need this opt-in; without it, SMB refuses the host
    # before register_session (no NTLM to an unexpected peer — #1715).
    # allow_private_networks: true
```

## WebDAV

```yaml

- name: "WebDAV Storage"

    type: webdav
    base_url: "https://webdav.company.com/dav"
    user: "audit"
    pass: "***"
    path: "archive"
    recursive: true
    verify_ssl: true
```

## SharePoint

```yaml

- name: "SharePoint HR"

    type: sharepoint
    site_url: "https://sharepoint.company.com/sites/hr"
    path: "Shared Documents"
    user: "audit@company.com"
    pass: "***"
```

## NFS (path = local mount point; mount NFS before scanning)

```yaml

- name: "NFS Export"

    type: nfs
    host: "nfs.company.local"
    export_path: "/export/data"
    path: "/mnt/nfs_data"   # local mount point
```

## Object storage (Amazon S3 and S3-compatible APIs)

Read-only **list + GET** against a **single bucket**, then the same file pipeline as share connectors (extensions, compressed archives, optional SQLite-as-DB). **Enterprise** tier. Built-in drivers: `s3` (AWS) and `s3_compatible` (requires `endpoint_url` for MinIO, Cloudflare R2, SeaweedFS S3 gateway, etc.). Request signing is in-tree SigV4 (**no** `boto3` / `botocore` / `[cloud]` extra).

```yaml

- name: "compat-lab-bucket"
  type: object_storage
  driver: s3_compatible
  bucket: scan-target
  region: us-east-1
  endpoint_url: https://s3.example.com
  prefix: corpus/
  addressing_style: path       # path | virtual; many compat endpoints need path
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
    # session_token_from_env: DATA_BOAR_S3_SESSION_TOKEN   # optional STS / temp creds
  allow_private_networks: true # lab / RFC1918 / loopback only; off on public AWS
  connect_timeout_seconds: 10
  read_timeout_seconds: 60
  max_objects: 10000
  max_download_bytes: 1073741824
  max_object_bytes: 104857600
  report_object_names: false
```

For **AWS only**, use `driver: s3` (virtual-hosted; do not set `endpoint_url` or `addressing_style` on that driver).

The `object_storage` type uses **one driver per provider**; shipped drivers are `s3`, `s3_compatible` and `azure_blob`.

**Reading the objects:** each object goes through the same `file_scan` pipeline as a local file, with the same limits (`max_inner_size`, `max_members`, `max_total_uncompressed`, `max_expansion_ratio`) and the same `file_passwords`. An object that is downloaded but not fully read records `extract_failed`, with the reason in the details, and does not count as scanned; findings already made are kept. The same applies to an archive with a part that could not be read, or whose content is not an archive.

### Example — AWS S3 (tested against the real AWS service with synthetic data)

```yaml

- name: "aws-audit-prefix"
  type: object_storage
  driver: s3
  bucket: customer-audit-bucket
  region: sa-east-1
  prefix: lgpd-corpus/
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

**Tested against the real Amazon S3 service on 2026-11-25** (session `882f4d7642da_20261125_172825`, see [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) with synthetic data only, using a read-only IAM user whose policy allows `s3:ListBucket` restricted to the target prefix and `s3:GetObject` on `<prefix>*`; with such a policy the target **must** set `prefix:` (without it AWS answers AccessDenied, which comes from the policy, not from the driver). See the least-privilege policy example in this section (around line 1232). Validate in your account before production.

### Example — Azure Blob Storage (driver: azure_blob)

A container SAS (Shared Access Signature) with read and list only (`sp=rl`, `sr=c`) is the recommended credential. The account name is **not a secret**: it is part of the public hostname (`<account>.blob.core.windows.net`), the same way the S3 `bucket` is an inline key.

```yaml

- name: "azure-corpus-sintetico"
  type: object_storage
  driver: azure_blob
  account_name: <account>
  container_name: corpus
  prefix: lgpd-corpus/
  auth:
    sas_token_from_env: DATA_BOAR_AZURE_SAS_TOKEN
```

Least privilege: a container SAS with only read (`r`) and list (`l`) permissions is enough for scanning and safer than an account key, because it cannot be used to overwrite or delete data. The SAS must use HTTPS only and have an expiry date. Only the SAS was tested against the real service. `account_key_from_env` (Shared Key) is not verified against Azure ([#2369](https://github.com/DataBoar/data-boar/issues/2369)); Entra ID is not supported yet ([#2368](https://github.com/DataBoar/data-boar/issues/2368)).

**Tested against the real Azure Blob Storage service on 2026-11-25** (session `882f4d7642da_20261125_172825`, see [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) with synthetic data only, using a container SAS with `sp=rl`, `sr=c`, and `spr=https` scoped to the target container. Set `prefix:` when the SAS or listing scope requires it. Validate in your account before production.

### Example — MinIO / generic compatible endpoint

Use `driver: s3_compatible` and `endpoint_url` (often `addressing_style: path`). Same credential pattern as the YAML above.

**Tested on 2027-01-01** with synthetic data against a local **MinIO** (community edition, build of 2025-05-24) and **Garage** v2.1.0, over HTTP and HTTPS, with `path` and `virtual` addressing: [object_storage_minio_garage_2519_2027-01-01.md](ops/evidence/object_storage_minio_garage_2519_2027-01-01.md). AIStor and other vendor appliances are **not tested**.

```yaml
- name: "minio-internal"
  type: object_storage
  driver: s3_compatible
  bucket: audit-bucket
  region: us-east-1
  endpoint_url: http://minio.internal.example:9000
  allow_insecure_http: true        # only for http://; remove both lines for https:// on a public address
  allow_private_networks: true     # also required for https:// on a private address
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

With a wrong secret, MinIO records `auth_failed`; Garage answers `AccessDenied`, so the record is `permission_denied`. For Garage, `region` must be the one in its configuration (`garage` in its examples).

### Example — Self-hosted S3-compatible endpoint (HTTPS, e.g., SeaweedFS with TLS)

The operator validated the S3 connector against AWS S3, **SeaweedFS 4.54** and JuiceFS. The evidence file kept in this repository covers SeaweedFS over HTTPS with a self-signed certificate (2026-11-20): [object_storage_seaweedfs_2306_5_2026-11-20.md](ops/evidence/object_storage_seaweedfs_2306_5_2026-11-20.md). MinIO: see the example above. Cloudflare R2 is **not tested against the real service**.

```yaml
- name: "seaweedfs-https"
  type: object_storage
  driver: s3_compatible
  bucket: databoar-sintetico
  region: us-east-1
  endpoint_url: https://127.0.0.1:19443
  addressing_style: path
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
  allow_private_networks: true      # required for RFC1918 / loopback endpoints
  connect_timeout_seconds: 10
  read_timeout_seconds: 60
  max_objects: 10000
  max_download_bytes: 1073741824
  max_object_bytes: 104857600
```

- **TLS:** The example uses a self-signed cert with `SSL_CERT_FILE` pointing to the local CA (no `verify_ssl: false` in config). The driver never disables TLS verification.
- **`allow_private_networks: true`** is required because the endpoint resolves to a loopback address (`127.0.0.1`).
- **`addressing_style: path`** is the default and works with SeaweedFS; `virtual` is also accepted.

### Example — Self-hosted S3-compatible endpoint (internal HTTP, no TLS)

On `s3_compatible` only, set **both** `allow_private_networks: true` and `allow_insecure_http: true` to use a plaintext `http://` endpoint against a private (RFC1918/ULA) address. The resolver must return a private address; public IPs are refused. Link-local (`169.254.0.0/16`) and cloud metadata addresses are refused even with both flags. The scan emits a warning and the inventory records `transport_security: none`.

```yaml
- name: "internal-s3-http"
  type: object_storage
  driver: s3_compatible
  bucket: audit-bucket
  region: us-east-1
  endpoint_url: http://s3.internal.example:9000
  allow_insecure_http: true
  allow_private_networks: true
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

**Still refused:**
- `http://` without both flags
- Over HTTP, any host resolving to a non-private (including public) address
- Link-local (`169.254.0.0/16`) and cloud metadata addresses, even with both flags
- Redirects (never followed)
- `allow_insecure_http` on `driver: s3`

### Example — Cloudflare R2 (not tested against the real R2 service)

```yaml

- name: "r2-read-prefix"
  type: object_storage
  driver: s3_compatible
  bucket: audit-bucket
  region: auto
  endpoint_url: https://<ACCOUNT_ID>.r2.cloudflarestorage.com
  prefix: exports/
  addressing_style: path
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

Replace `<ACCOUNT_ID>` with your Cloudflare account id. **Not tested against the real Cloudflare R2 service** in published evidence.

- **Credentials:** values live only in the environment via `auth.*_from_env` names (no inline keys, no AWS credential chain, no shared credentials file, no instance metadata, no anonymous access). Env var names follow the project prefix rules ([#1977](https://github.com/DataBoar/data-boar/issues/1977)). Optional `session_token_from_env` supports short-lived STS-style keys when you inject them at runtime.
- **Transport:** `https` by default; TLS certificate verification is always on. On **`s3_compatible` only**, set **`allow_insecure_http: true`** (same key and opt-in semantics as dashboard `api.allow_insecure_http`) together with **`allow_private_networks: true`** to use plaintext `http://` against a **private** endpoint (the resolver must return an RFC1918/ULA address; public IPs are refused). The scan emits a **warning** and inventory reports **`transport_security: none`**. `allow_private_networks: true` alone still applies when you set a lab-style `endpoint_url` on `s3_compatible` over HTTPS.
- **Limits (defaults are suggestions):** `max_objects`, `max_download_bytes`, and `max_object_bytes` may each be a positive integer or `unlimited`. When a cap is hit, listing or download stops, the scan records **partial coverage** (counts and bytes not scanned), and the Excel **Target coverage** sheet explains why. Raising limits increases list traffic, temporary disk use, and runtime — tune per target. Per-scan limit override is **not** in this release ([#2313](https://github.com/DataBoar/data-boar/issues/2313)). Setting `unlimited` does not disable the built-in listing page ceiling (the connector still stops listing at its internal maximum of pages and records `limit_reached`).
- **`Content-Encoding`:** objects stored with `gzip` or `deflate` are decoded before the scan. The decoded size is limited by the lowest of `max_object_bytes`, `file_scan.max_total_uncompressed` (1 GB by default) and `file_scan.max_expansion_ratio` (200 times the stored size by default, never less than 1 MB), also with `max_object_bytes: unlimited` and with `scan_compressed` off. An object above the limit records `too_large`. Another encoding (for example `br`), or content that cannot be decoded in full, records `extract_failed` for that object.
- **Object keys:** segments containing `.` or `..` are skipped and reported as `unsafe_key`. Object versions and anonymous buckets are **not** supported.
- **Partial coverage vs “no findings”:** **Target coverage** can show `PARTIAL` even when the findings sheet is empty — that is not a clean bill of health. By default, **unscanned object names** appear only as **counts** in coverage output; set `report_object_names: true` on the target when you need names in the coverage sheet (findings always carry the object path for hits).
- **LGPD / GDPR:** scanning a customer bucket processes **their** personal data. Lawful basis, purpose limitation, retention, and DPA terms stay with the **customer**; Data Boar performs technical read and classification only.
- **Evidence posture:** reports describe what was read under your config — **evidence for triage, not a legal conclusion** and not protection against regulatory fines.
- **Evidence:** CI uses a simulated S3. Operator proof against **SeaweedFS 4.54** (Podman, TLS) on **2026-11-20** with the synthetic corpus is in [object_storage_seaweedfs_2306_5_2026-11-20.md](ops/evidence/object_storage_seaweedfs_2306_5_2026-11-20.md). Amazon S3: operator proof against real service on **2026-11-25** (session `882f4d7642da_20261125_172825`, see [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) with read-only IAM user. MinIO and Garage: local proof on **2027-01-01** in [object_storage_minio_garage_2519_2027-01-01.md](ops/evidence/object_storage_minio_garage_2519_2027-01-01.md). Cloudflare R2: **not tested against the real service**. A JuiceFS ce-v1.4.2 S3 gateway (Podman, plaintext HTTP on loopback) was also read on **2026-12-12** with one synthetic CSV, and both refusals without the opt-in flags were confirmed ([#2519](https://github.com/DataBoar/data-boar/issues/2519)).

### IAM — least privilege (AWS)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListOnlyThePrefix",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::<bucket>",
      "Condition": { "StringLike": { "s3:prefix": ["<prefix>*"] } }
    },
    {
      "Sid": "ReadOnlyThePrefix",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::<bucket>/<prefix>*"
    }
  ]
}
```

Notes:

- Without a `prefix` on the target, omit the `Condition` block and use `arn:aws:s3:::<bucket>/*` for `GetObject`.
- SSE-KMS objects need **`kms:Decrypt`** on the CMK used by the bucket.
- Never grant blanket **`s3:*`** or any write/delete action for audit-only use.
- **Cloudflare R2:** prefer an API token scoped to **Object Read** on the bucket. **Not tested against the real service.**
- **MinIO:** attach an equivalent JSON policy to the user. Tested on 2027-01-01 with a user that may only list and read one prefix.

IAM action semantics: [Actions, resources, and condition keys for Amazon S3](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazons3.html) (AWS documentation; verify against your org's IAM console before deploy).

Findings use the **Filesystem findings** sheet; partial-scan reasons appear under **Target coverage**. Architecture: [TECH_GUIDE.md — Object storage](TECH_GUIDE.md).

All share types use the same `file_scan` settings (extensions, recursive, scan_sqlite_as_db, `sample_limit`, `file_sample_max_chars`, file_passwords). Findings appear in the **Filesystem findings** sheet.

### Microsoft Graph (`type: sharepoint_online`)

Read-only Microsoft 365 reader through Graph. **Enterprise** tier. Core install only (`httpx`), not the `shares` extra. **Two modes:** `auth.mode: delegated` with `drive: me` (human device-code sign-in) and `auth.mode: app_only` with `drive: users` (certificate, unattended — **implemented, not validated on any work tenant**, [#2262](https://github.com/DataBoar/data-boar/issues/2262)). CI uses a **simulated** Graph for both modes. Delegated proof on a **personal** OneDrive: [m365_graph_onedrive_delegated_2260_2026-11-18.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2260)). SharePoint Online libraries and customer tenants remain **not validated**.

#### Delegated mode (`drive: me`)

```yaml

- name: "onedrive-sintetico"

    type: sharepoint_online
    auth:
      mode: delegated
      tenant: consumers                     # tenant GUID or alias: <TENANT_ID>, consumers, organizations, common
      client_id: <APP_CLIENT_ID>            # Application (client) ID, a GUID; not a secret
      login_host: login.microsoftonline.com # Microsoft Entra authority host of your cloud
      scopes: "https://graph.microsoft.com/Files.Read offline_access"
      # token_cache_path: /var/lib/data-boar/m365/token.json  # OPTIONAL; absent = memory only
    graph:
      base_url: https://graph.microsoft.com/v1.0  # Graph endpoint and API version of your cloud
    download_host_suffixes:                 # pre-authenticated download hosts
      - .microsoftpersonalcontent.com       # personal OneDrive, observed on 2026-11-17
    drive: me                               # only value accepted now
    root_folder: /DataBoar-Sintetico        # or root_folder_id (exactly one); never the drive root
    include_names: []                       # exact file names; [] = no name filter (explicit)
    max_depth: 32                           # 1..256; 1 = only the direct files of root_folder
    max_file_bytes: 104857600               # 1 byte..2 GiB
    page_size: 200                          # 1..1000, children per Graph page
    max_pages_per_folder: 10000             # 1..1000000
    http_timeout_seconds: 30                # 1..600
    throttle_max_wait_seconds: 120          # 1..600, ceiling for Retry-After and backoff
```

**Every key above is required except `auth.token_cache_path`; there is no default anywhere** (neither in the code nor in the configuration loader). A missing key stops the target before any network call with `config_error` "required key `<key>` is missing (sharepoint_online has no defaults)"; an invalid value fails the same way and cites the key (for example "graph.base_url must be an https URL with a path and no port, userinfo, query or fragment"). The only exception is the pair `root_folder` / `root_folder_id`: exactly one of them. The values shown are those of the Microsoft global cloud ([Graph national cloud deployments](https://learn.microsoft.com/en-us/graph/deployments)); for another cloud see [TECH_GUIDE.md](TECH_GUIDE.md#microsoft-365-via-graph). `--validate-config` reports the missing keys too.

- **Sign-in:** OAuth device code, public client, **no client secret**. The reader prints the verification address and the code on standard error.
- **Name filter and depth:** `include_names` lists exact, case-sensitive file names; any other file is neither downloaded, reported nor listed by `list_scope()`, and a similar name (`A.txt`, `a.txt.bak`, `xa.txt`) does not match. `[]` means no name filter and must be written explicitly. `max_depth: 1` reads only the files directly in `root_folder` and never enters a subfolder. Items left out by `max_depth` are recorded as `limit_reached`, with the count.
- **Download hosts:** on 2026-11-17 a probe on a personal OneDrive saw `/content` answer `302` with a `Location` on `my.microsoftpersonalcontent.com`; the files downloaded from it without `Authorization` and their SHA-256 matched the local copies. `.files.1drv.com` and `.sharepoint.com` were **not observed** and stay hypotheses; add them only after seeing them in your environment.
- **Optional token cache:** `auth.token_cache_path` is the only optional key. Absent, nothing is written anywhere and the refresh token lives in memory only (one device code per run). Present, the refresh token is kept in that file so the next run renews **without** a device code or a new MFA prompt, including a run without a terminal. Refused on Windows (no POSIX permissions). Rules and risk: [TECH_GUIDE.md](TECH_GUIDE.md#optional-refresh-token-cache).
- **Who approves the hosts:** the login host and the Graph host come from the YAML, but the YAML does not approve them. The operator does, outside the YAML, through the existing credential host gate: with `DATA_BOAR_CREDENTIAL_STRICT=1`, both hosts must be in `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (for the global cloud, `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS=login.microsoftonline.com,graph.microsoft.com`), at load time and again when the scan starts; a YAML `allowed_hosts` can only narrow that list. **Without strict mode the gate does not run** (the same #2103 semantics as every other connector): the reader then checks only the host format, so production should set strict mode.
- **Read-only scopes:** `auth.scopes` accepts only read permissions, `<Resource>.Read`, `.Read.All` or `.Read.Selected` (bare, or on the `graph.base_url` host), plus `offline_access`. Anything with `Write`, `Manage` or `FullControl`, or any other shape, fails with `config_error` citing `auth.scopes`.
- **A human at a terminal is required** in delegated mode. Only the one-shot CLI scan (`python main.py --config ...`, or `docker run -it`) may sign in. The web dashboard, the API and schedulers never sign in: a delegated target started from them fails with `auth_required`. Unattended scans use [app-only mode](#app-only-mode-drive-users) below.
- **Scope:** `Files.Read` gives the token read access to the **whole drive**. The reader, not the token, restricts the scan: it resolves `root_folder` once and walks only item ids below it. Shortcuts to other drives, packages, items flagged as malware or deleted and items from another drive are skipped and reported as one `skipped` failure with counts only.
- **Tokens** stay in memory for the duration of the scan and are never written to disk, logs, reports or findings.
- **No secret:** delegated mode has none. The client ID is not a secret and stays in the YAML; keep the customer's configuration (with its tenant and client ID) outside any repository, and use placeholders such as `<APP_CLIENT_ID>` and `<TENANT_ID>` in documents and tickets.
- **Findings** go to the **Filesystem findings** sheet with paths such as `onedrive:/DataBoar-Sintetico/sub/a.txt` (no item ids, account names or URLs).
- Operator steps (app registration, consent, revocation, evidence): [M365_GRAPH_DELEGATED_RUNBOOK.md](ops/M365_GRAPH_DELEGATED_RUNBOOK.md). Customer administrator pilot: [M365_GRAPH_CUSTOMER_PILOT.md](ops/M365_GRAPH_CUSTOMER_PILOT.md). Entra registration, consent and the unverified publisher limit: [TECH_GUIDE.md](TECH_GUIDE.md#microsoft-365-via-graph). Governance (customer responsibility, impact assessment, optional notice templates): [M365_GRAPH_GOVERNANCE.md](ops/M365_GRAPH_GOVERNANCE.md).

#### App-only mode (`drive: users`) {#app-only-mode-drive-users}

Unattended scans of OneDrive accounts in a **customer tenant** using a **certificate** (no client secret, no refresh token, no `auth.token_cache_path`). **Not validated** against any real work tenant — simulated tests only ([#2262](https://github.com/DataBoar/data-boar/issues/2262), design T8.4).

```yaml
targets:
  - name: m365-onedrive-rh
    type: sharepoint_online
    auth:
      mode: app_only
      tenant: <TENANT_ID>                   # customer tenant GUID only (not consumers/common)
      client_id: <APP_CLIENT_ID>
      login_host: login.microsoftonline.com
      scopes: https://graph.microsoft.com/.default
      credential:
        type: certificate
        certificate_path: /etc/databoar/m365/app-cert.pem
        private_key_path: /etc/databoar/m365/app-key.pem
        private_key_passphrase_from_env: null
        certificate_sha256: <64_HEX_SHA256_OF_CERT_DER>
        assertion_lifetime_seconds: 300
    graph:
      base_url: https://graph.microsoft.com/v1.0
    download_host_suffixes: [".sharepoint.com"]
    drive: users
    users:
      source: group                         # group | list
      group_id: <GROUP_OBJECT_GUID>         # with source: group; use user_ids with source: list
      include_disabled: false
      max_users: 500
      root_folder: /
      exclude_folders: []
    include_names: []
    max_depth: 32
    max_file_bytes: 104857600
    page_size: 200
    max_pages_per_folder: 10000
    http_timeout_seconds: 30
    throttle_max_wait_seconds: 120
```

**Every key is required; there is no default.** Top-level `root_folder` / `root_folder_id` and `auth.token_cache_path` are **rejected** in app-only mode (use `users.root_folder`). `users.user_ids` replaces `users.group_id` when `users.source: list`. Private key files must be mode `0600` outside any Git tree. Operator runbook: [M365_GRAPH_APP_ONLY_RUNBOOK.md](ops/M365_GRAPH_APP_ONLY_RUNBOOK.md). Governance: [M365_GRAPH_GOVERNANCE.md](ops/M365_GRAPH_GOVERNANCE.md).

### Microsoft Graph mail (`type: exchange_online`)

Read-only scan of Exchange Online message bodies and attachments through Microsoft Graph. **Enterprise** tier (`connector_exchange_online`). Sign-in is **app-only with a certificate**: there is no EWS, password, client secret or device code. Tested only against a simulated Graph, **not validated** on a real tenant.

```yaml
targets:
  - name: exchange-mail
    type: exchange_online
    auth:
      mode: app_only
      tenant: 00000000-0000-0000-0000-000000000000      # your own values from here on
      client_id: 00000000-0000-0000-0000-000000000000
      login_host: login.microsoftonline.com
      scopes: https://graph.microsoft.com/.default
      credential:
        type: certificate
        certificate_path: /etc/databoar/m365/app-cert.pem
        private_key_path: /etc/databoar/m365/app-key.pem
        private_key_passphrase_from_env: null
        certificate_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
        assertion_lifetime_seconds: 300
    graph:
      base_url: https://graph.microsoft.com/v1.0
    download_host_suffixes: [".sharepoint.com"]
    mailboxes:
      source: group                                     # group | list
      group_id: 00000000-0000-0000-0000-000000000000
      include_disabled: false
      max_mailboxes: 100
    messages:
      page_size: 100
      max_pages_per_mailbox: 1000
      max_attachment_bytes: 26214400
    include_names: []
    max_file_bytes: 26214400
    http_timeout_seconds: 30
    throttle_max_wait_seconds: 60
```

**Every key is required; there is no default.** `python main.py --config config.yaml --validate-config` checks that the keys are present and, in strict mode, that the login and Graph hosts are approved. Values, the certificate and the permissions are checked only when the scan runs.

| Key | Rule |
| --- | --- |
| `auth.mode` | `app_only` only. `auth.token_cache_path` and `headers` are rejected. |
| `auth.scopes` | Exactly `https://<graph host>/.default`. |
| `auth.credential.*` | Absolute paths, the SHA-256 of the certificate in DER form (64 hex digits) and an assertion lifetime of 60 to 600 seconds. `private_key_passphrase_from_env` is a variable name or `null`. |
| `download_host_suffixes` | At least one suffix. Mail is read from the Graph host only, so the value does not widen this scan. |
| `mailboxes.source` | `group` with `group_id`, or `list` with `mailbox_ids`. Object GUIDs only, never e-mail addresses. |
| `mailboxes.max_mailboxes` | 1 to 100000. A group with more users than this ends the target with `config_error`. |
| `messages.page_size` | 1 to 1000 messages per page. |
| `messages.max_pages_per_mailbox` | 1 to 1000000. Also caps the attachment and group member listings. |
| `messages.max_attachment_bytes`, `max_file_bytes` | Up to 2 GiB each. The smaller one applies to each attachment. |
| `include_names` | Exact attachment file names; `[]` means no filter. |
| `http_timeout_seconds`, `throttle_max_wait_seconds` | 1 to 600 each. |

**Application permissions, with admin consent:**

- `Mail.Read`, for bodies and attachments. `Mail.ReadBasic.All` does not give access to the body.
- `GroupMember.ReadBasic.All`, only with `mailboxes.source: group`.
- `User.Read.All`, only with `mailboxes.include_disabled: false`.

`Mail.Read` lets the app read every mailbox in the tenant; the `mailboxes` block limits the reader, not the token. To limit the app itself, the Exchange administrator can use [RBAC for Applications](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac), which Data Boar has not tested. Permission details: [Microsoft Graph permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference). Certificate steps: [M365_GRAPH_APP_ONLY_RUNBOOK.md](ops/M365_GRAPH_APP_ONLY_RUNBOOK.md).

**What is read:** the body of each message in the mailbox, with no folder or date filter, and attachments with an extension in `file_scan.extensions` or with no extension. Findings go to **Filesystem findings**, with path `mailbox:<id>/message:<id>` and file name `body` or the attachment name.

**What is not read, and not recorded:** subject, sender and recipients; attachments with another extension or outside `include_names`; group members that are not users, including nested groups; accounts confirmed as disabled.

**What is recorded in `scan_failures`:**

| Reason | When |
| --- | --- |
| `limit_reached` | A listing hit `messages.max_pages_per_mailbox` before its end. |
| `skipped` | An attachment is over the size limit, or was listed without name, id or size. |
| `permission_denied` | Graph refused a mailbox, a listing or an attachment. Also the count of mailboxes skipped because the account could not be confirmed as enabled. |
| `throttled`, `unreachable` | Graph kept throttling or failing, or the network failed. |
| `scope_violation` | Graph returned an unexpected listing or next-page link. |
| `auth_failed` | The token was refused. |
| `config_error` | A key in the target is invalid, or the certificate or private key could not be used, for example a wrong SHA-256, or a key inside a Git tree. A host with etckeeper makes `/etc` a Git tree. |

A failure in one mailbox, message or attachment does not stop the others. The target ends early on `auth_failed` or `config_error`, after three requests in a row with no usable answer, or when the group listing fails.

### Global options (excerpt)

```yaml
file_scan:
  extensions: [.txt, .csv, .pdf, .docx, .xlsx]
  recursive: true
  scan_sqlite_as_db: true
  sample_limit: 5   # row-style caps (e.g. SQLite-as-DB per column, Power BI / Dataverse TOPN)
  file_sample_max_chars: 12000   # UTF-8 chars read per plain-text file (.txt, .md, …) on FS/shares
  # Optional: scan inside compressed files (off by default)
  # When true, candidate archives (zip, tar, gz, bz2, xz, 7z, etc.) are opened and inner members
  # with supported extensions are scanned as if they were regular files. Inner paths appear in
  # findings as e.g. "backup.zip|inner/path/file.csv". This may significantly increase run time,
  # disk I/O and temporary space usage; enable only when needed.
  scan_compressed: false
  # Optional: max uncompressed size per archive member (bytes). Valid range 1 MB–500 MB; default 10 MB if omitted.
  # Members larger than this are skipped (and recorded as archive_budget_exceeded, including when the
  # member extension is outside file_scan.extensions). Alias: scan_compressed_max_inner_size.
  # max_inner_size: 50_000_000   # e.g. 50 MB
  # Aggregate budgets (#1233): stop opening further members when exceeded (fail-closed → scan_failures
  # reason archive_budget_exceeded). Checked from declared sizes before materializing member bytes.
  # max_members: 1000                  # default 1000; clamped 1–100000
  # max_total_uncompressed: 1000000000 # default 1 GiB; sum of declared member sizes
  # max_expansion_ratio: 200           # default 200; total_uncompressed / archive file size
  # Optional: restrict which archive types to open; if omitted, a sensible default list is used.
  # compressed_extensions: [".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z"]
  # For .7z support install the optional extra: pip install -e ".[compressed]" (or uv sync --extra compressed).
  # Optional: passwords for password-protected files (PDF, Office Open XML e.g. .docx/.pptx/.xlsx/.xlsm)
  # Keys: extension with leading dot (e.g. ".pdf", ".pptx", ".xlsx") or "default"; values: password string.
  # Without a matching password, encrypted files are skipped (no content extracted).
  # file_passwords:
  #   ".pdf": "my-pdf-secret"
  #   ".pptx": "presentation-pass"
  #   ".xlsx": "workbook-pass"
  #   default: "fallback-for-any-encrypted"

```

**Relational database sampling (SQLAlchemy SQL targets + Snowflake connector):** Per-column reads apply `WHERE <column> IS NOT NULL` before the row cap so sparse columns still yield non-empty samples for the detector when non-null values exist. Distinct values are joined with **U+241F** (unit-separator symbol), not spaces, so form-only PAN regexes cannot match across INTEGER years or sequential ids (#1332 — `connectors/sample_value_dedup.py`). Optional process environment variable **`DATA_BOAR_SQL_SAMPLE_LIMIT`** (integer, clamped to **1** through **10000**) **replaces** `file_scan.sample_limit` for those connectors when set—useful for production break-glass without editing YAML. Optional YAML **`sql_sampling.overrides`** tightens or loosens the default **per target name** (must match `targets[].name`), **per table** under that target (`schema.table` or bare `table`), then **per table name pattern** (`fnmatch`, e.g. `*_audit`) before falling back to `file_scan.sample_limit`. You may split overrides into a separate file (same schema as the `sql_sampling` block or bare `overrides:`) and reference it with root keys **`sql_sampling_file`** (single path) and/or **`sql_sampling_files`** (list, merged in order; later files override earlier ones). Inline `sql_sampling` in the main config **wins** over fragments when the same key is set. Paths (relative or absolute) must resolve **inside** the main config file’s directory; `..` and absolute paths outside that directory are rejected. **`load_config`** and **`normalize_config(..., config_path=...)`** expand fragments; calling **`normalize_config(dict)`** without `config_path` does **not** read external files. Implementation: `core/sampling.py` / `core/sampling_policy.py` + `connectors/sql_sampling.py` — `SamplingManager` picks a **strategy label** per dialect (and optional table metadata); `SQLConnector` / Snowflake / embedded SQLite-as-DB log that label **once per table** at INFO for a short audit trail. Legacy entry point: `SqlColumnSampleQueryBuilder.build` → same SQL.

**SRE sampling knobs (database targets):** Generated sampling statements start with the line comment **`-- Data Boar Compliance Scan`** so operators can attribute activity in engine views. On each **database** target you may set **`sample_statement_timeout_ms`** or **`sample_statement_timeout_seconds`** (use **`0`** to disable); when unset the connector defaults to **5000 ms** for short reads. That budget drives a MySQL **`/*+ MAX_EXECUTION_TIME(N) */`** optimizer hint and a per-sample PostgreSQL **`SET LOCAL statement_timeout`** (wrapped in a short transaction). **SQL Server has no equivalent query-level time hint** (T-SQL does *not* accept `OPTION (MAX_EXECUTION_TIME = …)`), so the budget is recorded in the audit log only; tighten MSSQL reads via the connection-level **`connect_timeout`** and DBA-side resource governor. **`DATA_BOAR_SAMPLE_STATEMENT_TIMEOUT_MS`** overrides the budget from the process environment. Optional **`inter_query_delay_ms`** adds a sleep between column samples to reduce burst load. Approximate table sizes for “large table” sampling strategies come from **catalog statistics** (`connectors/sql_table_row_estimate.py`), never **`COUNT(*)`** on the heap.

```yaml
# Optional: convention-over-config row caps for SQL + Snowflake (still clamped by DATA_BOAR_SQL_SAMPLE_LIMIT when set).
# sql_sampling_file: configs/sampling_overrides.yaml   # optional fragment (YAML) merged before inline block below
# sql_sampling_files: [configs/team_a.yaml, configs/team_b.yaml]
sql_sampling:
  overrides:
    targets:
      legacy_oracle_db:
        sample_limit: 5
        tables:
          "HR.PAYROLL": 2
    patterns:
      "*_audit": 100
      "*_logs": 50
```

**Scan inside compressed files (`scan_compressed`, `max_inner_size`, `max_depth`, aggregate budgets):** Enabling **`scan_compressed: true`** may **significantly increase run time, disk I/O and temporary space**. Use it only when you need to inspect contents of archives; when first enabling it, consider a smaller target scope (e.g. one directory or a limited set of paths). The **`max_inner_size`** value is validated and clamped to 1 MB–500 MB; if invalid or omitted, a safe default (10 MB) is used so that very large inner members are skipped. A member whose declared size exceeds **`max_inner_size`** records **`archive_budget_exceeded`** even when its extension is not in **`extensions`** (content is not examined). **`max_depth`** (default **3**, range **0–10**) controls the maximum recursion depth for nested archives (archives within archives); `max_depth: 0` disables nested archive scanning entirely; `max_depth: 1` scans top-level members and allows one level of nested archives inside them, `max_depth: 2` allows two levels, etc. **Aggregate budgets** (anti zip-bomb / DoS) always apply when scanning archives: **`max_members`** (default **1000**), **`max_total_uncompressed`** (default **1 GiB** of declared sizes), and **`max_expansion_ratio`** (default **200** = cumulative declared uncompressed total ÷ **root archive file size**). Exceeding any limit records **`scan_failures`** with reason **`archive_budget_exceeded`** and stops further members in that archive (fail-closed; no silent skip). Nested archives inside **zip**, **tar** and **7z** are recursively scanned up to `max_depth`, with the same rules in the three formats. Nested-archive detection runs **before** the `extensions` content filter and does not consult `extensions` or `compressed_extensions`: a nested archive is opened even when its extension is in neither list. Nested archives are detected by **magic bytes** (`zip`, `7z`, `gz`, `bz2`, `xz`); a `gz`/`bz2`/`xz` member whose name ends in a tar-family suffix (`.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz`) is opened as a compressed tar, and a member named `*.tar` is opened as a tar (tar has no magic bytes). Members with a dedicated document reader (`.docx`, `.xlsx`, `.pptx`, `.odt`, `.pdf`, …) are handed to the document reader, with their data, only when their extension is in `extensions`, at any depth including the depth limit. A **zip** member that fails to decompress records **`archive_read_error`** in `scan_failures` and the scan continues with the next member. Zip members are inflated in small chunks and the real bytes are counted, because the declared size in the zip headers is not trusted: a member whose stream holds more than its declared size or more than `max_inner_size`, encrypted or not, records **`archive_budget_exceeded`** with the member name and the scan continues with the next member; a stream shorter than declared or with a wrong CRC records `archive_read_error` (`wrong_password` for an encrypted member read with a password). A `.gz`, `.bz2` or `.xz` member inside **zip**, **tar** or **7z** (for example `data.csv.gz`) is decompressed as one file named without the compression suffix and reported as `outer.zip|data.csv.gz|data.csv`; it is read only when that inner name's extension is in `extensions`, up to `max_inner_size` (a larger stream records `archive_budget_exceeded`), and the aggregate budgets count it like any other member. The inner name sets the scope only when the member name really ends in `.gz`, `.bz2` or `.xz`; a member detected as compressed by its magic bytes under another name (for example `report.csv`) is scoped and reported by that name. A compressed member whose name falls outside `extensions`, including another archive such as `x.zip.gz`, is not read and records `archive_read_error` naming the member. A ZIP-LZMA member with a malformed properties header records `archive_read_error` and the scan continues with the next member. A compressed tar (`.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz`), at the top level or nested, is decompressed to the end before its members are read; a truncated or corrupted stream records **`archive_read_error`**, a stream that inflates past what is left of `max_total_uncompressed` or of root size × `max_expansion_ratio` records **`archive_budget_exceeded`**, and in both cases none of its members are read. Nested-archive members at the depth limit are not reopened — a `scan_failures` entry with reason `archive_budget_exceeded` (`max_depth exceeded`) is recorded and the member is yielded as an opaque file. If the **filename extension** claims a supported archive type but **magic bytes** disagree, the file is **not** expanded. **Filesystem** records **`archive_type_mismatch`** in `scan_failures`; share connectors skip expansion without that failure. **`--content-type-check` does not override that**.

**Password-protected files (`file_passwords`):** Some PDFs and Office files can be encrypted with a password. If you need to scan such files, set **`file_scan.file_passwords`** to a dict mapping extension keys (e.g. `".pdf"`, `".docx"`, `".pptx"`, `".xlsx"`, `".xlsm"`) or `"default"` to the password string. Keys are normalized to lowercase with a leading dot. Without a matching password, encrypted files are skipped (no content is extracted) and a `scan_failures` entry is recorded with reason **`encrypted_no_password`** (filesystem, NFS, SMB, WebDAV, SharePoint and Exchange Online targets; object storage records **`extract_failed`** with the reason in the details).

Supported formats:
- **PDF** (password-based decryption via `pypdf`)
- **Office Open XML** (via `msoffcrypto`): `.docx`, `.pptx`, `.xlsx`, `.xlsm` (workbook-level encryption)
- **Excel 97-2003 binary** (via `msoffcrypto` `Xls97File`): `.xls`

Failure states recorded in `scan_failures` (same targets as above):
- **`encrypted_no_password`** — file is encrypted but no password was provided in `file_passwords`
- **`wrong_password`** — the supplied password is incorrect for the encrypted file
- **`decrypt_error`** — other decryption failures (e.g. file corruption, truncated or unreadable package or manifest, unsupported encryption variant)

Use environment variables or a secrets manager for production so passwords are not stored in the config file.

**Archive limit pre-checks for Office documents and PDF:** Before opening Office Open XML (`.docx`, `.xlsx`, `.xlsm`, `.pptx`) or ODF (`.odt`, `.ods`, `.odp`) files with their respective document readers, the connector applies archive-level limits to the underlying ZIP structure. Declared sizes are checked first; then each member that is not ZIP-encrypted is inflated in small chunks and its real bytes counted, so a member whose stream holds more than it declares records `archive_budget_exceeded` before the document reader opens the file. Any other error while decompressing a member (a corrupted stream, a bad CRC, an unsupported method) records that member in `scan_failures` (`archive_read_error`) and the check goes on with the next member, so one unreadable member never switches the check off for the rest. Only a file that cannot be opened as a ZIP at all (for example a legacy `.xls`) is left to the document reader. The ZIP-password fallback for `.pptx` and the `.epub` reader read members the same way, under the same per-part limit. For Office documents, the default per-part limit is **200 MiB** (cumulative total also **200 MiB**); an explicitly configured `max_inner_size` overrides this default. For PDF files, only **`max_inner_size`** applies (via `pypdf` stream configuration limits); the other archive limits (`max_members`, `max_total_uncompressed`, `max_expansion_ratio`) do not apply to PDF structure. Form XObjects reachable from the first 5 pages are checked once each, also when `/Resources` or `/XObject` are indirect objects: a form over `max_inner_size` at any nesting level, more than **32** nesting levels, or more than **1000** distinct forms records `archive_budget_exceeded`. If any limit is exceeded, a `scan_failures` entry with reason **`archive_budget_exceeded`** is recorded and the file is not processed further. This prevents zip/PDF bombs from bypassing limits through the document reader path. The same limits apply to nested archives scanned via `scan_compressed`.

**Pre-checks after decryption and for ZIP-based `.doc`:** a password-protected file gets the same checks as a plaintext one, on the decrypted bytes and before any document library opens them. This covers `.docx`, `.xlsx`, `.xlsm`, `.pptx` and the inner package of an ODF 1.4 `encrypted-package`. A `.doc` that is really a ZIP gets the same check before `mammoth` reads it.

- A member that inflates past its declared size or past the per-part limit records **`archive_budget_exceeded`**. A corrupted member records **`archive_read_error`** and the check goes on.
- A ZIP-LZMA member whose `dict_size` is above the ceiling, the larger of the per-part limit and 64 MiB (200 MiB by default), records **`archive_read_error`** and the whole file is refused.
- A decrypted `.xls` larger than the per-part limit (200 MiB by default, or `max_inner_size`) records **`archive_budget_exceeded`**.
- A ZipCrypto `.pptx` with the right password records no **`encrypted_no_password`**. Without a password it records that reason once per file. With a wrong password, each slide that cannot be read records **`wrong_password`**.

**Extension `.xls` (legacy binary, not OOXML):** The `.xls` extension is **not** Office Open XML — it is the classic Word 97-2003 / Excel 97-2003 binary format (OLE2). The archive pre-check attempts to open it as a ZIP (OOXML) and, on `BadZipFile`, skips the limit check and lets the document reader attempt sampling. Binary `.xls` files typically yield empty content; only path/filename analysis applies. Encrypted `.xls` (Excel 97-2003) files **are** decrypted via `msoffcrypto` when a password is supplied in `file_passwords` (key `".xls"` or `"default"`); a missing password records `encrypted_no_password` and a wrong password records `wrong_password` in `scan_failures`. A spreadsheet (`.xls`, `.xlsb`, or an `.xlsx`/`.xlsm` that is not a ZIP package) larger on disk than `max_inner_size` (200 MiB by default) is not opened: it records `archive_budget_exceeded`.

**Password-protected archives:** `file_passwords` also applies to ZIP and 7z archives when `scan_compressed` is enabled. ZIP support is limited to **ZipCrypto** (Python `zipfile`); **AES-encrypted ZIP** files are not supported. 7z archives need the optional extra `pip install -e ".[compressed]"`.

**Extension `.doc` (optional `legacy-doc` extra):** Body sampling uses **`mammoth`** when you install **`pip install -e ".[legacy-doc]"`** (or `uv sync --extra legacy-doc`). Mammoth targets **ZIP-based OOXML** (same family as `.docx`); classic **Word 97-2003 binary** `.doc` yields an **empty** content sample and, since it cannot be read, is recorded in `scan_failures`. The same applies to other documents and data formats: unreadable content records `archive_read_error`, and a format with no installed reader records `missing_optional_dependency`. See [TROUBLESHOOTING.md](TROUBLESHOOTING.md) (*Legacy `.doc` files*).

**Encrypted OpenDocument files (`.odt`, `.ods`, `.odp`):** password-protected ODF files using the **ODF 1.4 `encrypted-package`** form (AES-256-GCM + Argon2id, written by LibreOffice 24.8+) **are decrypted in memory** when the correct password is supplied in `file_passwords`. Older ODF encryption variants (ODF 1.2 per-entry AES-256-CBC / Blowfish CFB) remain **unsupported** and record **`decrypt_error`** in `scan_failures`. An encrypted ODF never yields a clean result: missing or wrong password, unsupported algorithm, KDF parameters out of bounds, oversized entry, or corrupt file all produce a scan failure. Decrypted bytes never touch disk. To scan older encrypted ODF files, remove the password before scanning. The targets listed under *Password-protected files* record these failures. The ODF reader has its own 64 MiB ceilings: **`max_inner_size`** and **`max_total_uncompressed`** can lower them, never raise them.

**Jurisdiction hints (`report.jurisdiction_hints`, `--jurisdiction-hint`):** Optional **DPO / counsel**-oriented notes on the **Report info** sheet when **finding metadata** (column/table/file/path names, norm tags — not raw cell dumps) suggests possible relevance to **US-CA (CCPA/CPRA)**, **Colorado**-style privacy expectations, or **Japan (APPI)**. This is **heuristic only** (high false-positive/negative rate) and **not** a legal conclusion; prefer **counsel review** before relying on scope. Enable with **`report.jurisdiction_hints.enabled: true`**, CLI **`--jurisdiction-hint`**, dashboard checkbox, or **`POST /scan`** with **`"jurisdiction_hint": true`**. Sub-keys: **`us_ca`**, **`us_co`**, **`jp`** (booleans), and optional **`min_score_us_ca`**, **`min_score_us_co`**, **`min_score_jp`** (integers, defaults in code). Does **not** change sensitivity levels or findings.

```yaml
report:
  output_dir: .    # directory for Excel/ODS and heatmap PNG
  # formats: [xlsx]          # add ods for LibreOffice Calc / SoftMaker PlanMaker
  # Optional: custom recommendation text per norm/framework (UK GDPR, PIPEDA, or sensitive categories)
  recommendation_overrides:

    - norm_tag_pattern: "UK GDPR"

      base_legal: "UK GDPR Art. 4(1)"
      risk: "Identification of data subject."
      recommendation: "Apply UK GDPR safeguards and DPA registration if required."
      priority: "ALTA"
      relevant_for: "DPO, UK Representative"

    - norm_tag_pattern: "PIPEDA"

      base_legal: "PIPEDA s. 2 (personal information)"
      risk: "Personal information as defined under Canadian law."
      recommendation: "Review PIPEDA consent and limitation purposes."
      priority: "MÉDIA"
      relevant_for: "DPO, Privacy Officer"
    # Sensitive categories (LGPD Art. 5 II, 11; GDPR Art. 9) – see SENSITIVITY_DETECTION.md
    - norm_tag_pattern: "health"

      base_legal: "LGPD Art. 5 II, 11 – dado de saúde; GDPR Art. 9"
      risk: "Health or medical condition data; special treatment and legal basis required."
      recommendation: "Ensure legal basis and consent; restrict access; consider anonymisation."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Health area"

    - norm_tag_pattern: "religious"

      base_legal: "LGPD Art. 5 II, 11 – convicção religiosa; GDPR Art. 9"
      risk: "Sensitive data; discrimination and differential treatment."
      recommendation: "Minimisation; explicit legal basis and consent; restricted access."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, HR"

    - norm_tag_pattern: "political"

      base_legal: "LGPD Art. 5 II, 11 – filiação política; GDPR Art. 9"
      risk: "Political affiliation or opinion; sensitive under both regimes."
      recommendation: "Minimise; explicit consent and purpose limitation; restrict access."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Legal"

    - norm_tag_pattern: "PEP"

      base_legal: "LGPD Art. 5 II; GDPR Art. 9 – PEP lists and enhanced due diligence"
      risk: "Politically exposed person data; enhanced scrutiny and retention limits."
      recommendation: "Apply PEP policies; limit retention; document legal basis."
      priority: "ALTA"
      relevant_for: "DPO, Compliance, AML/KYC"

    - norm_tag_pattern: "race"

      base_legal: "LGPD Art. 5 II, 11 – raça/origem; GDPR Art. 9"
      risk: "Race, skin color or ethnic origin; discrimination risk."
      recommendation: "Minimise; explicit consent; restrict access and purpose."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, HR"

    - norm_tag_pattern: "union"

      base_legal: "LGPD Art. 5 II, 11 – filiação sindical; GDPR Art. 9"
      risk: "Trade union membership; sensitive in both regimes."
      recommendation: "Minimise; legal basis and consent; restricted access."
      priority: "ALTA"
      relevant_for: "DPO, Compliance, HR"

    - norm_tag_pattern: "genetic"

      base_legal: "LGPD Art. 5 II, 11 – dados genéticos; GDPR Art. 9"
      risk: "Genetic data; special category; high re-identification risk."
      recommendation: "Strict minimisation; explicit consent; consider separate storage and access controls."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Health area"

    - norm_tag_pattern: "biometric"

      base_legal: "LGPD Art. 5 II, 11 – biometria; GDPR Art. 9"
      risk: "Biometric data for identification; irreversible if compromised."
      recommendation: "Purpose limitation; secure storage; legal basis and consent."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Security"

    - norm_tag_pattern: "sex life"

      base_legal: "LGPD Art. 5 II, 11 – vida sexual; GDPR Art. 9"
      risk: "Sex life or sexual orientation; highly sensitive."
      recommendation: "Strict minimisation; explicit consent; highest access restrictions."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Legal"

api:
  port: 8088
  workers: 1       # only 1 is supported; a higher value logs a warning and runs with 1
  # Optional: enable pre-LLM text scan endpoint (POST /scan-text). Default off.
  # scan_text: true
  # Optional HTTPS PEM paths (same as --https-cert-file / --https-key-file)
  # https_cert_file: "/etc/data-boar/certs/fullchain.pem"
  # https_key_file: "/etc/data-boar/certs/privkey.pem"
  # Optional leaf cert SHA-256 allow-list (hex; scalar or list). Omit = observe-only.
  # Any listed digest matches (safe during cert rotation). Mismatch → trust degraded.
  # https_cert_fingerprint_sha256:
  #   - "aabbccdd…64 hex chars…"
  # Optional: require API key for all endpoints except GET /health (X-API-Key or Authorization: Bearer)
  # require_api_key: true
  # api_key: "your-secret-key"              # or use api_key_from_env to read from environment
  # api_key_from_env: "AUDIT_API_KEY"
  # auth_failure_throttle:                  # default on: 5 failures / 60s → 429
  #   max_failures: 5
  #   window_seconds: 60
  # trusted_proxy_cidrs:                    # default off; peer must match before
  #   - "10.0.0.0/8"                        # X-Forwarded-For is used as the source
  # webauthn:
  #   additional_origins:                   # extra dashboard origins behind a proxy
  #     - "https://dashboard.example"
  # Optional Host names accepted by TrustedHostMiddleware (no wildcards). Always plus
  # 127.0.0.1, localhost, testserver, and api.host when set. Restart --web after edits.
  # trusted_hosts:
  #   - "dashboard.example.com"
  # Optional POC: dashboard GET /{locale}/assessment (see Web dashboard table). Default off.
  # maturity_self_assessment_poc_enabled: true
  # maturity_assessment_pack_path: /path/to/maturity_pack.yaml
  # Optional: HMAC per stored answer (set env before process start). Not encryption; deters casual DB edits.
  # maturity_integrity_secret_from_env: "DATA_BOAR_MATURITY_INTEGRITY_SECRET"
  # (or rely on default env name DATA_BOAR_MATURITY_INTEGRITY_SECRET without this key)

# Optional: simulate commercial tier in lab (community | pro | enterprise). Omits OPEN dev behaviour for feature gates.
# licensing:
#   mode: enforced                 # see LICENSING_SPEC.md — env / license_path / canonical databoar/license.jwt
#   effective_tier: pro            # lab simulation only; JWT dbtier wins when enforced

# Optional Enterprise: post-scan remediation plugin (in-process, isolation level 1). See PLUGIN_SDK.md.
# Requires effective_tier: enterprise (or OPEN lab). Fail-graceful — never aborts the scan.
# remediation:
#   enabled: false
#   plugin: null           # "module.path:ClassName"
#   verify_after: true
#   config: {}

# Optional: possible minor data detection (LGPD Art. 14, GDPR Art. 8). See MINOR_DETECTION.md.
# detection:
#   minor_age_threshold: 18        # age below this flags DOB/age columns as possible minor (default 18)
#   minor_full_scan: false         # when true (databases only), re-sample columns that look like DOB/age for minors using minor_full_scan_limit
#   minor_full_scan_limit: 100     # max rows for the full-scan pass (databases only; ignored when minor_full_scan is false)
#   minor_cross_reference: true    # when true, report cross-references DOB_POSSIBLE_MINOR with identifier/health in same table/path and adds "Minor confidence"

sqlite_path: audit_results.db
scan:
  max_workers: 1   # 1 = sequential; >1 = parallel targets (I/O-bound)
  # validate_crypto: false   # optional: strong-crypto / controls validation (off by default; CLI --validate-crypto overrides)
```

---

## 5. Downloading reports (summary)

### Downloading reports (web) {#downloading-reports-web}

For **DPO, legal, and other non-technical readers** (see [AUDIENCE_GUIDE.md](AUDIENCE_GUIDE.md)), use the browser — screenshots show the path before any `curl` commands.

1. Open **Reports** from the top menu (`/en/reports` or `/pt-br/reports`).
2. Click **Download** on the session row you need.

![Reports page — click Download on a session row](img/dashboard/en/reports-download.png)

The Excel workbook is saved to your browser downloads folder; the heatmap PNG is generated alongside the workbook when the report is built.

### For automation / scripting

| Goal                                   | How                                                                                                                                                    |
| ---                                    | ---                                                                                                                                                    |
| **Last generated report**              | `GET /report` → save as `.xlsx`. Optional `?format=ods` for OpenDocument (LibreOffice Calc / SoftMaker PlanMaker). |
| **Findings as CSV**                   | `GET /findings/csv` (latest session) or `GET /findings/{session_id}/csv`. Formula-like cells are prefixed with `'` (same sanitizer as Excel / #1723). |
| **Report for a specific past session** | `GET /list` to get `session_id`s, then `GET /reports/<session_id>` → save as `.xlsx` (same `?format=ods`). |
| **One-shot run (CLI)**                 | After `python main.py --config config.yaml`, the report path is printed; file is under `report.output_dir` as `Relatorio_Auditoria_<session_id>.xlsx`. |
| **Regenerate Excel + heatmap (CLI)**   | `python main.py --config config.yaml --regenerate-report <session_id>` — SQLite only; no re-scan. Use when findings are already stored but report files are missing or stale. |
| **Executive Markdown + manifest**      | Written next to the Excel when the workbook is generated: `POC_SUMMARY_<session_prefix>.md` and `scan_manifest_<session_prefix>.yaml` (same directory). If this step fails, the Excel path is still returned — see subsection below. |
| **Executive Markdown only (CLI)**    | `data-boar-report` — reads **local SQLite** from `sqlite_path` in config; no live database connector required. See subsection below.                    |

- Reports are generated on demand for a given session (from SQLite findings). The heatmap PNG is written next to the Excel file when the report is generated.
- No built-in retention policy; reports are files on disk. Clean up or archive them as needed.

### Executive evidence, APG priorities, and `data-boar-report`

When **`generate_report`** runs (CLI one-shot, **`GET /reports/{session_id}`**, **`GET /report`**, or dashboard **Download**), the product can emit:

- **`POC_SUMMARY_<first_16_chars_of_session_id>.md`** — stakeholder-oriented Markdown: status, findings **aggregated by sensitivity** (pattern names and counts only), top **three** APG Phase A mitigation priorities, and a short DBA/SRE posture summary. It does **not** list column names, table names, file paths, or sampled cell content — share safely with audiences that should not see operational detail.
- **`scan_manifest_<prefix>.yaml`** — evidence manifest (sampling caps, timeouts, audit trail bullets, scope snapshot, optional `apg_phase_a` block).

Failing to write these files is **non-fatal**: Excel and heatmap generation still succeed; check logs if the Markdown or YAML is missing.

**Console entry point** (installed with the `data-boar` package from `[project.scripts]`):

```bash
uv run data-boar-report --config config.yaml --session-id <session_id>
```

When **`-o` / `--output` is omitted**, the CLI writes **`executive_report_<safe_prefix>.md`** next to the config file (avoids streaming the full report to stdout in CI logs). Use **`-o`** for an explicit path:

```bash
uv run data-boar-report --config config.yaml --session-id <session_id> -o Executive_summary.md
```

**Useful flags:**

| Flag | Meaning |
| --- | --- |
| `--sqlite <path>` | Override `sqlite_path` from the config (e.g. homelab copy of the audit DB). |
| `--trial-rows-capped` | Adds the same “trial license may cap Excel rows” note as the bundled `POC_SUMMARY` when you regenerate from SQLite. |

**Requirements:** Same **`config.yaml`** you use for scans (so sampling/timeout metadata in the manifest matches policy). **`session_id`** must exist in `scan_sessions` / findings tables.

#### Local processing and privacy (`data-boar-report`)

`data-boar-report` reads **only** the **local SQLite** artefact from your scan (`sqlite_path`, overridable with **`--sqlite`**). It **re-aggregates** session metadata into Markdown/YAML **without opening live connectors**. By design, the default executive Markdown (**`POC_SUMMARY_*.md`**) carries **pattern names, counts, APG Phase A priorities**, and posture narrative — **not** raw sampled values or free-text PII excerpts. Sensitive literals stay in the secured database tier (or in **redacted** exports **you** control).

**Structure (PoC “desk” contract):** the Markdown uses a clear heading ladder (**H1–H4**): session status, sensitivity roll-up, **`## 3. Metodologia e segurança`** (sampling caps, statement timeouts, traceability comment, **SQL Server `WITH (NOLOCK)`** when that engine appears in the session, plus manifest **SRE/DBA** bullets), then **`## 4. Plano de ação (APG)`** with **Top 3** priorities and a **full per-pattern inventory** (finding → risk → technical recommendation).

**Related:** [REPORTS_AND_COMPLIANCE_OUTPUTS.md](REPORTS_AND_COMPLIANCE_OUTPUTS.md) (output map).

## Governance Lens (Pro) {#governance-lens-pro}

**Pro / Enterprise** feature: maps technical findings to **GRC control-gap** narratives (COBIT 2019, ISO/IEC 27001, ISO/IEC 27014, ISO/IEC 38500, ITIL 4) and emits a **Governance View** Excel sheet plus an optional **pandoc-ready Markdown** report.

**Licensing:** Requires a **Pro** license (`governance_lens_pro`). The curated production map **`governance_framework_map_pro.yaml` is not distributed in the Open Core package** — licensees receive it under commercial terms. OSS ships **`config/governance_framework_map_pro.example.yaml`** for lab and tests (`governance.map_file`).

**Disclaimer:** Output assists technical inventory and GRC storytelling; it does **not** constitute a certified audit or legal opinion.

### Minimal config

```yaml
governance:
  enabled: true
  tier: pro
  map_file: config/governance_framework_map_pro.example.yaml   # lab; use licensed map in production
```

Set `licensing.effective_tier: pro` in lab, or your enforced license in production. See [LICENSING_SPEC.md](LICENSING_SPEC.md).

### Generate Markdown (CLI)

```bash
python main.py --config config.yaml --governance-report ./report.md
```

Optional session:

```bash
python main.py --config config.yaml --session <session_id> --governance-report ./report.md
```

Prints the written path on **stdout**. Uses existing SQLite data — **no new scan**. Incompatible with `--web` (exit **2**).

### Export DOCX (pandoc, operator-installed)

```bash
pandoc report.md --defaults config/pandoc_governance.yaml -o report.docx
```

PDF (optional): `pandoc report.md --defaults config/pandoc_governance.yaml -o report.pdf --to=pdf -V pdf-engine=lualatex`

**Step-by-step:** [ops/GOVERNANCE_LENS_QUICKSTART.md](ops/GOVERNANCE_LENS_QUICKSTART.md) ([pt-BR](ops/GOVERNANCE_LENS_QUICKSTART.pt_BR.md)). **Architecture:** [TECH_GUIDE.md](TECH_GUIDE.md#governance-lens-architecture).

## Governance Lens (Enterprise) {#governance-lens-enterprise}

**Enterprise** adds sectoral modules on top of the Pro lens: **BACEN Res. 4893/2021**, **FEBRABAN CPS 004** / Circular 3909, and **PCI-DSS v4.0** (Req. 3.4, 4.2, 10.2). These mappings are **not** in Open Core or Pro.

**Licensing:** Requires `governance.tier: enterprise` and `governance_lens_enterprise`. The curated production file **`governance_framework_map_enterprise.yaml` is not committed** to public Git (gitignored). OSS ships **`config/governance_framework_map_enterprise.example.yaml`** for lab/tests (`governance.enterprise_map_file`).

If `tier` is **pro** and an Enterprise map is referenced, the generator logs **`Enterprise framework requires enterprise license tier`**, omits those controls, and continues (no hard fail).

### Minimal Enterprise config

```yaml
governance:
  enabled: true
  tier: enterprise
  map_file: config/governance_framework_map_pro.example.yaml
  enterprise_map_file: config/governance_framework_map_enterprise.example.yaml   # lab; licensed file in production
```

Set `licensing.effective_tier: enterprise` in lab. Same CLI as Pro (`--governance-report`). The Markdown template adds BACEN / PCI-DSS / FEBRABAN sections only when Enterprise is enabled.

**Examples (heuristic — not a certified assessment):**

- `LGPD_CPF` on a non-prod database target → BACEN 4893 Art. 4º (cybersecurity policy).
- PII on an API target → BACEN 4893 Art. 6º (incident action plan).
- `CREDIT_CARD` / `PCI_CARD` on any target → BACEN 4893 Art. 4º + PCI-DSS Req. 3.4 (render PAN unreadable).

**Disclaimer:** Same as Pro — not a BACEN inspection, FEBRABAN audit, or PCI QSA report.

### 5.1 Operator notifications (optional)

After a scan finishes (CLI one-shot or `POST /scan` / `POST /start` background run), the app can **POST a short pt-BR brief** to **Slack**, **Microsoft Teams**, a **generic JSON webhook** (e.g. automation tools or a **Signal** REST bridge), or **Telegram** (optional fields for legacy/third-party installs only). Default is **off** (`notifications.enabled: false`).

- **Maintainer policy (canonical repo):** The maintainer does **not** use **Telegram** for Data Boar operator notifications; prefer **Slack**, **Teams**, or **generic webhook** for **Signal**. See [OPERATOR_NOTIFICATION_CHANNELS.md](ops/OPERATOR_NOTIFICATION_CHANNELS.md).
- **Config (legacy single path):** `notifications.operator` with `slack_webhook_url`, `teams_webhook_url`, `telegram_bot_token` + `telegram_chat_id`, or `generic_webhook_url` — first configured type wins (Slack → Teams → Telegram → generic).
- **Config (multiple operator channels):** `notifications.operator.channels` as a **list** of objects; each object is **one** channel (e.g. one Slack webhook and one generic webhook). All configured channels receive the same message (scan-complete or manual script).
- **Tenant copy (optional):** `notifications.tenant.by_tenant` maps a **lowercased** tenant name to a webhook block (or string URL for generic POST). `default_slack_webhook_url` / `default_generic_webhook_url` apply when `tenant_name` is set but there is no per-tenant entry. Requires a non-empty `tenant_name` on the session.
- **Dedupe:** `notifications.dedupe_scan_complete_per_session` (default `true`) avoids a second POST for the same `session_id` after **at least one** outbound send succeeded (process-local; use `false` only if you need retries on every completion hook).
- **Audit log (optional):** `notifications.notify_audit_log` (default `true`) appends one row per channel attempt to SQLite table **`notification_send_log`** (session id, trigger, recipient `operator`/`tenant`, channel, success, redacted error text, timestamp). No message body stored. Set to `false` to disable writes.
- **Secrets:** URLs may use `${ENV_VAR}`. Outbound webhook POSTs retry a few times on HTTP 5xx or transient network errors.
- **Manual / CI:** `python scripts/notify_webhook.py "message"` (same config file; requires `notifications.enabled: true` and a channel URL). By default the script opens ``sqlite_path`` and appends audit rows for each channel (same as scan-complete); use ``--no-audit`` when no local DB exists (e.g. some CI jobs).
- **Details:** [TECH_GUIDE.md](TECH_GUIDE.md) (notifications and webhooks) and [ops/OPERATOR_NOTIFICATION_CHANNELS.md](ops/OPERATOR_NOTIFICATION_CHANNELS.md).

### 5.2 Findings push to a SIEM or webhook (Pro+)

After a scan finishes, Data Boar can **POST one structured event** to a SIEM or webhook so a scan becomes a recurring, integrated signal instead of a file someone pulls. The event is **delta-first**: `new_findings_count`, `resolved_count` and `previous_session_id` say what changed since the last comparable scan (same counting as `--diff`). Feature key `findings_siem_push` (**Pro+**; Community, Std and Pro skip the push with a warning; lab `effective_tier` and `Tier.OPEN` behave as elsewhere). Default is **off**.

```yaml
notifications:
  enabled: true                  # master switch (shared with the operator brief)
  findings_push:
    enabled: true
    url: "https://splunk.example.test:8088/services/collector/event"   # or ${API_SIEM_URL}
    adapter: splunk_hec          # webhook (default) | splunk_hec | slack
    format: json                 # json (default) | sarif
    auth_env: API_SIEM_TOKEN     # NAME of an environment variable; the token is never in the file
    findings_scope: new          # new (default; first scan sends all) | all
    # allow_private_networks: true   # explicit opt-in for a private or loopback destination
```

- **Authentication:** only by environment variable. `auth_env` must use one of the credential prefixes (`DATA_BOAR_`, `REST_API_`, `API_`). A literal `token` / `password` / `authorization` key is **refused at load**. Generic webhook default header is `Authorization: Bearer <token>` (`auth_header` / `auth_scheme` adjust it; an empty `auth_scheme` sends the bare token). `splunk_hec` sends `Authorization: Splunk <token>` and wraps the event as `{time, source, sourcetype, index?, event}` (`hec_index`, `hec_source`, `hec_sourcetype`). **Microsoft Sentinel** and **Elastic** use the generic webhook adapter with their own authenticated HTTPS ingestion endpoint.
- **Transport:** `https` is required; plain `http` is accepted only for a loopback host. The destination goes through the same SSRF guard as connectors (private, loopback and link-local addresses need `allow_private_networks: true`), the connection is made to the validated addresses (TLS still verifies the configured host name), **redirects are never followed**, and responses are read with a hard cap.
- **Reliability:** `timeout_seconds` (default 15), up to `max_attempts` (default 3) with backoff on HTTP 5xx, 408, 429, timeouts and connection errors; other 4xx and TLS errors are not retried. A failed push never blocks the scan or the operator brief; each attempt is one row in `notification_send_log` (trigger `findings_push`, recipient `siem`).
- **Size:** `max_findings` (default 5000) and `max_payload_bytes` (default 5 MiB) bound the event. Most sensitive findings are kept; the event says `findings_truncated: true`.
- **Delta fields:** on the first scan (no comparable earlier finished session) `previous_session_id`, `new_findings_count` and `resolved_count` are `null` and `delta_available` is `false`, so a rule such as `new_findings_count > 0` does not fire on the baseline run. `scan_failures` in `summary` tells consumers when a partial scan may overstate `resolved_count`.
- **Envelopes:** `json` is Data Boar's own event (`schema: data-boar.findings-push`). `sarif` is a SARIF 2.1.0 log whose run carries the same delta in `properties`. Both are **metadata only** (location, detector label, sensitivity, norm tag) — never samples.
- **Consumer JSON (`payload_template`, optional):** when set, the POST body is a custom object instead of the default envelope. `session` maps your top-level field names to allowlisted session counters (`new_findings_count`, `resolved_count`, `previous_session_id`, `findings_scope`, summary counts, and similar). `finding` maps per-row field names to allowlisted metadata (`fingerprint`, `source_type`, `target`, `location`, `patterns`, `sensitivity`, `norm_tag`, `is_new`). The array is always under `findings`. Requires `format: json`; omit `payload_template` to keep the default envelope. Example:

```yaml
    payload_template:
      session:
        new_items: new_findings_count
        prior_session: previous_session_id
      finding:
        stable_id: fingerprint
        where: location
        fresh: is_new
```

  Sample POST body (metadata only; one new finding in scope `new`):

```json
{
  "new_items": 1,
  "prior_session": "govsess-old-0001",
  "findings": [
    {
      "stable_id": "a1b2c3d4e5f6789012345678abcdef01",
      "where": "public.users.cpf",
      "fresh": true
    }
  ]
}
```

- **Logs:** logs and the audit table carry only `scheme://host:port` and fixed error classes — never the URL path or query, the token, or raw exception text.
- **One-shot CLI:** the process waits (up to 120 s) for the notification thread before exiting.
- Out of scope here: a Prometheus `/metrics` endpoint, a Signal channel and syslog (RFC 5424) output.

#### 5.2.1 Slack incoming webhook (findings push)

Use `adapter: slack` to POST **Block Kit** JSON to a Slack **incoming webhook**. The full webhook URL lives **only** in an environment variable named by `webhook_env` (prefix rules match other credential env vars). Do **not** set `url`, `auth_env`, `format`, or `payload_template` for this adapter.

When a scan finishes (same hook as other findings push), the app sends:

1. One message — scan complete with session id, finding counts, delta (`new` / `resolved`), and how many rows were in scope for the push.
2. One message per **new** finding in the current scope whose sensitivity is **HIGH** — location, patterns, sensitivity, and norm tag only (no matched text).

```yaml
notifications:
  enabled: true
  findings_push:
    enabled: true
    adapter: slack
    webhook_env: API_SLACK_FINDINGS_WEBHOOK_URL
    findings_scope: new
    # allow_private_networks: true   # only for lab loopback mocks
```

Export `API_SLACK_FINDINGS_WEBHOOK_URL` on the operator host to the HTTPS URL Slack issued. Transport uses the same pinned SSRF guard, retry policy, Pro+ tier gate (`findings_siem_push`), and log redaction as §5.2. Default remains **off** until both `enabled` flags are true.

#### 5.2.2 ITSM incident sync (Jira / ServiceNow, Pro+)

`notifications.itsm` creates or updates **incidents from finding metadata only** (no samples). Data Boar is not a workflow tool: one ticket per stable finding fingerprint; repeats add a **comment** (or **skip**) instead of opening duplicates. Feature gate: `findings_siem_push` (Pro+), same as §5.2. Default **off** until `notifications.enabled` and `notifications.itsm.enabled` are both true.

```yaml
notifications:
  enabled: true
  itsm:
    enabled: true
    provider: jira              # jira | servicenow
    base_url: "https://jira.example.test"   # or http://127.0.0.1 for lab mocks
    auth_env: API_JIRA_TOKEN
    user_env: API_JIRA_USER       # Basic auth (typical for Jira Cloud)
    project_key: SEC
    issue_type: Task
    findings_scope: new           # new | all
    on_duplicate: comment         # comment | skip
    # allow_private_networks: true   # lab loopback only
```

ServiceNow example: `provider: servicenow`, `base_url` to the instance, `auth_env` / `user_env` for Basic auth, POST `/api/now/table/incident` and PATCH work notes on duplicates. Transport: HTTPS required (plain `http` only on loopback), SSRF guard + pinned IP, no redirects, bounded retries. Dedupe links live in a sidecar SQLite file next to `sqlite_path` unless `dedupe_db_path` is set. A create with no clear answer is not sent again: the ticket is looked up by fingerprint first. If the search fails, no ticket is opened for that finding, and five failures in a row stop the sync. Findings above `max_findings` are left out, and the sync is marked `partial`. **Wiring:** after each finished scan, `notify_scan_complete_sync` runs ITSM sync via `utils/notify._maybe_sync_itsm` (same post-scan path as `findings_push`; fail-soft; off by default).

### 5.3 RoPA evidence export (Pro+)

`--export-ropa SESSION_ID` writes a **Record of Processing Activities evidence workbook** and JSON (GDPR Art. 30 / LGPD Art. 37 inputs; feature key `ropa_export`, **Pro+**). It is a technical inventory a DPO can complete — **evidence, not a legal conclusion** — and carries metadata only (no samples).

- **From the scan:** per source, the personal-data categories detected, where they were seen (bounded list of locations), highest sensitivity, finding counts and norm tags; plus scan failures as a coverage-gap signal.
- **Not known to the scan:** controller and DPO (Art. 30(1)(a)), purposes (b), data-subject categories (c), recipients (d), third-country transfers (e), retention (f), security measures (g), and the legal basis. Declare them in the optional `ropa:` block; anything missing is written as **`A COMPLETAR`**.

```yaml
ropa:
  controller: {name: "Example Controller Ltda", contact: "privacy@example.test",
               dpo_name: "Example DPO", dpo_contact: "dpo@example.test"}
  defaults:                      # applied to every source unless an activity overrides it
    retention: "5 years after contract end"
    security_measures: ["Encryption at rest", "Role-based access"]
  activities:                    # matched to scan targets by `target` (the target name)
    - target: crm-db
      name: "Customer relationship management"
      purposes: ["Contract performance"]
      legal_basis: ["Contract (GDPR Art. 6(1)(b))"]
      data_subject_categories: ["customers"]
      recipients: ["Payment processor"]
      transfers: ["None"]
```

Unknown keys under `ropa:` are rejected at load (`--validate-config` reports them). Workbook sheets: `RoPA`, `Controller`, `Locations`, `Notes`; cells are sanitized against spreadsheet formula injection.

---

### Haiku (R1/beta6, x86_64)

> ⚠️ **Beta release — Haiku OS is not production-ready.** Data Boar works on Haiku R1/beta6, but the OS itself is a beta release. Use only in testing, evaluation, or development environments.

Data Boar is compatible with **Haiku OS** (R1/beta6 x86_64) via a dedicated wheelhouse. Haiku publishes Python 3.14 wheels and provides pre-built packages for core dependencies.

**Important:** The validation "install without compiling" was performed in the same VM where wheels were compiled. It proves pip resolution works, but does **not** test a clean Haiku installation. Another agent should validate in a fresh Haiku VM in a separate session.

#### System requirements (HaikuPorts)

Install these packages on Haiku:

```bash
pkgman install python3_14 python3_14_dev cmake ninja meson \
  rust_bin libffi_devel openssl3_devel libsqlite3_dev \
  openblas lapack gfortran omp \
  hpkg_numpy
```

| Package | Required wheels | Source |
| --- | --- | --- |
| `python3.14` | `data-boar`, all Python packages | HaikuPorts |
| `python3_14_dev` | `pydantic-core`, native extensions | HaikuPorts |
| `cmake`, `ninja`, `meson` | `pandas`, `matplotlib`, `scipy`, `scikit-learn` build tools | HaikuPorts |
| `rust_bin` | `cryptography`, `ruff` | HaikuPorts |
| `libffi_devel`, `openssl3_devel`, `libsqlite3_dev` | `cffi`, `cryptography`, SQLite support | HaikuPorts |
| `openblas`, `lapack`, `gfortran` | `scipy` (BLAS/LAPACK) | HaikuPorts |
| `omp` | `scikit-learn` (OpenMP), `pythran` for `scipy` | HaikuPorts |
| `hpkg_numpy` | `numpy` (2.5.3, with Haiku `ctype.h` fix) | HaikuPorts |

- **`python3.14`**: Python interpreter.
- **`pkgman`**: Haiku package manager.
- **`cmake` / `ninja` / `meson`**: Build tools for native compilation.
- **`rust_bin`**: Rust compiler for native extensions.
- **`numpy` (from hpkg)**: HaikuPorts `numpy` (2.5.3) works around Haiku's `ctype.h` macros (`isalpha`, `isalnum`, etc.) that would break PyPI's numpy 2.5.4.

#### Virtual environment with system site packages

Create a virtual environment that includes Haiku's system packages:

```bash
python3 -m venv --system-site-packages venv
source venv/bin/activate
```

**Important:** Add `venv/bin` to `PATH` so Meson can find `cython`:

```bash
export PATH="$(pwd)/venv/bin:$PATH"
```

#### Installing via wheelhouse

Download wheels from the Haiku wheelhouse and install:

```bash
# Create wheelhouse directory
mkdir -p ~/haiku-wheelhouse
cd ~/haiku-wheelhouse

# Download wheels (the actual wheelhouse will be published at the operator URL)
# For now, use --find-links pointing to the Haiku wheelhouse location
pip install --no-index --find-links ~/haiku-wheelhouse data-boar

# Install dependencies including pandas with --no-build-isolation
# (cython must be available in PATH)
pip install --no-index --find-links ~/haiku-wheelhouse pandas --no-build-isolation
```

**Packages available in the Haiku wheelhouse (EN):**
- Python packages: `data-boar`, `numpy`, `pandas`, `scikit-learn`, `scipy`, `matplotlib`, `pillow`, `cffi`, `cryptography`, `contourpy`, `greenlet`, `kiwisolver`, `lxml`, `markupsafe`, `pyyaml`, `regex`, `rpds-py`, `hypothesis`, `maturin`, `pydantic-core`, `odfpy`, `rapidfuzz`, `red_black_tree_mod`
- Build tools: `cython` (needed for pandas compilation)

#### Installing via PyPI index alternative

An alternative is to use the PyPI-style index with `--extra-index-url`:

```bash
pip install data-boar --extra-index-url https://databoar.com.br/simple/
```

**Note:** `data-boar` itself comes from PyPI. The index lists Haiku wheels (`cp314`) for `scipy` and `scikit-learn`. This path was **not tested** end to end; the `--find-links` install above is the one with a recorded result.

#### Running the demo

After installation, verify with the zero-config demo:

```bash
python main.py --demo
```

This starts an interactive scan with sample data and opens the dashboard on `http://127.0.0.1:8088/`.

#### Platform tag

The wheelhouse uses the platform tag: `cp314-cp314-haiku_r1~beta6_x86_64`

#### Status

**All 23 wheels are available** (71 MB, SHA256 verified). The wheelhouse includes:

- Core packages: `data-boar`, `numpy`, `pandas`, `scipy`, `scikit-learn`, `matplotlib`, `pillow`, `cffi`, `cryptography`, `contourpy`, `greenlet`, `kiwisolver`, `lxml`, `markupsafe`, `pyyaml`, `regex`, `rpds-py`, `hypothesis`, `maturin`, `pydantic-core`, `odfpy`, `rapidfuzz`, `red_black_tree_mod`
- Build tools: `cython` (needed for pandas compilation)

Installation works end-to-end: `pip install --only-binary=:all: --find-links <wheelhouse> data-boar` succeeds in ~69s on a clean venv.

#### Validation note

The "no compilation required" validation was performed in the same VM that compiled the wheels. A clean Haiku installation should be tested separately.

#### Environment variables (Haiku-specific requirements)

**IMPORTANT:** These environment variables must be set in non-login shell sessions:

- **`LIBRARY_PATH`**: Set to include Haiku's system library paths when compiling native extensions:

  ```bash
  export LIBRARY_PATH="/boot/system/lib:$LIBRARY_PATH"
  ```

- **`PYTHONPATH`**: When building pandas from source with `--no-build-isolation`, ensure the venv's site-packages is available:

  ```bash
  export PYTHONPATH="$(pwd)/venv/lib/python3.14/site-packages:$PYTHONPATH"
  ```

**Note:** These are required for build-time compilation of native extensions on Haiku, particularly when building `pandas` from source.

#### Build environment traps (non-login shell sessions)

In non-login shell sessions (SSH, tmux), these environment variables may be missing and cause build failures:

- **`LIBRARY_PATH`**: The Haiku runtime may not set this in non-login shells, causing `KeyError: 'LIBRARY_PATH'` when extensions try to locate libraries. Export explicitly:

  ```bash
  export LIBRARY_PATH="/boot/system/lib:$LIBRARY_PATH"
  ```

- **`PYTHONPATH`**: When `meson` resolves Python via `/bin/python3.14`, it may not see the venv's `Cython`. Build with `PYTHONPATH` set:

  ```bash
  export PYTHONPATH="$(pwd)/venv/lib/python3.14/site-packages:$PYTHONPATH"
  ```

**Workaround order:** Set `LIBRARY_PATH` first, then `PYTHONPATH` when needed for builds.

---

## 6. Infrastructure as Code — OpenTofu / Terraform

For corporate and enterprise environments that manage infrastructure via OpenTofu or Terraform,
Data Boar ships a minimal HCL module under `deploy/opentofu/`.

**The recommended workflow for IaC-first teams:**

```bash
# Step 1 — Provision infrastructure (Docker container, ports, volumes)
cd deploy/opentofu
tofu init
tofu apply                       # or: terraform apply

# Step 2 — Configure and deploy the application
cd ../..
ansible-playbook -i deploy/opentofu/generated_inventory.ini deploy/ansible/site.yml
```

**With a POC database (PostgreSQL) for testing:**

```bash
tofu apply -var="db_enabled=true" -var="db_password=poc-test-123"
uv run python scripts/populate_poc_database.py --db-type postgres --host localhost --write-config
```

Key variables: `data_boar_image`, `data_boar_config_path`,
`data_boar_output_dir`, `db_enabled`, `db_password`.

Full module docs: `deploy/opentofu/README.md` — design rationale: `docs/adr/ADR-0016-opentofu-corporate-iac-path-alongside-ansible.md`.

> OpenTofu >= 1.6 and Terraform >= 1.5 are both compatible with this module (HCL-identical).
> For remote Docker hosts, set `DOCKER_HOST` or configure an SSH tunnel before `tofu apply`.

---

## 7. Quick reference

- **CLI one-shot:** `python main.py --config config.yaml`
- **CLI start API:** `python main.py --config config.yaml --web --port 8088`
- **Config for API:** Set `CONFIG_PATH` or place `config.yaml` in working directory.
- **Start scan:** `POST /scan` or `POST /start`
- **Status:** `GET /status`
- **List sessions:** `GET /list` (JSON). For the HTML session list, open `/{locale}/reports` (e.g. `/en/reports`); bare `/reports` redirects there (no JSON list at `GET /reports`).
- **Download last report:** `GET /report`
- **Download report by session:** `GET /reports/{session_id}`
- **Executive Markdown (local SQLite):** `uv run data-boar-report --config config.yaml --session-id <session_id>` (see section 5)
- **Interactive API docs:** `http://<host>:<port>/docs`

**Related documentation:** Full documentation index (all topics, both languages): [README](README.md) · [README.pt_BR.md](README.pt_BR.md). Technical guide: [TECH_GUIDE.md](TECH_GUIDE.md) · [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md). [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) (ML/DL training terms; [pt-BR](SENSITIVITY_DETECTION.pt_BR.md)). For `recommendation_overrides` covering sensitive categories (health, religion, political, PEP, race, union, genetic, biometric, sex life), see the example above (Global options) and [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md). To add a new data-source connector (database, API, share), see [ADDING_CONNECTORS.md](ADDING_CONNECTORS.md) ([pt-BR](ADDING_CONNECTORS.pt_BR.md)). Deploy: [deploy/DEPLOY.md](deploy/DEPLOY.md) · [deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md). Further: [TESTING](TESTING.md) ([pt-BR](TESTING.pt_BR.md)), [TOPOLOGY](TOPOLOGY.md) ([pt-BR](TOPOLOGY.pt_BR.md)), [COMMIT_AND_PR](ops/COMMIT_AND_PR.md) ([pt-BR](ops/COMMIT_AND_PR.pt_BR.md)), [compliance-frameworks](COMPLIANCE_FRAMEWORKS.md) ([pt-BR](COMPLIANCE_FRAMEWORKS.pt_BR.md)).
