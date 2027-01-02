# Technical guide (Data Boar)

**Português (Brasil):** [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md)

This guide covers installation, configuration, CLI and API reference, supported connectors, and deployment. For a high-level introduction and why Data Boar exists, see the [root README](../README.md).

## Starter configuration files (copy-paste)

Do **not** start from scattered snippets: use one tracked sample and edit paths/secrets locally.

| File | Role |
| ---- | ---- |
| **[`deploy/samples/config.starter-lgpd-eval.yaml`](../deploy/samples/config.starter-lgpd-eval.yaml)** | Full **LGPD-style evaluation** starter (two FS targets + one DB, rate limit, ML/DL terms, commented optionals). |
| **[`deploy/config.example.yaml`](../deploy/config.example.yaml)** | Minimal Docker template (`targets: []`). |
| **[`docs/samples/README.md`](samples/README.md)** ([pt-BR](samples/README.pt_BR.md)) | Short index from **`docs/`** into the same paths. |
| **[`config/README.md`](../config/README.md)** | Explains **legacy JSON** only; YAML is preferred for new configs. |

**Scope import (CSV → YAML fragment):** [USAGE.md](USAGE.md#scope-import-from-csv-config-fragment) and [ops/SCOPE_IMPORT_QUICKSTART.md](ops/SCOPE_IMPORT_QUICKSTART.md) ([pt-BR](ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md)).

## Features

- **Multi-target scanning**: Configure multiple databases, filesystems, APIs, remote shares, **Power BI**, and **Power Apps (Dataverse)** in a single YAML/JSON config. **Scope import (CSV):** `scripts/scope_import_csv.py` emits a YAML fragment of `targets` from a canonical CSV for operator review and merge—see [USAGE.md](USAGE.md#scope-import-from-csv-config-fragment).
- **SQL databases**: PostgreSQL, MySQL, MariaDB, SQLite, Microsoft SQL Server, Oracle (via SQLAlchemy drivers).
- **Power BI (optional)**: Discover workspaces, datasets, and tables via Power BI REST API; sample with DAX. Azure AD OAuth2 (client credentials). Findings in **Database findings** sheet; inventory metadata in **Data source inventory**.
- **Power Apps / Dataverse (optional)**: Discover entities and attributes via Dataverse Web API; sample rows. Azure AD OAuth2 (client credentials). Findings in **Database findings** sheet; inventory metadata in **Data source inventory**.
- **Object storage (Enterprise, optional)**: `type: object_storage` with drivers `s3`, `s3_compatible` or `azure_blob`; in-tree SigV4 (no `boto3` extra). See [Object storage](#object-storage-s3-class) and [USAGE.md](USAGE.md).
- **Remote shares (optional)**: SharePoint on-prem, WebDAV, SMB/CIFS, NFS — by FQDN or IP with credentials in config; install `.[shares]`.
- **Microsoft Graph, delegated mode (`sharepoint_online`, Enterprise)**: one folder of the signed-in user's OneDrive, device code sign-in from a terminal; CI uses a simulated Graph; personal OneDrive proof through the connector is recorded in [m365_graph_onedrive_delegated_2260_2026-11-18.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2260)).
- **NoSQL (optional)**: MongoDB, Redis — install optional deps: `uv pip install -e ".[nosql]"`.
- **Filesystem**: Recursive scan of local (or mounted) directories; permission check before reading. Supports many extensions: text (`.txt`, `.csv`, `.json`, `.xml`, `.html`, `.md`, `.yml`, `.log`, `.ini`, `.sql`, `.rtf`, subtitle sidecars **`.srt` / `.vtt` / `.ass` / `.ssa`**, etc.), documents (`.pdf`, `.doc`, `.docx`, `.odt`, `.ods`, `.odp`, `.xls`, `.xlsx`, `.xlsm`, `.ppt`, `.pptx`, **`.epub`**), email (`.eml`, `.msg`), and data (`.sqlite`, `.db`, **`.parquet`**, **`.feather`**, **`.orc`**, **`.avro`**, **`.dbf`** when optional **`.[dataformats]`** deps are installed). **Optional rich media:** `file_scan.scan_rich_media_metadata` and `scan_image_ocr` (default off) add EXIF/audio-tag/video-tag text and optional Tesseract OCR; install `.[richmedia]`, and for OCR/video tags ensure **tesseract** / **ffprobe** on `PATH`. When **`licensing.mode: enforced`**, those flags and **`.[dataformats]`** extractors (parquet/avro/dbf, not EPUB) require **Pro or higher**. **Optional stego hints:** `file_scan.scan_for_stego` (or CLI `--scan-stego` / dashboard / `POST /scan`) appends a short entropy heuristic on image/audio/video — not a stego extractor. **SQLite files** (`.sqlite`, `.sqlite3`, `.db`) found on disk are opened and scanned as databases (discover tables/columns, sample and detect); set `file_scan.scan_sqlite_as_db: false` to skip. Set `file_scan.extensions` to a list of suffixes, or `"*"` / `"all"` for all supported types.
- **Sensitivity detection**: Regex (configurable) + **ML** (TF-IDF + RandomForest) + optional **DL** (sentence embeddings + classifier) on column names and sampled content; no raw data is stored. You can set **ML and DL training terms** in the config (inline or via `ml_patterns_file` / `dl_patterns_file`). See [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) (English) or [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md) (Português – Brasil) for examples. Built-in **`CREDIT_CARD`** is **IIN-anchored** (16-digit 4-4-4-4, Amex 15, Diners 14) plus **Luhn on the match span** (TAB/NBSP separators allowed). SQL/FS distinct samples join with **U+241F**, not spaces. **Lyrics and music tablature** are detected via heuristics so that date-like or digit sequences in song lyrics and guitar tabs are downgraded to MEDIUM/LOW to reduce false positives; strong PII (CPF, email, etc.) still reports HIGH.
- **Multi-language, multi-encoding, and multi-regional**: Config and pattern files support **UTF-8** (recommended), UTF-8 BOM, and legacy encodings (cp1252, Latin-1); the main config is read with **auto-detection**. Compliance samples and reports support **Unicode** and terms in the language of your region (e.g. EN+FR for Canada, PT-BR+EN for Brazil). **Sample configs for UK GDPR, EU GDPR, Benelux, PIPEDA, POPIA, APPI, PCI-DSS, and other regions** are in [compliance-samples/](compliance-samples/); see [COMPLIANCE_FRAMEWORKS.md – Compliance samples](COMPLIANCE_FRAMEWORKS.md#compliance-samples) ([pt-BR](COMPLIANCE_FRAMEWORKS.pt_BR.md#amostras-de-conformidade)) for the list and how to use. Set **`pattern_files_encoding`** when using non-UTF-8 pattern files. See [USAGE – File encoding](USAGE.md#file-encoding-config-and-pattern-files) and [COMPLIANCE_FRAMEWORKS – Multi-language and regional operation](COMPLIANCE_FRAMEWORKS.md#multi-language-multi-encoding-and-multi-regional-operation).
- **Single SQLite**: All findings and failures per session (UUID + timestamp); metadata per scan includes optional **tenant_name** (customer/tenant) and **technician_name** (operator responsible). Separate tables for database findings, filesystem findings, and scan failures.
- **Reporting**: Excel with sheets **"Report info"** (Session ID, Started at, Tenant/Customer, Technician/Operator, Application, Version, Author, License, Copyright), "Database findings", "Filesystem findings" (omitted when empty), **"Application findings"** (API/CRM/SaaS; omitted when empty), **"Data source inventory"** (best-effort source metadata by target), optional **"Suggested review (LOW)"** (ID-like columns persisted when `detection.persist_low_id_like_for_review` is true — false-negative reduction; see [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md)), "Scan failures", "Recommendations", "Praise / existing controls" (indications of encryption/hashing/tokenization), **"Trends - Session comparison"** (this run vs up to 3 previous runs; aggregate notes), **"Heatmap data"** (table plus embedded heatmap image, fit-to-one-page when printed), and a standalone sensitivity/risk heatmap PNG. Report info and heatmap include optional Data Boar mascot branding; dashboard/reports pages show application and author attribution.
- **CLI and REST API**: Run one-shot audit from command line or start API (default port 8088) for `/scan`, `/start`, `/scan_database`, `/status`, `/report`, `/heatmap`, `/list`, `/reports/{session_id}`, `/logs`, and `PATCH /sessions/{session_id}` for tenant/technician metadata. **Optional WebAuthn JSON:** when `api.webauthn.enabled` is true and `DATA_BOAR_WEBAUTHN_TOKEN_SECRET` (or the env name in config) is set, JSON endpoints under `/auth/webauthn/` implement a **vendor-neutral** Relying Party (`webauthn` on PyPI) for passkey registration/authentication — see [ADR 0033](adr/ADR-0033-webauthn-open-relying-party-json-endpoints.md). **HTML session gate (Phase 1b):** when WebAuthn is on and at least one passkey exists, locale-prefixed dashboard routes require the signed session cookie (except `help`, `about`, `login` GET). **Optional RBAC (Phase 2, GitHub #86):** `api.rbac.enabled` with Pro+ `dashboard_rbac` enforces roles on API and HTML routes; set `webauthn_credentials.roles_json` (JSON array) or `api.rbac.default_roles` / `api.rbac.api_key_roles` — see [USAGE.md](USAGE.md) and the internal plan **`PLAN_DASHBOARD_REPORTS_ACCESS_CONTROL.md`** (see `docs/README.md` *Internal and reference*). **HTML** pages use a **locale path prefix** (e.g. `/en/`, `/pt-br/`); JSON endpoints stay unprefixed — see [USAGE.md](USAGE.md). Both modes allow tagging scans with optional **tenant/customer** and **technician/operator** information. **Optional API key** and **rate limiting** (see [USAGE.md](USAGE.md)) protect the API when exposed. The web dashboard includes **Help**, **About** (author and license), and security headers (see [SECURITY.md](../SECURITY.md)). The application works behind NAT, load balancers, and reverse proxies (nginx, Traefik, Caddy); set `X-Forwarded-Proto: https` when TLS is terminated at the proxy.

<a id="detection-stack-vs-generative-llms"></a>

## Detection stack vs generative LLMs (product posture)

**“AI” is not one thing.** Generative **large language models** (LLMs) excel at open-ended completion from a prompt; vendors often market that as “understanding your data,” but outputs can be **non-deterministic** and may **hallucinate** plausible false claims. Data Boar deliberately keeps the **shipped engine** on a **deterministic + supervised** path: **regex** and named patterns, optional structural checks, and **ML/DL** that only **scores evidence already present** in sampled columns or files (with a **fixed `random_state`** for reproducible confidence—see [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md)).

That posture supports **auditability**: the same config and inputs yield the same **finding taxonomy** and report shapes DPOs can diff across runs. Value-add inventory features stay in the same contract—**quasi-identifier** aggregation and cross-column **re-identification** risk flags, **minor** detection (see [MINOR_DETECTION.md](MINOR_DETECTION.md)), and **jurisdiction hints / tension** plus **anchor jurisdiction** workshop framing (see [JURISDICTION_COLLISION_HANDLING.md](JURISDICTION_COLLISION_HANDLING.md)) are **heuristic metadata**, not generative answers. LLMs may still appear **around** the project (IDE assistants, draft review, test ideas); treat them as **cockpit tooling** with human verification—see [docs/ops/LLM_AGENT_EDITING_CAUTION.md](ops/LLM_AGENT_EDITING_CAUTION.md) and the **Google Gemini** / **Corporate-Entity-C** glossary rows in [GLOSSARY.md](GLOSSARY.md). Compliance framing: [COMPLIANCE_FRAMEWORKS.md](COMPLIANCE_FRAMEWORKS.md#deterministic-detection-vs-generative-llm-hype).

**Historical context (no hype):** From **1950s** symbolic optimism through **AI winters**, **1980s** **expert systems** and **Lisp machines**, the **1990s–2000s** statistical ML wave, **2010s** **deep learning** on **GPUs**, to today’s **large** **transformer** **LLMs**, each wave had **different strengths and failure modes**. A short, vendor-neutral timeline and a “where it fits / limits” table live in [AI_EVOLUTION_PRIMER.md](primers/AI_EVOLUTION_PRIMER.md) ([pt-BR](primers/AI_EVOLUTION_PRIMER.pt_BR.md)); it explains why **voice-assistant** stacks (speech + intent + smaller LMs + rules) are **not** the same product category as **frontier-scale chat** models, and how that history aligns with Data Boar’s **evidence-first** mission.

## Requirements and environment preparation

- **Operating system**: Ubuntu 24.04 LTS / Debian 13 (recommended) or a recent Linux/macOS/Windows.
- **Python**: **≥3.12** supported; **3.13 recommended** locally (blocking in CI). The published Docker image runs free-threaded CPython 3.14 (`python3.14t`).
- **Package manager**: [uv](https://github.com/astral-sh/uv) (recommended) or `pip`.

### Python minor versions (local development vs Docker image)

- **Declared:** `pyproject.toml` requires **Python ≥3.12**. **CI** runs **pytest** on **3.12 and 3.13** (blocking) and on **3.14t** (signal only, does not block) (see `.github/workflows/ci.yml`).
- **Recommended locally:** Use **3.13** when your OS packages it (it is not the interpreter of the Docker Hub image, which is 3.14t); **3.12** remains fully supported.
- **Static analysis:** `sonar.python.version` in `sonar-project.properties` is **3.12** (single value for Sonar’s Python analyzer — not a cap on runtime).
- **Dockerfile** builds on **`python:3.14-slim`** and ships a distroless image with free-threaded **CPython 3.14** (`cp314t`), with the GIL on unless the license is Enterprise; bump discipline and matrix notes: `docs/plans/PYTHON_UPGRADE_PLAYBOOK.md` (also `PYTHON_UPGRADE_PLAYBOOK.pt_BR.md`).

### Install Python and system libraries (Linux example)

On Debian/Ubuntu:

```bash
sudo apt update
sudo apt install -y python3.13 python3.13-venv python3.13-dev build-essential \
  libpq-dev libssl-dev libffi-dev unixodbc-dev default-libmysqlclient-dev
```

- On older distros without **`python3.13`**, substitute **`python3.12`** / **`python3.12-venv`** / **`python3.12-dev`** (still in CI).
- Matching `python3.*[-dev]` and `build-essential` are required to build some drivers (e.g. database clients).
- `libpq-dev`, `unixodbc-dev` and SSL/FFI headers help when using PostgreSQL, SQL Server, Oracle, or other SQLAlchemy drivers.
- `default-libmysqlclient-dev` provides headers/libs for **mysqlclient** (MySQL/MariaDB); omit it if you use **pymysql** only and wheels cover your platform.

**ThinkPad LAB-NODE-01 + LMDE 7 (Debian 13 base):** full operator checklist (updates, `ufw`, `fwupd`, optional Podman/Docker) — **[LMDE7_LAB-NODE-01_DEVELOPER_SETUP.pt_BR.md](ops/LMDE7_T14_DEVELOPER_SETUP.pt_BR.md)** ([short EN summary](ops/LMDE7_T14_DEVELOPER_SETUP.md)).

**Other Linux distributions:** For **RHEL/Fedora/AlmaLinux** (`dnf`), **Arch/Manjaro** (`pacman`), **Gentoo** (`emerge`), **Void** (`xbps`), **Alpine** (`apk`), and other package managers, see **[OS_COMPATIBILITY_TESTING_MATRIX.md](ops/OS_COMPATIBILITY_TESTING_MATRIX.md)** for distro-specific package names and installation notes. **illumos** (OpenIndiana, etc.) / legacy **OpenSolaris** lineage is **exploratory** only — same matrix **Tier 4**; not a supported Linux target.

On Windows:

- Install **Python 3.13** (recommended) or any **3.12+** build from `python.org` and ensure "Add Python to PATH" is checked.
- **WSL2:** Many developers run **`uv sync`** / **`pytest`** inside a **Linux** distro (Debian, Ubuntu, …) for parity with server docs; clone the repo on the **Linux filesystem** inside WSL, not only under `/mnt/c/...`. Optional **extra distros** for compatibility matrix: [WINDOWS_WSL_MULTI_DISTRO_LAB.md](ops/WINDOWS_WSL_MULTI_DISTRO_LAB.md).
- Install database client tools as needed (e.g. Oracle Instant Client, SQL Server ODBC driver) following their vendor docs.

### Install uv

`uv` is a fast Python package/dependency manager:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh          # Linux/macOS
py -m pip install uv                                    # Windows (fallback if installer not used)
```

After installation, ensure `uv` is on your `PATH`:

```bash
uv --version
```

You can always fall back to plain `pip` + virtualenv if you prefer.

## Install the application

```bash
# With uv (recommended) – creates a virtualenv and installs deps
uv sync

# Or with pip (inside an activated virtualenv)
pip install -e .
```

From PyPI, without a clone: `pipx install data-boar` (or `pip install data-boar` inside a virtualenv).

<!-- extras-quick:begin -->

**Scanning a database, a share or a special format? Add its extra** ([full catalog](PACKAGING_EXTRAS.md)):

| You scan | Extra |
|---|---|
| PostgreSQL | `postgres` |
| MySQL | `mysql` |
| SQL Server | `mssql` |
| Network shares (SMB/CIFS, WebDAV) | `shares` |
| `.7z` archives | `compressed` |
| Text in images (OCR; also install the `tesseract` program) | `richmedia` |

`pipx install "data-boar[postgres,shares]"` · already installed: `pipx inject data-boar "data-boar[postgres]"`

<!-- extras-quick:end -->

### Bash tab completion (optional)

After `uv sync`, you can enable tab completion for the eight published console scripts (`data-boar`, `data-boar-report`, and the format shortcuts). Source the tracked script from your clone (adjust the path):

```bash
source /path/to/data-boar/scripts/bash-completion/data-boar.bash
```

Inventory and drift checks live in `cli/bash_completion_inventory.py` and `tests/test_bash_completion_inventory.py` (#1952; complements CLI↔docs anti-drift in #1448). This does not replace `docs/data_boar.1` / `docs/data_boar.5` or the `uv sync` install path above.

### `[noavx]` / x86-64-v1 (pip / pipx)

**`[noavx]` is not a PyPI extra.** On hosts without SSE4.2, POPCNT, or AVX, PyPI numpy **SIGILL**s. Restore **working ML** with the verified wheelhouse ([#929](https://github.com/DataBoar/data-boar/issues/929)): tag `wheelhouse-x86-64-v1-2026-07-29`, two-step `gh release download` then `pip install --no-index --find-links` (or `pipx runpip`). Full recipe: [TROUBLESHOOTING.md](TROUBLESHOOTING.md) *x86-64-v1 / wheelhouse install*. Pre-flight skips the crash; it does **not** replace that install.

### Haiku (R1/beta6, x86_64)

> ⚠️ **Beta release — Haiku OS is not production-ready.** Data Boar works on Haiku R1/beta6, but the OS itself is a beta release. Use only in testing, evaluation, or development environments.

Data Boar is compatible with **Haiku OS** (R1/beta6 x86_64) via a dedicated wheelhouse. Haiku publishes Python 3.14 wheels and provides pre-built packages for core dependencies.

**Important:** The validation "install without compiling" was performed in the same VM where wheels were compiled. It proves pip resolution works, but does **not** test a clean Haiku installation. Another agent should validate in a fresh Haiku VM in a separate session.

#### System requirements (HaikuPorts)

Install these packages on Haiku:

| Package | Required wheels | Source |
| --- | --- | --- |
| `python3.14` | `data-boar`, all Python packages | HaikuPorts |
| `python3_14_dev` | `pydantic-core`, native extensions | HaikuPorts |
| `cmake`, `ninja`, `meson` | `pandas`, `matplotlib`, `scipy`, `scikit-learn` build tools | HaikuPorts |
| `rust_bin` | `cryptography`, `ruff` | HaikuPorts |
| `libffi_devel`, `openssl3_devel`, `libsqlite3_dev` | `cffi`, `cryptography`, SQLite support | HaikuPorts |
| `openblas`, `lapack`, `gfortran` | `scipy` (BLAS/LAPACK) | HaikuPorts |
| `omp` | `scikit-learn` (OpenMP), `pythran` for `scipy` | HaikuPorts |
| `hpkg_numpy` | `numpy` 2.5.3 (with Haiku `ctype.h` fix) | HaikuPorts |

```bash
pkgman install python3_14 python3_14_dev cmake ninja meson \
  rust_bin libffi_devel openssl3_devel libsqlite3_dev \
  openblas lapack gfortran omp \
  hpkg_numpy
```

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

# Download wheels (the actual wheelhouse will be published at the operator URL)
pip install --no-index --find-links ~/haiku-wheelhouse data-boar

# Install dependencies including pandas with --no-build-isolation
pip install --no-index --find-links ~/haiku-wheelhouse pandas --no-build-isolation
```

**Packages available in the Haiku wheelhouse (EN):**
- Python packages: `data-boar`, `numpy`, `pandas`, `scikit-learn`, `scipy`, `matplotlib`, `pillow`, `cffi`, `cryptography`, `contourpy`, `greenlet`, `kiwisolver`, `lxml`, `markupsafe`, `pyyaml`, `regex`, `rpds-py`, `hypothesis`, `maturin`, `pydantic-core`, `odfpy`, `rapidfuzz`, `red_black_tree_mod`
- Build tools: `cython` (needed for pandas compilation)

#### Running the demo

```bash
python main.py --demo
```

**Platform tag:** `cp314-cp314-haiku_r1~beta6_x86_64`

#### Status

**All 23 wheels are available** (71 MB, SHA256 verified). Installation works end-to-end: `pip install --only-binary=:all: --find-links <wheelhouse> data-boar` succeeds in ~69s on a clean venv.

**Validation note:** The "no compilation required" validation was performed in the same VM that compiled the wheels. A clean Haiku installation should be tested separately.

#### Build environment traps (non-login shell sessions)

In non-login shell sessions (SSH, tmux), these environment variables may be missing and cause build failures:

- **`LIBRARY_PATH`**: Export to include Haiku's system library paths:

  ```bash
  export LIBRARY_PATH="/boot/system/lib:$LIBRARY_PATH"
  ```

- **`PYTHONPATH`**: When `meson` resolves Python via `/bin/python3.14`, it may not see the venv's `Cython`:

  ```bash
  export PYTHONPATH="$(pwd)/venv/lib/python3.14/site-packages:$PYTHONPATH"
  ```

### Homebrew (macOS)

Own tap (not homebrew-core). Host Python from Homebrew; pip installs the PyPI sdist — **no** embedded CPython payload:

```bash
brew tap DataBoar/databoar
brew install data-boar
data-boar --demo
```

The formula uses Homebrew's `python@3.13` and builds `cbor2` from source, so Homebrew also installs `rust` as a build dependency and the first install takes longer. Extras are not included; add them with the formula's own pip:

```bash
"$(brew --prefix data-boar)/libexec/bin/pip" install "data-boar[sql-community]"
```

Operator notes (audit, extras, formula bump, pip-vs-`std_pip_args` pitfalls): [ops/HOMEBREW_TAP.md](ops/HOMEBREW_TAP.md) ([pt-BR](ops/HOMEBREW_TAP.pt_BR.md)).

### Running the app with uv

`uv` can also run the application directly with all dependencies:

```bash
# One-shot CLI scan
uv run python main.py --config config.yaml

# Validate config only (same loader as scans/API; exit 0 if OK)
uv run python main.py --config config.yaml --validate-config
uv run python main.py --config config.yaml --diff <session_a_uuid> <session_b_uuid>
uv run python main.py --config config.yaml --diff <session_a_uuid> <session_b_uuid> --fail-on-new-high
uv run python main.py --config config.yaml --export-dsar <session_uuid>
uv run python main.py --config config.yaml --export-dsar <session_uuid> --dsar-output dsar_export.json
uv run python main.py --config config.yaml --export-ropa <session_uuid> --ropa-output ./ropa
uv run python main.py --config config.yaml --export-sarif <session_uuid> --sarif-output findings.sarif

# Start the API server (plaintext opt-in; see the transport gate under "REST API")
uv run python main.py --config config.yaml --web --allow-insecure-http --port 8088
```

Optional NoSQL support (MongoDB, Redis):

```bash
uv pip install -e ".[nosql]"
# or: pip install -e ".[nosql]"
```

## Configuration

Use a single config file in **YAML** or **JSON**. The API loads it from `CONFIG_PATH` or `config.yaml` in the working directory. **First-time / evaluation:** see **[docs/samples/README.md](samples/README.md)** ([pt-BR](samples/README.pt_BR.md)) for a one-page map, then copy **[deploy/samples/config.starter-lgpd-eval.yaml](../deploy/samples/config.starter-lgpd-eval.yaml)** (full starter + commented optional blocks) or the minimal **[deploy/config.example.yaml](../deploy/config.example.yaml)** (Docker-oriented); legacy JSON shape is explained under **[config/README.md](../config/README.md)**. For detailed **targets and credentials** (databases, filesystems, APIs with basic/bearer/OAuth2, and shared content), see **[USAGE.md](USAGE.md)**. For **multi-language and multi-regional** use (encoding, compliance samples per region), see [USAGE – File encoding](USAGE.md#file-encoding-config-and-pattern-files) and [COMPLIANCE_FRAMEWORKS](COMPLIANCE_FRAMEWORKS.md#multi-language-multi-encoding-and-multi-regional-operation). Example `config.yaml`:

```yaml
targets:

- name: "Producao_Postgres"

  type: database
  driver: postgresql+psycopg2
  host: 10.0.0.50
  port: 5432
  user: audit_user
  pass: secure_password
  database: customers_db

- name: "Documentos_LGPD"

  type: filesystem
  path: /home/user/Documents/LGPD
  recursive: true

file_scan:
  extensions: [.txt, .csv, .pdf, .docx, .xlsx]
  recursive: true
  scan_sqlite_as_db: true   # open .sqlite/.db files as DBs and scan tables/columns
  sample_limit: 5
  # Optional: scan inside compressed files (zip, tar, gz, bz2, xz, 7z, …)
  # When true, candidate archives are opened and inner members with supported extensions
  # are scanned as regular files. This may significantly increase run time, disk I/O and temp usage;
  # enable only when needed and consider a smaller scope when first enabling. See PLAN_COMPRESSED_FILES.md.
  scan_compressed: false
  # max_inner_size: valid range 1 MB–500 MB (default 10 MB); members larger than this are skipped.
  # max_inner_size: 50_000_000   # optional limit for total inner bytes per archive
  # compressed_extensions: [".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z"]
  # use_content_type: false   # magic bytes: PDF slice + rich-media remapping when extension misleads
  # scan_rich_media_metadata: false   # EXIF, mutagen tags, ffprobe (optional binaries)
  # scan_image_ocr: false   # Tesseract via pytesseract + system tesseract-ocr
  # ocr_lang: eng
  # ocr_max_dimension: 2000   # clamped 256–8000

report:
  output_dir: .

api:
  port: 8088

sqlite_path: audit_results.db
scan:
  max_workers: 1   # 1 = sequential; >1 = parallel
  # adaptive_rate_limit: true   # optional ARL — see USAGE.md §Adaptive rate limiting
  # target_latency_ms: 200

# Optional: external pattern files (no code change)
ml_patterns_file: ml_patterns.yaml
regex_overrides_file: regex_overrides.yaml
```

Legacy `config/config.json` with `databases` and `file_scan.directories` is normalized automatically.

### ML patterns file (optional)

YAML/JSON list of `text` + `label` (sensitive / non_sensitive) to train or extend the classifier:

```yaml

- text: "cpf"

  label: sensitive

- text: "system_log"

  label: non_sensitive
```

### Learned patterns (optional)

At the end of each run (when a report is generated), the engine can write **learned patterns**: terms that were classified as sensitive in this scan, so you can merge them into `ml_patterns_file` for the next run. This improves future detection while limiting false positives (only HIGH sensitivity by default, minimum confidence, and exclusion of generic terms like `id`, `name`).

Enable in config:

```yaml
learned_patterns:
  enabled: true
  output_file: learned_patterns.yaml
  min_sensitivity: HIGH      # or MEDIUM to also capture borderline cases
  min_confidence: 70
  min_term_length: 3
  require_pattern: true      # only learn when a pattern was actually detected
  append: true               # merge with existing file
  exclude_if_in_ml_patterns: true   # skip terms already in ml_patterns_file
```

**Merge into ML patterns:** Copy or merge entries from `learned_patterns.yaml` into your `ml_patterns_file`. Each entry has `text` and `label: sensitive`; optional `pattern_detected` and `norm_tag` help you review. Use the same format as the ML patterns file (list of `text` + `label`). After merging, the next run will use the expanded set for the classifier.

### Regex overrides (optional)

YAML/JSON list of `name`, `pattern`, optional `norm_tag`:

```yaml

- name: LGPD_CPF

  pattern: "\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"
  norm_tag: "LGPD Art. 5"
```

### Rate limiting and safety (optional)

To prevent accidental overload (several scans in a row or too many in parallel when called via API/dashboard), you can enable a `rate_limit` block in the main config:

```yaml
rate_limit:
  enabled: true
  max_concurrent_scans: 1
  min_interval_seconds: 0
  grace_for_running_status: 0
```

**Adaptive rate limiting (ARL):** optional `scan.adaptive_rate_limit: true` tunes effective `max_workers` from per-target latency in the production engine path (`core/engine.py`). Default is **off** (fixed pool). See [USAGE.md](USAGE.md) § *Adaptive rate limiting (ARL)* for mechanics, defaults, and interaction with licensing worker caps (#551).

**Live scan progress (#1328):** when `scan.progress` is true (default), stderr shows `target X/Y · table N/M · ~Z% · ETA` during long SQL scans. Table totals come from connector discovery after `discover()` — not guessed. CLI: `--progress` / `--no-progress`. See [USAGE.md](USAGE.md) § *Live scan progress*.

**Remote DB latency:** cross-region scans (e.g. Brazil → `us-east-1` RDS) are often **RTT-bound** — low server CPU with long wall-clock usually means network wait, not Python GIL. Co-locate scanner and DB when possible. `scan.max_workers` still parallelizes **targets**; SQLAlchemy SQL targets also get a **per-table** pool inside that budget ([#1322](https://github.com/DataBoar/data-boar/issues/1322) — Snowflake excluded; ARL and `inter_query_delay_ms` keep tables serial). `filesystem` and `nfs` targets get a file pool the same way ([#1820](https://github.com/DataBoar/data-boar/issues/1820)). See [USAGE.md](USAGE.md) § *Remote database latency* and [TROUBLESHOOTING_CONNECTIVITY.md](TROUBLESHOOTING_CONNECTIVITY.md).

When `enabled` is true, API endpoints that start scans (`POST /scan`, `/start`, `/scan_database`) may respond with **HTTP 429** and a JSON payload describing the reason (e.g. too many running scans or minimum interval not elapsed). The CLI only prints warnings using the same logic, so existing scripts keep working. See [USAGE.md](USAGE.md) and [data_boar.5](data_boar.5) for full configuration details and examples.

## Run

### CLI (one-shot audit)

```bash
# Minimal run with default options
python main.py --config config.yaml

# Change report/API port via config (no --web here; one-shot mode ignores --port)
python main.py --config config_prod.yaml

# Tag run with tenant/customer and technician/operator
python main.py --config config.yaml --tenant "Acme Corp" --technician "Alice V."

# Report written to report.output_dir, e.g. Relatorio_Auditoria_<session_id>.xlsx
```

### REST API (default port 8088)

```bash
# Start API with default port 8088 (plaintext is an explicit opt-in — see gate below)
python main.py --config config.yaml --web --allow-insecure-http

# Start API on a custom port
python main.py --config config.yaml --web --allow-insecure-http --port 9090

# TLS instead of plaintext (recommended off loopback)
python main.py --config config.yaml --web --https-cert-file server.crt --https-key-file server.key --port 8088
```

**Transport gate:** `main.py --web` requires **either** HTTPS (`--https-cert-file` / `--https-key-file`, or the `api` block in config) **or** an explicit `--allow-insecure-http` (loopback / lab only). Otherwise it exits with code **2** and an error on stderr — so a copy-paste `--web` **without** this flag fails before any scan. This mirrors [USAGE.md](USAGE.md#rest-api-server---web).

```bash
# Not recommended for adoption: bypasses main.py's transport gate AND
# configure_dashboard_transport, so GET /status reports mode: not_configured.
uvicorn api.routes:app --host 0.0.0.0 --port 8088
```

## CLI arguments (reference)

**The full, authoritative CLI reference (all flags — `--config`, `--web`, `--host`, `--port`, `--https-cert-file` / `--https-key-file`, `--allow-insecure-http`, `--validate-config`, `--diff`, `--fail-on-new-high`, `--export-dsar` / `--dsar-output`, `--export-audit-trail`, `--scan-compressed`, `--content-type-check`, `--scan-stego`, `--jurisdiction-hint`, `--validate-crypto`, `--reset-data`, `--tenant`, `--technician`, …) lives in [USAGE.md §1 — Command-line interface](USAGE.md#1-command-line-interface-cli).** It is the single source of truth (kept in sync with `main.py`); this guide does not duplicate a partial copy. The live list is always `uv run python main.py --help`.

Quick orientation for the most common ones:

- `--config PATH` — YAML/JSON config (defaults to `config.yaml`). Used by CLI **and** API.
- `--web` — start the REST API / dashboard instead of a one-shot scan (needs the transport gate above: `--allow-insecure-http` or TLS).
- `--port N` / `--host HOST` — bind for `--web` (default `127.0.0.1:8088`; `--host 0.0.0.0` only with network controls).
- `--validate-config` — pre-flight targets, no scan (exit 0 if OK).
- `--reset-data` — **dangerous**: wipe sessions/findings/reports from SQLite; **preserves** `data_wipe_log` (append-only audit of wipe operations) and `notification_send_log` (append-only operator notification audit trail per ADR-0037). Wipe events are audited in `data_wipe_log`.

When using the API (`--web`), the server loads config from **`CONFIG_PATH`** (environment variable) or `config.yaml` in the working directory if `--config` is not provided on the CLI.

**Web dashboard:** With the server running, open <http://localhost:8088/en/> (or `/pt-br/`) for a simple dashboard: scan status, quantity/quality of discovered data (DB/FS findings, failures), **progress graph over time** (total findings and a risk score per session), optional inputs for **tenant/customer** and **technician/operator** before starting a scan, recent sessions (including tenant/technician columns), and links to **Reports** (list and download) and **Configuration** (edit YAML in the browser). Unprefixed `/` redirects to the negotiated locale (cookie, `Accept-Language`, config). Reports download both ways: the API endpoints above (`/report`, `/reports/{session_id}`) **and** the browser **Download** button on the **Reports** page — for a step-by-step non-technical walkthrough (open `/en/` → set tenant/technician → **Start scan** → **Reports** → **Download**), see [USAGE.md — Web dashboard](USAGE.md#web-dashboard).

**API key and WebAuthn cookie (#2078, #2079):** `api.auth_failure_throttle` limits authentication failures per client address (default 5 per 60 seconds) and records each **401** and **429** without the key. `api.trusted_proxy_cidrs` is off unless set. The WebAuthn session cookie lasts 12 hours, uses `SameSite=Strict`, and cookie mutations must match `api.webauthn.origin` or send `Sec-Fetch-Site: same-origin`. Logout invalidates every session for that user. See [SECURITY.md](SECURITY.md) and [USAGE.md](USAGE.md).

## API routes (summary)

| Method   | Endpoint                            | Description                                                                                                                                      |
| -------- | ----------                          | -------------                                                                                                                                    |
| `GET`    | `/health`                           | Liveness/readiness JSON for orchestrators; **not** gated by `require_api_key` (see [SECURITY.md](SECURITY.md)).                                  |
| `GET`    | `/about/json`                       | Machine-readable name, version, author, and license fields for API consumers.                                                                      |
| `POST`   | `/scan` or `/start`                 | Start full audit in background; returns `session_id`. Optional JSON body: `tenant`, `technician`, `scan_compressed`, `content_type_check`, `scan_for_stego`, `jurisdiction_hint`, `validate_crypto`, `scheduled` (Pro+). Details: [USAGE.md](USAGE.md). |
| `POST`   | `/scan_database`                    | One-off scan of one database (JSON body); returns `session_id`                                                                                   |
| `POST`   | `/scan-text`                        | Classes and counts only. Off by default: needs `api.scan_text: true` (**404** otherwise). **413** above 10 MB, **429** above `rate_limit.scan_text_per_minute` (30). |
| `POST`   | `/scan_pdf`                         | Pro+ license gate for the executive PDF: **202** or **403**. No PDF is generated yet. |
| `GET`    | `/status`                           | `running`, `current_session_id`, `findings_count`                                                                                                |
| `GET`    | `/findings`                         | Latest session: unified JSON array of DB + filesystem findings (`source_type`, `norm_tag`, paths/columns, etc.).                                 |
| `GET`    | `/findings/csv`                     | Latest session: UTF-8 CSV. String cells starting with `= + - @` or TAB/CR are prefixed with `'` (`excel_sanitize_cell`, CWE-1236 / #1723). JSON `/findings` is not formula-prefixed. |
| `GET`    | `/findings/{session_id}`            | Same unified JSON schema for a specific session.                                                                                                 |
| `GET`    | `/findings/{session_id}/csv`        | CSV attachment for that session (same cell sanitization as `/findings/csv`).                                                                                                                 |
| `GET`    | `/report`                           | Download **last generated** Excel report                                                                                                         |
| `GET`    | `/heatmap`                          | Download **last generated** heatmap PNG (sensitivity/risk heatmap for most recent session)                                                       |
| `GET`    | `/list`                             | JSON list of past sessions (`tenant_name`, `technician_name`, counts, status). Query: `sort=date_desc` (default) or `sort=date_asc`. Unprefixed `/reports` redirects to the localized dashboard HTML list (`/{locale}/reports`), not this JSON API. |
| `GET`    | `/reports/{session_id}`             | Regenerate and download report for that session                                                                                                  |
| `GET`    | `/heatmap/{session_id}`             | Regenerate report (if needed) and download heatmap PNG for that session                                                                          |
| `PATCH`  | `/sessions/{session_id}`            | Set or clear tenant/customer name for an existing session. Body: `{ "tenant": "..." }`.                                                          |
| `PATCH`  | `/sessions/{session_id}/technician` | Set or clear technician/operator name for an existing session. Body: `{ "technician": "..." }`.                                                  |
| `GET`    | `/logs`                             | Download the newest `audit_*.log` in the server working directory (plain text).                                                                  |
| `GET`    | `/logs/{session_id}`                | Download the newest `audit_*.log` whose contents mention this `session_id`.                                                                      |

For **deployment**, **using the web API** (with request/response examples), **configuration and credentials** (databases, filesystems, APIs with basic/bearer/OAuth2/custom auth, and shared content), and **downloading current and previous reports**, see **[USAGE.md](USAGE.md)**.

## Supported databases and drivers

| Engine           | Driver (config)             | Optional extra (`pip install "data-boar[…]"`) | Note                                                                                                                                   |
| -----------      | --------------------------- | ---------------------------------------------- | -------------------------                                                                                                              |
| PostgreSQL       | `postgresql+psycopg2`       | `postgres`                                     | psycopg2-binary                                                                                                                        |
| MySQL            | `mysql+pymysql`             | `mysql`                                        | pymysql (pure Python)                                                                                                                  |
| MariaDB          | `mariadb+mariadbconnector`  | `mariadb`                                      | MariaDB Connector/C (`mariadb` package)                                                                                                |
| SQLite           | `sqlite`                    | *(core — stdlib)*                              | database = path                                                                                                                        |
| SQL Server       | `mssql` / `mssql+pymssql`   | `mssql` (alias `mssql-pymssql`)                | pymssql                                                                                                                                 |
| SQL Server (ODBC)| `mssql+pyodbc`              | `mssql-pyodbc`                                 | pyodbc                                                                                                                                  |
| Oracle (19+ RAC) | `oracle+oracledb`           | `oracle`                                       | oracledb (thin mode; no Oracle Client). Config `database` = service name (e.g. customers_db or ORCL).                                  |
| Snowflake        | `snowflake`                 | `bigdata`                                      | optional: `uv pip install -e ".[bigdata]"`; config uses `account`, `user`, `pass`, `database`, `schema`, `warehouse`, optional `role`. |
| MongoDB          | `mongodb`                   | `nosql`                                        | pymongo                                                                                                                                |
| Redis            | `redis`                     | `nosql`                                        | redis                                                                                                                                  |

For MongoDB/Redis, add a target with `type: database` and `driver: mongodb` or `redis` (host, port, database/password as needed). Install optional deps: `uv pip install -e ".[nosql]"`. When the extra is missing, those connectors record **`scan_failures.reason=missing_optional_dependency`** (not **`unreachable`**). For Snowflake, add a target with `type: database` and `driver: snowflake` and install the `.[bigdata]` extra. For **all SQL engines** in lab/Docker: `uv pip install -e ".[sql-all]"` or `pip install "data-boar[sql-all]"`. Every extra, its system dependency and its license: [extras catalog](PACKAGING_EXTRAS.md).

**Redis sampling (#1348 Part B):** `SCAN` up to `file_scan.sample_limit` keys (engine default **5**). Names in that window are scanned together as shared context. LOW names then sample by Redis `TYPE` (`GET` / `HSCAN` / `LRANGE` / `SSCAN` / `ZRANGE` / `XRANGE`). Unsupported types record **`redis_value_not_sampled`** (JSON counts), not `unreachable`. Payload cap `value_sample_limit` is the connector constructor default (**100**); there is **no YAML key**. Preview is 500 characters. Findings: `table_name="keys"`, `column_name=<key>`. Loopback/RFC1918 still need `allow_private_networks: true`. See [USAGE.md](USAGE.md) (*Redis*).

## REST/API targets and authentication

You can scan remote HTTP(S) APIs for personal or sensitive data by adding targets with `type: api` or `type: rest`. The connector calls the configured endpoints (GET), parses JSON, and runs the same sensitivity detection on field names and sample values. **Authentication** is configurable so you can use static credentials, bearer tokens (e.g. negotiated or issued by an IdP), or OAuth2 client credentials.

**Required:** `name`, `base_url` (or `url`). **Optional:** `paths` or `endpoints` (list of path strings, e.g. `["/users", "/orders"]`), `discover_url` (GET returns a list of paths to scan), `timeout`, `headers`, and an `auth` block.

**SSRF guard (#832):** `base_url`, `discover_url`, and `auth.token_url` resolving to link-local (cloud metadata `169.254.0.0/16`), loopback, or private (RFC1918/ULA) hosts are **rejected by default** — the target records a failure and no request is sent. Scanning internal infrastructure is a normal Data Boar use case, so opt in per target with `allow_private_networks: true`. Non-`http(s)` schemes are always rejected. The same guard applies to SharePoint (`site_url`), WebDAV (`base_url`), and Power BI (custom `auth.token_url`).

**Credential host allowlist (#1977 / #2006):** On **REST** targets, env-loaded secrets (`token_from_env`, `client_secret_from_env`, `client_secret: "${VAR}"`, or REST `pass_from_env` / `password_from_env` / `user_from_env`) still require explicit **`auth.allowed_hosts`** at connect (#1977). REST `token_from_env`, `client_secret_from_env`, `client_secret: "${VAR}"`, and `*_from_env` names must start with **`API_`**, **`REST_API_`**, or **`DATA_BOAR_`**. Non-REST names stay as the operator already uses them (#2164). Default load matches 1.7.x: no operator host list and no YAML `allowed_hosts` required for non-REST `*_from_env`. `DATA_BOAR_CREDENTIAL_STRICT=1` enables the fail-closed operator list `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (comma-separated, case-insensitive, host without port; bracket an IPv6 address); YAML `allowed_hosts` then only narrows it, including `findings_sink`. Lab opt-out while strict: `DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED=1` (process env, not YAML) logs a warning and restores the YAML host gate. A reserved process name is refused even with an allowed prefix. Inline secrets default to hosts already on that target and do not use the operator list. Match is exact hostname (lowercase); no wildcards. Failure is `ValueError` (`#1977` in the message) before `Authorization` is set. Operator copy: [USAGE.md](USAGE.md) (*Targets: APIs*). Tests: `tests/test_rest_connector_pass_from_env_loader.py`.

**Default outbound User-Agent:** discovery HTTP(S) clients send **`DataBoar-Prospector/<version>`** (same resolved version as the installed `data-boar` package — `core.about.get_http_user_agent()`). Use this string in remote WAF or API-gateway logs to identify this product. If a vendor requires a different token, set **`User-Agent`** (case-insensitive key) under `headers` on the target; that value **overrides** the default for REST/API. SharePoint, Power BI, and Dataverse connectors apply the same default. See [ADR 0034](adr/ADR-0034-outbound-http-user-agent-data-boar-prospector.md).

### Auth types

| Type              | Use case                                                             | Config                                                                                                                                                          |
| ------            | ----------                                                           | --------                                                                                                                                                        |
| **basic**         | Static username and password                                         | `auth: { type: basic, username: "...", password: "..." }`                                                                                                       |
| **bearer**        | Static or negotiated token (e.g. from Kerberos/AD, or API key)       | `auth: { type: bearer, token: "..." }` or `token_from_env: "API_TOKEN"` plus `allowed_hosts` when the token comes from the environment                                                                                      |
| **oauth2_client** | OAuth2 client credentials (machine-to-machine)                       | `auth: { type: oauth2_client, token_url: "<https://...",> client_id: "...", client_secret: "..." }` (or `client_secret: "${API_OAUTH_SECRET}"` plus `allowed_hosts` for both API and token hosts) |
| **custom**        | Custom headers (e.g. `Authorization: Negotiate ...`, API key header) | `auth: { type: custom, headers: { "Authorization": "Bearer ...", "X-API-Key": "..." } }`                                                                        |

If you omit `auth` but set `user`/`username` and `pass`/`password` on the target, **basic** auth is used. `pass_from_env` on that path still needs `allowed_hosts` and a REST env prefix (#2006).

## Example config (YAML) — API/REST

```yaml
targets:

- name: "Internal Users API"

  type: api
  base_url: "https://api.example.com"
  paths: ["/users", "/profiles"]
  auth:
    type: oauth2_client
    token_url: "https://auth.example.com/oauth/token"
    client_id: "audit-client"
    client_secret: "${API_OAUTH_SECRET}"
    scope: "read:users"
    allowed_hosts: ["api.example.com", "auth.example.com"]

- name: "Legacy API (basic)"

  type: rest
  base_url: "https://legacy.example.com"
  paths: ["/v1/contacts"]
  auth:
    type: basic
    username: "audit_user"
    password: "***"

- name: "API with bearer token (e.g. negotiated)"

  type: api
  base_url: "https://api.example.com"
  paths: ["/data"]
  auth:
    type: bearer
    token_from_env: "API_NEGOTIATED_TOKEN"   # prefix API_ / REST_API_ / DATA_BOAR_
    allowed_hosts: ["api.example.com"]

- name: "API with custom header"

  type: api
  base_url: "https://api.example.com"
  paths: ["/export"]
  auth:
    type: custom
    headers:
      Authorization: "Bearer ..."
      X-Requested-By: "data-boar"
```

Findings from API targets appear in the **Application findings** sheet with `file_name` like `GET /users | email` (endpoint and field). HubSpot CRM uses the same sheet (`path` = object type, `file_name` = property). The project uses **httpx** (already a dependency) for HTTP; no extra install is required for the REST connector. Filesystem/share targets still use **Filesystem findings**; empty FS sheets are omitted.

## Power BI and Power Apps (Dataverse)

You can scan **Power BI** (datasets and tables) and **Power Apps / Dataverse** (entities and columns) as data sources. Both use **Azure AD OAuth2 client credentials** (app registration with a client secret). No extra install is required (httpx is already a dependency).

**Microsoft login host (#2007):** The connectors POST the client secret only to **`https://login.microsoftonline.com`**. The default token URL template already uses that host. A custom `auth.token_url` must use **https**, that **exact** hostname, and **no userinfo**. Other hosts — including Azure sovereign-cloud logins such as `login.microsoftonline.us` — fail closed (`ValueError` with `#2007` in the message) **before** the POST. This is separate from the REST `#1977` allowlist. Tests: `tests/test_powerbi_dataverse_http_surfaces.py`.

### Power BI

- **Type:** `powerbi`
- **Auth:** Azure AD app with Power BI permissions (`Dataset.Read.All` or `Dataset.ReadWrite.All`). Enable "Allow service principals to use Power BI APIs" in the Power BI admin portal if using a service principal.
- **Config:** `tenant_id`, `client_id`, `client_secret` (or under `auth:`). Optional: `workspace_ids` or `group_ids` to limit to specific workspaces; omit to use "My workspace" and all workspaces the app can see.

The connector lists datasets and tables (push datasets expose table schema; for others it samples via DAX), runs sensitivity detection on column names and sample values, and writes **Database findings** (schema = dataset name, table = table name, column = column).

### Example config (YAML) — Power BI

```yaml
targets:

- name: "Power BI Compliance"

  type: powerbi
  tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
  client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
  client_secret: "${POWERBI_CLIENT_SECRET}"   # or literal
  # optional: limit to specific workspaces
  # workspace_ids: ["group-guid-1", "group-guid-2"]
```

### Power Apps / Dataverse

- **Type:** `dataverse` or `powerapps`
- **Auth:** Azure AD app with application permission to Dataverse (e.g. "Common Data Service" / `user_impersonation` or env-specific application permission). Admin consent required.
- **Config:** `org_url` (or `environment_url`), e.g. `<https://myorg.crm.dynamics.co>m`, plus `tenant_id`, `client_id`, `client_secret` (or under `auth:`).

The connector lists entities (tables), their attributes, samples rows, runs sensitivity detection, and writes **Database findings** (schema = entity logical name, table = entity set, column = attribute).

### Example config (YAML) — Dataverse

```yaml
targets:

- name: "Dataverse HR"

  type: dataverse
  org_url: "https://myorg.crm.dynamics.com"
  tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
  client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
  client_secret: "${DATAVERSE_CLIENT_SECRET}"
```

Use the same `file_scan.sample_limit` (default 5) to control how many rows are sampled per table/entity for Power BI and Dataverse.

## SharePoint, WebDAV, SMB/CIFS, and NFS shares

You can scan remote file shares by **FQDN or IP** with credentials in config. Install optional deps:
`uv pip install -e ".[shares]"`
(installs `smbprotocol`, `webdavclient3`, `requests_ntlm`).

| Type               | Host / URL                                                         | Credentials                       | Notes                                                                   |
| ------             | ------------                                                       | -------------                     | --------                                                                |
| **sharepoint**     | `site_url`: `<https://host/sites/sitenam>e`                        | `user`, `pass`; NTLM or basic     | On-prem only; path = server-relative folder (e.g. `Shared Documents`) |
| **sharepoint_online** | Microsoft Graph hosts and allowlists from the YAML; `root_folder` in the user's OneDrive | device code (public client, no secret); `auth.client_id` in the YAML | Delegated, Enterprise, no `shares` extra; simulated Graph in CI; personal OneDrive proof recorded in [m365_graph_onedrive_delegated_2260_2026-11-18.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md); runbook [M365_GRAPH_DELEGATED_RUNBOOK.md](ops/M365_GRAPH_DELEGATED_RUNBOOK.md) |
| **webdav**         | `base_url`: `<https://host/pat>h`                                  | `user`, `pass`                    | Recursive list and download                                             |
| **smb** / **cifs** | `host`: FQDN or IP, `share`: share name, `path`: path inside share | `user`, `pass`, optional `domain` | Port 445 default                                                        |
| **nfs**            | `path`: **local mount point** (NFS must be mounted first)          | —                                 | `host` / `export_path` for reporting only                               |

### Example config (YAML) — File shares

```yaml
targets:
  # SMB/CIFS (Windows or Samba)
- name: "FileServer HR"

  type: smb
  host: "fileserver.company.local"   # or 10.0.0.10
  share: "HR"
  path: "Documents"
  user: "audit_user"
  pass: "***"
  domain: "COMPANY"                 # optional
  port: 445
  recursive: true

  # WebDAV
- name: "WebDAV Storage"

  type: webdav
  base_url: "https://webdav.company.com/dav"
  user: "audit"
  pass: "***"
  path: "archive"
  recursive: true
  verify_ssl: true

  # SharePoint (on-prem only; NTLM or basic)
- name: "SharePoint HR"

  type: sharepoint
  site_url: "https://sharepoint.company.com/sites/hr"
  path: "Shared Documents"
  user: "audit@company.com"
  pass: "***"

  # NFS (path = local mount point; mount NFS first)
- name: "NFS Export"

  type: nfs
  host: "nfs.company.local"
  export_path: "/export/data"
  path: "/mnt/nfs_data"             # local mount point
```

For **sharepoint** (on-prem), three optional target keys bound each request:

- `connect_timeout_seconds` and `read_timeout_seconds`: default to the global `timeouts` (25 and 90 seconds).
- `max_file_bytes`: largest file to download, in bytes; default 2 GiB (`2147483648`). A larger file is not scanned and is recorded as a `skipped` scan failure.

All share types use the same **file_scan** settings (extensions, recursive, scan_sqlite_as_db, sample_limit) from config. Findings appear in the **Filesystem findings** sheet.

When you enable `file_scan.use_content_type: true`, the share connectors use the same helper as the filesystem connector. **Simple cloaking** here means the **filename extension** does not match the **real** container (e.g. PDF bytes behind a `.txt` or **non-text** extension such as `.mp3`). Extension-only tools route wrong; magic bytes still expose `%PDF-...` or a rich-media signature, so PDFs are treated as PDF for extraction, and **image/audio/video** with misleading extensions are remapped via the shared magic-byte table. **`scan_rich_media_metadata`** / **`scan_image_ocr`** apply to SMB, WebDAV, and SharePoint the same way (and inside **scan_compressed** archives when those members match). This remains **opt-in**; with the flag disabled, scanning stays extension-based for type choice (aside from explicit rich-media extensions when those flags add them to the effective extension set).

For a **single run** without editing the saved config, use CLI **`--content-type-check`**, or **`POST /scan`** / **`POST /start`** with **`content_type_check: true`**, or the dashboard checkbox next to **Start scan** (same semantics as **`--scan-compressed`** / **`scan_compressed`** for archives).

## Object storage (S3-class and Azure Blob)

<a id="object-storage-s3-class"></a>

Read-only **ListObjectsV2-style listing** and object **GET** for one bucket, then the same **file_scan** pipeline as shares (extensions, compressed archives, SQLite-as-DB, optional rich media). **Enterprise** tier (`connector_s3_object_storage`, `connector_s3_compatible` and `connector_azure_blob` in licensing). Implementation: `connectors/object_storage_connector.py` (common layer) + driver registry in `connectors/object_storage_driver.py`; built-in drivers `s3` and `s3_compatible` in `connectors/object_storage_s3.py` with `s3_addressing.py` / `s3_sigv4.py` (**no** optional `.[cloud]` / `botocore`), and `azure_blob` in `connectors/object_storage_azure.py`.

| Driver | Destination | Credentials | Notes |
| ------ | ------------- | ----------- | ----- |
| **s3** | AWS virtual-hosted S3 endpoint for `bucket` + `region` | `auth.*_from_env` only (see [#1977](https://github.com/DataBoar/data-boar/issues/1977)) | No `endpoint_url` / `addressing_style` on this driver |
| **s3_compatible** | `endpoint_url` (HTTPS, single host) | Same env pattern | `addressing_style` `path` (default) or `virtual`; `allow_private_networks` for lab endpoints |

**Network contract:** one pinned HTTPS peer per target; DNS validated via shared `url_guard`; **redirects are never followed**. Failures and inventory use fixed phrases (no server body text in findings). **Limits:** `max_objects`, `max_download_bytes`, `max_object_bytes`, connect/read timeouts; each may be `unlimited` explicitly (audited). Partial scans record **Target coverage** reasons in the Excel report (`report/generator.py`).

**Status.** Acceptance and driver tests run against **`tests/s3_fake.py`** (simulated S3). Operator proof against **SeaweedFS 4.54** (Podman, TLS) is recorded in [object_storage_seaweedfs_2306_5_2026-11-20.md](ops/evidence/object_storage_seaweedfs_2306_5_2026-11-20.md). Amazon S3: operator proof against real service on **2026-11-25** (session `882f4d7642da_20261125_172825`, see [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) with read-only IAM user. MinIO and Garage: local proof on **2027-01-01** ([evidence](ops/evidence/object_storage_minio_garage_2519_2027-01-01.md)). R2: **not tested against the real service** (API-compatible by design; vendor appliance proof is operator-owned). Design: `docs/desenho/2306.md`. YAML examples: [USAGE.md](USAGE.md). A JuiceFS ce-v1.4.2 S3 gateway (Podman, plaintext HTTP on loopback) was also read on **2026-12-12** with one synthetic CSV, and both refusals without the opt-in flags were confirmed ([#2519](https://github.com/DataBoar/data-boar/issues/2519)).

#### Azure Blob Storage (`driver: azure_blob`, Enterprise)

Read-only listing (List Blobs) and download (Get Blob) of one container, with the same `file_scan` pipeline, limits and **Target coverage** reporting as the S3 drivers. A blob that is deleted or archived during the scan is recorded as a failure, and the other blobs go on.

| Key | Meaning |
| --- | --- |
| `account_name` | Storage account (3-24 lowercase letters or digits); part of the public hostname, not a secret |
| `container_name` | Container to read |
| `prefix` | Optional; set it when the SAS or listing scope requires it |
| `endpoint_suffix` | Optional, closed list: `core.windows.net` (default), `core.usgovcloudapi.net`, `core.chinacloudapi.cn` |
| `auth.sas_token_from_env` | Name of the environment variable holding the container SAS |

**Credential:** container SAS with read and list only (`sp=rl`, `sr=c`), HTTPS only (`spr=https`), with an expiry date. Entra ID is not supported yet ([#2368](https://github.com/DataBoar/data-boar/issues/2368)). Shared Key (`account_key_from_env`) is not verified against Azure ([#2369](https://github.com/DataBoar/data-boar/issues/2369)).

**Status:** tested against the real Azure Blob Storage service on **2026-11-25** (session `882f4d7642da_20261125_172825`, see [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)), synthetic data only, with a container SAS. Sovereign-cloud suffixes are accepted by configuration; no test against them is recorded. Validate in your account before production. YAML example: [USAGE.md](USAGE.md).

**Strong crypto / controls validation (`scan.validate_crypto`, `--validate-crypto`):** Opt-in flag (off by default). When enabled via config, CLI, dashboard checkbox, or API body **`validate_crypto: true`**, the engine enables strong-crypto validation for that run (CLI / API / dashboard override config). When off or absent, that path is skipped — no behaviour change. **Phase 2 + Phase 3:** connectors honor transport crypto options and probe after connect; SQL/Mongo/Redis also run Phase 3 name-pattern inference (count-by-category into **`inferred_controls_summary`** — heuristic only, human review required). Persist in **`crypto_controls_audit`**; Excel sheet **Crypto & controls** (allowlisted details only — no secrets, tokens, URLs, or raw identifier lists). See [USAGE.md](USAGE.md) (*Strong crypto / controls*).

## Datadog Logs (`type: datadog`, Enterprise)

Read-only connector for the Datadog Logs API v2 (`connectors/datadog_connector.py`). It reads only the `message` field of the events that match `query` in the configured time window, up to 5 pages, and accepts only official Datadog API hosts. Keys come from environment variables named in config; inline keys are refused. **Not tested against the real Datadog service:** the test suite uses a simulated API. Configuration, limits and what is not read: [USAGE.md](USAGE.md#targets-datadog-logs-read-only).

## Microsoft 365 via Graph

**Status (read this first).** The `sharepoint_online` reader runs in **delegated** mode; its app-only mode and the `exchange_online` mail reader, both covered below, are not validated on a real tenant. Automated tests use a **simulated** Microsoft Graph. Operator proof (Phase 0, [#2260](https://github.com/DataBoar/data-boar/issues/2260)) against a **personal** OneDrive through this connector is recorded in [m365_graph_onedrive_delegated_2260_2026-11-18.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md). **SharePoint Online** site libraries and **work or school** tenants are **not** validated here. Operator runbook: [M365_GRAPH_DELEGATED_RUNBOOK.md](ops/M365_GRAPH_DELEGATED_RUNBOOK.md). Customer admin pilot: [M365_GRAPH_CUSTOMER_PILOT.md](ops/M365_GRAPH_CUSTOMER_PILOT.md). Configuration keys: [USAGE.md](USAGE.md).

### App registration in Microsoft Entra

The reader needs an **app registration**. Its Application (client) ID goes into `auth.client_id` of the target YAML (it is not a secret; keep the customer's file outside any repository). Placeholders only in any document or ticket: `<APP_CLIENT_ID>`, `<TENANT_ID>`, `user@example.com`.

| Setting | Value | Microsoft reference |
| --- | --- | --- |
| Supported account types | **Personal Microsoft accounts only** for the Phase 0 personal OneDrive (`tenant: consumers`). For a customer tenant: an app registered in **that** tenant ("this organizational directory only", `tenant: <TENANT_ID>`), or a multitenant app ("any Microsoft Entra directory and personal Microsoft accounts") hosted by the vendor. Neither customer variant has been validated. | [Supported account types](https://learn.microsoft.com/en-us/entra/identity-platform/supported-accounts-validation) |
| Public client | **Allow public client flows = Yes** (Authentication, Advanced settings). The device code flow is a public-client flow; the reader never sends a client secret. | [Desktop app registration](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration) |
| API permissions | Microsoft Graph, **delegated**: `Files.Read`. `offline_access` is requested at sign-in to obtain a refresh token. Remove `User.Read` if the portal added it. No application permissions. | [Graph permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference) |
| Secrets and certificates | **None.** | — |
| Redirect URI | None for the device code flow (Phase 0 confirms this; [H]). | [Device code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code) |

`Files.Read` "allows the app to read the signed-in user's files" and also grants access to files shared with that user ([permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference)). The token can therefore read the **whole drive**; the reader, not the token, restricts the scan to `root_folder` (it walks item ids below the resolved folder and skips shortcuts to other drives).

### Configuration keys and sovereign clouds

The reader has **no built-in Microsoft host, API version, scope or tenant**, and no default for any key: everything comes from the target YAML, and a missing key fails closed with `config_error` citing it. The complete example and the error messages are in [USAGE.md](USAGE.md). The keys that change between Microsoft clouds:

| Key | Global cloud | Notes |
| --- | --- | --- |
| `auth.login_host` | `login.microsoftonline.com` | approved by the operator list `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` in strict mode, not by the YAML |
| `graph.base_url` | `https://graph.microsoft.com/v1.0` | host approved like the login host; `@odata.nextLink` must stay on this host and path |
| `auth.scopes` | `https://graph.microsoft.com/Files.Read offline_access` | read permissions only; a resource prefix must be the `graph.base_url` host |
| `download_host_suffixes` | `.microsoftpersonalcontent.com` (personal OneDrive, **observed** on 2026-11-17: `my.microsoftpersonalcontent.com`) | `.files.1drv.com` and `.sharepoint.com` were **not observed** ([H]); no Microsoft page lists these hosts |

Example, US Government L4 (GCC High), from Microsoft's public endpoint tables ([Graph national cloud deployments](https://learn.microsoft.com/en-us/graph/deployments), [national cloud authentication endpoints](https://learn.microsoft.com/en-us/entra/identity-platform/authentication-national-cloud)). **Not tested** with this reader; the download suffix is a placeholder you must take from your own environment:

```yaml
auth:
  login_host: login.microsoftonline.us
  scopes: "https://graph.microsoft.us/Files.Read offline_access"
graph:
  base_url: https://graph.microsoft.us/v1.0
download_host_suffixes: [<DOWNLOAD_HOST_SUFFIX>]
```

With `DATA_BOAR_CREDENTIAL_STRICT=1`, the operator then sets `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS=login.microsoftonline.us,graph.microsoft.us`.

### Device code sign-in

- The reader asks the Microsoft identity platform for a device code and prints the verification address and the user code on standard error. The user opens the address in any browser, types the code and signs in ([device code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code)). With a personal account through `consumers` or `common`, Microsoft asks the user to sign in again in the browser (same page).
- Only the one-shot CLI scan run from a terminal may start the sign-in. The web dashboard, the API and schedulers never do: their targets fail with `auth_required`.
- Tokens stay in memory for the duration of the scan. Nothing is written to disk.
- **Work and school tenants may block device code flow** through Conditional Access; Microsoft recommends organizations get as close as possible to a unilateral block ([block authentication flows](https://learn.microsoft.com/en-us/entra/identity/conditional-access/policy-block-authentication-flows)). In such a tenant the delegated reader cannot sign in. This is a limit of the delegated mode, not something the reader works around.

### Consent and the unverified publisher limit

- **User consent** to `Files.Read` does not need an administrator by default (`AdminConsentRequired: No` in the [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference)), but each organization decides whether its users may consent at all ([configure user consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/configure-user-consent)).
- **Unverified publisher.** Microsoft states that, if risk-based step-up consent is enabled, users can't consent to most multitenant apps registered after 8 November 2020 that aren't publisher verified, when the app requests permissions beyond basic sign-in and profile from users of another tenant ([publisher verification](https://learn.microsoft.com/en-us/entra/identity-platform/publisher-verification-overview)). The built-in policy "allow user consent for apps from verified publishers" also excludes unverified apps from other tenants ([configure user consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/configure-user-consent)). In practice, for a multitenant app without a verified publisher, **the customer's administrator grants consent** ([grant admin consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent)) **or the vendor completes publisher verification**. An app registered by the customer in its own tenant is not a cross-tenant consent. Data Boar does not have a verified publisher today.

### Revoking consent

- **Personal account:** the user removes the app at [account.live.com/consent/Manage](https://account.live.com/consent/Manage) ([H]: operator information; no Microsoft Learn page found that documents this address).
- **Work or school user:** the user may review apps in [My Apps](https://myapplications.microsoft.com) ([H]: Microsoft Learn describes My Apps as the app portal; a user-side revoke there was not confirmed).
- **Work or school tenant:** an administrator reviews and revokes permissions granted to the app (for the whole organization or one user) under Enterprise applications ([review permissions granted to enterprise applications](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/manage-application-permissions)), and can delete the enterprise application ([delete an enterprise application](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/delete-application-portal)).
- Deleting the app registration stops any new sign-in with its client ID.

### Download discovery (2026-11-17)

A probe on the operator's personal OneDrive (Phase 0 preparation, [#2260](https://github.com/DataBoar/data-boar/issues/2260)) observed:

- `GET /me/drive/items/{id}/content` without following redirects answered `302` with an https `Location` on `my.microsoftpersonalcontent.com`; a `GET` on that URL **without** `Authorization` (with a `Range` header) answered `206`, and the five files matched their local SHA-256.
- The `@microsoft.graph.downloadUrl` annotation came back in a children listing **without** `$select` and disappeared **with** `$select` (even when the annotation was requested); on a single item it came back with `?select=id,@microsoft.graph.downloadUrl` (no `$`) and disappeared with `?$select=...`; `@content.downloadUrl` never came back.

The reader therefore never uses the annotation: it downloads through the `Location` of `/content` with redirects disabled, which is the flow the probe proved.

### Local files: POSIX and Windows

| What | POSIX (Linux, macOS) | Windows |
| --- | --- | --- |
| Download temporary directory (one per run, deleted at the end) | `tempfile.mkdtemp`, mode `0700` | under the user's `tempfile.gettempdir()`; the reader restricts its DACL to the current user (`icacls /grant:r` with the user SID and `/inheritance:r`) and checks the result by SID; if that cannot be proven, the target fails with `config_error` before any download |
| Refresh-token cache (`auth.token_cache_path`) | file `0600` in a directory `0700` (see below) | **refused** (`config_error` "token cache needs POSIX file permissions"); one device code per run |

The Windows check reads the ACL as security identifiers, not as display names, so it does not depend on the language of the system.

### Optional refresh-token cache

`auth.token_cache_path` (absolute path) is the only optional key. **Absent, nothing is written**: tokens live in memory and each run asks for a device code. Present:

- the first sign-in writes the **refresh token only** (never the access token) together with the client ID, tenant, login host and a hash of the scopes; a cache written for another configuration is deleted and never used;
- **file format:** a JSON object with `"format": "data-boar/sharepoint_online-token-cache"` and `"version": 1`, the binding fields above and `refresh_token`. The reader reads, rotates or removes **only** a file with that marker. Any other file at the path (another file of yours, an empty file, another application's JSON, an older cache without the marker or an unknown version) is **never touched**: the target fails before any request with `config_error` "auth.token_cache_path holds a file that is not a Data Boar token cache of a known version; the reader never deletes it: check it and remove it manually, or point token_cache_path elsewhere". A cache written before the marker existed falls in this case: remove it yourself and sign in again;
- the next run renews from it **without a device code and without a new MFA prompt**, even without a terminal (scheduler, dashboard); without a cache those still fail with `auth_required`;
- the file is `0600` and its directory `0700`, both owned by the current user; the reader creates only that last directory. An existing file or directory with wider permissions, another owner, a symlink, a relative path and any path with a `.git` in an ancestor are refused with `config_error`;
- each renewal rotates the file atomically (exclusive temporary file with `O_NOFOLLOW` in the same directory, `fsync`, `os.replace`, `fsync` of the directory), through the repository's existing writer (`core/l3_transformed_rows.persist_l3_body`);
- the file is deleted on `auth_failed` and when Microsoft answers `invalid_grant` or `interaction_required`; then a terminal gets a new device code, and a run without one fails with `auth_failed`;
- **Windows:** there are no POSIX mode bits, so `0600`/`0700` cannot be guaranteed and the key is refused (`config_error` "token cache needs POSIX file permissions"). On Windows the reader signs in with a device code on every run.

**Where to put it.** The path is explicit configuration with no default. The reader refuses any path with a `.git` in an ancestor, so a home directory that is itself a git repository cannot hold it.

- `/run/user/<uid>` is a tmpfs: the cache disappears at logout or reboot, and the next scan asks for a device code again.
- Persistent, recommended: a directory created by the administrator for the scanning user, owned by that user and `0700`, for example `/var/lib/data-boar/m365/` (`token_cache_path: /var/lib/data-boar/m365/token.json`).
- In a container: a dedicated volume mounted only for this purpose, owned by the container user and `0700`. For the demo VPS (Podman rootless), a host directory such as `~/demo/m365-token/` (`0700`, outside any `.git`) mounted into the container. Never use the shared `data` volume.

**Risk.** Refresh tokens are valid for 90 days for this kind of client and replace themselves on every use ([refresh tokens](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens)); with `Files.Read` the file is a credential that reads the user's whole drive at rest. Keep it on an encrypted disk of the scanning host, outside any repository or backup that leaves the host. To revoke it: delete the file **and** revoke the consent as above (personal account, work user, or the administrator under Enterprise applications).

### App-only mode: implemented, not validated

Unattended scans of a work tenant use **app-only** access with a **certificate** credential and application permissions (default `Files.Read.All`; `Sites.Selected` documented as a future, tenant-proven option — [selected permissions overview](https://learn.microsoft.com/en-us/graph/permissions-selected-overview)). Delivered in [#2262](https://github.com/DataBoar/data-boar/issues/2262) / T8.4: **`auth.mode: app_only`** with `drive: users`, simulated tests only — **not validated on any customer tenant** (proof P-1 through P-11). Operator runbook: [M365_GRAPH_APP_ONLY_RUNBOOK.md](ops/M365_GRAPH_APP_ONLY_RUNBOOK.md). Configuration keys: [USAGE.md](USAGE.md).

### Exchange Online mail (`type: exchange_online`)

Reads message bodies and attachments with the same app-only certificate sign-in as above (`connectors/m365_app_only_auth.py`). There is no delegated mode, EWS or password. Requests go through a read-only allowlist: the token request, then `GET` for group members, account state, messages and attachments. The token is renewed before it expires, and once more after an HTTP 401. Attachments go to a temporary file that is deleted after the read.

Tested only against a simulated Graph, **not validated** on a customer tenant. Keys, permissions, limits and recorded failures: [USAGE.md](USAGE.md#microsoft-graph-mail-type-exchange_online).

### Governance (customer responsibility)

The customer is the **controller**. The purpose, the legal basis, the scope, the retention of results and any notice to employees are decisions of the customer's CISO, DPO and legal team, not of the tool. The reader only reads, writes findings without content, and decides nothing about the data. The full text, with the official sources and the steps for the impact assessment (LGPD art. 38 and GDPR art. 35), is in [M365_GRAPH_GOVERNANCE.md](ops/M365_GRAPH_GOVERNANCE.md). Nothing in it promises compliance; it is technical evidence, not legal advice.

## Adding new connectors

To support a new data source (e.g. another database driver or API), see **[ADDING_CONNECTORS.md](ADDING_CONNECTORS.md)** (English) or **[ADDING_CONNECTORS.pt_BR.md](ADDING_CONNECTORS.pt_BR.md)** (Português – Brasil). The guide describes the connector contract, how to register a new type (or driver), optional dependencies, and includes step-by-step instructions plus examples (database-style and API-style).

## Governance exports and findings push (Pro+) {#governance-exports-and-findings-push}

Three Pro+ features share one metadata-only view of a session (`core/findings_common.py`): the finding identity key is the same tuple `--diff` uses, so deltas always agree with `--diff`.

| Feature | CLI / trigger | Module | Feature key |
| --- | --- | --- | --- |
| RoPA evidence workbook + JSON | `--export-ropa SESSION_ID` | `core/ropa_export.py` | `ropa_export` |
| SARIF 2.1.0 export | `--export-sarif SESSION_ID` | `core/sarif_export.py` | `findings_siem_push` |
| Post-scan SIEM / webhook push | `notifications.findings_push` | `core/findings_push.py`, hook in `utils/notify.py` | `findings_siem_push` |
| Post-scan ITSM incidents (Jira / ServiceNow) | `notifications.itsm` | `core/itsm_outbound.py`, hook `_maybe_sync_itsm` in `utils/notify.py` | `findings_siem_push` |

- **Tier gating:** both keys are explicit `Tier.PRO_PLUS` entries in `FEATURE_TIER_MAP`. The CLI exports call `require_feature` and exit **2** on a lower tier; the push is fail-soft (skipped with a warning, audited in `notification_send_log`). `Tier.OPEN` bypasses as elsewhere.
- **Config validation:** `config/loader.py` validates `ropa:` (unknown keys rejected, bounded lengths), `notifications.findings_push` (https/loopback rule, no embedded credentials, literal secrets refused, `auth_env` must use the credential prefixes and the operator host gate in strict mode), and `notifications.itsm` (`normalize_itsm`: `provider` jira|servicenow, `project_key` required for Jira when enabled, same URL/auth rules as findings push on `base_url`). Optional `payload_template` maps allowlisted session and finding field names into consumer JSON (`format` must stay `json`); when absent, `core/findings_push.build_push_body` emits the default `data-boar.findings-push` envelope unchanged. Adapter `slack` requires `webhook_env` only (no `url` in YAML); loader rejects `url`, `auth_env`, `payload_template`, and non-JSON `format` for that adapter.
- **ITSM outbound:** `core/itsm_outbound.process_itsm_for_session` maps each in-scope `FindingRecord` to Jira `POST /rest/api/3/issue` or ServiceNow `POST /api/now/table/incident`; priority/urgency follows sensitivity. Fingerprint dedupe uses sidecar SQLite (`itsm_ticket_links`); `on_duplicate: comment` POSTs Jira comment or ServiceNow `work_notes`. Same pinned HTTP posture as findings push; fail-soft (never blocks the scan).
- **Slack adapter (`adapter: slack`):** `core/findings_push._slack_push_bodies` builds one scan-complete Block Kit payload plus one POST per new HIGH-sensitivity finding (metadata fields from `FindingRecord` only). The outbound URL is read at runtime from `os.environ[webhook_env]`; `_auth_headers` is empty. Multi-body delivery reuses the same pinned HTTP transport and per-attempt audit rows as a single POST.
- **Baseline for the delta:** the most recent earlier session with status `completed` or `completed_errors` and the same `config_scope_hash` (when both are known). No baseline → `null` delta fields. Findings of a target that failed in the current session are not counted as resolved.
- **Push transport:** `http.client` with a connection pinned to the SSRF-guard-validated addresses (TLS verification against the configured host name, minimum TLS 1.2), no redirects, capped response read, bounded retries with injectable backoff (tests do not sleep).
- **Tests:** all offline (loopback `http.server` on an ephemeral port, a self-signed certificate for the TLS path); SARIF is validated against a structural subset of the 2.1.0 schema.
- **Scope boundary:** no Prometheus `/metrics`, Signal channel or syslog output.

User-facing description: [USAGE.md §5.2 and §5.3](USAGE.md#52-findings-push-to-a-siem-or-webhook-pro).

## Logging and alerts

- Log file: `audit_YYYYMMDD.log` (and console).
- On each finding (possible personal/sensitive data), the app logs and prints an `[ALERT]` to the console so the operator is notified on the fly.

## Rust acceleration module (`boar_fast_filter`) and encoding boundary

The optional `boar_fast_filter` Rust extension (built with [maturin](https://github.com/PyO3/maturin) + PyO3) accelerates **pattern × text** matching on decoded Python `str` values. Product direction (**#1414**, accept form **B** — [ADR 0083](adr/ADR-0083-rust-regex-stage-superset-accept-form-b.md)): Rust **runs the same regex stage** as `SensitivityDetector` (built-ins + YAML / plugins), with the **same verdict semantics** where engines are equivalent — **not** a prefilter that skips rows before ML/DL. There is **no skip → no zero-regression latch**. (An older `ProScanner` + `filter_batch` “gate ML” sketch remains in-tree for ProcessPool / QA legacy only; it is **not** the shipping design for the open-domain YAML regex stage.)

**CLI / observability (#1411 / #1412):** the open-core path is ``AuditEngine`` → ``DataScanner`` → ``SensitivityDetector``. Paid tiers (Pro+ / Enterprise / Partner) may expose Rust acceleration status via ``core.pro_scan_path``; **OPEN** and **Community** never activate paid accel. Tier gating uses `get_runtime_tier_for_features` — not `check_feature` (which bypasses restrictions under OPEN). Surfaces below report engine/backend readiness and evidence fields for the scan manifest — **observability only**; they do not invent a skip/latch trade-off.

**How to see status (observability only — does not change findings):**

- CLI: ``data-boar --config config.yaml --prefilter-status`` (JSON: `active`, `name`, `backend`, `tier`, `reason`, `engine`)
- CLI: ``--validate-config`` prints Pro / Rust accelerator OK/WARN lines (same class as missing optional SQL drivers)
- API: ``GET /status`` → ``detection_prefilter`` next to ``runtime_trust``
- Scan evidence: ``scan_manifest_*.yaml`` → ``detection_prefilter`` (#1412 — engine, counts, fallback reasons when the regex stage ships)

**Deterministic regex** (built-in + ``regex_overrides_file`` / compliance samples under ``docs/compliance-samples/``) remains the catalogue authority (open domain — not only the three legacy CPF/e-mail/card shapes). When Rust acceleration is on under form **B**, findings must satisfy ``findings(Rust) ⊇ findings(Python)`` with attributable extras — never a silent subset from skipping text.

**Per-call vs batch (#2182):** the pinned ``rust_prefilter_hotspot_v1`` artifact measures ``FastFilter.filter_batch`` on a **single large batch** (isolated filter, Pro+ tier). Production ``rust_regex_stage`` calls ``RegexStageEngine.match_names`` **once per sample**, where the PyO3 + GIL boundary can dominate on short text. ``tests/benchmarks/rust_per_call_cost.json`` records that gap and the ``RUST_REGEX_STAGE_MIN_TEXT_CHARS`` activation floor in ``core/rust_regex_stage.py`` — below that decoded length the detector stays on Python regex with identical verdicts.

**End-to-end scan I/O (#2182):** ``tests/benchmarks/rust_tier_scan_io.json`` (`rust_tier_scan_io_v1`) times a synthetic filesystem target through ``AuditEngine.start_audit()`` at each enforced tier worker cap (Community/Std 2, Pro 4, Pro+ 8). Wall time is dominated by walk/read/detect I/O; Rust backend status is recorded per tier but is not a headline speed upsell on typical cell-sized samples.

**Tier differentiator recommendation (#2182):** keep ``rust_regex_stage`` on **Pro+** for **equivalence / superset** (ADR 0083) and optional long-text margin — **not** as a marketed net-speed tier hook for default short-text workloads. Public performance claims stay scoped to pinned artifacts (isolated ``filter_batch`` vs per-call / scan I/O). See ``tier_differentiator_recommendation`` in ``rust_tier_scan_io.json``.

**cp314t (free-threaded CPython):** the default build is one `cp38-abi3` wheel, which does **not** load on `python3.14t` (`SystemError` on module init), so `rust_regex_stage` reports `rust_extension_missing` there even on Pro+/Enterprise (the pure-Python stage runs, findings are the same). The crate declares `abi3` as a **default Cargo feature** (`rust/boar_fast_filter/Cargo.toml`), so the free-threaded wheel is built from the same manifest, without an edited copy:

```bash
# inside a python3.14t environment (e.g. uv python install 3.14+freethreaded)
cd rust/boar_fast_filter
maturin build --release --no-default-features -i python3.14t -o dist/
# -> boar_fast_filter-0.1.0-cp314-cp314t-manylinux_<glibc>_x86_64.whl
```

Use the wheel with `pip install` in the `3.14t` environment, or mount it on `PYTHONPATH` (for example `/extras`) in front of the image's `/app`. The startup log states the reason when the stage cannot load, with the interpreter tag, for example `rust-regex-stage: inactive, reason=rust_extension_missing (python=cp314t free_threaded=True): boar_fast_filter imports but does not expose RegexStageEngine ... needs a per-interpreter cp314t wheel`. Publishing this wheel in the repo CI wheel matrix and in the image / native packages is tracked in **#2216** (the workflow change is an operator-gated file); until then the wheelhouse hosts hand-built `cp314t` wheels (see `docs/plans/PLAN_WHEELHOUSE_DISTRIBUTION.md`). No speed claim is made here: the gain stays the one scoped in #2182 (equivalence/superset, not speed on short text).

**Encoding boundary (important for malformed-byte files):**

The Rust module operates exclusively on decoded Python strings — it never receives raw bytes. All file-reading and encoding resolution happens on the **Python side** before text is passed into the extension:

- The filesystem connector reads text files with `errors="replace"` (default). Malformed byte sequences become the Unicode replacement character `U+FFFD` (`?`). The file is **not skipped** — it is analyzed with replacement characters in place.
- If you need stricter behavior (e.g., skip files with encoding errors instead of silently replacing bytes), set `targets[].encoding_errors: "strict"` in your config. A `ScanFailure` entry is written to the SQLite audit log for every file where a `UnicodeDecodeError` occurs in strict mode.
- The Rust match path inherits whichever `str` the Python layer produces. If a pattern straddles a replaced byte, it may not match — a known, acceptable trade-off; the Python `re` path still runs on the full replacement-substituted text when that pattern is on fallback.
- For binary or truly undecodable files, the connector records them as `scan_failures` rather than silently excluding them from the audit log.

**Build notes (lab environments):**

Building `boar_fast_filter` requires Rust (`rustup`), `maturin`, and a C linker. On Python 3.13 hosts built without `liblzma-dev`, the `.7z` extra may fail independently of the Rust extension. The Maestro orchestration scripts include a "Dependency Doctor" workflow that auto-detects missing C extensions, attempts OS package manager remediation (`apt install liblzma-dev`, `xbps-install lzma`, etc.), and marks the host with a `7z_UNSUPPORTED` feature flag when the OS library cannot be installed.

**Capable host (build locally) vs constrained host (prebuilt wheel):** `maturin` is a
**dev dependency** (`[dependency-groups].dev` in `pyproject.toml`; added via `uv add --dev maturin`).
Compiling the Rust extension is RAM- and CPU-intensive, so the build path is split by host class:

| Host class | Path | Command |
| ---------- | ---- | ------- |
| **Capable** (≥4 GB RAM, dev/lab/CI host) | Build in place from source | `uv sync` then `uv run maturin develop --release` |
| **Constrained** (<4 GB RAM, e.g. Raspberry Pi 3B) | Install a prebuilt **abi3** wheel — never compile | consume the wheel from the wheel-matrix (#782) |

The extension is **optional at runtime**: when `boar_fast_filter` is absent, the engine falls back to
the pure-Python pre-filter (slower, identical findings). A constrained host that cannot build and has
no matching wheel still runs correctly on the Python path. The cross-host wheel-matrix that produces the
abi3 wheels for constrained hosts is tracked in **#782**.

## Dependencies and security

- **Source of truth:** For the **uv** toolchain, **`pyproject.toml`** is the single source of truth for declared dependencies; **`uv.lock`** pins the resolved tree for reproducible installs (avoids “it worked yesterday” breakage). **pip** and **`requirements.txt`** are derivative (requirements.txt is exported from the lockfile for pip-based environments). Do not edit **`uv.lock`** or **`requirements.txt`** by hand for version changes. When you add, remove, or change a dependency, edit **`pyproject.toml`** only, then run `uv lock` and export.

- **Regenerate lockfile and requirements.txt after any dependency change:**

  ```bash
  # From project root: resolve and lock, then export for pip
  uv lock
  uv export --frozen --no-emit-project -o requirements.txt
  ```

  Commit **pyproject.toml**, **uv.lock**, and **requirements.txt**. The export uses **`--no-emit-project`** so the file is **pip-installable** for uv-less clients: `pip install -r requirements.txt` installs the **pinned, hashed dependency set** (it does **not** install Data Boar itself — add the project with `pip install .` from the repo, or run from source). Earlier exports emitted an editable `-e .` line alongside hashes, which pip rejects in one pass (`--require-hashes`); `--no-emit-project` removes it.

- **Supply-chain posture:** **`uv.lock`** pins versions (and hashes) for reproducible installs; it **does not** replace **`pip-audit`**, Dependabot, or maintainer review for **known CVEs** and supply-chain abuse. See **[SECURITY.md](../SECURITY.md)** (*Lockfile and supply-chain mitigation*).

- **Dependabot / automation:** If a PR (e.g. from Dependabot) suggests updating only `requirements.txt` or `uv.lock`, apply the change to the **source of truth** first: update the corresponding minimum version in **`pyproject.toml`**, then run `uv lock` and `uv export --frozen --no-emit-project -o requirements.txt` and commit all three files. Do not merge a dependency update that only edits `requirements.txt` or `uv.lock`.

- **Check for known CVEs:** Run `uv pip audit` (or `pip audit` if available) before deployment; fix or pin any vulnerable packages.
- See also **Security and compliance** below.

## Man pages

For systems that use the traditional `man` interface, three manual pages are provided:

- **Section 1 (command):** [data_boar.1](data_boar.1) — describes the program, its options, the web API, and curl examples. View with `man data_boar` (or `man lgpd_crawler` if you installed the compatibility symlink).
- **Section 5 (file formats):** [data_boar.5](data_boar.5) — describes the main config file topology and optional files (regex overrides, ML/DL pattern files, learned patterns), with examples. View with `man 5 data_boar` (or `man 5 lgpd_crawler` with compatibility symlink).
- **Section 7 (conventions):** [data_boar.7](data_boar.7) — describes what all commands share: environment variables, how secrets are supplied, and how a variable relates to a config key. View with `man 7 data_boar`.

On Linux/BSD, section 1 is for executable commands; section 5 is for configuration and file format conventions; section 7 is for general conventions. Install the **Data Boar** man pages and, for backward compatibility, optional symlinks so `man lgpd_crawler` also works (see below).

**Install the three pages** (create the target directories first so the copy does not fail if they are missing). Right after creating the directories, run `chmod 755` on them so that all users can access the man pages; depending on your default umask, new directories may otherwise be 750 and only root could traverse them. After copying, run `chmod 644` on the installed files so that all users can read the pages (copied files may otherwise be 640).

```bash
sudo mkdir -p /usr/local/share/man/man1/
sudo mkdir -p /usr/local/share/man/man5/
sudo mkdir -p /usr/local/share/man/man7/
sudo chmod 755 /usr/local/share/man/man1/ /usr/local/share/man/man5/ /usr/local/share/man/man7/
sudo cp docs/data_boar.1 /usr/local/share/man/man1/
sudo cp docs/data_boar.5 /usr/local/share/man/man5/
sudo cp docs/data_boar.7 /usr/local/share/man/man7/
sudo chmod 644 /usr/local/share/man/man1/data_boar.1 /usr/local/share/man/man5/data_boar.5 /usr/local/share/man/man7/data_boar.7
# Optional: compatibility symlink for environments that still invoke `lgpd_crawler`
sudo ln -sf data_boar.1 /usr/local/share/man/man1/lgpd_crawler.1
sudo ln -sf data_boar.5 /usr/local/share/man/man5/lgpd_crawler.5
sudo mandb    # or: sudo makewhatis   # depends on distro
```

After installation, `man data_boar` and `man 5 data_boar` show the command and config formats. If you added the compatibility symlinks, `man lgpd_crawler` and `man 5 lgpd_crawler` show the same pages (legacy command alias).

```bash
man data_boar        # command and options (section 1)
man 5 data_boar      # config and file formats (section 5)
```

When adding new CLI options or API capabilities, update [data_boar.1](data_boar.1); when adding or changing config keys or pattern file formats, update [data_boar.5](data_boar.5) and the root [README](../README.md). For **version bumps** (major.minor.build convention and where to update the version number), see [VERSIONING.md](VERSIONING.md).

## Deploy with Docker

You can run the API as a **single container** (`docker run`), with **Docker Compose**, **Docker Swarm**, or **Kubernetes**. You may either **pull the pre-built image** from Docker Hub or **build from source** after cloning the repo.

### Pre-built image (Docker Hub)

Docker images are available on **Docker Hub** so you can run the application without cloning the repository:

- **Docker Hub:** [hub.docker.com/r/fabioleitao/data_boar](https://hub.docker.com/r/fabioleitao/data_boar) — `fabioleitao/data_boar:latest` and `fabioleitao/data_boar:1.8.1.post2`

The image includes regex + ML + optional DL sensitivity detection; you can set ML/DL training terms in config (see [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) and [deploy/config.example.yaml](../deploy/config.example.yaml)).

Example: run the web API with a local config directory:

```bash
docker pull fabioleitao/data_boar:latest
# Linux: share the host network so the app stays on 127.0.0.1 (no API key).
# Docker Desktop (macOS/Windows) supports --network host only since 4.34 (off by default: Settings > Resources > Network); not tested here — see below.
mkdir -p data && cp deploy/config.example.yaml data/config.yaml
sudo chown -R 65532:65532 data   # the image runs as UID 65532; rootless Podman: podman unshare chown -R 65532:65532 data
docker run -d --network host -e API_HOST=127.0.0.1 -v "$PWD/data:/data" -e CONFIG_PATH=/data/config.yaml fabioleitao/data_boar:latest
# http://127.0.0.1:8088
```

Prepare `/data/config.yaml` from `deploy/config.example.yaml` (see [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md))). You can decide to use this image as an instanced container instead of pulling the code from Git and building locally.

> **Why `--network host` and `API_HOST=127.0.0.1`:** the image sets **`API_HOST=0.0.0.0`**, so a plain `docker run -p 8088:8088` listens on every interface and **refuses to start** (exit 2) unless you require an API key. The recommended default keeps Data Boar on **`127.0.0.1`** with **no key** (see the [loopback-first boundary](deploy/DEPLOY.md#loopback-first-no-key-then-the-key)). `--network host` is best on Linux; on Docker Desktop it is supported only since 4.34 and off by default (Settings > Resources > Network) — not tested here; otherwise publish a port **through the Caddy proxy sidecar** ([deploy/DEPLOY.md](deploy/DEPLOY.md) §3.1). To expose Data Boar on the network instead, require an API key — the full how-to (why, when, generate, configure, use, change, gains/losses) is in [TROUBLESHOOTING_DOCKER_DEPLOYMENT.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md) ([pt-BR](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md)). **Refusal messages, `/data` permissions (UID 65532), and the key** live in the same page. `api.host` in the config wins over `API_HOST`.

> **Tested / not tested (#2692):** tested on Linux + Podman (`--network host` run, `podman-compose`). **Not run:** Docker Engine, Docker Swarm, a real Kubernetes cluster, `podman kube play`, Docker Desktop (macOS/Windows, where `--network host` is off by default and not tested here), Ansible, OpenTofu apply.

> **Docker report output:** `report.output_dir` defaults to `.` (the container working directory). Inside a container that path is **ephemeral** — the Excel/heatmap files vanish when the container stops. Point `report.output_dir` at a **mounted volume** (for example `/data` in the example above) so reports land on the host, **or** retrieve them through the dashboard **Download** button / the `/report` and `/reports/{session_id}` API endpoints.

### Build from source

- **Build:** `docker build -t data_boar:latest .` (or `docker build -t fabioleitao/data_boar:latest .` to push to Docker Hub; see [deploy/DEPLOY.md](deploy/DEPLOY.md)).
- **Run:** Mount config at `/data/config.yaml` (see `deploy/config.example.yaml`). Run on the **host network** with `API_HOST=127.0.0.1` (Linux) or publish through the proxy sidecar on Docker Desktop — see the loopback-first note above.
- **Compose:** `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml up -d` (prepare `./data/config.yaml` first). The committed `deploy/docker-compose.yml` already uses `network_mode: host` and `API_HOST: 127.0.0.1`.
- **Swarm:** `docker stack deploy -c deploy/docker-compose.yml -c deploy/docker-compose.override.yml data-boar-audit`. `docker stack deploy` ignores `network_mode`, so attach the service to the external `host` network instead.
- **Kubernetes:** `kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/deployment.yaml -f deploy/kubernetes/service.yaml` (see [deploy/kubernetes/README.md](../deploy/kubernetes/README.md)).

Full steps (build, push, single container, Compose, Swarm, Kubernetes): **[deploy/DEPLOY.md](deploy/DEPLOY.md)** ([pt-BR](deploy/DEPLOY.pt_BR.md)). For MCP, build and push from source: [DOCKER_SETUP.md](DOCKER_SETUP.md) ([pt-BR](DOCKER_SETUP.pt_BR.md)).

## Governance Lens architecture {#governance-lens-architecture}

Pro-tier **Governance Lens** translates SQLite findings into GRC-oriented control-gap narratives and optional pandoc exports. Pipeline:

```text
findings (SQLite)
    → GovernanceLensGenerator (report/governance_lens.py)
    → ControlGap list + risk_level
    → Jinja2 template (docs/templates/GRC_GOVERNANCE_LENS_REPORT.md.j2)
    → Markdown (+ YAML frontmatter)
    → pandoc (operator-installed) → DOCX / PDF
```

Parallel Excel path: when `governance.enabled: true` and the license allows `governance_lens_pro`, `report/generator.py` adds a **Governance View** worksheet after **Recommendations**.

**Framework map schema:** [`config/governance_framework_map.schema.yaml`](../config/governance_framework_map.schema.yaml) documents the YAML shape (`pattern_name`, optional `target_context`, `frameworks[]` with control titles and recommendations). OSS example entries: `config/governance_framework_map_pro.example.yaml`.

**Extension:** To add or tune framework mappings, edit your licensed `governance_framework_map_pro.yaml` (or the example map in lab) following the schema — each entry maps detector `pattern_name` (wildcards supported) plus optional target context to one or more framework control-gap rows.

**Operator quickstart:** [ops/GOVERNANCE_LENS_QUICKSTART.md](ops/GOVERNANCE_LENS_QUICKSTART.md) ([pt-BR](ops/GOVERNANCE_LENS_QUICKSTART.pt_BR.md)). **Usage:** [USAGE.md](USAGE.md#governance-lens-pro) ([pt-BR](USAGE.pt_BR.md#governance-lens-pro)).

## Compliance frameworks and extensibility

The application explicitly references **LGPD**, **GDPR**, **CCPA**, **HIPAA**, and **GLBA** in built-in patterns and report labels. We provide **sample configuration and config-file examples** (e.g. [regex_overrides.example.yaml](regex_overrides.example.yaml), recommendation overrides in [USAGE.md](USAGE.md)) so you can extend to **UK GDPR**, **PIPEDA**, **POPIA**, **APPI**, **PCI-DSS**, or custom norms without code changes: set **`norm_tag`** in [regex overrides](SENSITIVITY_DETECTION.md#custom-regex-patterns-detecting-new-personalsensitive-values) or custom connectors to any framework label, and use **`report.recommendation_overrides`** in config to tailor recommendation text. We can **assist with tuning** (tailored configs or slight code changes) for further compatibility when you reach out. See **[COMPLIANCE_FRAMEWORKS.md](COMPLIANCE_FRAMEWORKS.md)** ([pt-BR](COMPLIANCE_FRAMEWORKS.pt_BR.md)) for the full list of supported regulations, sample files, and extensibility.

**Enterprise remediation plugins (isolation level 1):** partners implement `RemediationPlugin` (`core/plugins/`) and register it under YAML `remediation:` — see **[PLUGIN_SDK.md](PLUGIN_SDK.md)** ([pt-BR](PLUGIN_SDK.pt_BR.md)). Distinct from **YAML pattern plugins** (custom regex/ML/DL terms via [PLUGIN_AUTHOR_GUIDE.md](PLUGIN_AUTHOR_GUIDE.md) and [ADR-0052](adr/ADR-0052-yaml-plugin-system-centralized-schema.md)).

**Forensic volatility triage (#687):** optional `volatility_class` on pattern plugin items (`HIGH` / `MEDIUM` / `LOW` / `STATIC`, ISO/IEC 27037:2012 §7) is author metadata in `config/plugin_schema.yaml` — not copied onto finding rows. When set, `scan_manifest_*.yaml` lists entries under `plugin_metadata.volatility_triage` (source file, section, pattern id, class). Operator live vs offline checklist and CISO validation posture: [Forensic scan posture](#forensic-scan-posture) and [Tool validation posture (CISO)](#tool-validation-posture-ciso) below. Full primer: [FORENSICS_AND_EVIDENCE_PRIMER.md](primers/FORENSICS_AND_EVIDENCE_PRIMER.md) ([pt-BR](primers/FORENSICS_AND_EVIDENCE_PRIMER.pt_BR.md)).

**Path spellings in `volatility_triage` (#1868):** `collect_plugin_volatility_metadata` (`config/plugin_validator.py`, called from `report/scan_evidence.py`) keys each configured plugin path by **resolved path plus default section**. The first spelling wins, and `source_file` keeps that original string. `regex_overrides_file: patterns.yaml` plus the absolute path of that same file in `regex_overrides_files` yields **one** triage row per annotated pattern. A missing path still forms a stable key (`Path.resolve(strict=False)`); the collector skips paths that are not files. Two keys that assign **different default sections** stay two reads: `patterns_plugin_file` takes sections from the file body (empty default section), `regex_overrides_file` / `regex_overrides_files` use `regex_patterns`, `ml_patterns_file` / `ml_patterns_files` use `ml_patterns`, and `dl_patterns_file` uses `dl_patterns`. A unified document listed on both `patterns_plugin_file` and a legacy key can therefore emit the same annotated pattern twice. A bare YAML list under `patterns_plugin_file` lands in `regex_patterns`, so pairing it with `regex_overrides_*` on the same bytes repeats those rows too. Detector merge and finding rows follow [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) ([pt-BR](SENSITIVITY_DETECTION.pt_BR.md)).

**Audit log PII self-scan (#877):** before `GET /logs` serves an `audit_*.log` attachment, the API runs built-in `DEFAULT_PATTERNS` over the file (`core/log_self_scan.py`). Cleartext shape hits block export (HTTP **422**, category counts only — no matched text) and record an **Audit Trail** finding via `log_audit_trail_finding`. Complements write-time `sanitize_log_text` ([ADR-0036](adr/ADR-0036-exception-and-log-pii-redaction-pipeline.md)).

## Security and compliance

- No raw sampled content is persisted; only metadata (location, pattern, sensitivity, norm tag).
- The web API adds security headers by default (X-Content-Type-Options, X-Frame-Options, Content-Security-Policy, Referrer-Policy, Permissions-Policy, and HSTS when served over HTTPS). See [SECURITY.md](../SECURITY.md).
- **Optional integrity verification (design spec):** runtime hash cross-check of critical artifacts, tinted-state behavior, and audit logging — see [ops/INTEGRITY_CHECK_ALPHA_LOGIC.md](ops/INTEGRITY_CHECK_ALPHA_LOGIC.md) ([pt-BR](ops/INTEGRITY_CHECK_ALPHA_LOGIC.pt_BR.md)).
- Use recent, CVE-patched versions of the interpreter and dependencies (`uv sync` / `pip install -e .`).
- Keep credentials in config files or environment; avoid committing secrets.
- **Behind a reverse proxy (nginx, Traefik, Caddy):** Set `X-Forwarded-Proto: https` for TLS-terminated traffic so HSTS and scheme detection work correctly.
- **Reporting vulnerabilities:** See [SECURITY.md](../SECURITY.md). **Testing:** See [TESTING.md](TESTING.md). **Contributing:** See [CONTRIBUTING.md](../CONTRIBUTING.md).

### Secret redaction in logs and failures

Before a failure detail or an exception text is stored or logged, `sanitize_log_text` / `clean_error` (`core/validation.py`) replace secrets with `***REDACTED***`:

- the user and password part of a connection URL, including a password that contains an unescaped `@`;
- `key=value` and quoted `"key": "value"` pairs for names such as `password`, `pass`, `token`, `api_key` and `client_secret`;
- credential headers (`Authorization`, `Cookie`, `X-API-Key` and similar) and `Bearer` tokens;
- personal data shapes: CPF, CNPJ, email, card number, Brazilian phone and US SSN.

The key lists are closed. A secret under another name, or a very short `Bearer` value, may not be masked, so review a log before you share it.

## Documentation (see also)

**Topic map (minors, jurisdiction hints, child-privacy samples, bridges):** [MAP.md](MAP.md) · [MAP.pt_BR.md](MAP.pt_BR.md). **Full index (all topics, EN and pt-BR):** [README.md](README.md) · [README.pt_BR.md](README.pt_BR.md). **Root intro:** [../README.md](../README.md) · [../README.pt_BR.md](../README.pt_BR.md). **Configuration and API usage:** [USAGE.md](USAGE.md) · [USAGE.pt_BR.md](USAGE.pt_BR.md). **Sensitivity (ML/DL):** [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) · [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md). **Deploy:** [deploy/DEPLOY.md](deploy/DEPLOY.md) · [deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md). **Connectors:** [ADDING_CONNECTORS.md](ADDING_CONNECTORS.md) · [ADDING_CONNECTORS.pt_BR.md](ADDING_CONNECTORS.pt_BR.md). **Compliance:** [COMPLIANCE_FRAMEWORKS.md](COMPLIANCE_FRAMEWORKS.md) · [COMPLIANCE_FRAMEWORKS.pt_BR.md](COMPLIANCE_FRAMEWORKS.pt_BR.md). **Testing, security, contributing:** [TESTING.md](TESTING.md) · [TESTING.pt_BR.md](TESTING.pt_BR.md), [SECURITY.md](../SECURITY.md) · [SECURITY.pt_BR.md](../SECURITY.pt_BR.md), [CONTRIBUTING.md](../CONTRIBUTING.md) · [CONTRIBUTING.pt_BR.md](../CONTRIBUTING.pt_BR.md). **Copyright/trademark:** [COPYRIGHT_AND_TRADEMARK.md](COPYRIGHT_AND_TRADEMARK.md) · [COPYRIGHT_AND_TRADEMARK.pt_BR.md](COPYRIGHT_AND_TRADEMARK.pt_BR.md).

## Topic map (peripheral guides)

For **CISO / DPO / architect** paths that tie posture to concrete config (minors, jurisdiction hints, U.S. child-privacy samples, FELCA positioning), use **[MAP.md](MAP.md)** ([pt-BR](MAP.pt_BR.md)) instead of searching folder-by-folder. It links **[MINOR_DETECTION.md](MINOR_DETECTION.md)** ([pt-BR](MINOR_DETECTION.pt_BR.md)), the **jurisdiction hints** section of **[USAGE.md](USAGE.md)** ([pt-BR](USAGE.pt_BR.md)), **[ADR 0026](adr/ADR-0026-optional-jurisdiction-hints-dpo-facing-heuristic-metadata-only.md)**, **[JURISDICTION_COLLISION_HANDLING.md](JURISDICTION_COLLISION_HANDLING.md)** ([pt-BR](JURISDICTION_COLLISION_HANDLING.pt_BR.md)), **[ADR 0038](adr/ADR-0038-jurisdictional-ambiguity-alert-dont-decide.md)**, and the relevant **COMPLIANCE_FRAMEWORKS** / **compliance-samples** rows in one place.

## Forensic scan posture

Canonical framing (inventory vs *laudo*, hashes vs custody): [FORENSICS_AND_EVIDENCE_PRIMER.md](primers/FORENSICS_AND_EVIDENCE_PRIMER.md). DPO operations pitch: [pitch/PITCH_DPO.md](pitch/PITCH_DPO.md). This section is the **operator / DevSecOps** decision tree: **live** vs **offline** collection has **evidentiary weight**, not only operational convenience. Inspiration (buy official texts; **do not** treat this page as a substitute): [ISO/IEC 27037:2012](https://www.iso.org/standard/44381.html); [NIST SP 800-86](https://csrc.nist.gov/publications/detail/sp/800-86/final).

**`volatility_class` is not auto-set from scan mode.** Shipped field ([#687](https://github.com/DataBoar/data-boar/issues/687), schema [ADR-0052](adr/ADR-0052-yaml-plugin-system-centralized-schema.md)): authors tag **pattern sources** `HIGH` / `MEDIUM` / `LOW` / `STATIC`. The engine does **not** flip the class because a database is online. Use the mapping below in **runbooks**.

### Live scan (source still changing)

The target is **active** while Data Boar reads it (live SQL, NFS/SMB share, running API). Rows, files, and logs can **move between sample and report**. That raises contamination and “what did you actually see?” risk.

- Document **why** a quiesced copy was not used (availability, legal hold not yet in place, production-only replica).
- Treat the work as **HIGH** volatility in the IR order-of-collection story. Align plugin `volatility_class: HIGH` with sources that disappear fast (RAM-adjacent logs, ephemeral containers) — still **metadata on patterns**, not a live-memory collector. Data Boar does **not** image RAM or take a write-blocked disk.
- Require **UTC timestamps**, session id, product version, sampling/timeouts, and `config_scope_hash` on `scan_manifest_*.yaml` (see [REPORTS_AND_COMPLIANCE_OUTPUTS.md](REPORTS_AND_COMPLIANCE_OUTPUTS.md)). Add an **operator note** (ticket, `technician_name`, runbook) for source state. Collection that is live should be **justified in that note**.

### Offline scan (quiesced, export, or archive)

The source is **exported, snapshotted, or otherwise stable** before the session (dump, object-store archive, detached replica). Contamination risk is **lower**; this is the **preferred** posture when the output will enter a legal or ANPD pack.

- Map the runbook to `volatility_class` **LOW** or **STATIC** for those pattern sources. **MEDIUM** fits slower-rotating logs that are not frozen but are not RAM-class either.
- Offline still needs a **read-only** connector and an honest manifest. A copy sitting on disk is **not** a forensic image unless your DFIR process made it one.

### Operator checklist (evidence-ready inventory session)

1. Record **source state** (live vs offline) in scan notes / ticket — the YAML will not infer it for you.
2. If live: document **why offline was not feasible**.
3. Confirm the manifest you keep: generation time (**UTC**), product/version, session id, sampling bounds, **`config_scope_hash`**. Optional tenant/technician fields exist on the session; fill them. Hash algorithm for scope is whatever `report/scan_evidence.py` records today — **not** an exhibit seal ([primer §5](primers/FORENSICS_AND_EVIDENCE_PRIMER.md#5-integrity-and-hash)).
4. **Do not modify** the source as part of the scan. Connectors are **read-only** by design; do not “fix” files on the target while the session runs.
5. **Retain** a copy of `scan_manifest_*.yaml` (and the Excel) in **your** append-only or signed store (WORM, evidence locker). The product writes the files next to the report directory; it does **not** implement WORM itself.

PMO: this checklist is the **scan protocol** you attach to the audit file. CISO: incident-response integration is “inventory first, then DFIR imaging if counsel requires it” — see primer §3 live vs offline.

## Tool validation posture (CISO)

[ISO/IEC 27041](https://www.iso.org/standard/44405.html) is the family document on whether investigative **methods** are adequate and sufficient (catalogue entry; **do not** treat this paragraph as the standard). Data Boar is a **PII discovery / compliance-inventory** engine, not a courtroom imaging suite. Adequacy for **this** job is shown by:

- **[ADR-0007](adr/ADR-0007-synthetic-data-corpus-before-real-data.md):** a **synthetic corpus** is a **mandatory gate** before real production data (known FP/FN, cloaking, minors flags). Lab artefacts stay gitignored; CI never ships the corpus.
- **Open-source behaviour:** detectors, connectors, and report code are **reviewable**. That is **community auditability**, not a paid [NIST CFTT](https://www.nist.gov/itl/ssd/software-quality-group/computer-forensics-tool-testing-program-cftt) certificate ([overview PDF](https://www.nist.gov/system/files/documents/2017/05/09/cftt_overview.pdf)).
- **Defects:** when a scan or report misbehaves, [ADR-0047](adr/ADR-0047-rca-first-defect-investigation-and-fix-discipline.md) requires **root-cause** before the fix — relevant when a tool defect could taint evidence used by DPO or counsel.

### Note for CISO audience

Independent validation and certification are a large part of why commercial forensic workbenches (examples: **FTK**, **Magnet AXIOM**) are expensive. Data Boar’s **open-core** model does **not** claim equivalence with those products or with CFTT-listed imagers. It is a **complementary** path: **transparent code** plus **ADR-0007** synthetic validation, appropriate for **PII inventory and compliance support**. Official *laudo* and disk/RAM acquisition stay with accredited DFIR tools and experts ([ADR-0025](adr/ADR-0025-compliance-positioning-evidence-inventory-not-legal-conclusion-engine.md)).

## T1 PostgreSQL features (posture, storage inventory, RAG detector)

These features ship in epic **#2410** and are described in the design **`docs/desenho/T1.6.md`** and the plan **`docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`**.

**Scan integration:** after each PostgreSQL target finishes column sampling, `SQLConnector` calls `collect_postgres_posture` when `postgres_posture_allowed(config)` is true (Enterprise feature `postgres_exposure_lens`). Results land in `data_source_inventory`, the audit inventory protocol `postgresql_posture`, and the Excel worksheet **PostgreSQL exposure** — no separate YAML toggle beyond licensing / effective tier.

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

### PostgreSQL variants (Redshift, Citus)

Set `variant` on a `postgresql` target:

```yaml
targets:
  - name: warehouse
    type: database
    driver: postgresql
    variant: redshift   # or: citus
```

`variant: redshift` and `variant: citus` both sample with `LIMIT` only. `SQLConnector._effective_sampling_dialect()` turns the key into the sampling dialect. Only the sampling changes: the SQLAlchemy driver stays `postgresql`, and `SET LOCAL statement_timeout` still applies on the pooled connection. There is no separate license gate for this key.

### pgvector columns are not sampled

Columns with `udt_name = 'vector'` are not sampled and produce no finding. If the type cannot be read from the catalog, the column is not skipped, unless its declared type is `vector`. An embedding is a list of numbers, not text, so sampling it would spend scan budget with nothing to detect. The check is `SQLConnector.skip_column_for_sampling()`; there is no YAML key and no separate license gate. After discovery, `_enrich_postgresql_udt_names()` reads `udt_name` from `information_schema.columns`, because SQLAlchemy may report a pgvector column with no type. If that query fails, discovery goes on without it.

### Vector exposure probe wiring (issue #2488)

Module: `core/vector_exposure_probe.py`. Config: `config/loader.py` → `normalize_config` → `vector_probe` (`enabled`, `embedding_url`, `max_sample_rows`, `time_budget_seconds`).

**Scan path:** `AuditEngine` injects `_vector_probe` into the SQL target config (`core/engine.py`). After `SQLConnector` persists column findings, `_save_postgres_posture` calls `collect_postgres_posture(..., vector_probe=..., database_findings=get_findings()[0], target_name=...)`. `_run_rag` runs the RAG detector, then `enrich_rag_tables_for_posture` when `enabled` is true.

**Report path:** `report/generator.py` → `_postgres_posture_rows` adds Excel columns *Derived from PII*, *V2 score*, *V2 rows sampled*, *V2 nearest row ids* on `Kind: rag_table` rows only.

V2 runs only when `embedding_url` resolves to a client (today: `stub://<dim>` for tests/demo). Failures are per‑table (`vector_probe_v2_status`) and do not abort posture collection.

## License and copyright

See [LICENSE](../LICENSE). Project and copyright notice: [NOTICE](../NOTICE). For making copyright and trademark official (registration, registries): [COPYRIGHT_AND_TRADEMARK.md](COPYRIGHT_AND_TRADEMARK.md) ([pt-BR](COPYRIGHT_AND_TRADEMARK.pt_BR.md)).

**Related guides:** [Quickstart](../QUICKSTART.md).
