# Optional extras

**Português (Brasil):** [PACKAGING_EXTRAS.pt_BR.md](PACKAGING_EXTRAS.pt_BR.md)

## PyPI / pipx extras catalog

`pipx install data-boar` (or `pip install data-boar`) installs the core only. Each database, share or special file format below needs its **extra**. Pick the extras for the targets in your `config.yaml`, install them with the commands under the table, then confirm with `data-boar --check-extras`.

<!-- extras-catalog:begin -->

| Extra | Enables | System dependency | License |
|---|---|---|---|
| `postgres` | PostgreSQL targets (`driver: postgresql`) | none | open-core |
| `mysql` | MySQL targets (`driver: mysql`) | none | open-core |
| `mariadb` | MariaDB targets with the native driver (`driver: mariadb`) | Linux and macOS: MariaDB Connector/C and a C compiler (no Linux wheel on PyPI) | open-core |
| `mssql` | SQL Server targets with pymssql (`driver: mssql`, `mssql+pymssql`) | none on Linux x86_64 | commercial |
| `mssql-pymssql` | Same as `mssql` (alias) | none on Linux x86_64 | commercial |
| `mssql-pyodbc` | SQL Server targets over ODBC (`driver: mssql+pyodbc`) | unixODBC (`libodbc.so.2`) on Linux; to connect, a SQL Server ODBC driver (not tested here) | commercial |
| `oracle` | Oracle targets (`driver: oracle`, thin mode) | none | commercial |
| `sql-community` | Bundle: `postgres`, `mysql`, `mariadb` | as `mariadb` | open-core |
| `sql-all` | Bundle: every SQL driver above | as `mariadb` and `mssql-pyodbc` | commercial |
| `nosql` | MongoDB and Redis targets (`driver: mongodb`, `redis`) | none | open-core |
| `bigdata` | Snowflake targets (`driver: snowflake`) | none | commercial |
| `shares` | SMB/CIFS and WebDAV shares, SharePoint with NTLM | none | commercial |
| `compressed` | `.7z` archives | none | open-core |
| `dl` | Deep-learning detection backend (sentence-transformers) | none | open-core |
| `detection-fuzzy` | Fuzzy column-name matching (`sensitivity_detection.fuzzy_column_match`) | none | open-core |
| `richmedia` | Image OCR and audio/video/HEIC metadata | OCR: the `tesseract` program | commercial |
| `dataformats` | Parquet, Avro and DBF files | none | commercial |
| `legacy-doc` | Body text of `.doc` files (mammoth; binary Word 97-2003 often stays empty) | none | open-core |
| `grc-dashboard` | GRC dashboard (Streamlit) | the `git` program (GitPython) | open-core |
| `otel` | OpenTelemetry export (traces, metrics, logs) | none | open-core |

<!-- extras-catalog:end -->

System dependencies were measured on Linux x86_64 with Python 3.12 (`python:3.12-slim`, no system package added). Windows and macOS were not measured, except where a cell says so.

Installing an extra never requires a license. `commercial` means the feature it enables needs a commercial license when `licensing.mode: enforced`.

`pipx install data-boar` with no extra installs **no** SQL driver: the core reads files and SQLite only.

Commands (double quotes work in bash, zsh, PowerShell and `cmd.exe`):

- New install with two extras: `pipx install "data-boar[postgres,shares]"`
- Already installed with pipx, add one: `pipx inject data-boar "data-boar[otel]"`
- Your own virtualenv: `pip install "data-boar[postgres]"`
- Check what is installed: `data-boar --check-extras` (also after `pipx upgrade data-boar`)

**`mariadb`, `sql-community` and `sql-all` on Linux and macOS:** they need the MariaDB Connector/C and a C compiler, because PyPI has no Linux wheel for `mariadb`. For PostgreSQL and MySQL without compiling anything, use `"data-boar[postgres,mysql]"`.

**Rust accelerator:** `boar_fast_filter` is a Pro+ feature. It is **not** an extra and does **not** come from PyPI; without it the scan continues on the Python regex path (fail-soft: a warning is logged, and `--prefilter-status` reports `rust_extension_missing`). Distribution channel and terms: see [#2185](https://github.com/DataBoar/data-boar/issues/2185).

**`[noavx]` is not a PyPI extra:** it is the wheelhouse channel for older CPUs ([#929](https://github.com/DataBoar/data-boar/issues/929)).

## Native packages (RPM/DEB, embedded Python)

### Summary

Documentation of the supported recipe for optional extras when installing Data Boar via native packages (.rpm, .deb, .apk, .pkg.tar.zst). The native package contains only the core Python embedding; optional extras require a venv with `--system-site-packages` over the embedded Python.

### Supported Recipe

The documented approach is to create a venv over the embedded Python and install extras there:

```bash
# Create venv with system site packages over the embedded Python
python3 -m venv --system-site-packages ~/databoar-xvenv

# Activate the venv
source ~/databoar-xvenv/bin/activate

# Install Data Boar extras with documented status
pip install "data-boar[nosql]"       # installs pymongo, redis
pip install "data-boar[dataformats]" # installs pyarrow, fastavro, dbfread
pip install "data-boar[compressed]"  # may fail: brotli build dependency
pip install "data-boar[dl]"          # may fail: safetensors, Rust build

# Run Data Boar from the venv
data-boar scan
```

### Extra × Status Table (Evidence from AlmaLinux 9.8, data-boar-1.8.0.x86_64.rpm)

| Extra | Result in venv | System Dependencies |
|---|---|---|
| `nosql` (pymongo 4.19.0, redis 8.1.0) | ✅ Installs and imports | — |
| `dataformats` (pyarrow 26.0.1, fastavro 1.13.1, dbfread 2.0.7) | ✅ Installs and imports | — |
| `mssql` (pymssql 2.3.13) | ✅ Installs, ❌ import fails | `libsybdb.so.5` (FreeTDS library; dnf/EPEL not tested) |
| `compressed` (py7zr) | ❌ Fails | `brotli` fails in source build (no cp314t wheel; no gcc/cmake in VM) |
| `dl` (sentence-transformers) | ❌ Fails | `safetensors` fails in source build (no Rust in VM) |

**Not tested**: `richmedia`, `shares`, `detection-fuzzy`, `bigdata`

### System Dependencies by Extra

| Extra | System Dependency | Install Method |
|---|---|---|
| `mssql` | FreeTDS (`libsybdb.so.5`) | dnf/EPEL or source compile |
| `compressed` | brotli development | gcc/cmake for source build, or prebuilt wheel |
| `dl` | Rust toolchain | `dnf install rust` or build from source |

### Format Coverage

Currently documented and tested on: **AlmaLinux 9.8 (RPM format)**

Not yet tested: `.deb` (Debian/Ubuntu), `.apk` (Alpine), `.pkg.tar.zst` (Arch)

**Decision required** (see PLAN_PACKAGING_EXTRAS.md): Publish subpackages as release assets, maintain venv-only recipe, or both. Strategy for `compressed` and `dl` extras (cp314t wheels or document compiler prerequisite).

### Running Scans from the Venv

To confirm a scan uses the venv modules (not just import works):

```bash
# Activate venv
source ~/databoar-xvenv/bin/activate

# Verify modules are importable
python -c "import pymongo; import pyarrow; import py7zr"  # check each extra

# Run Data Boar scan
data-boar scan -- --demo
```

Record the exact command used and verify the scan picks up the extra modules.
