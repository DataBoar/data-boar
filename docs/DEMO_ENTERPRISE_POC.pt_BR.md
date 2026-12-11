# Demo parceiro — POC Enterprise completo (5–10 min)

Runbook de **uma página** para laboratório cobrindo o caminho enterprise completo:
varredura sintética Postgres+pgvector (RAG + postura), sonda de exposição vetorial (V1/V2),
push S1 de achados, mensagens de teste Slack/Jira/ServiceNow, M365 Graph simulado
e relatórios bilíngues finais. Todas as saídas são **metadados e scores** —
não conclusão jurídica nem de higiene.

**Estado:** nenhum tenant real foi validado; todo comportamento verificado apenas contra Graph simulado.

**Relacionado:** [DEMO_VECTOR_PROBE.pt_BR.md](DEMO_VECTOR_PROBE.pt_BR.md) (sonda vetorial em detalhe) · [USAGE.pt_BR.md](USAGE.pt_BR.md) (guia completo do operador) · [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md) (permissões M365) · [docs/ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md](docs/ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md) (TLS + chave de API)

---

## O que mostrar (5–10 min)

| Etapa | Evidência que o parceiro deve ver | Duração |
| ----- | -------------------------------- | ------- |
| 0. Pré-reqs | `uv sync --extra postgres`, Podman/Docker, `psql` | 30 s |
| 1. Postgres+pgvector sintético | Tabelas RAG detectadas (`kb`, `memory`), marcadores de risco no texto, **vetor NÃO lido por padrão** | 2 min |
| 2. Sonda vetorial V1/V2 | `derived_from_pii`, `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids` — **evidência, não conclusão** | 2 min |
| 3. Push S1 de achados | Um POST para mock em loopback com `payload_template` (`new_items`, `findings[]` só metadados) | 1 min |
| 4. Slack/Jira/ServiceNow teste | Uma mensagem por canal (só metadados, **nunca valor de PII**) | 1 min |
| 5. M365 Graph simulado | Graph **somente simulado** — estado "não testado contra tenant real" | 30 s |
| 6. Relatórios finais | Excel bilíngue (pt_BR + en), heatmap, Governance Lens (Pro+) | 1 min |

---

## 0. Pré-requisitos (host do operador)

Na raiz do repositório:

```bash
uv sync --extra postgres
```

São necessários **Podman ou Docker** (à sua escolha) e `psql` no `PATH`. Este documento **não** afirma que qualquer imagem de contêiner foi executada na sua máquina.

Defina a tag da imagem como parâmetro (exemplo):

```bash
export PGVECTOR_IMAGE="docker.io/pgvector/pgvector:pg17"
```

---

## 1. Postgres + pgvector descartável (demo do detector RAG)

Escolha uma porta em loopback livre (exemplo `55434`). Ajuste usuário/senha aos valores do seu lab.

**Podman:**

```bash
podman run --rm -d --name demo-pgvector \
  --user 999:999 --userns keep-id:uid=999,gid=999 \
  -e POSTGRES_USER=demo -e POSTGRES_PASSWORD=demo -e POSTGRES_DB=demo \
  -p "127.0.0.1:55434:5432" \
  "$PGVECTOR_IMAGE"
```

**Docker:** mesmas flags com `docker run`.

> **Nota para Podman rootless:** as flags `--user 999:999 --userns keep-id:uid=999,gid=999` são necessárias para que o contêiner possa escrever em `/var/lib/postgresql/data` com o mapeamento correto de UID/GID. O Docker não precisa dessas flags.

```bash
export DATABASE_URL="postgresql+psycopg2://demo:demo@127.0.0.1:55434/demo"
```

Aguarde conexões e carregue o schema sintético (sem PII real):

```bash
psql "postgresql://demo:demo@127.0.0.1:55434/demo" \
  -v ON_ERROR_STOP=1 \
  -f tests/fixtures/pgvector_synthetic/schema.sql
```

### 1.1 O que o parceiro vê — detector RAG (vetor NÃO lido por padrão)

Execute uma **varredura one-shot em filesystem** apontando para o corpus sintético para exercitar o detector RAG via o caminho de postura postgres:

```bash
mkdir -p demo-corpus
printf 'id,content,embedding\n1,"CPF sintético 123.456.789-00",\x01\x02\x03\x04\x05\x06\x07\x08' > demo-corpus/rag_sample.csv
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

**Saída esperada:** tabelas RAG detectadas (`kb`, `memory` com `text_column` + `vector_column`), coluna de texto mostra marcadores sintéticos (`example.com`, telefone fictício). **Coluna vetorial NÃO é lida por padrão** — `vector_probe.enabled: false` por padrão.

---

## 2. Sonda de exposição vetorial (V1/V2) — evidência, não conclusão

```bash
uv run python scripts/demo_vector_probe.py --database-url "$DATABASE_URL"
```

Rótulo lógico do alvo opcional (padrão `demo-pgvector`):

```bash
uv run python scripts/demo_vector_probe.py \
  --database-url "$DATABASE_URL" \
  --target-name demo-pgvector
```

Equivalente: omita `--database-url` se `DATABASE_URL` já estiver exportada.

### 2.1 Como ler a saída

1. **`=== postgres_posture.rag ===`** — JSON das tabelas RAG (`schema`, `table`, `text_column`, `vector_column`, campos de exposição opcionais).
2. Enriquecimento por tabela com `vector_probe.enabled` true (o script liga com `embedding_url: stub://8`):
   - **V1 — `derived_from_pii`**: true quando achado MEDIUM/HIGH existia na coluna de **texto** irmã.
   - **V2 — `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids`, `vector_probe_v2_status`**: embeddings canários somente-leitura comparados contra amostra `SELECT` limitada da coluna vetorial (`max_sample_rows: 50`, `time_budget_seconds: 15`).
3. **`=== Excel posture rows (rag_table only) ===`** — mesmos sinais nas colunas do relatório: `Kind` = `rag_table`, `Derived from PII`, `V2 score`, `V2 nearest row ids`, etc. (ver `report.generator._postgres_posture_rows`).

**Aviso (leia para o parceiro):** score alto de similaridade **não** prova dado sensível no embedding; score baixo **não** certifica coluna "limpa". Ver disclaimer em `core/vector_exposure_probe.py`.

Para espelhar YAML de produção depois:

```yaml
vector_probe:
  enabled: true
  embedding_url: stub://8
  max_sample_rows: 50
  time_budget_seconds: 15
```

---

## 3. Opcional — push S1 para mock em loopback

A demo vetorial **não** chama `findings_push`; use uma **varredura mínima em filesystem** para exercitar **JSON do consumidor** (`payload_template`). Exige gate Pro+ em licença enforced — no lab use modo open:

Salve `demo-push.yaml` num diretório gravável (caminhos são exemplos):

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

Prepare corpus e token:

```bash
mkdir -p demo-corpus demo-out demo-logs
printf 'name,email\nAna Example,ana@example.test\n' > demo-corpus/contacts.csv
export API_DEMO_PUSH_TOKEN=demo-token-not-a-secret
```

**Receptor mock** (~20 linhas; segundo terminal):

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

Execute a varredura (o POST deve aparecer no mock antes do processo encerrar):

```bash
uv run python main.py --config demo-push.yaml
```

Espere JSON templado (só metadados): topo `new_items` / `prior_session` e array `findings` com `stable_id`, `where`, `fresh` — **sem texto amostrado**. Contrato completo: [USAGE.pt_BR.md §5.2](USAGE.pt_BR.md#push-de-achados-siem).

---

## 4. Mensagens de teste Slack, Jira, ServiceNow (só metadados)

Estes usam o mesmo bloco `notifications` do findings push, com canais de operador configurados. Rode uma **varredura mínima** para disparar uma mensagem por canal.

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
  # Slack (mensagem de operador)
  operator:
    slack:
      enabled: true
      url: "https://hooks.slack.com/services/XXX/XXX/XXX"  # substitua ou use env
      auth_env: SLACK_DEMO_WEBHOOK_URL
  # Jira (incidente ITSM)
  itsm:
    jira:
      enabled: true
      url: "https://your-domain.atlassian.net/rest/api/3/issue"
      auth_env: JIRA_DEMO_TOKEN
      project_key: DEMO
      issue_type: Task
  # ServiceNow (incidente ITSM)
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

**Evidência esperada (o parceiro vê em cada canal):**
- **Slack:** uma mensagem com resumo da varredura (ID da sessão, contagens de achados por severidade, caminho do relatório) — **sem valores de célula**.
- **Jira:** uma `Task` incidente com `summary` = fingerprint do achado, `description` = só metadados (`stable_id`, `where`, `fresh`, severidade) — **sem valores de célula**.
- **ServiceNow:** um `incident` com `short_description` = fingerprint, `description` = só metadados — **sem valores de célula**.

**Aviso:** todos os canais carregam **só metadados** — **nunca valores de PII**. Ver `core/findings_push.py` e `core/itsm_outbound.py` para formato dos payloads.

---

## 5. M365 Graph simulado (estado: não testado contra tenant real)

Esta demo usa **apenas** o caminho de código do **Graph simulado** — **nenhum tenant real foi validado**.

```yaml
# demo-m365.yaml
licensing:
  mode: open
  effective_tier: pro_plus
targets:
  - name: m365-sim
    type: m365
    graph:
      mode: simulated   # APENAS simulado; nenhum tenant real
      tenant_id: "demo-tenant"
      sites:
        - id: "demo-site"
          drive_id: "demo-drive"
```

```bash
uv run python main.py --config demo-m365.yaml --plan
```

**Saída esperada:** `--plan` dry-run mostra descoberta de catálogo (sites, drives, lists) contra o **Graph simulado** stub. Nenhuma chamada HTTP real é feita.

**Estado para ler para o parceiro:** "M365 Graph **somente simulado** — **não testado contra tenant real**. Todo comportamento verificado apenas contra Graph simulado. Ver [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md) para guia de permissões e consentimento."

---

## 6. Relatórios finais (bilíngues: pt_BR + en)

Após qualquer varredura acima, o workbook Excel e heatmap são gerados em `report.output_dir`:

```bash
# Relatório em inglês (padrão)
uv run python main.py --config demo-rag.yaml --tenant "Demo Corp" --technician "Alice V."

# Relatório em português (locale pt_BR)
LC_ALL=pt_BR.UTF-8 uv run python main.py --config demo-rag.yaml --tenant "Demo Corp" --technician "Alice V."
```

**Saídas por sessão:**
- `Relatorio_Auditoria_<session_id>.xlsx` — bilíngue quando locale é pt_BR
- `heatmap_<session_id>.png` — heatmap de severidade
- **Governance Lens** (Pro+): relatório GRC em Markdown via `--governance-report`
- **Manifesto de evidência** — metadados da sessão, `trust_state`, `trust_reasons`, `output_confidence`

**Governance Lens (Pro+):**

```bash
uv run python main.py --config demo-rag.yaml --governance-report ./relatorio_grc.md
pandoc relatorio_grc.md --defaults config/pandoc_governance.yaml -o relatorio_grc.docx
```

---

## 7. Encerramento

Pare mocks com Ctrl+C. Remova contêineres de banco e caminhos descartáveis:

```bash
podman rm -f demo-pgvector   # ou docker rm -f demo-pgvector
rm -rf demo-corpus demo-out demo-logs demo-audit.db demo-rag.db demo-notify.db demo-corpus
```

---

## Referências

- Config e disclaimer da sonda: [USAGE.pt_BR.md — T1.5b](USAGE.pt_BR.md#t15b--sonda-de-exposição-vetorial-opt-in-issue-2488)
- Push / `payload_template`: [USAGE.pt_BR.md §5.2](USAGE.pt_BR.md#push-de-achados-siem)
- Slack/Jira/ServiceNow notificações: [USAGE.pt_BR.md §5](USAGE.pt_BR.md#notificações)
- M365 permissões e consentimento: [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md)
- Scripts: `scripts/demo_vector_probe.py`, `scripts/demo_headless.py`, `scripts/notify_webhook.py`, `core/itsm_outbound.py`
- Fixtures: `tests/fixtures/pgvector_synthetic/schema.sql`, `tests/fixtures/pgvector_synthetic/`
- Guia de permissões M365: [docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md](docs/ops/M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md)
- Governance Lens: [GOVERNANCE_LENS_QUICKSTART.pt_BR.md](GOVERNANCE_LENS_QUICKSTART.pt_BR.md)

---

## Checklist de verificação (rode antes da demo)

```bash
# Lint + guarda de locale
uv run pytest -q tests/test_markdown_lint.py

# Guarda de locale pt-BR
uv run pytest -q $(git grep -l pt_BR tests | head -1)

# Verifique se todo comando, flag e arquivo citado existe
git grep "demo_vector_probe"
git grep "findings_push"
git grep "itsm_outbound"
git grep "M365_GRAPH_PERMISSIONS_AND_CONSENT"
```

---

**Lembrete de estado:** nenhum tenant real foi validado; todo comportamento verificado apenas contra Graph simulado. Não afirme validação.