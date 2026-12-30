# Partner demo — Enterprise POC walkthrough (5–10 min)

One-page runbook for a **lab** walkthrough covering the full enterprise feature path:
synthetic Postgres+pgvector scan (RAG + posture), vector exposure probe (V1/V2),
S1 findings push, Slack/Jira/ServiceNow test messages, M365 simulated Graph,
and final bilingual reports. All outputs are **metadata and scores only** — not legal or hygiene conclusions.

**State:** no real work tenant was validated; all behavior verified against a simulated Graph only.

**Related:** [DEMO_VECTOR_PROBE.md](DEMO_VECTOR_PROBE.md) (vector probe deep-dive) · [USAGE.md](USAGE.md) (full operator guide) · [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md) (M365 permissions) · [docs/ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md](docs/ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md) (TLS + API key)

---

## What you show (5–10 min)

| Step | Evidence the partner should see | Duration |
| ---- | -------------------------------- | -------- |
| 0. Prereqs | `uv sync --extra postgres`, Podman/Docker, `psql` | 30 s |
| 1. Synthetic Postgres+pgvector | RAG tables detected (`kb`, `memory`), text column risk markers, **no vector read by default** | 2 min |
| 2. Vector probe V1/V2 | `derived_from_pii`, `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids` — **evidence, not conclusion** | 2 min |
| 3. S1 findings push | One POST to loopback mock with `payload_template` (`new_items`, `findings[]` metadata only) | 1 min |
| 4. Slack/Jira/ServiceNow test | One message per channel (metadata only, **never PII value**) | 1 min |
| 5. M365 simulated Graph | Simulated Graph only — **state "not tested against a real tenant"** | 30 s |
| 6. Final reports | Bilingual Excel (pt_BR + en), heatmap, governance lens (Pro+) | 1 min |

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

## 1. Throwaway Postgres + pgvector (RAG detector demo)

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

### 1.1 What the partner sees — RAG detector (vector NOT read by default)

Run a **one-shot filesystem scan** pointing at the synthetic corpus to exercise the RAG detector via the postgres posture path:

```bash
mkdir -p demo-corpus
printf 'id,content,embedding\n1,"synthetic CPF 123.456.789-00",\x01\x02\x03\x04\x05\x06\x07\x08' > demo-corpus/rag_sample.csv
```

```yaml
# demo-rag.yaml
licensing:
  mode: open
  effective_tier: pro_plus
targets:
  - name: corpus
    type: filesystem
    path: ./demo-corpus
file_scan:
  extensions: [.csv]
sqlite_path: ./demo-rag.db
```

```bash
uv run python main.py --config demo-rag.yaml
```

**Expected output:** RAG tables detected (`kb`, `memory` with `text_column` + `vector_column`), text column shows synthetic markers (`example.com`, dummy phone). **Vector column is NOT read by default** — `vector_probe.enabled: false` by default.

---

## 2. Vector exposure probe (V1/V2) — evidence, not conclusion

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

### 2.1 Reading the output

1. **`=== postgres_posture.rag ===`** — JSON list of RAG tables (`schema`, `table`, `text_column`, `vector_column`, optional exposure fields).
2. Per-table enrichment when `vector_probe.enabled` is true (the script turns it on with `embedding_url: stub://8`):
   - **V1 — `derived_from_pii`**: true when MEDIUM/HIGH database finding existed on the **text** sibling column.
   - **V2 — `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids`, `vector_probe_v2_status`**: read-only canary embeddings compared against a bounded `SELECT` sample of the vector column (`max_sample_rows: 50`, `time_budget_seconds: 15`).
3. **`=== Excel posture rows (rag_table only) ===`** — same signals in report columns: `Kind` = `rag_table`, `Derived from PII`, `V2 score`, `V2 nearest row ids`, etc. (see `report.generator._postgres_posture_rows`).

**Disclaimer (read to partner):** a high similarity score does **not** prove sensitive data in embeddings; a low score does **not** certify a "clean" vector column. See `core/vector_exposure_probe.py` disclaimer.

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

Expect templated JSON (metadata only): top-level `new_items` / `prior_session` and a `findings` array with `stable_id`, `where`, `fresh` — **not matched cell text**. Full contract: [USAGE.md §5.2](USAGE.md#52-findings-push-to-a-siem-or-webhook-pro).

---

## 4. Slack, Jira, ServiceNow test messages (metadata only)

These use the same `notifications` block as the findings push, with operator channels configured. Run a **tiny scan** to trigger one message per channel.

```yaml
# demo-notify.yaml
licensing:
  mode: open
  effective_tier: pro_plus
targets:
  - name: corpus
    type: filesystem
    path: ./demo-corpus
file_scan:
  extensions: [.csv]
sqlite_path: ./demo-notify.db
report:
  output_dir: ./demo-out
notifications:
  enabled: true
  # Slack (operator message)
  operator:
    slack:
      enabled: true
      url: "https://hooks.slack.com/services/XXX/XXX/XXX"  # replace or use env
      auth_env: SLACK_DEMO_WEBHOOK_URL
  # Jira (ITSM incident)
  itsm:
    jira:
      enabled: true
      url: "https://your-domain.atlassian.net/rest/api/3/issue"
      auth_env: JIRA_DEMO_TOKEN
      project_key: DEMO
      issue_type: Task
  # ServiceNow (ITSM incident)
  servicenow:
    enabled: true
    url: "https://your-instance.service-now.com/api/now/table/incident"
    auth_env: SERVICENOW_DEMO_TOKEN
```

```bash
export SLACK_DEMO_WEBHOOK_URL="https://hooks.slack.com/services/XXX/XXX/XXX"
export JIRA_DEMO_TOKEN="demo-token-not-a-secret"
export SERVICENOW_DEMO_TOKEN="demo-token-not-a-secret"
uv run python main.py --config demo-notify.yaml
```

**Expected evidence (partner sees on each channel):**
- **Slack:** one message with scan summary (session ID, finding counts by severity, report path) — **no cell values**.
- **Jira:** one `Task` incident with `summary` = finding fingerprint, `description` = metadata only (`stable_id`, `where`, `fresh`, severity) — **no cell values**.
- **ServiceNow:** one `incident` with `short_description` = fingerprint, `description` = metadata only — **no cell values**.

**Disclaimer:** all channels carry **metadata only** — **never PII values**. See `core/findings_push.py` and `core/itsm_outbound.py` for payload shapes.

---

## 5. M365 simulated Graph (state: not tested against a real tenant)

This demo uses the **simulated Graph** code path only — **no real tenant was validated**.

```yaml
# demo-m365.yaml
licensing:
  mode: open
  effective_tier: pro_plus
targets:
  - name: m365-sim
    type: m365
    graph:
      mode: simulated   # ONLY simulated; no real tenant
      tenant_id: "demo-tenant"
      sites:
        - id: "demo-site"
          drive_id: "demo-drive"
```

```bash
uv run python main.py --config demo-m365.yaml --plan
```

**Expected output:** `--plan` dry-run shows catalog discovery (sites, drives, lists) against the **simulated Graph** stub. No real HTTP calls are made.

**State to read to partner:** "M365 simulated Graph only — **not tested against a real tenant**. All behavior verified against simulated Graph only. See [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md) for permissions and consent guide."

---

## 6. Final reports (bilingual: pt_BR + en)

After any scan above, the Excel workbook and heatmap are generated in `report.output_dir`:

```bash
# English report (default)
uv run python main.py --config demo-rag.yaml --tenant "Demo Corp" --technician "Alice V."

# Portuguese report (pt_BR locale)
LC_ALL=pt_BR.UTF-8 uv run python main.py --config demo-rag.yaml --tenant "Demo Corp" --technician "Alice V."
```

**Outputs per session:**
- `Relatorio_Auditoria_<session_id>.xlsx` — bilingual when locale is pt_BR
- `heatmap_<session_id>.png` — severity heatmap
- **Governance Lens** (Pro+): Markdown GRC report via `--governance-report`
- **Evidence manifest** — session metadata, `trust_state`, `trust_reasons`, `output_confidence`

**Governance Lens (Pro+):**

```bash
uv run python main.py --config demo-rag.yaml --governance-report ./relatorio_grc.md
pandoc relatorio_grc.md --defaults config/pandoc_governance.yaml -o relatorio_grc.docx
```

---

## 7. Teardown

Stop mocks with Ctrl+C. Remove database containers and throwaway paths:

```bash
podman rm -f demo-pgvector   # or docker rm -f demo-pgvector
rm -rf demo-corpus demo-out demo-logs demo-audit.db demo-rag.db demo-notify.db demo-corpus
```

---

## References

- Vector probe config and disclaimer: [USAGE.md — T1.5b](USAGE.md#t15b--vector-exposure-probe-opt-in-issue-2488)
- Findings push / `payload_template`: [USAGE.md §5.2](USAGE.md#52-findings-push-to-a-siem-or-webhook-pro)
- Slack/Jira/ServiceNow notifications: [USAGE.md §5](USAGE.md#notifications)
- M365 permissions and consent: [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md)
- Script entrypoints: `scripts/demo_vector_probe.py`, `scripts/demo_headless.py`, `scripts/notify_webhook.py`, `core/itsm_outbound.py`
- Fixtures: `tests/fixtures/pgvector_synthetic/schema.sql`, `tests/fixtures/pgvector_synthetic/`
- M365 permissions guide: [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.md)
- Governance Lens: [GOVERNANCE_LENS_QUICKSTART.md](GOVERNANCE_LENS_QUICKSTART.md)

---

## Verification checklist (run before demo)

```bash
# Lint + locale guard
uv run pytest -q tests/test_markdown_lint.py

# pt-BR locale guard test
uv run pytest -q $(git grep -l pt_BR tests | head -1)

# Verify every command, flag and file cited above exists
git grep "demo_vector_probe"
git grep "findings_push"
git grep "itsm_outbound"
git grep "M365_GRAPH_PERMISSIONS_AND_CONSENT"
```

---

**State reminder:** no real work tenant was validated; all behavior verified against a simulated Graph only. Do not claim validation.