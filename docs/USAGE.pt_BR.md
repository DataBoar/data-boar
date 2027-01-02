# Data Boar: motor de descoberta de dados e governança de risco corporativa — pt-BR

Esta página é o **guia de uso do operador**: **CLI**, **API web e dashboard**, **configuração** (alvos, amostragem, detecção, credenciais) e **entregáveis** (Excel, heatmap, Markdown executivo, manifesto de evidência — sessões atuais e anteriores). Complementa o [guia técnico](TECH_GUIDE.pt_BR.md) e o [README raiz](../README.pt_BR.md). Identidade de instalação e PyPI **`data-boar`**: [CONTRIBUTING.pt_BR.md](../CONTRIBUTING.pt_BR.md#repositório-e-identidade-de-instalação-data-boar).

**Data Boar** faz **descoberta e mapeamento com consciência de conformidade** de dados pessoais e sensíveis em bases, arquivos, APIs e compartilhamentos (**LGPD**, **GDPR**, **CCPA**, **GLBA** e *frameworks* configuráveis — não é só LGPD). Os entregáveis são **adjacentes a GRC** (narrativa executiva, prioridades estilo APG, manifestos de evidência): apoiam **avaliação de risco** e **descoberta para conformidade**; **não** substituem assessoria jurídica nem uma plataforma GRC corporativa completa. O repositório ainda contém o pacote Python histórico **`lgpd_crawler`** (imports) — detalhe de implementação, não o nome do produto.

**Data warehouse e SQL corporativo:** o mesmo motor cobre alvos **SQLAlchemy** (**Microsoft SQL Server**, **PostgreSQL**, **MySQL/MariaDB**, **Oracle**, …) e **Snowflake** opcional (instale com ``uv sync --extra bigdata`` — ver [Snowflake (optional, .[bigdata])](#snowflake-optional-bigdata) abaixo). A amostragem usa **timeouts por motor** e *hints* documentados (por exemplo **`/*+ MAX_EXECUTION_TIME(N) */`** no MySQL e **`SET LOCAL statement_timeout`** no PostgreSQL — ver **amostragem SRE** nas opções globais e bullets em [USAGE.md](USAGE.md)). Se a política do **DBA** usar leituras **read-uncommitted** (por exemplo *hints* **`NOLOCK`** no SQL do conector), registre isso em **runbooks** e no **`scan_manifest_*.yaml`** / texto de evidência para que *stakeholders* vejam a **postura atribuída**, não semântica de isolamento omitida.

O documento descreve, em português, como:

- Executar a aplicação via **CLI** e **API web**;
- Entender os parâmetros (`--demo`, `--config`, `--web`, `--port`, `--host`, `--https-cert-file`, `--https-key-file`, `--allow-insecure-http`, `--validate-config`, `--plan`, `--prefilter-status`, `--tenant`, `--technician`, `--scan-compressed`, `--content-type-check`, `--scan-stego`, `--jurisdiction-hint`, `--validate-crypto`);
- Navegar pelo **dashboard web**;
- Iniciar varreduras e baixar relatórios/heatmaps usando **curl**.

**English:** [USAGE.md](USAGE.md)

> **Importante:** sempre que `docs/USAGE.md` for atualizado, mantenha este arquivo sincronizado (mesmas rotas, parâmetros e exemplos, traduzidos).

---

## 1. Interface de linha de comando (CLI)

O ponto de entrada é `main.py`.

### Argumentos

<!-- markdownlint-disable MD060 -->
| Argumento               | Padrão               | Descrição                                                                                                                                                                                                                                                                                |
| ---                     | ---                  | ---                                                                                                                                                                                                                                                                                      |
| `--demo`                | *(flag)*             | **Demonstração zero-config:** cria workspace temporário em `/tmp/data_boar_demo/` (ou diretório temp do SO) com `demo.config.yaml`, corpus sintético de filesystem, relatórios, SQLite e `api.audit_logs` nessa árvore; executa varredura inicial e sobe o dashboard em loopback. **Ignora o `config.yaml` do diretório atual.** Implica `--web` e `--allow-insecure-http`. Arquivos temporários são removidos ao sair. Incompatível com `--validate-config`, `--reset-data`, `--export-audit-trail`, `--export-dsar` e `--diff`. |
| `--config`              | `config.yaml`        | Caminho do arquivo de configuração (YAML ou JSON). Usado em varredura única e para resolver `api.port` / `api.host` ao subir a API.                                                                                                                                                      |
| `--web`                 | *(flag)*             | Inicia o servidor FastAPI em vez de executar uma varredura única.                                                                                                                                                                                                                        |
| `--port`                | `8088`               | Porta da API quando `--web` é usado. Pode ser sobrescrita por `api.port` no config, salvo se você passar `--port` explicitamente. Ignorado em modo varredura única.                                                                                                                      |
| `--host`                | *(resolvido)*        | Endereço de bind quando `--web` (ex.: `127.0.0.1`, `0.0.0.0`). **Prevalece** sobre `api.host` e `API_HOST`. Se omitido: `api.host` → `API_HOST` → padrão seguro **`127.0.0.1`**. Ver §2.                                                                                                 |
| `--https-cert-file`     | *(vazio)*            | Caminho PEM do certificado para TLS com `--web`; exige `--https-key-file` (ou `api.https_cert_file` / `api.https_key_file`). TLS **≥ 1.2**. Sem os dois arquivos, a inicialização **falha** salvo `--allow-insecure-http`. Opcional: `api.https_cert_fingerprint_sha256` (hex, escalar ou lista) — allow-list do SHA-256 do cert leaf; omitir = só observação; qualquer item da lista basta (rotação). |
| `--https-key-file`      | *(vazio)*            | Caminho PEM da chave privada para TLS com `--web`; pareado com `--https-cert-file` ou as chaves `api.*` correspondentes.                                                                                                                                                                 |
| `--allow-insecure-http` | *(flag)*             | **Aceite explícito de risco:** servir o dashboard em **HTTP em texto plano** (risco de interceptação/alteração). Em produção, prefira TLS ou proxy reverso. Equivale a `api.allow_insecure_http: true`. A imagem **Docker** padrão passa essa flag para rodar sem certificados montados. |
| `--validate-config`     | *(flag)*             | Pré-voo: analisa o config, reconhece conectores e chaves obrigatórias por target; **WARN** em `*_from_env` ausentes e em pacotes opcionais de driver SQL ausentes (probe de import offline; ex.: `psycopg2` / `data-boar[postgres]`). Também **WARN**/OK de prontidão do estágio de regex / acelerador Rust (#1411 / #1414); em tiers pagos, **WARN** se `boar_fast_filter` estiver ausente (mesma classe dos drivers SQL opcionais; PyPI usa fallback Python puro). **Cria** diretórios ausentes de `report.output_dir`, do pai de `sqlite_path` e (com `learned_patterns.enabled`) do pai de `learned_patterns.output_file` **somente quando o config é válido**. Em **`[INVALID]`** (conector desconhecido, chave obrigatória ausente, …) esses diretórios, o arquivo SQLite e as tabelas do âncora de integridade **não** são criados. Sem rede nem DB de varredura no caminho inválido. Sai **0** com `[OK]` ou **1** com `[INVALID]`. Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--export-dsar`, `--regenerate-report` e `--prefilter-status`. |
| `--plan`                | *(flag)*             | **Plano de varredura (dry-run):** enumera o **catálogo** SQL/Snowflake (tabelas/colunas — `discover()` / no Snowflake `_list_tables`+`_get_columns`; **sem** `sample()` e sem achados), mede **RTT** TCP até o `host`:`port` de cada alvo (um handshake; não é scan de porta) **somente depois** do mesmo guard SSRF de saída do scan ao vivo (`resolve_and_validate_outbound_url` / `allow_private_networks` — loopback, RFC1918 e link-local são **pulados e reportados**, não sondados, salvo opt-in no target; o TCP usa o **IP pinado pelo guard**, sem segunda resolução DNS), classifica **local** (loopback ou RTT **< 5 ms**) / **lan** (5–20 ms) / **remoto** (RTT **≥ 20 ms**) e imprime um **piso de RTT**. O modelo de custo segue o motor: **1 query de amostra por coluna** + **1 `estimate_table_rows` por tabela** (SQLAlchemy) + catálogo `get_columns` por tabela; Snowflake não tem query de estimativa de linhas. Piso = `round-trips × RTT` + `inter_query_delay_ms` por coluna. **Avisa** (não aborta) quando o piso é **≥ 10 min**, ou o alvo é **remoto** com RTT **≥ 50 ms** e **≥ 200** colunas. O tempo de parede costuma ser maior (execução das queries). Incompatível com `--web`, `--validate-config`, `--reset-data`, exports, `--diff`, `--prefilter-status` e `--resume`. Sai **0**. |
| `--resume`              | `SESSION`            | Retoma uma sessão SQL/Snowflake **interrompida** (UUID em `scan_sessions`): pula tabelas já **concluídas** nessa sessão e continua o resto (#1330). **Não** usa fingerprint de arquivo (ADR-0051). Em uma sessão que já terminou (**`completed`** ou **`completed_errors`**), só os alvos que falharam ou não foram lidos por inteiro rodam de novo; sem nenhum, é **no-op** (não reescaneia). Um arquivo que não tinha leitor conta como não lido quando muda ou quando o leitor é instalado. UUID desconhecido → sai **2**. Incompatível com `--plan`, `--web`, `--reset-data`, `--validate-config`, `--diff` e `--prefilter-status`. |
| `--check-extras`        | *(flag)*             | Lista extras opcionais × estado × origem (site-packages da imagem vs montagem `/extras`) e sai. **Primeiro passo de troubleshooting** quando um conector falha por dependência ausente. Qual extra habilita o quê: [catálogo de extras](PACKAGING_EXTRAS.pt_BR.md); contêiner: [DOCKER_SETUP.pt_BR.md](DOCKER_SETUP.pt_BR.md) (*Extras e licenciamento em pool*). |
| `--prefilter-status`    | *(flag)*             | Imprime JSON de prontidão do acelerador Rust / estágio de regex (`active`, `name`, `backend` rust\|python, `tier`, `reason`, `engine`, `rust_accelerator_installed`) e sai. Só observabilidade — **não** muda achados (#1411 / #1414). Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--export-dsar`, `--regenerate-report`, `--diff` e `--validate-config`. |
| `--diff`                | `SESSION_A SESSION_B` | Compara achados entre dois UUIDs de sessão no SQLite; imprime novos, resolvidos e mudanças de severidade. Achados de um alvo que falhou ou parou em um limite (`limit_reached`) em `SESSION_B` saem como `NOT READ`, não como resolvidos. Sai **0**, salvo `--fail-on-new-high` com novo **HIGH** (sai **1**). Sessão inexistente → sai **2**. Incompatível com `--web`, `--reset-data`, `--export-audit-trail` e `--validate-config`. |
| `--fail-on-new-high`    | *(flag)*             | Com `--diff`: sai **1** se `SESSION_B` tiver achado **HIGH** novo em relação a `SESSION_A` (gate de regressão em CI). |
| `--export-dsar`         | `SESSION_ID`         | Exporta achados de uma sessão em JSON orientado a DSAR (metadados primeiro; enquadramento LGPD Art. 18 / GDPR Art. 15). O SDK não tem schema para esse JSON; a versão dele é o campo `schema_version`. Imprime em **stdout** ou use `--dsar-output PATH`. Sessão inexistente ou vazia → `findings_by_source` vazio, sai **0**. Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-l1` e `--export-l3`. |
| `--dsar-output`         | `PATH`               | Grava o JSON DSAR em `PATH` em vez de stdout. Exige `--export-dsar`. |
| `--dsar-include-samples`| *(flag)*             | Com `--export-dsar`: inclui campos de amostra bruta nas linhas de achado quando existirem (SQLite guarda só metadados por padrão). |
| `--export-ropa`         | `SESSION_ID`         | **Pro+.** Exporta uma planilha de **evidências** do Registro das Operações de Tratamento (RoPA) (`ropa_<sessão>.xlsx`) e JSON (`ropa_<sessão>.json`) de uma sessão (insumos para GDPR Art. 30 / LGPD Art. 37). Construída a partir de metadados da varredura (categorias de dados detectadas, onde, sensibilidade, norm tags); os campos do Art. 30(1)(a)–(g) que a varredura não conhece vêm do bloco opcional `ropa:` no config, senão saem como `A COMPLETAR`. Evidência, não conclusão jurídica; só metadados. Diretório de saída: `--ropa-output` (padrão `report.output_dir`). Sessão inexistente ou tier abaixo de Pro+ → sai **2**. Veja [§5.3](#export-de-evidências-do-ropa-pro). Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar`, `--export-sarif` e os demais modos de export. |
| `--ropa-output`         | `DIR`                | Diretório dos arquivos do RoPA. Exige `--export-ropa`. |
| `--export-sarif`        | `SESSION_ID`         | **Pro+.** Exporta os achados de uma sessão em **SARIF 2.1.0** (uma regra por detector, nível pela sensibilidade, locais a partir de caminho/arquivo ou `schema.tabela.coluna`, fingerprint estável por achado; `baselineState` quando existe sessão anterior comparável). Só metadados. Imprime em **stdout** ou `--sarif-output PATH`. Sessão inexistente ou tier abaixo de Pro+ → sai **2**. Incompatível com os mesmos modos de `--export-ropa`. |
| `--sarif-output`        | `PATH`               | Grava o SARIF em `PATH` em vez de stdout. Exige `--export-sarif`. |
| `--export-l1`           | `SESSION_ID`         | Exporta achados de uma sessão como JSON **metadata_manifest** (nível de exportação L1) (pin do contrato SDK; só metadados — nunca amostras brutas). Lê o SQLite existente (sem re-varredura). Imprime em **stdout** ou `--l1-output PATH`. Sessão inexistente ou vazia → `findings` vazio, sai **0**. Violação de contrato → aborta, sai **1** (fail-closed). Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar`, `--export-l3` e `--export-findings-sink`. |
| `--l1-output`           | `PATH`               | Grava o JSON L1 metadata_manifest em `PATH` em vez de stdout. Exige `--export-l1`. |
| `--export-findings-sink`| `SESSION_ID`         | Ecoa os achados de uma sessão do SQLite local para o **findings_sink** configurado (SQL = Pro, MongoDB = Enterprise). Só metadados por padrão. Se `findings_sink.include_sample_content: true`, passe também `--allow-sample-export` (LGPD Art. 46) ou a CLI sai **1**. Erro no sink na CLI sai **1**; tier insuficiente sai **2**. Incompatível com `--web`, `--reset-data` e outros modos de export. |
| `--allow-sample-export` | *(flag)*             | Com `--export-findings-sink`: confirmação do operador para incluir `sample_content` quando o YAML optar. Nunca é implícito. |
| `--export-l3`           | `SESSION_ID`         | Exporta JSON **transformed_rows** (nível de exportação L3) escopado por grant (pin SDK; linhas de INPUT carregam `value` cru). Exige `--l3-grant`. Padrão **efêmero** (stdout/pipe); gravar em disco só com **`--l3-persist PATH`**. No POSIX, persistência é modo `0600` só do dono. No Windows: aplica com `icacls`, verifica SIDs bem-conhecidos (independente de idioma). **SYSTEM** (`S-1-5-18`) e **Administrators** (`S-1-5-32-544`) em geral permanecem — isso **não** é `0600` POSIX. **OWNER RIGHTS** (`S-1-3-4`) é equivalente ao dono. Contenção não comprovada (incluindo falha ao traduzir SID) → sai **5** (arquivo removido), salvo **`--l3-allow-unprotected`** (auditoria `containment`: `not_enforced`). Pago (não Community) — Community ou grant ausente → sai **3**. Coluna fora do grant → sai **4**. Teto por coluna `--l3-max-rows` (padrão 100, máximo 10000). Auditoria JSON no **stderr** (grant id, colunas, contagens, `containment` opcional — jamais células). Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar` e `--export-l1`. |
| `--l3-grant`            | `PATH`               | Grant JSON para `--export-l3`: `grant_id`, `target`, `table`, `columns` (nunca `*` / tabela inteira). `request_columns` opcional deve ser subconjunto. |
| `--l3-persist`          | `PATH`               | Persiste explicitamente o JSON L3 (valores crus) em `PATH`. Omitido = só stdout. Exige `--export-l3`. Nunca é o padrão. POSIX: `0600`. Windows: aplica com `icacls`; verifica SIDs bem-conhecidos (independente de idioma — não nomes de exibição). SYSTEM/Administrators privilegiados (`S-1-5-18` / `S-1-5-32-544`) podem permanecer; OWNER RIGHTS (`S-1-3-4`) conta como o dono. Contenção não comprovada → sai **5**. |
| `--l3-allow-unprotected`| (flag)               | Com `--l3-persist`: se a contenção não puder ser comprovada, mantém o arquivo e grava `containment`: `not_enforced` na auditoria. Degradação declarada — nunca silenciosa. Exige `--export-l3` e `--l3-persist`. |
| `--l3-column`           | `NAME`               | Repetível. Projeta só esta coluna do grant. Nome fora do grant é recusado (sai **4**). |
| `--l3-max-rows`         | `N`                  | Teto de linhas por coluna para `--export-l3` (padrão **100**, máximo **10000**). |
| `--regenerate-report`   | `SESSION_ID`         | Regenera planilha Excel + heatmap PNG de uma sessão existente a partir do SQLite (também grava `learned_patterns` quando habilitado). Sem re-varredura, sem `--web`. Sessão inexistente → sai **2**. Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--validate-config`, `--diff`, `--export-dsar` e `--governance-report`. |
| `--governance-report`   | `[PATH]`             | Grava relatório GRC em Markdown do Governance Lens a partir do SQLite (pronto para pandoc). `PATH` opcional; padrão em `report.output_dir`. Use `--session` para escolher a sessão; caso contrário usa a mais recente. Exige `governance.enabled: true` e tier Pro+. Imprime o caminho no stdout. Sem re-varredura. Incompatível com `--web` e outros modos de export (sai **2**). |
| `--session`             | `SESSION_ID`         | UUID da sessão para exports por sessão. Obrigatório com `--export-remediation-manifest`; opcional com `--governance-report`. |
| `--export-remediation-manifest` | `PATH`       | Grava em `PATH` um manifesto JSON do plugin de remediação (schema v1) para a sessão de `--session`. Só metadados: sem PII bruta nem credenciais. Feature Enterprise (aberta em `licensing.mode` off / OPEN). Incompatível com `--web`, `--reset-data`, `--export-audit-trail`, `--export-dsar`, `--validate-config`, `--diff` e `--regenerate-report`. |
| `--hub-report`          | `OUTPUT.xlsx`        | Hub multi-instância (Enterprise): grava um único relatório Excel com os nós de `hub.nodes`. Sai **0** com todos os nós, **2** parcial, **1** nenhum. Veja a seção do hub abaixo. |
| `--hub-overwrite`       | *(flag)*             | Com `--hub-report`: substitui `OUTPUT.xlsx` se já existir. |
| `--progress`            | *(flag)*             | Emite o progresso da varredura no stderr. Sem a flag, vale `scan.progress` do config (ligado, salvo se desativado). |
| `--no-progress`         | *(flag)*             | Desliga as linhas de progresso nesta execução. |
| `--version`             | *(flag)*             | Mostra a versão do produto e sai; sem varredura e sem API. |
| `--reset-data`          | *(flag)*             | Operação de manutenção perigosa: apaga todas as sessões/achados/falhas do SQLite, remove relatórios/heatmaps em `report.output_dir` e registra o wipe na tabela `data_wipe_log`. Não inicia varredura.                                                                                   |
| `--reconcile-integrity-anchor` | *(flag)* | Depois de um upgrade oficial `pip`/`pipx`, re-baselina os hashes de integridade no SQLite. **Exige** `--confirm-upgrade-to=<versão-instalada>` igual à versão do pacote em execução. **Não** reconcilia sozinho quando `release_label` muda (superfície de bypass). Hash divergente sem este comando permanece `tampered`/`-alpha`. Incompatível com `--web`, `--reset-data`, varreduras e exports. |
| `--confirm-upgrade-to`  | `VERSION`            | String de versão que o operador confirma com `--reconcile-integrity-anchor` (tem que ser igual a `_package_version()`). Os dois flags juntos, ou nenhum. |
| `--export-audit-trail`  | *(caminho opcional)* | Exporta Rastro de Auditoria (Audit Trail) em JSON a partir do SQLite (`data_wipe_log`, resumo de sessões, `dashboard_transport`, **`trust_state`** / **`trust_reasons`** / **`output_confidence`** canônicos, **`enterprise_surface`**, **`maturity_assessment_integrity`** quando houver linhas do POC de maturity — mesmos totais que **`GET /status`**). Sem caminho ou com `-` → **stdout**; caso contrário grava no arquivo. **Não** altera o banco. Incompatível com `--web` e `--reset-data`.                             |
| `--tenant`              | *(vazio)*            | Nome do cliente/tenant na execução CLI; gravado na sessão e exibido em dashboard/relatórios.                                                                                                                                                                                             |
| `--technician`          | *(vazio)*            | Nome do técnico/operador na execução CLI; também gravado na sessão e relatórios.                                                                                                                                                                                                         |
| `--scan-compressed`     | *(flag)*             | Sobrescrita pontual: ativa varredura dentro de arquivos compactados como se `file_scan.scan_compressed` estivesse true.                                                                                                                                                                  |
| `--content-type-check`  | *(flag)*             | Sobrescrita pontual: inferência por magic bytes como se `file_scan.use_content_type` estivesse true (extensão vs formato real — disfarce simples). **Não** despacha arquivos compactados: extensão mentirosa ainda grava `archive_type_mismatch` em vez de expandir. |
| `--scan-stego`          | *(flag)*             | Sobrescrita pontual: dicas de esteganografia (heurística de entropia de bytes) como se `file_scan.scan_for_stego` estivesse true — não prova dado oculto; pode aumentar leitura em imagens/áudio/vídeo.                                                                                                    |
| `--scan-stdin`          | *(flag)*             | Opt-in pre-LLM text scan: lê texto de stdin e emite JSON com classes e contagens de achados apenas (nunca valores). Tamanho máximo: 10MB. Imprime `{"findings": []}` se nenhum PII for detectado. Incompatível com `--web`. |
| *Nota*                  |                      | O alvo `datadog` lê logs da API Logs v2 do Datadog ([#2521](https://github.com/DataBoar/data-boar/issues/2521)); **conectores de log Dynatrace NÃO estão implementados.** A flag `--scan-stdin` lê apenas a entrada padrão. |
| `--jurisdiction-hint`   | *(flag)*             | Opt-in nesta execução: notas heurísticas de jurisdição na planilha **Report info** (ex.: EUA-CA CCPA/CPRA, Colorado, Japão APPI) quando metadados sugerem relevância. Não é conclusão jurídica. Equivale a `report.jurisdiction_hints.enabled: true` neste processo e grava o opt-in na sessão. |
| `--validate-crypto`     | *(flag)*             | Opt-in nesta execução: ativa o wiring de validação de criptografia forte / controles (`scan.validate_crypto`). Desligado por padrão. A Fase 1 liga a flag e controla a coleta grosseira de sinais crypto; checagens TLS por conector e heurísticas de anonimização vêm depois. A CLI sobrescreve o config quando a flag está presente. Mesmo opt-in via caixa no dashboard ou `"validate_crypto": true` em **`POST /scan`** / **`POST /scan_database`**. |
<!-- markdownlint-enable MD060 -->

### Evidência opcional de adulteração na camada de licenciamento (`licensing.mode: enforced`)

Implantações corporativas podem exigir *hooks* de **tamper-evidence** paralelos ao enforcement:

- **`DATA_BOAR_EXPECTED_BUILD_DIGEST`** — compara com a linha embutida em **`core/licensing/_build_digest.txt`** (gerada no build via **`scripts/generate_build_digest.py`** — ver **`docs/RELEASE_INTEGRITY.pt_BR.md`**). Divergência ⇒ **TAMPERED** e bloqueio de varreduras com enforcement ligado.
- **`DATA_BOAR_RELEASE_MANIFEST_PATH`** ou **`licensing.manifest_path`** — JSON opcional de SHA-256 de arquivos críticos verificado na subida (**mesmo documento**).

**Roadmap:** *anchor* SQLite, re-hash na inicialização e degradação de confiança além da camada de licenciamento continuam **planejadas** (**`docs/plans/PLAN_BUILD_IDENTITY_RELEASE_INTEGRITY.md`** — export **E.11** via **`--export-audit-trail`** ✅; *anchors* ⬜).

## T1 PostgreSQL features (posture, storage inventory, RAG detector)

Essas funcionalidades enviadas no **épico #2410** e descritas no desenho **`docs/desenho/T1.6.md`** e no plano **`docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`**.

**Configuração hoje:** as lentes rodam **automaticamente no caminho principal de varredura SQL** em alvos `postgresql` / `postgres` quando o licenciamento permite — use `licensing.mode: open` (padrão em lab) ou `licensing.effective_tier: enterprise` (ou equivalente OPEN). **Não** há bloco YAML `scan.postgres_*` dedicado ainda. Detalhes: [TECH_GUIDE.pt_BR.md — T1 PostgreSQL features](TECH_GUIDE.pt_BR.md#t1-postgresql-features-posture-storage-inventory-rag-detector) ([EN](TECH_GUIDE.md#t1-postgresql-features-posture-storage-inventory-rag-detector)).

**Variantes PostgreSQL:** em um alvo `postgresql` você pode definir `variant: redshift` ou `variant: citus`. `variant: redshift` e `variant: citus` amostram só com `LIMIT`. O driver SQLAlchemy continua `postgresql`; `SET LOCAL statement_timeout` segue valendo na conexão do pool.

**Colunas pgvector:** Colunas com `udt_name = 'vector'` não são amostradas e não geram achado. Se o tipo não puder ser lido do catálogo, a coluna não é pulada, salvo se o tipo declarado for `vector`.

### Postura / lente de exposição (Enterprise)

A **lente de postura** (`core/postgres_posture.py`) roda após um scan SQL e enriquece `data_source_inventory.raw_details` com três sub-cargas: **exposição** (tabelas com RLS sinalizadas `public_readable`), **RAG** (tabelas com `vector` + `text` colunas) e **Fase A de Storage** (metadados de buckets Supabase). É **apenas-leitura no catalog do PostgreSQL**: consulta `pg_class`, `pg_policies`, `pg_proc` e `information_schema.table_privileges` usando o mesmo driver de leitura já usado pelo `SQLConnector` — sem amplificação de credenciais, sem mudança de schema, sem migração.

- **Tier Enterprise:** a chave `postgres_exposure_lens` está definida como `Tier.ENTERPRISE` em `core/licensing/tier_features.py`; a funcionalidade está ativada por padrão no modo `open` e condicionada pelo tier efetivo em tiers restritos.
- **Marcador `public_readable`:** quando uma tabela tem `relrowsecurity = false` (RLS desligado, o padrão do Postgres) e um achado de **sensibilidade HIGH**, a lente sinaliza `access_exposure_flag = public_readable`. Uma tabela com RLS e uma política permissiva (`USING (true)`) recebe `policy_risk = permissive_no_tenant`. Uma função `SECURITY DEFINER` cujo papel de grantee é ampla recebe `security_definer_exposed`. Um `PUBLIC` grant em `table_privileges` produz o mesmo flag `public_readable` (reutilizando o primitivo da issue #1083).
- **Contrato fail-soft:** cada query da lente fica em seu próprio `try/except Exception`; uma falha transforma o status em `unavailable` com `error` definido pelo nome da exceção (nunca a mensagem da célula, no padrão #2370). As outras duas lentes continuam inalteradas.
- **Somente catalogos:** a lente nunca lê dados de usuários — lê apenas metadados de catalog (`pg_class.relrowsecurity`, `pg_policies.qual`, `information_schema.table_privileges.grantee = 'PUBLIC'`). O flag `public_readable` significa "RLS está desligado ou o papel `PUBLIC` detém um grant: qualquer papel com acesso lê todas as linhas. É exposição na internet apenas onde uma camada de API (por exemplo Supabase PostgREST) serve a tabela. Este relatório é evidência, não conclusão jurídica." (nota fixa na planilha da aba).

**Comportamento atual:** o marcador se chama `public_readable` em todo alvo PostgreSQL, Supabase ou não. O passo de postura roda sempre que a licença permite. Numa varredura retomada, as tabelas concluídas antes da interrupção não são cobertas de novo, e o resultado informa isso (`partial_resume`).

### Inventário de Storage Supabase (Enterprise)

Fase A do inventário de Storage Supabase (`core/postgres_storage_inventory.py`) lê as colunas de metadado de `storage.buckets` e uma amostra de `storage.objects` metadado — **nunca** corpos de objetos. É **fail-soft por design**: um `storage` schema ausente, erro de catalog ou falha HTTP significa "nenhuma linha / página vazia", nunca um scan quebrado. Fase B (content via a Storage API) fica fora do escopo deste suite de aceitação.

- **Tier Enterprise:** a funcionalidade fica atrás da chave `postgres_exposure_lens` Enterprise; a query SQL e a fallback REST exigem ambos o allowlist de host `*.supabase.co` (review #2415).
- **Consulta de buckets:** `_BUCKETS_QUERY` seleciona `id`, `name`, `public`, `file_size_limit` e `allowed_mime_types` em `storage.buckets` (schema Supabase atual; fixtures de aceitação alinhados nesta branch). A fase B (corpo de objetos via Storage API) continua fora da fase A de postura.
- **Contrato fail-soft:** `_fetch_all` captura qualquer exceção e retorna `[]`; `_require_supabase_host` levanta `ValueError` se o host não for `*.supabase.co`; os caminhos REST fazem *stream-read* com caps de byte (review #2415) e abortam antes de bufferizar além do cap.

### Detector RAG / pgvector (Enterprise)

O detector RAG (`core/rag_table_detector.py`) sinaliza tabelas que têm tanto uma coluna `vector` (`udt_name = 'vector'`) quanto um coluna text/varchar/bytea irmã na mesma tabela (o padrão "embedding + content"). Reutiliza `core/postgres_exposure_lens.py` para o sinal RLS / política permissiva. O detector é **call‑scoped**: toda chamada sem o parâmetro `exposure_lens` sempre usa o módulo canonical default, nunca a lente que uma chamada anterior deixou para trás (review #2416).

- **Tier Enterprise:** a funcionalidade fica atrás da chave `postgres_exposure_lens` Enterprise; no modo `open` roda por padrão; em tiers restritos fica condicionada pelo `effective_tier`.
- **Caso positivo:** uma tabela com colunas `embedding vector(1536)` e `content text` é sinalizada como tabela RAG; o detector também identifica a coluna text (a que vai para `scan_column`), nunca a coluna vector.
- **Casos negativos:** uma tabela apenas de vector (sem irmã text) não é sinalizada; uma tabela apenas de text (sem coluna vector) não é sinalizada.
- **Injeção de dependência call‑scope:** o detector aceita um parâmetro `exposure_lens` (ou um constructor / setter de nível de módulo) para que o teste QA possa injetar um stub; uma chamada sem o parâmetro sempre usa o módulo canonical default, nunca a lente deixada para trás por uma chamada anterior.

### Sonda de exposição em vetores (opt-in, issue #2488)

Bloco raiz `vector_probe:` no YAML fica **desligado por padrão** (`enabled: false`). Com `enabled: true`, o passo de postura Postgres (depois que os achados de coluna do mesmo target foram gravados) enriquece cada linha **RAG** em `postgres_posture.rag.tables` e a aba Excel **PostgreSQL exposure**:

| Sinal | Significado |
| ----- | ----------- |
| **Derived from PII** (V1) | Existia achado de banco MEDIUM/HIGH na coluna **texto** irmã dessa tabela neste target de scan. |
| **V2 score / row ids** | Embeddings canário (somente leitura) comparados a uma amostra limitada do vetor (`max_sample_rows`, `time_budget_seconds`). Saída: apenas scores numéricos e identificadores de linha — nunca literais de vetor nem valores da coluna texto. |

Use `embedding_url: stub://8` em lab/demo sem HTTP. Endpoints HTTPS de embedding são do operador; o produto não embute credenciais de fornecedor.

**Evidência, não conclusão:** score alto não prova dado sensível no embedding; score baixo **não** certifica coluna vetorial “limpa”. Ver disclaimer em `core/vector_exposure_probe.py`. Demo: `scripts/demo_vector_probe.py` com `DATABASE_URL` após aplicar `tests/fixtures/pgvector_synthetic/schema.sql`.

### Plugin de remediação Enterprise (opcional)

YAML opt-in `remediation:` carrega um `RemediationPlugin` de parceiro após a geração de relatório (feature **Enterprise** `remediation_plugin`, ou lab **OPEN**). Fail-graceful: erros do plugin nunca abortam o scan. Guia do autor: **[PLUGIN_SDK.pt_BR.md](PLUGIN_SDK.pt_BR.md)** ([EN](PLUGIN_SDK.md)). Bloco de exemplo: `deploy/config.example.yaml`.

### Plugins YAML de padrões (opcional)

Arquivos YAML do operador injetam termos extras de regex / ML / DL no detector (`patterns_plugin_file`, ou as chaves legadas `regex_overrides_file` / `ml_patterns_file` / `dl_patterns_file`). **Não** executam código. Guia do autor: **[PLUGIN_AUTHOR_GUIDE.pt_BR.md](PLUGIN_AUTHOR_GUIDE.pt_BR.md)** ([EN](PLUGIN_AUTHOR_GUIDE.md)). Schema: `config/plugin_schema.yaml`. How-to campo a campo: [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md#padrões-regex-customizados-detectar-novos-dados-pessoaissensíveis).

## Hub de relatório multi-instância (Enterprise)

Uma instância central pode **buscar (pull)** os findings de várias instâncias do Data Boar e gerar UM relatório Excel consolidado. Cada linha mantém o nó, a versão e a sessão de origem, e findings idênticos dentro de um mesmo nó e sessão são deduplicados. O relatório é evidência técnica para apoiar uma revisão, não uma conclusão jurídica. Camada Enterprise (`multi_instance_hub`).

```yaml
hub:
  timeout_seconds: 30
  nodes:
    - id: site-a
      url: https://boar-a.example.internal:8088
      api_key_from_env: DATA_BOAR_HUB_KEY_SITE_A   # só se esse nó exigir chave de API
    - id: site-b
      url: https://boar-b.example.internal:8088
```

```bash
uv run python main.py --config config.yaml --hub-report hub.xlsx
```

- Só a sessão **concluída** mais recente de cada nó é consolidada; se a mais recente ainda estiver rodando ou tiver falhado, o hub usa a concluída mais recente e avisa na aba Summary.
- O arquivo tem a aba **Summary** (situação por nó), a aba **Findings** com filtro por nó e a aba **Notes**.
- Código de saída `0`: todos os nós consolidados; `2`: só alguns nós (ou a licença não permite o recurso); `1`: nada consolidado, e nenhum arquivo é gravado. Use `--hub-overwrite` para substituir um arquivo de saída existente.
- Os tokens vêm só da variável de ambiente indicada em `api_key_from_env` (o nome deve começar com `DATA_BOAR_`, `REST_API_` ou `API_`; **o host do nó precisa sempre estar em `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS`, não só com `STRICT=1`**). Um nó que informe um id de sessão com caracteres inesperados é marcado como falho. `https` é obrigatório, exceto em loopback; redirecionamentos nunca são seguidos; URLs e tokens nunca são impressos.
- Caminhos de arquivo e nomes de host são sensíveis mesmo como metadado: o arquivo de saída é criado com modo `0600`; guarde e compartilhe com esse cuidado.

## Findings sink (Pro/Enterprise)

**Eco opcional pós-scan** das mesmas linhas de achado (metadados) já gravadas no SQLite local. **Não** substitui o SQLite. Object storage (S3 / Azure Blob / GCS) fica fora deste recorte.

**Tiers:** SQL (`postgresql`, `mysql`, `mssql`, e `sqlite` de lab) → `findings_sink_sql` (**Pro**). MongoDB → `findings_sink_mongodb` (**Enterprise**). Lab com `licensing.effective_tier` / OPEN segue o bypass usual.

**PII:** o schema padrão **não** tem `sample_content`. Com `include_sample_content: true` sem `--allow-sample-export` na CLI, a saída é **1** (LGPD Art. 46). O hook automático pós-scan **nunca** grava colunas de amostra, mesmo com a flag YAML.

**Falha:** erro no sink após a varredura vira **warning** + `save_failure(..., reason=sink_error)` — a sessão continua.

DDL do cliente: [findings_sink_schema.sql](deploy/findings_sink_schema.sql) e [findings_sink_schema_mongodb.js](deploy/findings_sink_schema_mongodb.js).

```yaml
findings_sink:
  enabled: true
  type: postgresql              # postgresql | mysql | mssql | mongodb | sqlite (lab)
  host: db.example.com
  allowed_hosts: ["db.example.com"]
  port: 5432
  database: data_governance_db
  user_from_env: DATA_BOAR_SINK_DB_USER
  pass_from_env: DATA_BOAR_SINK_DB_PASS
  schema: data_boar             # documentado para PostgreSQL; o cliente de eco ainda não usa
  on_conflict: upsert           # upsert | skip | fail
  include_sample_content: false
  allow_private_networks: false # mesmo opt-in SSRF dos conectores (#832)
```

Eco manual (equivalente a `uv run python scripts/export_findings_to_sink.py SESSION`):

```bash
python main.py --config config.yaml --export-findings-sink <session_id>
```

## Demonstração zero-config (`--demo`)

```bash
data-boar --demo
# ou a partir do clone:
uv run python main.py --demo
```

- **Não** é varredura pontual orientada ao seu config: `--demo` **não** lê o `config.yaml` do diretório atual.
- Prepara `/tmp/data_boar_demo/` (temp do SO + `data_boar_demo/`) com `demo.config.yaml`, corpus sintético, `reports/`, `audit_logs/` e `audit_results.db`, executa varredura inicial e mantém o dashboard em **`127.0.0.1`** com HTTP em texto plano.
- **Audit trail (#1190):** com RBAC inativo (padrão do demo), `GET /logs/{session_id}` fica acessível como `/findings` — sem chave por execução. Para trancar downloads, use `api.require_api_key: true` (qualquer tier) ou ligue RBAC Pro+ com `audit_logs.read`.
- **Saída:** banner no console com caminho do workspace e URL do dashboard (porta padrão **8088**). A árvore temporária é removida ao encerrar o processo.
- Veja também [QUICKSTART.pt_BR.md](../QUICKSTART.pt_BR.md) (*Caminho 0*) e `man 1 data-boar` (`--demo`).

## Varredura única (sem `--web`)

```bash
# Execução mínima
python main.py --config config.yaml

# Execução com tags de tenant e técnico
python main.py --config config.yaml --tenant "Acme Corp" --technician "Alice V."
```

- Carrega a configuração, varre todos os alvos (`targets`) e grava achados em `audit_results.db`.
- Cria uma nova sessão (UUID + timestamp) com metadados (`tenant_name`, `technician_name` opcionais).
- Gera um relatório Excel e um heatmap PNG para essa sessão.
- O relatório também inclui a aba **Data source inventory** com metadados best-effort das fontes (alvo, tipo, produto/versão, dica de versão de API/protocolo, dica de transporte e detalhes brutos).
- Imprime linhas `INFO` de confiança do runtime (stdout + stderr); em estado inesperado, alerta explícito: **THERE IS SOMETHING DIFFERENT AND UNEXPECTED IN THIS RUNTIME**.
- No console, você verá algo como:
- `Scan session: <session_id>`
- `Report written: <caminho_do_relatorio>`

### OpenTelemetry opcional (opt-in)

Quando **`DATA_BOAR_OTEL_ENABLED`** for `1` / `true` / `yes` / `on` e o extra opcional **`[otel]`** estiver instalado (`uv sync --extra otel`), o Data Boar exporta traces, métricas e logs via OTLP (`OTEL_EXPORTER_OTLP_ENDPOINT`, padrão `http://127.0.0.1:4317`). O mesmo gate cobre **`--web`**, varredura única (CLI), scan do **`--demo`** e flags de export/regenerate (`--export-dsar`, `--export-l1`, `--export-l3`, `--export-findings-sink`, `--export-remediation-manifest`, `--regenerate-report`, `--export-audit-trail`). **`--version`** e **`--check-extras`** permanecem sem instrumentação.

## Servidor API (`--web`)

**Transporte:** é preciso usar **HTTPS** (certificado + chave PEM na CLI ou em `api` no config) ou **aceitar explicitamente** texto plano com **`--allow-insecure-http`** (ou `api.allow_insecure_http: true`). Caso contrário, `main.py --web` termina com código **2**. **`GET /status`** inclui `dashboard_transport`, **`enterprise_surface`** (transporte + confiança da licença + postura global da chave de API; **RBAC** opcional por rota aparece em **`enterprise_surface.access_surface.rbac`** — **`enabled`** quando `api.rbac` está ligado e o tier permite **`dashboard_rbac`**, senão **`not_implemented`**) e os campos canônicos **`trust_state`** / **`trust_reasons`** / **`output_confidence`** (licença + integridade + transporte — opt-in HTTP nunca fica `trusted` limpo); em HTTP texto plano há **faixa de aviso** nas páginas do dashboard. **`GET /status`** também inclui **`detection_prefilter`** (prontidão do estágio de regex / acelerador: `active`, `name`, `backend`, `tier`, `reason`, `engine`) ao lado de **`runtime_trust`** — só observabilidade; não muda achados (#1411 / #1412).

```bash
python main.py --config config.yaml --web --https-cert-file server.crt --https-key-file server.key --port 8088
python main.py --config config.yaml --web --allow-insecure-http --port 8088
# Escutar em todas as interfaces (sobrescreve config / API_HOST; use só com controles de rede):
python main.py --config config.yaml --web --allow-insecure-http --host 0.0.0.0 --port 8088
```

- Inicia o FastAPI em **`<bind>:<port>`**. O bind padrão é **`127.0.0.1`**, salvo `api.host`, `API_HOST` ou **`--host`** (a CLI ganha). A imagem Docker oficial define `API_HOST=0.0.0.0` e inclui **`--allow-insecure-http`** no `CMD` para subir sem certificados montados; para HTTPS, monte cert/chave e ajuste o `CMD`. **Bind fora do loopback recusa a subida (código 2) a menos que `api.require_api_key: true` e a chave esteja resolvida** (#1714) — chave no YAML sem essa flag não basta. **Primeiro o loopback (sem chave), depois a chave:** o caminho recomendado em container compartilha a rede do host (`--network host -e API_HOST=127.0.0.1`, Linux) ou publica a porta pelo proxy sidecar do Caddy ([deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md) §3.1); para expor a API fora do loopback, exija chave de API. Cada mensagem literal de recusa e o passo a passo da chave estão em [TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md) ([EN](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md)).
- **Allow-list do cabeçalho Host:** o **`TrustedHostMiddleware`** do Starlette é aplicado na **importação** do processo via `trusted_api_hosts()` (`core/host_resolution.py`). O conjunto sempre inclui **`127.0.0.1`**, **`localhost`** e **`testserver`** (TestClient). Também inclui **`api.host`** quando essa string está definida, mais extras em **`api.trusted_hosts`** (string ou lista). Entradas com **`*`** são **ignoradas** (sem wildcard). Bind em **`0.0.0.0`** **não** acrescenta um DNS público. `Host` não confiável responde **HTTP 400**. Salvar YAML no dashboard **não** reconstrói essa lista — **reinicie** o processo `--web`. Ver **[SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md)** ([EN](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md)).
- Nenhuma varredura é executada automaticamente; você controla tudo via HTTP (dashboard ou curl).
- Configuração para a API:
- Se `--config` não for usado, a API lê de `CONFIG_PATH` ou `config.yaml` no diretório atual.

### Arquivo de configuração (primeira execução)

**Prefira YAML** (`.yaml` / `.yml`) em projetos novos: dá para comentar, revisar diff e mesclar com segurança. **`--config`** usa por padrão **`config.yaml`** no diretório de trabalho atual; esse nome está no **`.gitignore`** na raiz do repositório para não versionar caminhos de LAN ou segredos — use uma **cópia** de uma amostra versionada num caminho privado ou defina **`CONFIG_PATH`**.

| O que copiar | Quando usar |
| ------------ | ----------- |
| **[`deploy/samples/config.starter-lgpd-eval.yaml`](../deploy/samples/config.starter-lgpd-eval.yaml)** | **Recomendado** para primeiro laboratório ou avaliação: duas pastas fictícias de sistema de arquivos, um alvo estilo PostgreSQL com `pass_from_env`, `scan.max_workers`, timeouts, **`rate_limit`**, termos ML/DL mínimos e blocos opcionais **comentados** (arquivos compactados, `file_passwords`, `learned_patterns`, arquivos de padrões, `detection.cnpj_alphanumeric`, `connector_format_id_hint`, chave de API, dicas de jurisdição). Substitua caminhos e defina variáveis de ambiente — os valores usam **IPs de documentação RFC 5737** e caminhos placeholder apenas. |
| **[`deploy/config.example.yaml`](../deploy/config.example.yaml)** | Arquivo **mínimo** válido para Docker (`targets: []`, caminhos `/data`). |
| **JSON legado** em [`config/config.json`](../config/README.md) | O carregador ainda aceita o formato antigo **`databases`** + **`file_scan.directories`**; **trabalhos novos devem usar YAML** — veja [`config/README.md`](../config/README.md). |

**Índice (mesmos links a partir de `docs/`):** [samples/README.pt_BR.md](samples/README.pt_BR.md) ([EN](samples/README.md)). **Montar alvos a partir de planilha:** [deploy/scope_import.example.csv](../deploy/scope_import.example.csv) e [ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md](ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md) ([EN](ops/SCOPE_IMPORT_QUICKSTART.md)) — texto para jurídico, DPO e gestores que **não** são equipe de infra em tempo integral.

---

## 2. API web e dashboard

### Implantar o servidor

### Implantação automatizada com Ansible (dois caminhos)

Para implantações reproduzíveis com um único comando em servidores Debian/Ubuntu, o Data Boar inclui playbooks Ansible em `deploy/ansible/`. Há dois caminhos:

**Caminho A — Simples (Docker Compose, Docker já instalado):**

```bash
# 1. Instale o Ansible na máquina de controle
sudo apt install ansible
ansible-galaxy collection install community.docker

# 2. Clone o repositório
git clone https://github.com/DataBoar/data-boar.git
cd data-boar/deploy/ansible

# 3. Configure o inventário
cp inventory/hosts.ini.example inventory/hosts.ini
# Edite hosts.ini: IP do servidor e usuário SSH

# 4. Simulação (--check) e depois aplicação
ansible-playbook site.yml --check
ansible-playbook site.yml
```

**Caminho B — Pilha completa (Docker CE + Swarm + ctop + serviço Data Boar, servidor novo):**

```bash
# Passos 1–3 iguais ao Caminho A, depois:
ansible-playbook site-full.yml --check
ansible-playbook site-full.yml
```

Isso instala o Docker CE a partir do repositório oficial, inicializa um Swarm de nó único, instala `ctop` para monitoramento de containers e implanta o Data Boar como serviço Swarm.

Após qualquer caminho, o Data Boar fica acessível em `http://<servidor>:8088`.
Veja `deploy/ansible/README.md` para variáveis, Swarm multi-nó e solução de problemas.

## Opção: executar via Docker (sem clonar o Git)

Imagens pré-construídas estão no Docker Hub: `fabioleitao/data_boar:latest` ([hub.docker.com/r/fabioleitao/data_boar](https://hub.docker.com/r/fabioleitao/data_boar)). Faça pull e execute com um config montado em `/data/config.yaml` (veja o README “Deploy com Docker” e [docs/deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md) ([EN](deploy/DEPLOY.md))). Você pode usar esse container em vez de instalar a partir do código.

**Instalação `pipx` / `[noavx]` (Linux):** `[noavx]` **não** é extra do PyPI — é o caminho do wheelhouse hospedado ([#929](https://github.com/DataBoar/data-boar/issues/929): tag `wheelhouse-x86-64-v1-2026-07-29`, dois passos `gh release download` e `pip install --no-index --find-links` / `pipx runpip`). Receita (sem receita nova): [TROUBLESHOOTING.pt_BR.md](TROUBLESHOOTING.pt_BR.md) *x86-64-v1 / wheelhouse*. Antes de rollout em frotas RHEL/Void/musl/no-AVX, confira também a matriz [ops/OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](ops/OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md) (RHEL 8/9 com passo explícito de Python 3.12; RHEL/CentOS 7 somente Docker).

**Void nativo `xbps` (canal Enterprise, quando construído):** overlay em `packaging/void/` — `xbps-src` em container **Podman Void**, serviço runit em `/etc/sv/data-boar/run`. O produto não chama `systemctl`. Passos: [VOID_XBPS_PACKAGING.pt_BR.md](ops/VOID_XBPS_PACKAGING.pt_BR.md) ([EN](ops/VOID_XBPS_PACKAGING.md)).

**macOS Homebrew (tap próprio):** `brew tap DataBoar/databoar && brew install data-boar`. Python `python@3.13` do host + pip (não é o canal Linux com CPython embarcado). Passos: [HOMEBREW_TAP.pt_BR.md](ops/HOMEBREW_TAP.pt_BR.md) ([EN](ops/HOMEBREW_TAP.md)).

### URLs principais

- **URL base:** `http://<host>:<port>/`, por exemplo `http://localhost:8088/`.
- **ReDoc:** `http://<host>:<port>/redoc` — a mesma documentação da API, só para leitura.
- **Swagger UI:** `http://<host>:<port>/docs` — documentação interativa da API (OpenAPI)
- **Health:** `http://<host>:<port>/health` — sonda de liveness para Docker/Kubernetes (sempre público mesmo com API key exigida). O corpo é só `{"status":"ok"}` (#2077).
- **Autenticação (API key opcional):** Por padrão a API não exige autenticação. Para exigir chave, use `api.require_api_key: true` e `api.api_key` **ou** `api.api_key_from_env: "VAR"` com a variável definida **antes** de subir o processo — passos em **[API_KEY_FROM_ENV_OPERATOR_STEPS.md](ops/API_KEY_FROM_ENV_OPERATOR_STEPS.md)** (EN, operador). **Passo a passo (chave + HTTPS, Let’s Encrypt, cert de lab):** **[SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md)** ([EN](ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md)). Em produção, prefira **`api_key_from_env`** para não versionar segredo em YAML rastreado.
- **Limite de falha de autenticação (#2078):** com `require_api_key` ligado, falhas vindas de um endereço de cliente são limitadas. O padrão é 5 falhas em 60 segundos (`api.auth_failure_throttle.max_failures` e `window_seconds`). `enabled: false` desliga o limite. Acima do limite a resposta é **429** com `Retry-After`. Cada **401** e cada **429** vira registro no Audit Trail: hora, método, caminho, origem e motivo. O registro não inclui a chave. `main.py --web` recusa uma chave configurada com menos de 32 caracteres (`openssl rand -hex 32`). O endereço de origem é o par direto, salvo quando esse par está em `api.trusted_proxy_cidrs`. Quando um par fora dessa lista envia `X-Forwarded-For` ou `X-Forwarded-Proto`, o log recebe um aviso por endereço (até 32 endereços), sem os valores dos cabeçalhos. Se for o seu proxy reverso, acrescente o endereço dele; se não for, não acrescente.
- **Cookie de sessão WebAuthn (#2079), mudança de padrão:** o cookie dura **12 horas** e usa `SameSite=Strict`. Um `POST`, `PUT`, `PATCH` ou `DELETE` autenticado por cookie precisa enviar `Origin` igual a `api.webauthn.origin` (mais `api.webauthn.additional_origins`, se houver) ou `Sec-Fetch-Site: same-origin`. `X-API-Key` e Bearer não passam por essa checagem. O logout invalida todas as sessões daquele usuário.
- **Pedidos WebAuthn não concluídos:** um registro ou login iniciado vale por 5 minutos, ou até o servidor reiniciar. Pedidos não concluídos não ocupam memória do servidor e não têm limite; assim, usuários atrás do mesmo endereço (NAT compartilhado ou proxy fora de `api.trusted_proxy_cidrs`) não bloqueiam uns aos outros. Cada pedido pode ser concluído uma vez. O servidor guarda os concluídos durante esses 5 minutos, até 4096 por tipo (registro e login são contados à parte). Acima disso, o pedido que está sendo concluído recebe **HTTP 429** com `Retry-After`. Esses valores são fixos, não chaves de configuração.
- **WebAuthn (opcional — fase 1 API JSON + fase 1b sessão HTML):** Com **`api.webauthn.enabled: true`**, defina a variável de ambiente indicada por **`api.webauthn.token_secret_from_env`** (padrão **`DATA_BOAR_WEBAUTHN_TOKEN_SECRET`**) **antes** de subir o processo; a falta do segredo faz o processo **encerrar na inicialização**. Habilita endpoints JSON **sem lock-in de vendor** (biblioteca open-source **`webauthn`** no PyPI) em **`/auth/webauthn/`** para registro e autenticação por passkey. **`api.require_api_key` não se aplica** a esses caminhos nem a **`GET /{locale}/login`** (para abrir a página de entrada com chave global ligada). **Bootstrap da primeira passkey (#1553):** registrar a **primeira** credencial **sempre** exige **`X-API-Key`** / Bearer válida (configure **`api.api_key`** ou **`api.api_key_from_env`**). Não há isenção key-free em loopback — reverse proxies no mesmo host costumam apresentar todo cliente como **`127.0.0.1`**. Cerimônias de autenticação (entrar depois que já existe passkey) continuam sem chave nesses caminhos. Alinhe **`api.webauthn.origin`** e **`api.webauthn.rp_id`** com a URL do navegador (HTTPS recomendado). Credenciais ficam no SQLite (`webauthn_credentials`); **`--reset-data` / wipe** apaga essas linhas. **Depois que existir pelo menos uma passkey registrada**, as páginas do painel com prefixo de idioma (**`/`, `/config`, `/reports`, `/assessment`, …**) exigem cookie de sessão WebAuthn válido, exceto **`help`**, **`about`** e **`login`** (GET). Use **`/{locale}/login`** no navegador ( **`/static/webauthn-login.js`** ) para registrar ou entrar; formulários HTML mutáveis (**`POST …/config`**, **`POST …/assessment`**) **sempre** exigem token **CSRF** assinado (**#1231** — independente do gate WebAuthn; chave estável opcional via **`DATA_BOAR_HTML_CSRF_SECRET`**, senão o segredo WebAuthn quando configurado, senão segredo efêmero do processo). RBAC por rota (opcional; item seguinte) pode complementar quando habilitado. Ver **[ADR 0033](adr/ADR-0033-webauthn-open-relying-party-json-endpoints.md)** (EN).
- **RBAC (opcional — fase 2, Pro+ `dashboard_rbac`):** Com **`api.rbac.enabled: true`** e tier efetivo que permita **`dashboard_rbac`** (`licensing.effective_tier` no YAML ou claim **`dbtier`** no JWT com enforcement — mesma regra das outras funções com tier), rotas protegidas exigem **papéis**: `admin` (tudo), `dashboard`, `scanner`, `reports_reader`, `config_admin`, e **`audit_logs.read`** para **`GET /logs`** / **`GET /logs/{session_id}`**. **`GET`/`POST /{locale}/config`** exige **`config_admin`** ou **`admin`** (#414). A **chave global de API** (quando presente e correta) recebe **`api.rbac.api_key_roles`**; sessões WebAuthn usam a coluna **`roles_json`** na linha correspondente de `webauthn_credentials` (array JSON de nomes de papel), ou **`api.rbac.default_roles`** quando **`roles_json`** estiver vazio. **401** sem principal; **403** com papéis insuficientes. Quando o RBAC **não** estiver ativo, `/logs` segue a mesma postura de `/findings` / `/report` (ainda sujeito a `api.audit_logs.enabled` / directory e a **`api.require_api_key`** quando essa flag estiver ligada). **`GET /status`** e **`GET /health`** incluem **`enterprise_surface.access_surface.rbac`** (`enabled` vs `not_implemented`). Tier **Community** não habilita RBAC no produto; use **`require_api_key`**, proxy reverso ou rede. Veja o plano interno **`PLAN_DASHBOARD_REPORTS_ACCESS_CONTROL.md`** (na lista *Internal and reference* em `docs/README.md`; GitHub **#86**); **SSO/OIDC** empresarial permanece na fase **3**.
- **Prática recomendada para a página de configuração (opcional):** se a sua equipe tem papéis separados, dê `config_admin` a quem já cuida dos alvos e das credenciais, e use uma conta somente leitura em cada alvo. Quando o endereço de um alvo mudar, revise também a senha salva: a senha mascarada é mantida ao salvar, e a próxima varredura a usa com o novo endereço. Nada disso é obrigatório. Uma equipe pequena, ou uma pessoa que faz tudo, pode usar o produto sem isso.
- **Valores ocultos na página de configuração:** os segredos aparecem como `# REDACTED - set via env or vault`, inclusive um segredo sem aspas que o YAML lê como número ou data. Ao salvar, um valor deixado oculto ou em branco mantém o segredo atual. Itens de uma lista são pareados por `name` ou `id`, nunca pela posição. Se um valor oculto não corresponder a exatamente um item atual (por exemplo, depois de renomear um item), a gravação é recusada com *Config not saved* e o caminho da chave. Digite o valor real ali ou restaure o nome original do item.
- **`GET /health` (sempre público):** Sonda de liveness para balanceadores e orquestradores. O corpo é exatamente `{"status":"ok"}` (#2077). **Não** é necessário (nem checado) `X-API-Key` / Bearer. Licença, `dashboard_transport`, `enterprise_surface`, **`trust_state`** / **`trust_reasons`** / **`output_confidence`** e **`integrity`** ficam no **`GET /status`** autenticado. Quando o âncora não puder ser lido, **`integrity.error`** é **só o nome da classe** da exceção (`type(e).__name__` — #1721); `str(e)` fica no log do operador via **`SanitizeLogFilter`**.
- **Demais rotas** (HTML com prefixo de idioma, `GET /status`, `POST /scan`, `GET /en/config`, OpenAPI `/docs`, etc.): com `require_api_key` e chave resolvida, envie **X-API-Key** ou **Authorization: Bearer**. **401** = chave ausente ou inválida. **503** = `require_api_key` true porém nenhuma chave resolvida (corrija config/ambiente). O **`main.py --web` encerra com código 2** nesse caso para não subir dashboard aberto por engano.
- **Rollout:** Inventário de consumidores da API (scripts, cron, CI, probes), **staging** primeiro com TLS + chave quando couber, depois produção com janela curta de compatibilidade se necessário — **[SECURE_BY_DEFAULT_BLOCKERS_AND_MIGRATION.pt_BR.md](ops/SECURE_BY_DEFAULT_BLOCKERS_AND_MIGRATION.pt_BR.md)**. Com HTTPS ou HTTP explícito, use **`GET /status`** e **`--export-audit-trail`** (campos `dashboard_transport`, e **`maturity_assessment_integrity`** quando aplicável) para auditar postura.
- Veja [SECURITY.pt_BR.md](../SECURITY.pt_BR.md) (chave opcional).

### Dashboard web {#web-dashboard}

As páginas HTML usam **prefixo de idioma** (`/en/…`, `/pt-br/…`). Acessar `/`, `/reports`, `/config`, `/help` ou `/about` **sem** prefixo redireciona conforme cookie `db_locale`, cabeçalho `Accept-Language` e `locale.default_locale` no YAML (veja bloco `locale` em [USAGE.md](USAGE.md)). As rotas JSON da API continuam **sem** prefixo.

**Passo a passo (não técnico, primeira execução):**

1. **Abra** o painel no navegador: `http://127.0.0.1:8088/pt-br/` (ou `/en/`). O servidor precisa estar no ar antes — veja [Servidor API (`--web`)](#servidor-api---web) (texto plano exige `--allow-insecure-http`; fora do loopback use TLS).

   ![Painel — formulário de varredura](img/dashboard/pt-br/scan-start.png)

2. **(Opcional) Identifique a execução:** preencha **Cliente / tenant** e **Técnico / operador** nos campos do formulário — aparecem na planilha **Report info** do relatório.
3. **Confira os alvos (opcional):** abra **Configuração** e verifique bancos, sistemas de arquivos ou outros alvos listados — a próxima varredura usa exatamente esse arquivo.

   ![Configuração — alvos em YAML](img/dashboard/pt-br/config.png)

4. **Inicie a varredura:** clique em **Iniciar varredura**. A página acompanha o status enquanto a auditoria roda (`POST /scan` por baixo).
5. **Abra Relatórios:** ao terminar, vá para a página **Relatórios** (`/pt-br/reports` ou `/en/reports`).
6. **Baixe:** clique em **Baixar** na linha da sessão para obter o relatório Excel (e o mapa de calor). Sem shell nem chamada de API.

   ![Relatórios — botão Baixar por sessão](img/dashboard/pt-br/reports-download.png)

**Páginas:**

- **Dashboard:** `http://<host>:<port>/en/` (ou `/pt-br/`)
- **Reports:** `http://<host>:<port>/en/reports`
- **Configuration:** `http://<host>:<port>/en/config`
- **Help:** `http://<host>:<port>/en/help` — início rápido, exemplos de config, detecção de sensibilidade e `recommendation_overrides`, links para README e USAGE (EN/pt-BR)
- **Entrar (WebAuthn):** `http://<host>:<port>/en/login` — registro e login por passkey no navegador quando **`api.webauthn.enabled`**; script **`webauthn-login.js`**. Com WebAuthn desligado, a página explica isso. Enquanto **não** houver passkey registrada, o dashboard HTML continua acessível sem esta página (bootstrap). Depois de **uma ou mais** passkeys, visitantes sem sessão são redirecionados para cá a partir das outras URLs do painel.
- **About:** `http://<host>:<port>/en/about` — aplicação, versão, autor e licença (conforme LICENSE)
- **Autoavaliação (POC):** `http://<host>:<port>/en/assessment` — placeholder quando **`api.maturity_self_assessment_poc_enabled`** está ligado; **404** se desligado. **Tier:** `licensing.effective_tier` no YAML para lab, ou claim **`dbtier`** no JWT com `licensing.mode: enforced` (**Pro+** para esta funcionalidade). Com enforcement ligado e JWT de licença válido, **`dbtier` prevalece sobre `effective_tier` no YAML** neste gate (mesma regra das outras funcionalidades do painel com tier). Opcional **`api.maturity_assessment_pack_path`** para YAML do questionário (`core/maturity_assessment/pack.py`); **`scores`** opcionais por resposta no YAML alimentam o **total da rubrica** no resumo pós-envio. Opcional **`DATA_BOAR_MATURITY_INTEGRITY_SECRET`** (ou **`api.maturity_integrity_secret_from_env`**) para **HMAC-SHA256 por linha** (integridade / anti-adulteração casual; **não** é criptografia). **`GET /status`** expõe **`maturity_assessment_integrity`** para demonstrar o resumo. Após **POST**, o redirect traz **`saved=1`** e **`batch=`**; o HTML mostra **resumo do envio** (linhas gravadas, pontuação da rubrica quando configurada, totais HMAC daquele batch) e, com respostas no SQLite, uma tabela de **envios recentes** por **batch** (mais recente primeiro). **Exportação:** `GET /{locale}/assessment/export?batch=<id>&format=csv` ou `format=md` devolve **anexo** (download); não há exportação automática em disco no produto — salve pelo navegador ou redirecione `curl` para arquivo. Com **`api.require_api_key`** ativo, envie **`X-API-Key`** ou **`Authorization: Bearer`** como nas outras rotas do painel. Sem texto proprietário do questionário no repositório público.

**O que o dashboard mostra:**

- Estado da varredura (`Running`/`Idle`), ID da sessão atual, contagem de achados.
- Estatísticas da última execução (achados em bancos, filesystem, falhas, total).
- Gráfico **“Progress over time”** com total de achados e score de risco (0–100) por sessão.
- Campos de entrada para **cliente/tenant** e **técnico/operador**, usados ao clicar em “Start scan”.
- Tabela de sessões recentes com:
- ID, data de início, tenant, técnico, achados DB/FS, falhas e link “Download” (gera o Excel dessa sessão).

### Rotas de API (resumo)

| Método  | Endpoint                            | Finalidade                                                                                              |
| ---     | ---                                 | ---                                                                                                     |
| `POST`  | `/scan` ou `/start`                 | Inicia uma varredura completa em background; retorna `session_id`. **Exige** `Content-Type: application/json` (`{}` vazio basta) — senão **HTTP 415**. `Sec-Fetch-Site: cross-site` → **HTTP 403**. Corpo JSON opcional: `tenant`, `technician` (texto) e os booleanos que valem só nesta execução: `scan_compressed`, `content_type_check`, `scan_for_stego`, `jurisdiction_hint`, `validate_crypto` (liga `scan.validate_crypto` nesta execução) e `scheduled` (marca varredura disparada por agendador; exige a feature Pro+ `scheduled_scans`, senão o pedido é recusado). **HTTP 409** se já houver varredura em execução neste processo. |
| `POST`  | `/scan_database`                    | Inicia varredura pontual de um único banco (body JSON). Pode incluir `tenant` e `technician`. **HTTP 409** se já houver varredura em execução neste processo. |
| `POST`  | `/scan-text`                        | Varredura de texto pré-LLM. Corpo JSON: `{"text": "..."}`. Devolve só classes e contagens de achados (nunca valores), ex.: `{"findings": [{"category": "EMAIL", "count": 2}]}`, ou `{"findings": []}` quando não há achado. **Desligada por padrão:** defina `api.scan_text: true`, senão **HTTP 404**. **Exige** `Content-Type: application/json` (senão **HTTP 415**). **HTTP 413** acima de 10 MB e **HTTP 429** acima de `rate_limit.scan_text_per_minute` (padrão 30). Não cria sessão de varredura. |
| `POST`  | `/scan_pdf`                         | Gate de exportação executiva em PDF (recurso `report_pdf`, Pro+). Não lê corpo na requisição. Exige licença com `report_pdf` (**HTTP 403** caso contrário). Devolve **HTTP 202** com `{"status": "accepted", "feature": "report_pdf"}`; **ainda não gera PDF**. |
| `GET`   | `/status`                           | Retorna `running`, `current_session_id`, `findings_count`, além de **`trust_state`** / **`trust_reasons`** / **`output_confidence`** canônicos, `runtime_trust`, **`detection_prefilter`** (#1411), `dashboard_transport`, `enterprise_surface` e **`maturity_assessment_integrity`** (resumo HMAC das respostas do POC quando configurado). |
| `GET`   | `/report`                           | Baixa o último relatório Excel gerado (ou gera a partir da sessão mais recente).                        |
| `GET`   | `/heatmap`                          | Baixa o último heatmap PNG gerado (sessão mais recente).                                                |
| `GET`   | `/logs`                             | Baixa o arquivo de log mais recente (`audit_YYYYMMDD.log`) com registros de conexões e achados.         |
| `GET`   | `/list`                             | Lista sessões anteriores (JSON). A lista HTML fica em `/en/reports` ou `/pt-br/reports`.                |
| `GET`   | `/reports/{session_id}`             | Gera (se necessário) e baixa o relatório Excel para a sessão indicada.                                  |
| `GET`   | `/heatmap/{session_id}`             | Gera (se necessário) e baixa o heatmap PNG para a sessão indicada.                                      |
| `GET`   | `/logs/{session_id}`                | Baixa o log da sessão (`match` por conteúdo primeiro; fallback por dia UTC para `audit_YYYYMMDD.log` quando necessário), para análise detalhada da sessão. |
| `POST`  | `/auth/webauthn/registration/options` | **Opcional.** Com **`api.webauthn.enabled`**, devolve JSON de criação WebAuthn + `state` opaco (ADR 0033, EN). |
| `POST`  | `/auth/webauthn/registration/verify` | **Opcional.** Verifica registro; grava passkey no SQLite; define cookie de sessão. |
| `POST`  | `/auth/webauthn/authentication/options` | **Opcional.** Opções de autenticação + `state`. |
| `POST`  | `/auth/webauthn/authentication/verify` | **Opcional.** Verifica autenticação; atualiza cookie. |
| `GET`   | `/auth/webauthn/status`             | **Opcional.** `{ enabled, registered_credentials, session_authenticated }` quando WebAuthn está ligado. |
| `POST`  | `/auth/webauthn/logout`             | **Opcional.** Remove cookie de sessão WebAuthn. |
| `PATCH` | `/sessions/{session_id}`            | Atualiza/limpa o tenant de uma sessão existente (`{ "tenant": "..." }`).                                |
| `PATCH` | `/sessions/{session_id}/technician` | Atualiza/limpa o técnico de uma sessão existente (`{ "technician": "..." }`).                           |
| `GET`   | `/en/about` (ou outro prefixo de locale) | Página About (HTML): aplicação, versão, autor, licença.                                            |
| `GET`   | `/about/json`                       | Informações de about em JSON (nome, versão, autor, licença, copyright).                                 |
| `GET`   | `/findings`                         | Sessão mais recente: lista JSON unificada de achados BD + filesystem.                                                                 |
| `GET`   | `/findings/csv`                     | Mesma sessão em CSV UTF-8. Células string que começam com `=`, `+`, `-`, `@`, TAB ou CR recebem `'` à frente (`excel_sanitize_cell`, CWE-1236 / #1723). |
| `GET`   | `/findings/{session_id}`          | Mesmo esquema JSON para uma sessão específica.                                                                                          |
| `GET`   | `/findings/{session_id}/csv`      | CSV da sessão (mesma sanitização que `/findings/csv`).                                                                                |
| `GET`   | `/health`                           | Liveness para Docker e Kubernetes. Corpo público é exatamente `{"status":"ok"}` (#2077). A postura fica em `GET /status`. |

Um processo mantém **um** `AuditEngine`. `POST /scan`, `/start` e `/scan_database` reservam esse slot **quando a requisição é aceita**, não quando a tarefa em background começa. Um segundo início sobreposto responde **HTTP 409** (`Audit already in progress.`). O **HTTP 429** de `rate_limit` é um teto separado (SQLite). Varreduras em paralelo exigem instâncias separadas (`api.workers` acima de 1 não é suportado). Salvar a configuração durante uma varredura não libera o slot: a varredura em curso termina com a configuração antiga e a próxima usa o arquivo novo. As varreduras da API aplicam o mesmo teto de workers da licença que a CLI. A sessão termina como `completed_errors` quando um erro deixou um alvo sem leitura, no todo ou em parte (por exemplo `unreachable`, `auth_failed` ou `error`). Um limite (`limit_reached`) não é erro: a sessão ainda termina como `completed`.

---

## 3. Exemplos de uso da API com curl

**Para automação / scripting** — use os exemplos `curl` abaixo em CI, cron ou integrações. Para DPO, jurídico e outros perfis não técnicos, prefira o [passo a passo do painel web](#web-dashboard) e [Baixando relatórios (web)](#baixando-relatorios-web) primeiro.

### Iniciar varredura completa

```bash
# Sem metadados extras: Content-Type JSON é obrigatório mesmo com corpo vazio (HTTP 415 sem ele)
curl -X POST http://localhost:8088/scan \
  -H "Content-Type: application/json" \
  -d '{}'

# Com tenant e technician
curl -X POST http://localhost:8088/scan \
  -H "Content-Type: application/json" \
  -d '{ "tenant": "Acme Corp", "technician": "Alice V." }'
```

Navegadores que enviam `Sec-Fetch-Site: cross-site` nesses dois caminhos recebem **HTTP 403**. Os `POST` same-origin do dashboard já enviam JSON.

## Resposta (200)

```json
{
  "status": "started",
  "session_id": "a1b2c3d4-20250301_143022"
}
```

- Use o `session_id` para baixar depois o relatório dessa sessão (veja os exemplos de download abaixo).

### Verificar status

```bash
curl http://localhost:8088/status
```

## Resposta (200) — GET /status

```json
{
  "running": true,
  "current_session_id": "a1b2c3d4-20250301_143022",
  "findings_count": 42
}
```

- Quando `running` é `false`, a auditoria de `current_session_id` terminou.

### Varredura pontual de banco de dados

```bash
curl -X POST http://localhost:8088/scan_database \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Ad-hoc Postgres",
    "host": "db.example.com",
    "port": 5432,
    "user": "audit",
    "password": "secret",
    "database": "mydb",
    "driver": "postgresql+psycopg2",
    "tenant": "Acme Corp",
    "technician": "Alice V."
  }'
```

**Resposta (200):** igual à do `/scan`: `{"status": "started", "session_id": "..."}`.

Um corpo que não corresponde por completo a um alvo de banco configurado exige `api.allow_adhoc_targets: true` (padrão `false`; sem isso, **HTTP 403**). Outras duas regras protegem a rede e os arquivos do servidor:

- **Hosts privados ou de loopback:** `"allow_private_networks": true` no corpo é apenas um pedido. Ele é aceito quando o alvo configurado correspondente tem `allow_private_networks: true`, ou quando o operador define `api.allow_adhoc_private_networks: true` (padrão `false`). Caso contrário, a resposta é **HTTP 400**.
- **Drivers que abrem arquivo (`sqlite`, `duckdb`):** aceitos somente quando o corpo corresponde por completo a um alvo configurado. Caso contrário, a resposta é **HTTP 400**.

```yaml
api:
  allow_adhoc_targets: true
  allow_adhoc_private_networks: true   # só se a varredura pontual precisar alcançar hosts privados
```

### Listar sessões anteriores

```bash
curl http://localhost:8088/list
```

## Resposta (200) — GET /list

```json
{
  "sessions": [
    {
      "session_id": "a1b2c3d4-20250301_143022",
      "started_at": "2025-03-01LAB-NODE-01:30:22",
      "finished_at": "2025-03-01LAB-NODE-01:35:10",
      "status": "completed",
      "tenant_name": "Acme Corp",
      "technician_name": "Alice V.",
      "database_findings": 12,
      "filesystem_findings": 30,
      "scan_failures": 0
    }
  ]
}
```

Use qualquer `session_id` da lista para baixar o relatório daquela sessão (veja abaixo).

### Baixar o último relatório Excel

```bash
curl -o report.xlsx http://localhost:8088/report
```

- Devolve o **último** Excel gerado.
- Se não houver relatório, o servidor pode tentar gerar um a partir da sessão atual ou da mais recente; se não houver nenhuma, a resposta é **404** com `{"detail": "Report not available. Run a scan first."}`.

### Baixar o último arquivo de log

```bash
curl -o audit.log http://localhost:8088/logs
```

- Devolve o arquivo `audit_YYYYMMDD.log` mais recente gravado pela aplicação.
- Se não houver arquivo de log, a resposta é **404** com `{"detail": "No log files found."}`.

**Formato das linhas do audit log (leia antes de interpretar caminhos):** As linhas seguem o padrão `Finding: origem | rótulo_do_target | localização | sensibilidade | padrão` e `Connected: rótulo_do_target (tipo) em localização`. O **`rótulo_do_target`** é um nome **único e higienizado** por alvo (`audit_log_name`), derivado do config — pode não ser idêntico ao `name` bruto. Em alvos **filesystem**, a **`localização`** costuma ser um **caminho POSIX relativo à raiz de varredura resolvida** (sem letra de drive nem home). A própria raiz aparece como `nome_da_pasta?8_hex` (não é caminho absoluto completo). Se um arquivo **resolve fora** da raiz (ex.: symlink), a **localização** vira `rótulo_do_target?12_hex` em vez de vazar caminho absoluto — use a linha no SQLite/Excel como evidência canônica. Conectores de compartilhamento remoto que abrem arquivos compactados via temporário mantêm no log estilo `arquivo.zip|caminho/interno.txt`.

### Baixar o último heatmap PNG

```bash
curl -o heatmap.png http://localhost:8088/heatmap
```

- Devolve o **último** heatmap PNG da sessão mais recente (gera o heatmap e o relatório, se preciso).
- Se não houver sessão adequada, a resposta é **404** com uma mensagem como `{"detail": "Heatmap not available. Run a scan first."}`.

### Baixar o relatório de uma sessão específica (anterior)

```bash
curl -o report_20250301.xlsx \
  "http://localhost:8088/reports/a1b2c3d4-20250301_143022"
```

- **Gera de novo** o Excel (e o heatmap) desse `session_id` e devolve o arquivo.
- Se a sessão não tiver dados ou a geração falhar, a resposta é **404** com `{"detail": "No data for session ... or report generation failed."}`.

### Baixar o heatmap de uma sessão específica (anterior)

```bash
curl -o heatmap_20250301.png \
  "http://localhost:8088/heatmap/a1b2c3d4-20250301_143022"
```

- Gera de novo o relatório (e o heatmap) desse `session_id`, se preciso, e devolve o PNG.
- Se não houver heatmap para a sessão (por exemplo, sem achados), a resposta é **404** com `{"detail": "Heatmap not available for session ..."}`.

### Baixar o arquivo de log associado a uma sessão específica

```bash
curl -o audit_20250301.log \
  "http://localhost:8088/logs/a1b2c3d4-20250301_143022"
```

Esse endpoint procura, entre os arquivos `audit_YYYYMMDD.log` disponíveis (do mais recente para o mais antigo), o primeiro cujo conteúdo contenha o `session_id` informado e devolve esse arquivo. Se nenhum contiver, a resposta é **404** com `{"detail": "No log file contains session_id ..."}`.

## Fluxo típico

1. `POST /scan` → guarde o `session_id`.
1. Consulte `GET /status` até `running` ficar `false`.
1. Baixe o último relatório: `GET /report` → salve como Excel.
1. Ou liste as sessões com `GET /list` e baixe uma específica: `GET /reports/<session_id>`.

---

## 4. Configuração: alvos e credenciais

A aplicação usa **um único** arquivo de config (YAML ou JSON). A API o carrega de:

- Variável de ambiente **`CONFIG_PATH`**, ou
- **`config.yaml`** no diretório de trabalho do processo.

A CLI usa o caminho passado em `--config` (ex.: `config.yaml`). No **servidor web**, garanta que o processo tenha `CONFIG_PATH` definida ou seja iniciado num diretório que contenha o `config.yaml`.

### Local e formato do arquivo de config

- **Local:** qualquer caminho; nomes comuns: `config.yaml`, `config/config.json`. O formato antigo `config/config.json`, com `databases` e `file_scan.directories`, é convertido automaticamente.
- **Chaves da raiz:** `targets`, `file_scan`, `report`, `api`, `sqlite_path`, `scan`, **`rate_limit`**, **`timeouts`** e, opcionais, **`sql_sampling`** (tetos hierárquicos de linhas para alvos SQL/Snowflake), `ml_patterns_file`, `ml_patterns_files`, `dl_patterns_file`, `regex_overrides_file`, `regex_overrides_files`, `compliance_frameworks`, `sensitivity_detection`, `learned_patterns`, **`pattern_files_encoding`**, **`findings_sink`**, **`notifications.findings_push`** (push para SIEM/webhook, Pro+, [§5.2](#push-de-achados-siem)) e **`ropa`** (insumos das evidências do RoPA, [§5.3](#export-de-evidências-do-ropa-pro)).

### Config inicial (copiar e colar) e onde começar {#config-inicial-exemplos}

Se você está **começando agora** (jurídico, DPO, liderança de auditoria ou **validação de capacidades**) e precisa de **um único arquivo** para alinhar com a TI **sem** ler todos os guias primeiro:

1. Abra o **hub** **[docs/samples/README.pt_BR.md](samples/README.pt_BR.md)** ([EN](samples/README.md)) — ele aponta para o YAML *starter*, o modelo mínimo Docker, o CSV de escopo e explica **`config/config.json`** (JSON legado só para referência).
1. Copie **[deploy/samples/config.starter-lgpd-eval.yaml](../deploy/samples/config.starter-lgpd-eval.yaml)** para a sua máquina como **`config.yaml`**. O arquivo traz **valores padrão utilizáveis** (duas pastas + um banco + timeouts + limite de taxa + termos ML/DL) e **blocos opcionais comentados** (ex.: arquivos compactados, `file_passwords`, `learned_patterns`) para ir habilitando aos poucos.
1. Substitua os caminhos **fictícios** (`/opt/lgpd-demo/...`) e o host **`192.0.2.10`** (rede só de documentação) pelos valores de laboratório reais.
1. Defina a variável de ambiente de **`pass_from_env`** (exemplo: `DATA_BOAR_DEMO_DB_PASSWORD`) **antes** de subir o processo — não coloque senhas reais no YAML em produção. Em REST o nome usa o prefixo `DATA_BOAR_` / `REST_API_` / `API_`; um alvo de banco não-REST pode manter o nome que o operador já usa. O starter já lista `192.0.2.10` em `allowed_hosts` (só exigido com `DATA_BOAR_CREDENTIAL_STRICT=1`).
1. Execute uma varredura one-shot: `uv run python main.py --config config.yaml` ou suba o painel com o mesmo `--config`.

O *starter* **não** substitui os grandes YAML de **`docs/compliance-samples/`** (ajuste fino por norma).

Em **Docker**, comece por **[deploy/config.example.yaml](../deploy/config.example.yaml)** e una trechos do *starter* se precisar de um perfil de laboratório mais completo.

**JSON legado:** O arquivo **`config/config.json`** no repositório só ilustra o formato antigo `databases` + `file_scan.directories` — veja **[config/README.pt_BR.md](../config/README.pt_BR.md)**. **Prefira YAML** em projetos novos.

### Importação de escopo a partir de CSV (fragmento de config) {#scope-import-csv-fragment}

Dá para **montar a lista de `targets`** a partir de um **CSV canônico** (por exemplo exportado de uma planilha) e gerar um **fragmento YAML** para colar em `targets:` ou salvar em arquivo para revisão. O produto **não** mescla automaticamente com um `config.yaml` existente; o operador revisa e integra manualmente ou com ferramentas próprias.

- **Script:** `uv run python scripts/scope_import_csv.py <arquivo.csv>` imprime YAML no stdout; `-o saida.yaml` grava arquivo. `--no-merge-hint` omite o bloco inicial de comentários.
- **Coluna obrigatória:** `type` (ex.: `filesystem`, `postgresql`, `mysql`, `database`, `smb`, `nfs`). Cabeçalhos são reconhecidos sem distinção de maiúsculas/minúsculas; espaços viram `_`. O separador pode ser `,` ou `;`, detectado pela linha de cabeçalho. Uma `port` inválida interrompe a importação e indica a linha.
- **Colunas usuais:** `name`, `path`, `host`, `port`, `database`, `driver`, `user`, `pass_from_env`, `user_from_env`, `share`, `domain`, `export_path`, `recursive`, além de breadcrumbs opcionais: `asset_id`, `hostname`, `ip`, `tags` (vários valores com `|` ou `;`), `path_hints`, `port_hints`, `source_system`, `source_export_type`, `confidence`. Metadados opcionais ficam em `scope_import` em cada alvo.
- **Segredos:** Prefira `pass_from_env` / `user_from_env` no CSV; **não** coloque senhas reais no arquivo.
- **Privacidade:** Exportações podem listar infraestrutura sensível — trate como config (permissões, evite commit acidental). Ver [SECURITY.md](../SECURITY.md).
- **Exemplo:** [`deploy/scope_import.example.csv`](../deploy/scope_import.example.csv).
- **Quem não é de TI:** [docs/ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md](ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md) ([EN](ops/SCOPE_IMPORT_QUICKSTART.md)) — montar o CSV a partir de planilha ou memória quando ainda não houver export do CMDB.

O comportamento está em `config/scope_import_csv.py` (v1: `filesystem`, `database` / aliases SQL, `smb`, `nfs`). Detalhes em inglês: [USAGE.md](USAGE.md) (mesma seção).

### Encoding de arquivos (config e arquivos de padrões) {#file-encoding-config-and-pattern-files}

Config e amostras de conformidade podem usar diferentes conjuntos de caracteres. A aplicação suporta isso para que termos multilíngues (ex.: japonês, árabe, francês) e ambientes legados não quebrem em produção.

- **Arquivo de config:** Lido com **auto-detecção**: UTF-8, UTF-8 com BOM, ANSI Windows (cp1252) e Latin-1 são tentados em ordem. Não é necessário definir encoding para o config principal.
- **Arquivos de padrões** (`regex_overrides_file`, `regex_overrides_files`, `ml_patterns_file`, `ml_patterns_files`, `dl_patterns_file`): Lidos com o encoding definido por **`pattern_files_encoding`** (padrão **`utf-8`**). Use quando seus YAML/JSON estiverem em outro encoding (ex.: `cp1252`, `latin_1`, `utf-8-sig`). Bytes inválidos são substituídos para que um caractere problemático não derrube a varredura. Chaves em lista mesclam na ordem (arquivo posterior vence no mesmo `name` de regex ou `text` de ML), mesma ideia de **`sql_sampling_files`**. Opcional **`compliance_frameworks: [lgpd, pci_dss, …]`** resolve para `docs/compliance-samples/compliance-sample-<id>.yaml`. O **`recommendation_overrides`** de cada amostra referenciada entra em **`report.recommendation_overrides`** automaticamente (linhas inline ainda vencem no mesmo `norm_tag_pattern`).
- **Recomendação:** Salve todos os configs e amostras em **UTF-8** para melhor compatibilidade com conteúdo multilíngue (amostras para APAC, EMEA etc.). O relatório Excel e o heatmap suportam Unicode.

Exemplo no config:

```yaml
pattern_files_encoding: utf-8   # padrão; ou cp1252, latin_1, utf-8-sig para legado
regex_overrides_file: docs/compliance-samples/compliance-sample-uk_gdpr.yaml
ml_patterns_file: docs/compliance-samples/compliance-sample-pipeda.yaml
```

### Credenciais a partir do ambiente (segredos fora do config)

Para manter segredos **fora do arquivo de config**, use chaves **`*_from_env`**: o YAML guarda só o **nome** da variável; o valor entra no **ambiente do processo** na subida. Esse é o contrato estável — vaults (Bitwarden hoje; Fase B `@vault:` / vaults corporativos depois) devem **injetar na mesma camada de env**. Ponte opcional: `~/.config/databoar/*.env` + `scripts/databoar-env-load.sh` / `.ps1`. Detalhe: [OPERATOR_CREDENTIALS_FROM_ENV.pt_BR.md](ops/OPERATOR_CREDENTIALS_FROM_ENV.pt_BR.md) ([EN](ops/OPERATOR_CREDENTIALS_FROM_ENV.md)). Bitwarden como fonte humana: [OPERATOR_SECRETS_BITWARDEN.pt_BR.md](ops/OPERATOR_SECRETS_BITWARDEN.pt_BR.md).

Dois requisitos no load (#2086 / #2164), para `pass_from_env`, `password_from_env`, `user_from_env` e `token_from_env`:

- Em alvos **REST**, o **nome** começa com **`DATA_BOAR_`**, **`REST_API_`** ou **`API_`** (#1977). Em alvos não-REST o nome que o operador já usa continua válido.
- Um nome reservado deste processo é recusado em todo tipo. Listas de host (`allowed_hosts` / `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS`) só entram com `DATA_BOAR_CREDENTIAL_STRICT=1`.

Nome REST fora do prefixo levanta `ValueError` e o segredo não é copiado. No modo estrito, destino fora da lista também. Exemplo: `pass_from_env: DATABOAR_PG_PASSWORD` com `host: db.example.com`. Com `DATA_BOAR_CREDENTIAL_STRICT=1`, o `allowed_hosts` do YAML só estreita a env `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (host sem porta); lista ausente ou vazia falha fechada. Opt-out de laboratório no modo estrito: `DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED=1`. Veja [SECURITY.pt_BR.md](SECURITY.pt_BR.md).

### Detecção de sensibilidade: termos de treino de ML e DL

As **palavras de treino de ML e DL** ficam no config principal (inline) ou em arquivos YAML/JSON separados. O pipeline é **híbrido**: regex → ML (TF-IDF + RandomForest) → DL opcional (embeddings de sentença + classificador). Os termos de ML e de DL usam o mesmo formato: uma lista de `{ text, label }`, com `label` = `sensitive` ou `non_sensitive`.

**Aceleração do estágio de regex em Rust (#1414 / observabilidade #1411–#1412):** a direção do produto é que o `boar_fast_filter` **execute o mesmo estágio de regex** do `SensitivityDetector` (padrões embutidos + YAML / plugins), com vereditos equivalentes onde os motores casam. Ele **não** é um pré-filtro que pula lotes não suspeitos antes de ML/DL, e **não** é uma trava de zero regressão (sem pulo, a trava não se aplica). Forma de aceite **B** ([ADR 0083](adr/ADR-0083-rust-regex-stage-superset-accept-form-b.md)): ``findings(Rust) ⊇ findings(Python)``, com extras atribuíveis. Nos planos pagos, quando o wheel não está presente, o caminho volta ao OpenCore em Python puro (o PyPI nunca entrega a extensão Rust; veja [TROUBLESHOOTING.pt_BR.md](TROUBLESHOOTING.pt_BR.md)). O **regex determinístico** (embutido + `regex_overrides_file` / amostras de conformidade) continua sendo o catálogo aberto em [compliance-samples/](compliance-samples/). Confira o estado do motor com ``--prefilter-status``, com as linhas WARN/OK de ``--validate-config``, com ``GET /status`` → ``detection_prefilter`` ou com ``detection_prefilter`` em ``scan_manifest_*.yaml`` (#1412). Essas superfícies são **só observabilidade**: não mudam achados por si.

- **Arquivos:** `ml_patterns_file`, `dl_patterns_file` – caminhos de YAML/JSON com uma lista de `{ text, label }`.
- **Inline:** `sensitivity_detection.ml_terms`, `sensitivity_detection.dl_terms` – mesma estrutura; quando preenchidos, prevalecem sobre o arquivo correspondente.
- **Backend de DL:** opcional; instale com `uv pip install -e ".[dl]"`. Com o extra instalado e termos de DL fornecidos, a confiança é combinada com a do ML, para melhor detecção semântica. O job **`test-dl`** do GitHub Actions instala `--extra dl` e executa de fato `SentenceTransformer.encode()` por `core/dl_backend.py` (não só o import). O pytest padrão e o job **`test-extras`** não instalam esse extra.
- **Redução de falso negativo (opcional):** `sensitivity_detection.medium_confidence_threshold` (padrão 40, faixa 1–69) ajusta com que facilidade pontuações limítrofes de ML/DL viram **MEDIUM**; `detection.persist_low_id_like_for_review` (padrão false) faz o conector SQL gravar colunas **LOW** com cara de identificador na aba **Suggested review (LOW)** do Excel. Veja [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md).

**Descrição completa e exemplos:** [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md) (pt-BR) · [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) (EN).

#### Formatos de CNPJ (legado numérico e alfanumérico)

Para o **CNPJ** brasileiro, o detector inclui dois padrões regex embutidos:

- `LGPD_CNPJ` – formato **legado, apenas numérico** (14 dígitos, pontuação opcional `./-/`: `XX.XXX.XXX/XXXX-XX`).
- `LGPD_CNPJ_ALNUM` – formato **alfanumérico** em que as 12 primeiras posições podem conter `A–Z` ou `0–9`, e as duas últimas posições permanecem dígitos (check digits); a pontuação é opcional nos mesmos lugares.

Ambos usam o mesmo `norm_tag` (`LGPD Art. 5`). Nesta etapa a detecção é apenas por **compatibilidade de formato** (sem validação de dígito verificador); veja [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md#formatos-de-cnpj-brasil-numérico-legado-e-alfanumérico) para detalhes e para saber como estender/substituir padrões via `regex_overrides_file`.

#### Imagem ou documento em colunas SQL (`detection.image_blob`)

Com **`detection.image_blob`** habilitado, o conector SQL registra achados **MEDIUM** quando a amostra de uma coluna parece guardar imagem ou PDF — em coluna **binária** (BLOB, BYTEA, VARBINARY, IMAGE e tipos equivalentes) ou como **base64** (incluindo data URIs) em colunas de texto. A varredura lê no máximo um **prefixo** de cada célula (magic bytes). **Não** executa OCR e **não** grava bytes decodificados em log nem no banco de auditoria. Leitura completa de pixels ou documento fica no escopo **#2363**.

**Padrão:** `enabled: false` (sem probes SQL extras de prefixo; amostragem de texto inalterada).

```yaml
detection:
  image_blob:
    enabled: false          # true para sondar colunas binárias e prefixos base64
    sampling_rows: 5        # 1–50 linhas por coluna binária (só prefixo)
    base64_min_chars: 100   # 64–150; tamanho mínimo da sequência base64 na amostra
```

**Padrões de achado:** `IMAGE_BLOB_IN_COLUMN` (prefixo binário), `IMAGE_BASE64_IN_COLUMN` (prefixo decodificado da amostra de texto já existente). O **`norm_tag`** lista os tipos detectados (`jpeg`, `png`, `pdf`, …) e deixa explícito que o conteúdo não foi lido.

**Motores:** SQL de prefixo para SQLite, PostgreSQL, MySQL/MariaDB, Microsoft SQL Server e Oracle. O lab smoke inclui a tabela `lab_image_blob` em PostgreSQL, MariaDB, MSSQL e Oracle XE (`deploy/lab-smoke-stack/init/*/04_lab_image_blob.sql`). **MySQL** puro compartilha o builder com MariaDB nos testes unitários, mas não entra no compose padrão do lab.

**Corpus SQLite sintético (sem contêiner):** `uv run python scripts/generate_synthetic_image_blob_db.py --output /caminho/synth.sqlite --force` e aponte um alvo `sqlite` a esse arquivo com `detection.image_blob.enabled: true`.

**Demo local:** `deploy/demo-local/config.demo-local.yaml` liga a chave no PostgreSQL do pacote; o ensaio em `deploy/demo-local/rehearsal.py` valida `lab_image_blob.foto_documento` e `lab_image_blob.foto_b64`.

### Padrões regex próprios (novos valores pessoais/sensíveis)

Para detectar **novos valores possivelmente pessoais ou sensíveis** (ex.: RG, placa de veículo, número do plano de saúde), acrescente padrões regex próprios. No config principal, aponte **`regex_overrides_file`** para um arquivo YAML ou JSON com uma lista de `{ name, pattern, norm_tag }`. O detector compara cada padrão com o nome da coluna e com o texto da amostra; qualquer correspondência é reportada com sensibilidade HIGH. O seu arquivo acrescenta ou substitui padrões embutidos (CPF, CNPJ, e-mail, telefone, SSN, cartão de crédito, datas). **Formato e exemplos:** [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md#padrões-regex-customizados-detectar-novos-dados-pessoaissensíveis) ([EN](SENSITIVITY_DETECTION.md#custom-regex-patterns-detecting-new-personalsensitive-values)). Para **várias regulações e configuração de exemplo** (embutidas: LGPD, GDPR, CCPA, HIPAA, GLBA; extensível a UK GDPR, PIPEDA, POPIA, APPI, PCI-DSS ou normas próprias) e para ajuda com o ajuste, veja [COMPLIANCE_FRAMEWORKS.pt_BR.md](COMPLIANCE_FRAMEWORKS.pt_BR.md) ([EN](COMPLIANCE_FRAMEWORKS.md)).

**Outras regulações e amostras de conformidade:** há configs de exemplo prontas para **UK GDPR**, **EU GDPR**, **Benelux**, **PIPEDA**, **POPIA**, **APPI**, **PCI-DSS** e outras regiões em [compliance-samples/](compliance-samples/). Defina `regex_overrides_file` / `ml_patterns_file`, as chaves de lista no plural ou `compliance_frameworks`. Os `recommendation_overrides` da amostra entram automaticamente em `report.recommendation_overrides`. Lista completa, o que vai em cada lugar e como usar: [COMPLIANCE_FRAMEWORKS.pt_BR.md – Amostras de conformidade](COMPLIANCE_FRAMEWORKS.pt_BR.md#amostras-de-conformidade) ([EN](COMPLIANCE_FRAMEWORKS.md#compliance-samples)).

**Checklist ao usar um arquivo de amostra de conformidade:**

1. **Confirme** que `report.recommendation_overrides`, depois da carga, inclui as linhas da amostra (é automático). Só acrescente linhas inline se quiser outro texto; antes, a aba **Recommendations** caía no texto genérico quando essa cópia manual era esquecida.
1. **Revise** as entradas `regex` opcionais; padrões regionais só de dígitos podem gerar ruído em texto livre (veja [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md#padrões-genéricos-de-dígitos-e-escopo-de-falso-positivo)).
1. **Ordene** os `recommendation_overrides` inline extras de modo que os `norm_tag_pattern` **mais específicos** venham **antes** dos mais amplos (ex.: **UK GDPR** antes de **GDPR**). Vale a **primeira correspondência** (por substring). Com vários frameworks, liste primeiro em `compliance_frameworks` os ids mais específicos quando as tags puderem se sobrepor como substring.

### Rate limiting e segurança contra abuso

Para evitar DoS acidental ou abuso (muitas varreduras em sequência ou sessões demais em paralelo), use o bloco `rate_limit` no config:

```yaml
rate_limit:
  enabled: true                     # quando presente, o padrão é true
  max_concurrent_scans: 1           # máximo de varreduras em execução ao mesmo tempo (API)
  min_interval_seconds: 0           # intervalo mínimo em segundos entre inícios de varredura
  grace_for_running_status: 0       # opcional; tolerância extra quando o status ainda mostra running
  scan_text_per_minute: 30          # máximo de requisições POST /scan-text por minuto (padrão 30)
```

- Quando `rate_limit.enabled` for true, os endpoints de início de varredura (`POST /scan`, `POST /start`, `POST /scan_database`) **e** o endpoint de varredura de texto pré-LLM (`POST /scan-text`) podem responder **HTTP 429** com JSON:

  ```json
  {
    "detail": {
      "error": "rate_limited",
      "reason": "too_many_running_scans",
      "running_scans": 2,
      "max_concurrent_scans": 1,
      "source": "scan"
    }
  }
  ```

  O 429 de `POST /scan-text` tem este corpo (`rate_limit.scan_text_per_minute` define o limite; a janela é global ao processo, não por chave de API):

  ```json
  {
    "detail": {
      "error": "rate_limited",
      "reason": "Too many /scan-text requests. Wait before sending more.",
      "retry_after_seconds": 12,
      "source": "scan_text"
    }
  }
  ```

- A CLI usa a mesma lógica apenas para imprimir **avisos** (não muda o código de saída), de forma a manter scripts existentes funcionando enquanto você enxerga quando sua política bloquearia chamadas via API/dashboard.
- É possível sobrescrever os valores via variáveis de ambiente: `RATE_LIMIT_ENABLED`, `RATE_LIMIT_MAX_CONCURRENT_SCANS`, `RATE_LIMIT_MIN_INTERVAL_SECONDS`, `RATE_LIMIT_GRACE_FOR_RUNNING_STATUS`, `RATE_LIMIT_SCAN_TEXT_PER_MINUTE`.
- **Produção:** O rate limiting é a primeira linha de defesa contra abuso e sobrecarga de varreduras. Desabilitar ou relaxar os limites (ex.: `max_concurrent_scans` alto ou `min_interval_seconds` zero) aumenta o risco de abuso e esgotamento de recursos; mantenha os limites ativos com valores conservadores em produção.

### Timeouts para conexões com fontes de dados

É possível configurar timeouts de conexão e de leitura (em segundos) usados ao abrir e ler bancos, APIs ou outros alvos. Os padrões globais valem para todos os alvos; cada alvo pode sobrescrevê-los.

```yaml
timeouts:
  connect_seconds: 25   # padrão 25 — tempo máximo para estabelecer conexão
  read_seconds: 90      # padrão 90 — tempo máximo de espera para leitura/resposta
```

- **Sobrescrita por alvo:** Em qualquer alvo você pode definir `connect_timeout`, `read_timeout` ou um único `timeout` (usado para connect e read quando o outro não for definido). Os valores do alvo sobrescrevem os timeouts globais quando presentes. Valores em segundos; mínimo 1.

Exemplo (padrões globais e um alvo mais lento):

```yaml
timeouts:
  connect_seconds: 25
  read_seconds: 90

targets:

- name: fast-db

    type: database
    # usa 25 / 90
- name: slow-api

    type: api
    connect_timeout: 60
    read_timeout: 120

- name: legacy

    type: database
    timeout: 45   # 45 para connect e read
```

Os conectores usam os valores mesclados (global ou por alvo) ao abrir conexões e fazer I/O; veja o esquema do config e a documentação dos conectores.

### Timeouts e carga

Recomendações para que as varreduras permaneçam estáveis sem sobrecarregar os alvos nem esperar indefinidamente:

1. **Não espere para sempre:** Defina timeouts de conexão e de leitura para que um alvo travado não bloqueie toda a varredura. Use as dicas de falha no relatório para identificar falhas por timeout e qual alvo falhou.
1. **Não seja agressivo demais:** Timeouts muito baixos geram falsos timeouts em redes ocupadas ou lentas (ex.: durante backup). Se aparecerem muitos timeouts, **aumente** `connect_seconds` e `read_seconds` (ou por alvo `connect_timeout` / `read_timeout`) e considere reexecutar em horário de menor uso.
1. **Evite DoS e “muito rápido demais”:** Use **rate_limit** (ex.: `max_concurrent_scans: 1`, `min_interval_seconds: 5`) e **scan.max_workers: 1** (ou 2) para que o scanner não abra muitas conexões ao mesmo tempo. Isso reduz carga nos alvos e evita amplificar lentidão ou causar DoS. Em bancos de produção frágeis, prefira **limitação de taxa adaptativa (ARL)** — veja [Limitação de taxa adaptativa (ARL)](#limitação-de-taxa-adaptativa-arl) abaixo em vez de chutar um `max_workers` fixo.
1. **Janelas de backup ou manutenção:** Se as varreduras rodarem durante backup ou manutenção, aumente os timeouts e mantenha o paralelismo baixo; ou agende varreduras fora dessas janelas.
1. **Sobrescrita por alvo:** Para um banco ou API lento, defina `connect_timeout` / `read_timeout` (ou `timeout`) nesse alvo em vez de aumentar os padrões globais para todos.

### Limitação de taxa adaptativa (ARL)

**Padrão:** `scan.adaptive_rate_limit: false` — o engine usa pool fixo de `scan.max_workers` (comportamento atual).

Com **ARL ligado**, o caminho de produção `--config` (`core/engine.py`) usa `BoarThrottler` para ajustar workers **efetivos** por alvo a partir da latência observada:

| Sinal | Ação |
| ----- | ---- |
| Média móvel **&lt; 80%** de `target_latency_ms` | Aumenta workers em 1 (até `scan.max_workers`) |
| Média **&gt;** `target_latency_ms` | Reduz workers em 1 (mínimo 1) |
| Média **&gt; 2×** `target_latency_ms` | Divide workers pela metade (mín. 1) + cool-off opcional |

**Config (em `scan:`):**

```yaml
scan:
  max_workers: 4
  adaptive_rate_limit: true   # padrão false — opt-in
  # validate_crypto: false    # opcional: wiring de criptografia forte / controles (off por padrão)
  target_latency_ms: 200
```

**Config (em `api:`):**

```yaml
api:
  scan_text: false   # opt-in: habilita POST /scan-text (varredura pre-LLM)
```

**Interações:**

- **Teto de licença (#551):** `guard.worker_cap()` ainda limita `scan.max_workers` antes do scan; ARL não ultrapassa esse teto.
- **`rate_limit`:** limita **sessões** de scan na API; ARL limita **alvos** em paralelo dentro de uma sessão.
- **Freio manual:** `max_workers: 1` (ou 2) fixo continua válido; ARL é para quando o feedback de latência deve ajustar a concorrência.

**Quando usar:** SQL Server / RDS em produção frágil, sem swap — `max_workers: 8` arrisca sobrecarga; `max_workers: 1` desperdiça tempo quando a latência está boa.

Veja também [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md) e [TROUBLESHOOTING_CONNECTIVITY.pt_BR.md](TROUBLESHOOTING_CONNECTIVITY.pt_BR.md).

### Progresso ao vivo do scan (stderr, #1328)

Varreduras longas em banco podem levar dezenas de minutos. O Data Boar emite **linhas periódicas de progresso** em **stderr** (e no audit log quando configurado) para o operador não precisar estimar ETA cruzando ordem alfabética de tabelas com o SQLite.

**Formato (exemplo):** `target 2/5 (prod-rds) · table 120/450 (public.users) · ~27% · ETA ~12 min`

- **Target X/Y** — posição entre os `targets` desta sessão.
- **Table N/M** — após a descoberta SQL listar as tabelas do alvo atual (`SQLConnector.discover()` / Snowflake `_list_tables()`). **M só é conhecido depois da discovery** — não confundir com `tables_override_count` nos logs de auditoria.
- **~Z%** e **ETA** — estimativa linear após **pelo menos duas tabelas** no mesmo alvo. Sem total conhecido (alvos não-SQL), mostra `table N` sem percentual/ETA.

**Ativar / ajustar:** `scan.progress` (padrão `true`), `scan.progress_interval_seconds` (30), `scan.progress_interval_tables` (5), ou `--progress` / `--no-progress` na CLI.

Somente **observabilidade** — não altera achados, amostragem nem relatório.

### Latência de banco remoto (cross-region)

Com scanner e banco em **regiões diferentes** (ex.: estação no Brasil → RDS `us-east-1`), o tempo costuma ser dominado pelo **RTT de rede**, não pela CPU do servidor.

- **Modelo de custo:** cada amostragem de coluna paga pelo menos **1 RTT**; tempo ≈ **(consultas × RTT)**, não throughput do link.
- **Sintomas:** **CPUUtilization** baixa no CloudWatch, **ReadLatency** ~ociosa no servidor, scan ainda lento — o cliente fica em **espera de rede**.
- **Não é GIL / servidor sobrecarregado:** com CPU ociosa no RDS, investigue RTT e filas no cliente primeiro.
- **Recomendação #1:** **Co-localizar** scanner e banco — mesma **VPC/região** (jump host, runner de CI ou VM de lab na região).
- **`scan.max_workers` (SQL SQLAlchemy, [#1322](https://github.com/DataBoar/data-boar/issues/1322)):** o mesmo orçamento (depois do teto da licença) vale também **dentro** de um alvo de banco SQLAlchemy: cada worker amostra **uma tabela**, com uma conexão pooled por worker. O engine divide o orçamento entre os alvos que rodam ao mesmo tempo (`outer × inner ≤ max_workers`). Os achados persistem na ordem da descoberta de tabelas. O pool fica em **1** quando `max_workers: 1`, quando `scan.adaptive_rate_limit: true` (ARL mede latência por alvo), quando `inter_query_delay_ms` está definido, ou quando o pool SQLAlchemy não é `QueuePool` (SQLite `:memory:`). Snowflake é outro conector e **não** recebe esse pool. A amostragem de colunas dentro de uma tabela continua serial. Residuais (lote `SELECT`, pool por coluna, Snowflake, números em DB real): [#2251](https://github.com/DataBoar/data-boar/issues/2251).
- **Alvos filesystem e NFS ([#1820](https://github.com/DataBoar/data-boar/issues/1820)):** o mesmo orçamento de `scan.max_workers` (depois do teto da licença) vale também **dentro** de um alvo `filesystem` ou `nfs`: os arquivos são lidos e analisados por um pool de threads, dividido entre os alvos que rodam ao mesmo tempo, sem passar do teto. Os achados são gravados na mesma ordem do scan sequencial. No runtime Python padrão (com GIL), as threads só sobrepõem a espera de I/O, então um disco local não fica mais rápido; a detecção em paralelo de CPU exige um runtime free-threaded. `max_workers: 1` mantém o scan sequencial.
- **Como medir:** `ss -tn dst :<porta>` no cliente; **DatabaseConnections**, **ReadLatency**, **CPUUtilization** no servidor; RTT TCP de referência.

Veja [TROUBLESHOOTING_CONNECTIVITY.pt_BR.md](TROUBLESHOOTING_CONNECTIVITY.pt_BR.md) § *Latência de banco remoto* e [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md).

### API e segurança (CSP, cabeçalhos)

A API web e o dashboard enviam **cabeçalhos de segurança** em toda resposta (veja [SECURITY.md](../SECURITY.md)): X-Content-Type-Options, X-Frame-Options, **Content-Security-Policy (CSP)**, Referrer-Policy, Permissions-Policy e HSTS quando a requisição é considerada HTTPS.

- **CSP padrão:** Scripts e estilos são permitidos da origem da aplicação (`'self'`). O dashboard carrega o Chart.js do **CDN jsDelivr** (`<https://cdn.jsdelivr.ne>t`), permitido por padrão para o gráfico “Progress over time”. Uma quantidade mínima de script inline é usada para os dados do gráfico; o restante da lógica do dashboard fica em `/static/dashboard.js`.
- **CSP mais restrito:** Para remover `'unsafe-inline'` (ex.: perfil de alta segurança), você pode definir um CSP mais restrito no **proxy reverso** (sobrescrevendo o cabeçalho da aplicação) ou usar um toggle de env/config se a aplicação passar a oferecer um no futuro. Com CSP mais restrito, todo script e estilo deve vir de origens permitidas (`'self'` e o CDN); qualquer script inline restante nos templates precisaria ser refatorado para arquivos externos. Veja [SECURITY.md](../SECURITY.md) e [docs/deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md) ([EN](deploy/DEPLOY.md)) (Security and hardening) para endurecimento de implantação (Docker, Kubernetes, proxy reverso).

**Produção atrás de proxy reverso (nginx, Traefik, Caddy):** A aplicação se comporta corretamente atrás de NAT, load balancer ou proxy reverso. Quando o TLS for terminado no proxy, defina **X-Forwarded-Proto: https** para que os cabeçalhos de segurança (ex.: HSTS) funcionem. Veja [SECURITY.md](../SECURITY.md) para os cabeçalhos HTTP de segurança.

### Alvos: bancos de dados

Cada alvo é um objeto em `targets` com pelo menos `name` e `type`. Para SQL use `type: database` e o `driver` adequado. O driver precisa bater com o extra opcional: MSSQL padrão é `mssql` ou `mssql+pymssql` com `data-boar[mssql]` (alias `data-boar[mssql-pymssql]`); use `mssql+pyodbc` com `data-boar[mssql-pyodbc]` quando ODBC for necessário. Cada `driver` com o seu extra e a dependência do sistema: [catálogo de extras](PACKAGING_EXTRAS.pt_BR.md). **Carga da varredura:** não há limite rígido de alvos por sessão; listas muito grandes (centenas de bancos ou APIs) aumentam tempo e memória. Prefira um escopo razoável por varredura.

```yaml
targets:

- name: "Produção_Postgres"

    type: database
    driver: postgresql+psycopg2
    host: 10.0.0.50
    port: 5432
    user: audit_user
    pass: secure_password
    database: customers_db
```

Credenciais: `user`, `pass` (ou `password`). Opcional: `url` com URL SQLAlchemy completa no lugar de host/porta/usuário/banco.

## Snowflake (optional, .[bigdata]) {#snowflake-optional-bigdata}

```yaml
targets:

- name: "Warehouse_LGPD"

    type: database
    driver: snowflake
    account: "xy12345.us-east-1"
    user: "AUDIT_USER"
    pass: "secret"
    database: "COMPLIANCE_DB"
    schema: "PUBLIC"
    warehouse: "AUDIT_WH"
    role: "ANALYST"   # opcional
```

Instale o extra opcional:

```bash
uv pip install -e ".[bigdata]"
```

O conector Snowflake segue o mesmo padrão dos outros motores SQL: descobre tabelas/colunas, amostra linhas (sem persistir valor cru), roda a detecção de sensibilidade e grava achados como metadados de banco (schema, tabela, coluna, tipo, sensibilidade, padrão, norm tag, confiança).

## Redis (opcional, .[nosql])

```yaml
targets:

- name: "Cache_LGPD"

    type: database
    driver: redis
    host: "127.0.0.1"
    port: 6379
    # pass: "secret"                 # AUTH opcional
    # user: "scanner"                # usuário ACL opcional (Redis 6+)
    allow_private_networks: true     # obrigatório em loopback / RFC1918 (mesma guarda SSRF dos outros alvos TCP)
```

Instale o extra opcional: `uv pip install -e ".[nosql]"`.

**O que é varrido:** `SCAN` coleta até **`file_scan.sample_limit`** chaves (padrão do engine **5** se a chave YAML for omitida). Os **nomes** nessa janela entram juntos como contexto **compartilhado** para detecção por nome. Se o nome da chave permanecer **LOW** (e não for o padrão de revisão sugerida), o conector amostra o **payload** pelo **`TYPE`** do Redis: **string** `GETRANGE` (primeiros 2000 bytes), **hash** `HSCAN`, **list** `LRANGE`, **set** `SSCAN`, **zset** `ZRANGE`, **stream** `XRANGE`. Outros tipos **não** viram `unreachable`; entram em **`scan_failures`** com razão **`redis_value_not_sampled`** e detalhe JSON (`keys_discovered`, `keys_name_classified`, `values_sampled`, `value_not_sampled_by_type`). Preview do valor: `str(raw)[:500]`. Com mais chaves do que o limite, `scan_failures` recebe **`limit_reached`**. O mesmo vale quando um valor foi lido só em parte (mais de 500 caracteres ou 100 itens) ou não foi lido (depois de 100 valores). O `--diff` mostra então os achados antigos desse alvo como `NOT READ`. Aumente `file_scan.sample_limit` para ler mais chaves; os limites de cada valor são fixos. Achados usam `table_name="keys"` e `column_name=<chave>`.

**Restrição:** **não há chave YAML** para `value_sample_limit`. O engine passa `sample_limit` de `file_scan` e deixa a amostragem de payload no padrão do construtor (**100**). Pin TCP/SSRF é o mesmo dos outros conectores de saída.

**MongoDB (`driver: mongodb`, mesmo extra):** cada campo é varrido só com os próprios valores, inclusive campos aninhados e itens de lista, e aparece pelo caminho com pontos (`address.city`). Uma chave que já é um dado, como um e-mail ou um número longo, aparece como `*` no caminho, e o texto dela é varrido. São lidos no máximo **1000** campos por coleção; acima disso, `scan_failures` recebe `limit_reached`. Uma coleção que não pode ser lida é registrada (`permission_denied` ou `error`), e a varredura segue para a próxima.

### Alvos: filesystem

```yaml

- name: "Documentos_LGPD"

    type: filesystem
    path: /home/user/Documents/LGPD
    recursive: true
```

Sem credenciais. Usa as chaves de `file_scan` (extensões, recursividade, `scan_sqlite_as_db`, `sample_limit`, `file_sample_max_chars`) do config.

**O que é registrado quando um arquivo não pode ser lido:** cada caso vira uma linha em `scan_failures`; assim, nunca parece um resultado limpo. Conteúdo ilegível ou corrompido registra `archive_read_error`; leitor ausente registra `missing_optional_dependency`; caminho que o processo não consegue ler registra `permission_denied`; arquivos cifrados registram `encrypted_no_password` ou `wrong_password`. Veja [TROUBLESHOOTING.pt_BR.md](TROUBLESHOOTING.pt_BR.md) (*Dicas rápidas por motivo de falha*).

### Alvos: APIs (REST) — Basic, Bearer, OAuth2, custom

Use `type: api` ou `type: rest`. Obrigatório: `name`, `base_url` (ou `url`). Opcional: `paths` ou `endpoints`, `discover_url`, `timeout`, `headers` e um bloco `auth`.

**Guarda SSRF:** `base_url`, `discover_url` e `auth.token_url` apontando para link-local (metadados de nuvem `169.254.0.0/16`), loopback ou hosts privados (RFC1918/ULA) são **rejeitados por padrão**. Para varrer infraestrutura interna, acrescente `allow_private_networks: true` no alvo. A mesma guarda vale para SharePoint (`site_url`), WebDAV (`base_url`) e Power BI (`auth.token_url`).

**Allow-list de host de credencial (#1977 / #2006):** Antes de anexar Basic, Bearer, segredo OAuth ou cabeçalhos customizados `Authorization` / `X-API-Key` / `api-key`, o conector confere cada host de endpoint de credencial (`base_url` / `url` e `auth.token_url`). A comparação é o **hostname exato** (minúsculas). Sem wildcard, sem porta, sem path.

- **Segredos do ambiente** (`auth.token_from_env`, `auth.client_secret_from_env`, `client_secret: "${VAR}"` **ou** `pass_from_env` / `password_from_env` / `user_from_env` no alvo) **exigem** lista explícita: `auth.allowed_hosts` (ou `allowed_hosts` no alvo). Inclua **os dois** hosts quando a API e o token OAuth diferem. O loader pode copiar o valor da env para `pass` / `user`; o conector ainda trata o alvo como carregado do ambiente enquanto essas chaves `*_from_env` existem (#2006).
- Em alvos **REST**, nomes em `token_from_env`, `client_secret_from_env`, `client_secret: "${VAR}"`, `pass_from_env`, `password_from_env` e `user_from_env` precisam começar com **`API_`**, **`REST_API_`** ou **`DATA_BOAR_`** (#1977). Outros nomes REST falham fechado (`ValueError` com `#1977`) e o segredo não é copiado. Alvos não-REST mantêm o nome que o operador já usa (#2164). Um nome reservado deste processo é recusado em todo tipo. A env `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` e o `allowed_hosts` do YAML só valem com `DATA_BOAR_CREDENTIAL_STRICT=1`. Exemplo: `pass_from_env: DATABOAR_PG_PASSWORD` com `allowed_hosts: ["db.example.com"]`.
- Tokens/senhas **inline** (sem chaves env) usam por padrão os hosts de `base_url` / `auth.token_url` no **mesmo** alvo. Lista explícita vence e pode rejeitar um `base_url` fora da lista.
- A falha é **`ValueError`** no `connect`. Em Scan failures o motivo costuma ser **`error`** com `#1977` em **Details** — não é 401 remoto. Veja [TROUBLESHOOTING_CREDENTIALS_AND_AUTH.pt_BR.md](TROUBLESHOOTING_CREDENTIALS_AND_AUTH.pt_BR.md).

```yaml

- name: "Internal API"

    type: api
    base_url: "http://10.0.0.5:8080"
    paths: ["/users"]
    allow_private_networks: true  # opt-in explícito para hosts privados/loopback
```

## Basic auth

```yaml

- name: "Legacy API"

    type: api
    base_url: "https://api.example.com"
    paths: ["/users", "/contacts"]
    auth:
      type: basic
      username: "audit_user"
      password: "your_password"
```

`user` + `pass_from_env` no alvo (sem bloco `auth`) também envia Basic. Senha vinda do ambiente **exige** `allowed_hosts` e prefixo `API_` / `REST_API_` / `DATA_BOAR_`:

```yaml

- name: "API with env password"

    type: api
    base_url: "https://api.example.com"
    paths: ["/users"]
    user: "audit_user"
    pass_from_env: "API_REST_PASS"
    allowed_hosts: ["api.example.com"]
```

## Bearer token (static or from environment)

```yaml

- name: "API with bearer"

    type: api
    base_url: "https://api.example.com"
    paths: ["/data"]
    auth:
      type: bearer
      token: "eyJhbGc..."   # ou token_from_env: "API_TOKEN" para ler do ambiente
      allowed_hosts: ["api.example.com"]  # obrigatório com token_from_env (#1977)
```

## OAuth2 client credentials (machine-to-machine)

```yaml

- name: "Internal Users API"

    type: api
    base_url: "https://api.example.com"
    paths: ["/users", "/profiles"]
    auth:
      type: oauth2_client
      token_url: "https://auth.example.com/oauth/token"
      client_id: "audit-client"
      client_secret: "${API_OAUTH_SECRET}"   # ou segredo literal
      scope: "read:users"
      allowed_hosts: ["api.example.com", "auth.example.com"]  # obrigatório com ${…} / *_from_env
```

Defina a variável (ex.: `API_OAUTH_SECRET`) no ambiente em que o processo sobe. `${VAR}` e `*_from_env` contam como segredo de ambiente: liste **todo** host que recebe o segredo (API + endpoint de token).

## Custom headers (e.g. API key or Negotiate)

```yaml

- name: "API with custom header"

    type: api
    base_url: "https://api.example.com"
    paths: ["/export"]
    auth:
      type: custom
      headers:
        Authorization: "Bearer ..."
        X-API-Key: "your-api-key"
```

Se você omitir `auth` mas definir `user`/`username` e `pass`/`password` no alvo, aplica-se **basic** auth.

### Alvos: Datadog Logs (somente leitura)

O conector `datadog` lê eventos de log da API Logs v2 do Datadog com até 5 requisições `GET` ao endpoint de listagem de eventos (paginado). Um `query` obrigatório e a janela `now-1h`/`now` (`time_from` / `time_to`) delimitam a leitura. O conector aceita apenas hosts oficiais da API do Datadog, em `https`, pelo mesmo guarda de fixação de host dos outros conectores de saída. Ele envia os cabeçalhos `DD-API-KEY` e `DD-APPLICATION-KEY` com valores que lê de variáveis de ambiente nomeadas no config (`auth.api_key_from_env`, `auth.app_key_from_env`; padrões `DATADOG_API_KEY`, `DATADOG_APP_KEY`); o loader recusa chaves inline. A chave de aplicação exige a permissão somente leitura `logs_read_data`, e o conector não usa escopo de escrita.

```yaml
targets:
  - name: datadog-logs
    type: datadog
    query: "service:synthetic-audit"
    auth:
      api_key_from_env: DATADOG_API_KEY
      app_key_from_env: DATADOG_APP_KEY
```

**O que o conector varre:** apenas `data[].attributes.message`, até 500 caracteres por evento, até `file_scan.sample_limit` mensagens (padrão 5, teto duro 100) e no máximo 5 páginas. Quando um teto interrompe a paginação, o motor registra `limit_reached` em `scan_failures`, e o relatório mostra cobertura parcial em vez de um silencioso "sem achados". Os achados entram em **Application findings** com `path=logs/events` e `file_name=message` e contêm só metadados: o conector não grava valores brutos de log em achados, falhas ou relatórios.

**O que o conector não lê:** índices de log, dashboards, monitors, APM/RUM/traces, métricas, anexos, `tags`, `host`, `service` e os demais atributos do evento; corpos de resposta de erro; eventos além do teto de amostra, fora da janela ou fora do `query`. O conector não escreve, cria, exclui nem reconfigura nada no Datadog.

**Não testado contra o serviço Datadog real:** a suíte de testes exercita apenas uma API simulada.

### Alvos: Power BI e Power Apps (Dataverse)

**Power BI** e **Dataverse (Power Apps)** usam OAuth2 client credentials do Azure AD. Não precisa de pacote extra (`httpx` já é dependência).

## Power BI (`type: powerbi`)

- Obrigatório: `name`, `tenant_id`, `client_id`, `client_secret` (ou sob `auth:`).
- Opcional: `workspace_ids` ou `group_ids` (lista de GUIDs de workspace) para limitar a varredura; omita para usar “My workspace” e todos os workspaces.
- O app Azure AD precisa da permissão Power BI `Dataset.Read.All` ou `Dataset.ReadWrite.All`. Com service principal, habilite “Allow service principals to use Power BI APIs” no portal de admin do Power BI.

```yaml

- name: "Power BI Compliance"

    type: powerbi
    tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
    client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
    client_secret: "${POWERBI_CLIENT_SECRET}"
    # workspace_ids: ["group-guid-1"]
```

## Dataverse / Power Apps (`type: dataverse` or `type: powerapps`)

- Obrigatório: `name`, `org_url` (ou `environment_url`, ex.: `https://myorg.crm.dynamics.com`), `tenant_id`, `client_id`, `client_secret` (ou sob `auth:`).
- O app Azure AD precisa de permissão de aplicativo no Dataverse (consentimento de admin). O *scope* deriva de `org_url`.

```yaml

- name: "Dataverse HR"

    type: dataverse
    org_url: "https://myorg.crm.dynamics.com"
    tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
    client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
    client_secret: "${DATAVERSE_CLIENT_SECRET}"
```

Achados de Power BI e Dataverse entram na planilha **Database findings**. A amostragem usa `file_scan.sample_limit` (padrão 5). Metadados de inventário desses conectores (versão de API e transporte) entram na planilha **Data source inventory**.

### Alvos: conteúdo compartilhado (SMB, WebDAV, SharePoint, NFS)

Instale os extras opcionais: `uv pip install -e ".[shares]"`.

## SMB/CIFS

```yaml

- name: "FileServer HR"

    type: smb
    host: "fileserver.company.local"
    share: "HR"
    path: "Documents"
    user: "audit_user"
    pass: "***"
    domain: "COMPANY"   # opcional
    port: 445
    recursive: true
    # Hosts RFC1918 / lab precisam deste opt-in; sem ele o SMB recusa o host
    # antes de register_session (sem NTLM para um peer inesperado — #1715).
    # allow_private_networks: true
```

## WebDAV

```yaml

- name: "WebDAV Storage"

    type: webdav
    base_url: "https://webdav.company.com/dav"
    user: "audit"
    pass: "***"
    path: "archive"
    recursive: true
    verify_ssl: true
```

## SharePoint

```yaml

- name: "SharePoint HR"

    type: sharepoint
    site_url: "https://sharepoint.company.com/sites/hr"
    path: "Shared Documents"
    user: "audit@company.com"
    pass: "***"
```

## NFS (path = local mount point; mount NFS before scanning)

```yaml

- name: "NFS Export"

    type: nfs
    host: "nfs.company.local"
    export_path: "/export/data"
    path: "/mnt/nfs_data"   # ponto de montagem local
```

## Armazenamento de objetos (Amazon S3 e APIs compatíveis)

Leitura somente (**listagem + GET**) em **um único bucket**, depois o mesmo pipeline de arquivos dos conectores de compartilhamento (extensões, arquivos compactados, SQLite opcional como banco). Tier **Enterprise**. Drivers embutidos: `s3` (AWS) e `s3_compatible` (exige `endpoint_url` para MinIO, Cloudflare R2, gateway S3 do SeaweedFS, etc.). Assinatura SigV4 no próprio produto (**sem** `boto3` / `botocore` / extra `[cloud]`).

```yaml

- name: "compat-lab-bucket"
  type: object_storage
  driver: s3_compatible
  bucket: scan-target
  region: us-east-1
  endpoint_url: https://s3.example.com
  prefix: corpus/
  addressing_style: path       # path | virtual; muitos endpoints compatíveis pedem path
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
    # session_token_from_env: DATA_BOAR_S3_SESSION_TOKEN   # STS / credencial temporária (opcional)
  allow_private_networks: true # laboratório / RFC1918 / loopback; desligue na AWS pública
  connect_timeout_seconds: 10
  read_timeout_seconds: 60
  max_objects: 10000
  max_download_bytes: 1073741824
  max_object_bytes: 104857600
  report_object_names: false
```

Para **só AWS**, use `driver: s3` (virtual-hosted; não defina `endpoint_url` nem `addressing_style` nesse driver).

O tipo `object_storage` usa **um driver por provedor**; os drivers entregues são `s3`, `s3_compatible` e `azure_blob`.

**Leitura dos objetos:** cada objeto passa pelo mesmo pipeline `file_scan` de um arquivo local, com os mesmos limites (`max_inner_size`, `max_members`, `max_total_uncompressed`, `max_expansion_ratio`) e as mesmas `file_passwords`. Um objeto baixado mas não lido por inteiro registra `extract_failed`, com o motivo nos detalhes, e não conta como varrido; os achados já feitos são mantidos. O mesmo vale para um arquivo compactado com uma parte que não pôde ser lida, ou cujo conteúdo não é de arquivo compactado.

### Exemplo — Amazon S3 (testado contra o serviço AWS real com dados sintéticos)

```yaml

- name: "aws-audit-prefix"
  type: object_storage
  driver: s3
  bucket: customer-audit-bucket
  region: sa-east-1
  prefix: lgpd-corpus/
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

**Testado contra o Amazon S3 real em 2026-11-25** (sessão `882f4d7642da_20261125_172825`, ver [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) apenas com dados sintéticos, usando um usuário IAM somente leitura cuja política permite `s3:ListBucket` restrito ao prefixo alvo e `s3:GetObject` em `<prefix>*`; com essa política o alvo **deve** definir `prefix:` (sem ela a AWS responde AccessDenied, o que vem da política, não do driver). Veja o exemplo de política de menor privilégio nesta seção (por volta da linha 1380). Valide na sua conta antes de produção.

### Exemplo — Armazenamento de Blobs do Azure (driver: azure_blob)

Um SAS de container com somente leitura e listagem (`sp=rl`, `sr=c`) é a credencial recomendada. O nome da conta **não é um segredo**: faz parte do hostname público (`<account>.blob.core.windows.net`), da mesma forma que o `bucket` do S3 é uma chave inline.

```yaml

- name: "azure-corpus-sintetico"
  type: object_storage
  driver: azure_blob
  account_name: <account>
  container_name: corpus
  prefix: lgpd-corpus/
  auth:
    sas_token_from_env: DATA_BOAR_AZURE_SAS_TOKEN
```

Menor privilégio: um SAS de container com apenas leitura (`r`) e listagem (`l`) basta para a varredura e é mais seguro que a chave da conta, pois não permite sobrescrever nem excluir dados quando assim restrito. O SAS deve usar somente HTTPS e ter data de expiração. Só o SAS foi testado contra o serviço real. `account_key_from_env` (Shared Key) não foi verificado contra a Azure ([#2369](https://github.com/DataBoar/data-boar/issues/2369)); Entra ID ainda não é suportado ([#2368](https://github.com/DataBoar/data-boar/issues/2368)).

**Testado contra o Azure Blob Storage real em 2026-11-25** (sessão `882f4d7642da_20261125_172825`, ver [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) apenas com dados sintéticos, usando SAS de container com `sp=rl`, `sr=c` e `spr=https` no container alvo. Defina `prefix:` quando o SAS ou o escopo de listagem exigir. Valide na sua conta antes de produção.

### Exemplo — MinIO / endpoint compatível genérico

Use `driver: s3_compatible` e `endpoint_url` (muitas vezes `addressing_style: path`). Mesmo padrão de credenciais do YAML acima.

**Testado em 2027-01-01** com dados sintéticos contra um **MinIO** local (edição comunitária, compilação de 2025-05-24) e **Garage** v2.1.0, por HTTP e HTTPS, com endereçamento `path` e `virtual`: [object_storage_minio_garage_2519_2027-01-01.pt_BR.md](ops/evidence/object_storage_minio_garage_2519_2027-01-01.pt_BR.md). O AIStor e outros appliances **não foram testados**.

```yaml
- name: "minio-internal"
  type: object_storage
  driver: s3_compatible
  bucket: audit-bucket
  region: us-east-1
  endpoint_url: http://minio.internal.example:9000
  allow_insecure_http: true        # só para http://; remova as duas linhas para https:// em endereço público
  allow_private_networks: true     # também exigido para https:// em endereço privado
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

Com o segredo errado, o MinIO registra `auth_failed`; o Garage responde `AccessDenied`, então o registro é `permission_denied`. No Garage, `region` precisa ser a da configuração dele (`garage` nos exemplos do projeto).

### Exemplo — Endpoint S3-compatível auto-hospedado (HTTPS, ex.: SeaweedFS com TLS)

O operador validou o conector S3 contra AWS S3, **SeaweedFS 4.54** e JuiceFS. O arquivo de evidência guardado neste repositório cobre o SeaweedFS por HTTPS com certificado autoassinado (2026-11-20): [object_storage_seaweedfs_2306_5_2026-11-20.pt_BR.md](ops/evidence/object_storage_seaweedfs_2306_5_2026-11-20.pt_BR.md). MinIO: veja o exemplo acima. Cloudflare R2 **não foi testado contra o serviço real**.

```yaml
- name: "seaweedfs-https"
  type: object_storage
  driver: s3_compatible
  bucket: databoar-sintetico
  region: us-east-1
  endpoint_url: https://127.0.0.1:19443
  addressing_style: path
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
  allow_private_networks: true      # obrigatório para endpoints RFC1918 / loopback
  connect_timeout_seconds: 10
  read_timeout_seconds: 60
  max_objects: 10000
  max_download_bytes: 1073741824
  max_object_bytes: 104857600
```

- **TLS:** O exemplo usa certificado auto-assinado com `SSL_CERT_FILE` apontando para a CA local (sem `verify_ssl: false` no config). O driver nunca desabilita a verificação TLS.
- **`allow_private_networks: true`** é obrigatório porque o endpoint resolve para endereço de loopback (`127.0.0.1`).
- **`addressing_style: path`** é o padrão e funciona com SeaweedFS; `virtual` também é aceito.

### Exemplo — Endpoint S3-compatível interno (HTTP sem TLS)

Somente no `s3_compatible`, defina **ambos** `allow_private_networks: true` e `allow_insecure_http: true` para usar um endpoint `http://` em texto simples contra um endereço privado (RFC1918/ULA). O resolvedor deve devolver um endereço privado; IPs públicos são recusados. Endereços link-local (`169.254.0.0/16`) e de metadados de nuvem são recusados mesmo com as duas flags. A varredura emite um aviso e o inventário registra `transport_security: none`.

```yaml
- name: "internal-s3-http"
  type: object_storage
  driver: s3_compatible
  bucket: audit-bucket
  region: us-east-1
  endpoint_url: http://s3.internal.example:9000
  allow_insecure_http: true
  allow_private_networks: true
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

**Continua recusado:**
- `http://` sem as duas flags
- Por HTTP, qualquer host que resolva para endereço não privado (inclusive público)
- Endereços link-local (`169.254.0.0/16`) e de metadados de nuvem, mesmo com as duas flags
- Redirecionamentos (nunca seguidos)
- `allow_insecure_http` em `driver: s3`

### Exemplo — Cloudflare R2 (não testado contra o serviço R2 real)

```yaml

- name: "r2-read-prefix"
  type: object_storage
  driver: s3_compatible
  bucket: audit-bucket
  region: auto
  endpoint_url: https://<ACCOUNT_ID>.r2.cloudflarestorage.com
  prefix: exports/
  addressing_style: path
  auth:
    access_key_id_from_env: DATA_BOAR_S3_ACCESS_KEY_ID
    secret_access_key_from_env: DATA_BOAR_S3_SECRET_ACCESS_KEY
```

Substitua `<ACCOUNT_ID>` pelo id da conta Cloudflare. **Não testado contra o Cloudflare R2 real** na evidência publicada.

- **Credenciais:** valores só no ambiente, via nomes `auth.*_from_env` (sem chaves inline, sem cadeia de credenciais da AWS, sem arquivo de perfil compartilhado, sem metadados de instância, sem acesso anônimo). Os nomes das variáveis seguem as regras de prefixo do projeto ([#1977](https://github.com/DataBoar/data-boar/issues/1977)). `session_token_from_env` opcional para chaves temporárias no estilo STS.
- **Transporte:** `https` por padrão; verificação de certificado TLS sempre ativa. Somente em **`s3_compatible`**, use **`allow_insecure_http: true`** (mesma chave e semântica de opt-in do dashboard `api.allow_insecure_http`) junto com **`allow_private_networks: true`** para `http://` em endpoint **privado** (o resolvedor precisa devolver endereço RFC1918/ULA; IP público é recusado). A varredura emite **aviso** e o inventário registra **`transport_security: none`**. `allow_private_networks: true` sozinho continua valendo para `endpoint_url` de laboratório em `s3_compatible` via HTTPS.
- **Limites (padrões são sugestões):** `max_objects`, `max_download_bytes` e `max_object_bytes` podem ser inteiro positivo ou `unlimited`. Ao atingir um teto, a listagem ou o download para, a varredura registra **cobertura parcial** (contagens e bytes não varridos) e a planilha **Target coverage** no Excel explica o motivo. Subir limites aumenta tráfego de listagem, disco temporário e tempo de execução. Ajuste pontual de limite por varredura **não** entra nesta entrega ([#2313](https://github.com/DataBoar/data-boar/issues/2313)). Definir `unlimited` não desativa o teto interno de páginas de listagem (o conector ainda para de listar no seu máximo interno de páginas e registra `limit_reached`).
- **`Content-Encoding`:** objetos gravados com `gzip` ou `deflate` são descompactados antes da varredura. O tamanho descompactado é limitado pelo menor entre `max_object_bytes`, `file_scan.max_total_uncompressed` (1 GB por padrão) e `file_scan.max_expansion_ratio` (200 vezes o tamanho gravado por padrão, nunca menos de 1 MB), também com `max_object_bytes: unlimited` e com `scan_compressed` desligado. Um objeto acima do limite registra `too_large`. Outra codificação (por exemplo `br`), ou conteúdo que não possa ser descompactado por inteiro, registra `extract_failed` para aquele objeto.
- **Chaves de objeto:** segmentos com `.` ou `..` são ignorados e reportados como `unsafe_key`. Versões de objeto e buckets anônimos **não** são suportados.
- **Cobertura parcial vs “sem achados”:** **Target coverage** pode mostrar `PARTIAL` com a planilha de achados vazia — isso **não** é atestado de higiene. Por padrão, **nomes de objetos não varridos** aparecem só como **contagens**; use `report_object_names: true` no alvo se precisar dos nomes na cobertura (achados sempre carregam o caminho do objeto quando há hit).
- **LGPD / GDPR:** varrer um bucket do cliente processa **dados pessoais dele**. Base legal, finalidade, retenção e DPA continuam com o **cliente**; o Data Boar faz leitura e classificação técnicas.
- **Postura de evidência:** os relatórios descrevem o que foi lido sob a sua config — **evidência para triagem, não conclusão jurídica** e sem proteção contra multa regulatória.
- **Evidência:** o CI usa um S3 simulado. Prova do operador contra **SeaweedFS 4.54** (Podman, TLS) em **2026-11-20** com corpus sintético em [object_storage_seaweedfs_2306_5_2026-11-20.pt_BR.md](ops/evidence/object_storage_seaweedfs_2306_5_2026-11-20.pt_BR.md). Amazon S3: prova do operador contra o serviço real em **2026-11-25** (sessão `882f4d7642da_20261125_172825`, ver [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) com usuário IAM somente leitura. MinIO e Garage: prova local em **2027-01-01** em [object_storage_minio_garage_2519_2027-01-01.pt_BR.md](ops/evidence/object_storage_minio_garage_2519_2027-01-01.pt_BR.md). Cloudflare R2: **não testado contra o serviço real**. Um gateway S3 do JuiceFS ce-v1.4.2 (Podman, HTTP sem TLS em loopback) também foi lido em **2026-12-12** com um CSV sintético, e as duas recusas sem as flags de liberação foram confirmadas ([#2519](https://github.com/DataBoar/data-boar/issues/2519)).

### IAM — menor privilégio (AWS)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListOnlyThePrefix",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::<bucket>",
      "Condition": { "StringLike": { "s3:prefix": ["<prefix>*"] } }
    },
    {
      "Sid": "ReadOnlyThePrefix",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::<bucket>/<prefix>*"
    }
  ]
}
```

Notas:

- Sem `prefix` no alvo, omita o bloco `Condition` e use `arn:aws:s3:::<bucket>/*` em `GetObject`.
- Objetos SSE-KMS exigem **`kms:Decrypt`** na CMK do bucket.
- Nunca conceda **`s3:*`** genérico nem ações de escrita/exclusão para auditoria somente leitura.
- **Cloudflare R2:** prefira token de API com escopo **Object Read** no bucket. **Não testado contra o serviço real.**
- **MinIO:** associe uma política JSON equivalente ao usuário. Testado em 2027-01-01 com um usuário que só pode listar e ler um prefixo.

Semântica das ações IAM: [Actions, resources, and condition keys for Amazon S3](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazons3.html) (documentação AWS; confira no console IAM da sua organização antes do deploy).

Os achados usam a planilha **Filesystem findings**; motivos de varredura parcial aparecem em **Target coverage**. Arquitetura: [TECH_GUIDE.pt_BR.md — Armazenamento de objetos](TECH_GUIDE.pt_BR.md).

Todos os tipos de *share* usam as mesmas chaves de `file_scan` (extensões, recursividade, `scan_sqlite_as_db`, `sample_limit`, `file_sample_max_chars`, `file_passwords`). Os achados entram na planilha **Filesystem findings**.

### Microsoft Graph (`type: sharepoint_online`)

Leitor somente leitura do Microsoft 365 via Graph. Tier **Enterprise**. Instalação base (`httpx`), sem o extra `shares`. **Dois modos:** `auth.mode: delegated` com `drive: me` (entrada humana por device code) e `auth.mode: app_only` com `drive: users` (certificado, sem pessoa — **implementado, não validado em tenant de trabalho**, [#2262](https://github.com/DataBoar/data-boar/issues/2262)). O CI usa Graph **simulado** nos dois modos. Prova delegada em OneDrive **pessoal**: [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2262)). Bibliotecas SharePoint Online e tenants de cliente seguem **sem validação**.

#### Modo delegado (`drive: me`)

```yaml

- name: "onedrive-sintetico"

    type: sharepoint_online
    auth:
      mode: delegated
      tenant: consumers                     # GUID ou apelido do tenant: <TENANT_ID>, consumers, organizations, common
      client_id: <APP_CLIENT_ID>            # ID do aplicativo (cliente), um GUID; não é segredo
      login_host: login.microsoftonline.com # host de autoridade do Microsoft Entra da sua nuvem
      scopes: "https://graph.microsoft.com/Files.Read offline_access"
      # token_cache_path: /var/lib/data-boar/m365/token.json  # OPCIONAL; ausente = só memória
    graph:
      base_url: https://graph.microsoft.com/v1.0  # endpoint e versão da API do Graph da sua nuvem
    download_host_suffixes:                 # hosts de download pré-autenticados
      - .microsoftpersonalcontent.com       # OneDrive pessoal, observado em 17/11/2026
    drive: me                               # único valor aceito agora
    root_folder: /DataBoar-Sintetico        # ou root_folder_id (exatamente um); nunca a raiz do drive
    include_names: []                       # nomes exatos de arquivo; [] = sem filtro de nome (explícito)
    max_depth: 32                           # 1..256; 1 = só os arquivos diretos de root_folder
    max_file_bytes: 104857600               # 1 byte..2 GiB
    page_size: 200                          # 1..1000, filhos por página do Graph
    max_pages_per_folder: 10000             # 1..1000000
    http_timeout_seconds: 30                # 1..600
    throttle_max_wait_seconds: 120          # 1..600, teto para Retry-After e backoff
```

**Todas as chaves acima são obrigatórias, exceto `auth.token_cache_path`; não há default em lugar nenhum** (nem no código, nem no carregador de configuração). Chave ausente para o alvo antes de qualquer chamada de rede com `config_error` "required key `<chave>` is missing (sharepoint_online has no defaults)"; valor inválido falha do mesmo jeito e cita a chave (por exemplo "graph.base_url must be an https URL with a path and no port, userinfo, query or fragment"). A única exceção é o par `root_folder` / `root_folder_id`: exatamente um deles. Os valores mostrados são os da nuvem global da Microsoft ([implantações nacionais do Graph](https://learn.microsoft.com/en-us/graph/deployments)); para outra nuvem, ver [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md#microsoft-365-via-graph). O `--validate-config` também informa as chaves ausentes.

- **Entrada:** device code OAuth, cliente público, **sem client secret**. O leitor escreve o endereço de verificação e o código na saída de erro padrão.
- **Filtro de nome e profundidade:** `include_names` lista nomes exatos de arquivo, com diferença entre maiúsculas e minúsculas; qualquer outro arquivo não é baixado, não gera achado e não aparece no `list_scope()`, e um nome parecido (`A.txt`, `a.txt.bak`, `xa.txt`) não casa. `[]` significa sem filtro de nome e precisa ser escrito explicitamente. `max_depth: 1` lê só os arquivos diretos de `root_folder` e nunca entra em subpasta. Itens deixados de fora por `max_depth` são registrados como `limit_reached`, com a contagem.
- **Hosts de download:** em 17/11/2026, uma sonda num OneDrive pessoal viu o `/content` responder `302` com `Location` em `my.microsoftpersonalcontent.com`; os arquivos baixaram dele sem `Authorization` e o SHA-256 bateu com as cópias locais. `.files.1drv.com` e `.sharepoint.com` **não foram observados** e continuam hipóteses; acrescente-os só depois de vê-los no seu ambiente.
- **Cache opcional do token:** `auth.token_cache_path` é a única chave opcional. Ausente, nada é gravado em lugar nenhum e o refresh token fica só na memória (um device code por execução). Presente, o refresh token fica nesse arquivo e a execução seguinte renova **sem** device code nem novo MFA, inclusive numa execução sem terminal. Recusada no Windows (sem permissões POSIX). Regras e risco: [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md#cache-opcional-do-refresh-token).
- **Quem aprova os hosts:** os hosts de login e de Graph vêm do YAML, mas o YAML não os aprova. Quem aprova é o operador, fora do YAML, pelo gate de host de credencial que já existe: com `DATA_BOAR_CREDENTIAL_STRICT=1`, os dois hosts precisam estar em `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (na nuvem global, `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS=login.microsoftonline.com,graph.microsoft.com`), na carga e de novo quando a varredura começa; um `allowed_hosts` no YAML só consegue estreitar essa lista. **Sem o modo estrito, o gate não roda** (a mesma semântica da #2103 de todos os outros conectores): o leitor confere então só o formato do host, por isso produção deve usar o modo estrito.
- **Escopos só de leitura:** `auth.scopes` aceita só permissões de leitura, `<Recurso>.Read`, `.Read.All` ou `.Read.Selected` (simples ou no host do `graph.base_url`), mais `offline_access`. Qualquer coisa com `Write`, `Manage` ou `FullControl`, ou fora desse formato, falha com `config_error` citando `auth.scopes`.
- **Precisa de uma pessoa num terminal** no modo delegado. Só a varredura única da CLI (`python main.py --config ...`, ou `docker run -it`) pode fazer a entrada. O dashboard web, a API e os agendadores nunca fazem: alvo delegado disparado por eles falha com `auth_required`. Varredura sem pessoa usa o [modo app-only](#modo-app-only-drive-users) abaixo.
- **Escopo:** `Files.Read` dá ao token leitura do **drive inteiro**. Quem restringe a varredura é o leitor, não o token: ele resolve o `root_folder` uma vez e só anda pelos ids dos itens abaixo dele. Atalhos para outros drives, pacotes, itens marcados como malware ou apagados e itens de outro drive são ignorados e informados numa única falha `skipped`, só com contagens.
- **Tokens** ficam na memória durante a varredura e nunca vão para disco, log, relatório ou achado.
- **Sem segredo:** o modo delegado não tem nenhum. O client ID não é segredo e fica no YAML; guarde a configuração do cliente (com o tenant e o client ID) fora de qualquer repositório, e use placeholders como `<APP_CLIENT_ID>` e `<TENANT_ID>` em documentos e chamados.
- **Achados** vão para a planilha **Filesystem findings** com caminhos como `onedrive:/DataBoar-Sintetico/sub/a.txt` (sem id de item, nome de conta nem URL).
- Passos do operador (registro do aplicativo, consentimento, revogação, evidência): [M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md](ops/M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md). Piloto do administrador do cliente: [M365_GRAPH_CUSTOMER_PILOT.pt_BR.md](ops/M365_GRAPH_CUSTOMER_PILOT.pt_BR.md). Registro no Entra, consentimento e o limite do publicador não verificado: [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md#microsoft-365-via-graph). Governança (responsabilidade do cliente, avaliação de impacto, modelos opcionais de aviso): [M365_GRAPH_GOVERNANCE.pt_BR.md](ops/M365_GRAPH_GOVERNANCE.pt_BR.md).

#### Modo app-only (`drive: users`) {#modo-app-only-drive-users}

Varredura sem pessoa em contas OneDrive num **tenant do cliente**, com **certificado** (sem client secret, sem refresh token, sem `auth.token_cache_path`). **Não validado** em tenant de trabalho real — só testes simulados ([#2262](https://github.com/DataBoar/data-boar/issues/2262), desenho T8.4).

```yaml
targets:
  - name: m365-onedrive-rh
    type: sharepoint_online
    auth:
      mode: app_only
      tenant: <TENANT_ID>
      client_id: <APP_CLIENT_ID>
      login_host: login.microsoftonline.com
      scopes: https://graph.microsoft.com/.default
      credential:
        type: certificate
        certificate_path: /etc/databoar/m365/app-cert.pem
        private_key_path: /etc/databoar/m365/app-key.pem
        private_key_passphrase_from_env: null
        certificate_sha256: <64_HEX_SHA256_OF_CERT_DER>
        assertion_lifetime_seconds: 300
    graph:
      base_url: https://graph.microsoft.com/v1.0
    download_host_suffixes: [".sharepoint.com"]
    drive: users
    users:
      source: group
      group_id: <GROUP_OBJECT_GUID>
      include_disabled: false
      max_users: 500
      root_folder: /
      exclude_folders: []
    include_names: []
    max_depth: 32
    max_file_bytes: 104857600
    page_size: 200
    max_pages_per_folder: 10000
    http_timeout_seconds: 30
    throttle_max_wait_seconds: 120
```

**Toda chave é obrigatória; não há default.** `root_folder` / `root_folder_id` de topo e `auth.token_cache_path` são **rejeitados** no app-only (use `users.root_folder`). Com `users.source: list`, use `users.user_ids` no lugar de `users.group_id`. A chave privada deve estar em arquivo `0600` fora de qualquer árvore Git. Runbook: [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](ops/M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md). Governança: [M365_GRAPH_GOVERNANCE.pt_BR.md](ops/M365_GRAPH_GOVERNANCE.pt_BR.md).

### E-mail via Microsoft Graph (`type: exchange_online`)

Varredura somente leitura do corpo e dos anexos de mensagens do Exchange Online, pelo Microsoft Graph. Tier **Enterprise** (`connector_exchange_online`). A entrada é **app-only com certificado**: não há EWS, senha, client secret nem device code. Testado só com um Graph simulado, **não validado** em tenant real.

```yaml
targets:
  - name: exchange-mail
    type: exchange_online
    auth:
      mode: app_only
      tenant: 00000000-0000-0000-0000-000000000000      # daqui em diante, use os seus valores
      client_id: 00000000-0000-0000-0000-000000000000
      login_host: login.microsoftonline.com
      scopes: https://graph.microsoft.com/.default
      credential:
        type: certificate
        certificate_path: /etc/databoar/m365/app-cert.pem
        private_key_path: /etc/databoar/m365/app-key.pem
        private_key_passphrase_from_env: null
        certificate_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
        assertion_lifetime_seconds: 300
    graph:
      base_url: https://graph.microsoft.com/v1.0
    download_host_suffixes: [".sharepoint.com"]
    mailboxes:
      source: group                                     # group | list
      group_id: 00000000-0000-0000-0000-000000000000
      include_disabled: false
      max_mailboxes: 100
    messages:
      page_size: 100
      max_pages_per_mailbox: 1000
      max_attachment_bytes: 26214400
    include_names: []
    max_file_bytes: 26214400
    http_timeout_seconds: 30
    throttle_max_wait_seconds: 60
```

**Toda chave é obrigatória; não há default.** `python main.py --config config.yaml --validate-config` confere se as chaves existem e, no modo estrito, se os hosts de login e do Graph estão aprovados. Valores, certificado e permissões só são conferidos quando a varredura roda.

| Chave | Regra |
| --- | --- |
| `auth.mode` | Só `app_only`. `auth.token_cache_path` e `headers` são rejeitados. |
| `auth.scopes` | Exatamente `https://<host do Graph>/.default`. |
| `auth.credential.*` | Caminhos absolutos, o SHA-256 do certificado em DER (64 dígitos hexadecimais) e validade da asserção de 60 a 600 segundos. `private_key_passphrase_from_env` é o nome de uma variável ou `null`. |
| `download_host_suffixes` | Pelo menos um sufixo. O e-mail é lido só do host do Graph, então o valor não amplia esta varredura. |
| `mailboxes.source` | `group` com `group_id`, ou `list` com `mailbox_ids`. Só GUIDs de objeto, nunca endereços de e-mail. |
| `mailboxes.max_mailboxes` | 1 a 100000. Um grupo com mais usuários que isso encerra o alvo com `config_error`. |
| `messages.page_size` | 1 a 1000 mensagens por página. |
| `messages.max_pages_per_mailbox` | 1 a 1000000. Também limita as listagens de anexos e de membros do grupo. |
| `messages.max_attachment_bytes`, `max_file_bytes` | Até 2 GiB cada. O menor dos dois vale para cada anexo. |
| `include_names` | Nomes exatos de arquivos anexos; `[]` significa sem filtro. |
| `http_timeout_seconds`, `throttle_max_wait_seconds` | 1 a 600 cada. |

**Permissões de aplicativo, com consentimento do administrador:**

- `Mail.Read`, para o corpo e os anexos. `Mail.ReadBasic.All` não dá acesso ao corpo.
- `GroupMember.ReadBasic.All`, só com `mailboxes.source: group`.
- `User.Read.All`, só com `mailboxes.include_disabled: false`.

`Mail.Read` permite que o aplicativo leia todas as caixas de correio do tenant; o bloco `mailboxes` limita o leitor, não o token. Para limitar o próprio aplicativo, o administrador do Exchange pode usar o [RBAC para Aplicativos](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac), que o Data Boar não testou. Detalhes das permissões: [referência de permissões do Microsoft Graph](https://learn.microsoft.com/en-us/graph/permissions-reference). Passos do certificado: [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](ops/M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md).

**O que é lido:** o corpo de cada mensagem da caixa, sem filtro de pasta ou data, e os anexos com extensão em `file_scan.extensions` ou sem extensão. Os achados vão para **Filesystem findings**, com caminho `mailbox:<id>/message:<id>` e nome de arquivo `body` ou o nome do anexo.

**O que não é lido nem registrado:** assunto, remetente e destinatários; anexos com outra extensão ou fora de `include_names`; membros do grupo que não são usuários, inclusive grupos aninhados; contas confirmadas como desabilitadas.

**O que é registrado em `scan_failures`:**

| Razão | Quando |
| --- | --- |
| `limit_reached` | Uma listagem atingiu `messages.max_pages_per_mailbox` antes do fim. |
| `skipped` | Um anexo passa do limite de tamanho, ou foi listado sem nome, id ou tamanho. |
| `permission_denied` | O Graph recusou uma caixa, uma listagem ou um anexo. Também a contagem de caixas puladas porque não foi possível confirmar que a conta está habilitada. |
| `throttled`, `unreachable` | O Graph continuou limitando ou falhando, ou a rede falhou. |
| `scope_violation` | O Graph devolveu uma listagem ou um link de próxima página inesperado. |
| `auth_failed` | O token foi recusado. |
| `config_error` | Uma chave do alvo é inválida, ou o certificado ou a chave privada não pôde ser usado, por exemplo SHA-256 errado ou chave dentro de uma árvore Git. Num host com etckeeper, `/etc` é uma árvore Git. |

A falha de uma caixa, mensagem ou anexo não interrompe as demais. O alvo termina antes do fim com `auth_failed` ou `config_error`, após três requisições seguidas sem resposta utilizável ou quando a listagem do grupo falha.

---

### Opções globais (trecho)

```yaml
file_scan:
  extensions: [.txt, .csv, .pdf, .docx, .xlsx]
  recursive: true
  scan_sqlite_as_db: true
  sample_limit: 5   # tetos no estilo linhas (ex.: SQLite como banco por coluna, TOPN de Power BI / Dataverse)
  file_sample_max_chars: 12000   # caracteres UTF-8 lidos por arquivo de texto (.txt, .md, …) em filesystem/compartilhamentos
  # Opcional: varrer dentro de arquivos compactados (desligado por padrão)
  # Com true, os candidatos (zip, tar, gz, bz2, xz, 7z etc.) são abertos, e os membros internos com
  # extensão suportada são varridos como arquivos comuns. O caminho interno aparece nos achados como
  # "backup.zip|inner/path/file.csv". Pode aumentar bastante o tempo de execução, o I/O em disco e o
  # espaço temporário; ligue só quando precisar.
  scan_compressed: false
  # Opcional: tamanho descomprimido máximo por membro (bytes). Faixa de 1 MB a 500 MB; padrão 10 MB se omitido.
  # Membros maiores são pulados (e registrados como archive_budget_exceeded, também quando a extensão do
  # membro está fora de file_scan.extensions). Alias: scan_compressed_max_inner_size.
  # max_inner_size: 50_000_000   # ex.: 50 MB
  # Orçamentos agregados (#1233): ao exceder, para de abrir novos membros (fail-closed → scan_failures com
  # razão archive_budget_exceeded). Conferidos pelos tamanhos declarados antes de materializar os bytes.
  # max_members: 1000                  # padrão 1000; limitado a 1–100000
  # max_total_uncompressed: 1000000000 # padrão 1 GiB; soma dos tamanhos declarados
  # max_expansion_ratio: 200           # padrão 200; total descomprimido / tamanho do arquivo compactado
  # Opcional: restringe os tipos de arquivo compactado a abrir; se omitido, vale a lista padrão.
  # compressed_extensions: [".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z"]
  # Para .7z, instale o extra opcional: pip install -e ".[compressed]" (ou uv sync --extra compressed).
  # Opcional: senhas de arquivos protegidos (PDF e Office Open XML, ex.: .docx/.pptx/.xlsx/.xlsm)
  # Chaves: extensão com ponto inicial (ex.: ".pdf", ".pptx", ".xlsx") ou "default"; valores: a senha.
  # Sem senha correspondente, o arquivo cifrado é pulado (nenhum conteúdo é extraído).
  # file_passwords:
  #   ".pdf": "my-pdf-secret"
  #   ".pptx": "presentation-pass"
  #   ".xlsx": "workbook-pass"
  #   default: "fallback-for-any-encrypted"

```

**O que cada chave faz:**

- `targets` – alvos a escanear (bancos, diretórios, APIs, compartilhamentos). Não há limite rígido de alvos por varredura; listas muito grandes (ex.: centenas de bancos ou APIs) podem aumentar tempo e uso de memória—considere um escopo razoável por varredura.
- `file_scan` – extensões, recursividade, `scan_sqlite_as_db`, `sample_limit` (estilo linhas/TOPN), `file_sample_max_chars` (orçamento de caracteres para `.txt`/`.md` em FS/shares), opcionalmente `scan_compressed` (varrer dentro de arquivos compactados, ex.: zip, tar, 7z — desligado por padrão), limites de tamanho (`max_inner_size`, faixa válida 1 MB–500 MB; padrão 10 MB), falha de `max_inner_size` também registrada em `scan_failures` (`archive_budget_exceeded`) para membro fora de `extensions`, orçamentos agregados anti zip-bomb (`max_members` padrão 1000, `max_total_uncompressed` padrão 1 GiB, `max_expansion_ratio` padrão 200; excedente → `scan_failures` com razão `archive_budget_exceeded`) e `compressed_extensions`, e `file_passwords` (senhas para PDF, Office Open XML — `.docx`, `.pptx`, `.xlsx`, `.xlsm` —, **Excel 97-2003 binário** — `.xls` via `msoffcrypto` `Xls97File` — e **ODF 1.4 `encrypted-package`** — `.odt`, `.ods`, `.odp` com AES-256-GCM + Argon2id). Para suporte a .7z instale o extra opcional: `pip install -e ".[compressed]"`. **Arquivos OpenDocument protegidos por senha no formato ODF 1.4 `encrypted-package` (LibreOffice 24.8+) são decifrados em memória** quando a senha correta é fornecida em `file_passwords`. Variantes antigas de cifragem ODF (ODF 1.2 por entrada AES-256-CBC / Blowfish CFB) permanecem **não suportadas** e registram `decrypt_error` em `scan_failures`. Um ODF cifrado nunca resulta em limpo: senha faltando ou errada, algoritmo não suportado, parâmetros KDF fora dos limites, entrada excessiva ou arquivo corrompido geram falha de scan. Bytes decifrados nunca tocam disco. Para varrer ODFs antigos cifrados, remova a senha antes do scan. Os estados de falha estão em *Arquivos protegidos por senha*, abaixo. **Amostragem em banco (SQL via SQLAlchemy + conector Snowflake):** a leitura por coluna usa `WHERE <coluna> IS NOT NULL` antes do teto de linhas, para colunas esparsas ainda gerarem amostra útil quando existir valor não nulo. Valores distintos são unidos com **U+241F** (símbolo de separador de unidade), não espaços, para regex de PAN só-de-forma não casar anos INTEGER ou IDs sequenciais (#1332 — `connectors/sample_value_dedup.py`). A variável de ambiente opcional **`DATA_BOAR_SQL_SAMPLE_LIMIT`** (inteiro entre **1** e **10000**) **substitui** `file_scan.sample_limit` nesses conectores quando definida — útil em produção sem editar o YAML. Opcional: bloco raiz **`sql_sampling.overrides`** com tetos por **`targets[].name`**, por tabela (`schema.tabela` ou só o nome da tabela) e padrões globais com **`fnmatch`** no nome da tabela (ex.: `*_audit`), nessa ordem, antes de cair no `file_scan.sample_limit`. É possível fatiar overrides em **arquivos** YAML à parte e referenciá-los com **`sql_sampling_file`** (um caminho) e/ou **`sql_sampling_files`** (lista; mesclagem em ordem; o YAML principal por cima ganha em chaves iguais; caminhos relativos ou absolutos têm de resolver **dentro** da pasta do config principal — `..` e absoluto fora dessa pasta são rejeitados). Só **`load_config`** / **`normalize_config(..., config_path=...)`** expandem esses arquivos. Há um exemplo YAML abaixo. Código: `core/sampling.py` / `core/sampling_policy.py` e `connectors/sql_sampling.py` — `SamplingManager` escolhe um **rótulo de estratégia** por dialeto (e metadados opcionais de tabela); `SQLConnector` / Snowflake / SQLite embutido no filesystem registra esse rótulo **uma vez por tabela** em INFO. Ponto legado: `SqlColumnSampleQueryBuilder.build` gera o mesmo SQL.
- **Resiliência na amostragem SQL (alvos `type: database`):** o SQL gerado começa com o comentário de linha **`-- Data Boar Compliance Scan`** para rastreio em visões do motor. No alvo você pode definir **`sample_statement_timeout_ms`** ou **`sample_statement_timeout_seconds`** (**`0`** desliga); se omitido, o conector usa **5000 ms** por padrão. Esse orçamento aciona o hint **`/*+ MAX_EXECUTION_TIME(N) */`** no MySQL e **`SET LOCAL statement_timeout`** no PostgreSQL (transação curta por amostra). **No SQL Server não existe hint equivalente** (T-SQL não aceita `OPTION (MAX_EXECUTION_TIME = …)`); o orçamento fica registrado apenas no log de auditoria — para limitar leituras MSSQL use o **`connect_timeout`** do driver e o resource governor lado DBA. A variável de ambiente **`DATA_BOAR_SAMPLE_STATEMENT_TIMEOUT_MS`** sobrescreve o valor. Opcional: **`inter_query_delay_ms`** (pausa entre colunas). Estimativa de tamanho de tabela para modo “tabela grande” vem só de **estatísticas de dicionário** (`connectors/sql_table_row_estimate.py`), sem **`COUNT(*)`** na tabela de negócio.
- **Aviso (scan_compressed):** Habilitar `scan_compressed: true` pode **aumentar bastante** o tempo de execução, I/O em disco e uso de espaço temporário. Use só quando precisar inspecionar o interior de arquivos compactados; na primeira vez, prefira um escopo menor (ex.: um diretório ou poucos caminhos). O parâmetro **`max_depth`** (padrão **3**, intervalo **0–10**) controla a profundidade máxima de recursão para arquivos aninhados (arquivos dentro de arquivos); `max_depth: 0` desliga a varredura de arquivos aninhados completamente; `max_depth: 1` varre os membros do arquivo superior e permite um nível de aninhamento dentro deles, `max_depth: 2` permite dois níveis, etc. Orçamentos agregados anti zip-bomb (`max_members` padrão 1000, `max_total_uncompressed` padrão 1 GiB de tamanhos declarados, `max_expansion_ratio` padrão 200 = total descomprimido acumulado ÷ **tamanho comprimido do arquivo raiz**) aplicam-se sempre ao varrer arquivos; ver [USAGE.md](USAGE.md). Arquivos aninhados dentro de **zip**, **tar** e **7z** são varridos recursivamente até `max_depth`, com as mesmas regras nos três formatos. A detecção de arquivo aninhado roda **antes** do filtro de conteúdo `extensions` e não consulta `extensions` nem `compressed_extensions`: um arquivo aninhado é aberto mesmo quando sua extensão não está em nenhuma das duas listas. Arquivos aninhados são detectados por **magic bytes** (`zip`, `7z`, `gz`, `bz2`, `xz`); um membro `gz`/`bz2`/`xz` cujo nome termina num sufixo da família tar (`.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz`) é aberto como tar comprimido, e um membro com nome `*.tar` é aberto como tar (tar não tem magic bytes). Membros com leitor de documento dedicado (`.docx`, `.xlsx`, `.pptx`, `.odt`, `.pdf`, …) só são entregues, com os dados, ao leitor de documento quando a extensão está em `extensions`, em qualquer profundidade, inclusive no limite. Um membro de **zip** que falha ao descomprimir registra **`archive_read_error`** em `scan_failures`, e a varredura segue para o próximo membro. Os membros de zip são descomprimidos em blocos pequenos, contando os bytes reais, porque o tamanho declarado nos cabeçalhos do zip não é confiável: um membro cujo fluxo tem mais bytes que o declarado ou que `max_inner_size`, cifrado ou não, registra **`archive_budget_exceeded`** com o nome do membro, e a varredura segue para o próximo; um fluxo menor que o declarado ou com CRC errado registra `archive_read_error` (`wrong_password` num membro cifrado lido com senha). Um membro `.gz`, `.bz2` ou `.xz` dentro de **zip**, **tar** ou **7z** (por exemplo `data.csv.gz`) é descomprimido como um arquivo só, com o nome sem o sufixo de compressão, e aparece como `outer.zip|data.csv.gz|data.csv`; ele só é lido se a extensão desse nome interno estiver em `extensions`, até `max_inner_size` (um fluxo maior registra `archive_budget_exceeded`), e os orçamentos agregados o contam como qualquer outro membro. O nome interno só define o escopo quando o nome do membro termina de fato em `.gz`, `.bz2` ou `.xz`; um membro reconhecido como comprimido pelos bytes mágicos com outro nome (por exemplo `report.csv`) tem o escopo e o nome no relatório dados por esse nome. Um membro comprimido cujo nome fica fora de `extensions`, inclusive outro arquivo compactado como `x.zip.gz`, não é lido e registra `archive_read_error` com o nome do membro. Um membro ZIP-LZMA com o cabeçalho de propriedades malformado registra `archive_read_error`, e a varredura segue para o próximo membro. Um tar comprimido (`.tar.gz`, `.tgz`, `.tar.bz2`, `.tbz2`, `.tar.xz`, `.txz`), no topo ou aninhado, é descomprimido até o fim antes da leitura dos membros; um fluxo truncado ou corrompido registra **`archive_read_error`**, um fluxo que infla além do que resta de `max_total_uncompressed` ou de tamanho raiz × `max_expansion_ratio` registra **`archive_budget_exceeded`**, e nos dois casos nenhum membro dele é lido. Membros que são arquivos aninhados no limite de profundidade não são reabertos — registra-se `scan_failures` com razão `archive_budget_exceeded` (`max_depth exceeded`) e o membro é devolvido como arquivo opaco. Se a **extensão** sugere um arquivo suportado mas os **magic bytes** discordam, o arquivo **não** é expandido. Em alvos **filesystem** a execução grava `archive_type_mismatch` em `scan_failures`; SMB/WebDAV/SharePoint não expandem e hoje não emitem essa falha. `--content-type-check` **não** altera isso.
- **`use_content_type` (opt-in):** Quando `true`, o scanner usa um helper de **magic bytes** para que **disfarce simples** (extensão no nome diferente do formato real) não vença só pela extensão: o **nome** pode sugerir um tipo (ex.: `.txt` ou extensão que não é de texto, como `.mp3`) e os **primeiros bytes** revelam outro (ex.: `%PDF-...`). Quem só segue a extensão se engana; com o flag, filesystem e compartilhamentos aplicam o **recorte PDF** (tratar como PDF quando o cabeçalho é PDF) e o **remapeamento de mídia rica** onde existir — ver [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md). Aumenta I/O e CPU por **arquivo**; o padrão é só por extensão. **CLI:** `--content-type-check` força isso numa execução one-shot. **API/dashboard:** `content_type_check: true` no corpo de **`POST /scan`** ou a caixa no dashboard aplica só àquela varredura; o `config.yaml` gravado não é alterado. **Arquivos compactados:** esta flag **não** escolhe o formato do arquivo pelo magic. Com `scan_compressed` ligado, um arquivo cuja **extensão** parece arquivo suportado mas o **magic** discorda (ex.: bytes gzip com nome `.tar.bz2`) **não** é expandido. Alvos **filesystem** gravam `scan_failures` com razão `archive_type_mismatch`; SMB/WebDAV/SharePoint não expandem e hoje não emitem essa falha.
- **Rich media (opt-in, Pro com licensing enforced):** `file_scan.scan_rich_media_metadata: true` lê amostras limitadas de metadados: EXIF de imagens (Pillow), tags de áudio (**mutagen** — `uv pip install -e ".[richmedia]"`) e tags de vídeo com **ffprobe** (binário no `PATH`). `file_scan.scan_image_ocr: true` aciona **Tesseract** numa miniatura limitada (`pytesseract` + pacote do sistema `tesseract-ocr`). Ambas as flags exigem **`rich_media_metadata`** / **`ocr_images`** no `FEATURE_TIER_MAP` (**Pro ou superior**). Lab `licensing.mode: open` continua liberando. **Privacidade:** OCR lê **pixels visíveis**; habilite só onde houver base legal e política clara. Padrão **false** para ambos. `ocr_lang` (padrão `eng`) e `ocr_max_dimension` (padrão 2000, entre 256 e 8000) ajustam o OCR.
- **Legendas (padrão):** `.srt`, `.vtt`, `.ass`, `.ssa` entram na lista padrão de extensões e são lidas como texto UTF-8 (normalização de tempos), sem flag extra.
- **Formatos adicionais (Tier 1 “data soup”):** **`.epub`** (ZIP/XHTML, stdlib) permanece Community. **`.parquet`**, **`.feather`**, **`.orc`**, **`.avro`**, **`.dbf`** (`uv pip install -e ".[dataformats]"`) exigem a feature **`data_soup_formats`** (**Pro ou superior** com licensing enforced; OPEN no lab libera). Sem extras ou sem esse degrau, a extração fica vazia nesses binários (análise por caminho/nome continua). Inclua essas extensões em `file_scan.extensions` se usar lista explícita.
- **Extensão `.doc` (extra opcional `legacy-doc`):** amostra de corpo usa **`mammoth`** quando você instala **`pip install -e ".[legacy-doc]"`** ou `uv sync --extra legacy-doc`. O mammoth mira **OOXML em ZIP** (mesma família que `.docx`); `.doc` **binário Word 97-2003** gera amostra de conteúdo **vazia** e, como não pode ser lido, fica registrado em `scan_failures`. O mesmo vale para outros documentos e formatos de dados: conteúdo ilegível grava `archive_read_error`, e um formato sem leitor instalado grava `missing_optional_dependency`. Veja [TROUBLESHOOTING.pt_BR.md](TROUBLESHOOTING.pt_BR.md) (*Arquivos `.doc` legados*).

**Checagens de limite de arquivo para documentos Office e PDF:** Antes de abrir arquivos Office Open XML (`.docx`, `.xlsx`, `.xlsm`, `.pptx`) ou ODF (`.odt`, `.ods`, `.odp`) com seus respectivos leitores de documento, o conector aplica limites de nível de arquivo ao ZIP subjacente. Primeiro confere os tamanhos declarados; depois descomprime em blocos pequenos cada membro que não é cifrado no zip, contando os bytes reais, e um membro cujo fluxo tem mais bytes que o declarado registra `archive_budget_exceeded` antes de o leitor do documento abrir o arquivo. Qualquer outro erro ao descomprimir um membro (fluxo corrompido, CRC errado, método não suportado) registra esse membro em `scan_failures` (`archive_read_error`), e a checagem segue para o próximo membro: um membro ilegível nunca desliga a checagem dos outros. Só um arquivo que nem abre como ZIP (por exemplo um `.xls` antigo) fica para o leitor do documento. O caminho alternativo de senha de zip do `.pptx` e o leitor de `.epub` leem os membros do mesmo jeito, com o mesmo limite por parte. Para documentos Office, o limite padrão por parte é **200 MiB** (total acumulado também **200 MiB**); um `max_inner_size` configurado explicitamente sobrepõe esse padrão. Para arquivos PDF, apenas **`max_inner_size`** se aplica (via limites de configuração de stream do `pypdf`); os demais limites de arquivo (`max_members`, `max_total_uncompressed`, `max_expansion_ratio`) **não** se aplicam à estrutura do PDF. Os Form XObjects alcançáveis das 5 primeiras páginas são conferidos uma vez cada, também quando `/Resources` ou `/XObject` são objetos indiretos: um form acima de `max_inner_size` em qualquer nível de aninhamento, mais de **32** níveis de aninhamento ou mais de **1000** forms distintos registram `archive_budget_exceeded`. Se qualquer limite é excedido, uma entrada `scan_failures` com razão **`archive_budget_exceeded`** é registrada e o arquivo não é processado adiante. Isso impede que bombas ZIP/PDF contornem limites via o caminho do leitor de documento. Os mesmos limites se aplicam a arquivos aninhados varridos via `scan_compressed`.

**Pré-checagens depois da decifragem e para `.doc` em ZIP:** um arquivo protegido por senha passa pelas mesmas checagens de um arquivo em claro, sobre os bytes decifrados e antes de qualquer biblioteca de documento abri-los. Isso vale para `.docx`, `.xlsx`, `.xlsm`, `.pptx` e para o pacote interno de um ODF 1.4 `encrypted-package`. Um `.doc` que na verdade é um ZIP passa pela mesma checagem antes de o `mammoth` lê-lo. O leitor de ODF 1.4 tem tetos próprios de 64 MiB: **`max_inner_size`** e **`max_total_uncompressed`** podem baixá-los, nunca aumentá-los.

- Um membro que descompacta além do tamanho declarado ou do limite por parte registra **`archive_budget_exceeded`**. Um membro corrompido registra **`archive_read_error`** e a checagem continua.
- Um membro ZIP-LZMA cujo `dict_size` passa do teto, o maior entre o limite por parte e 64 MiB (200 MiB por padrão), registra **`archive_read_error`** e o arquivo inteiro é recusado.
- Um `.xls` decifrado maior que o limite por parte (200 MiB por padrão, ou `max_inner_size`) registra **`archive_budget_exceeded`**.
- Um `.pptx` ZipCrypto com a senha certa não registra **`encrypted_no_password`**. Sem senha, registra esse motivo uma vez por arquivo. Com senha errada, cada slide que não pôde ser lido registra **`wrong_password`**.

**Extensão `.xls` (binário legado, não OOXML):** A extensão `.xls` **não** é Office Open XML — é o formato binário clássico Word 97-2003 / Excel 97-2003 (OLE2). A checagem de limite de arquivo tenta abri-lo como ZIP (OOXML) e, em caso de `BadZipFile`, pula a checagem de limite e deixa o leitor de documento tentar a amostragem. Arquivos `.xls` binários tipicamente geram conteúdo vazio; só análise por caminho/nome se aplica. Arquivos `.xls` cifrados (Excel 97-2003) **são** decifrados via `msoffcrypto` quando uma senha é fornecida em `file_passwords` (chave `".xls"` ou `"default"`); senha ausente registra `encrypted_no_password` e senha errada registra `wrong_password` em `scan_failures`. Uma planilha (`.xls`, `.xlsb`, ou `.xlsx`/`.xlsm` que não seja um pacote ZIP) maior em disco que `max_inner_size` (200 MiB por padrão) não é aberta: registra `archive_budget_exceeded`.

- **Dicas de esteganografia (opt-in):** `file_scan.scan_for_stego: true`, **`--scan-stego`**, caixa no dashboard ou `scan_for_stego: true` em **`POST /scan`** acrescenta uma linha de **entropia de bytes** em imagens/áudio/vídeo (heurística fraca; não é extração de stego). Mesmo padrão de restauração após a execução que `scan_compressed` / `use_content_type`.
- `report` – `output_dir` para relatórios/heatmaps (a pasta é criada se não existir); `formats` (padrão `[xlsx]`; inclua `ods` para planilha OpenDocument, que abre no LibreOffice Calc e no SoftMaker PlanMaker); opcionalmente `recommendation_overrides` (lista de mapeamentos por `norm_tag` para Base legal, Risco, Recomendação, Prioridade, Relevante para). O exemplo YAML abaixo inclui as categorias sensíveis; veja também [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md).
- **`jurisdiction_hints` (opt-in):** notas heurísticas na planilha **Report info** para DPO/advogado quando **metadados dos achados** (nomes de coluna/arquivo/caminho, tags) sugerem possível relevância a **EUA-CA (CCPA/CPRA)**, **Colorado** ou **Japão (APPI)**. Não é conclusão jurídica; taxa alta de falso positivo/negativo. Ative com `report.jurisdiction_hints.enabled: true`, **`--jurisdiction-hint`** na CLI, caixa no dashboard ou `"jurisdiction_hint": true` em **`POST /scan`**. Sub-chaves: `us_ca`, `us_co`, `jp` e limiares `min_score_*`. Não altera níveis de sensibilidade.
- **`scan.validate_crypto` / `--validate-crypto` (opt-in):** validação de criptografia forte / controles. Desligado por padrão; sem mudança de comportamento quando off. Ative com `scan.validate_crypto: true`, CLI **`--validate-crypto`**, caixa no dashboard ou `"validate_crypto": true` em **`POST /scan`** / **`POST /scan_database`**. CLI / API / dashboard sobrescrevem o config nessa execução. **Fase 2 + Fase 3 (SQL + Mongo/Redis + SMB + REST/Power BI/Dataverse):** após conectar, probe best-effort de transporte; na Fase 3 (SQL/Mongo/Redis) inferência heurística por **padrão de nome** (contagem por categoria em **Inferred controls** — sem valores nem lista de nomes reais; não é certificação de compliance; exige revisão humana). Resultados em **`crypto_controls_audit`** e planilha Excel **Crypto & controls**. Ver [USAGE.md](USAGE.md) (*Strong crypto / controls*).
- `api` – porta da API; opcionalmente `require_api_key`, `api_key` ou `api_key_from_env` para exigir chave de API (cabeçalho X-API-Key ou Authorization: Bearer); GET /health permanece público. Opcional **`api.trusted_hosts`** (string ou lista): nomes extras aceitos no cabeçalho Host (sem wildcards). Sempre entram `127.0.0.1`, `localhost`, `testserver` e `api.host` quando definido. Bind `0.0.0.0` **não** acrescenta DNS público. Reinicie `--web` após editar. **Em produção recomenda-se** `require_api_key: true` e chave forte via variável de ambiente (ex.: `api.api_key_from_env: "AUDIT_API_KEY"`) para não armazenar a chave no config. Ver [SECURITY.md](../SECURITY.md).
- Por padrão, quando você inicia a API via CLI (`python main.py --web ...`), o servidor web faz bind em **`127.0.0.1` (loopback)**. A imagem Docker oficial define `API_HOST=0.0.0.0`, então um `docker run -p 8088:8088` simples escuta em todas as interfaces e **recusa a subida** (código 2), a menos que você exija uma chave de API. O caminho recomendado em container mantém o Data Boar em **`127.0.0.1` sem chave**: rode com `--network host -e API_HOST=127.0.0.1` (Linux) ou publique a porta pelo proxy sidecar do Caddy ([deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md) §3.1). As mensagens literais de recusa, o ajuste de permissão do `/data` (UID 65532) e o passo a passo da chave (por que, quando, gerar, configurar, usar, trocar, ganhos e perdas) estão em [TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md) ([EN](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md)).

- Se você estiver atrás de proxy reverso ou com restrições de rede específicas, ainda pode sobrescrever com `api.host` no config (por exemplo, `0.0.0.0` / `127.0.0.1`) — mas mantenha o padrão seguro em `127.0.0.1` a menos que o runtime esteja explicitamente cercado por regras de rede/Ingress. **`api.host` também é um nome de Host**, não só endereço de bind: clientes que chamam `https://dashboard.example.com` precisam desse nome (ou de um extra em **`api.trusted_hosts`**) mesmo com bind em `127.0.0.1` atrás do proxy. Wildcards em `trusted_hosts` são ignorados. Reinicie `--web` depois de mudar a lista.
- `sqlite_path` – caminho do banco SQLite com resultados.
- `scan` – `max_workers` para paralelismo.
- `timeouts` – timeouts globais para conexões (ex.: `connect_seconds`, `read_seconds`); cada alvo pode sobrescrever com `connect_timeout`, `read_timeout` ou `timeout`. Ver abaixo.
- `api.workers` – só o valor 1 é suportado; um valor maior gera um aviso e o painel roda com 1 processo.
- Opcionais: **`sql_sampling`** (tetos hierárquicos de amostragem SQL/Snowflake; ver bullet `file_scan` acima e [USAGE.md](USAGE.md)), `ml_patterns_file`, `ml_patterns_files`, `dl_patterns_file`, `regex_overrides_file`, `regex_overrides_files`, `compliance_frameworks`, `sensitivity_detection` (termos ML/DL inline), `learned_patterns` (export de termos classificados), **`pattern_files_encoding`** (encoding dos arquivos de padrões; ver abaixo), **`findings_sink`** (eco pós-scan Pro/Enterprise). Também opcionais: **`notifications.findings_push`** (push SIEM/webhook Pro+, [§5.2](#push-de-achados-siem)) e **`ropa`** (insumos das evidências do RoPA, [§5.3](#export-de-evidências-do-ropa-pro)).
- **Backend DL (extra opcional):** instale com `uv pip install -e ".[dl]"` (`sentence-transformers`). Com termos DL, a confiança combina com o ML. O job de CI **`test-dl`** instala `--extra dl` e exercita `SentenceTransformer.encode()` via `core/dl_backend.py` (não só import). A matriz pytest padrão e o job **`test-extras`** não instalam esse extra.
- **Pedindo acesso à TI:** Quando for preciso solicitar permissões à equipe de TI (ex.: pastas compartilhadas, contas de banco, tokens de API), solicite o **mínimo** necessário. Veja [OPERATOR_IT_REQUIREMENTS.pt_BR.md](ops/OPERATOR_IT_REQUIREMENTS.pt_BR.md) para o checklist por fonte (somente leitura, sem admin), o que não precisamos e uma breve justificativa, alinhada a zero-trust ou IAM restrito. ([EN](ops/OPERATOR_IT_REQUIREMENTS.md))

**Arquivos protegidos por senha (`file_passwords`):** alguns PDFs e arquivos do Office são cifrados com senha. Para varrê-los, defina **`file_scan.file_passwords`** como um mapa de extensão (ex.: `".pdf"`, `".docx"`, `".pptx"`, `".xlsx"`, `".xlsm"`) ou `"default"` para a senha. As chaves são normalizadas para minúsculas com ponto inicial. Sem senha correspondente, o arquivo cifrado é pulado (nenhum conteúdo é extraído), e `scan_failures` recebe a razão **`encrypted_no_password`** (alvos filesystem, NFS, SMB, WebDAV, SharePoint e Exchange Online; armazenamento de objetos registra **`extract_failed`**, com o motivo nos detalhes).

Formatos suportados:
- **PDF** (decifragem por senha via `pypdf`)
- **Office Open XML** (via `msoffcrypto`): `.docx`, `.pptx`, `.xlsx`, `.xlsm` (cifragem no nível do documento)
- **Excel 97-2003 binário** (via `msoffcrypto` `Xls97File`): `.xls`

Estados de falha registrados em `scan_failures` (nos mesmos alvos):
- **`encrypted_no_password`** — o arquivo está cifrado e não há senha em `file_passwords`
- **`wrong_password`** — a senha fornecida não abre o arquivo cifrado
- **`decrypt_error`** — outras falhas de decifragem (ex.: arquivo corrompido, pacote ou manifesto truncado ou ilegível, variante de cifragem não suportada)

Em produção, use variáveis de ambiente ou um gerenciador de segredos, para não guardar senhas no arquivo de config.

**Arquivos compactados protegidos por senha:** `file_passwords` também vale para ZIP e 7z quando `scan_compressed` está ligado. O suporte a ZIP se limita ao **ZipCrypto** (`zipfile` do Python); **ZIP cifrado com AES** não é suportado. Arquivos 7z precisam do extra opcional `pip install -e ".[compressed]"`.

**Exemplo de `sql_sampling`:**

```yaml
# Opcional: tetos de linhas por convenção para SQL + Snowflake (DATA_BOAR_SQL_SAMPLE_LIMIT, se definida, ainda limita).
# sql_sampling_file: configs/sampling_overrides.yaml   # fragmento opcional (YAML), mesclado antes do bloco inline abaixo
# sql_sampling_files: [configs/team_a.yaml, configs/team_b.yaml]
sql_sampling:
  overrides:
    targets:
      legacy_oracle_db:
        sample_limit: 5
        tables:
          "HR.PAYROLL": 2
    patterns:
      "*_audit": 100
      "*_logs": 50
```

**Exemplo de `report`, `api`, `scan` e blocos opcionais:**

```yaml
report:
  output_dir: .    # diretório do Excel/ODS e do heatmap PNG
  # formats: [xlsx]          # acrescente ods para LibreOffice Calc / SoftMaker PlanMaker
  # Opcional: texto de recomendação próprio por norma/framework (UK GDPR, PIPEDA ou categorias sensíveis)
  recommendation_overrides:

    - norm_tag_pattern: "UK GDPR"

      base_legal: "UK GDPR Art. 4(1)"
      risk: "Identificação do titular dos dados."
      recommendation: "Aplicar as salvaguardas do UK GDPR e o registro na autoridade, se exigido."
      priority: "ALTA"
      relevant_for: "DPO, representante no Reino Unido"

    - norm_tag_pattern: "PIPEDA"

      base_legal: "PIPEDA s. 2 (informação pessoal)"
      risk: "Informação pessoal nos termos da lei canadense."
      recommendation: "Revisar consentimento e limitação de finalidade segundo a PIPEDA."
      priority: "MÉDIA"
      relevant_for: "DPO, Privacy Officer"
    # Categorias sensíveis (LGPD Art. 5 II, 11; GDPR Art. 9) – veja SENSITIVITY_DETECTION.pt_BR.md
    - norm_tag_pattern: "health"

      base_legal: "LGPD Art. 5 II, 11 – dado de saúde; GDPR Art. 9"
      risk: "Dado de saúde ou condição médica; exige tratamento especial e base legal."
      recommendation: "Garantir base legal e consentimento; restringir acesso; considerar anonimização."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, área de saúde"

    - norm_tag_pattern: "religious"

      base_legal: "LGPD Art. 5 II, 11 – convicção religiosa; GDPR Art. 9"
      risk: "Dado sensível; risco de discriminação e tratamento diferenciado."
      recommendation: "Minimização; base legal e consentimento explícitos; acesso restrito."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, RH"

    - norm_tag_pattern: "political"

      base_legal: "LGPD Art. 5 II, 11 – filiação política; GDPR Art. 9"
      risk: "Filiação ou opinião política; sensível nos dois regimes."
      recommendation: "Minimizar; consentimento explícito e limitação de finalidade; restringir acesso."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Jurídico"

    - norm_tag_pattern: "PEP"

      base_legal: "LGPD Art. 5 II; GDPR Art. 9 – listas de PEP e diligência reforçada"
      risk: "Dado de pessoa politicamente exposta; escrutínio reforçado e limites de retenção."
      recommendation: "Aplicar as políticas de PEP; limitar a retenção; documentar a base legal."
      priority: "ALTA"
      relevant_for: "DPO, Compliance, PLD/KYC"

    - norm_tag_pattern: "race"

      base_legal: "LGPD Art. 5 II, 11 – raça/origem; GDPR Art. 9"
      risk: "Raça, cor da pele ou origem étnica; risco de discriminação."
      recommendation: "Minimizar; consentimento explícito; restringir acesso e finalidade."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, RH"

    - norm_tag_pattern: "union"

      base_legal: "LGPD Art. 5 II, 11 – filiação sindical; GDPR Art. 9"
      risk: "Filiação sindical; sensível nos dois regimes."
      recommendation: "Minimizar; base legal e consentimento; acesso restrito."
      priority: "ALTA"
      relevant_for: "DPO, Compliance, RH"

    - norm_tag_pattern: "genetic"

      base_legal: "LGPD Art. 5 II, 11 – dados genéticos; GDPR Art. 9"
      risk: "Dado genético; categoria especial; alto risco de reidentificação."
      recommendation: "Minimização estrita; consentimento explícito; considerar armazenamento e controles de acesso separados."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, área de saúde"

    - norm_tag_pattern: "biometric"

      base_legal: "LGPD Art. 5 II, 11 – biometria; GDPR Art. 9"
      risk: "Dado biométrico para identificação; irreversível se comprometido."
      recommendation: "Limitação de finalidade; armazenamento seguro; base legal e consentimento."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Segurança"

    - norm_tag_pattern: "sex life"

      base_legal: "LGPD Art. 5 II, 11 – vida sexual; GDPR Art. 9"
      risk: "Vida sexual ou orientação sexual; altamente sensível."
      recommendation: "Minimização estrita; consentimento explícito; as maiores restrições de acesso."
      priority: "CRÍTICA"
      relevant_for: "DPO, Compliance, Jurídico"

api:
  port: 8088
  workers: 1       # só 1 é suportado; um valor maior gera um aviso e roda com 1
  # Opcional: liga o endpoint de varredura de texto pré-LLM (POST /scan-text). Desligado por padrão.
  # scan_text: true
  # Opcional: caminhos PEM do HTTPS (iguais a --https-cert-file / --https-key-file)
  # https_cert_file: "/etc/data-boar/certs/fullchain.pem"
  # https_key_file: "/etc/data-boar/certs/privkey.pem"
  # Opcional: lista de SHA-256 aceitos do certificado (hex; valor único ou lista). Omitir = só observar.
  # Basta um dos valores bater (seguro na troca de certificado). Divergência → confiança degradada.
  # https_cert_fingerprint_sha256:
  #   - "aabbccdd…64 caracteres hex…"
  # Opcional: exige chave de API em todos os endpoints, menos GET /health (X-API-Key ou Authorization: Bearer)
  # require_api_key: true
  # api_key: "your-secret-key"              # ou use api_key_from_env para ler do ambiente
  # api_key_from_env: "AUDIT_API_KEY"
  # auth_failure_throttle:                  # ligado por padrão: 5 falhas / 60s → 429
  #   max_failures: 5
  #   window_seconds: 60
  # trusted_proxy_cidrs:                    # desligado por padrão; o par precisa constar antes
  #   - "10.0.0.0/8"                        # de X-Forwarded-For ser usado como origem
  # webauthn:
  #   additional_origins:                   # origens extras do dashboard atrás de proxy
  #     - "https://dashboard.example"
  # Opcional: nomes de Host aceitos pelo TrustedHostMiddleware (sem wildcard). Sempre somados a
  # 127.0.0.1, localhost, testserver e api.host, quando definido. Reinicie --web após editar.
  # trusted_hosts:
  #   - "dashboard.example.com"
  # POC opcional: GET /{locale}/assessment no dashboard (veja Dashboard web). Desligado por padrão.
  # maturity_self_assessment_poc_enabled: true
  # maturity_assessment_pack_path: /path/to/maturity_pack.yaml
  # Opcional: HMAC por resposta gravada (defina a variável antes de iniciar). Não é criptografia; inibe edição casual do banco.
  # maturity_integrity_secret_from_env: "DATA_BOAR_MATURITY_INTEGRITY_SECRET"
  # (ou use o nome padrão DATA_BOAR_MATURITY_INTEGRITY_SECRET, sem esta chave)

# Opcional: simula o plano comercial no laboratório (community | pro | enterprise). Sai do comportamento OPEN nas travas de recurso.
# licensing:
#   mode: enforced                 # veja LICENSING_SPEC.pt_BR.md — env / license_path / databoar/license.jwt canônico
#   effective_tier: pro            # só simulação de laboratório; o dbtier do JWT vence com enforced

# Enterprise opcional: plugin de remediação pós-varredura (in-process, nível de isolamento 1). Veja PLUGIN_SDK.pt_BR.md.
# Exige effective_tier: enterprise (ou laboratório OPEN). Falha sem abortar a varredura.
# remediation:
#   enabled: false
#   plugin: null           # "module.path:ClassName"
#   verify_after: true
#   config: {}

# Opcional: detecção de possível dado de menor (LGPD Art. 14, GDPR Art. 8). Veja MINOR_DETECTION.pt_BR.md.
# detection:
#   minor_age_threshold: 18        # idade abaixo disso marca colunas de nascimento/idade como possível menor (padrão 18)
#   minor_full_scan: false         # com true (só bancos), amostra de novo as colunas de nascimento/idade usando minor_full_scan_limit
#   minor_full_scan_limit: 100     # máximo de linhas dessa passagem (só bancos; ignorado com minor_full_scan false)
#   minor_cross_reference: true    # com true, o relatório cruza DOB_POSSIBLE_MINOR com identificador/saúde na mesma tabela/caminho e acrescenta "Minor confidence"

sqlite_path: audit_results.db
scan:
  max_workers: 1   # 1 = sequencial; >1 = alvos em paralelo (limitado por I/O)
  # validate_crypto: false   # opcional: validação de criptografia forte / controles (desligada por padrão; a CLI --validate-crypto prevalece)
```

---

## 5. Baixando relatórios (resumo)

### Baixando relatórios (web) {#baixando-relatorios-web}

Para **DPO, jurídico e outros leitores não técnicos** (veja [AUDIENCE_GUIDE.pt_BR.md](AUDIENCE_GUIDE.pt_BR.md)), use o navegador — o passo a passo com captura está também na [seção 2](#web-dashboard).

1. Abra **Relatórios** no menu superior (`/pt-br/reports` ou `/en/reports`).
2. Clique em **Baixar** na linha da sessão desejada.

![Página Relatórios — clique em Baixar](img/dashboard/pt-br/reports-download.png)

O Excel é salvo na pasta de downloads do navegador; o mapa de calor PNG é gerado junto com a planilha quando o relatório é montado.

### Para automação / scripts

| Objetivo | Como |
| --- | --- |
| **Último relatório gerado** | `GET /report` → salve como `.xlsx`. Opcional `?format=ods` para OpenDocument (LibreOffice Calc / SoftMaker PlanMaker). |
| **Achados em CSV** | `GET /findings/csv` (sessão mais recente) ou `GET /findings/{session_id}/csv`. Células estilo fórmula recebem `'` à frente (mesmo sanitizador do Excel / #1723). |
| **Relatório de uma sessão anterior** | `GET /list` para obter `session_id`s, depois `GET /reports/<session_id>` → salve como `.xlsx` (mesmo `?format=ods`). |
| **Execução one-shot (CLI)** | Depois de `python main.py --config config.yaml`, o caminho é impresso; o arquivo fica em `report.output_dir` como `Relatorio_Auditoria_<session_id>.xlsx`. |
| **Regenerar Excel + heatmap (CLI)** | `python main.py --config config.yaml --regenerate-report <session_id>` — só SQLite; sem re-scan. Use quando os achados já estão gravados mas os arquivos do relatório faltam ou estão velhos. |
| **Markdown executivo + manifesto** | Gravados ao lado do Excel: `POC_SUMMARY_<session_prefix>.md` e `scan_manifest_<session_prefix>.yaml` (mesmo diretório). Se essa etapa falhar, o caminho do Excel ainda é devolvido — veja o subitem abaixo. |
| **Só Markdown executivo (CLI)** | `data-boar-report` — lê o **SQLite local** de `sqlite_path` no config; não precisa de conector de banco ao vivo. Veja o subitem abaixo. |

- Os relatórios são gerados sob demanda para uma sessão (a partir dos achados no SQLite). O PNG do mapa de calor é escrito ao lado do Excel quando o relatório é gerado.
- Não há política de retenção embutida; os relatórios são arquivos em disco. Limpe ou arquive conforme a política local.

### Evidência executiva, prioridades APG e `data-boar-report`

Quando o **`generate_report`** roda (CLI one-shot, **`GET /reports/{session_id}`**, **`GET /report`** ou **Download** no dashboard), o produto pode gravar, **no mesmo diretório do Excel** (`report.output_dir`):

- **`POC_SUMMARY_<primeiros_16_chars_do_session_id>.md`** — Markdown com tom executivo: status, achados **agregados por sensibilidade** (só nomes de **padrão** e contagens), as **três** prioridades de mitigação da **APG Fase A** e um resumo curto de postura DBA/SRE. **Não** lista nomes de colunas, tabelas, caminhos de arquivo nem conteúdo amostrado — adequado para quem não deve ver detalhe operacional.
- **`scan_manifest_<prefixo>.yaml`** — manifesto de evidência (tetos de amostragem, timeouts, bullets de auditoria, recorte de escopo, bloco opcional `apg_phase_a`).

Se a gravação desses artefatos falhar, o fluxo **não** invalida o Excel nem o heatmap; veja os logs se o `.md` ou o `.yaml` não aparecerem.

**Ponto de entrada no console** (instalado com o pacote PyPI **`data-boar`**, ver `[project.scripts]` no repositório):

```bash
uv run data-boar-report --config config.yaml --session-id <session_id>
```

Sem **`-o` / `--output`**, o CLI grava **`executive_report_<prefixo_seguro>.md`** ao lado do YAML de configuração (evita despejar o relatório completo no stdout em logs de CI). Com **`-o`**, define o caminho explicitamente:

```bash
uv run data-boar-report --config config.yaml --session-id <session_id> -o Resumo_executivo.md
```

**Flags úteis:**

| Flag | Significado |
| --- | --- |
| `--sqlite <caminho>` | Sobrescreve `sqlite_path` do config (ex.: cópia do banco de auditoria em outro host). |
| `--trial-rows-capped` | Inclui a mesma nota sobre possível limite de linhas no Excel sob licença de avaliação, alinhada ao `POC_SUMMARY` gerado junto ao relatório. |

**Requisitos:** o mesmo **`config.yaml`** usado nas varreduras (para o manifesto refletir política de amostragem/timeouts) e um **`session_id`** que exista nas tabelas de sessão/achados.

#### Processamento local e privacidade (`data-boar-report`)

O `data-boar-report` lê **apenas** o artefato **SQLite local** da varredura (`sqlite_path`, sobrescrevível com **`--sqlite`**). Ele **reagrega** metadados da sessão em Markdown/YAML **sem abrir conectores ao vivo**. Por desenho, o Markdown executivo padrão (**`POC_SUMMARY_*.md`**) traz **nomes de padrão, contagens, prioridades APG Fase A** e narrativa de postura — **não** valores amostrados brutos nem trechos livres de PII. Literais sensíveis ficam no nível de banco protegido (ou em exportações **redigidas** que **você** controla).

**Estrutura (contrato “mesa” do PoC):** o Markdown segue hierarquia clara (**H1–H4**): status, achados por sensibilidade, **`## 3. Metodologia e segurança`** (amostragem, timeouts, comentário de rastreio, **`WITH (NOLOCK)`** no SQL Server quando esse motor aparece na sessão, mais bullets SRE/DBA do manifesto), depois **`## 4. Plano de ação (APG)`** com **Top 3** e **inventário completo por padrão** (achado → risco → recomendação técnica).

**Ver também:** [REPORTS_AND_COMPLIANCE_OUTPUTS.pt_BR.md](REPORTS_AND_COMPLIANCE_OUTPUTS.pt_BR.md) (mapa de saídas).

## Governance Lens (Pro) {#governance-lens-pro}

Feature **Pro / Enterprise**: mapeia achados técnicos para narrativas de **gap de controle GRC** (COBIT 2019, ISO/IEC 27001, ISO/IEC 27014, ISO/IEC 38500, ITIL 4) e gera a aba **Governance View** no Excel mais um relatório **Markdown pronto para pandoc**.

**Licenciamento:** exige licença **Pro** (`governance_lens_pro`). O mapa curado de produção **`governance_framework_map_pro.yaml` não é distribuído no pacote Open Core** — licenciados recebem em termos comerciais. O OSS inclui **`config/governance_framework_map_pro.example.yaml`** para lab e testes (`governance.map_file`).

**Aviso:** a saída apoia inventário técnico e narrativa GRC; **não** constitui auditoria certificada nem parecer jurídico.

### Config mínima

```yaml
governance:
  enabled: true
  tier: pro
  map_file: config/governance_framework_map_pro.example.yaml   # lab; use mapa licenciado em produção
```

Defina `licensing.effective_tier: pro` em lab ou sua licença em produção. Ver [LICENSING_SPEC.md](LICENSING_SPEC.md).

### Gerar Markdown (CLI)

```bash
python main.py --config config.yaml --governance-report ./relatorio_grc.md
```

Sessão opcional:

```bash
python main.py --config config.yaml --session <session_id> --governance-report ./relatorio_grc.md
```

Imprime o caminho gravado no **stdout**. Usa dados existentes no SQLite — **sem nova varredura**. Incompatível com `--web` (sai **2**).

### Exportar DOCX (pandoc, instalado pelo operador)

```bash
pandoc relatorio_grc.md --defaults config/pandoc_governance.yaml -o relatorio_grc.docx
```

PDF (opcional): `pandoc relatorio_grc.md --defaults config/pandoc_governance.yaml -o relatorio_grc.pdf --to=pdf -V pdf-engine=lualatex`

**Passo a passo:** [ops/GOVERNANCE_LENS_QUICKSTART.pt_BR.md](ops/GOVERNANCE_LENS_QUICKSTART.pt_BR.md) ([EN](ops/GOVERNANCE_LENS_QUICKSTART.md)). **Arquitetura:** [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md#governance-lens-architecture).

## Governance Lens (Enterprise) {#governance-lens-enterprise}

O tier **Enterprise** acrescenta módulos setoriais sobre o lens Pro: **BACEN Res. 4893/2021**, **FEBRABAN CPS 004** / Circular 3909 e **PCI-DSS v4.0** (Req. 3.4, 4.2, 10.2). Esses mapeamentos **não** entram no Open Core nem no Pro.

**Licenciamento:** exige `governance.tier: enterprise` e `governance_lens_enterprise`. O arquivo curado de produção **`governance_framework_map_enterprise.yaml` não é versionado** no Git público (gitignore). O OSS inclui **`config/governance_framework_map_enterprise.example.yaml`** para lab/testes (`governance.enterprise_map_file`).

Se o `tier` for **pro** e um mapa Enterprise for referenciado, o gerador registra **`Enterprise framework requires enterprise license tier`**, omite esses controles e segue (não falha).

### Config mínima Enterprise

```yaml
governance:
  enabled: true
  tier: enterprise
  map_file: config/governance_framework_map_pro.example.yaml
  enterprise_map_file: config/governance_framework_map_enterprise.example.yaml   # lab; arquivo licenciado em produção
```

Defina `licensing.effective_tier: enterprise` em lab. Mesmo CLI do Pro (`--governance-report`). O template Markdown inclui seções BACEN / PCI-DSS / FEBRABAN só quando o Enterprise está habilitado.

**Exemplos (heurístico — não é avaliação certificada):**

- `LGPD_CPF` em alvo de banco não produtivo → BACEN 4893 Art. 4º (política de segurança cibernética).
- PII em alvo de API → BACEN 4893 Art. 6º (plano de ação e resposta a incidentes).
- `CREDIT_CARD` / `PCI_CARD` em qualquer alvo → BACEN 4893 Art. 4º + PCI-DSS Req. 3.4 (tornar o PAN ilegível).

**Aviso:** igual ao Pro — não substitui fiscalização BACEN, auditoria FEBRABAN nem relatório de QSA PCI.

---

### 5.1 Notificações ao operador (opcional) {#notificações-ao-operador-opcional}

Após o fim da varredura (CLI ou `POST /scan` / `POST /start` em segundo plano), a aplicação pode enviar um **resumo curto em pt-BR** para **Slack**, **Microsoft Teams**, um **webhook JSON genérico** (ex.: ferramentas de automação ou ponte **Signal**) ou **Telegram** (campos opcionais para instalações legadas/de terceiros). O padrão é **desligado** (`notifications.enabled: false`).

- **Política do mantenedor (repositório canônico):** O mantenedor **não** usa **Telegram** para notificações ao operador do Data Boar; prefira **Slack**, **Teams** ou **webhook genérico** para **Signal**. Ver [OPERATOR_NOTIFICATION_CHANNELS.pt_BR.md](ops/OPERATOR_NOTIFICATION_CHANNELS.pt_BR.md).
- **Config (caminho único legado):** `notifications.operator` com `slack_webhook_url`, `teams_webhook_url`, `telegram_bot_token` + `telegram_chat_id` ou `generic_webhook_url` — vale o primeiro tipo configurado (Slack → Teams → Telegram → genérico).
- **Config (vários canais ao operador):** `notifications.operator.channels` como **lista** de objetos; cada item é **um** canal (ex.: um webhook Slack e um webhook genérico). Todos recebem a mesma mensagem (varredura concluída ou script manual).
- **Cópia ao tenant (opcional):** `notifications.tenant.by_tenant` mapeia o nome do tenant em **minúsculas** para um bloco de webhook (ou string URL para POST genérico). `default_slack_webhook_url` / `default_generic_webhook_url` aplicam quando há `tenant_name` na sessão mas não há entrada específica. Exige `tenant_name` não vazio na sessão.
- **Deduplicação:** `notifications.dedupe_scan_complete_per_session` (padrão `true`) evita um segundo POST para o mesmo `session_id` depois de **pelo menos um** envio bem-sucedido (por processo; use `false` só se precisar repetir em todo hook de conclusão).
- **Registro de auditoria (opcional):** `notifications.notify_audit_log` (padrão `true`) grava uma linha por tentativa/canal na tabela SQLite **`notification_send_log`** (sessão, *trigger*, destino `operator`/`tenant`, canal, sucesso, texto de erro redigido, carimbo de tempo). **Não** armazena o corpo da mensagem. Use `false` para desligar escritas.
- **Segredos:** URLs podem usar `${VAR_DE_AMBIENTE}`. Os POSTs repetem algumas vezes em HTTP 5xx ou erro de rede transitório.
- **Manual / CI:** `python scripts/notify_webhook.py "mensagem"` (mesmo `config.yaml`; exige `notifications.enabled: true` e um canal configurado). Por padrão o script abre o SQLite em ``sqlite_path`` e grava auditoria por canal (como no fim de varredura); use ``--no-audit`` quando não houver banco local (ex.: alguns jobs de CI).
- **Detalhes:** [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md) (notificações e webhooks) e [ops/OPERATOR_NOTIFICATION_CHANNELS.pt_BR.md](ops/OPERATOR_NOTIFICATION_CHANNELS.pt_BR.md).

### 5.2 Push de achados para SIEM ou webhook (Pro+) {#push-de-achados-siem}

Ao fim de uma varredura, o Data Boar pode **enviar (POST) um evento estruturado** a um SIEM ou webhook, para que a varredura vire um sinal recorrente e integrado, e não um arquivo que alguém precisa buscar. O evento é **centrado em delta**: `new_findings_count`, `resolved_count` e `previous_session_id` dizem o que mudou desde a última varredura comparável (mesma contagem do `--diff`). Chave de recurso `findings_siem_push` (**Pro+**; Community, Std e Pro ignoram o push com um aviso; `effective_tier` de laboratório e `Tier.OPEN` se comportam como no restante). Padrão: **desligado**.

```yaml
notifications:
  enabled: true                  # chave geral (compartilhada com o resumo ao operador)
  findings_push:
    enabled: true
    url: "https://splunk.example.test:8088/services/collector/event"   # ou ${API_SIEM_URL}
    adapter: splunk_hec          # webhook (padrão) | splunk_hec | slack
    format: json                 # json (padrão) | sarif
    auth_env: API_SIEM_TOKEN     # NOME de uma variável de ambiente; o token nunca fica no arquivo
    findings_scope: new          # new (padrão; na primeira varredura envia tudo) | all
    # allow_private_networks: true   # opt-in explícito para destino privado ou loopback
```

- **Autenticação:** somente por variável de ambiente. `auth_env` deve usar um dos prefixos de credencial (`DATA_BOAR_`, `REST_API_`, `API_`). Chaves literais `token` / `password` / `authorization` são **recusadas no carregamento**. O cabeçalho padrão do webhook genérico é `Authorization: Bearer <token>` (`auth_header` / `auth_scheme` ajustam; `auth_scheme` vazio envia o token puro). O `splunk_hec` envia `Authorization: Splunk <token>` e embrulha o evento como `{time, source, sourcetype, index?, event}` (`hec_index`, `hec_source`, `hec_sourcetype`). **Microsoft Sentinel** e **Elastic** usam o adaptador de webhook genérico com o endpoint HTTPS autenticado de ingestão deles.
- **Transporte:** `https` é obrigatório; `http` simples só é aceito para host loopback. O destino passa pelo mesmo guarda SSRF dos conectores (endereços privados, loopback e link-local exigem `allow_private_networks: true`), a conexão vai aos endereços validados (o TLS ainda verifica o nome de host configurado), **redirecionamentos nunca são seguidos** e as respostas são lidas com limite rígido.
- **Confiabilidade:** `timeout_seconds` (padrão 15), até `max_attempts` (padrão 3) com backoff em HTTP 5xx, 408, 429, timeouts e erros de conexão; outros 4xx e erros de TLS não são repetidos. Um push que falha nunca bloqueia a varredura nem o resumo ao operador; cada tentativa vira uma linha em `notification_send_log` (gatilho `findings_push`, destinatário `siem`).
- **Tamanho:** `max_findings` (padrão 5000) e `max_payload_bytes` (padrão 5 MiB) limitam o evento. Os achados mais sensíveis são mantidos e o evento traz `findings_truncated: true`.
- **Campos de delta:** na primeira varredura (sem sessão anterior concluída e comparável) `previous_session_id`, `new_findings_count` e `resolved_count` são `null` e `delta_available` é `false`; assim, uma regra como `new_findings_count > 0` não dispara na linha de base. `scan_failures` em `summary` avisa quando uma varredura parcial pode superestimar `resolved_count`.
- **Envelopes:** `json` é o evento próprio do Data Boar (`schema: data-boar.findings-push`). `sarif` é um log SARIF 2.1.0 cujo run leva o mesmo delta em `properties`. Ambos são **somente metadados** (local, rótulo do detector, sensibilidade, norm tag) — nunca amostras.
- **JSON do consumidor (`payload_template`, opcional):** quando definido, o corpo do POST é um objeto sob medida em vez do envelope padrão. `session` mapeia nomes de campos de topo para contadores de sessão permitidos (`new_findings_count`, `resolved_count`, `previous_session_id`, `findings_scope`, totais do resumo, etc.). `finding` mapeia nomes por linha para metadados permitidos (`fingerprint`, `source_type`, `target`, `location`, `patterns`, `sensitivity`, `norm_tag`, `is_new`). O array fica sempre em `findings`. Exige `format: json`; omita `payload_template` para manter o envelope padrão. Exemplo:

```yaml
    payload_template:
      session:
        novos: new_findings_count
        sessao_anterior: previous_session_id
      finding:
        id_estavel: fingerprint
        local: location
        novo: is_new
```

  Exemplo de corpo POST (só metadados; um achado novo no escopo `new`):

```json
{
  "novos": 1,
  "sessao_anterior": "govsess-old-0001",
  "findings": [
    {
      "id_estavel": "a1b2c3d4e5f6789012345678abcdef01",
      "local": "public.users.cpf",
      "novo": true
    }
  ]
}
```

- **Logs:** logs e a tabela de auditoria guardam só `esquema://host:porta` e classes de erro fixas — nunca o caminho ou a query da URL, o token ou o texto bruto de exceções.
- **CLI de varredura única:** o processo espera (até 120 s) a thread de notificação antes de encerrar.
- Fora de escopo aqui: endpoint Prometheus `/metrics`, canal Signal e saída syslog (RFC 5424).

#### 5.2.1 Webhook de entrada do Slack (push de achados)

Com `adapter: slack`, o POST usa JSON **Block Kit** no webhook de entrada do Slack. A URL completa fica **somente** na variável de ambiente indicada por `webhook_env` (mesmas regras de prefixo das outras credenciais). Não use `url`, `auth_env`, `format` nem `payload_template` neste adaptador.

Ao terminar a varredura (mesmo hook dos demais pushes de achados), o app envia:

1. Uma mensagem de varredura concluída — id da sessão, contagens, delta (`new` / `resolved`) e quantas linhas entraram no escopo do push.
2. Uma mensagem por achado **novo** no escopo atual com sensibilidade **HIGH** — local, padrões, sensibilidade e norm tag (sem texto correspondente).

```yaml
notifications:
  enabled: true
  findings_push:
    enabled: true
    adapter: slack
    webhook_env: API_SLACK_FINDINGS_WEBHOOK_URL
    findings_scope: new
    # allow_private_networks: true   # só para mocks loopback de laboratório
```

Defina `API_SLACK_FINDINGS_WEBHOOK_URL` no host do operador com a URL HTTPS que o Slack emitiu. O transporte reutiliza o mesmo pin SSRF, política de retry, gate Pro+ (`findings_siem_push`) e redação de logs da §5.2. O padrão continua **desligado** até os dois `enabled` estarem verdadeiros.

#### 5.2.2 Sincronização com ITSM (Jira / ServiceNow, Pro+)

`notifications.itsm` cria ou atualiza **incidentes só com metadados dos achados** (sem amostras). O produto não substitui fluxo de workflow: um ticket por impressão digital estável do achado; repetições geram **comentário** (ou **ignoram**) em vez de abrir duplicata. Gate de recurso: `findings_siem_push` (Pro+), igual à §5.2. Padrão **desligado** até `notifications.enabled` e `notifications.itsm.enabled` estarem verdadeiros.

```yaml
notifications:
  enabled: true
  itsm:
    enabled: true
    provider: jira              # jira | servicenow
    base_url: "https://jira.example.test"   # ou http://127.0.0.1 em mocks de lab
    auth_env: API_JIRA_TOKEN
    user_env: API_JIRA_USER       # Basic auth (comum no Jira Cloud)
    project_key: SEC
    issue_type: Task
    findings_scope: new           # new | all
    on_duplicate: comment         # comment | skip
    # allow_private_networks: true   # só loopback de laboratório
```

Exemplo ServiceNow: `provider: servicenow`, `base_url` da instância, `auth_env` / `user_env` para Basic auth, POST `/api/now/table/incident` e notas de trabalho no PATCH em duplicatas. Transporte: HTTPS obrigatório (`http` só em loopback), guarda SSRF + IP fixado, sem redirects, retries limitados. Links de dedupe ficam em SQLite auxiliar ao lado de `sqlite_path`, salvo `dedupe_db_path`. Uma criação sem resposta clara não é reenviada: antes, o ticket é procurado pela impressão digital. Se a busca falhar, nenhum ticket é aberto para aquele achado, e cinco falhas seguidas param a sincronização. Achados acima de `max_findings` ficam de fora, e a sincronização é marcada como `partial`. **Integração:** após cada varredura concluída, `notify_scan_complete_sync` dispara o ITSM via `utils/notify._maybe_sync_itsm` (mesmo caminho pós-scan que `findings_push`; fail-soft; desligado por padrão).

### 5.3 Export de evidências do RoPA (Pro+) {#export-de-evidências-do-ropa-pro}

`--export-ropa SESSION_ID` grava uma **planilha de evidências do Registro das Operações de Tratamento** e um JSON (insumos para GDPR Art. 30 / LGPD Art. 37; chave de recurso `ropa_export`, **Pro+**). É um inventário técnico que o DPO pode completar — **evidência, não conclusão jurídica** — e leva só metadados (sem amostras).

- **Vem da varredura:** por fonte, as categorias de dados pessoais detectadas, onde apareceram (lista limitada de locais), maior sensibilidade, contagens e norm tags; mais as falhas de varredura como sinal de lacuna de cobertura.
- **A varredura não conhece:** controlador e DPO (Art. 30(1)(a)), finalidades (b), categorias de titulares (c), destinatários (d), transferências a países terceiros (e), retenção (f), medidas de segurança (g) e a base legal. Declare-os no bloco opcional `ropa:`; o que faltar sai como **`A COMPLETAR`**.

```yaml
ropa:
  controller: {name: "Example Controller Ltda", contact: "privacidade@example.test",
               dpo_name: "Example DPO", dpo_contact: "dpo@example.test"}
  defaults:                      # vale para toda fonte, salvo override da atividade
    retention: "5 anos após o fim do contrato"
    security_measures: ["Criptografia em repouso", "Controle de acesso por papéis"]
  activities:                    # ligadas aos targets da varredura por `target` (nome do target)
    - target: crm-db
      name: "Gestão de relacionamento com clientes"
      purposes: ["Execução de contrato"]
      legal_basis: ["Execução de contrato (LGPD Art. 7º, V)"]
      data_subject_categories: ["clientes"]
      recipients: ["Processador de pagamentos"]
      transfers: ["Nenhuma"]
```

Chaves desconhecidas em `ropa:` são rejeitadas no carregamento (o `--validate-config` as reporta). Abas da planilha: `RoPA`, `Controller`, `Locations`, `Notes`; as células são sanitizadas contra injeção de fórmula.

### Haiku (R1/beta6, x86_64)

> ⚠️ **Release beta — Haiku OS não é produção.** Data Boar funciona no Haiku R1/beta6, mas o próprio OS é uma release beta. Use apenas em ambientes de teste, avaliação, ou desenvolvimento.

O **Data Boar** é compatível com **Haiku OS** (R1/beta6 x86_64) via wheelhouse dedicado. Haiku publica wheels Python 3.14 e fornece pacotes pré-construídos para dependências essenciais.

**Importante:** A validação "instala sem compilar" foi realizada na mesma VM onde os wheels foram compilados. Ela prova que o pip resolve, mas **não testa uma instalação Haiku limpa**. Outro agente deve validar numa VM Haiku limpa em outra sessão.

#### Requisitos do sistema (HaikuPorts)

Instale esses pacotes no Haiku:

```bash
pkgman install python3_14 python3_14_dev cmake ninja meson \
  rust_bin libffi_devel openssl3_devel libsqlite3_dev \
  openblas lapack gfortran omp \
  hpkg_numpy
```

| Pacote | Wheels obrigatórios | Fonte |
| --- | --- | --- |
| `python3.14` | `data-boar`, todos os pacotes Python | HaikuPorts |
| `python3_14_dev` | `pydantic-core`, extensões nativas | HaikuPorts |
| `cmake`, `ninja`, `meson` | `pandas`, `matplotlib`, `scipy`, `scikit-learn` | HaikuPorts |
| `rust_bin` | `cryptography`, `ruff` | HaikuPorts |
| `libffi_devel`, `openssl3_devel`, `libsqlite3_dev` | `cffi`, `cryptography`, suporte SQLite | HaikuPorts |
| `openblas`, `lapack`, `gfortran` | `scipy` (BLAS/LAPACK) | HaikuPorts |
| `omp` | `scikit-learn` (OpenMP), `pythran` para `scipy` | HaikuPorts |
| `hpkg_numpy` | `numpy` 2.5.3 (com fix do `ctype.h` do Haiku) | HaikuPorts |

- **`python3.14`**: Interpretador Python.
- **`pkgman`**: Gerenciador de pacotes do Haiku.
- **`cmake` / `ninja` / `meson`**: Ferramentas de build para compilação nativa.
- **`rust_bin`**: Compilador Rust para extensões nativas.
- **`numpy` (do hpkg)**: O numpy HaikuPorts (2.5.3) resolve o problema dos macros do `ctype.h` (`isalpha`, `isalnum`, etc.) do Haiku que quebramariam o numpy 2.5.4 do PyPI.

#### Ambiente virtual com site-packages do sistema

Crie um ambiente virtual que inclua os pacotes do sistema:

```bash
python3 -m venv --system-site-packages venv
source venv/bin/activate
```

**Importante:** Adicione `venv/bin` ao `PATH` para o Meson encontrar o `cython`:

```bash
export PATH="$(pwd)/venv/bin:$PATH"
```

#### Instalação via wheelhouse

Baixe wheels do wheelhouse Haiku e instale:

```bash
# Criar diretório do wheelhouse
mkdir -p ~/haiku-wheelhouse
cd ~/haiku-wheelhouse

# Download dos wheels (o wheelhouse real será publicado na URL do operador)
# Use --find-links apontando para o local do wheelhouse Haiku
pip install --no-index --find-links ~/haiku-wheelhouse data-boar

# Instalar dependências, inclusive pandas, com --no-build-isolation
# (cython deve estar disponível no PATH)
pip install --no-index --find-links ~/haiku-wheelhouse pandas --no-build-isolation
```

**Pacotes disponíveis no wheelhouse Haiku:**
- Pacotes Python: `data-boar`, `numpy`, `pandas`, `scikit-learn`, `scipy`, `matplotlib`, `pillow`, `cffi`, `cryptography`, `contourpy`, `greenlet`, `kiwisolver`, `lxml`, `markupsafe`, `pyyaml`, `regex`, `rpds-py`, `hypothesis`, `maturin`, `pydantic-core`, `odfpy`, `rapidfuzz`, `red_black_tree_mod`
- Ferramentas de build: `cython` (necessário para compilação do pandas)

#### Alternativa: índice no estilo PyPI

Outra opção é usar o índice no estilo PyPI com `--extra-index-url`:

```bash
pip install data-boar --extra-index-url https://databoar.com.br/simple/
```

**Nota:** o próprio `data-boar` vem do PyPI. O índice lista wheels Haiku (`cp314`) de `scipy` e `scikit-learn`. Este caminho **não foi testado** de ponta a ponta; a instalação com `--find-links` acima é a que tem resultado registrado.

#### Executar o demo

Após a instalação, verifique com a demonstração zero-config:

```bash
python main.py --demo
```

Isso inicia uma varredura com dados de exemplo e abre o dashboard em `http://127.0.0.1:8088/`.

#### Tag de plataforma

O wheelhouse usa a tag de plataforma: `cp314-cp314-haiku_r1~beta6_x86_64`

#### Estado atual

**Todos os 23 wheels estão disponíveis** (71 MB, SHA256 conferido). O wheelhouse inclui:

- Pacotes principais: `data-boar`, `numpy`, `pandas`, `scipy`, `scikit-learn`, `matplotlib`, `pillow`, `cffi`, `cryptography`, `contourpy`, `greenlet`, `kiwisolver`, `lxml`, `markupsafe`, `pyyaml`, `regex`, `rpds-py`, `hypothesis`, `maturin`, `pydantic-core`, `odfpy`, `rapidfuzz`, `red_black_tree_mod`
- Ferramentas de build: `cython` (necessário para compilação do pandas)

A instalação funciona ponta a ponta: `pip install --only-binary=:all: --find-links <wheelhouse> data-boar` conclui em ~69s em um venv limpo.

#### Nota de validação

A validação "sem compilação" foi realizada na mesma VM onde os wheels foram compilados. Uma instalação Haiku limpa deve ser testada separadamente.

#### Variáveis de ambiente (requisitos específicos do Haiku)

**IMPORTANTE:** Essas variáveis de ambiente devem ser definidas em sessões de shell não-login:

- **`LIBRARY_PATH`**: Deve incluir os caminhos de biblioteca do sistema Haiku quando compilando extensões nativas:

  ```bash
  export LIBRARY_PATH="/boot/system/lib:$LIBRARY_PATH"
  ```

- **`PYTHONPATH`**: Quando construindo pandas a partir do código-fonte com `--no-build-isolation`, garanta que os site-packages do venv estejam disponíveis:

  ```bash
  export PYTHONPATH="$(pwd)/venv/lib/python3.14/site-packages:$PYTHONPATH"
  ```

**Nota:** Essas variáveis são necessárias para a compilação em tempo de build de extensões nativas no Haiku, particularmente quando construindo `pandas` a partir do código-fonte.

#### Armadilhas de build (sessões não-login)

Em sessões de shell não-login (SSH, tmux), essas variáveis podem estar ausentes e causar falhas de build:

- **`LIBRARY_PATH`**: O runtime do Haiku pode não definir isso em shells não-login, causando `KeyError: 'LIBRARY_PATH'` quando extensões tentam localizar bibliotecas. Exporte explicitamente:

  ```bash
  export LIBRARY_PATH="/boot/system/lib:$LIBRARY_PATH"
  ```

- **`PYTHONPATH`**: Quando `meson` resolve o Python via `/bin/python3.14`, pode não ver o `Cython` do venv. Construa com `PYTHONPATH` definido:

  ```bash
  export PYTHONPATH="$(pwd)/venv/lib/python3.14/site-packages:$PYTHONPATH"
  ```

**Ordem de workaround:** Defina `LIBRARY_PATH` primeiro, depois `PYTHONPATH` quando necessário para builds.

---

## 6. Infraestrutura como Código — OpenTofu / Terraform

Para ambientes corporativos que gerenciam infraestrutura com OpenTofu ou Terraform, o Data Boar traz um módulo HCL mínimo em `deploy/opentofu/`.

**Fluxo recomendado para times IaC-first:**

```bash
# Passo 1 — Provisionar infraestrutura (container Docker, portas, volumes)
cd deploy/opentofu
tofu init
tofu apply                       # ou: terraform apply

# Passo 2 — Configurar e implantar a aplicação
cd ../..
ansible-playbook -i deploy/opentofu/generated_inventory.ini deploy/ansible/site.yml
```

**Com banco POC (PostgreSQL) para teste:**

```bash
tofu apply -var="db_enabled=true" -var="db_password=poc-test-123"
uv run python scripts/populate_poc_database.py --db-type postgres --host localhost --write-config
```

Variáveis-chave: `data_boar_image`, `data_boar_config_path`,
`data_boar_output_dir`, `db_enabled`, `db_password`.

Documentação do módulo: `deploy/opentofu/README.md` — decisão de desenho: `docs/adr/ADR-0016-opentofu-corporate-iac-path-alongside-ansible.md`.

> OpenTofu >= 1.6 e Terraform >= 1.5 são compatíveis com este módulo (HCL idêntico).
> Em hosts Docker remotos, defina `DOCKER_HOST` ou um túnel SSH antes de `tofu apply`.

## 7. Referência rápida

- **CLI one-shot:** `python main.py --config config.yaml`
- **CLI sobe a API:** `python main.py --config config.yaml --web --port 8088`
- **Config da API:** defina `CONFIG_PATH` ou coloque `config.yaml` no diretório de trabalho.
- **Iniciar varredura:** `POST /scan` ou `POST /start`
- **Status:** `GET /status`
- **Listar sessões:** `GET /list` (JSON). Para a lista HTML, abra `/{locale}/reports` (ex.: `/pt-br/reports`); `/reports` sem prefixo redireciona para lá (não há lista JSON em `GET /reports`).
- **Baixar último relatório:** `GET /report`
- **Baixar relatório por sessão:** `GET /reports/{session_id}`
- **Markdown executivo (SQLite local):** `uv run data-boar-report --config config.yaml --session-id <session_id>` (veja a seção 5)
- **Docs interativos da API:** `http://<host>:<port>/docs`

**Documentação relacionada:** Índice completo (todos os tópicos, ambos os idiomas): [README.md](README.md) · [README.pt_BR.md](README.pt_BR.md). Guia técnico: [TECH_GUIDE.md](TECH_GUIDE.md) · [TECH_GUIDE.pt_BR.md](TECH_GUIDE.pt_BR.md). [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md) (termos de treino ML/DL; [inglês](SENSITIVITY_DETECTION.md)). Para `recommendation_overrides` cobrindo categorias sensíveis (saúde, religião, política, PEP, raça, sindicato, genético, biométrico, vida sexual), veja o exemplo acima (Notas sobre configuração) e [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md). Para adicionar um novo conector (banco, API, *share*), veja [ADDING_CONNECTORS.pt_BR.md](ADDING_CONNECTORS.pt_BR.md) ou [ADDING_CONNECTORS.md](ADDING_CONNECTORS.md) (inglês). Deploy: [deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md) · [deploy/DEPLOY.md](deploy/DEPLOY.md). Mais: [TESTING.pt_BR.md](TESTING.pt_BR.md) ([EN](TESTING.md)), [TOPOLOGY.pt_BR.md](TOPOLOGY.pt_BR.md) ([EN](TOPOLOGY.md)), [COMMIT_AND_PR.pt_BR.md](ops/COMMIT_AND_PR.pt_BR.md) ([EN](ops/COMMIT_AND_PR.md)), [COMPLIANCE_FRAMEWORKS.pt_BR.md](COMPLIANCE_FRAMEWORKS.pt_BR.md) ([EN](COMPLIANCE_FRAMEWORKS.md)). Em sistemas com `man`: `man data_boar` ou `man lgpd_crawler` (comando e API), e `man 5 data_boar` ou `man 5 lgpd_crawler` (config e formatos).
