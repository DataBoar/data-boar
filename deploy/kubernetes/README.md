# Kubernetes: Web API and frontend (default)

These manifests run the **image default**: web API and frontend. No `command`/`args` override. The app listens on the pod's `127.0.0.1:8088` and a Caddy sidecar publishes it on port **8080**. **Not tested** on a real cluster.

> **Warning:** port 8080 has **no password and no API key**. Anyone who can reach the Service sees the findings and can start scans. No password is added here by design: authentication is left to the product: optional RBAC (Pro+) and WebAuthn exist but these manifests do not enable them, and SSO/OIDC is not available yet ([#2211](https://github.com/DataBoar/data-boar/issues/2211)). Share it only on a network you trust.

## Prerequisites

- **Image:** Edit `deployment.yaml` and set `containers[0].image` to your image (e.g. `fabioleitao/data_boar:latest` or `ghcr.io/fabioleitao/data_boar:latest`).
- **Config:** The provided ConfigMap supplies a minimal `config.yaml`. Replace or extend it for production (e.g. Secret or external config). Config is mounted at `/data/config.yaml`.

## Security (Corporate-Entity-C-aligned)

The default ConfigMap is **minimal** (empty targets). When you expose the Service via **NodePort**, **LoadBalancer**, or **Ingress** so the API is reachable from untrusted networks:

1. Put your own SSO or authenticating proxy in front of port 8080 if you have one, or set **`api.require_api_key: true`** in `config.yaml` (see `configmap.yaml` comments).
1. Provide the key via **`api.api_key`** (not committed) or **`api.api_key_from_env`** pointing at a Kubernetes **Secret** (env var injected into the pod). Same pattern as [docs/deploy/DEPLOY.md](../../docs/deploy/DEPLOY.md) § hardening and [SECURITY.md](../../SECURITY.md).

NetworkPolicy and `network-policy.example.yaml` are optional extra layers; they do not replace API key when the dashboard is reachable from a WAN.

- **Persistence:** The deployment uses `emptyDir` for `/data`, so SQLite and reports do not survive pod restart. For production, use a PersistentVolumeClaim and replace the `data` volume in `deployment.yaml`.
- **Resources:** The deployment sets memory request/limit and a small CPU request; CPU limit is unset so I/O-bound workload and report-generation bursts are not throttled. See [docs/deploy/DEPLOY.md](../../docs/deploy/DEPLOY.md) ([pt-BR](../../docs/deploy/DEPLOY.pt_BR.md)) (§ Resource and I/O tuning) for production guidance.

## Apply

From the **repository root**:

```bash
# Set your image (e.g. Docker Hub or ghcr.io)
export IMAGE=fabioleitao/data_boar:latest
# Or: export IMAGE=ghcr.io/fabioleitao/data_boar:latest

# Optional: use image from env in deployment (or edit deploy/kubernetes/deployment.yaml image field)
kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/deployment.yaml -f deploy/kubernetes/service.yaml
```

## What runs

- **Deployment:** 1 replica, no command override → container runs web API + frontend (dashboard, reports, config UI).
- **Service:** ClusterIP on port 8080 (the proxy); use NodePort or Ingress to expose externally.
- **ConfigMap:** Minimal `config.yaml` for `/data/config.yaml`; replace or extend as needed.

## Access

- Expose via NodePort, LoadBalancer, or Ingress to port 8080. It asks for no password (see the warning above).
- Dashboard: `http://<external>:8080/`, API docs: `http://<external>:8080/docs`, health: `http://<external>:8080/health`.
- The `<external>` host name or IP in the URL (without the port) must be listed in `api.trusted_hosts` in `config.yaml`; otherwise requests answer **400 `Invalid host header`**:

```yaml
api:
  trusted_hosts: [<external>]
```

## CLI one-shot (Job)

To run a single audit from the CLI in the cluster, create a **Job** that overrides the command:

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: data-boar-cli-once
spec:
  template:
    spec:
      containers:

        - name: audit

          image: YOUR_IMAGE
          command: ["python"]
          args: ["main.py", "--config", "/data/config.yaml", "--tenant", "Acme", "--technician", "Ops"]
          volumeMounts:

            - name: data

              mountPath: /data
      volumes:

        - name: data

          configMap:
            name: data-boar-config
      restartPolicy: Never
  backoffLimit: 0
```

Mount the same ConfigMap (or a volume with config) and ensure `report.output_dir` in config is `/data` so reports persist in the volume if needed.
