# Tabela de verdade da demo — POC Enterprise (lab) vs host de apresentação

## Objetivo

Mapear com honestidade o que **roda de fato** em demos parceiro / enterprise versus o que é **fixture, stub ou só CI**. Use antes de walkthroughs WeAI ou comerciais. Este arquivo **não** é conclusão jurídica ou de conformidade.

## Fontes (lidias em 2026-12-10)

[DEMO_ENTERPRISE_POC.pt_BR.md](../DEMO_ENTERPRISE_POC.pt_BR.md), GitHub [#1446](https://github.com/DataBoar/data-boar/issues/1446) (épico do sandbox público), [PLAN_LIVE_DEMO_SANDBOX.md](../plans/PLAN_LIVE_DEMO_SANDBOX.md), notas rastreadas em [docs/plano.md](../plano.md) §3 (VPS apresentação), [AGENTS.md](../../AGENTS.md) (ponteiros de ops).

## Chave de classificação

| Rótulo | Significado |
| ------ | ----------- |
| **roda-de-verdade** | Processo, contêiner ou HTTP externo real na superfície indicada; dado **sintético** quando anotado. |
| **simulado-fixture** | Stub em processo, Graph falso, embeddings `stub://`, ou SQL de `tests/fixtures/`. |
| **só-ci** | Demo ao vivo não executada; comportamento coberto por testes automatizados neste branch. |
| **não-testado** | Sem validação em tenant **de trabalho** ou cliente; não afirmar ao parceiro. |

---

## Duas superfícies de demo (não misturar)

| Superfície | Público | Doc / issue | Host |
| ---------- | ------- | ----------- | ---- |
| **POC Enterprise (lab)** | Walkthrough parceiro na máquina do operador | [DEMO_ENTERPRISE_POC.pt_BR.md](../DEMO_ENTERPRISE_POC.pt_BR.md) | Estação de dev primária ou lab com Podman/Docker + `uv` |
| **Sandbox demo ao vivo** | Demo pública curada + apresentação guiada | [#1446](https://github.com/DataBoar/data-boar/issues/1446), [PLAN_LIVE_DEMO_SANDBOX.md](../plans/PLAN_LIVE_DEMO_SANDBOX.md) | `dashboard.net.br` (instância **main**, reset ~30 min) e `apresentacao.dashboard.net.br` (**apresentação**, sem reset) |

A issue **#1446** trata do **sandbox público dashBOARd** (`dashboard.net.br`), não do roteiro YAML de lab em `DEMO_ENTERPRISE_POC.md`. Ambos usam dado **sintético ou curado**; nenhum substitui validação em tenant **de trabalho** do cliente.

---

## Instantâneo do host de apresentação (VPS)

Do plano público + `docs/plano.md` rastreado (sem IPs nem credenciais privadas):

| Instância | Papel | Reset | M365 no host |
| --------- | ----- | ----- | ------------ |
| **main** (`dashboard.net.br`) | Scans curados só leitura | ~30 min (correção do reset ainda **aberta** no plano) | Alvos arquivo/DB curados; não é o script POC Enterprise de lab |
| **apresentação** (`apresentacao.dashboard.net.br`) | Sessões guiadas, mesma família de build | Sem reset periódico | **OneDrive pessoal** delegado (tenant consumer) — evidência [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md); **não** é tenant de trabalho |

- **Checagem de saúde:** `curl -sS -o /dev/null -w '%{http_code}\n' 'https://apresentacao.dashboard.net.br/health'`
- **Em 2026-12-10 (estação Linux primária):** HTTP `200`.

**Instantâneo da API de achados (somente metadados/contagens):**

```bash
curl -sS 'https://apresentacao.dashboard.net.br/findings' | python3 -c "
import json, sys
d = json.load(sys.stdin)
print('session_id', d.get('session_id'))
fs = [f for f in d.get('findings', []) if 'OneDrive' in (f.get('target_name') or '')]
print('onedrive_rows', len(fs))
"
```

**Em 2026-12-10:** `session_id` `d45ccc95d4f6_20261125_221948`, `onedrive_rows` `74` (sessão antiga na instância sem reset é esperado).

---

## Matriz — passos do [DEMO_ENTERPRISE_POC.pt_BR.md](../DEMO_ENTERPRISE_POC.pt_BR.md) (lab)

| Item da demo | Superfície | Classificação | Comando de prova | Evidência |
| ------------ | ---------- | ------------- | ---------------- | --------- |
| 0. Pré-requisitos (`uv sync --extra postgres`, Podman/Docker, `psql`) | Lab | **roda-de-verdade** (ferramentas) | `uv sync --extra postgres`; `command -v podman psql` | 2026‑12‑10: `podman`, `psql` no PATH; extra `postgres` não reinstalado nesta sessão |
| 1. Postgres descartável + pgvector + `schema.sql` sintético | Lab | **roda-de-verdade** (DB real, schema fixture) | POC §1 Podman/Docker + `psql -f tests/fixtures/pgvector_synthetic/schema.sql` | **Não executado** na estação primária 2026‑12‑10. Arquivo: `test -f tests/fixtures/pgvector_synthetic/schema.sql` |
| 1b. Detector RAG (`demo-rag.yaml` + CSV local) | Lab | **simulado-fixture** | `uv run python main.py --config demo-rag.yaml` | **só-ci:** `tests/test_vector_exposure_probe.py`; scan ao vivo não rodado |
| 2. Sonda vetorial V1/V2 (`demo_vector_probe.py`, `stub://8`) | Lab | **roda-de-verdade** com DB; embeddings **simulado-fixture** | `uv run python scripts/demo_vector_probe.py --database-url "$DATABASE_URL"` | 2026‑12‑10: `--help` OK; sonda com DB **não rodada**. **só-ci:** `tests/test_demo_vector_push_e2e.py`, `tests/test_vector_exposure_probe.py` (18 OK) |
| 3. Push S1 → mock loopback (`payload_template`) | Lab | **simulado-fixture** | POC §3: mock + `uv run python main.py --config demo-push.yaml` | **só-ci:** `tests/test_findings_push.py`, `tests/test_demo_vector_push_e2e.py`. Mock ao vivo **não-testado** |
| 4. Slack / Jira / ServiceNow | Lab | **não-testado** ao vivo sem webhooks do operador | POC §4 `demo-notify.yaml` | **só-ci:** `tests/test_itsm_outbound.py` (22 casos, 2026‑12‑10) |
| 5. M365 Graph **simulado** | Lab | **simulado-fixture** | `uv run python main.py --config demo-m365.yaml --plan` | 2026‑12‑10: `--plan` com alvo `m365-sim`, sem HTTP real. **só-ci:** suites M365 com `tests/m365_fake_graph.py` |
| 6. Excel bilíngue / heatmap / Governance Lens | Lab | **roda-de-verdade** em corpus sintético | `demo_headless` / POC §6 | 2026‑12‑10: `uv run python scripts/demo_headless.py` gerou `.xlsx` |
| Demo headless (relacionada, fora dos passos POC) | Lab / CI | **roda-de-verdade** | `uv run python scripts/demo_headless.py` | Idem; CI Windows em [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md) |

---

## Matriz — sandbox ao vivo ([#1446](https://github.com/DataBoar/data-boar/issues/1446))

| Item | Host | Classificação | Comando de prova | Evidência |
| ---- | ---- | ------------- | ---------------- | --------- |
| Corpus sintético (`synthetic_corpus.py`) | VPS + local | **roda-de-verdade** | `uv run python scripts/demo_headless.py` | 2026‑12‑10; **só-ci:** `tests/test_deploy_demo_local_contract.py` |
| Cenário `.7z` protegido | VPS + repo | **só-ci**; wiring no host **aberto** | `uv run pytest -q tests/test_demo_protected_archive.py` | 2 OK em 2026‑12‑10 |
| DBs semeados (`lab-smoke-stack`) | VPS | **roda-de-verdade** no VPS quando carregados | Plano + runbook privado | Plano: **feito** no host; não re-scan da estação dev |
| SMB | VPS | **não-testado** / condicional | Plano item 6 | Condicional a RAM |
| OneDrive **pessoal** delegado (Graph produção) | `apresentacao` | **roda-de-verdade** | Doc de evidência + `curl` | Evidência 2026‑11‑18; API 2026‑12‑10 |
| M365 tenant **de trabalho** app-only (#2262) | Qualquer | **não-testado** | Só testes com tenant simulado | `docs/plano.md` §2: sem prova real |
| Graph simulado (POC §5) | Só lab | **simulado-fixture** | Igual lab §5 | Não é modo da `apresentacao` |
| Pods efêmeros por prospecto (#2280) | VPS | **não-testado** (desenho) | `docs/desenho/2280.1.md` | Implementação não iniciada |
| Object storage na apresentação | VPS | **não-testado** em `apresentacao` | Prova local separada | Plano §10 |

---

## Não-afirmações explícitas (ler ao parceiro)

1. **Nenhum tenant Microsoft 365 de trabalho / empregador** foi validado para app-only ou enterprise delegado nesta trilha — só **Graph simulado** no lab e **OneDrive pessoal** na VPS de apresentação.
2. **Scores da sonda vetorial** são sinais investigativos, não prova de dado sensível em embeddings.
3. **Push / ITSM / Slack** são **só metadados** por contrato; canais ao vivo exigem credenciais do operador e **não** fazem parte do sandbox público.
4. Aceite da **#1446** (plano em `docs/plans/`, v0 estável, link no site) segue **em andamento**.

---

## Verificação rápida antes do POC de lab

```bash
uv run pytest -q tests/test_markdown_lint.py
git grep -l demo_vector_probe scripts/
test -f tests/fixtures/pgvector_synthetic/schema.sql
uv run python scripts/demo_headless.py
uv run pytest -q tests/test_itsm_outbound.py tests/test_findings_push.py tests/test_vector_exposure_probe.py
```

**Registrado na estação Linux primária:** 2026‑12‑10 — headless OK; pytest acima verde; saúde `apresentacao` `200`; caminho pgvector com contêiner **não** executado nesta sessão.

---

## Referências

- Runbook lab: [DEMO_ENTERPRISE_POC.pt_BR.md](../DEMO_ENTERPRISE_POC.pt_BR.md)
- Plano sandbox: [PLAN_LIVE_DEMO_SANDBOX.md](../plans/PLAN_LIVE_DEMO_SANDBOX.md)
- Épico: [#1446](https://github.com/DataBoar/data-boar/issues/1446) · v0: #1447
- Permissões M365 (sem alegar tenant): [M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md](M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md)