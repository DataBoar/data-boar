# Topologia da aplicação

**English:** [TOPOLOGY.md](TOPOLOGY.md)

Descrição textual dos módulos, classes e funções principais e de como eles se conectam.

---

## Pontos de entrada

- **main.py** — CLI: `main()` lê `--config`, `--web`, `--port` e, opcionais, `--tenant` e `--technician`; carrega a config com `config.loader.load_config`; sem `--web`, cria `AuditEngine(config)`, executa `start_audit(tenant_name=..., technician_name=...)` e depois `generate_final_reports()`; com `--web`, executa o uvicorn com `api.routes.app` na porta informada.
- **api/routes.py** — App FastAPI: na inicialização, carrega a config e cria o `AuditEngine`. Rotas da API: POST `/scan` (corpo opcional `{ "tenant": "...", "technician": "..." }`), `/start`; GET `/status`, `/report`, `/list`; GET `/reports/{session_id}`; PATCH `/sessions/{session_id}` (corpo `{ "tenant": "..." }`, define ou limpa o tenant), PATCH `/sessions/{session_id}/technician` (corpo `{ "technician": "..." }`, define ou limpa o técnico). POST `/scan_database` aceita `tenant` e `technician` opcionais. Dashboard web (Jinja2): GET `/` (dashboard com campos opcionais de tenant/técnico e gráfico de progresso), GET `/reports` (lista de relatórios com colunas de tenant/técnico), GET `/config`, POST `/config` (editor de config). Estáticos: `/static` → `api/static`. POC de maturidade (opcional): `POST /{locale}/assessment`, `GET /{locale}/assessment/export`, quando habilitada.
- **app/dashboard.py** — Visão executiva GRC opcional em Streamlit (`streamlit run app/dashboard.py` após `uv sync --extra grc-dashboard`). Lê o JSON do relatório (`DATA_BOAR_GRC_JSON` ou o exemplo em `schemas/`). Distinta do dashBOARd Jinja em **api/routes.py**. Quem instala o extra `[grc-dashboard]` via pip fica no Pillow 12.x até o Streamlit ampliar o limite `pillow<13`; o `uv.lock` instala o Pillow 13 (#2116).

---

## Config

- **config/loader.py**
- `load_config(path)` — Carrega YAML ou JSON do caminho; devolve um dict.
- `normalize_config(data)` — Normaliza para o esquema unificado: `targets[]`, `file_scan` (extensions, recursive, scan_sqlite_as_db, sample_limit), `report`, `api`, `ml_patterns_file`, `regex_overrides_file`, `sqlite_path`, `scan.max_workers`. O formato antigo `databases` + `file_scan.directories` é convertido em `targets`.

---

## Core

- **core/session.py**
- `new_session_id()` — Devolve UUID4 em hex (12 caracteres) + timestamp para a sessão de varredura. **Futuro:** avaliar UUID v7 (RFC 9562) para ids ordenáveis no tempo (veja a docstring do módulo e `PLAN_BUILD_IDENTITY_RELEASE_INTEGRITY.md`); não substitui a integridade por hash/assinatura.

- **core/database.py**
- **ScanSession** — Modelo SQLAlchemy: id, session_id, started_at, finished_at, status, tenant_name (cliente/tenant opcional), technician_name (operador opcional).
- **DatabaseFinding** — session_id, target_name, server_ip, engine_details, schema_name, table_name, column_name, data_type, sensitivity_level, pattern_detected, norm_tag, ml_confidence, created_at.
- **FilesystemFinding** — session_id, target_name, path, file_name, data_type, sensitivity_level, pattern_detected, norm_tag, ml_confidence, created_at.
- **ScanFailure** — session_id, target_name, reason, details, created_at.
- **LocalDBManager** — `__init__(db_path)` (migra, acrescentando tenant_name/technician_name se faltarem), `set_current_session_id(sid)`, `current_session_id`, `save_finding(source_type, **kwargs)`, `save_failure(target_name, reason, details)`, `get_findings(session_id)`, `list_sessions()` (inclui tenant_name, technician_name e a contagem de scan_failures), `get_previous_session(session_id)`, `get_previous_sessions(session_id, limit=3)` (para comparar tendências), `create_session_record(session_id, tenant_name=None, technician_name=None)`, `update_session_tenant(session_id, tenant_name)`, `update_session_technician(session_id, technician_name)`, `finish_session(session_id, status)`, `get_current_findings_count()`.

- **core/detector.py**
- **SensitivityDetector** — `__init__(regex_overrides_path, ml_patterns_path)`; carrega regex (embutido + overrides) e padrões de ML; `analyze(column_name, sample_text)` → (sensitivity_level, pattern_detected, norm_tag, confidence). Usa TF-IDF + RandomForest quando há arquivo de ML ou padrões default.
- Auxiliares: `_load_regex_overrides(path)`, `_load_ml_patterns(path)`.

- **core/scanner.py**
- **DataScanner** — `__init__(regex_overrides_path, ml_patterns_path)`; encapsula o `SensitivityDetector`. `scan_column(column_name, sample_content)` → dict (sensitivity_level, pattern_detected, norm_tag, ml_confidence); `scan_file_content(content, file_path)` → o mesmo dict ou None; `analyze_data(column_name, sample_content)` → (level, pattern), por compatibilidade.

- **core/connector_registry.py**
- `register(connector_type, connector_class, required_keys)` — Registra a classe do conector.
- `get_connector(connector_type)` — Devolve (classe, required_keys).
- `list_connector_types()` — Lista os tipos registrados.
- `connector_for_target(target)` — Resolve (connector_class, required_keys) a partir do tipo/driver do alvo.

- **core/engine.py**
- **AuditEngine** — `__init__(config, db_path)`; guarda `db_manager` (LocalDBManager) e `scanner` (DataScanner). `start_audit()` → session_id (cria a sessão e executa `_run_audit_targets()`); `_run_audit_targets()` executa cada alvo pelo registro (em sequência ou em paralelo); `_run_target(target)` resolve o conector e chama `connector.run()`. `generate_final_reports(session_id)` → caminho do relatório via `report.generator.generate_report`; com `learned_patterns.enabled`, também chama `core.learned_patterns.write_learned_patterns()`. Propriedades: `is_running`, `get_current_findings_count()`, `get_last_report_path()`. Slot de execução por processo: `try_claim_running()` / `clear_running()` (a API reserva no momento da requisição; inícios sobrepostos recebem HTTP 409).
- Importa os conectores para que se registrem (sql_connector, filesystem_connector e, opcionais, mongodb_connector e redis_connector).

- **core/learned_patterns.py**
- `collect_learned_entries(db_rows, fs_rows, min_sensitivity=HIGH, min_confidence=70, ...)` — Monta, a partir dos achados, uma lista de { text, label, pattern_detected, norm_tag, count }; filtra por nível de sensibilidade, confiança, tamanho do termo, require_pattern (pula GENERAL) e exclude_generic (id, name, key, …).
- `write_learned_patterns(db_manager, session_id, config)` — Com `config.learned_patterns.enabled`, obtém os achados, coleta as entradas, mescla opcionalmente com o arquivo de saída existente e grava YAML (formato compatível com ml_patterns_file). Devolve o caminho de saída ou None.

- **core/licensing/** — Licença em runtime: **LicenseGuard** (`guard.py`), com verificação do JWT + fingerprint da máquina (`fingerprint.py`); HMAC/integridade do build (`integrity.py`); travas de recurso/tier. O auxiliar de **GIL** da imagem distroless (`gil_container_gate.py`) é o ENTRYPOINT: define `PYTHON_GIL` por tier e depois faz `os.execve` do CPython.

- **core/maturity_assessment/** — POC de maturidade organizacional: `scoring.py` (rubrica), `pack.py` (pacotes por idioma), `export_render.py` (conteúdo do download), `integrity.py` (HMAC por linha). Ligada em **api/routes.py** quando `api.maturity_self_assessment_poc_enabled` e o recurso da licença permitem.

---

## Conectores

- **connectors/sql_connector.py**
- **connectors/sql_sampling.py** — O `SamplingManager` orquestra os `SELECT` de amostra de **coluna** por dialeto (filtro de não nulos antes do teto de linhas); `SqlColumnSampleQueryBuilder.build` delega ao mesmo plano, por compatibilidade. `resolve_sql_sample_limit` aplica a variável opcional **`DATA_BOAR_SQL_SAMPLE_LIMIT`** (limitada a **1..10000**). **`core/sampling_policy.py`** resolve o YAML opcional **`sql_sampling.overrides`** (por alvo / por tabela / padrões `fnmatch`) antes desse limite. O `TableSamplingMetadata` opcional (ex.: contagem estimada de linhas) hoje ajusta os **rótulos de estratégia** e, no futuro, controlará `TABLESAMPLE` / modos prudentes ([ADR 0043](adr/ADR-0043-sql-column-sampling-non-null-and-strategy-hook.md); notas do operador em [USAGE.pt_BR.md](USAGE.pt_BR.md)).
- **SQLConnector** — `__init__(target_config, scanner, db_manager, sample_limit)`; `connect()`, `close()`, `discover()` → lista de {schema, table, columns}; `sample(schema, table, column_name)` → string (sem persistência; pede um `ColumnSamplePlan` ao **`SamplingManager`** e registra a **estratégia** uma vez por tabela em INFO); `run()` — conecta, descobre, amostra cada coluna, roda o scanner e chama save_finding ou save_failure. Registrado para postgresql, mysql, mariadb, sqlite, mssql, oracle.

- **connectors/filesystem_connector.py**
- **FilesystemConnector** — `__init__(target_config, scanner, db_manager, extensions, scan_sqlite_as_db=True, sample_limit=5)`; `run()` — percorre o caminho (recursivo ou não) e confere `os.access(path, R_OK)`. Para `.sqlite`/`.sqlite3`/`.db` com `scan_sqlite_as_db` True: abre como banco, descobre tabelas/colunas, amostra e detecta, e salva como filesystem_findings (o file_name codifica `file.db | table.column`). Nos demais, lê o texto com `_read_text_sample()`, roda o scanner e chama save_finding ou save_failure. Registrado para filesystem.
- `_read_text_sample(path, ext, max_chars)` — Extrai texto de txt/csv/pdf/docx/odt/ods/odp/xlsx/pptx/msg/eml (pypdf, docx, pandas, odfpy, extract-msg etc.).
- `_scan_sqlite_file_as_db(file_path, scanner, sample_limit)` — Abre o arquivo SQLite, descobre, amostra e detecta; devolve uma lista de dicts de achado para o save_finding de filesystem.

- **connectors/mongodb_connector.py** (opcional)
- **MongoDBConnector** — conecta, lista as coleções, amostra documentos, roda o scanner em cada campo com os próprios valores e chama save_finding. Registrado para mongodb quando o pymongo está instalado.

- **connectors/redis_connector.py** (opcional)
- **RedisConnector** — conecta (guarda SSRF, IP fixado), `SCAN` até `sample_limit` chaves, scanner nos **nomes de chave concatenados** e, quando o nome fica LOW, amostragem do payload por TYPE (`GETRANGE` / `HSCAN` / `LRANGE` / `SSCAN` / `ZRANGE` / `XRANGE`). Tipos não suportados → `save_failure(..., redis_value_not_sampled, json)`. Achados: `table_name="keys"`. Registrado para redis quando o pacote redis está instalado.

- **connectors/rest_connector.py**
- **RESTConnector** — `__init__(target_config, scanner, db_manager, sample_limit=5)`; `connect()` monta o cliente httpx e aplica a autenticação de `target["auth"]` (basic, bearer, oauth2_client, cabeçalhos custom); `run()` faz GET em cada caminho de `paths` ou de `discover_url`, interpreta o JSON, achata chaves/valores de amostra, roda o scanner e chama save_finding como filesystem (file_name ex.: `GET /path | field`). Registrado para `api` e `rest` quando o httpx está disponível.
- Autenticação: **basic** (username/password), **bearer** (token ou token_from_env), **oauth2_client** (token_url, client_id, client_secret, scope), **custom** (cabeçalhos). Sem bloco `auth`, o `user`/`pass` do alvo vale como basic.

- **connectors/smb_connector.py** (opcional: smbprotocol)
- **SMBConnector** — Conecta a SMB/CIFS por host (FQDN ou IP), share e path; credenciais user, pass e domain opcional. Lista os arquivos (smbclient.walk), baixa para um temporário, `_read_text_sample` + scanner; SQLite como banco com scan_sqlite_as_db. Registrado para `smb` e `cifs`.

- **connectors/webdav_connector.py** (opcional: webdavclient3)
- **WebDAVConnector** — base_url, user, pass, path; lista recursivamente, baixa para um temporário e varre como filesystem. Registrado para `webdav`.

- **connectors/sharepoint_connector.py** (opcional: requests_ntlm)
- **SharePointConnector** — site_url, path (pasta relativa ao servidor), user, pass; NTLM ou basic. REST GetFolderByServerRelativeUrl/Files, GetFileByServerRelativeUrl/$value, baixa para um temporário e varre. Registrado para `sharepoint`.

- **connectors/nfs_connector.py**
- **NFSConnector** — path = ponto de montagem NFS local (o usuário monta antes); host/export_path para o relatório. Delega ao FilesystemConnector. Registrado para `nfs`.

---

## Relatório

- **report/generator.py**
- `generate_report(db_manager, session_id, output_dir)` — Lê `get_findings(session_id)` (database_findings, filesystem_findings, scan_failures); grava o Excel com **"Report info"** (Session ID, Started at, Tenant/Customer, Technician/Operator), "Database findings", "Filesystem findings", "Scan failures", "Recommendations", "Praise / existing controls" (se houver), **"Trends - Session comparison"** e "Heatmap data"; chama `_create_heatmap()` para salvar o PNG; devolve o caminho do Excel.
- `_create_heatmap(db_rows, fs_rows, output_dir, session_id)` — Monta o pivot e o heatmap com seaborn; salva o PNG.
- `_praise_rows(db_rows, fs_rows)` — Linhas em que o nome da coluna/arquivo ou o pattern_detected sugere proteções existentes (encrypted, hash, tokenized, masked etc.); vão para a aba "Praise / existing controls".
- `_trends_rows(db_manager, session_id, current_db, current_fs, current_fail, current_started_at)` — Compara esta execução com até 3 execuções anteriores do mesmo escopo de varredura, ou de escopo desconhecido; monta as linhas Metric, This run (contagem/data), Prev run 1/2/3 (contagem e data), Change (em relação à anterior mais recente) e Note (leitura agregada: melhora, aumento ou estável nas últimas N execuções). Vai para "Trends - Session comparison", para o DPO e a equipe de segurança.
- `_recommendations_rows(db_rows, fs_rows)` — Monta a lista de dicts de recomendação a partir dos pattern_detected/norm_tag únicos.

---

## API

- **api/routes.py**
- `app` FastAPI; a inicialização carrega a config e cria o AuditEngine (singleton). Arquivos estáticos em `/static` (api/static). Templates Jinja2 de api/templates. `POST /scan` / `/start` / `/scan_database` sobrepostos reservam o slot de execução no momento da requisição (**HTTP 409** se ocupado).
- **API:** `POST /scan`, `POST /start` — Cria o session_id, executa `_run_audit_targets()` em segundo plano e devolve o session_id. `POST /scan_database` — Varredura pontual de um só banco (corpo: name, host, port, user, password, database, driver opcional); começa em segundo plano e devolve o session_id. `GET /status` — running, current_session_id, findings_count. `GET /report` — Baixa o último relatório (ou o gera a partir da última sessão). `GET /list` — Lista as sessões (JSON). `GET /reports/{session_id}` — Gera de novo o relatório da sessão e devolve o arquivo.
- **Dashboard web (plano: só REST + download de arquivo, sem WebSocket):** `GET /` — Página do dashboard (estado da varredura, estatísticas de quantidade/qualidade, sessões recentes, botão de iniciar; consulta periódica do status enquanto roda). `GET /reports` — Lista de relatórios (todas as sessões, com links de download). `GET /config` — Editor de config (área de texto YAML). `POST /config` — Salva o YAML no arquivo de config (valida e depois recarrega config/engine em memória). Auxiliares: `_get_config_path()`, `_get_config_raw()`, `_save_config_yaml()`.
- **POC de maturidade (opcional):** `POST /{locale}/assessment`, `GET /{locale}/assessment/export` — controlados por config + licença; persistência nas tabelas de maturidade do `LocalDBManager`.
- **app/dashboard.py** **não** é este app FastAPI: é o extra Streamlit para o JSON de GRC (veja Pontos de entrada).

---

## Utils

- **utils/logger.py**
- `get_logger()` — Devolve o logger unificado (arquivo audit_YYYYMMDD.log + console).
- `setup_live_logger()` — Alias de get_logger().
- `log_connection(target_name, target_type, location)` — Registra a conexão bem-sucedida.
- `log_finding(source_type, target_name, location, sensitivity, pattern)` — Registra e chama notify_violation.
- `notify_violation(message)` — Registra e imprime [ALERT] no console.

---

## Fluxo de dados (resumo)

1. **Config** → config/loader → dict normalizado com targets, file_scan, report, api, sqlite_path.
1. **Engine** → core/engine cria LocalDBManager e DataScanner; para cada alvo, connector_for_target → connector.run(). Em alvos filesystem, repassa file_scan.scan_sqlite_as_db e sample_limit ao FilesystemConnector.
1. **Conectores** → conectam e descobrem (e amostram, em bancos); em filesystem, arquivos .sqlite/.db são opcionalmente abertos como bancos SQLite e varridos (descobrir + amostrar + detectar), com resultado em filesystem_findings; os demais usam _read_text_sample e o scanner; logger.log_connection / log_finding.
1. **Relatório** → report/generator lê o SQLite via db_manager.get_findings(session_id), grava Excel + heatmap e devolve o caminho.
1. **API** → as rotas usam o mesmo AuditEngine; /scan reserva o slot singleton e inicia _run_audit_targets em segundo plano; /report e /reports/{id} chamam generate_final_reports.

---

## Direção das dependências (sem ciclos)

- config.loader — config.scan_defaults, connectors.url_guard, utils (nomes de exibição de log, codificação de arquivo).
- core.session — sem imports do projeto.
- core.database — core.connector_origin.
- core.detector — yaml/json, sklearn e pandas opcionais.
- core.scanner — core.detector.
- core.connector_registry — nenhum.
- connectors.* — core.connector_registry, core.database (via db_manager), core.scanner (ou scanner), utils.logger.
- core.engine — core.connector_registry, core.database, core.scanner, core.session; importa os conectores.
- core.licensing — JWT / fingerprint / integridade; usado pelo engine, pela API e pelo `gil_container_gate`.
- core.maturity_assessment — pontuação / pacote / exportação / HMAC; usado por api.routes e LocalDBManager.
- report.generator — core.database (uso do LocalDBManager), pandas, openpyxl, matplotlib/seaborn.
- api.routes — config.loader, core.engine, maturity_assessment opcional.
- app.dashboard — JSON de GRC + Streamlit (não AuditEngine).
- main — config.loader, core.engine, api.routes (para o app), uvicorn.

**Índice da documentação** (todos os tópicos, nos dois idiomas): [README.pt_BR.md](README.pt_BR.md) · [README.md](README.md).
