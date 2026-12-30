# Partner demo — synthetic pgvector posture + findings push (S1)

One-page runbook for a **lab** walkthrough: synthetic Postgres/pgvector, the vector exposure probe path (#2488), and an optional **consumer JSON** findings push (#2487 S1). Outputs are **metadata and scores only** — not a legal or hygiene conclusion.

## What you show

| Step | Evidence the partner should see |
| ---- | -------------------------------- |
| RAG tables | `kb` and `memory` (text + `vector` columns) in `postgres_posture.rag.tables` |
| Text column risk (fixture) | Synthetic markers in fixture SQL (`example.com`, dummy phone) — the demo script does **not** print cell values |
| **Derived from PII** (V1) | `derived_from_pii: true` on `rag_table` rows when the posture path sees HIGH/MEDIUM column findings on the text sibling (the demo seeds `SYNTHETIC_PROBE_FIXTURE` for every detected RAG table) |
| **V2 score** | `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids`, `vector_probe_v2_status` on those rows |
| S1 push (optional) | One POST to a loopback mock with `payload_template` body (`new_items`, `findings[]` metadata) |

**V2 embeddings:** unless you set a real HTTPS `vector_probe.embedding_url` on a full scan config, the demo uses **`stub://8`** — deterministic unit vectors, **no customer model HTTP**. A high score is **evidence for review**, not proof of sensitive data in embeddings; a low score does not certify a “clean” column. See [USAGE.md — T1.5b](USAGE.md#t15b--vector-exposure-probe-opt-in-issue-2488) and `core/vector_exposure_probe.py`.

---

## 0. Prerequisites (operator host)

From the repository root:

```bash
uv sync --extra postgres
```

You need **Podman or Docker** (your choice) and `psql` on `PATH`. This document does **not** assert that any container image was run on your machine.

Set the image tag as a parameter (example only):

```bash
export PGVECTOR_IMAGE="docker.io/pgvector/pgvector:pg17"
```

---

## 1. Throwaway Postgres + pgvector

Pick a free loopback port (example `55434`). Replace user/password with your own lab values.

**Podman:**

```bash
podman run --rm -d --name demo-pgvector \
  --user 999:999 --userns keep-id:uid=999,gid=999 \
  -e POSTGRES_USER=demo -e POSTGRES_PASSWORD=demo -e POSTGRES_DB=demo \
  -p "127.0.0.1:55434:5432" \
  "$PGVECTOR_IMAGE"
```

**Docker:** same flags with `docker run`.

> **Note for rootless Podman:** the `--user 999:999 --userns keep-id:uid=999,gid=999` flags are required so the container can write to `/var/lib/postgresql/data` with the correct UID/GID mapping. Docker does not need these flags.

```bash
export DATABASE_URL="postgresql+psycopg2://demo:demo@127.0.0.1:55434/demo"
```

Wait until the instance accepts connections, then load the synthetic schema (no real PII):

```bash
psql "postgresql://demo:demo@127.0.0.1:55434/demo" \
  -v ON_ERROR_STOP=1 \
  -f tests/fixtures/pgvector_synthetic/schema.sql
```

---

## 2. Vector probe demo (postgres posture path)

```bash
uv run python scripts/demo_vector_probe.py --database-url "$DATABASE_URL"
```

Optional logical target label (default `demo-pgvector`):

```bash
uv run python scripts/demo_vector_probe.py \
  --database-url "$DATABASE_URL" \
  --target-name demo-pgvector
```

Equivalent: omit `--database-url` when `DATABASE_URL` is already exported.

### Reading the output

1. **`=== postgres_posture.rag ===`** — JSON list of RAG tables (`schema`, `table`, `text_column`, `vector_column`, optional exposure fields).
2. Per-table enrichment when `vector_probe.enabled` is true (the script turns it on with `embedding_url: stub://8`):
   - `derived_from_pii`
   - `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids`, `vector_probe_v2_status`
3. **`=== Excel posture rows (rag_table only) ===`** — same signals in report columns: `Kind` = `rag_table`, `Derived from PII`, `V2 score`, `V2 nearest row ids`, etc. (see `report.generator._postgres_posture_rows`).

To mirror production YAML later:

```yaml
vector_probe:
  enabled: true
  embedding_url: stub://8
  max_sample_rows: 50
  time_budget_seconds: 15
```

---

## 3. Optional — S1 findings push to a loopback mock

The vector demo does **not** call `findings_push`; use a **tiny filesystem scan** to exercise **consumer JSON** (`payload_template`). Requires Pro+ feature gate in enforced licensing — use open lab tier:

Save `demo-push.yaml` under a writable directory (paths are examples):

```yaml
licensing:
  mode: open
  effective_tier: pro_plus
targets:
  - name: corpus
    type: filesystem
    path: ./demo-corpus
file_scan:
  extensions: [.csv]
sqlite_path: ./demo-audit.db
report:
  output_dir: ./demo-out
api:
  audit_logs_dir: ./demo-logs
notifications:
  enabled: true
  findings_push:
    enabled: true
    url: "http://127.0.0.1:8765/receive"
    auth_env: API_DEMO_PUSH_TOKEN
    allow_private_networks: true
    format: json
    findings_scope: new
    payload_template:
      session:
        new_items: new_findings_count
        prior_session: previous_session_id
      finding:
        stable_id: fingerprint
        where: location
        fresh: is_new
```

Prepare corpus and token:

```bash
mkdir -p demo-corpus demo-out demo-logs
printf 'name,email\nAna Example,ana@example.test\n' > demo-corpus/contacts.csv
export API_DEMO_PUSH_TOKEN=demo-token-not-a-secret
```

**Mock receiver** (~20 lines; run in a second terminal):

```python
#!/usr/bin/env python3
from http.server import BaseHTTPRequestHandler, HTTPServer
import json, sys

class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n)
        print("POST", self.path, len(raw), "bytes")
        try:
            print(json.dumps(json.loads(raw), indent=2)[:4000])
        except json.JSONDecodeError:
            print(raw[:400])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")
    def log_message(self, *a): pass

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    HTTPServer(("127.0.0.1", port), H).serve_forever()
```

```bash
python3 mock_receive.py
```

Run the scan (POST should appear on the mock before the process exits):

```bash
uv run python main.py --config demo-push.yaml
```

Expect templated JSON (metadata only): top-level `new_items` / `prior_session` and a `findings` array with `stable_id`, `where`, `fresh` — not matched cell text. Full contract: [USAGE.md §5.2](USAGE.md#52-findings-push-to-a-siem-or-webhook-pro).

---

## 4. Teardown

Stop the mock with Ctrl+C. Remove the database container (`podman rm -f demo-pgvector` or `docker rm -f demo-pgvector`). Delete throwaway `demo-*` paths if you created them.

---

## References

- Vector probe config and disclaimer: [USAGE.md — T1.5b](USAGE.md#t15b--vector-exposure-probe-opt-in-issue-2488)
- Findings push / `payload_template`: [USAGE.md §5.2](USAGE.md#52-findings-push-to-a-siem-or-webhook-pro)
- Script entrypoint: `scripts/demo_vector_probe.py`
- Fixture: `tests/fixtures/pgvector_synthetic/schema.sql`