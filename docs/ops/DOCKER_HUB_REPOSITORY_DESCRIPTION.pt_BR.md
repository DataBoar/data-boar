# Docker Hub — descrição do repositório (fonte para copiar/colar)

**English (canônico para colar no Hub UI):** [DOCKER_HUB_REPOSITORY_DESCRIPTION.md](DOCKER_HUB_REPOSITORY_DESCRIPTION.md)

**Objetivo:** O texto curto e a descrição longa no [Docker Hub](https://hub.docker.com/r/fabioleitao/data_boar) **não** ficam versionados no Git. O documento em inglês é a **fonte** para colar após cada release (passo 9 do ritual). Este arquivo é o **gêmeo pt-BR** da seção de **escolha**.

**Quando atualizar:** Logo após **`docker push`** / ritual podman de **`fabioleitao/data_boar:<semver>`** e **`latest`**. No Hub: cole **Short** + **Full** do **EN**. Mantenha este pt-BR alinhado (LCM). Ritual: [DOCKER_IMAGE_RELEASE_ORDER.pt_BR.md](DOCKER_IMAGE_RELEASE_ORDER.pt_BR.md) **passo 9**.

---

## Descrição curta (campo do Docker Hub, cerca de 100 caracteres)

No Hub, cole a linha em inglês do documento EN. Equivalente em pt-BR, só para referência:

```text
Data Boar — descoberta de dados e governança de risco corporativas (LGPD, GDPR, CCPA).
```

---

## O que faz

- **Chega nas suas fontes:** arquivos, **SQL**, **NoSQL**, **APIs**, **Power BI**, **Dataverse**, **SharePoint**, **SMB/NFS** e mais. Varre dentro de arquivos compactados (zip, tar, gz, 7z com extra opcional) e lida com encodings multilíngues e legados.
- **Encontra mais do que identificadores óbvios:** CPF, CNPJ (incluindo o formato alfanumérico novo), e-mail, telefone e dados de pagamento — mais **categorias sensíveis** (saúde, religião, opinião política, biométrico, genético: LGPD art. 5º II, GDPR art. 9) e **combinações de campos que podem reidentificar pessoas**. **Dados de menores** têm lógica de detector dedicada.
- **Metadados, não o dado:** registra onde algo foi encontrado e qual padrão casou. Não armazena nem exfiltra o dado pessoal em si.
- **Um motor dirigido por config:** um único arquivo YAML/JSON define alvos, regex, termos ML/DL, tags de norma e overrides de recomendação, sem mudar código para alinhar a outro framework.
- **Rode do seu jeito:** **CLI** one-shot, ou **REST API** (porta **8088**) com dashboard web; os scans podem ser agendados pela API.
- **Saídas que você entrega a um auditor:** relatórios **Excel**, **heatmaps**, **tendências** entre sessões e JSON de auditoria, com recomendações etiquetadas por norma.

## Aceleração Rust

**`boar_fast_filter`** é um acelerador Rust (PyO3) **embutido nesta imagem**. É um pré-filtro para três padrões de alto volume: **CPF, e-mail e números de cartão**. Num microbenchmark pinado e reproduzível em **200 mil linhas** (mesmo payload, contagens de hit idênticas: 100.000 dos dois lados) ficou **4,69×** mais rápido que o pré-filtro Python ([`tests/benchmarks/rust_prefilter_hotspot.json`](https://github.com/DataBoar/data-boar/blob/main/tests/benchmarks/rust_prefilter_hotspot.json), 2026-06-30). Esse número mede **o estágio do filtro isolado**; **não** é ganho ponta a ponta do scan. Os demais detectores, inclusive CNPJ, continuam em Python.

## Qual imagem puxar? (escolha)

A imagem **1.8.1.post2** **já está no Hub** (`latest` e `1.8.1.post2`, mesmo digest, **2026-12-31**).

**Uma imagem publicada, CPython free-threaded (`cp314t`).** No-GIL em runtime é **só Enterprise**: o entrypoint do container define `PYTHON_GIL=1` nos demais tiers. Não force `PYTHON_GIL=0`.

**Imagem atual no Hub (release `1.8.1.post2`):** **`latest`** e **`1.8.1.post2`** apontam para o **mesmo digest** (Linux/amd64, enviada **2026-12-31**):

`sha256:74fb60891aa39468c55556eba50942d6482b0a64db22e98217e50e4697fbf378` (Linux/amd64).

**Requisito de CPU mudou:** esta imagem exige **x86-64-v2 ou mais recente** (SSE4.2 / POPCNT). **Não** roda em CPU antiga sem POPCNT (por exemplo máquinas classe Celeron 900). Nesses hosts, fixe a tag **`1.7.4.post12`** (imagem GIL, roda em qualquer x86-64).

**Forma do runtime:** build multi-stage → **`python:3.14-slim`** + CPython 3.14 free-threaded (instalado com `uv`) → **`gcr.io/distroless/cc-debian13:nonroot`** (uid **65532**, sem shell / sem apt). **`boar_fast_filter`** (acelerador Rust) vem **embutido**. SQLAlchemy é puro-Python nesta imagem (sem extensão C), então o import não religa o GIL.

**Release:** [GitHub Release v1.8.1.post2](https://github.com/DataBoar/data-boar/releases/tag/v1.8.1.post2) · PyPI [`data-boar 1.8.1.post2`](https://pypi.org/project/data-boar/1.8.1.post2/). Confirme o **`pyproject.toml`** e as [GitHub Releases](https://github.com/DataBoar/data-boar/releases) para o pareamento exato.

Não existe tag **`-nogil`** no Hub. A **`1.7.4.post12`** histórica é GIL e roda em qualquer x86-64.

---

## Tags (referência rápida)

| Tag | Papel |
| --- | ----- |
| **`fabioleitao/data_boar:latest`** | Build publicado mais recente (mesmo digest que **`1.8.1.post2`**) |
| **`fabioleitao/data_boar:1.8.1.post2`** | Imagem imutável atual (free-threaded **`cp314t`** / distroless / **x86-64-v2+**) |
| **`fabioleitao/data_boar:1.8.1.post1`** | Imagem da release anterior (2026-12-24, histórica) |
| **`fabioleitao/data_boar:1.8.0`** | Imagem GA da linha 1.8.0 (2026-11-01, histórica) |
| **`fabioleitao/data_boar:1.7.4.post12`** | Imagem anterior: GIL, roda em qualquer x86-64 (**popcnt=0**); fixe-a em CPU antiga |
| **`fabioleitao/data_boar:1.7.4`** | Imagem GA de junho/2026 (histórica) |

## Início rápido

Prepare um diretório com `config.yaml` e monte-o em `/data`. O comando `docker run` atual está no [documento EN](DOCKER_HUB_REPOSITORY_DESCRIPTION.md) e em [DEPLOY.pt_BR.md](../deploy/DEPLOY.pt_BR.md).

## Autoria e segurança

- **Autor / copyright:** **Fabio Leitao** — [LICENSE](https://github.com/DataBoar/data-boar/blob/main/LICENSE) (BSD-3-Clause).
- **Perfil profissional:** acrescente a URL do LinkedIn no editor da **Full description** do Hub ao publicar (não coloque URLs de perfil pessoal neste arquivo versionado).
- **Segurança:** relato de vulnerabilidades — [SECURITY.md](https://github.com/DataBoar/data-boar/blob/main/SECURITY.md).

---

## Checklist do mantenedor (contra drift)

1. Envie as tags da imagem conforme [DOCKER_IMAGE_RELEASE_ORDER.pt_BR.md](DOCKER_IMAGE_RELEASE_ORDER.pt_BR.md) (tags **estáveis** / **`.postN`**, que o cliente pode puxar; pushes de prévia **`-beta`** / **`-rc`** **não** exigem atualizar o texto público do Hub).
2. No Docker Hub, em **Repository → General → Edit**, cole a **Short** (uma linha) e a **Full** (o bloco inteiro do documento EN). **Substitua a Full description inteira**; não corrija um parágrafo no meio, senão seções antigas sobrevivem.
3. Depois de colar, abra a página pública e **confira visualmente** a seção de escolha da imagem (não só a tabela de tags) e a prévia da Short.
4. Atualize [today-mode/PUBLISHED_SYNC.pt_BR.md](today-mode/PUBLISHED_SYNC.pt_BR.md) ([EN](today-mode/PUBLISHED_SYNC.md)), protegido por **`tests/test_published_sync.py`**.
5. Revise os textos voltados ao **cliente**: a linha de release atual em [README.md](../../README.md) / [README.pt_BR.md](../../README.pt_BR.md), o checklist do [VERSIONING.md](../VERSIONING.md) e os rascunhos de marcos ou redes sociais que citem uma versão.

**Checklist / versão nos artefatos:** [VERSIONING.md](../VERSIONING.md) · [PUBLISHED_SYNC.md](today-mode/PUBLISHED_SYNC.md).
