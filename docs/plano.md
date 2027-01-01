# Plano do projeto Data Boar

**Atualizado:** 2026-12-01 (fila 5.x; indicadores de 2026-11-30: 1.1, 1.3 e 1.4, fila do v1.8.1 e trilhas; base: `origin/main` fa91e027). As seções 2 a 5 e 7 são a foto de 2026-11-18 e **não foram reconferidas**
**Fontes:** milestones e issues do GitHub (`DataBoar/data-boar`), `docs/plans/PLANS_TODO.md` e `docs/plans/PLAN_M365_GRAPH_CONNECTORS.md`.
**Papel deste arquivo:** visão de gestão por entregável (milestone). O detalhe de cada plano técnico continua em `docs/plans/PLAN_*.md`, e `PLANS_TODO.md` segue como espelho de execução. Este arquivo não os substitui.

Legenda: [V] verificado (GitHub ou execução) · [H] hipótese ou não verificado. As contagens são de **issues, sem pull requests**, lidas com `gh` em 2026-11-18. Os totais por milestone que o GitHub mostra (238, 25, 9, 7 e 336) incluem também PRs ligadas ao milestone, por isso diferem destes. Milestones sem data de entrega não têm prazo registrado.

## 1. Indicadores [V]

### 1.1 Projeto inteiro, desde o início

- **Issues (30/nov):** 783 fechadas de 1.173 (66,8%); 390 abertas.
- **Pull requests (30/nov):** 982 mescladas; 7 abertas.
- **PLANS_TODO** (painel gerado por script): 189 de 308 linhas concluídas (61%), 119 incompletas, sendo 24 no horizonte H0 e 28 no H1. O painel não foi validado linha a linha: de 6 linhas H0 listadas como pendentes, 5 já estavam fechadas no GitHub (a #756 segue aberta).

### 1.2 Já entregue (milestones fechados)

| Milestone | Issues fechadas | Itens com PRs (GitHub) |
|---|---:|---:|
| v1.7.4 | 16 | 25 |
| 1.7.4.post9 | 9 | 9 |
| v1.8.0-beta | 2 | 7 |
| v1.8.0 | 222 | 238 |
| **Total entregue** | **249 (100%)** | 279 |

### 1.3 Fase atual (v1.8.1 a v1.8.5): 57 de 453 fechadas (12,6%), em 13/dez (contagem dos marcos no GitHub)

| Milestone | Fechadas | Abertas | Pronto | Foco |
|---|---:|---:|---:|---|
| v1.8.1 | 44 | 57 | 43,6% | Release 1.8.1 e demo na VPS; a imagem 1.8.1 já roda na demo |
| v1.8.2 | 7 | 139 | 4,8% | Conector Microsoft 365, empacotamento e segurança de integridade |
| v1.8.3 | 4 | 41 | 8,9% | Desempenho do estágio Rust e licenciamento |
| v1.8.4 | 0 | 76 | 0,0% | SDK de plugins |
| v1.8.5 | 2 | 83 | 2,4% | Observabilidade, portabilidade (wheelhouse) e autoauditoria |

### 1.4 Fora de versão

- **Sem milestone:** 470 fechadas, 32 abertas. É a maior parte do que já foi feito sem estar ligado a uma versão do roadmap.
- **Milestone `backlog`:** 11 fechadas, 22 abertas.

Conferência (30/nov): 249 + 53 + 11 + 470 = 783 fechadas; 336 + 22 + 32 = 390 abertas; total 1.173.

**[2280.12] #2560 (P1, 13/dez):** membro de ZIP/TAR/7z acima do limite é pulado sem aviso; fazer antes de aceitar ZIP no upload.

**Fora deste plano até 12/dez, abertas no marco v1.8.1 (P1):** #2544 (`docker run … demo` não funciona) e #2545 (`POST /scan_pdf` responde 202 e não gera PDF). Alinhamento dos documentos de marcos: #2542.

## Fila atual do v1.8.1: recorte tático (30/nov/2026)

Recorte operacional, subordinado a `docs/plans/PLANS_TODO.md` (fonte única de situação e sequência dos planos); se divergirem, vale o `PLANS_TODO` e este arquivo se corrige. A ordem abaixo ainda não foi confrontada linha a linha com ele. Estados conferidos no GitHub em 30/nov [V]: 42 issues fechadas e 22 abertas no v1.8.1 (65,6%; uma das abertas é a de registro, #2224). Nenhum épico foi concluído com a PR #2421.

| Ordem | Entrega | Issues e PRs | Estado | Quem |
|---:|---|---|---|---|
| 1 | Guia de integração (EN e pt-BR, linha 43) ainda diz que Azure Blob e GCS são Pro; são Enterprise. Conferir `docs/desenho/2306.md` e a ADR-0064. Na mesma PR: este plano, `operacao.md`, auditorias, visão e custos | #2306 (Refs) | PR #2382 mesclada em 26/nov [V]; o texto do guia não foi reconferido; #2306 aberta | opencode; branch, commit e push com o operador |
| 2 | Paridade do prefiltro: corrigir o estágio Rust sem estreitar o Python; teto de testes pulados sem subir; conferir 5 achados da segunda opinião | PR #2378 (#2186, #2246) | Mesclada em 27/nov [V]; #2186 segue aberta (repin do benchmark), #2246 fechada | opencode; Hermes revisa |
| 3 | Correções de segurança (detalhe reservado): CI vermelho e revisão a refazer no SHA certo | PR #2379 (#2239, #2259, #2253) | Mesclada em 28/nov [V] | opencode; Hermes revisa; merge do operador |
| 4 | Dependências numa PR própria, com selo; Python 3.15 (#2314) vai para o v1.8.2 | PRs #2315 a #2318 | Parcial: #2391 mesclada em 29/nov (Refs #2317, #2318); #2316 aberta | operador autoriza |
| 5 | Faxina de SMB, testes e CI; o que tocar gate vai em PR separada, com selo | #2238, #2305, #2249, #2267, #2295 | Concluída: PRs #2408 (código) e #2409 (gate) mescladas em 30/nov; as 5 issues fechadas [V] | opencode |
| 6 | Invariantes do produto (P0); parte depende de decisão do operador | #2364 | Não iniciada | arquiteto, depois dev |
| 7 | Limite por varredura; depois fechar o épico de object storage | #2313, #2306 | Não entregue | dev |
| 8 | Conferência de release: changelog, notas e docs contra o intervalo da tag anterior (skill `auditar-release` do PA); o PM chama antes do builder; relatório `READY|NOT READY` na issue da versão, evento `release-auditada` | PA FabioLeitao/projectAgents#167 | Bloqueada: skill ainda não existe (épico do PA, com o pa-pm) | auditor externo (Hermes/opencode), TUI no herdr |
| 9 | Empacotamento | #2189, #2156 | Não iniciada | dev |
| 10 | Corrigir contagem de skips do CI: remover 30 casos vacuos e separar os 7 `xfail` pendentes do teto — destrava testes TDD antes do código (#2400) | [5.2] #2401 | PR #2402 mesclada em 30/nov; falta conferir o aceite e fechar a #2401 | dev externo (opencode) |
| 11 | Gate: o passo Rust Build do `check-all.sh` busca as crates travadas antes de ficar offline (sem isso o pré-voo falha em cache frio) | #2417 | Feita: PR #2421 mesclada em 01/dez/2026 (590e1c86), issue fechada. A PR levou também o rascunho não revisado do desenho da #2367 | dev externo (opencode) |

### Ordem da v1.8.1 (14/dez/2026, comentários da #2520)

Vale sobre a tabela de 30/nov acima, que fica como histórico.

| Ordem | Entrega | Issues |
|---:|---|---|
| 1 | ODF 1.4 cifrado e limites de descompressão | PR #2569 |
| 2 | Segurança: advisory GHSA-pqjm-vwqp-w7q3 (correção pequena na 1.8.1; detalhe só no advisory) e demais advisories em rascunho; política de host nos envios autenticados | #2578 |
| 3 | Integração: MinIO real, demo pelo Docker, drivers NoSQL pelo `/extras` (imagem continua leve) e Datadog | #2519, #2544, #2518, #2521 |
| 4 | Demo com upload, como já priorizada | #2280, #2288, #2324, #2540 |
| 5 | O relatório diz o que não leu | #2524, #2570, #2560 |
| 6 | O que se anuncia e o que se instala | #2579, #2525, #2526 |
| 7 | Texto das recomendações do relatório (veio da v1.8.3) | #2527 |
| 8 | Ensaio, empacotamento e publicação | #2541, #2189, #2156 ✅ (PR #2659, 28/dez), #2520 |
| Se couber | Senão vai para a v1.8.2 | #2583 |

#2537 espera decisão do titular.

### Item à parte (aberto em 30/nov, fora da ordem acima)

| ID | Entrega | Issue | Estado | Quem |
|---|---|---|---|---|
| 5.3 | Paridade `.ps1`/`.sh`: levar ao `check-all.ps1` o passo Rust Build (#2186), com `cargo fetch --locked` antes do modo offline; teste em `tests/test_scripts.py` e linha no `PLANS_TODO.md` ligando os dois arquivos. Vale o comentário de correção da issue, não o texto original | #2420 | Não iniciada; PR própria, depois da #2421 | dev externo (opencode) |
| 5.4 | Teste instável: `test_measure_tcp_rtt_ms_localhost_is_fast` fecha o socket antes de a thread de aceite configurar o timeout (pré-voo build 18 vermelho) | #2424 | PR #2427 mesclada em 01/dez; #2424 fechada [V] | dev externo (opencode) |
| 5.5 | Dívida de lint: os três erros de `pyright` em `tests/test_scripts.py` e `tests/test_scan_plan.py` | #2425 | PR #2427 mesclada em 01/dez; #2425 fechada [V] | dev externo (opencode) |
| 5.6 | Dívida de lint: demais erros de `pyright` em `tests/` (265) e decisão sobre um gate; precisa de desenho em lotes antes de implementar | #2426 | Não iniciada | a definir |
| 5.7 | CI: `apt-get update` estoura os 420 s no runner; falta confirmar a causa; PR dedicada de gate, com selo | #2428 | Não iniciada; a #2427 já foi mesclada | dev externo (opencode) |
| 5.8 | Transformar as lições de 01/dez em testes, gates ou regras | #2429 | Não iniciada | gestão (arquiteto-senior) |
| 5.9 | Endurecer a regra de merge autônomo e alinhar ADRs antes de instalar o `merge-green --pm` | #2431 | Não iniciada | gestão (arquiteto-senior) |
| T1.6 | Ligar a lente de exposição, o inventário de Storage e o detector RAG à varredura (inclui R1: coluna `id` de `storage.buckets`; R2: `table_privileges`) | #2432 | Mesclado na PR épica #2436 | backend |
| T1.7 | Fazer o T1.2 (Redshift e Citus) valer na varredura | #2433 | Mesclado na PR épica #2436 | backend |
| T1.8 | Varredura principal não amostra a coluna pgvector | #2434 | Mesclado na PR épica #2436 | backend |
| ~~T1.9~~ | ~~CI: serviço PostgreSQL para os testes de lente~~ Cancelada por ordem do operador (2026-12-02): sem Postgres nem contêiner no CI. O live roda local e descartável, com a saída colada na PR. ID não volta. | #2435 | Encerrada, não planejada | backend |
| T1.11 | Manifesto de integridade git-ignored entra no wheel da release (risco alto; merge do operador) | #2449 | Em revisão (PR #2453) | backend |
| T1.12 | Acabamento do teste live de postura (N1 a N3 da revisão da #2448) | #2450 | Em revisão (PR #2453) | backend |
| T1.13 | Teste live de postura PostgreSQL só no bump de versão, pelo Maestro; fora do CI e do check-all (ordem do operador, 2026-12-02) | #2451 | Em revisão (PR #2453) | backend |
| T1.10 | Higiene do teste live de postura PostgreSQL (achados da cyber na #2436); entra antes das demais trilhas T | #2439 | Mesclada na PR #2448 | backend |
| T16.1 | SDK: mover os pins L1 e L3 e validar a saída real do produtor | #2458 | Pronta para PR (branch) | backend |
| T16.2 | SDK: UUID próprio como `session_id` na projeção do plano de metadados | #2456 | Pronta para PR (branch) | backend |
| T17.1 | **P0** Varredura: DOCX, PPTX, XLSX e ODF com senha não são lidos com `file_scan.file_passwords` | #2459 | Não iniciada | backend |
| T18.1 | **P0** Licenciamento: reservar marca e copyright do nome, logos e mascote; alinhar NOTICE, FAQ e MASCOT | #2457 | Não iniciada | gestão (project-manager) |
| 5.10 | Skills agnósticas no repo (`.agents/skills`) e skill `operar-data-boar` (renomear a issue para `[5.10]`) | #2455 | Não iniciada | gestão (arquiteto-senior) |
| 5.11 | Testes faltantes: `record_target_origin` e a propagação de `OperationalError` (renomear para `[5.11]`) | #2463 | Não iniciada | backend |
| 5.12 | **P0** Catálogo de extras para instalação por pipx/PyPI no 1.8.1 (renomear para `[5.12]`) | #2464 | Não iniciada | gestão (arquiteto-senior) |
| 5.13 | **Segurança de dependências:** filelock 4.2.10 → 4.3.0 em `uv.lock`, `pylock.toml` e `requirements.txt` (60 avisos no OSV derrubavam o CI de todo PR). PR #2465 do Dependabot fechado como substituído | #2466 | Mesclado (PR #2467, 07/dez) | backend |
| 5.14 | Comentário desatualizado em `.github/dependabot.yml:40-44` (filelock 4.x e snowflake); sugestão S2 da revisão do #2467 | #2469 | Não iniciada (trilha rápida) | gestão (project-manager) |
| 5.15 | CI: `operator-gated-pr-guard.yml` termina em `startup_failure` em todo PR | #2470 | Não iniciada | backend |
| 5.16 | **Segurança:** o fallback Python do gate de confiança do guest (`core/sdk/mutual_attestation.py`) vira lista de permissão igual à do Rust (PR #2468), com teste de paridade com e sem a extensão, a decisão sobre `trust_level` ou `trust_state` e a docstring do dogfood corrigida. Antes de qualquer chamador de produção do dogfood. *(pedida pelo revisor-senior na revisão do PR #2468, S1)* | #2471 | Não iniciada; precisa de desenho | backend |

## Trilhas aprovadas (ordem do operador, 30/nov/2026)

**Sequência das trilhas (ordem do operador, 2026-12-01):** T1 e T2 juntas na PR épica #2436; depois **T8** (Microsoft 365: #2260 é a P1, a prova real exige o login por código de dispositivo do operador; depois #2272, #2266, #2262), **T7** (Azure: reproduzir a #2369 com um teste antes de qualquer trabalho; só então a #2368), e por último **T4, T5 e T6** (precisam de definição: #1730 é pesquisa e as ondas do CRM não estão definidas). **T3 (#2367) fora da fila**: candidato de diagnóstico automático, sem defeito reproduzido, com o rótulo `aguardando-decisao` até o operador decidir. Cada trilha é uma PR épica com `Closes` das suas issues, pelo fluxo completo. T9 a T13 ficam para depois, quando forem quebradas em tarefas.

Estados conferidos por issues e arquivos no `origin/main` em 30/nov; "não iniciada na trilha" não exclui código anterior a ela.

| Trilha | Conteúdo | Estado [V] |
|---|---|---|
| T0 | Fechar o v1.8.1 | Em andamento: 42 fechadas, 22 abertas |
| T1 | PostgreSQL: compatibilidade | T1.1 (#2411) e T1.2 (#2413) mesclados; o T1.2 **não é exercido pela varredura** (T1.7, #2433). PR épica #2436 mesclada (T1.6 a T1.8 e documentação #2422). T1.10 mesclada na #2448; T1.9 cancelada. O épico #2410 fecha sem ela. |
| T2 | PostgreSQL: exposição e RAG | **Não entregue.** Código mesclado dentro do épico T1 (T1.3 #2414, T1.4 #2415, T1.5 #2416), mas a lente de exposição, o inventário de Storage e o detector RAG não são chamados pela varredura (só testes e, no caso da lente, o detector RAG os importam). Há ainda 7 defeitos relatados por auditor, não conferidos. Ninguém trabalhando; falta o plano para aprovação |
| T3 | Contrato de credencial (#2367) | Desenho e plano na PR #2421; implementação não iniciada |
| T4 | HubSpot (#1730) | Não iniciada na trilha; já existe `connectors/hubspot_connector.py` |
| T5, T6 | CRM, ondas 1 e 2 (fecha o #2013) | Não iniciada: #2014 a #2017 e #2404 a #2407 abertas; divisão em ondas não definida |
| T7 | Azure | Leitura de Blob entregue antes da trilha (#2307); autenticação aberta (#2368, #2369) |
| T8 | Microsoft 365 | Leitor delegado entregue antes da trilha (#2261); #2260, #2262, #2266 e #2272 abertas |

**Tarefas da T8 (desenhos em `docs/desenho/T8.*.md`):**

| ID | Tarefa | Issue | Estado | Área |
| --- | --- | --- | --- | --- |
| T8.1 | Fase 0: prova real em modo delegado, pasta sintética (precisa do login por device code do operador) | #2260 | Desenho pronto | gestão (project-manager) |
| T8.2 | Origem do conector nos achados e no relatório (tarefa mista) | #2272 | Em revisão (PR #2453) | backend, ux |
| T8.3 | Governança do Microsoft 365 (documentação) | #2266 | Em revisão (PR #2453) | gestão (project-manager) |
| T8.4 | Modo app-only (risco alto; fases na mesma PR épica) | #2262 | Em revisão (PR #2453) | backend |

| T9 a T13 | Pesquisa, bases vetoriais, extras, Google Workspace, ITSM | Não iniciada (ex.: #2298, #1158, #534, #535 abertas); divisão por trilha não detalhada |
| T15 | Vertical "intermediário que ingere dados de terceiros" (reunião de 02/dez), épico #2444, **depois da T1 e das trilhas em andamento**; PR única do épico a confirmar pelo operador | Não iniciada; ordem: #2442 (Data Chewing, nome provisório), #2440 (pseudo-anonimização e desanonimização com as gêmeas Clojure, licenciadas e opt-in), #2306 e #2313 (S3/MinIO com http interno), #2358 (só pesquisa e plano), #2441 (profundidade BACEN 4.893 e PCI), #2443 (use case, EN e pt-BR). Cada frente leva seu `PLAN_*.md`; sem draft; `check-all` 0 no SHA exato. Dependências do lado do Boar **a conferir no código** [H]: linhas alinhadas por registro (o L3 emite uma célula por coluna) e `co_columns` no manifesto L1. Possível ligação com a T1: Postgres gerenciado pago no tier pago, a confirmar |

A tabela de trilhas dá a T1 e a T2 o escopo que o épico #2410 e o `PLANS_TODO.md` juntaram como T1.1 a T1.5; o `PLANS_TODO.md` ainda marca T1.2 a T1.5 como pendentes e precisa ser corrigido.

**Depois do v1.8.1:** autenticação do Azure (#2369, #2368), logo depois de a demo ir para a VPS (estado não conferido [H]); arquitetura #2366, #2367, #2365; #2371; PostgreSQL e pgvector (#1731, #1732, #1734) e #2297.

**Decisões do operador em aberto:** tirar do v1.8.1 os itens de pesquisa, comerciais e de processo (#2321 a #2325, #2297 a #2299, #1731, #1732, #1734, #1446, #2140, #2303, #2276); destino de #2376, #2273 e #2183; repin do benchmark (#2186); subpacotes da #2185; alvo do delta do wheelhouse; branches e stashes antigos (backup antes de remover).

## Épica da POC enterprise: integrações de saída e sonda de vetores (T19, ordem do operador, 09/dez/2026)

Parceiro enterprise (plataforma: Postgres + pgvector, S3 compatível). **Uma PR épica** (`Closes #2487` e `Closes #2488`), sem draft, `check-all` 0 no SHA exato, revisão só pré-PR e pós-PR. Executor da implementação: **Cursor composer-2.5**, por ordem do operador de 09/dez (velocidade, como na #2436); justificativa por tarefa na issue. Signal e WhatsApp ficam fora. Demo: Postgres+pgvector sintético (`kb`, `memory`) varrido ponta a ponta, com tabela RAG achada, PII no texto, flag de derivada de PII, sonda V2 com score e push S1 a um endpoint de teste. Opt-in desligado por padrão e nenhum valor de PII em log.

| ID | Tarefa | Issue | Demo | Área |
| --- | --- | --- | --- | --- |
| T19.1 | S1: push genérico HTTPS com payload templado, token por variável de ambiente, retry e redação (estende `core/findings_push.py`) | #2487 | sim | backend |
| T19.2 | V1: flag de proveniência "derivada de PII" na tabela/coluna vector | #2488 | sim | backend |
| T19.3 | V2: sonda canário por vizinho mais próximo com o mesmo modelo do cliente (stub de embedding no teste) | #2488 | sim | backend |
| T19.4 | Fixture Postgres+pgvector sintético estilo Cortex e roteiro da demo ponta a ponta | #2487, #2488 | sim | qa |
| T19.5 | `PLAN_OUTBOUND_INTEGRATIONS_SIEM_ITSM_CHAT.md` e `PLAN_VECTOR_EXPOSURE_PROBE.md` (+ `plans_hub_sync`, `PLANS_TODO`) | #2487, #2488 | sim | gestão |
| T19.6 | S2: notificação Slack (contagens e identificadores, nunca PII) | #2487 | depois | backend |
| T19.7 | S3: incidente Jira e ServiceNow, dedupe por id estável | #2487 | depois | backend |
| T19.8 | V3: spike de inversão de embedding, só medido, sem promessa de produto | #2488 | depois | backend |
| T19.9 | O2489: opt-in `allow_insecure_http` + `allow_private_networks` para endpoint S3-compatible privado em HTTP (lab) | #2489 | não | backend |
| T19.10 | pre-LLM text/stream scan via stdin e API (`--scan-stdin`, `POST /scan-text`), so classes de achado, sem valores | #2490 | sim | backend |

Itens abertos depois desta tabela (acrescentados em 12/dez/2026):

| ID | Tarefa | Issue | Demo | Área |
| --- | --- | --- | --- | --- |
| T19.11 | `/scan-text`: limitador de requisições próprio e limite de corpo coerente (fechada) | #2498 | não | backend |
| T19.12 | Office/vetor: tipagem (pyright zero) e testes de fingerprint e decifração | #2499 | não | backend |
| T19.13 | Teste do man7 não varre `.claude/` | #2504 | não | qa |
| T19.14 | `test_d2259_8` determinístico com requisição de fora | #2507 | não | qa |
| T19.15 | `/scan-text`: follow-ups da revisão do PR #2503 | #2509 | não | backend |
| T19.16 | ODF 1.4 cifrado (AES-GCM + Argon2id) | #2513 | não | backend |
| T19.17 | Testes do `SET LOCAL statement_timeout` | #2517 | não | backend |
| 5.20 | `test_D2306_0a` determinístico com requisição de fora | #2479 | não | qa |
| T20.1 | NIST AI RMF 1.0 por subcategoria no primer | #2497 | não | gestão (project-manager) |
| T21.1 | Auditoria de utilidade dos testes e gates (parada até ordem) | #2500 | não | adiada (gestão) |

Ordem: T19.5 → desenhos (S1, V1, V2) → testes do QA → T19.1 → T19.2 → T19.3 → T19.4; depois T19.6, T19.7, T19.8; T19.9 com a mesma PR épica. Perguntas ao cliente: P18 e P19 (seção 8).

| ID | Tarefa | Issue / fase | Demo | Área |
| --- | --- | --- | --- | --- |
| T8.M1 | App-only SharePoint / OneDrive (`auth.mode: app_only`) | #2262 (fase 1c) | não (só Graph simulado) | backend |
| T8.M2 | Varredura incremental Graph delta | fase 1b | não | backend |
| T8.M3 | Correio Exchange Online (`exchange_online`) | fase 2 | não | backend |
| T8.M4 | Guia de permissão e consentimento (EN + pt-BR) | #2266 (fase 3) | não | gestão |

Estado T8.M1–T8.M4: **pendente** de validação em tenant real; implementação na PR épica `epica/2487-2488-saida-e-sonda` (T8.M1 já em `main` via PR #2453, **não testado** em tenant de trabalho).

## 2. Épico em andamento: leitor Microsoft 365 via Graph (#2206, milestone v1.8.2)

| ID | Entrega | Estado |
|---|---|---|
| 2206.0 (#2260) | Fase 0: prova real em modo delegado contra OneDrive pessoal | Provada na máquina de desenvolvimento e na VPS [V]; a issue ainda está aberta e deve ser fechada com a evidência |
| 2206.1 (#2261) | Fase 1: leitor `sharepoint_online`, modo delegado, Enterprise | Concluída: PR #2265 mesclada em 17/nov [V] |
| 2206.7 (#2269) | Correção do cache do token (só toca arquivo com marcador do Boar) | Concluída: PR #2271 mesclada em 18/nov [V] |
| 2206.2 (#2262) | Fase 1c: app-only para tenant de trabalho | Implementado na PR #2453 conforme O-1 a O-7 (`Files.Read.All`; só certificado; `User-Agent` no formato da Microsoft só neste conector; nome do arquivo mantido no achado; só membros diretos; só PEM; usuários em sequência), confirmadas pelo operador no chat em 2026-12-02 ([registro](https://github.com/DataBoar/data-boar/issues/2262#issuecomment-7362750216)); sem prova real, por falta de tenant [H] |
| 2206.3 (#2263) | ADR das decisões DEC-1 a DEC-8 | Pendente; precisa do selo do operador |
| 2206.4 (#2264) | Ocultar Bearer e URLs pré-autenticadas nos logs | Pendente; dev externo: opencode (plano B: pi), depois do desenho e dos testes do QA |
| 2206.5 (#2266) | Documentação de governança, pitches CISO e DPO | Branch `docs/m365-governance` (03f1ecf7), local; falta o `check-all` completo e a decisão sobre uma PR só |
| 2206.10 (a criar) | Raiz do OneDrive por chave explícita no config (sem default) | Proposta; aguarda a confirmação do operador (P3). Já destinada ao dev normal (backend-dev-senior) |
| 2206.9 (#2272) | Rótulo de origem do conector nos achados e relatórios | Pendente |
| #2273 | Inventário de fontes inclui filesystem, SMB e Graph | Pendente |
| #2270 | Sugestões S1 a S8 da revisão | Pendente; dev externo: opencode (plano B: pi), depois do desenho e dos testes do QA |
| Fase 1b | Varredura incremental por delta do Graph | Pendente |
| Fase 2 | Exchange Online (e-mail) | Pendente |
| Fase 3 | Guia de permissão e consentimento para o DPO e a TI do cliente | Pendente |

Limites conhecidos [V]: itens na raiz do OneDrive (2 arquivos e o "Cofre Pessoal") não são alcançados, porque o conector recusa a raiz do drive. Decisão do operador (18/nov), em duas etapas: primeiro, subpastas bastam e a raiz só por encomenda; depois, pediu para completar a raiz também. A tarefa 2206.10 (chave explícita para a raiz, código, nova imagem e nova assinatura) está proposta e aguarda a confirmação dele. A pasta vazia "Microsoft Copilot Chat Files" não é coberta.

## 3. Demo na VPS (reunião de 18/nov, 11h)

| Item | Estado |
|---|---|
| Imagem `1.8.1-demo-m365b` (SHA 91ef3005) rodando como `apresentacao` | No ar [V] |
| Config principal único com 9 alvos (7 anteriores + 2 de Microsoft 365) | No ar; scan completo de 587 achados, 73 do OneDrive [V] |
| Check de estado da VPS (`check_reboot.sh`) | `TUDO OK` em 18/nov 11:50 UTC [V] |
| Teste real de reboot da VPS (runbook §7) | **Não cumprido**: a VPS não reiniciou (uptime 3d10h); decisão do operador [V] |
| Container `dashboard` | Segue na imagem antiga (45fc2ee1e41c), sem alteração [V] |
| Bloco WebAuthn comentado no config | Entregue, desligado [V] |
| Isolamento por token expirado (falha só no alvo M365) | Coberto por testes, não exercitado ao vivo [H] |

## 4. Próximo: v1.8.2 além do Microsoft 365

Itens P1 abertos [V]:

- **#2218:** wheelhouse x86-64-v1 defasado em relação ao `requirements.txt` do 1.8.0.
- **#2184:** assinatura de pacotes nativos (cerimônia de chaves e repositório).
- **#2168:** a raiz de confiança da âncora de integridade tem de ser a assinatura do release.
- **#1467:** MSI e winget com cp314/cp314t (ADR-0084).
- Épicos: **#2217** (matriz de plataformas honesta) e **#2013** (conectores de CRM além do HubSpot).

## 5. v1.8.3 a v1.8.5 (resumo)

- **v1.8.3:** #2181 (licença verificada também no lado Rust), #1746 (conectores de APIs públicas brasileiras). #2182 e #2202 (desempenho do estágio Rust) estão fechadas.
- **v1.8.4:** #865 (formalizar o SDK de plugins).
- **v1.8.5:** #1477 (autoauditoria), #1462 (criptografia ágil e PQC), #1458 (observabilidade), #1366, #1182 e #1171 (wheelhouse e compatibilidade mínima), #1197 e #1196 (sobreposição de múltiplos frameworks e `validate-profile`), #989 (cadeia de suprimentos).

## 6. Pendências de decisão do operador [V]

1. ~~**PR #2257** (docs): reassinar o commit 6ea907f2.~~ Encerrado: a PR foi mesclada (conferido em 30/nov).
2. **Reboot da VPS** antes ou depois da reunião; hoje o §7 do runbook está pendente.
3. **App-only (#2262):** O-1 a O-7 confirmadas em 2026-12-02 e implementadas na PR #2453; falta o ADR.
4. **Raiz do OneDrive (P3, tarefa 2206.10):** o operador pediu para completar a raiz; falta ele confirmar a proposta (chave explícita, fluxo normal, imagem nova só quando ele mandar).
5. **Entra:** remover `Files.Read.All` do app registrado.
6. **Docs de governança:** uma PR só, ou junto do épico #2262.
7. **FAQ do site (3 perguntas):** uma PR depois da demo de 18/nov.
8. **Issue sem decisão:** #2241 (grype da imagem; estado não reconferido). #2267 e #2253 foram fechadas.

## 7. Riscos e limites

- Quem mescla segue o modo em `docs/operacao.md`; só o operador sela; o `main` exige commit assinado e PR.
- O app-only não tem prova real: depende de um tenant de trabalho [H].
- O desempenho do pool de arquivos na VPS (1 vCPU) não mostra paralelismo de CPU; ensaiar na máquina de desenvolvimento [V].
- `core/database.py` e o manifesto de integridade (#2253, fechada): a cobertura não foi reconferida; não alegar sem conferir [H].

## 8. Perguntas ao cliente

### Respondidas (18/nov/2026, pelo operador, no chat; aceitou a suposição padrão)

| ID | Pergunta | Resposta |
|---|---|---|
| P1 | A visão deve ter datas por versão? | Não: só ordem e andamento. |
| P2 | Ordem das etapas: 1.8.1, depois 1.8.2, 1.8.3, e 1.8.4 e 1.8.5 em paralelo? | Sim (a ordem veio da numeração das versões). |
| P4 | Há tenant de trabalho para provar o app-only (#2262)? | Não: segue como roadmap, sem prova, com O-1 a O-7 confirmadas pelo operador no chat em 2026-12-02. |
| P5 | E-mail (Exchange Online): escopo por caixa postal ou por grupo? | Por caixa ou grupo, só depois do app-only. |
| P6 | Mostrar "Microsoft 365" como origem nos achados e relatórios (#2272)? | Sim. |
| P7 | Documentação de governança do M365 (CISO e DPO): uma PR só ou junto do app-only? | Uma PR só, junto da épica. |
| P8 | FAQ do site (3 perguntas): depois da demo? | Sim: uma PR depois de 18/nov. |

### Em aberto

| ID | Pergunta | Suposição adotada | Depende |
|---|---|---|---|
| P3 | O alvo do OneDrive deve ler o drive inteiro, incluindo a raiz? Hoje o conector recusa a raiz (2 arquivos e o "Cofre Pessoal" ficam de fora). | O operador respondeu primeiro "subpastas bastam, a raiz por encomenda" e depois "completa a raiz também". Suposição: ler a raiz por chave explícita no config, na tarefa 2206.10, sem default; só vira imagem nova quando ele mandar. | Seção 2, limites conhecidos |
| P9 | Os scripts da demo (`apply_config.py`, `check_reboot.sh`, build, sondas M365) entram no repositório (e onde) ou ficam em `~/.cache/claude-pm`? | Ficam onde estão, até a decisão. O operador já mandou não versionar o `smoke-demo.sh`. | Seção 3 |
| P12 | Lente PostgreSQL (T1.6): o rótulo `public_readable` engana em Postgres comum, onde RLS desligado é o padrão. | Manter o rótulo e pôr uma nota fixa na aba do relatório. | T1.6 |
| P13 | A lente PostgreSQL roda sempre que a licença permite, ou só com opt-in no config? | Sempre que a licença permite. | T1.6 |
| P14 | Na retomada de uma varredura interrompida, as tabelas já concluídas ficam de fora da lente? | Sim, com a marca `partial_resume` visível no relatório. | T1.6 |
| P15 | A coluna "Origens" na tela de sessões basta para o cliente ver de qual conector veio cada achado? | Sim, basta; filtro por origem fica para depois. | T8.2 |
| P16 | `object_storage` conta como família `cloud` na origem dos achados? | Não: `object_storage`, `api` e `rest` ficam sem família (DEC-T8.2-2, como implementado). | T8.2 |
| P17 | Os rótulos de origem (ex.: "Microsoft 365") ficam em inglês no dashboard em português? | Nome do produto em inglês; o resto traduzido. | T8.2 |
| P11 | Senha escrita no config (#2367, P-1 do desenho): recusar já ou avisar por uma versão antes? | Aviso de depreciação por uma versão, com modo estrito opcional; recusa vira padrão na versão seguinte. | #2367 |
| P18 | Esquema real do `kb`/`memory` do parceiro: o texto do chunk fica ao lado da coluna vector? | Sim; a demo usa fixture sintética com texto ao lado. | T19.2, T19.3 |
| P19 | Modelo e dimensão do embedding (classe bge-m3?) e endpoint TEI acessível à sonda V2 | A sonda usa um stub na demo; o modelo real depende do endpoint do parceiro. | T19.3 |

— project-manager

## Épica de integração com parceiro, bloco 2 (ordem do operador, 12/dez/2026): demo de integração

Prioridade: a apresentação com a integração do parceiro; o restante da 1.8.1 é desejável. Uma PR, mesclada em 15/dez (#2569).

| Ordem | Tarefa | Issue |
| --- | --- | --- |
| 1 | Ensaio ponta a ponta com dados sintéticos (pgvector, sonda, S3, push, varredura de texto, Redis) | #2487, #2488, #2490 |
| 2 | Prova do S3 contra MinIO real, HTTPS e HTTP interno | #2519 |
| 3 | Redis pela pasta `/extras`, sem engordar a imagem | #2518 |
| 4 | T19.18 e T19.19: ODF com senha, começando pelo estudo de desenho, e o teste | #2523, #2535 |
| 5 | Demo com upload de pastas e zips por prospecto, mesmo limitada (entra na apresentação) | #2280, #2288, #2289, #2290 |
| 6 | NDA, DPA e postura de tratamento de dados para a demo com dados de prospecto | #2324 |
| 7 | 2280.11: upload protegido contra injeção e envenenamento | #2540 |
| 8 | T19.20: ensaio e roteiro da demo de integração | #2541 |

Exigências do operador para o upload (13/dez): efêmero, destruição de tudo, limite de disco, proteção contra envenenamento (poisoning) e injeção, NDA e DPA. O desenho da 2280.8 cobre cada uma.

## Follow-ups do #2569 (15/dez/2026)

| ID | Entrega | Issue | Estado | Quem |
|---|---|---|---|---|
| 5.23 | CI: o job de testes no Windows (Python 3.12) bate no limite de 40 min | #2584 | Não iniciada | backend |
| 5.24 | USAGE EN e pt-BR: pré-checagem de Office/ODF decifrados e `.doc` em ZIP | #2585 | Feita no branch da épica | dev externo (opencode) |
| 5.25 | Endurecimento de arquivos compactados da rodada 7 | #2586 | Implementada no branch da épica (5.25, 5.28, 5.29), aguarda PR | backend |
| 5.26 | CI: a matriz Linux roda 3.13 nos jobs 3.12 e 3.14 | #2587 | Entregue (PR #2625, mesclado `ff0d7e8c`) | backend |
| 5.27 | Follow-ups da revisão do #2589: Datadog e pacote de extras | #2590 | Parcial: `:latest` e `hostPath` ficam no exemplo | backend |
| 5.28 | Planilha ilegível não grava falha de varredura | #2591 | Implementada no branch da épica, aguarda PR | backend |
| 5.29 | Endurecimento que sobrou da revisão do #2592 | #2593 | Implementada no branch da épica, aguarda PR | backend |
| 5.30 | `_read_text_sample` engole falha de formato com `except Exception` genérico (ADR-0049) | #2610 | Não iniciada | backend |
| 5.31 | Ampliar `redact_secrets_for_log` para header, JSON e Bearer em qualquer conector | #2611 | Não iniciada | backend |
| 5.32 | Ligar `on_read_barrier` de `_read_text_sample` nos seis conectores remotos (Exchange Online, SMB, SharePoint, SharePoint Online, WebDAV, Object Storage) | #2618 | Não iniciada, depende da 5.30 | backend |
| 5.33 | Reforço dos testes de aceitação 5.25/5.28/5.29 (S1-S5 da revisão do PR #2619) | #2623 | Entregue (PR #2629) | qa |
| 5.34 | lxml e openpyxl religam o GIL em 3.14t; trava da ADR-0091 só cobre SQLAlchemy | #2626 | Não iniciada | backend |
| 5.35 | PytestUnraisableExceptionWarning intermitente em test_decompression_review só em cp314t | #2627 | Não iniciada | backend |
| 5.37 | Follow-up do PR #2629: A5.25-3, desenho 5.25 e fixture de licença | #2630 | Não iniciada | qa |
| 5.38 | Dívida de lint: 2 erros de pyright em connectors/filesystem_connector.py | #2631 | Não iniciada | backend |
| 5.39 | Desenho: cobertura do pré-limite do leitor ZipCrypto do pptx (conflito D5.29-14 com C4) | #2632 | Não iniciada | backend |
| 5.40 | Corrigir os erros de pyright do url_guard.py e do test_security.py | #2633 | Não iniciada | backend |
| 5.41 | python-calamine como extra opcional para ler .xls e .xlsb | #2635 | Não iniciada | backend |
| 5.42 | Desenho: caso de caixa-preta que alcance o ramo MAX_PLAIN do ODF 1.4 (D5.25-11) | #2636 | Não iniciada | backend |
| 5.43 | Teste: known_secrets do config_error do Datadog | #2637 | Não iniciada | qa |
| 5.44 | Sugestões da revisão do PR #2641 | #2643 | Não iniciada | backend |
| 5.45 | .xlsx cifrado registra uma segunda falha errada | #2644 | Não iniciada | backend |
| 5.46 | ODF cifrado legado sem achado sobre conteúdo não lido (mensagem de erro ainda a corrigir) | #2646 | No PR da 1.8.1 | backend |
| ~~5.48~~ | ~~`native-packages.yml` não verifica o manifesto de integridade antes de empacotar~~ Fechada como duplicata da 5.51 (#2655/#2663): mesmo achado, encontrado em duas revisões (#2652 e #2660). ID não volta. | #2663 | Encerrada, duplicata | backend |
| 5.49 | Sugestões de robustez do gate Docker/Grype (S1, S2, S4-S7 da revisão do PR #2660) | #2665 | Não iniciada (1.8.2) | backend |
| 5.50 | Docker Hub 1.8.1.post1: gate do Grype falhava (contexto sujo, uv desatualizado, `_sqlite3`, krb5) | #2661 | Entregue (PR #2660) | backend |
| 5.51 | `native-packages.yml` não confere `release_label` do manifesto baixado (S8 da revisão do PR #2652) | #2655 | Não iniciada | backend |
| 5.52 | `pypi-publish.ps1` só é checado por sintaxe, sem teste comportamental (S9 da revisão do PR #2652) | #2656 | Não iniciada | backend |
| 5.53 | CI: Ansible syntax-check falha com galaxy.ansible.com 503 (sem retry) | #2670 | Entregue (PR #2684) | backend |
| 5.54 | Follow-ups da revisão do PR #2625: branch protection docs, SARIF URI, GIL gate, testes da matriz | #2671 | Não iniciada | backend |
| 5.55 | Homebrew: `brew install` falha no macOS (cbor2 Mach-O header padding) | #2156 | Não iniciada | backend |
| 5.56 | Ciclo de vida do scan: CLI e API pelo mesmo caminho | #2685 | No PR #2719 | backend |
| 5.57 | `check-all.sh` sai 0 quando o bats falha | #2687 | No PR #2719 | backend |
