# Deploy folder

This folder contains **deploy-time assets** (Compose files, Kubernetes manifests, config examples). The **deploy documentation** has been centralized under `docs/`:

- **Deploy guide (English):** [docs/deploy/DEPLOY.md](../docs/deploy/DEPLOY.md)
- **Guia de implantação (Português):** [docs/deploy/DEPLOY.pt_BR.md](../docs/deploy/DEPLOY.pt_BR.md)

Container image and optional extras:

- **Extras in the image:** `sql-community`, `mssql`, `oracle` (the same set as `IMAGE_BASE_EXTRAS`). Nothing to install with pipx or pip inside the image.
- **Another extra** (for example `nosql` or `shares`): mount an ABI-compatible wheel pack read-only at `/extras`, without rebuilding — see [DOCKER_SETUP.md — Extras and pool licensing](../docs/DOCKER_SETUP.md) ([pt-BR](../docs/DOCKER_SETUP.pt_BR.md)); then confirm with `python main.py --check-extras` inside the container.

### `nosql` pack: MongoDB and Redis (#2518)

The published image stays **lean**: `pymongo` and `redis` are **not** in the image. Build the ABI-compatible pack (`cp314t`, the image Python) with the repo script and mount it at `/extras:ro`. The script leaves dirs `0755` / files `0644`, so the pack is readable by the image user **UID 65532** even with host umask `007`; packs from shared storage must be readable by that UID too:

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

- **Swarm stack:** build the pack on each node (or shared storage) and deploy with `docker stack deploy -c deploy/docker-compose.yml -c deploy/docker-compose.extras-nosql.example.yml data-boar-audit` — see [docker-compose.extras-nosql.example.yml](docker-compose.extras-nosql.example.yml).
- **Kubernetes:** fill in `targets` in `deploy/kubernetes/configmap.yaml` (it ships empty, so nothing is scanned) and put the pack at `/srv/data-boar/extras-pack` on each node that can host the pod. Then `kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/extras-nosql.example.yaml`, and start the scan with `kubectl exec deploy/data-boar-nosql -- python main.py --config /data/config.yaml`. The Deployment mounts the pack read-only at `/extras` via `hostPath` ([extras-nosql.example.yaml](kubernetes/extras-nosql.example.yaml)); without a cluster, `podman play kube --configmap deploy/kubernetes/configmap.yaml deploy/kubernetes/extras-nosql.example.yaml` plays the same Kubernetes YAML locally.
- Config `targets` for `driver: redis` and `driver: mongodb`, plus the full step-by-step, are in [DOCKER_SETUP.md — Scanning MongoDB and Redis with the nosql pack](../docs/DOCKER_SETUP.md) ([pt-BR](../docs/DOCKER_SETUP.pt_BR.md)).

Contents of this folder:

- `config.example.yaml` — Example config; copy to `/data/config.yaml` (or `./data/config.yaml` for bind mount).
- `docker-compose.yml` — Docker Compose stack (web API + frontend).
- `docker-compose.override.example.yml` — Example override for bind-mounting `./data`; copy to `docker-compose.override.yml`.
- `kubernetes/` — Kubernetes manifests (Deployment, Service, ConfigMap) and optional examples (NetworkPolicy, PDB).
- `ansible/` — Ansible playbooks for Debian/Ubuntu hosts (Docker Compose stack or full install); see `ansible/README.md`.
- `opentofu/` — OpenTofu/Terraform module for container runtime, ports, and volumes (application config via Ansible).
- `lab-smoke-stack/` — Docker Compose bundle for LAN-only multi-DB lab smoke tests (PostgreSQL, MariaDB, optional MongoDB).
- `compat-matrix-config-ref/` — Comparable post-GA config harness across OS corners (files + lab-smoke DBs); see `compat-matrix-config-ref/README.md` (#1368).
- `samples/` — Tracked starter configs for evaluators (LGPD starter YAML and scope-import pointers); see `samples/README.md`.

All paths in the deploy guides assume you run commands from the **repository root** or from this folder as indicated.
