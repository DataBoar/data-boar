# Plan: Família PostgreSQL — matriz de compatibilidade + lentes de exposição/Storage/pgvector (#2410, épico T1)

<!-- plans-hub-summary: Épico T1 da família PostgreSQL — sub-matriz testada vs assumida das variantes (Supabase/Neon/AlloyDB + Redshift/Timescale/Greenplum/Yugabyte/Citus/Cloud SQL/Lakebase/EDB + Aurora/CockroachDB via #1361), dialetos de amostragem (TABLESAMPLE vs LIMIT) por variante, lente de exposição RLS/policy/SECURITY DEFINER/PostgREST, inventário e amostragem de Supabase Storage via API (reusa object_storage S3-compat + fallback REST), e pgvector/RAG (texto+chunks via scan_column; isolamento por RLS). Sem conector Postgres paralelo, sem tocar core/db_manager.py, sem Alembic/AsyncEngine, sem Opus. -->
<!-- plans-hub-related: PLAN_DATABASE_COMPAT_MATRIX.md, PLAN_OBJECT_STORAGE_CLOUD_CONNECTORS.md, PLAN_SQL_SAMPLING_SRE_AND_AUDIT_EVIDENCE.md, PLAN_1_9_DATA_EXPOSURE_INTELLIGENCE.md -->

- **Status:** In progress (T1.1 shipped 2026-11-30 — compatibility matrix + QA acceptance green; T1.2–T1.5 pending)
- **Date:** 2026-11-30
- **Authors:** Fabio Leitao (operator); arquiteto-senior (harness opencode)
- **Priority:** H1 (família Postgres — conector já é open-core; matrizes e lentes de exposição)
- **GitHub:** [#2410](https://github.com/DataBoar/data-boar/issues/2410) (épico T1) · [#1731](https://github.com/DataBoar/data-boar/issues/1731) (matriz Supabase/Neon/AlloyDB) · [#2403](https://github.com/DataBoar/data-boar/issues/2403) (variantes sem issue: Redshift/Timescale/Greenplum/Yugabyte/Citus/Cloud SQL/Lakebase/EDB) · [#1732](https://github.com/DataBoar/data-boar/issues/1732) (lente de exposição RLS/policy/SECURITY DEFINER/PostgREST) · [#1733](https://github.com/DataBoar/data-boar/issues/1733) (Supabase Storage) · [#1734](https://github.com/DataBoar/data-boar/issues/1734) (pgvector/RAG)
- **Cross-refs:** [#1361](https://github.com/DataBoar/data-boar/issues/1361) (CockroachDB/Aurora — wire-compat) · [#1083](https://github.com/DataBoar/data-boar/issues/1083) (access_exposure_flag genérico) · [#1667](https://github.com/DataBoar/data-boar/issues/1667) (Data Soup / object-storage) · `#2306` (object_storage — driver registry)
- **Complements (não substitui):** [PLAN_DATABASE_COMPAT_MATRIX.md](PLAN_DATABASE_COMPAT_MATRIX.md) (axis A plataforma × axis B engines, sparse A×B) · [PLAN_OBJECT_STORAGE_CLOUD_CONNECTORS.md](PLAN_OBJECT_STORAGE_CLOUD_CONNECTORS.md) (driver S3 e S3-compat) · [PLAN_SQL_SAMPLING_SRE_AND_AUDIT_EVIDENCE.md](completed/PLAN_SQL_SAMPLING_SRE_AND_AUDIT_EVIDENCE.md) (dialetos e `TABLESAMPLE`)

**Synced with:** [PLANS_TODO.md](PLANS_TODO.md)

---

## 1. Problem

O conector PostgreSQL **já existe** no `main`:

- `connectors/sql_connector.py` resolve `postgresql` → `postgresql+psycopg2` via `DRIVER_MAP` (linha 56); injeta `hostaddr` a partir de guard pins (#1586) e `options=-c statement_timeout=…` (SET LOCAL por sessão, linhas 615–619, 1096–1098, 1190–1192); `SCAN_FAILURE_REASON_SAMPLING_ERROR` é registrado como falha de coluna (#1140). **Verificado em `origin/main` em 2026-11-30.**
- `connectors/sql_sampling.py` planeja amostragem por dialeto: `postgresql`/`postgres` emite `TABLESAMPLE SYSTEM (p) … LIMIT n` quando metadata marca tabela grande; `duckdb` e `cockroachdb` usam só `LIMIT`; demais dialetos caem em `_plan_default_column_sample` (LIMIT ANSI). Percent controlado por `DATA_BOAR_PG_TABLESAMPLE_SYSTEM_PERCENT`. **Verificado em 2026-11-30.**
- `connectors/sql_table_row_estimate.py` lê `pg_class.reltuples` para Postgres; exceção vira `None`. Outros dialetos têm ramo próprio. **Verificado em 2026-11-30.**
- `core/findings_sink.py` já trata `postgresql` como tipo de alvo (`_SQL_TYPES`, `_SQL_URL_PREFIX` = `postgresql+psycopg2`, alias `postgres → postgresql`); `core/connector_registry.py` mapeia `postgresql → connector_postgresql` (linha 95); `core/extras_runtime.py` exige extra `postgres` (linha 22). **Verificado em 2026-11-30.**
- `core/scanner.py::scan_column` é o método determinístico usado para cada coluna (linha 104). **Verificado em 2026-11-30.**

Os dois desenhos rascunhos anteriores estão **fora de escopo** e devem ser **arquivados, não executados**:

| Rascunho | O que propôs | Por que está errado |
| -------- | ------------ | ------------------- |
| `docs/desenho/T1-PostgreSQL-Connector.md` | Novo `PostgresConnector` em `connectors/postgres_connector.py` com `psycopg3` async | Conector paralelo ao `SQLConnector` (regra dura) — Postgres já passa pelo `SQLConnector`. |
| `docs/desenho/T1-PostgreSQL-Support.md` | Migração do SQLite interno para Postgres via `Alembic` + `AsyncEngine` | Toca `core/db_manager.py` / SQLite interno (regra dura) e exige `Alembic`/`AsyncEngine` (regra dura). |

Este plano **substitui** os dois rascunhos e ancora o épico #2410 nas issues verdadeiras (#1731, #1732, #1733, #1734, #2403).

## 2. Decision (resumo executivo)

Cinco áreas (uma task [T1.x] por área, detalhadas na §4):

| Task | Área | Issue | Decisão |
| ---- | ---- | ----- | ------- |
| **T1.1** | Sub-matriz B-postgres (variantes × capacidades: conecta, descobre, amostra, estima, gotchas) | #1731 + #2403 | **Criar** `docs/DATABASE_COMPAT_MATRIX.md` (linha-por-variante, status `tested`/`assumed-wire-compat`/`not-tested`/`not-supported`) e alimentá-lo por smoke real em contêiner onde houver imagem; variantes sem ambiente ficam **explicitamente `not-tested`** (não assumir compatibilidade). |
| **T1.2** | Dialetos de amostragem | #1731 + #2403 | **Estender** `_plan_*_column_sample` com ramos explícitos para variantes onde `TABLESAMPLE`/`pg_class.reltuples` falham ou não existem (Redshift, Citus por enquanto; demais marcadas como **premissa a confirmar**); em falha → queda automática para `LIMIT` puro com teste que falha se a queda for removida. |
| **T1.3** | Lente de exposição RLS/policy/SECURITY DEFINER/PostgREST | #1732 | **Novo módulo** `core/postgres_exposure_lens.py` que correlaciona findings de alta sensibilidade com `pg_class.relrowsecurity = false`, `pg_policies` permissivos (`USING (true)`) e funções `SECURITY DEFINER` acessíveis; cruza com `information_schema.role_table_grants` para flag `public_readable` (reusa primitive do #1083 sem ampliar escopo de credencial). |
| **T1.4** | Supabase Storage — inventário SQL + coleta via Storage API | #1733 | **Inventário via SQL** do schema `storage` (metadados: bucket público, contagem, tamanho — **sem tocar conteúdo**). **Coleta de conteúdo** tenta `object_storage` driver `s3_compatible` (endpoint `https://<ref>.supabase.co/storage/v1/s3`); se S3-compat falhar, **fallback** explícito via `RestConnector` autenticado em `POST /storage/v1/object/{bucket}/{path}` (Storage API REST). **Nunca** manipular `storage.objects` direto. |
| **T1.5** | pgvector/RAG — texto, chunks, isolamento de tenant via RLS | #1734 | **Heurística** de tabela de RAG: `information_schema.columns` com `udt_name = 'vector'` + coluna irmã `text/varchar`. **Scan do texto** e dos chunks via `scanner.scan_column` (zero mudança de detecção). **Checagem de isolamento**: política de RLS na tabela de RAG filtra por tenant/owner? — reusa a primitive de T1.3. |

## 3. Não-objetivos (regras duras)

- **Não tocar** `core/db_manager.py` nem o SQLite interno (regra do épico #2410).
- **Não exigir** Opus (regra do épico #2410) — desenho + testes determinísticos via pytest + fixtures sintéticas; nenhum passo do plano requer modelo grande.
- **Não criar** conector paralelo ao `SQLConnector` para Postgres vanilla — todo alvo `type=database` + `driver=postgresql` (ou alias `postgres`) continua passando por `SQLConnector` + `sql_sampling` + `sql_table_row_estimate`.
- **Não usar** `Alembic` nem `AsyncEngine` — nenhuma migração, nenhum pool async (regra do épico #2410).
- **Não ampliar escopo de credencial** do scan Postgres (caveat explícito em #1083) — `pg_class`, `pg_policies`, `pg_proc`, `pg_namespace` são todos catálogos lidos pelo driver de leitura que o scan já usa; nada aqui exige escopo maior.
- **Não manipular** `storage.objects` direto (orientação explícita do Supabase Storage docs e do issue #1733).
- **Não duplicar** o `PLAN_DATABASE_COMPAT_MATRIX.md` axis A×B — esta camada é **dentro do eixo B**, focada na família Postgres.

## 4. Tasks

Cada task abaixo tem a forma recomendada do repo: objetivo, [V] verificações de código a fazer antes de propor, premissas a testar em contêiner, saídas (arquivo + linha por linha onde couber), e cross-refs.

### T1.1 — Sub-matriz B-postgres (variantes × capacidades)

- **Issue(s):** #1731 + #2403
- **Objetivo:** produzir `docs/DATABASE_COMPAT_MATRIX.md` (sem prefixo `plans/`), linha por variante Postgres, com colunas **fixas** (wire-protocol confirmado / smoke test rodado / modo de conexão testado / gotchas conhecidos) e **status por célula** (uma de `tested` / `assumed-wire-compat` / `not-tested` / `not-supported`).
- **Variantes a cobrir (ordem do plano):**
  - **Já cobertas pelo `SQLConnector` (status atual: `assumed-wire-compat` até smoke):** Postgres vanilla, CockroachDB (#1361), Aurora PG (#1361).
  - **Issue #1731 (testar Supabase/Neon/AlloyDB em 3 modos de conexão cada):** Supabase (direct / session pooler / **transaction pooler** com gotcha de prepared statements), Neon, AlloyDB.
  - **Issue #2403 (variantes sem issue, sem teste hoje):** Redshift, Timescale, Greenplum, YugabyteDB, Citus, Google Cloud SQL for PostgreSQL, Databricks Lakebase (#2298), EDB.
- **Premissas a confirmar (rodar em contêiner antes de gravar status `tested`):**
  - [V] Gotcha Supabase transaction pooler — `SQLConnector` usa `SET LOCAL statement_timeout` dentro de transação (linhas 1096–1098 e 1190–1192 de `sql_connector.py`); o pooler transacional pode **não suportar** prepared statements e/ou sessões persistentes. **Teste explícito** com um pooler transacional real ou stub equivalente. Se falhar, `LIMIT` puro via `connectors/sql_sampling.py` (sem `TABLESAMPLE`) é a única estratégia segura para esse modo.
  - [V] Redshift não suporta `TABLESAMPLE` (conforme docs AWS e como levantado em #2403); o estimador `pg_class.reltuples` precisa de fallback para `SVV_TABLE_INFO` (citado em #2403) ou `None`.
  - [V] Greenplum e YugabyteDB: confirmar `TABLESAMPLE` e `pg_class.reltuples` com a versão da imagem de teste.
- **Saídas:**
  - `docs/DATABASE_COMPAT_MATRIX.md` (novo; uma tabela por família — Postgres, MySQL/MariaDB, MSSQL, Oracle — e sub-tabela por variante Postgres).
  - Entry em `docs/plans/PLANS_TODO.md` (ver §6).
  - `python scripts/plans_hub_sync.py --write` (PLANS_HUB).
- **Testes:** `tests/acceptance/t1_postgres/test_postgres_family_matrix.py` — uma função de teste por variante, cada uma com `pytest.mark.smoke` ou `pytest.mark.not_tested` e **skip policy nunca silenciosa** (reusa padrão de `PLAN_DATABASE_COMPAT_MATRIX.md` § *Skip policy — never silent*).
- **Critério de aceite (issue #1731):** matriz com status real por variante; teste do gotcha Supabase nos 3 modos; entry em `PLANS_TODO`.

### T1.2 — Dialetos de amostragem por variante

- **Issue(s):** #1731 + #2403
- **Objetivo:** explicitar o dialeto de amostragem para variantes onde a strategy Postgres padrão (`TABLESAMPLE SYSTEM` em tabela grande + `LIMIT`) **falha ou não se aplica**, com **queda automática** para `LIMIT` puro e teste que falha se a queda for removida.
- **Arquivo a editar:** `connectors/sql_sampling.py`.
- **O que adicionar (sem reescrever o que já funciona):**
  - Ramos explícitos em `_plan_*_column_sample` (ou um helper `_plan_postgres_variant_column_sample(dialect, ...)`) para:
    - `redshift` — emite só `LIMIT` (sem `TABLESAMPLE`); documenta limitação.
    - `citus` — emite só `LIMIT` até confirmar `TABLESAMPLE` em imagens reais; marca como premissa a confirmar.
  - Estender `_sqlalchemy_sampling_dialect` e `_dbapi_sampling_dialect` para que cada variante Postgres seja compilável com o `sa_postgresql.dialect()` (todas as variantes falam SQLAlchemy `postgresql+psycopg2`); o que muda é só a estratégia.
  - Atualizar `core/scan_audit_log.py::_driver_implies_postgresql` (se houver impacto) — atualmente a checagem é por presença de substring `"postgres" / "psycopg" / "+pg"`; cobre Redshift/Timescale/Yugabyte via driver.
- **Estimador (`connectors/sql_table_row_estimate.py`):**
  - Para variantes onde `pg_class.reltuples` falha (Redshift), **queda explícita** para `None` em vez de levantar; o `SamplingManager` já trata `estimated_row_count=None` (sem quebrar o scan).
  - Para Redshift, registrar `scan_failures` com `reason="row_estimate_unavailable"` (não confunde com `sampling_error`).
- **Premissa a confirmar:** Citus e Greenplum retornam `pg_class.reltuples` em todas as tabelas (incluindo distribuídas); documentar o achado em `DATABASE_COMPAT_MATRIX.md`.
- **Saídas:**
  - `connectors/sql_sampling.py` com ramos por variante.
  - `connectors/sql_table_row_estimate.py` com fallback explícito e constante `REDSHIFT_NO_PG_CLASS_RELTUPLES`.
  - Testes em `tests/connectors/test_sql_sampling_postgres_variants.py` (ramo por variante; teste de queda que falha sem fallback).
- **Critério de aceite (issue #2403):** linha por variante na matriz (conecta / descobre / amostra / estima) com status real; teste de queda que falha se removido.

### T1.3 — Lente de exposição RLS/policy/SECURITY DEFINER/PostgREST

- **Issue(s):** #1732
- **Objetivo:** módulo `core/postgres_exposure_lens.py` que, **depois** do scan principal (reusa o `SQLConnector` já conectado), correlaciona findings de sensibilidade com catálogos Postgres para produzir sinal de **prioridade de risco**. **Sem ampliar escopo de credencial** (caveat do #1083).
- **Catálogos lidos (todos já acessíveis pelo driver de leitura):**
  - `pg_class.relrowsecurity` — flag por tabela; se `false` em tabela com finding de alta sensibilidade → sinal.
  - `pg_policies` — para cada tabela com RLS ligado, listar policies e sinalizar `USING (true)` ou ausência de filtro de tenant (`qual IS NULL`).
  - `pg_proc` — funções `SECURITY DEFINER` com `proacl` não-trivial; cruzar com `information_schema.role_routine_grants` para "função exposta a role amplo".
  - `information_schema.role_table_grants` — flag `public_readable` quando `grantee = 'PUBLIC'` em tabela com finding (primitive do #1083).
- **PostgREST (exposição automática via API REST/GraphQL):**
  - O Supabase expõe automaticamente toda tabela via PostgREST **se** RLS não bloquear. Não há `pg_catalog` para PostgREST; o sinal é **derivado**: tabela com RLS desligado E exposta pelo GRANT padrão (já coberto) já é o suficiente. **NÃO** adicionar chamada à Management API do Supabase (escopo de credencial separado, fora daqui).
- **Saída de finding:** adiciona campos opcionais ao dicionário que `SQLConnector` entrega ao `findings_sink` (campos `access_exposure_flag`, `policy_risk`, `security_definer_exposed`); **não toca** o schema SQLite sem ADR — segue o padrão do #1083 (enriquecimento, sem mudar contrato de persistência).
- **Arquivo novo:** `core/postgres_exposure_lens.py`.
- **Testes:** `tests/core/test_postgres_exposure_lens.py` — fixtures sintéticas em SQLite **não** cobrem (a lens é específica de Postgres); usar `tests/data/postgres_exposure/` com dumps `.sql` carregados em Postgres de teste. Sem teste para PostgREST (sem mock possível sem Management API).
- **Critério de aceite (issue #1732):** query determinística para `pg_tables` + `pg_policies`; detecção de policy permissiva; correlação com sensitivity_level existente; entry em `PLANS_TODO`.

### T1.4 — Supabase Storage via Storage API (não via `storage.objects`)

- **Issue(s):** #1733
- **Objetivo:** inventário de metadados do Supabase Storage via SQL (sem tocar conteúdo) + amostragem de conteúdo via API, com fallback explícito se S3-compat falhar.
- **Duas fases:**
  - **Fase A — Inventário via SQL (somente leitura, metadados):**
    - Conecta via `SQLConnector` no mesmo target Postgres (o `SQLConnector` já resolve `postgresql+psycopg2`); roda `SELECT bucket_id, name, public, file_size_limit, allowed_mime_types FROM storage.buckets` e `SELECT bucket_id, name, owner, metadata FROM storage.objects LIMIT N`.
    - **Não** lê conteúdo de objetos — só metadados.
    - Resultado: `inventory_rows` por bucket com `public: bool`, contagem, tamanho agregado.
  - **Fase B — Coleta de conteúdo (Storage API):**
    - **Tentativa 1 — S3-compat:** usa o driver `s3_compatible` de `connectors/object_storage_s3.py` apontando para `https://<ref>.supabase.co/storage/v1/s3` com credenciais `S3_ACCESS_KEY_ID`/`S3_SECRET_ACCESS_KEY` (Supabase emite par S3 no painel). **Premissa a confirmar:** Supabase Storage é S3-compatível para `ListObjectsV2` e `GetObject` — smoke test em uma instância real ou stub equivalente. Se não for, fallback abaixo.
    - **Tentativa 2 — REST (fallback):** usa `RestConnector` autenticado (`Authorization: Bearer <service_role_key>`) em `GET /storage/v1/object/{bucket}/{path}` e `POST /storage/v1/object/list/{bucket}` (paginação por `limit`/`offset`). Host allowlist obrigatório (`auth.allowed_hosts: ["*.supabase.co"]`).
    - **Nunca** manipular `storage.objects` direto.
- **Correlação com T1.3:** bucket `public=true` com documento sensível dentro dele é um sinal adicional (liga com a lente de exposição). Não é uma classe de finding nova — é um marcador opcional no inventário.
- **Saídas:**
  - Novo driver `supabase_storage` em `connectors/object_storage_driver.py` (registry) — registra como driver de primeira classe, **não** como subclass de `S3Driver`. Config: `driver: supabase_storage`, `endpoint: https://<ref>.supabase.co/storage/v1`, `bucket: <name>`, `auth: { allowed_hosts: ["*.supabase.co"] }`.
  - **OU** — se S3-compat funcionar para o Supabase — usar `driver: s3_compatible` com `endpoint` apontando para o endpoint S3 do Supabase. **Decisão depois do smoke de premissa.**
  - Testes em `tests/acceptance/t1_postgres/test_supabase_storage_inventory.py` (fase A) e `tests/connectors/test_supabase_storage_smoke.py` (fase B) — marcados `skip:not-tested` quando não houver ambiente Supabase real.
- **Critério de aceite (issue #1733):** inventário via SQL do schema `storage`; amostragem de conteúdo via API (não `storage.objects`); correlação opcional com T1.3; entry em `PLANS_TODO`.

### T1.5 — pgvector/RAG (texto, chunks, isolamento por RLS)

- **Issue(s):** #1734
- **Objetivo:** detectar tabelas de RAG/embeddings e scanear texto+chunks (não embeddings) como coluna comum; checar isolamento por RLS.
- **Heurística de tabela de RAG:**
  - `information_schema.columns` onde `udt_name = 'vector'` **E** existe coluna irmã `text`/`varchar`/`bytea` na mesma tabela.
  - **Não** escanear a coluna `vector` (representação numérica — fora de escopo, alinhado com #1734).
- **Scan do texto e dos chunks:**
  - Reusa `scanner.scan_column(column_name, sample, connector_data_type=…)` — zero mudança de detecção.
  - Sample via `SQLConnector` (já trata `text`/`varchar`).
- **Checagem de isolamento:**
  - Para cada tabela detectada como RAG, **reusa** `core/postgres_exposure_lens.py` de T1.3 para sinalizar:
    - RLS desligado em tabela com finding de alta sensibilidade → `access_exposure_flag = public_readable`.
    - Policy sem filtro de `tenant_id`/`owner_id` em coluna de RAG → `policy_risk = permissive_no_tenant`.
  - Sem nova query ao catálogo — reusa as primitives de T1.3.
- **Premissa a confirmar:** tabelas de RAG têm coluna `vector` (pgvector) e coluna de texto irmã no **mesmo schema** — smoke test em pelo menos uma base real (Supabase RAG example ou similar).
- **Saídas:**
  - Detector heurístico em `core/postgres_exposure_lens.py` (extensão do módulo de T1.3) ou em `core/rag_table_detector.py` (escolha no desenho da task).
  - Testes em `tests/core/test_rag_table_detector.py` — fixtures com tabela `documents(id uuid, embedding vector(1536), content text)` e casos negativos.
- **Critério de aceite (issue #1734):** heurística `vector + coluna de texto`; scan via `scan_column`; checagem de policy reusando T1.3; entry em `PLANS_TODO`.

## 5. Sequência sugerida

A ordem **minimiza retrabalho** entre tasks (T1.3 e T1.5 compartilham primitive; T1.4 pode começar depois de T1.1; T1.2 depende só de smoke de premissa):

1. **T1.1** — criar `DATABASE_COMPAT_MATRIX.md` e rodar smokes de premissa (Supabase transaction pooler, Redshift, Citus). Saída: matriz inicial com status `assumed-wire-compat` até confirmação.
2. **T1.2** — adicionar ramos de amostragem por variante em `sql_sampling.py` (a partir dos achados de T1.1). Sem dependencia de T1.3/T1.4/T1.5.
3. **T1.3** — `core/postgres_exposure_lens.py` com catálogos `pg_class` + `pg_policies` + `pg_proc`. Saída: lens isolada, testada em Postgres real.
4. **T1.5** — `rag_table_detector` reusando T1.3 (sequência pequena).
5. **T1.4** — driver `supabase_storage` ou decisão de usar `s3_compatible` puro (depende do smoke de premissa em T1.1 sobre Supabase S3-compat).

T1.1 e T1.2 podem ser implementadas na **mesma PR** se a matriz de T1.1 já embute as decisões de T1.2 (ramo de amostragem por variante). T1.3 e T1.5 idem. **Ritual:** todas entram na PR única do épico #2410 (não abrir PR por task individual — regra do `dispatch discipline` do AGENTS.md).

## 6. Acceptance criteria (resumo)

- [ ] `docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md` existe com `<!-- plans-hub-summary: … -->` (este arquivo).
- [ ] `docs/DATABASE_COMPAT_MATRIX.md` existe com sub-tabela da família Postgres e status `tested` / `assumed-wire-compat` / `not-tested` / `not-supported` por variante (T1.1).
- [ ] Teste do gotcha Supabase transaction pooler (3 modos) — falha se o conector Postgres usar prepared statements em modo transaction (T1.1).
- [ ] Ramos de amostragem para Redshift e Citus em `connectors/sql_sampling.py`; teste que falha se a queda para `LIMIT` for removida (T1.2).
- [ ] `core/postgres_exposure_lens.py` com sinal `access_exposure_flag` derivado de `pg_class.relrowsecurity` + `pg_policies` (T1.3).
- [ ] Smoke test Supabase Storage (S3-compat ou REST) — nunca via `storage.objects` direto (T1.4).
- [ ] `rag_table_detector` heurístico + scan do texto/chunk via `scan_column` + checagem de policy reusando T1.3 (T1.5).
- [ ] `python scripts/plans_hub_sync.py --write` e entry em `docs/plans/PLANS_TODO.md` (ver §7).
- [ ] `./scripts/check-all.sh` exit 0 no SHA final.

## 7. Entradas em `docs/plans/PLANS_TODO.md`

Adicionar **uma única seção** sob `[H1]` (família Postgres — conector já é open-core; matrizes e lentes de exposição):

```markdown
### PostgreSQL family — [#2410](https://github.com/DataBoar/data-boar/issues/2410) – [PLAN_POSTGRES_FAMILY_COMPAT.md](PLAN_POSTGRES_FAMILY_COMPAT.md)

**Status:** Not started (plan scaffold, 2026-11-30). Épico T1 substitui os dois rascunhos anteriores ([T1-PostgreSQL-Connector.md](../desenho/T1-PostgreSQL-Connector.md) e [T1-PostgreSQL-Support.md](../desenho/T1-PostgreSQL-Support.md), ambos fora de escopo).

| Phase | To-do | Status |
| ----- | ----- | ------ |
| T1.1 | Criar `docs/DATABASE_COMPAT_MATRIX.md` (sub-tabela família Postgres) + smoke de premissa (Supabase transaction pooler, Redshift, Citus) | ⬜ Pending |
| T1.2 | Ramos de amostragem por variante Postgres em `connectors/sql_sampling.py` + teste de queda para `LIMIT` | ⬜ Pending |
| T1.3 | `core/postgres_exposure_lens.py` — RLS/policy/SECURITY DEFINER (reusa primitive do #1083 sem ampliar escopo de credencial) | ⬜ Pending |
| T1.4 | Driver Supabase Storage (s3_compat ou REST) — inventário via SQL + coleta via API; nunca `storage.objects` direto | ⬜ Pending |
| T1.5 | `rag_table_detector` (pgvector + coluna de texto) — scan via `scanner.scan_column`; checagem de policy reusa T1.3 | ⬜ Pending |
| Hub  | `python scripts/plans_hub_sync.py --write`; PLANS_HUB fresh | ⬜ Pending |
```

**Ritual:** entra na PR única do épico #2410; não abrir PR por task individual.

## 8. Cross-refs e fora-de-escopo

- **#1083** (`access_exposure_flag`) — T1.3 reusa o conceito e o primitive; **não** propõe mecanismo novo.
- **#1361** (CockroachDB/Aurora) — T1.1 herda o status `assumed-wire-compat` documentado lá e adiciona smoke real.
- **#1667** (Data Soup) — T1.4 é a fatia Supabase Storage; demais fontes de Data Soup seguem no backlog de #1667.
- **Fora de escopo:** migração do SQLite interno para Postgres (regra dura); conector Postgres paralelo (regra dura); `Alembic` / `AsyncEngine` (regra dura); expansão de escopo de credencial do scan (caveat de #1083).
