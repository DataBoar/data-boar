# Docker Setup: MCP, build, push e deploy

**English:** [DOCKER_SETUP.md](DOCKER_SETUP.md)

Execute estes passos em um terminal onde o **Docker** esteja disponível (ex.: PowerShell ou CMD após iniciar o Docker Desktop).

**Imagem pré-construída:** A aplicação é publicada no Docker Hub como `fabioleitao/data_boar:latest` ([hub.docker.com/r/fabioleitao/data_boar](https://hub.docker.com/r/fabioleitao/data_boar)). Você pode usar `docker pull` e executar essa imagem em vez de construir a partir do código (veja [README](../README.md) e [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md))). A imagem inclui as funcionalidades atuais (detecção de sensibilidade híbrida regex + ML + DL opcional; termos de treino ML/DL configuráveis via `ml_patterns_file`, `dl_patterns_file` ou `sensitivity_detection` no config — veja [SENSITIVITY_DETECTION.pt_BR.md](SENSITIVITY_DETECTION.pt_BR.md)).

## Persistência de dados (volume `/data`)

A imagem padrão define **`CONFIG_PATH=/data/config.yaml`**. O **SQLite** da sessão, os **relatórios Excel** e os **heatmaps** são gravados nos caminhos dessa config, e caminhos relativos são resolvidos contra o diretório de trabalho do processo (**`/app`** na imagem, não a pasta do arquivo de config). Para mantê-los no volume montado, defina `sqlite_path` e `report.output_dir` como caminhos absolutos sob `/data` (como em `deploy/config.example.yaml`). Os logs de auditoria em `api.audit_logs.directory` são a exceção: valor relativo é resolvido contra a pasta do arquivo de config. Sem essa chave, os logs de auditoria vão para o diretório de trabalho (`/app`). **Sem bind mount**, esses arquivos ficam na camada do container e **se perdem** ao remover o container. Use sempre **`-v <pasta_host>:/data`** com a mesma pasta no host para config e saídas (os exemplos abaixo usam `${PWD}/data:/data`). No Compose, o override deve montar o mesmo caminho — veja [deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md).

**Atualizando sua imagem local:** Para atualizar o Docker Desktop com a versão atual do repositório, faça pull da imagem e reinicie o(s) container(es):

```powershell
# O Docker Desktop suporta --network host somente a partir da 4.34 (desligado por padrão: Configurações > Recursos > Rede); não testado aqui. Caso contrário, use o proxy sidecar (sem chave de API).
# Salve nesta pasta o compose.yaml da seção 3.1 de deploy/DEPLOY.pt_BR.md e rode:
docker compose -f compose.yaml pull
docker compose -f compose.yaml up -d
# http://127.0.0.1:8080
```

**Não testado** no Docker Desktop. No **Linux**, rode o container único na rede do host (sem chave de API):

```bash
docker pull fabioleitao/data_boar:latest
docker rm -f data-boar-audit
docker run -d --name data-boar-audit --network host -e API_HOST=127.0.0.1 -v "${PWD}/data:/data" -e CONFIG_PATH=/data/config.yaml fabioleitao/data_boar:latest
```

Repita sempre que quiser usar uma nova versão publicada no Docker Hub (ex.: após releases ou atualizações no repositório).

## Extras e licenciamento em pool (`/extras` + `DATA_BOAR_MACHINE_SEED`)

A imagem publicada é **enxuta de propósito**: instala só os grupos SQL base do `pyproject.toml` — **`sql-community`**, **`mssql`** (pymssql) e **`oracle`**. **Não** embute todos os extras opcionais (sem fat image, sem matriz de imagens, sem exigir `FROM` da nossa imagem + rebuild por cliente). SQL Server via ODBC usa o extra **`mssql-pyodbc`** (monte em `/extras` quando preciso — #1588).

| Na imagem (base) | Via montagem em runtime |
| ---------------- | ----------------------- |
| `sql-community`, `mssql`, `oracle` (e pacotes) | `nosql`, `shares`, `mssql-pyodbc`, `mssql-pymssql` (alias), `compressed`, `dataformats`, `richmedia`, `dl`, `bigdata`, `grc-dashboard`, … |

**Extensão em runtime (sem shell, sem pip na imagem):**

1. Gere o pack de wheels ABI-compatível com o script do repositório (ele lê o extra de `[project.optional-dependencies]` no `pyproject.toml`):

   ```bash
   python3 scripts/build_extras_pack.py --extra nosql --out ./extras-pack
   ```

   O Python da imagem é **cp314t** (3.14 free-threaded), então o script resolve wheels com `--python-version 3.14 --implementation cp --abi cp314t`, confere todas as tags `WHEEL` e grava `extras-pack.json` com o inventário. Um pack com wheels de GIL ligado ou de outra minor é recusado antes da montagem. No `nosql`, os pacotes são **`pymongo`** (MongoDB) e **`redis`** (Redis), além do **`dnspython`**, de que o `pymongo` depende. As versões e os hashes das wheels vêm do `uv.lock`, e o pip roda com `--require-hashes`. O script normaliza as permissões (diretórios `0755`, arquivos `0644`, executáveis continuam executáveis) para o usuário da imagem **UID 65532** ler o pack mesmo com umask `007` no host; um pack montado de outro lugar também precisa estar legível por esse UID.
2. Monte somente leitura: `-v /caminho/extras-pack:/extras:ro` (uid nonroot **65532**; sem `--user 0`).
3. A imagem define **`PYTHONPATH=/extras:/app`** (`/extras` primeiro, depois `/app`) e **`VOLUME ["/extras"]`**.

## Varredura de MongoDB e Redis com o pack `nosql` (#2518)

Exemplo de `config.yaml` (o pack só fornece os conectores):

```yaml
targets:
  - name: Cache Redis
    type: database
    driver: redis
    host: redis
    port: 6379
    allow_private_networks: true  # opt-in para rede lab/privada (#832)
  - name: Clientes MongoDB
    type: database
    driver: mongodb
    host: mongodb
    port: 27017
    database: customers
    allow_private_networks: true
```

**Docker / podman run** (os dois runtimes usam a mesma sintaxe de montagem):

```bash
python3 scripts/build_extras_pack.py --extra nosql --out ./extras-pack
mkdir -p data && cp config.yaml data/ && chmod 644 data/config.yaml
# O usuário da imagem (UID 65532) grava os resultados em ./data:
sudo chown 65532:65532 data
# A rede onde os hosts dos seus alvos resolvem:
docker run --rm --network minha-rede \
  -v "$PWD/extras-pack:/extras:ro" -v "$PWD/data:/data" \
  fabioleitao/data_boar:latest main.py --config /data/config.yaml
# podman: sem o chown antes, a opção U cuida disso:
podman run --rm --network minha-rede \
  -v "$PWD/extras-pack:/extras:ro" -v "$PWD/data:/data:U" \
  fabioleitao/data_boar:latest main.py --config /data/config.yaml
```

Isso roda uma varredura e termina. No `config.yaml`, defina `sqlite_path: /data/audit_results.db` e `report.output_dir: /data`, para os resultados ficarem em `./data`.

**Docker Swarm (stack):** gere o pack em cada nó (ou em storage compartilhado) e aplique o stack base com o override [deploy/docker-compose.extras-nosql.example.yml](../deploy/docker-compose.extras-nosql.example.yml):

```bash
docker stack deploy -c deploy/docker-compose.yml \
  -c deploy/docker-compose.extras-nosql.example.yml data-boar-audit
```

**Kubernetes:** o mesmo pack é montado somente leitura em `/extras` com volume `hostPath` — exemplo completo em [deploy/kubernetes/extras-nosql.example.yaml](../deploy/kubernetes/extras-nosql.example.yaml); preencha `targets` em `deploy/kubernetes/configmap.yaml` (ele vem vazio, então nada é varrido) e coloque o pack em `/srv/data-boar/extras-pack` em cada nó que pode receber o pod. Depois, `kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/extras-nosql.example.yaml`, e inicie a varredura com `kubectl exec deploy/data-boar-nosql -- python main.py --config /data/config.yaml`. Sem cluster, o `podman play kube` executa esse YAML de Kubernetes localmente com `--configmap`.

Depois de montar, confirme com `python main.py --check-extras` dentro do container: a linha `nosql` mostra origem `/extras`. Veja também [deploy/README.md](../deploy/README.md).

**Diagnóstico primeiro:** `python main.py --check-extras` lista cada extra × estado × origem (imagem vs `/extras`). O smoke pós-build (`scripts/docker/docker-image-smoke.sh`) **falha** se algum extra com `in_artifact: true` no `EXTRAS_MANIFEST.json` não importar.

**ABI incompatível:** pack da minor/variante errada falha **alto na inicialização** (fail-closed), não como conector ausente em silêncio.

**`DATA_BOAR_MACHINE_SEED`:** declarado na imagem (vazio por padrão). Defina um segredo estável para pools **Enterprise** para o fingerprint não mudar a cada `docker run`. Deixe vazio em **Pro / Pro+** (contagem por hostname). Veja [LICENSING_SPEC.pt_BR.md](LICENSING_SPEC.pt_BR.md).

Issues relacionadas: **#1400**, **#1401**, **#1399**, **#1402**, **#1409**.

## Imagem free-threaded e gate de GIL por licença

O **Dockerfile** (`:latest` no Hub após o próximo publish da imagem) instala **CPython 3.14 free-threaded** (`python3.14t`, ABI **cp314t**). **Não** há uma segunda imagem com GIL sempre ligado.

**O que não muda:** recall do detector em relação à imagem GIL anterior (mesmos achados no mesmo corpus). O **teto** de workers continua sendo o tier de licença (`core/engine.py`).

**O que muda:** piso de CPU é **x86-64-v2+** (não Celeron 2009 com `popcnt=0`). SQLAlchemy vai **puro-Python** (`DISABLE_SQLALCHEMY_CEXT=1`) para um C ext não religar o GIL. **Não** use `PYTHON_GIL=0` para manter um C ext.

**Gate de licença (ENTRYPOINT do container):** Distroless não tem shell. A imagem roda `python3.14t -m core.licensing.gil_container_gate`, resolve o mesmo tier que `get_runtime_tier_for_features` e faz **`execve`** de um interpretador novo com **`PYTHON_GIL=1`**, salvo se o tier for **exatamente Enterprise**. OPEN, Community, Std, Pro, Pro+ e **Partner** ficam com GIL. Lab: `licensing.mode: open` e `licensing.effective_tier: enterprise` para exercitar no-GIL. O HEALTHCHECK **não** passa por esse gate.

**CMD/args fora de Enterprise (fail-closed):** `args` de Compose/K8s que fariam o CPython ignorar `PYTHON_GIL` são **removidos** antes do `execve`: `-X gil=*`, `-Xgil=*`, `-E`, `-I` e clusters como `-EI` (`-s` permanece). Tokens depois de `--` **não** são removidos. **Enterprise** mantém essas flags. YAML ilegível ou ausente → **GIL ligado** (config vazia é **OPEN** de lab, não Enterprise; exceções em `resolve_tier` → **Community**). `DATA_BOAR_CONTAINER_PYTHON` é **ignorado** a menos que seja exatamente `/usr/local/bin/python3.14t` (sem trocar o interpretador via env). Código: `core/licensing/gil_container_gate.py`. Armadilhas: [TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md](ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md) §8.

**Tamanho:** a camada publicada usa o mesmo `collect-runtime-rootfs.sh` + distroless da imagem Hub anterior (~309 MB). Uma árvore local de **1,25 GB** era resto de builder sem poda — não o blob pretendido no Hub. Meça o tamanho comprimido no próximo publish e explique qualquer delta restante lá.

**Inspecionar o interpretador sem o gate:** `docker run --rm --entrypoint /usr/local/bin/python3.14t IMAGE -c 'import sys; print(sys._is_gil_enabled())'`.

---

## 1. Conectar o Cursor ao Docker Desktop MCP

### Opção A – MCP integrado do Docker Desktop (se disponível)

1. Abra **Docker Desktop** → **Settings** → **Features in development** (ou **Beta**).
1. Ative **MCP** / **MCP Toolkit** se estiver presente.
1. Anote o endpoint MCP (ex.: `npipe://...` no Windows).
1. Em **Cursor** → **Settings** → **MCP** → **Add server**:
   - Name: `docker`
   - Command / URL: use o endpoint do Docker Desktop (ou `docker-mcp` se ele fornecer um CLI).

### Opção B – Instalador MCP do Cursor

```powershell
npm install -g @cursor/mcp-installer
cursor-mcp init
cursor-mcp install docker
cursor-mcp list
```

Depois adicione o servidor Docker MCP em Cursor Settings → MCP usando o caminho exibido por `cursor-mcp list`.

### Opção C – Docker MCP manual

Se você usa um MCP Docker da comunidade (ex.: `cursor-docker-mcp`), adicione-o em Cursor Settings → MCP com o command/args do servidor.

### Docker Hub MCP (recomendado para checagens “pré-push”, sem navegação manual)

Se você já criou um **Personal Access Token (PAT)** dedicado no Docker Hub (com expiração, ex.: 90 dias), dá para usar um MCP de **Docker Hub** para checar rapidamente:

- quais **namespaces** você tem acesso,
- se um **repositório** existe,
- quais **tags** existem (e em quais arquiteturas/OS),
- metadados de um tag (digest, last pushed, etc.).

Isso é útil para automações humanas “token-aware” (menos cliques e menos copy/paste): antes de um push, você confirma se a tag esperada já existe, e depois do push você valida que ela apareceu.

**Importante (segurança):**

- **Não** salve o PAT em arquivos rastreados (`docs/`, `scripts/`, `.env` versionado). Use o storage de **secrets do MCP** (Cursor/Docker Desktop) ou variáveis de ambiente locais.
- Rotacione o PAT na cadência definida (ex.: 90 dias) e mantenha o escopo mínimo (somente o que o MCP precisa).
- **Least privilege recomendado:** `read/write` costuma ser suficiente para checagens e publicação; **evite `delete`** (você já fez isso) para reduzir risco de remoção acidental.

Se você estiver usando o catálogo MCP do Docker, o servidor costuma se chamar **`dockerhub`** e pede:

- `dockerhub.username` (público, ex.: seu usuário Docker Hub)
- secret `dockerhub.pat_token` (o PAT — **nunca** comitar)

**Formato do secret:** em algumas integrações, o `dockerhub.pat_token` precisa vir como `namespace:PAT` (ex.: `fabioleitao:<pat>`). Se a checagem do namespace falhar com erro “missing part #2”, é forte indício de que o MCP está recebendo apenas uma das partes.

---

## 2. Construir a imagem (modo API web)

O Dockerfile usa build multi-stage (imagem de runtime mínima; ferramentas de build apenas no estágio de build). A partir da **raiz do projeto**:

```powershell
cd c:\Users\<username>\Documents\dev\data-boar

docker build -t data_boar:latest .
```

Padrão: API web + frontend. O CLI continua disponível via override de `--entrypoint` (veja [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md))).

---

## 3. Tag e push para o Docker Hub (fabioleitao)

Use suas credenciais do Docker Hub (usuário `fabioleitao` e senha ou Access Token).

```powershell
# Tag para Docker Hub
docker tag data_boar:latest fabioleitao/data_boar:latest

# Login (use seu usuário Docker Hub e Access Token como senha)
docker login
# Username: fabioleitao
# Password: <sua senha ou Access Token>

# Push
docker push fabioleitao/data_boar:latest
```

Opcional: enviar uma tag de versão. Troque `<version>` pela versão que você está lançando, nunca por uma já publicada:

```powershell
docker tag data_boar:latest fabioleitao/data_boar:<version>
docker push fabioleitao/data_boar:<version>
```

Login não interativo com token:

```powershell
echo YOUR_ACCESS_TOKEN | docker login -u fabioleitao --password-stdin
docker push fabioleitao/data_boar:latest
```

---

## 4. Implantar um container local (API web)

O config fica em `data/config.yaml`. Execute:

```powershell
cd c:\Users\<username>\Documents\dev\data-boar

# O Docker Desktop suporta --network host somente a partir da 4.34 (desligado por padrão: Configurações > Recursos > Rede); não testado aqui. Caso contrário, use o proxy sidecar (sem chave de API).
# Salve nesta pasta o compose.yaml da seção 3.1 de deploy/DEPLOY.pt_BR.md
# (para rodar o seu build local, troque nele a imagem por data_boar:latest) e rode:
docker compose -f compose.yaml up -d
# http://127.0.0.1:8080
```

**Não testado** no Docker Desktop.

No **Linux**, basta o container único na rede do host (sem chave de API):

```bash
docker run -d --name data-boar-audit --network host -e API_HOST=127.0.0.1 -v "$(pwd)/data:/data" -e CONFIG_PATH=/data/config.yaml data_boar:latest
```

Com Compose no Linux, veja a seção 4 de [deploy/DEPLOY.pt_BR.md](deploy/DEPLOY.pt_BR.md) (`./data/config.yaml` precisa existir; o override monta `./data` em `/data`).

Para **Docker Swarm** ou **Kubernetes**, veja [deploy/DEPLOY.md](deploy/DEPLOY.md) ([pt-BR](deploy/DEPLOY.pt_BR.md)).

---

## 5. Acesso

As URLs abaixo valem para o container único no Linux (porta **8088**). Com o proxy sidecar (Docker Desktop), use a porta **8080**.

- **Dashboard:** <http://localhost:8088/>
- **Documentação da API:** <http://localhost:8088/docs>
- **Health:** <http://localhost:8088/health> (o `HEALTHCHECK` da imagem sonda esta URL no loopback; distroless não tem shell, então a instrução usa forma exec JSON)

---

## 6. Parar e remover

Container único (Linux):

```bash
docker stop data-boar-audit
docker rm data-boar-audit
```

Proxy sidecar (Docker Desktop):

```powershell
docker compose -f compose.yaml down
```

Ou com Compose: `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml down`

---

## 7. Smoke local: higiene de containers (manter poucos)

Execuções repetidas de `docker run` / `docker build` em testes de smoke ou no homelab deixam **vários containers parados** no Docker Desktop. Isso atrapalha portas, volumes e saber qual imagem está “ativa”.

## Convenção do projeto

1. Preferir **um** container principal local (ex.: `--name data-boar-audit`) ou **uma** stack Compose.
1. No máximo **dois** containers com nome **só** quando houver **A/B** explícito (ex.: `fabioleitao/data_boar:latest` vs `data_boar:lab` construída localmente). Evitar containers anônimos “soltos”.
1. Ao terminar um teste descartável, **parar e remover** os extras: `docker rm -f <nome>` (após confirmar que essa instância não é mais necessária).

## Listar candidatos a remoção

```powershell
docker ps -a --filter "name=data-boar"
```

1. **Tags de imagem (evitar explosão):** **Não** é necessário criar **uma tag nova a cada smoke** (ex.: `data_boar:smoke-post93`). Cada tag extra dificulta ver o que importa e pode manter **muitas camadas grandes** até você fazer prune. Prefira **uma tag local mutável** que você **sobrescreve** a cada build, ex.: **`docker build -t data_boar:lab .`** — alinhado ao passo 1.3 de [HOMELAB_VALIDATION.pt_BR.md](ops/HOMELAB_VALIDATION.pt_BR.md). Só use **segunda** tag para A/B de verdade (ex.: `data_boar:lab-a` vs `data_boar:lab-b`, ou `fabioleitao/data_boar:latest` **pulled** vs `data_boar:lab` local).
1. **Disco / retenção:** Depois do smoke, mantenha cerca de **duas** imagens úteis localmente (ex.: Hub **`latest`** + **`data_boar:lab`**, ou `latest` + um semver anterior). **Remova** tags de smoke antigas e use **`docker image prune`** / **`docker builder prune`** quando precisar — ver [BRANCH_AND_DOCKER_CLEANUP.pt_BR.md](ops/BRANCH_AND_DOCKER_CLEANUP.pt_BR.md) §3.

1. **Automação (Windows):** Na raiz do repo, **`.\scripts\docker-hub-pull.ps1`** (pull `latest` + semver + patch anterior), **`.\scripts\docker-lab-build.ps1`** (build **`data_boar:lab`**, opcional **`lab-prev`** / **`smoke`**), **`.\scripts\docker-prune-local.ps1 -WhatIf`** e depois sem `-WhatIf` para remover tags extra. Detalhes: [scripts/docker/README.md](../scripts/docker/README.md).

Orientação para agentes/automação: **`.cursor/rules/docker-local-smoke-cleanup.mdc`** e **`.cursor/skills/docker-smoke-container-hygiene/SKILL.md`** (opcional para quem usa Cursor).

Ver também: [HOMELAB_VALIDATION.pt_BR.md](ops/HOMELAB_VALIDATION.pt_BR.md) (baseline do lab usa `docker run --rm` quando possível).

**Guias relacionados:** [Início rápido](../QUICKSTART.pt_BR.md) · [Guia técnico](TECH_GUIDE.pt_BR.md) · [Uso](USAGE.pt_BR.md).
