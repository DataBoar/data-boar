# Sample report: integration demo (#2541)

Text version of the workbook written by `deploy/demo-local/integration_rehearsal.py` (step `sample`) on 2027-01-01, with the published image `1.8.1.post2`. **All data is synthetic.** The `.xlsx` is not tracked: `.gitignore` blocks `*.xlsx`. Context and limits: [INTEGRATION_DEMO_SCRIPT.md](../INTEGRATION_DEMO_SCRIPT.md).

**Português (Brasil):** versão em texto da planilha gerada no ensaio, só com dados sintéticos. O `.xlsx` não entra no Git. Contexto e limites: [INTEGRATION_DEMO_SCRIPT.pt_BR.md](../INTEGRATION_DEMO_SCRIPT.pt_BR.md).

Two limits to keep in mind:

- `ML_DETECTED` rows on `id` columns and on texts with no personal data are false positives ([#2706](https://github.com/DataBoar/data-boar/issues/2706)).
- "Target coverage" says 4 of 4 objects, but one ZIP was broken and was not read. "Scan failures" has the right information.

## Report info

| Field | Value |
| --- | --- |
| License state | OPEN |
| License mode | open |
| Licensed customer (token) | — |
| License expiration (UTC) | — |
| License issuer (token) | — |
| License environment | — |
| Session ID | 96487f248646_20270102_005210 |
| Started at | 2027-01-02T00:52:10.065909 |
| Tenant / Customer | — |
| Technician / Operator | — |
| Config scope hash | b1d1d7fb6cba4ad3fa10270e2a9a6f937bc7f40a171cb1f3f82e4d04f4464345 |
| Application | Data Boar |
| Version | 1.8.1.post2 |
| Build trust | expected |
| Integrity state | validated |
| Advisory | unknown |
| Author | Fabio Leitao |
| License | BSD 3-Clause License |
| Copyright | Copyright (c) 2025-2026, Fabio Leitao |
| License summary (footer) | state=OPEN; customer=—; expires_utc=— |

## Target coverage

| Target | Source type | Coverage | Objects listed | Objects scanned | Objects not scanned | Bytes not scanned | Bytes not scanned (readable) | Objects with unknown size | Listing complete | Not scanned by reason | Limits disabled | Note |  | This report is evidence of what was read. It is not a legal conclusion and does not protect against fines. |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| minio | object_storage | COMPLETE | 4 | 4 | 0 | 0 | 0 B | 0 | yes |  |  |  |  |  |

## Database findings

| id | session_id | target_name | server_ip | engine_details | schema_name | table_name | column_name | data_type | sensitivity_level | pattern_detected | norm_tag | ml_confidence | created_at | Minor confidence | connector_type | connector_family | connector_label |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 96487f248646_20270102_005210 | pgvector | 127.0.0.1 | postgresql | public | kb | id | INTEGER | HIGH | ML_DETECTED | LGPD/GDPR/CCPA context | 100 | 2027-01-02 00:52:10.403000 |  | database |  | Database |
| 2 | 96487f248646_20270102_005210 | pgvector | 127.0.0.1 | postgresql | public | kb | body | TEXT | HIGH | EMAIL | GDPR Art. 4(1) | 99 | 2027-01-02 00:52:10.429000 |  | database |  | Database |
| 3 | 96487f248646_20270102_005210 | pgvector | 127.0.0.1 | postgresql | public | memory | id | INTEGER | HIGH | ML_DETECTED | LGPD/GDPR/CCPA context | 100 | 2027-01-02 00:52:10.470000 |  | database |  | Database |
| 4 | 96487f248646_20270102_005210 | pgvector | 127.0.0.1 | postgresql | public | memory | content | TEXT | HIGH | ML_DETECTED | LGPD/GDPR/CCPA context | 100 | 2027-01-02 00:52:10.498000 |  | database |  | Database |
| 5 | 96487f248646_20270102_005210 | pgvector | 127.0.0.1 | postgresql | public | atendimento | id | INTEGER | HIGH | ML_DETECTED | LGPD/GDPR/CCPA context | 100 | 2027-01-02 00:52:10.549000 |  | database |  | Database |
| 6 | 96487f248646_20270102_005210 | pgvector | 127.0.0.1 | postgresql | public | atendimento | texto | TEXT | HIGH | LGPD_CPF, EMAIL | LGPD Art. 5, GDPR Art. 4(1) | 100 | 2027-01-02 00:52:10.569000 |  | database |  | Database |

## Filesystem findings

| id | session_id | target_name | path | file_name | data_type | sensitivity_level | pattern_detected | norm_tag | ml_confidence | source_mtime_ns | source_size | content_fingerprint | created_at | Minor confidence | connector_type | connector_family | connector_label |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 96487f248646_20270102_005210 | arquivos | /data/corpus | clientes.csv | CSV | HIGH | LGPD_CPF, EMAIL | LGPD Art. 5, GDPR Art. 4(1) | 99 | 1.79885111023114e+18 | 296 | 4398718a43a71cb8 | 2027-01-02 00:52:10.139000 |  | filesystem |  | Filesystem |
| 2 | 96487f248646_20270102_005210 | arquivos | /data/corpus | aviso.txt | TXT | HIGH | ML_DETECTED | LGPD/GDPR/CCPA context | 99 | 1.79885111023129e+18 | 24 | 742fbcff598ebf8a | 2027-01-02 00:52:10.149000 |  | filesystem |  | Filesystem |
| 3 | 96487f248646_20270102_005210 | arquivos | /data/corpus | arquivo.zip/antigos.csv | CSV | HIGH | LGPD_CPF, EMAIL | LGPD Art. 5, GDPR Art. 4(1) | 99 |  |  |  | 2027-01-02 00:52:10.153000 |  | filesystem |  | Filesystem |
| 4 | 96487f248646_20270102_005210 | minio | s3://auditoria/crm/contatos.csv | contatos.csv | CSV | HIGH | LGPD_CPF, EMAIL | LGPD Art. 5, GDPR Art. 4(1) | 99 |  |  |  | 2027-01-02 00:52:11.250000 |  | object_storage |  | Object storage |
| 5 | 96487f248646_20270102_005210 | minio | s3://auditoria/publico/leia.txt | leia.txt | TXT | HIGH | ML_DETECTED | LGPD/GDPR/CCPA context | 99 |  |  |  | 2027-01-02 00:52:11.275000 |  | object_storage |  | Object storage |
| 6 | 96487f248646_20270102_005210 | minio | s3://auditoria/rh/folha.csv | folha.csv | CSV | HIGH | LGPD_CPF, EMAIL | LGPD Art. 5, GDPR Art. 4(1) | 99 |  |  |  | 2027-01-02 00:52:11.298000 |  | object_storage |  | Object storage |

## Cross-ref data – ident. risk

| Target | Source | Table / File | Columns involved | Categories | Explanation |
| --- | --- | --- | --- | --- | --- |
| — Sample / coverage note — |  |  |  |  | Esta aba resume combinações de categorias quasi-identificadoras com base em achados do escaneamento (amostras por coluna/arquivo, p.ex. sample_limit), não em uma auditoria exaustiva de todos os valores. Trate as linhas como risco possível/suggested review e confirme manualmente; ausência de linhas aqui não prova ausência de risco identificável. / This sheet reflects sampled/incomplete scanning only—not a full-population audit; treat rows as possible risk (suggested review) and confirm manually. |
| minio | filesystem | contatos.csv | contatos.csv | other, phone | Possible identification risk: combination of other, phone in the same file may allow identification or re-identification of individuals. This inference is based on sampled/incomplete scanning coverage; treat as suggested review and confirm manually. Consider access controls, purpose limitation and anonymisation (LGPD Art. 5, GDPR Recital 26). |

## Scan failures

| id | session_id | target_name | reason | details | created_at | Category | Impact | Suggested next step |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 96487f248646_20270102_005210 | minio | archive_read_error | obj-1.zip: BadZipFile: File is not a zip file | 2027-01-02 00:52:11.225000 | archive_read_error | Target was not fully scanned; overall coverage for this environment is incomplete until this issue is fixed. | Unexpected error. Review the detailed message and audit log, verify the target configuration (host, port, path, credentials) and test connectivity manually before re-running. |

## Data source inventory

| Target | Source type | Product | Product version | Protocol/API version | Transport security | Inventory details (executive) |
| --- | --- | --- | --- | --- | --- | --- |
| pgvector | database | postgresql | PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit | postgresql | unknown | driver=postgresql+psycopg2; version_probe=PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit |
| pgvector | database | postgresql_posture |  | postgres_posture_v1 |  | exposure_status=ran; partial_resume=False; posture=postgresql; public_buckets=0; rag_status=ran; rag_tables=3; storage_status=not_applicable; tables_checked=3; tables_flagged=3 |
| minio | object_storage | S3-compatible |  | S3 ListObjectsV2 | none | addressing=path; bucket=auditoria; bytes_downloaded=836; bytes_not_scanned=0; coverage=complete; endpoint_host=127.0.0.1; engine=s3_compatible; limits_disabled=[]; listing_complete=True; not_scanned_by_reason={}; objects_downloaded=4; objects_listed=4; objects_not_scanned=0; objects_scanned=4; objects_unknown_size=0; region=us-east-1; status=completed |
| arquivos | filesystem |  |  |  | not_probed | not_probed: no connector-specific inventory probe ran for this target; findings exist for it |

## PostgreSQL exposure

| Target | Kind | Schema | Object | High findings | Access exposure | Policy risk | SECURITY DEFINER exposed | Vector column | Text column | Derived from PII | V2 score | V2 rows sampled | V2 nearest row ids | Bucket public | Objects (sample) | Bytes (sample) | Status | Note |  | Catalog evidence read with the scan credential. 'public_readable' means row-level security is off or PUBLIC holds a grant: any role with access reads every row. It is internet exposure only where an API layer (for example Supabase PostgREST) serves the table. This report is evidence, not a legal conclusion. |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pgvector | table | public | atendimento | 2 | public_readable |  | no |  |  |  |  |  |  |  |  |  |  |  |  |  |
| pgvector | table | public | kb | 2 | public_readable |  | no |  |  |  |  |  |  |  |  |  |  |  |  |  |
| pgvector | table | public | memory | 2 | public_readable |  | no |  |  |  |  |  |  |  |  |  |  |  |  |  |
| pgvector | rag_table | public | kb |  | public_readable |  |  | embedding | body | yes | 0.681861 | 2 | 2 |  |  |  |  |  |  |  |
| pgvector | rag_table | public | memory |  | public_readable |  |  | vec | content | yes | 0.586941 | 2 | 2 |  |  |  |  |  |  |  |
| pgvector | rag_table | public | atendimento |  | public_readable |  |  | embedding | texto | yes | 0.413851 | 20 | 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20 |  |  |  |  |  |  |  |

## Recommendations

| Data / Pattern | Base legal | Risco | Recomendação | Prioridade | Relevante para |
| --- | --- | --- | --- | --- | --- |
| AGGREGATED_IDENTIFICATION | LGPD Art. 5 (dado pessoal); GDPR Recital 26 (identifiability – combination of data may identify individuals) | Dados de múltiplas colunas ou fontes (ex.: gênero, cargo, saúde, endereço, telefone) na mesma tabela/arquivo podem permitir identificação ou reidentificação de pessoas. Why flagged: múltiplas categorias detectadas no mesmo alvo. A detecção baseia-se em amostras de escaneamento (não no universo completo); tratar como risco possível/suggested review para DPO e compliance. | Avaliar controles de acesso e limitação de finalidade; considerar anonimização ou pseudonimização; documentar base legal para o tratamento combinado (LGPD Art. 5; GDPR Recital 26). What to confirm: validar manualmente se a combinação realmente identifica titulares com os dados reais, especialmente quando sample_limit for baixo ou houver falhas de scan. | ALTA | DPO, Compliance, Segurança da Informação |
| EMAIL | GDPR Art. 4(1) | Vazamento de endereços de e-mail e possível uso indevido em campanhas/comunicações. | Criptografia da coluna; revisão de logs de acesso; validação de consentimento e opt-out. | ALTA | DPO, Marketing, Segurança da Informação |
| LGPD_CPF, EMAIL | LGPD Art. 5, GDPR Art. 4(1) | Identificação direta de pessoa natural (dados de cadastro/identidade). | Anonimização ou hashing; restringir acesso (Least Privilege); revisar base legal e minimização. | CRÍTICA | DPO, Segurança da Informação, Compliance |
| ML_DETECTED | LGPD/GDPR/CCPA context | Identificação direta de pessoa natural (dados de cadastro/identidade). | Anonimização ou hashing; restringir acesso (Least Privilege); revisar base legal e minimização. | CRÍTICA | DPO, Segurança da Informação, Compliance |

## Trends - Session comparison

| Metric | This run (count) | This run (date) | Prev run 1 (count) | Prev run 1 (date) | Prev run 2 (count) | Prev run 2 (date) | Prev run 3 (count) | Prev run 3 (date) | Change | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Total findings (DB + filesystem + application) | 12 | 2027-01-02T00:52:10.065909 | '- | '- | '- | '- | '- | '- | '- | First run or no previous session to compare. |
| Database findings | 6 | 2027-01-02T00:52:10.065909 | '- | '- | '- | '- | '- | '- | '- | First run or no previous session to compare. |
| Filesystem findings | 6 | 2027-01-02T00:52:10.065909 | '- | '- | '- | '- | '- | '- | '- | First run or no previous session to compare. |
| Application findings | 0 | 2027-01-02T00:52:10.065909 | '- | '- | '- | '- | '- | '- | '- | First run or no previous session to compare. |
| Scan failures (targets not scanned) | 1 | 2027-01-02T00:52:10.065909 | '- | '- | '- | '- | '- | '- | '- | First run or no previous session to compare. |

## Heatmap data

| target | HIGH |
| --- | --- |
| arquivos | 3 |
| minio | 3 |
| pgvector | 6 |
