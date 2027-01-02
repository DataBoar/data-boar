# Guia técnico (Data Boar)

**English:** [TECH_GUIDE.md](TECH_GUIDE.md)

Este guia cobre instalação, configuração, referência da CLI e da API, conectores suportados e implantação. Para uma introdução de alto nível e o motivo da existência do Data Boar, consulte o [README raiz](../README.md).

## Arquivos de configuração iniciais (copiar e colar)

Não comece a partir de vários trechos soltos: use **uma** amostra versionada e edite caminhos/segredos só no seu ambiente.

| Arquivo | Função |
| ------- | ------ |
| **[`deploy/samples/config.starter-lgpd-eval.yaml`](../deploy/samples/config.starter-lgpd-eval.yaml)** | **Avaliação estilo LGPD** completa (dois alvos FS + um banco, limite de taxa, termos ML/DL, opcionais comentados). |
| **[`deploy/config.example.yaml`](../deploy/config.example.yaml)** | Modelo **mínimo** para Docker (`targets: []`). |
| **[`docs/samples/README.pt_BR.md`](samples/README.pt_BR.md)** ([EN](samples/README.md)) | Índice curto a partir de **`docs/`** para os mesmos caminhos. |
| **[`config/README.md`](../config/README.md)** | Explica **apenas JSON legado**; YAML é o preferido para configs novas. |

**Importação de escopo (CSV → fragmento YAML):** [USAGE.pt_BR.md](USAGE.pt_BR.md#importação-de-escopo-a-partir-de-csv-fragmento-de-config) e [ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md](ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md) ([EN](ops/SCOPE_IMPORT_QUICKSTART.md)).

## Recursos

- **Varredura multi-alvo**: Configure vários bancos de dados, sistemas de arquivos, APIs, compartilhamentos remotos, **Power BI** e **Power Apps (Dataverse)** em um único arquivo de configuração YAML/JSON. **Importação de escopo (CSV):** `scripts/scope_import_csv.py` gera um fragmento YAML de `targets` a partir de um CSV canônico para revisão e mescla manual — veja [USAGE.pt_BR.md](USAGE.pt_BR.md#scope-import-csv-fragment).
- **Bancos SQL**: PostgreSQL, MySQL, MariaDB, SQLite, Microsoft SQL Server, Oracle (via drivers SQLAlchemy).
- **Power BI (opcional)**: Descubra workspaces, datasets e tabelas via Power BI REST API; amostragem com DAX. OAuth2 do Azure AD (credenciais de cliente). Achados na planilha **Database findings**; inventário na aba **Data source inventory**.
- **Power Apps / Dataverse (opcional)**: Descubra entidades e atributos via Dataverse Web API; amostragem de linhas. OAuth2 do Azure AD (credenciais de cliente). Achados na planilha **Database findings**; inventário na aba **Data source inventory**.
- **Armazenamento de objetos (Enterprise, opcional)**: `type: object_storage` com drivers `s3`, `s3_compatible` ou `azure_blob`; SigV4 no produto (sem extra `boto3`). Ver [Armazenamento de objetos](#armazenamento-de-objetos-classe-s3) e [USAGE.pt_BR.md](USAGE.pt_BR.md).
- **Compartilhamentos remotos (opcional)**: SharePoint on-prem, WebDAV, SMB/CIFS, NFS — por FQDN ou IP com credenciais na config; instale `.[shares]`.
- **Microsoft Graph em modo delegado (`sharepoint_online`, Enterprise)**: uma pasta do OneDrive do usuário que entrou, entrada por device code num terminal; o CI usa Graph simulado; prova em OneDrive pessoal pelo conector está registrada em [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2260)).
- **NoSQL (opcional)**: MongoDB, Redis — instale dependências opcionais: `uv pip install -e ".[nosql]"`.
- **Sistema de arquivos**: Varredura recursiva de diretórios locais (ou montados); verificação de permissão antes da leitura. Suporta muitas extensões: texto (`.txt`, `.csv`, `.json`, `.xml`, `.html`, `.md`, `.yml`, `.log`, `.ini`, `.sql`, `.rtf`, legendas **`.srt` / `.vtt` / `.ass` / `.ssa`**, etc.), documentos (`.pdf`, `.doc`, `.docx`, `.odt`, `.ods`, `.odp`, `.xls`, `.xlsx`, `.xlsm`, `.ppt`, `.pptx`, **`.epub`**), e-mail (`.eml`, `.msg`) e dados (`.sqlite`, `.db`, **`.parquet`**, **`.feather`**, **`.orc`**, **`.avro`**, **`.dbf`** quando as dependências opcionais **`.[dataformats]`** estiverem instaladas). **Rich media opcional:** `file_scan.scan_rich_media_metadata` e `scan_image_ocr` (padrão desligado) acrescentam texto de EXIF/tags de áudio/tags de vídeo e OCR Tesseract opcional; instale `.[richmedia]` e, para OCR/tags de vídeo, **tesseract** / **ffprobe** no `PATH`. Com **`licensing.mode: enforced`**, essas flags e os extractors **`.[dataformats]`** (parquet/avro/dbf, não EPUB) exigem **Pro ou superior**. **Dicas de esteganografia (opcional):** `file_scan.scan_for_stego` (ou **`--scan-stego`**, caixa no dashboard ou `scan_for_stego` em **`POST /scan`**) acrescenta uma heurística curta de entropia de bytes em imagens/áudio/vídeo — não é extrator de stego. **Arquivos SQLite** (`.sqlite`, `.sqlite3`, `.db`) encontrados em disco são abertos e varridos como bancos (descobrir tabelas/colunas, amostrar e detectar); defina `file_scan.scan_sqlite_as_db: false` para pular. Defina `file_scan.extensions` como lista de sufixos ou `"*"` / `"all"` para todos os tipos suportados.
- **Detecção de sensibilidade**: Regex (configurável) + **ML** (TF-IDF + RandomForest) + **DL** opcional (embeddings de sentença + classificador) em nomes de colunas e conteúdo amostrado; nenhum dado bruto é armazenado. Você pode definir **termos de treinamento ML e DL** na config (inline ou via `ml_patterns_file` / `dl_patterns_file`). Veja [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) (inglês) ou [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md) (Português – Brasil) para exemplos. O **`CREDIT_CARD`** embutido é **âncora IIN** (16 dígitos 4-4-4-4, Amex 15, Diners 14) mais **Luhn no trecho casado** (separadores TAB/NBSP permitidos). Amostras distintas SQL/FS unem valores com **U+241F**, não espaços. **Letras de música e tablaturas** são detectadas por heurísticas para que sequências tipo data ou dígitos em letras e tablaturas sejam rebaixadas para MEDIUM/LOW e reduzir falsos positivos; PII forte (CPF, e-mail, etc.) continua reportando HIGH.
- **Multilíngue, multi-encoding e multirregional**: Config e arquivos de padrões suportam **UTF-8** (recomendado), UTF-8 com BOM e encodings legados (cp1252, Latin-1); o config principal é lido com **auto-detecção**. Amostras de conformidade e relatórios suportam **Unicode** e termos no idioma da sua região (ex.: EN+FR para Canadá, PT-BR+EN para Brasil). **Amostras de config para UK GDPR, EU GDPR, Benelux, PIPEDA, POPIA, APPI, PCI-DSS e outras regiões** estão em [compliance-samples/](compliance-samples/); veja [COMPLIANCE_FRAMEWORKS.pt_BR.md – Amostras de conformidade](COMPLIANCE_FRAMEWORKS.pt_BR.md#amostras-de-conformidade) ([EN](COMPLIANCE_FRAMEWORKS.md#compliance-samples)) para a lista e como usar. Defina **`pattern_files_encoding`** quando usar arquivos de padrões que não estejam em UTF-8. Veja [USAGE – Encoding de arquivos](USAGE.pt_BR.md#file-encoding-config-and-pattern-files) e [COMPLIANCE_FRAMEWORKS – Operação multilíngue e multirregional](COMPLIANCE_FRAMEWORKS.pt_BR.md#operação-multilíngue-multi-encoding-e-multirregional).
- **SQLite único**: Todos os achados e falhas por sessão (UUID + timestamp); metadados por varredura incluem **tenant_name** (cliente/tenant) e **technician_name** (operador responsável) opcionais. Tabelas separadas para achados de banco, achados de sistema de arquivos e falhas de varredura.
- **Relatórios**: Excel com planilhas **"Report info"** (Session ID, Started at, Tenant/Customer, Technician/Operator, Application, Version, Author, License, Copyright), "Database findings", "Filesystem findings" (omitida se vazia), **"Application findings"** (API/CRM/SaaS; omitida se vazia), **"Data source inventory"** (metadados best-effort por alvo), opcional **"Suggested review (LOW)"** (colunas com nome de identificador persistidas quando `detection.persist_low_id_like_for_review` é true — redução de falsos negativos; veja [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md)), "Scan failures", "Recommendations", "Praise / existing controls" (indicações de criptografia/hash/tokenização), **"Trends - Session comparison"** (esta execução vs até 3 anteriores; notas agregadas), **"Heatmap data"** (tabela mais imagem de heatmap embutida, ajustada a uma página na impressão) e um PNG standalone de heatmap de sensibilidade/risco. Report info e heatmap incluem opcionalmente a marca do mascote Data Boar; páginas de dashboard/relatórios mostram aplicação e atribuição de autor.
- **CLI e API REST**: Execute auditoria única pela linha de comando ou inicie a API (porta padrão 8088) para `/scan`, `/start`, `/scan_database`, `/status`, `/report`, `/heatmap`, `/list`, `/reports/{session_id}`, `/logs` e `PATCH /sessions/{session_id}` para metadados tenant/technician. **WebAuthn JSON opcional:** com `api.webauthn.enabled` e segredo em ambiente (`DATA_BOAR_WEBAUTHN_TOKEN_SECRET` ou o nome em config), endpoints JSON em `/auth/webauthn/` implementam um **Relying Party** sem fornecedor obrigatório (biblioteca `webauthn` no PyPI) — [ADR 0033](adr/ADR-0033-webauthn-open-relying-party-json-endpoints.md) (EN). **Gate de sessão HTML (fase 1b):** com WebAuthn ligado e pelo menos uma passkey registrada, rotas do painel com prefixo de idioma exigem cookie de sessão assinado (exceto `help`, `about`, `login` GET). **RBAC opcional (fase 2, GitHub #86):** `api.rbac.enabled` com tier **Pro+** (`dashboard_rbac`) aplica papéis em rotas da API e HTML; use `webauthn_credentials.roles_json` (array JSON) ou `api.rbac.default_roles` / `api.rbac.api_key_roles` — veja [USAGE.pt_BR.md](USAGE.pt_BR.md) e o plano interno **`PLAN_DASHBOARD_REPORTS_ACCESS_CONTROL.md`** (EN; índice em `docs/README.md`, *Internal and reference*). As páginas **HTML** usam **prefixo de idioma** (ex.: `/en/`, `/pt-br/`); endpoints JSON permanecem sem prefixo — veja [USAGE.pt_BR.md](USAGE.pt_BR.md). Ambos os modos permitem marcar varreduras com informações opcionais de **tenant/customer** e **technician/operator**. **API key opcional** e **rate limiting** (veja [USAGE.pt_BR.md](USAGE.pt_BR.md)) protegem a API quando exposta. O dashboard web inclui **Help**, **About** (autor e licença) e cabeçalhos de segurança (veja [SECURITY.md](../SECURITY.md)). A aplicação funciona atrás de NAT, balanceadores de carga e proxies reversos (nginx, Traefik, Caddy); defina `X-Forwarded-Proto: https` quando o TLS for encerrado no proxy.

<a id="detection-stack-vs-generative-llms"></a>

## Pilha de detecção determinística vs LLMs generativos (postura do produto)

**“IA” não é um bloco único.** **LLMs** generativos brilham em completar texto a partir de um *prompt*; o marketing costuma vender isso como “entender seus dados”, mas a saída pode ser **não determinística** e incluir **alucinação** (texto plausível e falso). O Data Boar mantém de propósito o **motor entregue** em caminho **determinístico + supervisionado**: **regex** e padrões nomeados, checagens estruturais opcionais e **ML/DL** que só **pontuam evidência já presente** em colunas ou arquivos amostrados (com **`random_state` fixo** para confiança reprodutível — veja [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md)).

Isso favorece **auditabilidade**: a mesma config e os mesmos insumos geram a mesma **taxonomia de achados** e formatos de relatório que o DPO consegue comparar entre execuções. Recursos de inventário (**agregação de quasi-identificadores** e risco de **reidentificação**, **detecção de menores** — [MINOR_DETECTION.pt_BR.md](MINOR_DETECTION.pt_BR.md), **dicas de jurisdição / tensão** e enquadramento de **âncora operacional** — [JURISDICTION_COLLISION_HANDLING.pt_BR.md](JURISDICTION_COLLISION_HANDLING.pt_BR.md)) seguem o mesmo contrato: **metadados heurísticos**, não respostas generativas. LLMs podem aparecer **ao redor** do projeto (assistente no IDE, revisão de rascunho, ideias de teste); trate como **ferramenta de cockpit** com verificação humana — [docs/ops/LLM_AGENT_EDITING_CAUTION.pt_BR.md](ops/LLM_AGENT_EDITING_CAUTION.pt_BR.md) e as linhas **Google Gemini** / **Corporate-Entity-C** em [GLOSSARY.pt_BR.md](GLOSSARY.pt_BR.md). Enquadramento de conformidade: [COMPLIANCE_FRAMEWORKS.pt_BR.md](COMPLIANCE_FRAMEWORKS.pt_BR.md#detecção-determinística-vs-hype-de-llm-generativo).

**Contexto histórico (sem hype):** Do otimismo **simbólico** dos **anos 1950** aos **invernos da IA**, **sistemas especialistas** e **Lisp machines** nos **80**, a onda de **ML estatístico** nos **90–2000**, **deep learning** em **GPU** nos **2010** até os **LLMs** **transformer** **grandes** de hoje — cada onda teve **forças e modos de falha** diferentes. Linha do tempo curta e tabela “onde encaixa / limites” em [AI_EVOLUTION_PRIMER.pt_BR.md](primers/AI_EVOLUTION_PRIMER.pt_BR.md) ([EN](primers/AI_EVOLUTION_PRIMER.md)); explica por que **assistentes de voz** (fala + intenção + **LMs** menores + regras) **não** são a mesma categoria que **chat** de **escala fronteira**, e como isso alinha com a missão **evidência primeiro** do Data Boar.

## Requisitos e preparação do ambiente

- **Sistema operacional**: Ubuntu 24.04 LTS / Debian 13 (recomendado) ou Linux/macOS/Windows recente.
- **Python**: **≥3.12** suportado; **3.13 recomendado** localmente (bloqueante na CI). A imagem Docker publicada roda CPython 3.14 free-threaded (`python3.14t`).
- **Gerenciador de pacotes**: [uv](https://github.com/astral-sh/uv) (recomendado) ou `pip`.

### Versões menores do Python (desenvolvimento local vs imagem Docker)

- **Declarado:** `pyproject.toml` exige **Python ≥3.12**. A **CI** roda **pytest** em **3.12 e 3.13** (bloqueantes) e em **3.14t** (só sinal, não bloqueia) (veja `.github/workflows/ci.yml`).
- **Recomendado no host:** use **3.13** quando a distro empacotar (não é o intérprete da imagem do Docker Hub, que é 3.14t); **3.12** segue totalmente suportado.
- **Análise estática:** `sonar.python.version` em `sonar-project.properties` fica em **3.12** (valor único do analisador Python do Sonar — não é teto de runtime).
- **Dockerfile** constrói sobre **`python:3.14-slim`** e entrega uma imagem distroless com **CPython 3.14** free-threaded (`cp314t`), com o GIL ligado, salvo licença Enterprise; disciplina de bump e matriz: `docs/plans/PYTHON_UPGRADE_PLAYBOOK.pt_BR.md` (versão EN homóloga no mesmo diretório).

### Instalar Python e bibliotecas do sistema (exemplo Linux)

No Debian/Ubuntu:

```bash
sudo apt update
sudo apt install -y python3.13 python3.13-venv python3.13-dev build-essential \
  libpq-dev libssl-dev libffi-dev unixodbc-dev default-libmysqlclient-dev
```

- Em distros mais antigas **sem** **`python3.13`**, use **`python3.12`** / **`python3.12-venv`** / **`python3.12-dev`** (ainda na CI).
- Os pacotes **`python3.*[-dev]`** e **`build-essential`** são necessários para compilar alguns drivers (ex.: clientes de banco).
- `libpq-dev`, `unixodbc-dev` e cabeçalhos SSL/FFI ajudam ao usar PostgreSQL, SQL Server, Oracle ou outros drivers SQLAlchemy.
- `default-libmysqlclient-dev` fornece cabeçalhos/bibliotecas para **mysqlclient** (MySQL/MariaDB); omita se usar só **pymysql** e os wheels cobrirem sua plataforma.

**Laptop ThinkPad LAB-NODE-01 com LMDE 7 (Debian 13):** checklist completo (atualização, `ufw`, firmware `fwupd`, pacotes acima + opcionais Podman/Docker) — **[LMDE7_LAB-NODE-01_DEVELOPER_SETUP.pt_BR.md](ops/LMDE7_T14_DEVELOPER_SETUP.pt_BR.md)**.

**Outras distribuições Linux:** Para **RHEL/Fedora/AlmaLinux** (`dnf`), **Arch/Manjaro** (`pacman`), **Gentoo** (`emerge`), **Void** (`xbps`), **Alpine** (`apk`) e outros gerenciadores, veja **[OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](ops/OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md)** para nomes de pacotes específicos e notas de instalação. **illumos** (OpenIndiana, etc.) / legado **OpenSolaris** é só **exploratório** (Tier 4 na matriz EN).

No Windows:

- Instale **Python 3.13** (recomendado) ou qualquer **3.12+** em python.org e marque "Adicionar Python ao PATH".
- **WSL2:** muitos desenvolvedores **executam** **`uv sync`** / **`pytest`** dentro de uma distro **Linux** (Debian, Ubuntu…) para paridade com os docs de servidor; clone o repo no **sistema de arquivos Linux** dentro do WSL, não só em `/mnt/c/...`. Distros **extra** para matriz de compatibilidade: [WINDOWS_WSL_MULTI_DISTRO_LAB.pt_BR.md](ops/WINDOWS_WSL_MULTI_DISTRO_LAB.pt_BR.md).
- Instale ferramentas de cliente de banco conforme necessário (ex.: Oracle Instant Client, driver ODBC do SQL Server) seguindo a documentação do fabricante.

### Instalar uv

O `uv` é um gerenciador rápido de pacotes/dependências Python:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh          # Linux/macOS
py -m pip install uv                                    # Windows (alternativa se não usar o instalador)
```

Após a instalação, verifique se o `uv` está no seu `PATH`:

```bash
uv --version
```

Você pode sempre usar `pip` + virtualenv se preferir.

## Instalar a aplicação

```bash
# Com uv (recomendado) – cria virtualenv e instala dependências
uv sync

# Ou com pip (dentro de um virtualenv ativado)
pip install -e .
```

Pelo PyPI, sem clone: `pipx install data-boar` (ou `pip install data-boar` dentro de um virtualenv).

<!-- extras-quick:begin -->

**Vai varrer um banco, um compartilhamento ou um formato especial? Acrescente o extra** ([catálogo completo](PACKAGING_EXTRAS.pt_BR.md)):

| Você varre | Extra |
|---|---|
| PostgreSQL | `postgres` |
| MySQL | `mysql` |
| SQL Server | `mssql` |
| Compartilhamentos de rede (SMB/CIFS, WebDAV) | `shares` |
| Arquivos `.7z` | `compressed` |
| Texto em imagens (OCR; instale também o programa `tesseract`) | `richmedia` |

`pipx install "data-boar[postgres,shares]"` · já instalado: `pipx inject data-boar "data-boar[postgres]"`

<!-- extras-quick:end -->

### Tab completion no Bash (opcional)

Depois do `uv sync`, você pode ativar o completion dos oito scripts publicados (`data-boar`, `data-boar-report` e os atalhos de formato). Carregue o script versionado do clone (ajuste o caminho):

```bash
source /caminho/para/data-boar/scripts/bash-completion/data-boar.bash
```

O inventário e os testes anti-drift estão em `cli/bash_completion_inventory.py` e `tests/test_bash_completion_inventory.py` (#1952; complementa o anti-drift CLI↔docs do #1448). Isso não substitui `docs/data_boar.1` / `docs/data_boar.5` nem o fluxo de instalação com `uv sync` acima.

### `[noavx]` / x86-64-v1 (pip / pipx)

**`[noavx]` não é extra do PyPI.** Em hosts sem SSE4.2, POPCNT ou AVX, o numpy do PyPI dá **SIGILL**. Restaure **ML de verdade** com o wheelhouse verificado ([#929](https://github.com/DataBoar/data-boar/issues/929)): tag `wheelhouse-x86-64-v1-2026-07-29`, dois passos `gh release download` e `pip install --no-index --find-links` (ou `pipx runpip`). Receita: [TROUBLESHOOTING.pt_BR.md](TROUBLESHOOTING.pt_BR.md) *x86-64-v1 / wheelhouse*. O pre-flight evita o crash; **não** substitui essa instalação.

### Haiku (R1/beta6, x86_64)

> ⚠️ **Release beta — Haiku OS não é produção.** Data Boar funciona no Haiku R1/beta6, mas o próprio OS é uma release beta. Use apenas em ambientes de teste, avaliação, ou desenvolvimento.

O **Data Boar** é compatível com **Haiku OS** (R1/beta6 x86_64) via wheelhouse dedicado. Haiku publica wheels Python 3.14 e fornece pacotes pré-construídos para dependências essenciais.

**Importante:** A validação "sem compilação" foi realizada na mesma VM onde os wheels foram compilados. Ela prova que o pip resolve, mas **não testa uma instalação Haiku limpa**. Outro agente deve validar numa VM Haiku limpa em outra sessão.

#### Requisitos do sistema (HaikuPorts)

Instale esses pacotes no Haiku:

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

```bash
pkgman install python3_14 python3_14_dev cmake ninja meson \
  rust_bin libffi_devel openssl3_devel libsqlite3_dev \
  openblas lapack gfortran omp \
  hpkg_numpy
```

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

# Download dos wheels (o wheelhouse real será publicado na URL do operador)
pip install --no-index --find-links ~/haiku-wheelhouse data-boar

# Instalar dependências, inclusive pandas, com --no-build-isolation
pip install --no-index --find-links ~/haiku-wheelhouse pandas --no-build-isolation
```

**Pacotes disponíveis no wheelhouse Haiku:**
- Pacotes Python: `data-boar`, `numpy`, `pandas`, `scikit-learn`, `scipy`, `matplotlib`, `pillow`, `cffi`, `cryptography`, `contourpy`, `greenlet`, `kiwisolver`, `lxml`, `markupsafe`, `pyyaml`, `regex`, `rpds-py`, `hypothesis`, `maturin`, `pydantic-core`, `odfpy`, `rapidfuzz`, `red_black_tree_mod`
- Ferramentas de build: `cython` (necessário para compilação do pandas)

#### Executar o demo

```bash
python main.py --demo
```

**Tag de plataforma:** `cp314-cp314-haiku_r1~beta6_x86_64`

#### Estado

**Todos os 23 wheels estão disponíveis** (71 MB, SHA256 conferido). A instalação funciona ponta a ponta: `pip install --only-binary=:all: --find-links <wheelhouse> data-boar` conclui em ~69s em um venv limpo.

**Nota de validação:** A validação "sem compilação" foi realizada na mesma VM onde os wheels foram compilados. Uma instalação Haiku limpa deve ser testada separadamente.

#### Armadilhas de build (sessões não-login)

Em sessões de shell não-login (SSH, tmux), essas variáveis podem estar ausentes e causar falhas de build:

- **`LIBRARY_PATH`**: Exporte para incluir os caminhos de biblioteca do sistema Haiku:

  ```bash
  export LIBRARY_PATH="/boot/system/lib:$LIBRARY_PATH"
  ```

- **`PYTHONPATH`**: Quando `meson` resolve o Python via `/bin/python3.14`, pode não ver o `Cython` do venv:

  ```bash
  export PYTHONPATH="$(pwd)/venv/lib/python3.14/site-packages:$PYTHONPATH"
  ```

### Homebrew (macOS)

Tap próprio (não é homebrew-core). Python do host via Homebrew; o pip instala o sdist do PyPI — **sem** payload de CPython embarcado:

```bash
brew tap DataBoar/databoar
brew install data-boar
data-boar --demo
```

A fórmula usa o `python@3.13` do Homebrew e compila o `cbor2` a partir do código-fonte; por isso o Homebrew também instala o `rust` como dependência de build, e a primeira instalação demora mais. Os extras não vêm incluídos; acrescente-os com o pip da própria fórmula:

```bash
"$(brew --prefix data-boar)/libexec/bin/pip" install "data-boar[sql-community]"
```

Notas do operador (audit, extras, bump da fórmula, armadilhas pip vs `std_pip_args`): [ops/HOMEBREW_TAP.pt_BR.md](ops/HOMEBREW_TAP.pt_BR.md) ([EN](ops/HOMEBREW_TAP.md)).

### Executando a aplicação com uv

O `uv` também pode executar a aplicação diretamente com todas as dependências:

```bash
# Varredura CLI única
uv run python main.py --config config.yaml

# Só validar config (mesmo carregador de varreduras/API; sai 0 se OK)
uv run python main.py --config config.yaml --validate-config
uv run python main.py --config config.yaml --diff <session_a_uuid> <session_b_uuid>
uv run python main.py --config config.yaml --diff <session_a_uuid> <session_b_uuid> --fail-on-new-high
uv run python main.py --config config.yaml --export-dsar <session_uuid>
uv run python main.py --config config.yaml --export-dsar <session_uuid> --dsar-output dsar_export.json
uv run python main.py --config config.yaml --export-ropa <session_uuid> --ropa-output ./ropa
uv run python main.py --config config.yaml --export-sarif <session_uuid> --sarif-output findings.sarif

# Iniciar o servidor da API (texto plano explícito; veja o gate de transporte em "API REST")
uv run python main.py --config config.yaml --web --allow-insecure-http --port 8088
```

Suporte opcional NoSQL (MongoDB, Redis):

```bash
uv pip install -e ".[nosql]"
# ou: pip install -e ".[nosql]"
```

## Configuração

Use um único arquivo de configuração em **YAML** ou **JSON**. A API carrega a partir de `CONFIG_PATH` ou `config.yaml` no diretório de trabalho. **Primeira execução / avaliação:** veja **[docs/samples/README.pt_BR.md](samples/README.pt_BR.md)** ([EN](samples/README.md)) para o mapa numa página; copie **[deploy/samples/config.starter-lgpd-eval.yaml](../deploy/samples/config.starter-lgpd-eval.yaml)** (*starter* com caminhos fictícios e blocos opcionais comentados) ou o mínimo **[deploy/config.example.yaml](../deploy/config.example.yaml)** (orientado a contêiner); o formato JSON legado está em **[config/README.pt_BR.md](../config/README.pt_BR.md)**. Para **destinos e credenciais** detalhados (bancos, sistemas de arquivos, APIs com basic/bearer/OAuth2 e conteúdo compartilhado), veja **[USAGE.pt_BR.md](USAGE.pt_BR.md)**. Para uso **multilíngue e multirregional** (encoding, amostras de conformidade por região), veja [USAGE – Encoding de arquivos](USAGE.pt_BR.md#file-encoding-config-and-pattern-files) e [COMPLIANCE_FRAMEWORKS](COMPLIANCE_FRAMEWORKS.pt_BR.md#operação-multilíngue-multi-encoding-e-multirregional). Exemplo `config.yaml`:

```yaml
targets:

- name: "Producao_Postgres"

  type: database
  driver: postgresql+psycopg2
  host: 10.0.0.50
  port: 5432
  user: audit_user
  pass: secure_password
  database: customers_db

- name: "Documentos_LGPD"

  type: filesystem
  path: /home/user/Documents/LGPD
  recursive: true

file_scan:
  extensions: [.txt, .csv, .pdf, .docx, .xlsx]
  recursive: true
  scan_sqlite_as_db: true   # open .sqlite/.db files as DBs and scan tables/columns
  sample_limit: 5
  # Opcional: varrer dentro de arquivos compactados (zip, tar, gz, bz2, xz, 7z, …)
  # Quando true, arquivos candidatos são abertos e membros internos com extensões suportadas
  # são varridos como arquivos normais. Isso pode aumentar bastante tempo de execução, I/O e uso
  # de espaço temporário; habilite só quando necessário e prefira escopo menor na primeira vez.
  scan_compressed: false
  # max_inner_size: faixa válida 1 MB–500 MB (padrão 10 MB); membros maiores são ignorados.
  # max_inner_size: 50_000_000   # limite opcional de bytes internos por arquivo compactado
  # compressed_extensions: [".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z"]
  # use_content_type: false   # magic bytes: recorte PDF + remapeamento rich media quando a extensão engana
  # scan_rich_media_metadata: false   # EXIF, mutagen, ffprobe (binários opcionais)
  # scan_image_ocr: false   # Tesseract via pytesseract + tesseract-ocr no sistema
  # ocr_lang: eng
  # ocr_max_dimension: 2000   # limitado entre 256 e 8000

report:
  output_dir: .

api:
  port: 8088

sqlite_path: audit_results.db
scan:
  max_workers: 1   # 1 = sequential; >1 = parallel
  # adaptive_rate_limit: true   # ARL opcional — veja USAGE.pt_BR.md §Limitação de taxa adaptativa
  # target_latency_ms: 200

# Optional: external pattern files (no code change)
ml_patterns_file: ml_patterns.yaml
regex_overrides_file: regex_overrides.yaml
```

O legado `config/config.json` com `databases` e `file_scan.directories` é normalizado automaticamente.

### Arquivo de padrões ML (opcional)

Lista YAML/JSON de `text` + `label` (sensitive / non_sensitive) para treinar ou estender o classificador:

```yaml

- text: "cpf"

  label: sensitive

- text: "system_log"

  label: non_sensitive
```

### Padrões aprendidos (opcional)

Ao final de cada execução (quando o relatório é gerado), o motor pode gravar **padrões aprendidos**: termos classificados como sensíveis nessa varredura, para você mesclar em `ml_patterns_file` na próxima execução. Isso melhora a detecção futura e limita falsos positivos (apenas sensibilidade HIGH por padrão, confiança mínima e exclusão de termos genéricos como `id`, `name`).

Habilite na config:

```yaml
learned_patterns:
  enabled: true
  output_file: learned_patterns.yaml
  min_sensitivity: HIGH      # or MEDIUM to also capture borderline cases
  min_confidence: 70
  min_term_length: 3
  require_pattern: true      # only learn when a pattern was actually detected
  append: true               # merge with existing file
  exclude_if_in_ml_patterns: true   # skip terms already in ml_patterns_file
```

**Mesclar nos padrões ML:** Copie ou mescle entradas de `learned_patterns.yaml` no seu `ml_patterns_file`. Cada entrada tem `text` e `label: sensitive`; opcionalmente `pattern_detected` e `norm_tag` ajudam na revisão. Use o mesmo formato do arquivo de padrões ML (lista de `text` + `label`). Após mesclar, a próxima execução usará o conjunto expandido no classificador.

### Substituições de regex (opcional)

Lista YAML/JSON de `name`, `pattern`, opcional `norm_tag`:

```yaml

- name: LGPD_CPF

  pattern: "\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"
  norm_tag: "LGPD Art. 5"
```

### Limitação de taxa e segurança (opcional)

Para evitar sobrecarga acidental (várias varreduras seguidas ou muitas em paralelo quando chamado via API/dashboard), você pode habilitar um bloco `rate_limit` na config principal:

```yaml
rate_limit:
  enabled: true
  max_concurrent_scans: 1
  min_interval_seconds: 0
  grace_for_running_status: 0
```

**Limitação de taxa adaptativa (ARL):** `scan.adaptive_rate_limit: true` (padrão **false**) ajusta workers efetivos a partir da latência por alvo no engine de produção. Veja [USAGE.pt_BR.md](USAGE.pt_BR.md) § *Limitação de taxa adaptativa (ARL)* e interação com o teto de licença (#551).

**Progresso ao vivo (#1328):** com `scan.progress` true (padrão), stderr mostra `target X/Y · table N/M · ~Z% · ETA` em scans SQL longos. Totais vêm da discovery do conector — não são chutados. CLI: `--progress` / `--no-progress`. Veja [USAGE.pt_BR.md](USAGE.pt_BR.md) § *Progresso ao vivo do scan*.

**Latência de banco remoto:** scans cross-region (ex.: Brasil → RDS `us-east-1`) costumam ser limitados por **RTT** — CPU baixa no servidor com scan longo indica espera de rede, não GIL. Co-localize quando possível. `scan.max_workers` ainda paraleliza **targets**; alvos SQL SQLAlchemy também ganham um pool **por tabela** dentro desse orçamento ([#1322](https://github.com/DataBoar/data-boar/issues/1322) — Snowflake de fora; ARL e `inter_query_delay_ms` mantêm tabelas seriais). Alvos `filesystem` e `nfs` ganham pool de arquivos do mesmo jeito ([#1820](https://github.com/DataBoar/data-boar/issues/1820)). Veja [USAGE.pt_BR.md](USAGE.pt_BR.md) e [TROUBLESHOOTING_CONNECTIVITY.pt_BR.md](TROUBLESHOOTING_CONNECTIVITY.pt_BR.md).

Quando `enabled` é true, os endpoints da API que iniciam varreduras (`POST /scan`, `/start`, `/scan_database`) podem responder com **HTTP 429** e um payload JSON descrevendo o motivo (ex.: muitas varreduras em execução ou intervalo mínimo não decorrido). A CLI apenas imprime avisos com a mesma lógica, então scripts existentes continuam funcionando. Veja [USAGE.md](USAGE.md) e [data_boar.5](data_boar.5) para detalhes e exemplos completos de configuração.

## Executar

### CLI (auditoria única)

```bash
# Execução mínima com opções padrão
python main.py --config config.yaml

# Alterar porta de relatório/API via config (sem --web aqui; modo único ignora --port)
python main.py --config config_prod.yaml

# Marcar execução com tenant/customer e technician/operator
python main.py --config config.yaml --tenant "Acme Corp" --technician "Alice V."

# Relatório gravado em report.output_dir, ex.: Relatorio_Auditoria_<session_id>.xlsx
```

### API REST (porta padrão 8088)

```bash
# Iniciar API na porta padrão 8088 (texto plano é aceite explícito — veja o gate abaixo)
python main.py --config config.yaml --web --allow-insecure-http

# Iniciar API em porta customizada
python main.py --config config.yaml --web --allow-insecure-http --port 9090

# TLS em vez de texto plano (recomendado fora do loopback)
python main.py --config config.yaml --web --https-cert-file server.crt --https-key-file server.key --port 8088
```

**Gate de transporte:** `main.py --web` exige **ou** HTTPS (`--https-cert-file` / `--https-key-file`, ou o bloco `api` na config) **ou** o aceite explícito `--allow-insecure-http` (apenas loopback / laboratório). Caso contrário, termina com código **2** e erro no stderr — então um `--web` copiado-e-colado **sem** essa flag falha antes de qualquer varredura. Espelha [USAGE.pt_BR.md](USAGE.pt_BR.md#servidor-api---web).

```bash
# Não recomendado para adoção: ignora o gate de transporte do main.py E o
# configure_dashboard_transport, então GET /status reporta mode: not_configured.
uvicorn api.routes:app --host 0.0.0.0 --port 8088
```

## Argumentos da CLI (referência)

**A referência completa e autoritativa da CLI (todas as flags — `--config`, `--web`, `--host`, `--port`, `--https-cert-file` / `--https-key-file`, `--allow-insecure-http`, `--validate-config`, `--diff`, `--fail-on-new-high`, `--export-dsar` / `--dsar-output`, `--export-audit-trail`, `--scan-compressed`, `--content-type-check`, `--scan-stego`, `--jurisdiction-hint`, `--validate-crypto`, `--reset-data`, `--tenant`, `--technician`, …) está em [USAGE.pt_BR.md §1 — Interface de linha de comando](USAGE.pt_BR.md#1-interface-de-linha-de-comando-cli).** É a única fonte de verdade (mantida em sincronia com `main.py`); este guia não duplica uma cópia parcial. A lista viva é sempre `uv run python main.py --help`.

Orientação rápida para as mais comuns:

- `--config PATH` — config YAML/JSON (padrão `config.yaml`). Usada por CLI **e** API.
- `--web` — sobe a API REST / dashboard em vez da varredura única (precisa do gate de transporte acima: `--allow-insecure-http` ou TLS).
- `--port N` / `--host HOST` — bind do `--web` (padrão `127.0.0.1:8088`; `--host 0.0.0.0` só com controles de rede).
- `--validate-config` — pré-voo dos alvos, sem varredura (exit 0 se OK).
- `--reset-data` — **perigoso**: apaga sessões/achados/relatórios do SQLite; **preserva** `data_wipe_log` (auditoria append-only de operações de wipe) e `notification_send_log` (auditoria append-only de notificações do operador, ADR-0037). Operações de wipe são auditadas em `data_wipe_log`.

Ao usar a API (`--web`), o servidor carrega a config de **`CONFIG_PATH`** (variável de ambiente) ou `config.yaml` no diretório de trabalho se `--config` não for informado na CLI.

**Dashboard web:** Com o servidor em execução, abra <http://localhost:8088/en/> (ou `/pt-br/`) para um dashboard simples: status da varredura, quantidade/qualidade dos dados descobertos (achados DB/FS, falhas), **gráfico de progresso ao longo do tempo** (total de achados e score de risco por sessão), campos opcionais para **tenant/customer** e **technician/operator** antes de iniciar uma varredura, sessões recentes (incluindo colunas tenant/technician) e links para **Reports** (lista e download) e **Configuration** (editar YAML no navegador). O `/` sem prefixo redireciona para o locale negociado (cookie, `Accept-Language`, config). O relatório baixa de duas formas: pelos endpoints da API acima (`/report`, `/reports/{session_id}`) **e** pelo botão **Download** na página **Reports** — para um passo a passo não técnico (abrir `/en/` → preencher tenant/technician → **Start scan** → **Reports** → **Download**), veja [USAGE.pt_BR.md — Painel web](USAGE.pt_BR.md#urls-principais).

**Chave de API e cookie WebAuthn (#2078, #2079):** `api.auth_failure_throttle` limita falhas de autenticação por endereço de cliente (padrão 5 a cada 60 segundos) e registra cada **401** e **429** sem a chave. `api.trusted_proxy_cidrs` fica desligado até ser definido. O cookie de sessão WebAuthn dura 12 horas, usa `SameSite=Strict`, e mutações por cookie precisam coincidir com `api.webauthn.origin` ou enviar `Sec-Fetch-Site: same-origin`. O logout invalida todas as sessões daquele usuário. Veja [SECURITY.pt_BR.md](SECURITY.pt_BR.md) e [USAGE.pt_BR.md](USAGE.pt_BR.md).

## Rotas da API (resumo)

| Método   | Endpoint                            | Descrição                                                                                                                                                       |
| -------- | ----------                          | -------------                                                                                                                                                   |
| `GET`    | `/health`                           | JSON de liveness/readiness para orquestradores; **sem** `require_api_key` (ver [SECURITY.md](SECURITY.md)).                                                   |
| `GET`    | `/about/json`                       | Nome, versão, autor e licença em JSON para consumidores da API.                                                                                                |
| `POST`   | `/scan` ou `/start`                 | Inicia auditoria completa em segundo plano; retorna `session_id`. Corpo JSON opcional: `tenant`, `technician`, `scan_compressed`, `content_type_check`, `scan_for_stego`, `jurisdiction_hint`, `validate_crypto`, `scheduled` (Pro+). Detalhes: [USAGE.pt_BR.md](USAGE.pt_BR.md). |
| `POST`   | `/scan_database`                    | Varredura pontual de um banco (corpo JSON); retorna `session_id`                                                                                                |
| `POST`   | `/scan-text`                        | Só classes e contagens. Desligado por padrão: exige `api.scan_text: true` (senão **404**). **413** acima de 10 MB, **429** acima de `rate_limit.scan_text_per_minute` (30). |
| `POST`   | `/scan_pdf`                         | Gate de licença Pro+ do PDF executivo: **202** ou **403**. Ainda não gera PDF. |
| `GET`    | `/status`                           | `running`, `current_session_id`, `findings_count`                                                                                                               |
| `GET`    | `/findings`                         | Sessão mais recente: lista JSON unificada de achados BD + filesystem (`source_type`, `norm_tag`, caminhos/colunas, etc.).                                         |
| `GET`    | `/findings/csv`                     | Sessão mais recente: CSV UTF-8. Células string que começam com `= + - @` ou TAB/CR recebem `'` (`excel_sanitize_cell`, CWE-1236 / #1723). O JSON `/findings` não recebe prefixo de fórmula. |
| `GET`    | `/findings/{session_id}`            | Mesmo esquema JSON para uma sessão específica.                                                                                                                  |
| `GET`    | `/findings/{session_id}/csv`        | CSV em anexo para essa sessão (mesma sanitização de células que `/findings/csv`).                                                                                                                                  |
| `GET`    | `/report`                           | Download do relatório Excel **último gerado**                                                                                                                   |
| `GET`    | `/heatmap`                          | Download do heatmap PNG **último gerado** (heatmap de sensibilidade/risco da sessão mais recente)                                                               |
| `GET`    | `/list`                             | Lista JSON de sessões anteriores (`tenant_name`, `technician_name`, contagens, status). Query: `sort=date_desc` (padrão) ou `sort=date_asc`. O `/reports` sem prefixo de idioma **redireciona** para a lista HTML do dashboard (`/{locale}/reports`), não para esta API JSON. |
| `GET`    | `/reports/{session_id}`             | Regenera e baixa o relatório dessa sessão                                                                                                                       |
| `GET`    | `/heatmap/{session_id}`             | Regenera relatório (se necessário) e baixa o heatmap PNG dessa sessão                                                                                           |
| `PATCH`  | `/sessions/{session_id}`            | Define ou limpa o nome tenant/customer de uma sessão existente. Corpo: `{ "tenant": "..." }`.                                                                   |
| `PATCH`  | `/sessions/{session_id}/technician` | Define ou limpa o nome technician/operator de uma sessão existente. Corpo: `{ "technician": "..." }`.                                                           |
| `GET`    | `/logs`                             | Download do `audit_*.log` mais recente no diretório de trabalho do servidor (texto puro).                                                                       |
| `GET`    | `/logs/{session_id}`                | Download do `audit_*.log` mais recente cujo conteúdo menciona esse `session_id`.                                                                                |

Para **implantação**, **uso da API web** (com exemplos de requisição/resposta), **configuração e credenciais** (bancos, sistemas de arquivos, APIs com basic/bearer/OAuth2 e conteúdo compartilhado) e **download de relatórios atuais e anteriores**, veja **[USAGE.md](USAGE.md)**.

## Bancos e drivers suportados

| Engine           | Driver (config)             | Extra opcional (`pip install "data-boar[…]"`) | Nota                                                                                                                                  |
| -----------      | --------------------------- | --------------------------------------------- | -------------------------                                                                                                             |
| PostgreSQL       | `postgresql+psycopg2`       | `postgres`                                    | psycopg2-binary                                                                                                                       |
| MySQL            | `mysql+pymysql`             | `mysql`                                       | pymysql (Python puro)                                                                                                                 |
| MariaDB          | `mariadb+mariadbconnector`  | `mariadb`                                     | MariaDB Connector/C (pacote `mariadb`)                                                                                              |
| SQLite           | `sqlite`                    | *(core — stdlib)*                             | database = path                                                                                                                       |
| SQL Server       | `mssql` / `mssql+pymssql`   | `mssql` (alias `mssql-pymssql`)               | pymssql                                                                                                                               |
| SQL Server (ODBC)| `mssql+pyodbc`              | `mssql-pyodbc`                                | pyodbc                                                                                                                                |
| Oracle (19+ RAC) | `oracle+oracledb`           | `oracle`                                      | oracledb (modo thin; sem Oracle Client). Na config `database` = nome do serviço (ex.: customers_db ou ORCL).                          |
| Snowflake        | `snowflake`                 | `bigdata`                                     | opcional: `uv pip install -e ".[bigdata]"`; config usa `account`, `user`, `pass`, `database`, `schema`, `warehouse`, opcional `role`. |
| MongoDB          | `mongodb`                   | `nosql`                                       | pymongo                                                                                                                               |
| Redis            | `redis`                     | `nosql`                                       | redis                                                                                                                                 |

Para MongoDB/Redis, adicione um alvo com `type: database` e `driver: mongodb` ou `redis` (host, port, database/password conforme necessário). Instale dependências opcionais: `uv pip install -e ".[nosql]"`. Sem o extra, esses conectores gravam **`scan_failures.reason=missing_optional_dependency`** (não **`unreachable`**). Para Snowflake, adicione um alvo com `type: database` e `driver: snowflake` e instale o extra `.[bigdata]`. Para **todos os motores SQL** em lab/Docker: `uv pip install -e ".[sql-all]"` ou `pip install "data-boar[sql-all]"`. Todos os extras, com dependência do sistema e licença: [catálogo de extras](PACKAGING_EXTRAS.pt_BR.md).

**Amostragem Redis (#1348 Part B):** `SCAN` até `file_scan.sample_limit` chaves (padrão do engine **5**). Os nomes nessa janela são varridos juntos como contexto compartilhado. Nomes LOW amostram pelo `TYPE` (`GET` / `HSCAN` / `LRANGE` / `SSCAN` / `ZRANGE` / `XRANGE`). Tipos não suportados gravam **`redis_value_not_sampled`** (contagens JSON), não `unreachable`. O teto de payload `value_sample_limit` é o padrão do construtor (**100**); **não há chave YAML**. Preview: 500 caracteres. Achados: `table_name="keys"`, `column_name=<chave>`. Loopback/RFC1918 ainda precisam de `allow_private_networks: true`. Ver [USAGE.pt_BR.md](USAGE.pt_BR.md) (*Redis*).

## Alvos REST/API e autenticação

Você pode varrer APIs HTTP(S) remotas em busca de dados pessoais ou sensíveis adicionando alvos com `type: api` ou `type: rest`. O conector chama os endpoints configurados (GET), interpreta JSON e aplica a mesma detecção de sensibilidade em nomes de campos e valores amostrados. A **autenticação** é configurável para usar credenciais estáticas, tokens bearer (ex.: negociados ou emitidos por um IdP) ou OAuth2 client credentials.

**Obrigatório:** `name`, `base_url` (ou `url`). **Opcional:** `paths` ou `endpoints` (lista de paths, ex.: `["/users", "/orders"]`), `discover_url` (GET retorna lista de paths a varrer), `timeout`, `headers` e um bloco `auth`.

**Guarda SSRF (#832):** `base_url`, `discover_url` e `auth.token_url` que resolvem para hosts link-local (metadados de nuvem `169.254.0.0/16`), loopback ou privados (RFC1918/ULA) são **rejeitados por padrão** — o alvo registra a falha e nenhuma requisição é enviada. Varrer infraestrutura interna é um caso de uso normal do Data Boar, então faça o opt-in por alvo com `allow_private_networks: true`. Esquemas que não sejam `http(s)` são sempre rejeitados. A mesma guarda vale para SharePoint (`site_url`), WebDAV (`base_url`) e Power BI (`auth.token_url` customizado).

**Allow-list de host de credencial (#1977 / #2006):** Em alvos **REST**, segredos do ambiente (`token_from_env`, `client_secret_from_env`, `client_secret: "${VAR}"` ou `pass_from_env` / `password_from_env` / `user_from_env`) ainda exigem **`auth.allowed_hosts`** no connect (#1977). Nomes em `token_from_env`, `client_secret_from_env`, `client_secret: "${VAR}"` e nomes `*_from_env` REST precisam começar com **`API_`**, **`REST_API_`** ou **`DATA_BOAR_`**. Nomes não-REST ficam como o operador já usa (#2164). O load padrão é compatível com 1.7.x: sem lista de hosts do operador e sem `allowed_hosts` no YAML para `*_from_env` não-REST. `DATA_BOAR_CREDENTIAL_STRICT=1` liga o gate fail-closed `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (vírgula, sem diferenciar maiúsculas, host sem porta; IPv6 entre colchetes); o `allowed_hosts` do YAML então só estreita essa lista, inclusive `findings_sink`. Opt-out de laboratório no modo estrito: `DATA_BOAR_CREDENTIAL_HOSTS_UNRESTRICTED=1` (env de processo, não YAML) registra um aviso e restaura o gate de host do YAML. Um nome reservado deste processo é recusado mesmo com prefixo permitido. Segredos inline usam os hosts já no mesmo alvo e não usam a lista do operador. Comparação é hostname exato (minúsculas); sem wildcard. A falha é `ValueError` (`#1977` na mensagem) antes de definir `Authorization`. Texto do operador: [USAGE.pt_BR.md](USAGE.pt_BR.md) (*Alvos: APIs*). Testes: `tests/test_rest_connector_pass_from_env_loader.py`.

**User-Agent HTTP(S) padrão de saída:** clientes de descoberta enviam **`DataBoar-Prospector/<versão>`** (mesma versão resolvida do pacote `data-boar` instalado — `core.about.get_http_user_agent()`). Use essa string em logs de WAF ou API gateway no destino para identificar o produto. Se o fornecedor exigir outro valor, defina **`User-Agent`** (chave case-insensitive) em `headers` no alvo; isso **substitui** o padrão em REST/API. Conectores SharePoint, Power BI e Dataverse aplicam o mesmo padrão. Veja [ADR 0034](adr/ADR-0034-outbound-http-user-agent-data-boar-prospector.md) (texto canônico em inglês).

### Tipos de auth

| Tipo              | Caso de uso                                                            | Config                                                                                                                                                      |
| ------            | ----------                                                             | --------                                                                                                                                                    |
| **basic**         | Usuário e senha estáticos                                              | `auth: { type: basic, username: "...", password: "..." }`                                                                                                   |
| **bearer**        | Token estático ou negociado (ex.: Kerberos/AD ou API key)              | `auth: { type: bearer, token: "..." }` ou `token_from_env: "API_TOKEN"` mais `allowed_hosts` quando o token vem do ambiente                                                                                  |
| **oauth2_client** | OAuth2 client credentials (máquina a máquina)                          | `auth: { type: oauth2_client, token_url: "<https://...",> client_id: "...", client_secret: "..." }` (ou `client_secret: "${API_OAUTH_SECRET}"` mais `allowed_hosts` para API e host do token) |
| **custom**        | Cabeçalhos customizados (ex.: `Authorization: Negotiate ...`, API key) | `auth: { type: custom, headers: { "Authorization": "Bearer ...", "X-API-Key": "..." } }`                                                                    |

Se você omitir `auth` mas definir `user`/`username` e `pass`/`password` no alvo, a auth **basic** é usada. `pass_from_env` nesse caminho ainda precisa de `allowed_hosts` e do prefixo de env REST (#2006).

## Exemplo de config (YAML) — API/REST

```yaml
targets:

- name: "Internal Users API"

  type: api
  base_url: "https://api.example.com"
  paths: ["/users", "/profiles"]
  auth:
    type: oauth2_client
    token_url: "https://auth.example.com/oauth/token"
    client_id: "audit-client"
    client_secret: "${API_OAUTH_SECRET}"
    scope: "read:users"
    allowed_hosts: ["api.example.com", "auth.example.com"]

- name: "Legacy API (basic)"

  type: rest
  base_url: "https://legacy.example.com"
  paths: ["/v1/contacts"]
  auth:
    type: basic
    username: "audit_user"
    password: "***"

- name: "API with bearer token (e.g. negotiated)"

  type: api
  base_url: "https://api.example.com"
  paths: ["/data"]
  auth:
    type: bearer
    token_from_env: "API_NEGOTIATED_TOKEN"   # prefixo API_ / REST_API_ / DATA_BOAR_
    allowed_hosts: ["api.example.com"]

- name: "API with custom header"

  type: api
  base_url: "https://api.example.com"
  paths: ["/export"]
  auth:
    type: custom
    headers:
      Authorization: "Bearer ..."
      X-Requested-By: "data-boar"
```

Achados de alvos de API aparecem na planilha **Application findings** com `file_name` no formato `GET /users | email` (endpoint e campo). HubSpot CRM usa a mesma planilha (`path` = tipo de objeto, `file_name` = propriedade). O projeto usa **httpx** (já é dependência) para HTTP; não é necessária instalação extra para o conector REST. Alvos de filesystem/share continuam em **Filesystem findings**; planilhas FS vazias são omitidas.

## Power BI e Power Apps (Dataverse)

Você pode varrer **Power BI** (datasets e tabelas) e **Power Apps / Dataverse** (entidades e colunas) como fontes de dados. Ambos usam **OAuth2 client credentials do Azure AD** (registro de app com client secret). Não é necessária instalação extra (httpx já é dependência).

**Host de login Microsoft (#2007):** Os conectores fazem POST do client secret só para **`https://login.microsoftonline.com`**. O template padrão de token já usa esse host. Um `auth.token_url` customizado precisa de **https**, desse hostname **exato** e **sem userinfo**. Outros hosts — inclusive logins de nuvem soberana Azure como `login.microsoftonline.us` — falham fechado (`ValueError` com `#2007` na mensagem) **antes** do POST. Isso é separado da allow-list REST `#1977`. Testes: `tests/test_powerbi_dataverse_http_surfaces.py`.

### Power BI

- **Tipo:** `powerbi`
- **Auth:** App Azure AD com permissões Power BI (`Dataset.Read.All` ou `Dataset.ReadWrite.All`). Habilite "Allow service principals to use Power BI APIs" no portal admin do Power BI se usar service principal.
- **Config:** `tenant_id`, `client_id`, `client_secret` (ou em `auth:`). Opcional: `workspace_ids` ou `group_ids` para limitar a workspaces específicos; omita para "My workspace" e todos os workspaces que o app pode ver.

O conector lista datasets e tabelas (push datasets expõem schema de tabela; para outros amostra via DAX), executa detecção de sensibilidade em nomes de colunas e valores amostrados e grava em **Database findings** (schema = nome do dataset, table = nome da tabela, column = coluna).

### Exemplo de config (YAML) — Power BI

```yaml
targets:

- name: "Power BI Compliance"

  type: powerbi
  tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
  client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
  client_secret: "${POWERBI_CLIENT_SECRET}"   # or literal
  # optional: limit to specific workspaces
  # workspace_ids: ["group-guid-1", "group-guid-2"]
```

### Power Apps / Dataverse

- **Tipo:** `dataverse` ou `powerapps`
- **Auth:** App Azure AD com permissão de aplicação ao Dataverse (ex.: "Common Data Service" / `user_impersonation` ou permissão de aplicação por ambiente). Consentimento de admin necessário.
- **Config:** `org_url` (ou `environment_url`), ex.: `<https://myorg.crm.dynamics.co>m`, mais `tenant_id`, `client_id`, `client_secret` (ou em `auth:`).

O conector lista entidades (tabelas), seus atributos, amostra linhas, executa detecção de sensibilidade e grava em **Database findings** (schema = nome lógico da entidade, table = entity set, column = atributo).

### Exemplo de config (YAML) — Dataverse

```yaml
targets:

- name: "Dataverse HR"

  type: dataverse
  org_url: "https://myorg.crm.dynamics.com"
  tenant_id: "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
  client_id: "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy"
  client_secret: "${DATAVERSE_CLIENT_SECRET}"
```

Use o mesmo `file_scan.sample_limit` (padrão 5) para controlar quantas linhas são amostradas por tabela/entidade no Power BI e Dataverse.

## SharePoint, WebDAV, SMB/CIFS e compartilhamentos NFS

Você pode varrer compartilhamentos de arquivos remotos por **FQDN ou IP** com credenciais na config. Instale dependências opcionais:
`uv pip install -e ".[shares]"`
(instala `smbprotocol`, `webdavclient3`, `requests_ntlm`).

| Tipo               | Host / URL                                                         | Credenciais                       | Notas                                                                       |
| ------             | ------------                                                       | -------------                     | --------                                                                    |
| **sharepoint**     | `site_url`: `<https://host/sites/sitenam>e`                        | `user`, `pass`; NTLM ou basic     | Só on-prem; path = pasta relativa ao servidor (ex.: `Shared Documents`) |
| **sharepoint_online** | hosts e allowlists do Microsoft Graph vêm do YAML; `root_folder` no OneDrive do usuário | device code (cliente público, sem segredo); `auth.client_id` no YAML | Delegado, Enterprise, sem o extra `shares`; Graph simulado no CI; prova OneDrive pessoal registrada em [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md); runbook [M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md](ops/M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md) |
| **webdav**         | `base_url`: `<https://host/pat>h`                                  | `user`, `pass`                    | Listagem e download recursivos                                              |
| **smb** / **cifs** | `host`: FQDN ou IP, `share`: nome do share, `path`: caminho dentro | `user`, `pass`, opcional `domain` | Porta 445 padrão                                                            |
| **nfs**            | `path`: **ponto de montagem local** (NFS deve estar montado antes) | —                                 | `host` / `export_path` apenas para relatório                                |

### Exemplo de config (YAML) — Compartilhamentos de arquivo

```yaml
targets:
  # SMB/CIFS (Windows ou Samba)
- name: "FileServer HR"

  type: smb
  host: "fileserver.company.local"   # or 10.0.0.10
  share: "HR"
  path: "Documents"
  user: "audit_user"
  pass: "***"
  domain: "COMPANY"                 # optional
  port: 445
  recursive: true

  # WebDAV
- name: "WebDAV Storage"

  type: webdav
  base_url: "https://webdav.company.com/dav"
  user: "audit"
  pass: "***"
  path: "archive"
  recursive: true
  verify_ssl: true

  # SharePoint (só on-prem; NTLM ou basic)
- name: "SharePoint HR"

  type: sharepoint
  site_url: "https://sharepoint.company.com/sites/hr"
  path: "Shared Documents"
  user: "audit@company.com"
  pass: "***"

  # NFS (path = ponto de montagem local; monte o NFS antes)
- name: "NFS Export"

  type: nfs
  host: "nfs.company.local"
  export_path: "/export/data"
  path: "/mnt/nfs_data"             # local mount point
```

No **sharepoint** (on-prem), três chaves opcionais do alvo limitam cada requisição:

- `connect_timeout_seconds` e `read_timeout_seconds`: o padrão vem do `timeouts` global (25 e 90 segundos).
- `max_file_bytes`: maior arquivo a baixar, em bytes; padrão de 2 GiB (`2147483648`). Um arquivo maior não é varrido e fica registrado como falha de varredura `skipped`.

Todos os tipos de share usam as mesmas configurações **file_scan** (extensions, recursive, scan_sqlite_as_db, sample_limit) da config. Os achados aparecem na planilha **Filesystem findings**.

Com `file_scan.use_content_type: true`, os conectores de **compartilhamento** usam o mesmo helper que o filesystem. **Disfarce simples** aqui é quando a **extensão do nome** não bate com o **formato real** (ex.: bytes de PDF atrás de `.txt` ou de extensão **não textual** como `.mp3`). Quem só segue a extensão erra; os *magic bytes* ainda mostram `%PDF-...` ou assinatura de mídia rica — daí PDFs seguem o fluxo de PDF na extração e **imagem/áudio/vídeo** com extensão enganosa são remapeados pela mesma tabela. `scan_rich_media_metadata` / `scan_image_ocr` valem para SMB, WebDAV e SharePoint (e dentro de arquivos compactados quando o membro interno for elegível). Continua **opt-in**; com o flag desligado, a escolha de tipo segue a extensão (salvo inclusão explícita de extensões rich media quando esses flags ampliam o conjunto).

Para **uma única execução** sem alterar o config gravado: CLI **`--content-type-check`**, ou **`POST /scan`** / **`POST /start`** com **`content_type_check: true`**, ou a caixa no dashboard (mesma ideia que **`--scan-compressed`** / **`scan_compressed`** para arquivos compactados).

## Armazenamento de objetos (classe S3 e Azure Blob)

<a id="armazenamento-de-objetos-classe-s3"></a>

Leitura somente (**listagem** no estilo ListObjectsV2 + **GET** de objeto) em **um bucket**, depois o mesmo pipeline **`file_scan`** dos shares (extensões, compactados, SQLite como banco, mídia rica opcional). Tier **Enterprise** (`connector_s3_object_storage`, `connector_s3_compatible` e `connector_azure_blob` na licença). Implementação: `connectors/object_storage_connector.py` (camada comum) + registro em `connectors/object_storage_driver.py`; drivers embutidos `s3` e `s3_compatible` em `connectors/object_storage_s3.py` com `s3_addressing.py` / `s3_sigv4.py` (**sem** extra `.[cloud]` / `botocore`), e `azure_blob` em `connectors/object_storage_azure.py`.

| Driver | Destino | Credenciais | Notas |
| ------ | ------- | ----------- | ----- |
| **s3** | Endpoint AWS virtual-hosted para `bucket` + `region` | Só `auth.*_from_env` (ver [#1977](https://github.com/DataBoar/data-boar/issues/1977)) | Sem `endpoint_url` / `addressing_style` neste driver |
| **s3_compatible** | `endpoint_url` (HTTPS, um host) | Mesmo padrão de env | `addressing_style` `path` (padrão) ou `virtual`; `allow_private_networks` para lab |

**Contrato de rede:** um peer HTTPS fixado por alvo; DNS validado via `url_guard` compartilhado; **redirects nunca são seguidos**. Falhas e inventário usam frases fixas (sem texto do corpo do servidor nos achados). **Limites:** `max_objects`, `max_download_bytes`, `max_object_bytes`, timeouts de conexão/leitura; cada um pode ser `unlimited` de forma explícita (auditado). Varreduras parciais registram motivos em **Target coverage** no Excel (`report/generator.py`).

**Situação.** Testes de aceitação e de driver usam **`tests/s3_fake.py`** (S3 simulado). Prova do operador contra **SeaweedFS 4.54** (Podman, TLS) em [object_storage_seaweedfs_2306_5_2026-11-20.pt_BR.md](ops/evidence/object_storage_seaweedfs_2306_5_2026-11-20.pt_BR.md). Amazon S3: prova do operador contra o serviço real em **2026-11-25** (sessão `882f4d7642da_20261125_172825`, ver [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)) com usuário IAM somente leitura. MinIO e Garage: prova local em **2027-01-01** ([evidência](ops/evidence/object_storage_minio_garage_2519_2027-01-01.pt_BR.md)). R2: **não testado contra o serviço real** (compatíveis por desenho; prova no appliance do fornecedor fica com o operador). Desenho: `docs/desenho/2306.md`. Exemplos YAML: [USAGE.pt_BR.md](USAGE.pt_BR.md). Um gateway S3 do JuiceFS ce-v1.4.2 (Podman, HTTP sem TLS em loopback) também foi lido em **2026-12-12** com um CSV sintético, e as duas recusas sem as flags de liberação foram confirmadas ([#2519](https://github.com/DataBoar/data-boar/issues/2519)).

#### Azure Blob Storage (`driver: azure_blob`, Enterprise)

Listagem (List Blobs) e download (Get Blob), somente leitura, de um container, com o mesmo pipeline `file_scan`, os mesmos limites e o mesmo relatório de **Target coverage** dos drivers S3. Um blob apagado ou arquivado durante a varredura é registrado como falha, e os outros blobs seguem.

| Chave | Significado |
| --- | --- |
| `account_name` | Conta de armazenamento (3 a 24 letras minúsculas ou dígitos); faz parte do hostname público, não é segredo |
| `container_name` | Container a ler |
| `prefix` | Opcional; defina quando o SAS ou o escopo de listagem exigir |
| `endpoint_suffix` | Opcional, lista fechada: `core.windows.net` (padrão), `core.usgovcloudapi.net`, `core.chinacloudapi.cn` |
| `auth.sas_token_from_env` | Nome da variável de ambiente com o SAS do container |

**Credencial:** SAS de container só com leitura e listagem (`sp=rl`, `sr=c`), somente HTTPS (`spr=https`), com data de expiração. Entra ID ainda não é suportado ([#2368](https://github.com/DataBoar/data-boar/issues/2368)). Shared Key (`account_key_from_env`) não foi verificada contra a Azure ([#2369](https://github.com/DataBoar/data-boar/issues/2369)).

**Situação:** testado contra o Azure Blob Storage real em **2026-11-25** (sessão `882f4d7642da_20261125_172825`, ver [#2312](https://github.com/DataBoar/data-boar/issues/2312#issuecomment-7177171006)), só com dados sintéticos, usando SAS de container. Os sufixos de nuvens soberanas são aceitos na configuração; não há teste registrado contra elas. Valide na sua conta antes de produção. Exemplo YAML: [USAGE.pt_BR.md](USAGE.pt_BR.md).

**Validação de criptografia forte / controles (`scan.validate_crypto`, `--validate-crypto`):** Flag opt-in (desligada por padrão). Quando ativa via config, CLI, caixa no dashboard ou corpo da API **`validate_crypto: true`**, o motor liga a validação de criptografia forte nessa execução (CLI / API / dashboard sobrescrevem o config). Quando off ou ausente, esse caminho é ignorado — sem mudança de comportamento. **Fase 2 + Fase 3:** conectores honram opções de transporte e fazem probe; SQL/Mongo/Redis também aplicam inferência Fase 3 por padrão de nome (contagem por categoria em **`inferred_controls_summary`** — heurística; exige revisão humana). Grava **`crypto_controls_audit`**; planilha Excel **Crypto & controls** (detalhes allowlisted — sem segredos, tokens, URLs ou listas de identificadores). Ver [USAGE.pt_BR.md](USAGE.pt_BR.md) e [USAGE.md](USAGE.md) (*Strong crypto / controls*).

## Datadog Logs (`type: datadog`, Enterprise)

Conector somente leitura para a API Logs v2 do Datadog (`connectors/datadog_connector.py`). Lê apenas o campo `message` dos eventos que atendem a `query` na janela de tempo configurada, em até 5 páginas, e só aceita hosts oficiais da API do Datadog. As chaves vêm de variáveis de ambiente nomeadas no config; chaves inline são recusadas. **Não testado contra o serviço Datadog real:** a suíte de testes usa uma API simulada. Configuração, limites e o que não é lido: [USAGE.pt_BR.md](USAGE.pt_BR.md#alvos-datadog-logs-somente-leitura).

## Microsoft 365 via Graph

**Situação (leia primeiro).** O leitor `sharepoint_online` roda em modo **delegado**; o modo app-only dele e o leitor de e-mail `exchange_online`, descritos abaixo, não foram validados em tenant real. Testes automatizados usam Graph **simulado**. A prova com conta real (Fase 0, [#2260](https://github.com/DataBoar/data-boar/issues/2260)) em **OneDrive pessoal** pelo conector está registrada em [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](ops/evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md). Bibliotecas **SharePoint Online** e tenants de **trabalho ou escola** **não** estão validadas aqui. Runbook do operador: [M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md](ops/M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md). Piloto do admin do cliente: [M365_GRAPH_CUSTOMER_PILOT.pt_BR.md](ops/M365_GRAPH_CUSTOMER_PILOT.pt_BR.md). Chaves de configuração: [USAGE.pt_BR.md](USAGE.pt_BR.md).

### Registro do aplicativo no Microsoft Entra

O leitor precisa de um **registro de aplicativo**. O ID do aplicativo (cliente) vai em `auth.client_id` do YAML do alvo (não é segredo; guarde o arquivo do cliente fora de qualquer repositório). Em qualquer documento ou chamado, só placeholders: `<APP_CLIENT_ID>`, `<TENANT_ID>`, `user@example.com`.

| Configuração | Valor | Referência da Microsoft |
| --- | --- | --- |
| Tipos de conta | **Somente contas pessoais da Microsoft** para o OneDrive pessoal da Fase 0 (`tenant: consumers`). Para o tenant de um cliente: um aplicativo registrado **naquele** tenant ("somente este diretório organizacional", `tenant: <TENANT_ID>`), ou um aplicativo multitenant ("qualquer diretório do Microsoft Entra e contas pessoais da Microsoft") hospedado pelo fornecedor. Nenhuma das variantes de cliente foi validada. | [Tipos de conta suportados](https://learn.microsoft.com/en-us/entra/identity-platform/supported-accounts-validation) |
| Cliente público | **Permitir fluxos de cliente público ("Allow public client flows") = Sim** (Autenticação, Configurações avançadas). O device code é um fluxo de cliente público; o leitor nunca envia client secret. | [Registro de app desktop](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration) |
| Permissões de API | Microsoft Graph, **delegada**: `Files.Read`. O `offline_access` é pedido na entrada para obter um refresh token. Remova `User.Read` se o portal acrescentar. Nenhuma permissão de aplicativo. | [Referência de permissões do Graph](https://learn.microsoft.com/en-us/graph/permissions-reference) |
| Segredos e certificados | **Nenhum.** | — |
| URI de redirecionamento | Nenhuma para o device code (a Fase 0 confirma; [H]). | [Fluxo de device code](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code) |

`Files.Read` permite "ler os arquivos do usuário que entrou" e também dá acesso aos arquivos compartilhados com esse usuário ([referência de permissões](https://learn.microsoft.com/en-us/graph/permissions-reference)). Ou seja, o token consegue ler o **drive inteiro**; quem restringe a varredura ao `root_folder` é o leitor, não o token (ele anda pelos ids dos itens abaixo da pasta resolvida e ignora atalhos para outros drives).

### Chaves de configuração e nuvens soberanas

O leitor **não tem host da Microsoft, versão da API, escopo nem tenant embutidos**, nem default para nenhuma chave: tudo vem do YAML do alvo, e chave ausente falha fechada com `config_error` citando a chave. O exemplo completo e as mensagens de erro estão no [USAGE.pt_BR.md](USAGE.pt_BR.md). As chaves que mudam entre as nuvens da Microsoft:

| Chave | Nuvem global | Observações |
| --- | --- | --- |
| `auth.login_host` | `login.microsoftonline.com` | aprovado pela lista do operador `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` no modo estrito, não pelo YAML |
| `graph.base_url` | `https://graph.microsoft.com/v1.0` | host aprovado como o de login; o `@odata.nextLink` precisa ficar nesse host e caminho |
| `auth.scopes` | `https://graph.microsoft.com/Files.Read offline_access` | só permissões de leitura; um prefixo de recurso precisa ser o host do `graph.base_url` |
| `download_host_suffixes` | `.microsoftpersonalcontent.com` (OneDrive pessoal, **observado** em 17/11/2026: `my.microsoftpersonalcontent.com`) | `.files.1drv.com` e `.sharepoint.com` **não foram observados** ([H]); nenhuma página da Microsoft lista esses hosts |

Exemplo, governo dos EUA L4 (GCC High), a partir das tabelas públicas de endpoints da Microsoft ([implantações nacionais do Graph](https://learn.microsoft.com/en-us/graph/deployments), [endpoints de autenticação das nuvens nacionais](https://learn.microsoft.com/en-us/entra/identity-platform/authentication-national-cloud)). **Não testado** com este leitor; o sufixo de download é um placeholder que você precisa tirar do seu ambiente:

```yaml
auth:
  login_host: login.microsoftonline.us
  scopes: "https://graph.microsoft.us/Files.Read offline_access"
graph:
  base_url: https://graph.microsoft.us/v1.0
download_host_suffixes: [<DOWNLOAD_HOST_SUFFIX>]
```

Com `DATA_BOAR_CREDENTIAL_STRICT=1`, o operador define então `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS=login.microsoftonline.us,graph.microsoft.us`.

### Entrada por device code

- O leitor pede um device code à plataforma de identidade da Microsoft e escreve o endereço de verificação e o código do usuário na saída de erro padrão. O usuário abre o endereço em qualquer navegador, digita o código e entra ([fluxo de device code](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code)). Com conta pessoal por `consumers` ou `common`, a Microsoft pede uma nova entrada no navegador (mesma página).
- Só a varredura única da CLI, rodada num terminal, pode iniciar a entrada. O dashboard web, a API e os agendadores nunca iniciam: os alvos deles falham com `auth_required`.
- Os tokens ficam na memória durante a varredura. Nada vai para o disco.
- **Tenants de trabalho e escola podem bloquear o device code** por acesso condicional; a Microsoft recomenda às organizações chegar o mais perto possível de um bloqueio total ([bloquear fluxos de autenticação](https://learn.microsoft.com/en-us/entra/identity/conditional-access/policy-block-authentication-flows)). Num tenant assim, o leitor delegado não consegue entrar. É um limite do modo delegado, e o leitor não o contorna.

### Consentimento e o limite do publicador não verificado

- **Consentimento do usuário** para `Files.Read` não exige administrador por padrão (`AdminConsentRequired: No` na [referência de permissões](https://learn.microsoft.com/en-us/graph/permissions-reference)), mas cada organização decide se os usuários podem consentir ([configurar o consentimento do usuário](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/configure-user-consent)).
- **Publicador não verificado.** A Microsoft informa que, com o consentimento com elevação baseada em risco habilitado, os usuários não conseguem consentir na maioria dos aplicativos multitenant registrados depois de 8 de novembro de 2020 sem publicador verificado, quando o aplicativo pede permissões além da entrada e do perfil básico a usuários de outro tenant ([verificação do publicador](https://learn.microsoft.com/en-us/entra/identity-platform/publisher-verification-overview)). A política nativa "permitir consentimento do usuário para aplicativos de publicadores verificados" também exclui aplicativos não verificados de outros tenants ([configurar o consentimento do usuário](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/configure-user-consent)). Na prática, para um aplicativo multitenant sem publicador verificado, **o administrador do cliente concede o consentimento** ([conceder consentimento de administrador](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent)) **ou o fornecedor conclui a verificação do publicador**. Um aplicativo registrado pelo cliente no próprio tenant não é consentimento entre tenants. O Data Boar não tem publicador verificado hoje.

### Revogar o consentimento

- **Conta pessoal:** o usuário remove o aplicativo em [account.live.com/consent/Manage](https://account.live.com/consent/Manage) ([H]: informação do operador; não achei página da Microsoft Learn que documente esse endereço).
- **Usuário de trabalho ou escola:** o usuário pode rever os aplicativos em [Meus Aplicativos](https://myapplications.microsoft.com) ([H]: a Microsoft Learn descreve o Meus Aplicativos como portal de aplicativos; a revogação pelo próprio usuário ali não foi confirmada).
- **Tenant de trabalho ou escola:** um administrador revê e revoga as permissões concedidas ao aplicativo (para a organização toda ou um usuário) em Aplicativos empresariais ([rever permissões concedidas a aplicativos empresariais](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/manage-application-permissions)) e pode apagar o aplicativo empresarial ([apagar um aplicativo empresarial](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/delete-application-portal)).
- Apagar o registro do aplicativo impede qualquer nova entrada com aquele client ID.

### Descoberta do download (17/11/2026)

Uma sonda no OneDrive pessoal do operador (preparação da Fase 0, [#2260](https://github.com/DataBoar/data-boar/issues/2260)) observou:

- `GET /me/drive/items/{id}/content` sem seguir redirecionamento respondeu `302` com `Location` https em `my.microsoftpersonalcontent.com`; um `GET` nessa URL **sem** `Authorization` (com cabeçalho `Range`) respondeu `206`, e os cinco arquivos bateram com o SHA-256 local.
- A anotação `@microsoft.graph.downloadUrl` veio numa listagem de filhos **sem** `$select` e sumiu **com** `$select` (mesmo pedindo a anotação); num item só, veio com `?select=id,@microsoft.graph.downloadUrl` (sem `$`) e sumiu com `?$select=...`; `@content.downloadUrl` nunca veio.

Por isso o leitor nunca usa a anotação: ele baixa pela `Location` do `/content`, com redirecionamento desligado, que é o fluxo que a sonda provou.

### Arquivos locais: POSIX e Windows

| O quê | POSIX (Linux, macOS) | Windows |
| --- | --- | --- |
| Diretório temporário de download (um por execução, apagado no fim) | `tempfile.mkdtemp`, modo `0700` | sob o `tempfile.gettempdir()` do usuário; o leitor restringe a DACL ao usuário atual (`icacls /grant:r` com o SID do usuário e `/inheritance:r`) e confere o resultado por SID; se não conseguir provar, o alvo falha com `config_error` antes de qualquer download |
| Cache do refresh token (`auth.token_cache_path`) | arquivo `0600` num diretório `0700` (ver abaixo) | **recusado** (`config_error` "token cache needs POSIX file permissions"); um device code por execução |

A conferência no Windows lê a ACL como identificadores de segurança (SIDs), não como nomes de exibição, por isso não depende do idioma do sistema.

### Cache opcional do refresh token

`auth.token_cache_path` (caminho absoluto) é a única chave opcional. **Ausente, nada é gravado**: os tokens ficam na memória e cada execução pede um device code. Presente:

- a primeira entrada grava **só o refresh token** (nunca o access token), junto com o client ID, o tenant, o host de login e um hash dos escopos; um cache gravado para outra configuração é apagado e nunca usado;
- **formato do arquivo:** um objeto JSON com `"format": "data-boar/sharepoint_online-token-cache"` e `"version": 1`, os campos de vínculo acima e o `refresh_token`. O leitor lê, troca ou apaga **só** um arquivo com esse marcador. Qualquer outro arquivo no caminho (outro arquivo seu, um arquivo vazio, o JSON de outro aplicativo, um cache antigo sem o marcador ou uma versão desconhecida) **nunca é tocado**: o alvo falha antes de qualquer requisição com `config_error` "auth.token_cache_path holds a file that is not a Data Boar token cache of a known version; the reader never deletes it: check it and remove it manually, or point token_cache_path elsewhere". Um cache gravado antes do marcador cai nesse caso: apague-o você mesmo e entre de novo;
- a execução seguinte renova por ele **sem device code e sem novo MFA**, mesmo sem terminal (agendador, dashboard); sem cache, essas continuam falhando com `auth_required`;
- o arquivo é `0600` e o diretório `0700`, os dois do usuário atual; o leitor cria só esse último diretório. Arquivo ou diretório existente com permissão mais aberta, de outro dono, symlink, caminho relativo e qualquer caminho com `.git` num ancestral são recusados com `config_error`;
- cada renovação troca o arquivo de forma atômica (temporário exclusivo com `O_NOFOLLOW` no mesmo diretório, `fsync`, `os.replace`, `fsync` do diretório), pelo gravador que o repositório já tem (`core/l3_transformed_rows.persist_l3_body`);
- o arquivo é apagado em `auth_failed` e quando a Microsoft responde `invalid_grant` ou `interaction_required`; depois, com terminal, vem um novo device code, e sem terminal a execução falha com `auth_failed`;
- **Windows:** não há bits de modo POSIX, então `0600`/`0700` não podem ser garantidos e a chave é recusada (`config_error` "token cache needs POSIX file permissions"). No Windows, o leitor pede um device code a cada execução.

**Onde guardar.** O caminho é configuração explícita, sem default. O leitor recusa qualquer caminho com `.git` num ancestral, então um diretório home que seja um repositório git não serve.

- `/run/user/<uid>` é tmpfs: o cache some no logout ou no reboot, e a próxima varredura pede device code de novo.
- Persistente, recomendado: um diretório criado pelo administrador para o usuário da varredura, desse usuário e `0700`, por exemplo `/var/lib/data-boar/m365/` (`token_cache_path: /var/lib/data-boar/m365/token.json`).
- Em contêiner: um volume dedicado, montado só para isso, do usuário do contêiner e `0700`. Na VPS de demo (Podman rootless), um diretório do host como `~/demo/m365-token/` (`0700`, fora de qualquer `.git`) montado no contêiner. Nunca o volume `data` compartilhado.

**Risco.** O refresh token vale 90 dias para esse tipo de cliente e se renova a cada uso ([refresh tokens](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens)); com `Files.Read`, o arquivo é uma credencial em repouso que lê o drive inteiro do usuário. Guarde-o em disco criptografado do host da varredura, fora de qualquer repositório ou backup que saia do host. Para revogar: apague o arquivo **e** revogue o consentimento como acima (conta pessoal, usuário de trabalho ou o administrador em Aplicativos empresariais).

### Modo app-only: implementado, não validado

Varreduras sem pessoa em tenant de trabalho usam acesso **app-only** com credencial de **certificado** e permissões de aplicativo (padrão `Files.Read.All`; `Sites.Selected` documentado como opção futura, com prova em tenant — [visão geral das permissões Selected](https://learn.microsoft.com/en-us/graph/permissions-selected-overview)). Entregue na [#2262](https://github.com/DataBoar/data-boar/issues/2262) / T8.4: **`auth.mode: app_only`** com `drive: users`, apenas testes simulados — **não validado em nenhum tenant de cliente** (provas P-1 a P-11). Runbook do operador: [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](ops/M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md). Chaves de configuração: [USAGE.pt_BR.md](USAGE.pt_BR.md).

### E-mail do Exchange Online (`type: exchange_online`)

Lê o corpo e os anexos das mensagens com a mesma entrada app-only por certificado descrita acima (`connectors/m365_app_only_auth.py`). Não há modo delegado, EWS nem senha. As requisições passam por uma lista fechada de leitura: o pedido de token e, depois, `GET` de membros do grupo, situação da conta, mensagens e anexos. O token é renovado antes de expirar e mais uma vez após um HTTP 401. Cada anexo vai para um arquivo temporário, apagado depois da leitura.

Testado só com um Graph simulado, **não validado** em tenant de cliente. Chaves, permissões, limites e falhas registradas: [USAGE.pt_BR.md](USAGE.pt_BR.md#e-mail-via-microsoft-graph-type-exchange_online).

### Governança (responsabilidade do cliente)

O cliente é o **controlador**. A finalidade, a base legal, o escopo, a retenção dos resultados e qualquer aviso aos colaboradores são decisões do CISO, do DPO e do jurídico do cliente, e não da ferramenta. O leitor só lê, grava achados sem conteúdo e não decide nada sobre os dados. O texto completo, com as fontes oficiais e os passos da avaliação de impacto (LGPD art. 38 e GDPR art. 35), está em [M365_GRAPH_GOVERNANCE.pt_BR.md](ops/M365_GRAPH_GOVERNANCE.pt_BR.md). Nada ali promete conformidade; é evidência técnica, não aconselhamento jurídico.

## Adicionando novos conectores

Para suportar uma nova fonte de dados (ex.: outro driver de banco ou API), veja **[ADDING_CONNECTORS.md](ADDING_CONNECTORS.md)** (inglês) ou **[ADDING_CONNECTORS.pt_BR.md](ADDING_CONNECTORS.pt_BR.md)** (Português – Brasil). O guia descreve o contrato do conector, como registrar um novo tipo (ou driver), dependências opcionais e inclui instruções passo a passo e exemplos (estilo banco e estilo API).

## Exports de governança e push de achados (Pro+) {#governance-exports-and-findings-push}

Três recursos Pro+ compartilham uma única visão só de metadados de uma sessão (`core/findings_common.py`): a chave de identidade do achado é a mesma tupla que o `--diff` usa, então os deltas sempre concordam com o `--diff`.

| Recurso | CLI / gatilho | Módulo | Chave de recurso |
| --- | --- | --- | --- |
| Planilha de evidências RoPA + JSON | `--export-ropa SESSION_ID` | `core/ropa_export.py` | `ropa_export` |
| Export SARIF 2.1.0 | `--export-sarif SESSION_ID` | `core/sarif_export.py` | `findings_siem_push` |
| Push pós-varredura para SIEM / webhook | `notifications.findings_push` | `core/findings_push.py`, gancho em `utils/notify.py` | `findings_siem_push` |
| Incidentes ITSM pós-varredura (Jira / ServiceNow) | `notifications.itsm` | `core/itsm_outbound.py`, gancho `_maybe_sync_itsm` em `utils/notify.py` | `findings_siem_push` |

- **Gate de tier:** as duas chaves são entradas explícitas `Tier.PRO_PLUS` em `FEATURE_TIER_MAP`. Os exports de CLI chamam `require_feature` e saem com **2** em tier inferior; o push é fail-soft (ignorado com aviso, auditado em `notification_send_log`). `Tier.OPEN` contorna como no restante.
- **Validação de config:** `config/loader.py` valida `ropa:` (chaves desconhecidas rejeitadas, tamanhos limitados), `notifications.findings_push` (regra https/loopback, sem credenciais embutidas, segredos literais recusados, `auth_env` com os prefixos de credencial e o gate de hosts do operador no modo estrito) e `notifications.itsm` (`normalize_itsm`: `provider` jira|servicenow, `project_key` obrigatório para Jira com `enabled`, mesmas regras de URL/auth de `base_url` que o push). O `payload_template` opcional mapeia nomes de campos de sessão e de achado permitidos para JSON do consumidor (`format` deve permanecer `json`); quando ausente, `core/findings_push.build_push_body` emite o envelope padrão `data-boar.findings-push` sem mudança. O adaptador `slack` exige só `webhook_env` (sem `url` no YAML); o loader recusa `url`, `auth_env`, `payload_template` e `format` diferente de `json` para esse adaptador.
- **Saída ITSM:** `core/itsm_outbound.process_itsm_for_session` mapeia cada `FindingRecord` no escopo para Jira `POST /rest/api/3/issue` ou ServiceNow `POST /api/now/table/incident`; prioridade/urgência segue a sensibilidade. Dedupe por impressão digital em SQLite auxiliar (`itsm_ticket_links`); `on_duplicate: comment` envia comentário Jira ou `work_notes` no ServiceNow. Mesmo transporte HTTP pinado do push de achados; fail-soft (nunca bloqueia a varredura).
- **Adaptador Slack (`adapter: slack`):** `core/findings_push._slack_push_bodies` monta um payload Block Kit de varredura concluída e um POST por achado **HIGH** novo no escopo (somente metadados de `FindingRecord`). A URL de saída vem em tempo de execução de `os.environ[webhook_env]`; `_auth_headers` fica vazio. Vários corpos reutilizam o mesmo transporte HTTP pinado e linhas de auditoria por tentativa que um POST único.
- **Linha de base do delta:** a sessão anterior mais recente com status `completed` ou `completed_errors` e o mesmo `config_scope_hash` (quando ambos são conhecidos). Sem linha de base → campos de delta `null`. Achados de um alvo que falhou na sessão atual não contam como resolvidos.
- **Transporte do push:** `http.client` com conexão fixada nos endereços validados pelo guarda SSRF (verificação TLS contra o nome de host configurado, TLS mínimo 1.2), sem redirecionamentos, leitura de resposta limitada, tentativas limitadas com backoff injetável (os testes não dormem).
- **Testes:** todos offline (`http.server` em loopback, porta efêmera, certificado autoassinado para o caminho TLS); o SARIF é validado contra um subconjunto estrutural do schema 2.1.0.
- **Fronteira de escopo:** sem `/metrics` Prometheus, canal Signal nem saída syslog.

Descrição para o usuário: [USAGE.pt_BR.md §5.2 e §5.3](USAGE.pt_BR.md#push-de-achados-siem).

## Log e alertas

- Arquivo de log: `audit_YYYYMMDD.log` (e console).
- A cada achado (possível dado pessoal/sensível), o app registra em log e imprime um `[ALERT]` no console para o operador ser notificado na hora.

## Módulo de aceleração Rust (`boar_fast_filter`) — build vs wheel

A extensão Rust opcional `boar_fast_filter` (construída com [maturin](https://github.com/PyO3/maturin) + PyO3) é um pré-filtro rápido. O `maturin` é uma **dependência de desenvolvimento** (`[dependency-groups].dev` no `pyproject.toml`; adicionado via `uv add --dev maturin`). Compilar a extensão consome RAM e CPU, então o caminho de build é dividido por classe de host:

A extensão opcional `boar_fast_filter` acelera o casamento **padrão × texto** em `str` Python já decodificado. Direção de produto (**#1414**, forma **B** — [ADR 0083](adr/ADR-0083-rust-regex-stage-superset-accept-form-b.md)): o Rust **executa o mesmo estágio de regex** do `SensitivityDetector` (built-ins + YAML / plugins), com o **mesmo veredito** onde os motores são equivalentes — **não** um prefiltro que pula linhas antes do ML/DL. **Sem skip → sem latch de zero-regressão.** (`ProScanner` + `filter_batch` “porteia ML” permanece só como legado ProcessPool / QA; **não** é o desenho de ship do estágio YAML de domínio aberto.)

**CLI / observabilidade (#1411 / #1412):** o caminho open-core é ``AuditEngine`` → ``DataScanner`` → ``SensitivityDetector``. Tiers pagos (Pro+ / Enterprise / Partner) podem expor status de aceleração Rust via ``core.pro_scan_path``; **OPEN** e **Community** nunca ativam. O gate usa `get_runtime_tier_for_features` — não `check_feature`. As superfícies abaixo são **só observabilidade** (prontidão do motor / evidência de manifesto) — não descrevem trade-off de skip/latch.

**Como ver o status (só observabilidade — não muda achados):**

- CLI: ``data-boar --config config.yaml --prefilter-status``
- CLI: ``--validate-config`` imprime linhas OK/WARN do acelerador Pro / Rust
- API: ``GET /status`` → ``detection_prefilter``
- Evidência: ``scan_manifest_*.yaml`` → ``detection_prefilter`` (#1412 — motor, contagens, motivos de fallback quando o estágio de regex embarcar)

| Classe do host | Caminho | Comando |
| -------------- | ------- | ------- |
| **Capaz** (≥4 GB de RAM; dev/lab/CI) | Compila a partir do código | `uv sync` e depois `uv run maturin develop --release` |
| **Restrito** (<4 GB de RAM, ex.: Raspberry Pi 3B) | Instala um **wheel** abi3 pré-compilado — nunca compila | consome o wheel da wheel-matrix (#782) |

A extensão é **opcional em tempo de execução**: quando o `boar_fast_filter` está ausente, o motor usa o pré-filtro em Python puro (mais lento, achados idênticos). Um host restrito que não compila e não tem wheel compatível ainda funciona pelo caminho Python. A wheel-matrix multi-host que gera os wheels abi3 para hosts restritos é rastreada na **#782**.

**Por chamada vs lote (#2182):** o artefato pinado ``rust_prefilter_hotspot_v1`` mede ``FastFilter.filter_batch`` em **um único lote grande** (filtro isolado, tier Pro+). Em produção, ``rust_regex_stage`` chama ``RegexStageEngine.match_names`` **uma vez por amostra**; a fronteira PyO3 + GIL pode dominar em texto curto. ``tests/benchmarks/rust_per_call_cost.json`` documenta essa diferença e o piso ``RUST_REGEX_STAGE_MIN_TEXT_CHARS`` em ``core/rust_regex_stage.py`` — abaixo desse tamanho decodificado o detector permanece no regex Python com o mesmo veredito.

**Scan de produto com I/O (#2182):** ``tests/benchmarks/rust_tier_scan_io.json`` (``rust_tier_scan_io_v1``) mede um alvo filesystem sintético via ``AuditEngine.start_audit()`` em cada teto de ``worker_cap`` por tier (Community/Std 2, Pro 4, Pro+ 8, modo ``enforced`` em banco de lab). O tempo de parede é dominado por walk/leitura/detecção; o backend Rust é registrado por tier, mas não sustenta upsell de velocidade em amostras curtas típicas.

**Recomendação de diferencial de tier (#2182):** manter ``rust_regex_stage`` em **Pro+** por **equivalência / superconjunto** (ADR 0083) e margem opcional em texto longo — **não** como ganho líquido de velocidade de tier para cargas padrão em células curtas. Claims públicas de performance ficam limitadas aos JSONs pinados (``filter_batch`` isolado vs por chamada / I/O de scan). Ver ``tier_differentiator_recommendation`` em ``rust_tier_scan_io.json``.

**cp314t (CPython free-threaded):** o build padrão é um único wheel `cp38-abi3`, que **não** carrega em `python3.14t` (`SystemError` na inicialização do módulo); por isso o `rust_regex_stage` informa `rust_extension_missing` ali, mesmo em Pro+/Enterprise (roda o estágio em Python puro, com os mesmos achados). O crate declara `abi3` como **feature padrão do Cargo** (`rust/boar_fast_filter/Cargo.toml`), então o wheel free-threaded sai do mesmo manifesto, sem cópia editada:

```bash
# dentro de um ambiente python3.14t (ex.: uv python install 3.14+freethreaded)
cd rust/boar_fast_filter
maturin build --release --no-default-features -i python3.14t -o dist/
# -> boar_fast_filter-0.1.0-cp314-cp314t-manylinux_<glibc>_x86_64.whl
```

Use o wheel com `pip install` no ambiente `3.14t`, ou monte-o no `PYTHONPATH` (por exemplo `/extras`) à frente do `/app` da imagem. O log de inicialização informa o motivo quando o estágio não carrega, com a tag do interpretador, por exemplo `rust-regex-stage: inactive, reason=rust_extension_missing (python=cp314t free_threaded=True): boar_fast_filter imports but does not expose RegexStageEngine ... needs a per-interpreter cp314t wheel`. Publicar esse wheel na matriz de CI do repo e na imagem / nos pacotes nativos é a **#2216** (a mudança de workflow é arquivo de gate do operador); até lá o wheelhouse hospeda wheels `cp314t` montados à mão (ver `docs/plans/PLAN_WHEELHOUSE_DISTRIBUTION.md`). Sem afirmação de velocidade aqui: o ganho continua o delimitado na #2182 (equivalência/superset, não velocidade em texto curto).

## Dependências e segurança

- **Fonte da verdade:** Para a ferramenta **uv**, o **`pyproject.toml`** é a fonte de verdade das dependências declaradas; o **`uv.lock`** fixa a árvore resolvida para instalações reproduzíveis (evita quebras “funcionou ontem”). **pip** e **`requirements.txt`** são derivados (o requirements.txt é exportado do lockfile para ambientes pip). Não edite **`uv.lock`** nem **`requirements.txt`** à mão para mudanças de versão. Ao adicionar, remover ou alterar uma dependência, edite apenas o **`pyproject.toml`**, depois execute `uv lock` e export.

- **Regenere o lockfile e o requirements.txt após qualquer alteração de dependência:**

  ```bash
  # Na raiz do projeto: resolver e bloquear, depois exportar para pip
  uv lock
  uv export --frozen --no-emit-project -o requirements.txt
  ```

  Faça commit de **pyproject.toml**, **uv.lock** e **requirements.txt**. O export usa **`--no-emit-project`** para o arquivo ficar **instalável por pip** em clientes sem uv: `pip install -r requirements.txt` instala o **conjunto de dependências fixado e com hashes** (ele **não** instala o próprio Data Boar — adicione o projeto com `pip install .` a partir do repositório, ou rode direto do código-fonte). Exports antigos emitiam uma linha editável `-e .` junto com os hashes, o que o pip rejeita em uma passada (`--require-hashes`); o `--no-emit-project` remove essa linha.

- **Postura de cadeia de suprimentos:** O **`uv.lock`** fixa versões (e *hashes*) para instalações reproduzíveis; ele **não substitui** **`pip-audit`**, Dependabot nem revisão humana para **CVEs conhecidos** e abusos na cadeia. Veja **[SECURITY.pt_BR.md](../SECURITY.pt_BR.md)** (seção *Lockfile e mitigação da cadeia de suprimentos*).

- **Dependabot / automação:** Se um PR (ex.: do Dependabot) sugerir atualizar só o `requirements.txt` ou o `uv.lock`, aplique a alteração na **fonte da verdade** primeiro: atualize a versão mínima correspondente no **`pyproject.toml`**, depois execute `uv lock` e `uv export --frozen --no-emit-project -o requirements.txt` e faça commit dos três arquivos. Não faça merge de uma atualização de dependência que edite apenas `requirements.txt` ou `uv.lock`.

- **Verificar CVEs conhecidos:** Execute `uv pip audit` (ou `pip audit` se disponível) antes da implantação; corrija ou fixe pacotes vulneráveis.
- Veja também **Segurança e conformidade** abaixo.

## Páginas man

Para sistemas que usam a interface tradicional `man`, três páginas de manual são fornecidas:

- **Seção 1 (comando):** [data_boar.1](data_boar.1) — descreve o programa, suas opções, a API web e exemplos com curl. Visualize com `man data_boar` (ou `man lgpd_crawler` com symlink de compatibilidade).
- **Seção 5 (formatos de arquivo):** [data_boar.5](data_boar.5) — descreve a topologia do arquivo de config principal e arquivos opcionais (regex overrides, arquivos de padrões ML/DL, padrões aprendidos), com exemplos. Visualize com `man 5 data_boar` (ou `man 5 lgpd_crawler` com symlink).
- **Seção 7 (convenções):** [data_boar.7](data_boar.7) — descreve o que vale para todos os comandos: variáveis de ambiente, como os segredos são fornecidos e como uma variável se relaciona com uma chave do config. Visualize com `man 7 data_boar`.

No Linux/BSD, a seção 1 é para comandos executáveis; a seção 5 é para configuração e convenções de formato de arquivo; a seção 7 é para convenções gerais. Instale as páginas **Data Boar** e, para compatibilidade, opcionalmente crie symlinks para `man lgpd_crawler` (veja abaixo).

**Instale as três páginas** (crie os diretórios de destino antes para a cópia não falhar se estiverem ausentes). Logo após criar os diretórios, execute `chmod 755` neles para que todos os usuários possam acessar as páginas man; dependendo do umask padrão, diretórios novos podem ficar 750 e só root conseguir percorrê-los. Após copiar, execute `chmod 644` nos arquivos instalados para que todos possam ler as páginas (arquivos copiados podem ficar 640).

```bash
sudo mkdir -p /usr/local/share/man/man1/
sudo mkdir -p /usr/local/share/man/man5/
sudo mkdir -p /usr/local/share/man/man7/
sudo chmod 755 /usr/local/share/man/man1/ /usr/local/share/man/man5/ /usr/local/share/man/man7/
sudo cp docs/data_boar.1 /usr/local/share/man/man1/
sudo cp docs/data_boar.5 /usr/local/share/man/man5/
sudo cp docs/data_boar.7 /usr/local/share/man/man7/
sudo chmod 644 /usr/local/share/man/man1/data_boar.1 /usr/local/share/man/man5/data_boar.5 /usr/local/share/man/man7/data_boar.7
# Opcional: symlink de compatibilidade para quem ainda invoca `lgpd_crawler`
sudo ln -sf data_boar.1 /usr/local/share/man/man1/lgpd_crawler.1
sudo ln -sf data_boar.5 /usr/local/share/man/man5/lgpd_crawler.5
sudo mandb    # or: sudo makewhatis   # depends on distro
```

Depois da instalação, `man data_boar` e `man 5 data_boar` mostram o comando e os formatos de config. Com os symlinks de compatibilidade, `man lgpd_crawler` e `man 5 lgpd_crawler` mostram as mesmas páginas (apelido de comando legado).

```bash
man data_boar        # comando e opções (seção 1)
man 5 data_boar      # config e formatos de arquivo (seção 5)
```

Ao adicionar novas opções de CLI ou capacidades da API, atualize [data_boar.1](data_boar.1); ao adicionar ou alterar chaves de config ou formatos de arquivo de padrões, atualize [data_boar.5](data_boar.5) e o [README](../README.md) raiz. Para **alterações de versão** (convenção major.minor.build e onde atualizar o número de versão), veja [VERSIONING.md](VERSIONING.md).

## Implantar com Docker

Você pode executar a API como **um único container** (`docker run`), com **Docker Compose**, **Docker Swarm** ou **Kubernetes**. Você pode **puxar a imagem pré-construída** do Docker Hub ou **construir a partir do código** após clonar o repositório.

### Imagem pré-construída (Docker Hub)

Imagens Docker estão disponíveis no **Docker Hub** para você executar a aplicação sem clonar o repositório:

- **Docker Hub:** [hub.docker.com/r/fabioleitao/data_boar](https://hub.docker.com/r/fabioleitao/data_boar) — `fabioleitao/data_boar:latest` e `fabioleitao/data_boar:1.8.1.post2`

A imagem inclui detecção de sensibilidade por regex + ML + DL opcional; você pode definir termos de treinamento ML/DL na config (veja [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) e [deploy/config.example.yaml](../deploy/config.example.yaml)).

Exemplo: executar a API web com um diretório de config local:

```bash
docker pull fabioleitao/data_boar:latest

# Linux: compartilhe a rede do host para o app ficar em 127.0.0.1 (sem chave de API).
docker run -d --network host -e API_HOST=127.0.0.1 -v "/path/to/your/data:/data" -e CONFIG_PATH=/data/config.yaml fabioleitao/data_boar:latest

# http://127.0.0.1:8088

# Docker Desktop (macOS/Windows): --network host suportado somente a partir da 4.34 (desligado por padrão: Configurações > Recursos > Rede); não testado aqui; caso contrário use o proxy sidecar (seção 3.1 de DEPLOY.pt_BR.md).
# Mensagens de recusa, UID 65532 em /data e o passo a passo da chave: TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md.
```

Prepare `/data/config.yaml` a partir de `deploy/config.example.yaml` (veja [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md))). Você pode optar por usar esta imagem como container instanciado em vez de puxar o código do Git e construir localmente.

> **Saída do relatório no Docker:** `report.output_dir` tem padrão `.` (o diretório de trabalho do container). Dentro de um container esse caminho é **efêmero** — os arquivos Excel/heatmap somem quando o container para. Aponte `report.output_dir` para um **volume montado** (por exemplo `/data` no exemplo acima) para os relatórios caírem no host, **ou** recupere-os pelo botão **Download** do dashboard / pelos endpoints `/report` e `/reports/{session_id}` da API.

### Construir a partir do código

- **Build:** `docker build -t data_boar:latest .` (ou `docker build -t fabioleitao/data_boar:latest .` para push no Docker Hub; veja [deploy/DEPLOY.md](deploy/DEPLOY.md)).
- **Run:** Monte a config em `/data/config.yaml` (veja `deploy/config.example.yaml`). Execute com **rede do host** e `API_HOST=127.0.0.1` (Linux) ou publique a porta pelo proxy sidecar do Caddy (Docker Desktop).
- **Compose:** `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml up -d` (prepare `./data/config.yaml` antes).
- **Swarm:** `docker stack deploy -c deploy/docker-compose.yml -c deploy/docker-compose.override.yml data-boar-audit`.
- **Kubernetes:** `kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/deployment.yaml -f deploy/kubernetes/service.yaml` (veja [deploy/kubernetes/README.md](../deploy/kubernetes/README.md)).

Passos completos (build, push, container único, Compose, Swarm, Kubernetes): **[deploy/DEPLOY.md](deploy/DEPLOY.md)** ([pt-BR](deploy/DEPLOY.pt_BR.md)). Para MCP, construa e faça push a partir do código: [DOCKER_SETUP.md](DOCKER_SETUP.md) ([pt-BR](DOCKER_SETUP.pt_BR.md)).

## Arquitetura do Governance Lens {#governance-lens-architecture}

Feature **Pro** que traduz achados no SQLite em narrativas de **gap de controle GRC** e exportações opcionais via pandoc. Pipeline:

```text
findings (SQLite)
    → GovernanceLensGenerator (report/governance_lens.py)
    → lista ControlGap + risk_level
    → template Jinja2 (docs/templates/GRC_GOVERNANCE_LENS_REPORT.md.j2)
    → Markdown (+ frontmatter YAML)
    → pandoc (instalado pelo operador) → DOCX / PDF
```

Caminho paralelo no Excel: com `governance.enabled: true` e licença `governance_lens_pro`, `report/generator.py` adiciona a aba **Governance View** após **Recommendations**.

**Schema do mapa de frameworks:** [`config/governance_framework_map.schema.yaml`](../config/governance_framework_map.schema.yaml) documenta o formato YAML (`pattern_name`, `target_context` opcional, `frameworks[]` com títulos de controle e recomendações). Entradas de exemplo no OSS: `config/governance_framework_map_pro.example.yaml`.

**Extensão:** para incluir ou ajustar mapeamentos, edite seu `governance_framework_map_pro.yaml` licenciado (ou o mapa de exemplo em lab) conforme o schema — cada entrada associa `pattern_name` do detector (wildcards suportados) e contexto de alvo opcional a uma ou mais linhas de gap de controle.

**Quickstart do operador:** [ops/GOVERNANCE_LENS_QUICKSTART.pt_BR.md](ops/GOVERNANCE_LENS_QUICKSTART.pt_BR.md) ([EN](ops/GOVERNANCE_LENS_QUICKSTART.md)). **Uso:** [USAGE.pt_BR.md](USAGE.pt_BR.md#governance-lens-pro) ([EN](USAGE.md#governance-lens-pro)).

## Frameworks de conformidade e extensibilidade

A aplicação referencia explicitamente **LGPD**, **GDPR**, **CCPA**, **HIPAA** e **GLBA** em padrões embutidos e rótulos de relatório. Oferecemos **exemplos de configuração** (ex. [regex_overrides.example.yaml](regex_overrides.example.yaml), overrides de recomendação no [USAGE.pt_BR.md](USAGE.pt_BR.md)) para estender a **UK GDPR**, **PIPEDA**, **POPIA**, **APPI**, **PCI-DSS** ou normas customizadas sem alterar código: defina **`norm_tag`** em [regex overrides](SENSITIVITY_DETECTION.pt_BR.md) ou conectores customizados para qualquer rótulo de framework e use **`report.recommendation_overrides`** na config para personalizar o texto de recomendação. Podemos **ajudar com ajuste fino** (configs sob medida ou pequenas alterações no código) para maior compatibilidade quando você entrar em contato. Veja **[COMPLIANCE_FRAMEWORKS.pt_BR.md](COMPLIANCE_FRAMEWORKS.pt_BR.md)** ([EN](COMPLIANCE_FRAMEWORKS.md)) para a lista de regulamentações suportadas, arquivos de exemplo e extensibilidade.

**Plugins de remediação Enterprise (nível de isolamento 1):** parceiros implementam `RemediationPlugin` (`core/plugins/`) e registram sob YAML `remediation:` — veja **[PLUGIN_SDK.pt_BR.md](PLUGIN_SDK.pt_BR.md)** ([EN](PLUGIN_SDK.md)). Distinto dos **plugins YAML de padrões** (regex/ML/DL via [PLUGIN_AUTHOR_GUIDE.pt_BR.md](PLUGIN_AUTHOR_GUIDE.pt_BR.md) e [ADR-0052](adr/ADR-0052-yaml-plugin-system-centralized-schema.md)).

**Triagem de volatilidade forense (#687):** o campo opcional `volatility_class` em itens de plugin de padrão (`HIGH` / `MEDIUM` / `LOW` / `STATIC`, ISO/IEC 27037:2012 §7) é metadado de autor em `config/plugin_schema.yaml` — não é copiado para as linhas de achado. Quando setado, `scan_manifest_*.yaml` lista entradas sob `plugin_metadata.volatility_triage` (arquivo de origem, seção, id do padrão, classe). Checklist live vs offline e postura de validação para CISO: [Postura de varredura forense](#postura-de-varredura-forense) e [Postura de validação da ferramenta (CISO)](#postura-de-validação-da-ferramenta-ciso) abaixo. Primer: [FORENSICS_AND_EVIDENCE_PRIMER.pt_BR.md](primers/FORENSICS_AND_EVIDENCE_PRIMER.pt_BR.md) ([EN](primers/FORENSICS_AND_EVIDENCE_PRIMER.md)).

**Grafias de caminho em `volatility_triage` (#1868):** `collect_plugin_volatility_metadata` (`config/plugin_validator.py`, chamado por `report/scan_evidence.py`) indexa cada caminho de plugin pelo **caminho resolvido e pela seção padrão**. A primeira grafia vence, e `source_file` guarda essa string original. `regex_overrides_file: patterns.yaml` junto com o caminho absoluto do mesmo arquivo em `regex_overrides_files` gera **uma** linha de triagem por padrão anotado. Um caminho ausente ainda forma chave estável (`Path.resolve(strict=False)`); o coletor ignora caminhos que não são arquivo. Duas chaves com **seções padrão diferentes** continuam duas leituras: `patterns_plugin_file` lê as seções do corpo do arquivo (seção padrão vazia), `regex_overrides_file` / `regex_overrides_files` usam `regex_patterns`, `ml_patterns_file` / `ml_patterns_files` usam `ml_patterns`, e `dl_patterns_file` usa `dl_patterns`. Um documento unificado apontado ao mesmo tempo em `patterns_plugin_file` e numa chave legada pode, portanto, emitir o mesmo padrão anotado duas vezes. Uma lista YAML nua em `patterns_plugin_file` cai em `regex_patterns`, então combiná-la com `regex_overrides_*` nos mesmos bytes também repete essas linhas. O merge do detector e as linhas de achado seguem [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md) ([EN](SENSITIVITY_DETECTION.md)).

**Auto-varredura de PII em log de auditoria (#877):** antes de `GET /logs` servir um anexo `audit_*.log`, a API aplica os `DEFAULT_PATTERNS` embutidos sobre o arquivo (`core/log_self_scan.py`). Achados de formas sensíveis em claro bloqueiam a exportação (HTTP **422**, só contagem por categoria — sem texto casado) e registram finding de **Audit Trail** via `log_audit_trail_finding`. Complementa `sanitize_log_text` na escrita ([ADR-0036](adr/ADR-0036-exception-and-log-pii-redaction-pipeline.md)).

## Segurança e conformidade

- Nenhum conteúdo amostrado bruto é persistido; apenas metadados (localização, padrão, sensibilidade, norm tag).
- A API web adiciona cabeçalhos de segurança por padrão (X-Content-Type-Options, X-Frame-Options, Content-Security-Policy, Referrer-Policy, Permissions-Policy e HSTS quando servido via HTTPS). Veja [SECURITY.md](../SECURITY.md).
- **Verificação opcional de integridade (especificação de desenho):** cross-check de hash em runtime de artefatos críticos, comportamento em estado *tinted* e log de auditoria — veja [ops/INTEGRITY_CHECK_ALPHA_LOGIC.pt_BR.md](ops/INTEGRITY_CHECK_ALPHA_LOGIC.pt_BR.md) ([EN](ops/INTEGRITY_CHECK_ALPHA_LOGIC.md)).
- Use versões recentes e com CVE corrigidas do interpretador e das dependências (`uv sync` / `pip install -e .`).
- Mantenha credenciais em arquivos de config ou em variáveis de ambiente; evite commitar segredos.
- **Atrás de proxy reverso (nginx, Traefik, Caddy):** Defina `X-Forwarded-Proto: https` para tráfego com TLS encerrado para que HSTS e detecção de esquema funcionem corretamente.
- **Reportar vulnerabilidades:** Veja [SECURITY.md](../SECURITY.md). **Testes:** Veja [TESTING.md](TESTING.md). **Contribuindo:** Veja [CONTRIBUTING.md](../CONTRIBUTING.md).

### Mascaramento de segredos em logs e falhas

Antes de um detalhe de falha ou texto de exceção ser gravado ou registrado em log, `sanitize_log_text` / `clean_error` (`core/validation.py`) trocam segredos por `***REDACTED***`:

- a parte de usuário e senha de uma URL de conexão, inclusive senha com `@` sem escape;
- pares `chave=valor` e pares entre aspas `"chave": "valor"` para nomes como `password`, `pass`, `token`, `api_key` e `client_secret`;
- cabeçalhos de credencial (`Authorization`, `Cookie`, `X-API-Key` e similares) e tokens `Bearer`;
- formas de dado pessoal: CPF, CNPJ, e-mail, número de cartão, telefone brasileiro e SSN dos EUA.

As listas de chaves são fechadas. Um segredo com outro nome, ou um valor `Bearer` muito curto, pode não ser mascarado; revise o log antes de compartilhar.

## Documentação (veja também)

**Mapa de tópicos (menores, dicas de jurisdição, amostras EUA menores, pontes):** [MAP.md](MAP.md) · [MAP.pt_BR.md](MAP.pt_BR.md). **Índice completo (todos os tópicos, EN e pt-BR):** [README.md](README.md) · [README.pt_BR.md](README.pt_BR.md). **Introdução na raiz:** [../README.md](../README.md) · [../README.pt_BR.md](../README.pt_BR.md). **Configuração e uso da API:** [USAGE.md](USAGE.md) · [USAGE.pt_BR.md](USAGE.pt_BR.md). **Sensibilidade (ML/DL):** [SENSITIVITY_DETECTION.md](SENSITIVITY_DETECTION.md) · [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md). **Deploy:** [deploy/DEPLOY.md](deploy/DEPLOY.md) · [deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md). **Conectores:** [ADDING_CONNECTORS.md](ADDING_CONNECTORS.md) · [ADDING_CONNECTORS.pt_BR.md](ADDING_CONNECTORS.pt_BR.md). **Conformidade:** [COMPLIANCE_FRAMEWORKS.md](COMPLIANCE_FRAMEWORKS.md) · [COMPLIANCE_FRAMEWORKS.pt_BR.md](COMPLIANCE_FRAMEWORKS.pt_BR.md). **Testes, segurança, contribuição:** [TESTING.md](TESTING.md) · [TESTING.pt_BR.md](TESTING.pt_BR.md), [SECURITY.md](../SECURITY.md) · [SECURITY.pt_BR.md](../SECURITY.pt_BR.md), [CONTRIBUTING.md](../CONTRIBUTING.md) · [CONTRIBUTING.pt_BR.md](../CONTRIBUTING.pt_BR.md). **Direitos autorais/marca:** [COPYRIGHT_AND_TRADEMARK.md](COPYRIGHT_AND_TRADEMARK.md) · [COPYRIGHT_AND_TRADEMARK.pt_BR.md](COPYRIGHT_AND_TRADEMARK.pt_BR.md).

## Mapa de tópicos (guias periféricos)

Para trilhas de **CISO / DPO / arquiteto** que ligam postura a config concreta (menores, *jurisdiction hints*, amostras EUA sobre menores, posicionamento FELCA), use **[MAP.pt_BR.md](MAP.pt_BR.md)** ([EN](MAP.md)) em vez de vasculhar pasta a pasta. Ali estão **[MINOR_DETECTION.pt_BR.md](MINOR_DETECTION.pt_BR.md)** ([EN](MINOR_DETECTION.md)), a parte de **jurisdiction hints** em **[USAGE.pt_BR.md](USAGE.pt_BR.md)** ([EN](USAGE.md)), o **[ADR 0026](adr/ADR-0026-optional-jurisdiction-hints-dpo-facing-heuristic-metadata-only.md)**, **[JURISDICTION_COLLISION_HANDLING.pt_BR.md](JURISDICTION_COLLISION_HANDLING.pt_BR.md)** ([EN](JURISDICTION_COLLISION_HANDLING.md)), o **[ADR 0038](adr/ADR-0038-jurisdictional-ambiguity-alert-dont-decide.md)** e as linhas relevantes de **COMPLIANCE_FRAMEWORKS** / **compliance-samples** num só lugar.

## Postura de varredura forense

Enquadramento canônico (inventário vs *laudo*, hash vs custódia): [FORENSICS_AND_EVIDENCE_PRIMER.pt_BR.md](primers/FORENSICS_AND_EVIDENCE_PRIMER.pt_BR.md). Pitch operacional DPO: [pitch/PITCH_DPO.pt_BR.md](pitch/PITCH_DPO.pt_BR.md). Esta seção é a árvore de decisão **operador / DevSecOps**: coleta **live** vs **offline** tem **peso probatório**, não só conveniência operacional. Inspiração (compre os textos oficiais; **não** use esta página como substituto): [ISO/IEC 27037:2012](https://www.iso.org/standard/44381.html); [NIST SP 800-86](https://csrc.nist.gov/publications/detail/sp/800-86/final).

**`volatility_class` não é preenchido automaticamente pelo modo de scan.** Campo já publicado ([#687](https://github.com/DataBoar/data-boar/issues/687), schema [ADR-0052](adr/ADR-0052-yaml-plugin-system-centralized-schema.md)): autores marcam **fontes de padrão** `HIGH` / `MEDIUM` / `LOW` / `STATIC`. O motor **não** altera a classe só porque o banco está online. Use o mapeamento abaixo no **runbook**.

### Varredura live (fonte ainda muda)

O alvo está **ativo** enquanto o Data Boar lê (SQL ao vivo, compartilhamento NFS/SMB, API em execução). Linhas, arquivos e logs podem **mudar entre a amostra e o relatório**. Isso aumenta risco de contaminação e de “o que você realmente viu?”.

- Documente **por que** não usou uma cópia quiescida (disponibilidade, hold ainda não instaurado, só existe réplica de produção).
- Trate o trabalho como volatilidade **HIGH** na ordem de coleta do IR. Alinhe `volatility_class: HIGH` nos plugins com fontes que somem rápido (logs quase RAM, contêineres efêmeros) — continua sendo **metadado de padrão**, não coletor de memória. O Data Boar **não** imageia RAM nem faz disco com write-blocker.
- Exija **carimbos UTC**, id de sessão, versão do produto, amostragem/timeouts e `config_scope_hash` no `scan_manifest_*.yaml` (veja [REPORTS_AND_COMPLIANCE_OUTPUTS.pt_BR.md](REPORTS_AND_COMPLIANCE_OUTPUTS.pt_BR.md)). Inclua **nota do operador** (chamado, `technician_name`, runbook) sobre o estado da fonte. Coleta live precisa estar **justificada nessa nota**.

### Varredura offline (quiescida, export ou arquivo)

A fonte está **exportada, em snapshot ou estável** antes da sessão (dump, arquivo em object storage, réplica desconectada). Risco de contaminação é **menor**; é a postura **preferida** quando a saída entra em pacote jurídico ou ANPD.

- Mapeie o runbook para `volatility_class` **LOW** ou **STATIC** nessas fontes de padrão. **MEDIUM** cabe a logs que rotacionam devagar, sem estar congelados nem na classe RAM.
- Offline ainda exige conector **somente leitura** e manifesto honesto. Cópia no disco **não** é imagem forense a menos que o processo DFIR a tenha feito.

### Checklist do operador (sessão de inventário com evidências auditáveis)

1. Registre o **estado da fonte** (live vs offline) nas notas / chamado — o YAML **não** infere isso sozinho.
2. Se for live: documente **por que offline não foi viável**.
3. Confira o manifesto que você guarda: horário de geração (**UTC**), produto/versão, id de sessão, limites de amostragem, **`config_scope_hash`**. Campos opcionais de tenant/técnico existem na sessão; preencha. O algoritmo de hash do escopo é o que `report/scan_evidence.py` grava hoje — **não** é lacre de peça ([primer §5](primers/FORENSICS_AND_EVIDENCE_PRIMER.pt_BR.md#5-integridade-e-hash)).
4. **Não altere** a fonte como parte da varredura. Conectores são **somente leitura** por desenho; não “corrija” arquivos no alvo enquanto a sessão roda.
5. **Guarde** uma cópia do `scan_manifest_*.yaml` (e do Excel) no **seu** depósito append-only ou assinado (WORM, cofre de evidência). O produto grava os arquivos ao lado do diretório de relatório; **não** implementa WORM.

PMO: este checklist é o **protocolo de varredura** que você anexa ao dossiê de auditoria. CISO: integração com resposta a incidente é “inventário primeiro, imageamento DFIR se a assessoria exigir” — primer §3 live vs offline.

## Postura de validação da ferramenta (CISO)

A [ISO/IEC 27041](https://www.iso.org/standard/44405.html) trata se os **métodos** investigativos são adequados e suficientes (entrada de catálogo; **não** trate este parágrafo como a norma). O Data Boar é motor de **descoberta de PII / inventário de compliance**, não suíte de imageamento forense. Adequação **para este trabalho** aparece por:

- **[ADR-0007](adr/ADR-0007-synthetic-data-corpus-before-real-data.md):** corpus **sintético** como **gate obrigatório** antes de dado real de produção (FP/FN conhecidos, cloaking, flags de menores). Artefatos de lab ficam gitignorados; o CI não leva o corpus.
- **Comportamento de código aberto:** detectores, conectores e relatório são **auditáveis**. Isso é **auditoria pela comunidade**, não certificado pago do [NIST CFTT](https://www.nist.gov/itl/ssd/software-quality-group/computer-forensics-tool-testing-program-cftt) ([PDF de visão geral](https://www.nist.gov/system/files/documents/2017/05/09/cftt_overview.pdf)).
- **Defeitos:** quando varredura ou relatório falha, o [ADR-0047](adr/ADR-0047-rca-first-defect-investigation-and-fix-discipline.md) exige **causa raiz** antes do conserto — relevante se um defeito da ferramenta puder contaminar evidência usada por DPO ou assessoria.

### Nota para o público CISO

Validação independente e certificação explicam boa parte do custo de bancadas forenses comerciais (exemplos: **FTK**, **Magnet AXIOM**). O modelo **open-core** do Data Boar **não** afirma equivalência com esses produtos nem com imageadores listados no CFTT. É um caminho **complementar**: **código transparente** mais validação sintética **ADR-0007**, adequado a **inventário de PII e apoio a compliance**. *Laudo* oficial e aquisição de disco/RAM continuam com ferramentas e peritos DFIR ([ADR-0025](adr/ADR-0025-compliance-positioning-evidence-inventory-not-legal-conclusion-engine.md)).

## T1 PostgreSQL features (posture, storage inventory, RAG detector)

Essas funcionalidades enviadas no **épico #2410** e descritas no desenho **`docs/desenho/T1.6.md`** e no plano **`docs/plans/PLAN_POSTGRES_FAMILY_COMPAT.md`**.

**Integração na varredura:** após o fim da amostragem de colunas de cada alvo PostgreSQL, o `SQLConnector` chama `collect_postgres_posture` quando `postgres_posture_allowed(config)` é verdadeiro (feature Enterprise `postgres_exposure_lens`). O resultado vai para `data_source_inventory`, o protocolo de inventário `postgresql_posture` e a planilha **PostgreSQL exposure** — não há chave YAML dedicada além de licenciamento / tier efetivo.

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

O detector RAG (`core/rag_table_detector.py`) sinaliza tabelas que têm tanto uma coluna `vector` (`udt_name = 'vector'`) quanto uma coluna text/varchar/bytea irmã na mesma tabela (o padrão "embedding + content"). Reutiliza `core/postgres_exposure_lens.py` para o sinal RLS / política permissiva. O detector é **call‑scoped**: toda chamada sem o parâmetro `exposure_lens` sempre usa o módulo canonical default, nunca a lente que uma chamada anterior deixou para trás (review #2416).

- **Tier Enterprise:** a funcionalidade fica atrás da chave `postgres_exposure_lens` Enterprise; no modo `open` roda por padrão; em tiers restritos fica condicionada pelo `effective_tier`.
- **Caso positivo:** uma tabela com colunas `embedding vector(1536)` e `content text` é sinalizada como tabela RAG; o detector também identifica a coluna text (a que vai para `scan_column`), nunca a coluna vector.
- **Casos negativos:** uma tabela apenas de vector (sem irmã text) não é sinalizada; uma tabela apenas de text (sem coluna vector) não é sinalizada.
- **Injeção de dependência call‑scope:** o detector aceita um parâmetro `exposure_lens` (ou um constructor / setter de nível de módulo) para que o teste QA possa injetar um stub; uma chamada sem o parâmetro sempre usa o módulo canonical default, nunca a lente deixada para trás por uma chamada anterior.

### Variantes PostgreSQL (Redshift, Citus)

Defina `variant` em um alvo `postgresql`:

```yaml
targets:
  - name: warehouse
    type: database
    driver: postgresql
    variant: redshift   # ou: citus
```

`variant: redshift` e `variant: citus` amostram só com `LIMIT`. `SQLConnector._effective_sampling_dialect()` transforma a chave no dialeto de amostragem. Só a amostragem muda: o driver SQLAlchemy continua `postgresql`, e `SET LOCAL statement_timeout` segue valendo na conexão do pool. Não há trava de licença própria para essa chave.

### Colunas pgvector não são amostradas

Colunas com `udt_name = 'vector'` não são amostradas e não geram achado. Se o tipo não puder ser lido do catálogo, a coluna não é pulada, salvo se o tipo declarado for `vector`. Um embedding é uma lista de números, não texto; amostrá-lo gastaria orçamento de varredura sem nada a detectar. A checagem é `SQLConnector.skip_column_for_sampling()`; não há chave YAML nem trava de licença própria. Depois da descoberta, `_enrich_postgresql_udt_names()` lê o `udt_name` em `information_schema.columns`, porque o SQLAlchemy pode devolver uma coluna pgvector sem tipo. Se essa consulta falhar, a descoberta segue sem ele.

### Wiring da sonda de exposição em vetores (issue #2488)

Módulo: `core/vector_exposure_probe.py`. Config: `config/loader.py` → `normalize_config` → `vector_probe` (`enabled`, `embedding_url`, `max_sample_rows`, `time_budget_seconds`).

**Caminho do scan:** `AuditEngine` injeta `_vector_probe` no config do target SQL (`core/engine.py`). Depois que o `SQLConnector` grava achados de coluna, `_save_postgres_posture` chama `collect_postgres_posture(..., vector_probe=..., database_findings=get_findings()[0], target_name=...)`. `_run_rag` roda o detector RAG e, com `enabled`, `enrich_rag_tables_for_posture`.

**Caminho do relatório:** `report/generator.py` → `_postgres_posture_rows` adiciona nas linhas `Kind: rag_table` as colunas *Derived from PII*, *V2 score*, *V2 rows sampled*, *V2 nearest row ids*.

V2 só roda quando `embedding_url` resolve para um cliente (hoje: `stub://<dim>` em testes/demo). Falhas são por tabela (`vector_probe_v2_status`) e não abortam a coleta de postura.

## Licença e direitos autorais

Veja [LICENSE](../LICENSE). Aviso de projeto e direitos autorais: [NOTICE](../NOTICE). Para formalizar direitos autorais e marca (registro, registradores): [COPYRIGHT_AND_TRADEMARK.md](COPYRIGHT_AND_TRADEMARK.md) ([pt-BR](COPYRIGHT_AND_TRADEMARK.pt_BR.md)).

**Guias relacionados:** [Início rápido](../QUICKSTART.pt_BR.md) · [Chave de API e troubleshooting](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md).
