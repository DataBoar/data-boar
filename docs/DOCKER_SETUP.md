# Docker Setup: MCP, Build, Push, Deploy

**Português (Brasil):** [DOCKER_SETUP.pt_BR.md](DOCKER_SETUP.pt_BR.md)

Run these steps in a terminal where **Docker** is available (e.g. PowerShell or CMD after starting Docker Desktop).

**Pre-built image:** The application is published on Docker Hub as `fabioleitao/data_boar:latest` ([hub.docker.com/r/fabioleitao/data_boar](https://hub.docker.com/r/fabioleitao/data_boar)). You can `docker pull` and run that image instead of building from source (see [README](../README.md) and [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md))). The image includes the latest features (hybrid regex + ML + optional DL sensitivity detection; configurable ML/DL training terms via `ml_patterns_file`, `dl_patterns_file`, or `sensitivity_detection` in config — see [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md)).

## Data persistence (`/data` volume)

The default image sets **`CONFIG_PATH=/data/config.yaml`**. Session **SQLite**, **Excel reports**, and **heatmaps** are written to the paths in that configuration, and relative paths are resolved against the process working directory (**`/app`** in the image, not the config file's folder). To keep them in the mounted volume, set `sqlite_path` and `report.output_dir` to absolute paths under `/data` (as in `deploy/config.example.yaml`). Audit logs under `api.audit_logs.directory` are the exception: a relative value resolves against the config file's folder. Without that key, audit logs go to the working directory (`/app`). **Without a bind mount**, those files live in the container layer and are **lost** when the container is removed. Always use **`-v <host_dir>:/data`** with the same host directory for config and outputs (the examples below use `${PWD}/data:/data`). Compose overrides should mount the same host path — see [deploy/DEPLOY.md](deploy/DEPLOY.md).

**Upgrading your local image:** To refresh Docker Desktop with the current version from the repository, pull the image and restart your container(s):

```powershell
# Docker Desktop supports --network host only since 4.34 (off by default: Settings > Resources > Network); not tested here. Otherwise run the proxy sidecar (no API key).
# Save compose.yaml from deploy/DEPLOY.md section 3.1 in this folder, then:
docker compose -f compose.yaml pull
docker compose -f compose.yaml up -d
# http://127.0.0.1:8080
```

**Not tested** on Docker Desktop. On **Linux**, run the single container on the host network instead (no API key):

```bash
docker pull fabioleitao/data_boar:latest
docker rm -f data-boar-audit
docker run -d --name data-boar-audit --network host -e API_HOST=127.0.0.1 -v "${PWD}/data:/data" -e CONFIG_PATH=/data/config.yaml fabioleitao/data_boar:latest
```

Repeat this whenever you want to pick up a new version pushed to Docker Hub (e.g. after releases or updates to the repo).

**Loopback first (no key), then the key:** the image sets **`API_HOST=0.0.0.0`**, so `docker run -p 8088:8088` listens on every interface and **refuses to start** (exit 2) unless you require an API key. Keep Data Boar on **`127.0.0.1`** with **no key** by sharing the host network (`--network host`, best on Linux) and setting `API_HOST=127.0.0.1`. On Docker Desktop (macOS/Windows) `--network host` is supported only since 4.34 and is off by default (Settings > Resources > Network) — not tested here; otherwise publish the port through the Caddy proxy sidecar ([deploy/DEPLOY.md](deploy/DEPLOY.md) §3.1). To expose Data Boar on the network instead, require an API key — the full how-to and every literal refusal message are in [TROUBLESHOOTING_DOCKER_DEPLOYMENT.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md) ([pt-BR](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md)). **Refusal messages, `/data` permissions (UID 65532: `sudo chown -R 65532:65532 data`; rootless Podman `podman unshare chown -R 65532:65532 data`), and the key** live in the same page. `api.host` in the config wins over `API_HOST`.

## Extras and pool licensing (`/extras` + `DATA_BOAR_MACHINE_SEED`)

The published image is **lean on purpose**: it installs only the **base SQL groups** from `pyproject.toml` — **`sql-community`**, **`mssql`** (pymssql), and **`oracle`**. It does **not** ship all optional extras (no fat image, no image matrix, no `FROM` our image + rebuild for each customer pack). ODBC SQL Server uses the **`mssql-pyodbc`** extra (mount at `/extras` when needed — #1588).

| In the image (base) | Via runtime mount |
| ------------------- | ----------------- |
| `sql-community`, `mssql`, `oracle` (and their packages) | `nosql`, `shares`, `mssql-pyodbc`, `mssql-pymssql` (alias), `compressed`, `dataformats`, `richmedia`, `dl`, `bigdata`, `grc-dashboard`, … |

**Runtime extension (no shell, no pip in the image):**

1. Build the ABI-compatible wheel pack with the repository script (it reads the extra from `[project.optional-dependencies]` in `pyproject.toml`):

   ```bash
   python3 scripts/build_extras_pack.py --extra nosql --out ./extras-pack
   ```

   The image Python is **cp314t** (free-threaded 3.14), so the script resolves wheels with `--python-version 3.14 --implementation cp --abi cp314t`, checks every `WHEEL` tag and writes `extras-pack.json` with the inventory. A pack with GIL-on or wrong-minor wheels is refused before it is mounted. For `nosql` the packages are **`pymongo`** (MongoDB) and **`redis`** (Redis), plus **`dnspython`**, which `pymongo` needs. Versions and wheel hashes come from `uv.lock`, and pip runs with `--require-hashes`. The script normalizes permissions (dirs `0755`, files `0644`, executables stay executable) so the image user **UID 65532** can read the pack even when the host has umask `007`; a pack mounted from elsewhere must also be readable by that UID.
2. Mount read-only: `-v /path/to/extras-pack:/extras:ro` (nonroot uid **65532**; no `--user 0`).
3. The image sets **`PYTHONPATH=/extras:/app`** (`/extras` first, then `/app`) and **`VOLUME ["/extras"]`**.

## Scanning MongoDB and Redis with the `nosql` pack (#2518)

Config example (`config.yaml` — the pack only supplies the connectors):

```yaml
targets:
  - name: Redis cache
    type: database
    driver: redis
    host: redis
    port: 6379
    allow_private_networks: true  # lab/private network opt-in (#832)
  - name: MongoDB customers
    type: database
    driver: mongodb
    host: mongodb
    port: 27017
    database: customers
    allow_private_networks: true
```

**Docker / podman run** (both runtimes use the same mount syntax):

```bash
python3 scripts/build_extras_pack.py --extra nosql --out ./extras-pack
mkdir -p data && cp config.yaml data/ && chmod 644 data/config.yaml
# The image user (UID 65532) writes the results to ./data:
sudo chown 65532:65532 data
# The network where the hosts of your targets resolve:
docker run --rm --network my-network \
  -v "$PWD/extras-pack:/extras:ro" -v "$PWD/data:/data" \
  fabioleitao/data_boar:latest main.py --config /data/config.yaml
# podman: no chown before it, the U option does it:
podman run --rm --network my-network \
  -v "$PWD/extras-pack:/extras:ro" -v "$PWD/data:/data:U" \
  fabioleitao/data_boar:latest main.py --config /data/config.yaml
```

This runs one scan and ends. In `config.yaml`, set `sqlite_path: /data/audit_results.db` and `report.output_dir: /data`, so the results stay in `./data`.

**Docker Swarm stack:** build the pack on each node (or on shared storage), then deploy the base stack with the override in [deploy/docker-compose.extras-nosql.example.yml](../deploy/docker-compose.extras-nosql.example.yml):

```bash
docker stack deploy -c deploy/docker-compose.yml \
  -c deploy/docker-compose.extras-nosql.example.yml data-boar-audit
```

**Kubernetes:** the same pack is mounted read-only at `/extras` with a `hostPath` volume — full example in [deploy/kubernetes/extras-nosql.example.yaml](../deploy/kubernetes/extras-nosql.example.yaml); fill in `targets` in `deploy/kubernetes/configmap.yaml` (it ships empty, so nothing is scanned) and put the pack at `/srv/data-boar/extras-pack` on each node that can host the pod. Then `kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/extras-nosql.example.yaml`, and start the scan with `kubectl exec deploy/data-boar-nosql -- python main.py --config /data/config.yaml`. Without a cluster, `podman play kube` can play that Kubernetes YAML locally with `--configmap`.

After mounting, confirm with `python main.py --check-extras` inside the container: the `nosql` row shows origin `/extras`. See also [deploy/README.md](../deploy/README.md).

**Diagnose first:** `python main.py --check-extras` (or the same flag as container entrypoint override) lists each extra × status × origin (image vs `/extras`). Post-build smoke (`scripts/docker/docker-image-smoke.sh`) **fails** if any extra marked `in_artifact: true` in `EXTRAS_MANIFEST.json` cannot import.

**ABI mismatch:** a pack built for the wrong CPython minor/variant fails **loud at startup** (fail-closed), not as a silent missing connector.

**`DATA_BOAR_MACHINE_SEED`:** declared on the image (empty by default). Set a stable secret for **Enterprise** container pools so fingerprint does not change every `docker run`. Leave empty for **Pro / Pro+** machine-count binding (hostname-derived). See [LICENSING_SPEC.md](LICENSING_SPEC.md).

Related GitHub issues: **#1400**, **#1401**, **#1399**, **#1402**, **#1409**.

## Free-threaded image and license GIL gate

The **Dockerfile** (Hub `:latest` after the next image publish) installs **CPython 3.14 free-threaded** (`python3.14t`, ABI **cp314t**). There is **no** second GIL-on image.

**What does not change:** detector recall vs the previous GIL image (same findings on the same corpus). Worker **ceiling** is still the license tier (`core/engine.py`).

**What does change:** CPU floor is **x86-64-v2+** (not 2009 `popcnt=0` Celeron). SQLAlchemy ships **pure-Python** (`DISABLE_SQLALCHEMY_CEXT=1`) so a C extension cannot re-enable the GIL. Do **not** set `PYTHON_GIL=0` to keep a C ext.

**License gate (container ENTRYPOINT):** Distroless has no shell. The image runs `python3.14t -m core.licensing.gil_container_gate`, which resolves the same tier as `get_runtime_tier_for_features` and **`execve`s** a new interpreter with **`PYTHON_GIL=1`** unless the tier is **exactly Enterprise**. OPEN, Community, Std, Pro, Pro+, and **Partner** all get the GIL. Lab: `licensing.mode: open` plus `licensing.effective_tier: enterprise` to exercise no-GIL. HEALTHCHECK does **not** go through this gate.

**Non-Enterprise CMD/args (fail-closed):** Compose/K8s `args` that would ignore `PYTHON_GIL` are **stripped** before `execve`: `-X gil=*`, `-Xgil=*`, `-E`, `-I`, and clustered shorts such as `-EI` (`-s` is kept). Tokens after `--` are **not** stripped. **Enterprise** keeps those flags. Unreadable or missing YAML → **GIL on** (empty config is lab **OPEN**, not Enterprise; `resolve_tier` exceptions → **Community**). `DATA_BOAR_CONTAINER_PYTHON` is **ignored** unless it is exactly `/usr/local/bin/python3.14t` (no env-controlled interpreter swap). Code: `core/licensing/gil_container_gate.py`. Pitfalls: [TROUBLESHOOTING_DOCKER_DEPLOYMENT.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md) §8.

**Image size:** the published layer uses the same `collect-runtime-rootfs.sh` + distroless path as the previous ~309 MB Hub image. A **1.25 GB** local tree was unpruned builder leftover — not the intended Hub blob. Measure compressed size at the next publish; explain any remaining delta there.

**Inspect the interpreter without the gate:** `docker run --rm --entrypoint /usr/local/bin/python3.14t IMAGE -c 'import sys; print(sys._is_gil_enabled())'`.

---

## 1. Connect Cursor to Docker Desktop MCP

### Option A – Docker Desktop built-in MCP (if available)

1. Open **Docker Desktop** → **Settings** → **Features in development** (or **Beta**).
1. Enable **MCP** / **MCP Toolkit** if present.
1. Note the MCP endpoint (e.g. `npipe://...` on Windows).
1. In **Cursor** → **Settings** → **MCP** → **Add server**:
   - Name: `docker`
   - Command / URL: use the endpoint from Docker Desktop (or `docker-mcp` if it provides a CLI).

### Option B – Cursor MCP installer

```powershell
npm install -g @cursor/mcp-installer
cursor-mcp init
cursor-mcp install docker
cursor-mcp list
```

Then add the Docker MCP server in Cursor Settings → MCP using the path shown by `cursor-mcp list`.

### Option C – Manual Docker MCP

If you use a community Docker MCP (e.g. `cursor-docker-mcp`), add it in Cursor Settings → MCP with the server's command/args.

### Docker Hub MCP (recommended for pre-push checks, no manual browsing)

If you already created a dedicated Docker Hub **Personal Access Token (PAT)** (with an expiry like 90 days), a **Docker Hub** MCP can be used for fast checks such as:

- which **namespaces** you can access,
- whether a **repository** exists,
- which **tags** exist (and which architectures/OS they cover),
- tag metadata (digest, last pushed, etc.).

This is useful for token-aware operator workflows (fewer clicks, less copy/paste): before pushing, confirm the expected tag isn’t already present; after pushing, validate it showed up.

**Security notes:**

- Do **not** store PATs in tracked files (`docs/`, `scripts/`, versioned `.env`). Use the MCP **secrets storage** (Cursor/Docker Desktop) or local environment variables.
- Rotate PATs on the agreed cadence (e.g. 90 days) and keep scope minimal.
- **Recommended least privilege:** `read/write` is usually enough for checks and publishing; avoid `delete` (as you did) to reduce accidental deletion risk.

If you’re using Docker’s MCP catalog, the server is commonly named **`dockerhub`** and typically requires:

- `dockerhub.username` (public, e.g. your Docker Hub username)
- secret `dockerhub.pat_token` (the PAT — **never** commit)

**Secret format:** in some integrations, `dockerhub.pat_token` must be provided as `namespace:PAT` (e.g. `fabioleitao:<pat>`). If a namespace check fails with “missing part #2”, it’s a strong sign the MCP only received one of the two parts.

---

## 2. Build the image (web API mode)

The Dockerfile uses a multi-stage build (minimal runtime image; build tools only in the builder stage). From the **project root**:

```powershell
cd c:\Users\<username>\Documents\dev\data-boar

docker build -t data_boar:latest .
```

Default: web API + frontend. CLI remains available via `--entrypoint` override (see [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md))).

---

## 3. Tag and push to Docker Hub (fabioleitao)

Use your Docker Hub credentials (username `fabioleitao` and password or Access Token).

```powershell
# Tag for Docker Hub
docker tag data_boar:latest fabioleitao/data_boar:latest

# Log in (use your Docker Hub username and Access Token as password)
docker login
# Username: fabioleitao
# Password: <your password or Access Token>

# Push
docker push fabioleitao/data_boar:latest
```

Optional: push a version tag. Replace `<version>` with the version you are releasing, never one that is already published:

```powershell
docker tag data_boar:latest fabioleitao/data_boar:<version>
docker push fabioleitao/data_boar:<version>
```

Non-interactive login with token:

```powershell
echo YOUR_ACCESS_TOKEN | docker login -u fabioleitao --password-stdin
docker push fabioleitao/data_boar:latest
```

---

## 4. Deploy a local container (web API)

Config is in `data/config.yaml`. Run:

```powershell
cd c:\Users\<username>\Documents\dev\data-boar

# Docker Desktop supports --network host only since 4.34 (off by default: Settings > Resources > Network); not tested here. Otherwise run the proxy sidecar (no API key).
# Save compose.yaml from deploy/DEPLOY.md section 3.1 in this folder
# (set image: data_boar:latest in it to run your local build), then:
docker compose -f compose.yaml up -d
# http://127.0.0.1:8080
```

**Not tested** on Docker Desktop.

On **Linux**, the single container on the host network is enough (no API key):

```bash
docker run -d --name data-boar-audit --network host -e API_HOST=127.0.0.1 -v "$(pwd)/data:/data" -e CONFIG_PATH=/data/config.yaml data_boar:latest
```

With Compose on Linux, see [deploy/DEPLOY.md](deploy/DEPLOY.md) §4 (ensure `./data/config.yaml` exists; the override mounts `./data` at `/data`).

For **Docker Swarm** or **Kubernetes**, see [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md)).

---

## 5. Access

The URLs below are for the Linux single container (port **8088**). With the proxy sidecar (Docker Desktop), use port **8080**.

- **Dashboard:** <http://localhost:8088/>
- **API docs:** <http://localhost:8088/docs>
- **Health:** <http://localhost:8088/health> (image `HEALTHCHECK` probes this URL on loopback; distroless has no shell, so the instruction is JSON exec form)

---

## 6. Stop and remove

Single container (Linux):

```bash
docker stop data-boar-audit
docker rm data-boar-audit
```

Proxy sidecar (Docker Desktop):

```powershell
docker compose -f compose.yaml down
```

Or with Compose: `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml down`

---

## 7. Local smoke tests: container hygiene (keep it small)

Repeated `docker run` / `docker build` during smoke tests or homelab checks can leave **many stopped containers** on Docker Desktop. That complicates ports, volumes, and knowing which image is “current.”

## Policy (project convention)

1. Prefer **one** primary local container (e.g. `--name data-boar-audit`) or **one** Compose stack.
1. Allow **at most two** named containers **only when** you need an explicit **A/B** (e.g. `fabioleitao/data_boar:latest` vs a locally built `data_boar:lab`). Use clear names; avoid ad-hoc unnamed containers.
1. When a throwaway test is done, **stop and remove** extras: `docker rm -f <name>` (after confirming you do not need that instance).

## List likely leftovers

```powershell
docker ps -a --filter "name=data-boar"
```

1. **Image tags (avoid sprawl):** You do **not** need a **new tag for every smoke run** (e.g. `data_boar:smoke-post93`, `data_boar:smoke-xyz`). Each extra tag makes it harder to see what matters and can leave **many large layer stacks** referenced until you prune. Prefer **one mutable local tag** you **overwrite** on each build, e.g. **`docker build -t data_boar:lab .`** — same name as [HOMELAB_VALIDATION.md](ops/HOMELAB_VALIDATION.md) step 1.3. Only add a **second** tag when you truly need A/B (e.g. `data_boar:lab-a` vs `data_boar:lab-b`, or Hub `fabioleitao/data_boar:latest` **pulled** vs local `data_boar:lab`).
1. **Disk / retention:** After smoke, keep roughly **two** useful image lines locally (e.g. Hub **`latest`** + **`data_boar:lab`**, or latest + one older semver). **Remove** stale smoke tags and run **`docker image prune`** / **`docker builder prune`** as needed — see [BRANCH_AND_DOCKER_CLEANUP.md](ops/BRANCH_AND_DOCKER_CLEANUP.md) §4.

1. **Automation (Windows):** From repo root, **`.\scripts\docker-hub-pull.ps1`** (pull Hub `latest` + semver + previous patch), **`.\scripts\docker-lab-build.ps1`** (build **`data_boar:lab`**, optional **`lab-prev`** / **`smoke`**), **`.\scripts\docker-prune-local.ps1 -WhatIf`** then without `-WhatIf` to drop extra tags. Details: [scripts/docker/README.md](../scripts/docker/README.md).

Agent/automation guidance for this workflow lives in **`.cursor/rules/docker-local-smoke-cleanup.mdc`** and **`.cursor/skills/docker-smoke-container-hygiene/SKILL.md`** (optional for contributors using Cursor).

See also: [HOMELAB_VALIDATION.md](ops/HOMELAB_VALIDATION.md) (lab baseline uses `docker run --rm` where possible).

**Related guides:** [Quickstart](../QUICKSTART.md) · [Technical guide](TECH_GUIDE.md) · [Usage](USAGE.md).
