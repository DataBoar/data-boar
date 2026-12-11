# Demo parceiro — postura pgvector sintética + push de achados (S1)

Runbook de **uma página** para laboratório: Postgres/pgvector sintético, caminho da sonda de exposição vetorial (#2488) e push opcional em **JSON do consumidor** (#2487 S1). As saídas são **metadados e scores** — não conclusão jurídica nem de higiene.

## O que mostrar

| Etapa | Evidência que o parceiro deve ver |
| ----- | --------------------------------- |
| Tabelas RAG | `kb` e `memory` (colunas de texto + `vector`) em `postgres_posture.rag.tables` |
| Risco no texto (fixture) | Marcadores sintéticos no SQL da fixture (`example.com`, telefone fictício) — o script de demo **não** imprime valores de célula |
| **Derived from PII** (V1) | `derived_from_pii: true` nas linhas `rag_table` quando a postura vê achados MEDIUM/HIGH na coluna de texto irmã (a demo injeta `SYNTHETIC_PROBE_FIXTURE` em cada tabela RAG detectada) |
| **V2 score** | `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids`, `vector_probe_v2_status` nessas linhas |
| Push S1 (opcional) | Um POST para mock em loopback com corpo `payload_template` (`new_items`, array `findings` só com metadados) |

**Embeddings V2:** sem um `vector_probe.embedding_url` HTTPS real num config de varredura completa, a demo usa **`stub://8`** — vetores unitários determinísticos, **sem HTTP ao modelo do cliente**. Score alto é **evidência para revisão**, não prova de dado sensível no embedding; score baixo não certifica coluna “limpa”. Ver [USAGE.pt_BR.md — T1.5b](USAGE.pt_BR.md#t15b--sonda-de-exposição-vetorial-opt-in-issue-2488) e `core/vector_exposure_probe.py`.

---

## 0. Pré-requisitos (host do operador)

Na raiz do repositório:

```bash
uv sync --extra postgres
```

É necessário **Podman ou Docker** (à sua escolha) e `psql` no `PATH`. Este documento **não** afirma que qualquer imagem de contêiner foi executada na sua máquina.

Defina a tag da imagem como parâmetro (exemplo):

```bash
export PGVECTOR_IMAGE="docker.io/pgvector/pgvector:pg17"
```

---

## 1. Postgres + pgvector descartável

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

---

## 2. Demo da sonda vetorial (caminho postgres posture)

```bash
uv run python scripts/demo_vector_probe.py --database-url "$DATABASE_URL"
```

Rótulo lógico do alvo (padrão `demo-pgvector`):

```bash
uv run python scripts/demo_vector_probe.py \
  --database-url "$DATABASE_URL" \
  --target-name demo-pgvector
```

Equivalente: omita `--database-url` se `DATABASE_URL` já estiver exportada.

### Como ler a saída

1. **`=== postgres_posture.rag ===`** — JSON das tabelas RAG (`schema`, `table`, `text_column`, `vector_column`, campos de exposição opcionais).
2. Enriquecimento por tabela com `vector_probe.enabled` true (o script liga com `embedding_url: stub://8`):
   - `derived_from_pii`
   - `v2_score`, `v2_rows_sampled`, `v2_nearest_row_ids`, `vector_probe_v2_status`
3. **`=== Excel posture rows (rag_table only) ===`** — mesmos sinais nas colunas do relatório: `Kind` = `rag_table`, `Derived from PII`, `V2 score`, `V2 nearest row ids`, etc. (ver `report.generator._postgres_posture_rows`).

Para espelhar o YAML de produção depois:

```yaml
vector_probe:
  enabled: true
  embedding_url: stub://8
  max_sample_rows: 50
  time_budget_seconds: 15
```

---

## 3. Opcional — push S1 para mock em loopback

A demo vetorial **não** chama `findings_push`; use uma **varredura mínima em filesystem** para exercitar **JSON do consumidor** (`payload_template`). Exige tier Pro+ com licença enforced — no lab use:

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

Espere JSON templado (só metadados): `new_items` / `prior_session` no topo e array `findings` com `stable_id`, `where`, `fresh` — sem texto amostrado. Contrato completo: [USAGE.pt_BR.md §5.2](USAGE.pt_BR.md#push-de-achados-siem).

---

## 4. Encerramento

Pare o mock com Ctrl+C. Remova o contêiner do banco (`podman rm -f demo-pgvector` ou `docker rm -f demo-pgvector`). Apague caminhos `demo-*` descartáveis se tiver criado.

---

## Referências

- Config e disclaimer da sonda: [USAGE.pt_BR.md — T1.5b](USAGE.pt_BR.md#t15b--sonda-de-exposição-vetorial-opt-in-issue-2488)
- Push / `payload_template`: [USAGE.pt_BR.md §5.2](USAGE.pt_BR.md#push-de-achados-siem)
- Script: `scripts/demo_vector_probe.py`
- Fixture: `tests/fixtures/pgvector_synthetic/schema.sql`