# Data Boar — início rápido (cerca de 5 minutos)

**English:** [QUICKSTART.md](QUICKSTART.md)

**Público:** DPO, jurídico, compliance ou patrocinador de TI que quer **ver um resultado** antes de ler o manual completo.

**Aprofundar depois:** [docs/USAGE.pt_BR.md](docs/USAGE.pt_BR.md) (operador) · [docs/TECH_GUIDE.pt_BR.md](docs/TECH_GUIDE.pt_BR.md) (integrador) · [docs/pitch/INDEX.pt_BR.md](docs/pitch/INDEX.pt_BR.md) (narrativa por papel)

---

## O que você vai conseguir

Ao final deste roteiro você terá:

1. O motor rodando (Docker **ou** Python local).
2. Uma varredura de demonstração em pasta de teste do repositório.
3. O **dashBOARd** no navegador com achados e mapa de calor.

O Data Boar **não substitui** assessoria jurídica; produz **sinais técnicos** para triagem.

---

## Pré-requisitos (mínimo)

| Caminho | Você precisa de |
| ------- | ---------------- |
| **A — Docker (recomendado com TI)** | [Docker Desktop](https://www.docker.com/products/docker-desktop/) instalado e em execução |
| **B — Python local (TI no mesmo PC)** | [uv](https://docs.astral.sh/uv/) + Git; Python **3.12+** (o `uv sync` resolve o restante) |

**Sem YAML do zero:** copie um [config de amostra](deploy/samples/config.starter-lgpd-eval.yaml) **ou** gere alvos a partir de planilha — [docs/ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md](docs/ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md).

---

## Caminho 0 — Zero-config (`pip` / `pipx` + `--demo`)

> **Windows e nunca usou terminal/Python?** Use o guia completo **sem Docker** (passo a passo): **[docs/QUICKSTART_WINDOWS.md](docs/QUICKSTART_WINDOWS.md)**.

Sem `config.yaml`, sem Docker, sem YAML — corpus **sintético** embutido (atalho para quem já tem Python no PATH):

```powershell
pip install data-boar
data-boar --demo
```

A mesma demo sem passo de venv se você já tem [uv](https://docs.astral.sh/uv/): **`uvx data-boar --demo`**.

No Windows, o fluxo **recomendado** para não-técnicos é **pipx** — veja o [guia Windows](docs/QUICKSTART_WINDOWS.md).

**Linux via pipx:** em Debian/Ubuntu e Fedora com Python >=3.12 disponível, `pipx install data-boar` costuma ser direto. Na família RHEL9 e em Alpine/musl há 1 pré-passo de onboarding — veja [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) antes do `pipx install`.

<!-- extras-quick:begin -->

**Vai varrer um banco, um compartilhamento ou um formato especial? Acrescente o extra** ([catálogo completo](docs/PACKAGING_EXTRAS.pt_BR.md)):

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

**macOS via Homebrew (tap próprio):** `brew tap DataBoar/databoar && brew install data-boar`, depois `data-boar --demo`. Usa o Python do Homebrew (pip num venv) — sem interpretador embarcado. Detalhes: [docs/ops/HOMEBREW_TAP.pt_BR.md](docs/ops/HOMEBREW_TAP.pt_BR.md).

Abra [http://127.0.0.1:8088/pt-br/](http://127.0.0.1:8088/pt-br/) — achados de demonstração já carregados.

**No clone (desenvolvimento):** `uv sync` na raiz, depois `uv run python main.py --demo` ou `.\scripts\demo.sh`.

---

## Caminho A — Docker (menos fricção para não desenvolvedores)

Execute na **raiz do clone** (ajuste o caminho do repositório):

```powershell
cd C:\caminho\para\data-boar
mkdir -Force data | Out-Null
Copy-Item deploy\samples\config.starter-lgpd-eval.yaml data\config.yaml
docker pull fabioleitao/data_boar:latest

# O Docker Desktop suporta --network host somente a partir da 4.34 (desligado por padrão: Configurações > Recursos > Rede); não testado aqui. Caso contrário, use o proxy sidecar (sem chave de API).
# Salve nesta pasta o compose.yaml da seção 3.1 de docs/deploy/DEPLOY.pt_BR.md e rode:
docker compose -f compose.yaml up -d
# http://127.0.0.1:8080
```

**Não testado** no Docker Desktop.

> **Docker Desktop (macOS/Windows):** `--network host` é suportado somente a partir do Docker Desktop 4.34 e está desligado por padrão (Configurações > Recursos > Rede); não testado aqui. Caso contrário, use o Compose com **proxy sidecar** de [docs/deploy/DEPLOY.pt_BR.md](docs/deploy/DEPLOY.pt_BR.md) ("publicar uma porta sem `--network host`") em vez disso. A imagem escuta em `0.0.0.0` por padrão e **recusa a subida** (código 2) quando você publica uma porta sem chave de API — veja [docs/ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md](docs/ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md).

<details>
<summary>Linux / macOS (bash)</summary>

```bash
cd /caminho/para/data-boar
mkdir -p data
cp deploy/samples/config.starter-lgpd-eval.yaml data/config.yaml
docker pull fabioleitao/data_boar:latest

# Linux: compartilhe a rede do host (sem chave de API).
docker run -d --name data-boar-quickstart --network host \
  -e API_HOST=127.0.0.1 \
  -v "$PWD/data:/data" \
  -e CONFIG_PATH=/data/config.yaml \
  fabioleitao/data_boar:latest
```

</details>

1. Peça à TI para ajustar os caminhos em `data\config.yaml` (pastas reais **ou** use o [Caminho B](#caminho-b--python-local-para-desenvolvedor--ti-técnico) com a pasta de demo), e defina `report.output_dir` e `sqlite_path` sob `/data` (por exemplo `/data/reports` e `/data/audit_results.db`) para que relatórios e banco da sessão fiquem no volume montado.
2. Abra no navegador: [http://localhost:8088/pt-br/](http://localhost:8088/pt-br/) (ou `/en/`).
3. No dashBOARd, dispare uma varredura (botão de scan) ou siga a ajuda embutida em **Ajuda / Help**.

Detalhes de volume e persistência: [docs/DOCKER_SETUP.pt_BR.md](docs/DOCKER_SETUP.pt_BR.md).

---

## Caminho B — Python local (para desenvolvedor / TI técnico)

Ideal para validar o produto **sem** expor dados reais: usamos a pasta sintética `tests/data/homelab_synthetic/`.

```powershell
cd C:\caminho\para\data-boar
uv sync
```

Crie `quickstart.config.yaml` na raiz do clone com:

```yaml
targets:
  - name: demo-lab
    type: filesystem
    path: tests/data/homelab_synthetic
    recursive: true
```

Suba o dashBOARd e aceite HTTP explícito em laboratório (não use em produção sem TLS):

```powershell
uv run python main.py --web --config quickstart.config.yaml --allow-insecure-http
```

1. Abra [http://127.0.0.1:8088/pt-br/](http://127.0.0.1:8088/pt-br/).
2. Inicie uma varredura pela interface.
3. Confira o relatório Excel / heatmap na pasta de saída configurada (padrão relativo ao config — ver [docs/USAGE.pt_BR.md](docs/USAGE.pt_BR.md)).

**Sucesso:** aparecem achados de exemplo (padrões de documento fictícios). Se a lista estiver vazia, confira se `path` aponta para a pasta correta e se a varredura terminou sem erro no log do terminal.

---

## Próximos passos (5–30 minutos)

| Objetivo | Onde ir |
| -------- | ------- |
| Escopo real (pastas, bancos, shares) | [deploy/samples/README.pt_BR.md](deploy/samples/README.pt_BR.md) + import CSV em [docs/ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md](docs/ops/SCOPE_IMPORT_QUICKSTART.pt_BR.md) |
| Mapa “quem lê o quê” | [docs/AUDIENCE_GUIDE.pt_BR.md](docs/AUDIENCE_GUIDE.pt_BR.md) |
| Marco regulatório (LGPD, GDPR, amostras) | [docs/COMPLIANCE_FRAMEWORKS.pt_BR.md](docs/COMPLIANCE_FRAMEWORKS.pt_BR.md) |
| Referência completa de flags e API | [docs/USAGE.pt_BR.md](docs/USAGE.pt_BR.md) |
| Arquitetura e conectores | [docs/TECH_GUIDE.pt_BR.md](docs/TECH_GUIDE.pt_BR.md) |

---

**Mantenedores:** gate de integridade em [CONTRIBUTING.md](CONTRIBUTING.md).
