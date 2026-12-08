# Extras opcionais

**English:** [PACKAGING_EXTRAS.md](PACKAGING_EXTRAS.md)

## Catálogo de extras do PyPI / pipx

`pipx install data-boar` (ou `pip install data-boar`) instala só o núcleo. Cada banco, compartilhamento ou formato especial abaixo precisa do seu **extra**. Escolha os extras dos alvos do seu `config.yaml`, instale com os comandos abaixo da tabela e confira com `data-boar --check-extras`.

<!-- extras-catalog:begin -->

| Extra | Habilita | Dependência do sistema | Licença |
|---|---|---|---|
| `postgres` | Alvos PostgreSQL (`driver: postgresql`) | nenhuma | open-core |
| `mysql` | Alvos MySQL (`driver: mysql`) | nenhuma | open-core |
| `mariadb` | Alvos MariaDB com o driver nativo (`driver: mariadb`) | Linux e macOS: MariaDB Connector/C e um compilador C (o PyPI não tem wheel para Linux) | open-core |
| `mssql` | Alvos SQL Server com pymssql (`driver: mssql`, `mssql+pymssql`) | nenhuma no Linux x86_64 | commercial |
| `mssql-pymssql` | O mesmo que `mssql` (apelido) | nenhuma no Linux x86_64 | commercial |
| `mssql-pyodbc` | Alvos SQL Server por ODBC (`driver: mssql+pyodbc`) | unixODBC (`libodbc.so.2`) no Linux; para conectar, um driver ODBC do SQL Server (não testado aqui) | commercial |
| `oracle` | Alvos Oracle (`driver: oracle`, modo thin) | nenhuma | commercial |
| `sql-community` | Pacote: `postgres`, `mysql`, `mariadb` | como `mariadb` | open-core |
| `sql-all` | Pacote: todos os drivers SQL acima | como `mariadb` e `mssql-pyodbc` | commercial |
| `nosql` | Alvos MongoDB e Redis (`driver: mongodb`, `redis`) | nenhuma | open-core |
| `bigdata` | Alvos Snowflake (`driver: snowflake`) | nenhuma | commercial |
| `shares` | Compartilhamentos SMB/CIFS e WebDAV, SharePoint com NTLM | nenhuma | commercial |
| `compressed` | Arquivos `.7z` | nenhuma | open-core |
| `dl` | Detecção por aprendizado profundo (sentence-transformers) | nenhuma | open-core |
| `detection-fuzzy` | Correspondência aproximada de nome de coluna (`sensitivity_detection.fuzzy_column_match`) | nenhuma | open-core |
| `richmedia` | OCR de imagens e metadados de áudio, vídeo e HEIC | OCR: o programa `tesseract` | commercial |
| `dataformats` | Arquivos Parquet, Avro e DBF | nenhuma | commercial |
| `legacy-doc` | Texto do corpo de arquivos `.doc` (mammoth; o Word 97-2003 binário costuma ficar vazio) | nenhuma | open-core |
| `grc-dashboard` | Painel GRC (Streamlit) | o programa `git` (GitPython) | open-core |
| `otel` | Exportação OpenTelemetry (traces, métricas, logs) | nenhuma | open-core |

<!-- extras-catalog:end -->

As dependências do sistema foram medidas em Linux x86_64 com Python 3.12 (`python:3.12-slim`, sem pacote de sistema acrescentado). Windows e macOS não foram medidos, salvo quando a célula diz.

Instalar um extra nunca exige licença. `commercial` quer dizer que o recurso que ele habilita precisa de licença comercial quando `licensing.mode: enforced`.

`pipx install data-boar` sem extra **não** instala nenhum driver SQL: o núcleo lê arquivos e SQLite apenas.

Comandos (as aspas duplas funcionam no bash, zsh, PowerShell e `cmd.exe`):

- Instalação nova com dois extras: `pipx install "data-boar[postgres,shares]"`
- Já instalado pelo pipx, acrescentar um: `pipx inject data-boar "data-boar[otel]"`
- Seu próprio virtualenv: `pip install "data-boar[postgres]"`
- Conferir o que está instalado: `data-boar --check-extras` (também depois de `pipx upgrade data-boar`)

**`mariadb`, `sql-community` e `sql-all` no Linux e no macOS:** precisam do MariaDB Connector/C e de um compilador C, porque o PyPI não tem wheel do `mariadb` para Linux. Para PostgreSQL e MySQL sem compilar nada, use `"data-boar[postgres,mysql]"`.

**Acelerador Rust:** `boar_fast_filter` é recurso Pro+. **Não** é extra e **não** vem pelo PyPI; sem ele, a varredura segue pelo caminho Python de regex (fail-soft: o conector registra uma falha com a dica de instalação e a varredura continua). Canal de distribuição e termos: veja a [#2185](https://github.com/DataBoar/data-boar/issues/2185).

**`[noavx]` não é extra do PyPI:** é o canal wheelhouse para CPUs antigas ([#929](https://github.com/DataBoar/data-boar/issues/929)).

## Pacotes nativos (RPM/DEB, Python embutido)

### Resumo

Documentação da receita suportada para extras opcionais quando instalar o Data Boar via pacotes nativos (.rpm, .deb, .apk, .pkg.tar.zst). O pacote nativo contém apenas o Python embutido; extras opicionais requerem um venv com `--system-site-packages` sobre o Python embutido.

### Receita Suportada

A abordagem documentada é criar um venv sobre o Python embutido e instalar extras ali:

```bash
# Criar venv com site packages do sistema sobre o Python embutido
python3 -m venv --system-site-packages ~/databoar-xvenv

# Ativar o venv
source ~/databoar-xvenv/bin/activate

# Instalar Data Boar extras com status documentado
pip install "data-boar[nosql]"       # instala pymongo, redis
pip install "data-boar[dataformats]" # instala pyarrow, fastavro, dbfread
pip install "data-boar[compressed]"  # pode falhar: dependência brotli
pip install "data-boar[dl]"          # pode falhar: safetensors, Rust build
```

### Tabela Extra × Status (Evidência de AlmaLinux 9.8, data-boar-1.8.0.x86_64.rpm)

|| Extra | Resultado no venv | Dependências Sistema |
||---|---|---|
|| `nosql` (pymongo 4.19.0, redis 8.1.0) | ✅ Instala e importa | — |
|| `dataformats` (pyarrow 26.0.1, fastavro 1.13.1, dbfread 2.0.7) | ✅ Instala e importa | — |
|| `mssql` (pymssql 2.3.13) | ✅ Instala, ❌ importa falha | `libsybdb.so.5` (biblioteca FreeTDS; dnf/EPEL não testado) |
|| `compressed` (py7zr) | ❌ Falha | `brotli` falha em build de fonte (sem cp314t wheel; sem gcc/cmake no VM) |
|| `dl` (sentence-transformers) | ❌ Falha | `safetensors` falha em build de fonte (sem Rust no VM) |

**Não testado**: `richmedia`, `shares`, `detection-fuzzy`, `bigdata`

### Dependências Sistema por Extra

|| Extra | Dependência Sistema | Método de Instalação |
||---|---|---|
|| `mssql` | FreeTDS (`libsybdb.so.5`) | dnf/EPEL ou compilar de fonte |
|| `compressed` | brotli development | gcc/cmake para build de fonte, ou wheel pré-compilado |
|| `dl` | toolchain Rust | `dnf install rust` ou build de fonte |

### Cobertura de Formato

Atualmente documentado e testado em: **AlmaLinux 9.8 (formato RPM)**

Ainda não testado: `.deb` (Debian/Ubuntu), `.apk` (Alpine), `.pkg.tar.zst` (Arch)

**Decisão requerida** (veja PLAN_PACKAGING_EXTRAS.md): Publicar subpackages como assets de release, manter receita venv-only, ou ambos. Estratégia para extras `compressed` e `dl` (wheels cp314t ou documentar prerequisito de compilador).

### Executar Scans do Venv

Para confirmar que um scan usa os módulos do venv (não apenas import funciona):

```bash
# Ativar venv
source ~/databoar-xvenv/bin/activate

# Verificar módulos são importáveis
python -c "import pymongo; import pyarrow; import py7zr"  # verificar cada extra

# Executar scan do Data Boar
data-boar scan -- --demo
```

Registre o comando exato usado e verifique se o scan identifica os módulos extras.
