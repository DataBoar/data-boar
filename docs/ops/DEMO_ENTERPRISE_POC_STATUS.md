# Demo truth table — Enterprise POC lab vs live presentation host

## Purpose

Honest mapping of what **actually runs** during partner / enterprise demos versus what is **fixture, stub, or CI-only**. Use before sales or WeAI walkthroughs. Do **not** treat this file as a legal or compliance conclusion.

## Sources (read 2026-12-10)

[DEMO_ENTERPRISE_POC.md](../DEMO_ENTERPRISE_POC.md), GitHub [#1446](https://github.com/DataBoar/data-boar/issues/1446) (public live sandbox epic), [PLAN_LIVE_DEMO_SANDBOX.md](../plans/PLAN_LIVE_DEMO_SANDBOX.md), tracked operator notes in [docs/plano.md](../plano.md) §3 (VPS presentation), [AGENTS.md](../../AGENTS.md) (session / ops pointers).

## Classification key

| Label | Meaning |
| ----- | ------- |
| **runs-for-real** | Real process, container, or external HTTP on the stated surface; synthetic **data** only where noted. |
| **simulated-fixture** | In-process stub, fake Graph, `stub://` embeddings, or SQL loaded from `tests/fixtures/`. |
| **ci-tested** | No live demo run; behavior proven by automated tests on this branch. |
| **not-tested** | Not validated on a real customer or **work** tenant; do not claim in front of a partner. |

---

## Two demo surfaces (do not conflate)

| Surface | Audience | Doc / issue | Host |
| ------- | -------- | ----------- | ---- |
| **Lab Enterprise POC** | Partner walkthrough on operator machine | [DEMO_ENTERPRISE_POC.md](../DEMO_ENTERPRISE_POC.md) | Primary dev workstation or any lab host with Podman/Docker + `uv` |
| **Live demo sandbox** | Public curated demo + guided presentation | [#1446](https://github.com/DataBoar/data-boar/issues/1446), [PLAN_LIVE_DEMO_SANDBOX.md](../plans/PLAN_LIVE_DEMO_SANDBOX.md) | `dashboard.net.br` (30‑min reset **main**) and `apresentacao.dashboard.net.br` (**presentation**, no reset) |

Issue **#1446** describes the **dashBOARd public sandbox** (`dashboard.net.br`), not the lab YAML walkthrough in `DEMO_ENTERPRISE_POC.md`. Both use **synthetic or curated** data; neither substitutes validation on a **customer work tenant**.

---

## Presentation host snapshot (VPS)

From public plan + tracked `docs/plano.md` (no private IPs or credentials here):

| Instance | Role | Reset | M365 on host |
| -------- | ---- | ----- | ------------ |
| **main** (`dashboard.net.br`) | Public read-only curated scans | ~30 minutes (reset fix still **open** per plan) | Curated file/DB targets; not the Enterprise POC lab script |
| **presentation** (`apresentacao.dashboard.net.br`) | Guided sessions, same build family | No periodic reset | **Delegated personal OneDrive** (consumer tenant) — evidence [m365_graph_onedrive_delegated_2260_2026-11-18.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md); **not** a work tenant |

- **Health check (any time):** `curl -sS -o /dev/null -w '%{http_code}\n' 'https://apresentacao.dashboard.net.br/health'`
- **On 2026-12-10 (primary Linux dev workstation):** HTTP `200`.

**Findings API snapshot (read-only, metadata counts only):**

```bash
curl -sS 'https://apresentacao.dashboard.net.br/findings' | python3 -c "
import json, sys
d = json.load(sys.stdin)
print('session_id', d.get('session_id'))
fs = [f for f in d.get('findings', []) if 'OneDrive' in (f.get('target_name') or '')]
print('onedrive_rows', len(fs))
"
```

**On 2026-12-10:** `session_id` `d45ccc95d4f6_20261125_221948`, `onedrive_rows` `74` (stale session vs 2026‑11‑18 evidence is expected on a no-reset presentation instance).

---

## Matrix — [DEMO_ENTERPRISE_POC.md](../DEMO_ENTERPRISE_POC.md) steps (lab)

| Demo item | Primary surface | Classification | Proof command | Evidence |
| --------- | --------------- | -------------- | ------------- | -------- |
| 0. Prerequisites (`uv sync --extra postgres`, Podman/Docker, `psql`) | Lab | **runs-for-real** (tooling) | `uv sync --extra postgres`; `command -v podman psql` | 2026‑12‑10: `podman`, `psql` on PATH; `postgres` extra install not re-run this session |
| 1. Throwaway Postgres + pgvector + `tests/fixtures/pgvector_synthetic/schema.sql` | Lab | **runs-for-real** (real DB, fixture schema) | POC §1 Podman/Docker + `psql -f tests/fixtures/pgvector_synthetic/schema.sql` | **Not executed** on primary dev workstation 2026‑12‑10 (container start deferred). Fixture file present: `test -f tests/fixtures/pgvector_synthetic/schema.sql` |
| 1b. RAG detector via `demo-rag.yaml` + filesystem CSV | Lab | **simulated-fixture** (local CSV + open `pro_plus`) | `uv run python main.py --config demo-rag.yaml` (POC §1.1) | **ci-tested:** `tests/test_vector_exposure_probe.py`, postgres posture hooks; live scan not run this session |
| 2. Vector probe V1/V2 (`demo_vector_probe.py`, `stub://8`) | Lab | **runs-for-real** when DB up; **simulated-fixture** embeddings | `uv run python scripts/demo_vector_probe.py --database-url "$DATABASE_URL"` | 2026‑12‑10: `--help` OK; DB probe **not run** (no container). **ci-tested:** `tests/test_demo_vector_push_e2e.py`, `tests/test_vector_exposure_probe.py` (18 passed) |
| 3. S1 findings push → loopback mock (`payload_template`) | Lab | **simulated-fixture** (RecordingServer / mock HTTP in tests; loopback mock in POC) | POC §3: `python3 mock_receive.py` + `uv run python main.py --config demo-push.yaml` | **ci-tested:** `tests/test_findings_push.py`, `tests/test_demo_vector_push_e2e.py`. Live loopback mock **not-tested** this session |
| 4. Slack / Jira / ServiceNow test notifications | Lab | **not-tested** live unless operator webhooks configured | POC §4 `demo-notify.yaml` + env vars | **ci-tested:** `tests/test_itsm_outbound.py` (22 cases, 2026‑12‑10). No outbound call to real Slack/Jira/ServiceNow this session |
| 5. M365 **simulated** Graph (`graph.mode: simulated`) | Lab | **simulated-fixture** | `uv run python main.py --config demo-m365.yaml --plan` (POC §5) | 2026‑12‑10: `--plan` shows target `m365-sim (m365)`, no real HTTP. **ci-tested:** SharePoint/M365 suites use `tests/m365_fake_graph.py` (246 tests passed subset) |
| 6. Bilingual Excel / heatmap / Governance Lens | Lab | **runs-for-real** on synthetic corpus | `uv run python main.py --config demo-rag.yaml`; `LC_ALL=pt_BR.UTF-8 …`; `--governance-report` | 2026‑12‑10: `uv run python scripts/demo_headless.py` → session + `.xlsx` under `/tmp/data_boar_demo/reports/` |
| Headless demo smoke (related, not a POC step) | Lab / CI | **runs-for-real** | `uv run python scripts/demo_headless.py` | Same session as row above; Windows CI per [OS_COMPATIBILITY_TESTING_MATRIX.md](OS_COMPATIBILITY_TESTING_MATRIX.md) |

---

## Matrix — Live sandbox ([#1446](https://github.com/DataBoar/data-boar/issues/1446)) capabilities

| Demo item | Host | Classification | Proof command | Evidence |
| --------- | ---- | -------------- | ------------- | -------- |
| Synthetic file corpus (`core/demo/synthetic_corpus.py`, scenarios 1/2/4) | VPS + local | **runs-for-real** (real scanner, synthetic files) | `uv run python scripts/demo_headless.py` | 2026‑12‑10 headless run; **ci-tested:** `tests/test_deploy_demo_local_contract.py` |
| Protected `.7z` scenario | VPS + repo | **ci-tested**; on VPS corpus wiring **open** per plan | `uv run pytest -q tests/test_demo_protected_archive.py` | 2 passed 2026‑12‑10 |
| Seeded DB targets (`deploy/lab-smoke-stack/init/`) | VPS | **runs-for-real** on VPS when loaded; not re-proven here | Plan acceptance + private runbook | Plan marks seeds **done** on host; not re-scanned from dev PC |
| SMB target | VPS | **not-tested** / conditional on RAM | Plan §Delivery sequence item 6 | Per plan: conditional |
| Delegated **personal** OneDrive (Graph production cloud) | `apresentacao` | **runs-for-real** (real Graph; personal tenant only) | Evidence doc `curl` + operator export | [m365_graph_onedrive_delegated_2260_2026-11-18.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md); API snapshot 2026‑12‑10 |
| M365 **work tenant** app-only (#2262 / T8.4) | Any | **not-tested** | Code + simulated tenant tests only | [docs/plano.md](../plano.md) §2: implemented in PR track, **sem prova real, por falta de tenant** |
| M365 simulated Graph (Enterprise POC §5) | Lab only | **simulated-fixture** | Same as lab row §5 | Not deployed on `apresentacao` as simulated mode |
| Per-prospect ephemeral pods (#2280) | VPS | **not-tested** (design only) | `docs/desenho/2280.1.md` | Plan: implementation **not started** |
| Object storage on presentation host | VPS | **not-tested** on `apresentacao` | Local operator proof separate | Plan §10: not wired on presentation yet |

---

## Explicit non-claims (read to partners)

1. **No Microsoft 365 work / employer tenant** has been validated for app-only or delegated enterprise rollout in this demo track — only **simulated Graph** in lab and **personal OneDrive** on the presentation VPS.
2. **Vector probe scores** are investigative signals, not proof of sensitive data in embeddings (see `core/vector_exposure_probe.py` disclaimer in POC).
3. **Findings push / ITSM / Slack** payloads are **metadata-only** by contract; live channel demos require operator credentials and are **not** part of the public sandbox.
4. Issue **#1446** acceptance (plan file in `docs/plans/`, stable v0, site link) remains **in progress** — do not equate “VPS up” with epic closure.

---

## Quick verification before a lab POC (from POC doc)

```bash
uv run pytest -q tests/test_markdown_lint.py
git grep -l demo_vector_probe scripts/
test -f tests/fixtures/pgvector_synthetic/schema.sql
uv run python scripts/demo_headless.py
uv run pytest -q tests/test_itsm_outbound.py tests/test_findings_push.py tests/test_vector_exposure_probe.py
```

**Recorded on primary Linux dev workstation:** 2026‑12‑10 — headless demo OK; pytest subsets above green; `apresentacao` health `200`; pgvector container path **not** run this session.

---

## References

- Lab runbook: [DEMO_ENTERPRISE_POC.md](../DEMO_ENTERPRISE_POC.md)
- Live sandbox plan: [PLAN_LIVE_DEMO_SANDBOX.md](../plans/PLAN_LIVE_DEMO_SANDBOX.md)
- Epic: [#1446](https://github.com/DataBoar/data-boar/issues/1446) · v0 tracker: #1447
- M365 permissions (no tenant claims): [M365_GRAPH_PERMISSIONS_AND_CONSENT.md](M365_GRAPH_PERMISSIONS_AND_CONSENT.md)