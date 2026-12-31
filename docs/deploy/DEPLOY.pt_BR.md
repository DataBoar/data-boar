# Implantar o Data Boar (Docker, Compose, Swarm, Kubernetes)

**English:** [DEPLOY.md](DEPLOY.md)

Você pode executar a aplicação com **Docker** (`docker run`), **Docker Compose**, **Docker Swarm** ou **Kubernetes** — escolha a opção que se adequa ao seu ambiente. Todas usam a mesma imagem; o comportamento padrão é API web e frontend na porta 8088.

**O que foi executado (29/12/2026, Podman no Linux):** `--network host -e API_HOST=127.0.0.1` e o proxy sidecar da §3.1 com podman-compose. **Não testado:** Docker Engine, Docker Desktop, `deploy/docker-compose.yml`, Docker Swarm, Kubernetes, Ansible e OpenTofu.

## Padrão: API web e frontend

Quando você executa a imagem **sem** sobrescrever o comando (ex.: `docker run ... imagem`, Compose, Swarm ou Kubernetes sem `command`/`args`), o container inicia a **API web e o frontend**:

- **Dashboard:** `http://<host>:8088/` (status, botão **Iniciar varredura**, sessões recentes, download de relatórios).
- **Relatórios:** `http://<host>:8088/reports`
- **Configuração:** `http://<host>:8088/config`
- **Documentação da API:** `http://<host>:8088/docs`
- **Health:** `http://<host>:8088/health` (a imagem inclui `HEALTHCHECK` Docker nessa URL no loopback, forma exec JSON — distroless não tem shell)

A porta **8088** é exposta. Config e dados persistentes (SQLite, relatórios) ficam em **`/data`** (monte um volume ou bind mount com `config.yaml`).

## CLI one-shot (sobrescrever)

Para rodar **uma única auditoria pela CLI** em vez da API, sobrescreva o comando do container e passe o config (e opcionalmente `--tenant` / `--technician`):

```bash
docker run --rm -v "$(pwd)/data:/data" \
  SUA_IMAGEM \
  python main.py --config /data/config.yaml --tenant "Acme" --technician "Ops"
```

Ou com `--entrypoint`:

```bash
docker run --rm -v "$(pwd)/data:/data" \
  --entrypoint python \
  SUA_IMAGEM \
  main.py --config /data/config.yaml
```

O relatório é escrito em `report.output_dir` do config (ex.: `/data`). **Não** use `--web` nessas sobrescritas.

## Imagem pré-construída no Docker Hub

Você pode executar a aplicação **sem clonar o repositório** usando a imagem publicada no Docker Hub:

- **Docker Hub:** [hub.docker.com/r/fabioleitao/data_boar](https://hub.docker.com/r/fabioleitao/data_boar) — **`fabioleitao/data_boar:latest`** e **`fabioleitao/data_boar:1.8.1.post1`**

Exemplo:

```bash
docker pull fabioleitao/data_boar:latest

# Linux: compartilhe a rede do host para o app ficar em 127.0.0.1 (sem chave de API).
docker run -d --network host -e API_HOST=127.0.0.1 -v "$(pwd)/data:/data" -e CONFIG_PATH=/data/config.yaml fabioleitao/data_boar:latest

# O Docker Desktop suporta --network host somente a partir da 4.34 (desligado por padrão: Configurações > Recursos > Rede); não testado aqui. Caso contrário, use o proxy sidecar (seção 3.1).
# Veja TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md para as mensagens de recusa, /data UID 65532 e o passo a passo da chave.
```

Garanta que `/data/config.yaml` exista (ex.: copie de `deploy/config.example.yaml` no repositório). Para atualizar quando novas versões forem publicadas: `docker pull fabioleitao/data_boar:latest` e reinicie o container ou stack.

## Imagem (build a partir do código)

- **Dockerfile** na raiz do repositório. Build (marca Data Boar): `docker build -t fabioleitao/data_boar:latest .` ou tag local: `docker build -t data_boar:latest .`
- O Dockerfile usa **multi-stage build**. O estágio de build (`python:3.14-slim`) instala o **CPython 3.14** free-threaded (`cp314t`) com o `uv`, as ferramentas de build e os pacotes Python. Um estágio de montagem reúne o interpretador e as bibliotecas de runtime (ex.: `libpq5`, `libffi8`, `unixodbc`, `libmariadb3`). O estágio final é **distroless** (`gcr.io/distroless/cc-debian13:nonroot`): sem shell, sem gerenciador de pacotes e sem ferramentas de build, rodando com uid 65532. O entrypoint inicia o Python com o GIL ligado (`PYTHON_GIL=1`), salvo licença Enterprise. **CPU:** a imagem exige **x86-64-v2** ou mais novo. Fora do container, `requires-python` continua `>=3.12`.

## 1. Build e push da imagem

### Opção A – GitHub Container Registry (ghcr.io)

```bash
docker build -t ghcr.io/fabioleitao/data_boar:latest .
docker login ghcr.io
docker push ghcr.io/fabioleitao/data_boar:latest
```

### Opção B – Docker Hub (imagem branded Data Boar)

```bash
docker build -t fabioleitao/data_boar:latest -t fabioleitao/data_boar:1.8.1.post1 .
docker login
docker push fabioleitao/data_boar:latest
docker push fabioleitao/data_boar:1.8.1.post1
```

Veja também [DOCKER_SETUP.md](../DOCKER_SETUP.md).

## 2. Preparar o config

A aplicação espera **config em `/data/config.yaml`** dentro do container. Use o mesmo esquema do repositório (veja [USAGE.md](../USAGE.md) e [USAGE.pt_BR.md](../USAGE.pt_BR.md)). Mínimo para apenas API: `targets: []`, `report.output_dir: /data`, `sqlite_path: /data/audit_results.db`, `api.port: 8088`.

**Detecção de sensibilidade (ML/DL):** Configure termos de treino via `ml_patterns_file`, `dl_patterns_file` ou `sensitivity_detection.ml_terms` / `dl_terms` no config. Monte seus arquivos de termos em `/data`. Veja [SENSITIVITY_DETECTION.md](../SENSITIVITY_DETECTION.md) e [SENSITIVITY_DETECTION.pt_BR.md](../SENSITIVITY_DETECTION.pt_BR.md).

Copie `deploy/config.example.yaml`, edite e use volume ou bind mount para `/data`.

### Segurança e endurecimento (opcional)

Práticas opcionais para endurecer a implantação. Veja [SECURITY.md](../../SECURITY.md). A imagem já roda como **nonroot** distroless (**UID/GID 65532**); não existe conta `appuser` nessa imagem. Para Kubernetes, use `runAsUser`/`runAsGroup` **65532**, NetworkPolicy e PDB (exemplos em `deploy/kubernetes/`). Em bind mount de `/data` no host, alinhe dono com `chown -R 65532:65532` — volume nomeado (Compose canônico) costuma evitar essa confusão. **Em produção**, defina `api.require_api_key: true` e use uma chave forte via variável de ambiente (ex.: `api.api_key_from_env: "AUDIT_API_KEY"`) para não armazenar credenciais no config.

## 3. Executar como container único (docker run)

```bash
mkdir -p data
cp deploy/config.example.yaml data/config.yaml
# Edite data/config.yaml
# Bind mount: alinhe o dono ao nonroot da imagem (distroless):
#   sudo chown -R 65532:65532 data
# Volume nomeado (Compose canônico) costuma evitar essa etapa.

docker build -t data_boar:latest .
# Linux: compartilhe a rede do host para o app ficar em 127.0.0.1 (sem chave de API).
docker run -d --name data-boar-audit --network host -e API_HOST=127.0.0.1 -v "$(pwd)/data:/data" -e CONFIG_PATH=/data/config.yaml data_boar:latest

# O Docker Desktop suporta --network host somente a partir da 4.34 (desligado por padrão: Configurações > Recursos > Rede); não testado aqui. Caso contrário, use o proxy sidecar (seção 3.1).
```

Acesso: <http://localhost:8088/> (dashboard), <http://localhost:8088/docs> (API). O processo roda como **UID 65532**; se o bind mount de `/data` for dono de UID 1000 (ou só root), erros como “config not found” / “unable to open database file” podem ser só permissão. Prefira volume nomeado ou `chown 65532:65532`. Parar: `docker stop data-boar-audit && docker rm data-boar-audit`.

### 3.1 Publicar uma porta sem `--network host` (proxy sidecar)

O Docker Desktop (macOS/Windows) suporta `--network host` somente a partir da 4.34, e ele está desligado por padrão (Configurações > Recursos > Rede); não testado aqui. Caso contrário, use o proxy sidecar. O proxy (Caddy) junta-se à rede do próprio Data Boar, então o app fica em `127.0.0.1` e a porta publicada pertence ao proxy.

1. `mkdir data && cp deploy/config.example.yaml data/config.yaml` (sua configuração).
2. `sudo chown -R 65532:65532 data` (a imagem roda como UID 65532; Podman rootless: `podman unshare chown -R 65532:65532 data`).
3. Salve como `compose.yaml`:

```yaml
services:
  databoar:
    image: fabioleitao/data_boar:latest
    environment:
      API_HOST: 127.0.0.1          # não é acessível da rede por si só
    ports:
      - "127.0.0.1:8080:8080"      # a porta do proxy; retire "127.0.0.1:" para servir a rede
    volumes:
      - ./data:/data
  proxy:
    image: caddy:2
    network_mode: "service:databoar"   # mesmo 127.0.0.1 do app
    command: caddy reverse-proxy --from :8080 --to 127.0.0.1:8088
    depends_on: [databoar]
```

4. `docker compose up -d` (ou `podman compose up -d`), então abra `http://127.0.0.1:8080`.

Se retirar o `127.0.0.1:` para servir a rede, o nome ou IP que os usuários digitam na URL (sem a porta) precisa estar em `api.trusted_hosts` no `config.yaml`; caso contrário toda resposta é **400 `Invalid host header`**:

```yaml
api:
  trusted_hosts: [192.168.1.50, databoar.example]
```

Quem chegar nessa porta vê os achados; a autenticação fica com o produto (RBAC e WebAuthn opcionais; SSO/OIDC ainda não disponível, #2211).

## 4. Executar com Docker Compose

Use o arquivo Compose em `deploy/` e opcionalmente um override para bind mount do config:

```bash
mkdir -p data
cp deploy/config.example.yaml data/config.yaml
cp deploy/docker-compose.override.example.yml deploy/docker-compose.override.yml

docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml up -d
```

Logs: `docker compose -f deploy/docker-compose.yml logs -f data-boar`. Parar: `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml down`.

## Podman (rootless)

Podman é um runtime de contêiner daemonless e rootless — o padrão em
RHEL/Fedora e recomendado em ambientes zero-trust.

```bash
# Linux: compartilhe a rede do host (sem chave de API).
podman run -d \
  --name data-boar \
  --network host \
  -e API_HOST=127.0.0.1 \
  -v ./data:/data:z \
  -e CONFIG_PATH=/data/config.yaml \
  fabioleitao/data_boar:latest
```

> **Nota SELinux:** Use `:z` (rótulo compartilhado) ou `:Z` (rótulo privado)
> no mount do volume quando o SELinux estiver em enforcing.
> Omita o rótulo em hosts sem SELinux.

Para fluxos estilo Compose, o `podman-compose` é compatível com o
`deploy/docker-compose.yml` existente:

```bash
pipx install podman-compose
podman-compose -f deploy/docker-compose.yml up -d
```

## 5. Docker Swarm

Use o mesmo Compose com `docker stack deploy`. O `docker stack deploy` **ignora** `network_mode: host`. Em `deploy/docker-compose.yml`, troque essa linha por `networks: [hostnet]` no serviço e acrescente no nível de topo `networks: {hostnet: {external: true, name: host}}`; sem isso o app escuta em 127.0.0.1 numa rede isolada e nada o alcança. **Não testado.**

O app fica acessível só no `127.0.0.1` do nó (de outra máquina: `ssh -L 8088:127.0.0.1:8088 usuario@seu-servidor`).

```bash
docker swarm init
# Com override para bind mount ./data
docker stack deploy -c deploy/docker-compose.yml -c deploy/docker-compose.override.yml data-boar-audit
```

Remover: `docker stack rm data-boar-audit`.

## 6. Kubernetes

> **Atenção:** os manifestos publicam o proxy na porta 8080 **sem senha nem chave de API**. Quem alcançar o Service no cluster vê os achados e pode iniciar scans. Não há senha aqui por decisão de projeto: a autenticação fica com o produto: o RBAC opcional (Pro+) e o WebAuthn não são ligados por estes manifestos, e o SSO/OIDC ainda não está disponível (#2211). Compartilhe só em rede de confiança. **Não testado** em cluster real.

Manifests em `deploy/kubernetes/`. Defina a imagem em `deploy/kubernetes/deployment.yaml`. Aplique:

```bash
kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/deployment.yaml -f deploy/kubernetes/service.yaml
```

Detalhes (NodePort, LoadBalancer, Ingress, persistência) em `deploy/kubernetes/README.md`.

## 7. Usar a imagem pública (sem build local)

Em `deploy/docker-compose.yml` defina `image: fabioleitao/data_boar:latest` e remova ou comente o bloco `build:`. Prepare `/data/config.yaml` como na seção 2 e use docker run, Compose, Swarm ou Kubernetes como acima.

## 8. Docker Hub: tags suportadas e descontinuação de imagens antigas

**Por que importa:** Tags públicas continuam **puxáveis** até você removê-las no Docker Hub. Limpar tags **obsoletas** reduz o reuso casual de builds antigos (CVEs, padrões errados) e alinha a documentação ao que você realmente suporta.

1. **Inventário:** No [Docker Hub](https://hub.docker.com/r/fabioleitao/data_boar/tags), liste as tags; anote o que CI, parceiros ou docs fixam (ex.: `latest`, `1.6.5`).
1. **Política de suporte:** Em geral mantenha **`latest`** mais o **semver atual** (e opcionalmente um semver anterior para rollback). Documente o conjunto suportado aqui; mantenedores podem espelhar a matriz em **Interno e referência** em [README.md](../README.md) ou [SECURITY.md](../SECURITY.md) quando fizer sentido.
1. **Excluir no Hub:** Hub → repositório → **Tags** → exclua tags que não suporta mais. **Aviso:** quem já deu `pull` ainda tem a imagem local; a exclusão só impede *novos* pulls pelo Hub.
1. **Automação:** Ajuste CI/CD e manifests Compose/Kubernetes para não referenciar tags removidas.
1. **Comercial / IP:** Higiene de tags **não** substitui licenciamento ou repositório privado do emissor; complementa. Veja [CODE_PROTECTION_OPERATOR_PLAYBOOK.md](../CODE_PROTECTION_OPERATOR_PLAYBOOK.md) (EN) e [CODE_PROTECTION_OPERATOR_PLAYBOOK.pt_BR.md](../CODE_PROTECTION_OPERATOR_PLAYBOOK.pt_BR.md).

**English:** [DEPLOY.md §8](DEPLOY.md#8-docker-hub-supported-tags-and-retiring-old-images).

## 9. Backup e restore (dados persistentes)

Em implantações típicas, o estado fica sob **`/data`** (volume ou bind mount): **`config.yaml`**, o arquivo **SQLite** de `sqlite_path` (padrão **`/data/audit_results.db`**) e os **relatórios** em `report.output_dir` (muitas vezes `/data` ou um subdiretório). Arquivos opcionais (ex.: YAML de termos ML/DL) entram no mesmo conjunto se o `config.yaml` apontar para eles.

#### O que fazer backup

- Copiar ou gerar snapshot do **diretório inteiro** ou do volume montado em **`/data`** (ou o conteúdo do PVC no Kubernetes), preservando config, banco, relatórios e arquivos auxiliares referenciados no config.

#### Como restaurar

1. Parar o container, stack Compose, serviço Swarm ou escalar o Deployment para zero.
1. Restaurar os arquivos no mesmo caminho de montagem (`/data` dentro do container).
1. Garantir **permissões/dono** compatíveis com o usuário da imagem (**UID/GID 65532**, nonroot distroless) em bind mounts em Linux.
1. Subir de novo; verificar **`GET /health`** e um scan curto ou o dashboard.

#### Notas operacionais

- Prefira **chave de API por variável de ambiente** (`api.api_key_from_env`) para que segredos não dependam só de arquivos incluídos no backup de disco — veja [SECURITY.md](../../SECURITY.md).
- Para recuperação ao longo do tempo, registre a **tag ou digest da imagem** usada (ex.: `fabioleitao/data_boar:1.8.1.post1`) junto com o backup de dados.

**English:** [DEPLOY.md §9](DEPLOY.md#9-backup-and-restore-persistent-data).

## 10. Executar com Podman (rootless, LMDE / Debian / Fedora)

[Podman](https://podman.io) e uma alternativa ao Docker com CLI compativel. Funciona **rootless por padrao** — os containers nao precisam de privilegios de root no host.

### Principais diferencas em relacao ao Docker

| Aspecto | Docker | Podman |
| ------- | ------ | ------ |
| Modo padrao | Root (salvo rootless configurado) | Rootless (por usuario) |
| Daemon | Necessario | Daemonless (fork/exec) |
| Compose | `docker compose` (v2) | `podman-compose` ou `podman kube play` |
| Caminho do socket | `/var/run/docker.sock` | `/run/user/<UID>/podman/podman.sock` |
| Compatibilidade de imagem | OCI (mesmo formato) | OCI (compativel) |

### Pull e execucao (rootless)

```bash
# Baixar a imagem do Docker Hub (mesma imagem do Docker)
podman pull fabioleitao/data_boar:latest

# Executar como API + frontend (porta 8088) com bind mount para dados persistentes
# Linux: compartilhe a rede do host (sem chave de API).
podman run -d \
  --name data-boar \
  --network host \
  -e API_HOST=127.0.0.1 \
  -v ./data:/data:Z \
  -e CONFIG_PATH=/data/config.yaml \
  fabioleitao/data_boar:latest
```

> **Nota:** O sufixo `:Z` no volume define o rotulo SELinux para Podman rootless em Fedora/RHEL. No Debian/LMDE e ignorado sem erros.

### CLI one-shot com Podman

```bash
podman run --rm \
  -v ./data:/data:Z \
  fabioleitao/data_boar:latest \
  python main.py --config /data/config.yaml --output /data/relatorio.xlsx
```

### Gerenciar o container

```bash
podman ps                          # status
podman logs -f data-boar           # logs em tempo real
podman stop data-boar && podman rm data-boar   # parar e remover
```

### Servico de usuario persistente (systemd)

```bash
podman generate systemd --name data-boar --files --new
mkdir -p ~/.config/systemd/user
mv container-data-boar.service ~/.config/systemd/user/
systemctl --user enable --now container-data-boar.service
```

### Compose com Podman

```bash
pip install podman-compose        # ou pacote da distro
podman-compose -f deploy/docker-compose.yml up -d
```

### Licoes aprendidas

Licoes operacionais de implantacoes de lab (LAB-NODE-02, LMDE 7) serao documentadas em [`docs/ops/LAB_LESSONS_LEARNED.md`](../ops/LAB_LESSONS_LEARNED.md) conforme acumuladas.

**English:** [DEPLOY.md §10](DEPLOY.md#10-run-with-podman-rootless-lmde--debian--fedora).

## 11. Ansible (host único ou Swarm)

`deploy/ansible/` envia dois playbooks: **`site.yml`** (pull da imagem + Docker Compose) e **`site-full.yml`** (Docker CE + Swarm de nó único + `ctop` + serviço Data Boar). Ambos implantam em um **servidor remoto**, na rede do host com `API_HOST=127.0.0.1`: o app fica acessível só no `127.0.0.1` desse servidor e não exige chave de API. **Não testado.**

1. Instale Ansible e a coleção Docker (na sua máquina de controle, não no alvo):

   ```bash
   sudo apt install ansible              # ou: pip install ansible
   ansible-galaxy collection install community.docker
   ```

2. `cd deploy/ansible`, crie seu inventory (`cp inventory/hosts.ini.example inventory/hosts.ini`) e adicione o IP do servidor e o usuário SSH.
   **Antes de aplicar:** a role não fornece um `config.yaml`, e o `/data` do contêiner não é o `data_boar_dir`: o caminho Compose monta um volume nomeado, e o app sai com `Config not found` enquanto esse volume não tiver um `config.yaml` (veja a seção 2 para colocá-lo lá). O caminho Swarm não monta nada em `/data`: acrescente antes um mount do seu config. **Não testado.**
3. Dry-run, depois aplique:

   ```bash
   ansible-playbook site.yml --check     # ou site-full.yml
   ansible-playbook site.yml             # ou site-full.yml
   ```

Acesse por túnel SSH, `ssh -L 8088:127.0.0.1:8088 usuario@seu-servidor`, e abra `http://127.0.0.1:8088`. Para expor na rede, exija uma chave de API (veja [TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md](../ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.pt_BR.md)).

## 12. OpenTofu (camada de infraestrutura)

`deploy/opentofu/` provisiona a **infraestrutura** (runtime de container, portas, volumes); use `deploy/ansible/` depois para o **config da aplicação** (alvos de varredura, credenciais, agenda).

1. `cd deploy/opentofu`
2. `tofu init`
3. `tofu plan` (visualiza as mudanças)
4. `tofu apply` (implanta o container no daemon Docker local)
5. Abra `http://localhost:8088`

O container usa a rede do host com `API_HOST=127.0.0.1`: fica acessível só no `127.0.0.1` desta máquina, sem chave de API. **Não testado.** Para o fluxo corporativo de duas etapas, o OpenTofu escreve `generated_inventory.ini`; rode `ansible-playbook -i deploy/opentofu/generated_inventory.ini deploy/ansible/site.yml`.

## Resumo

| Objetivo              | Comando / passo                                                                                     |
| --------------------- | -------------------------------------------------------------------------------                     |
| Padrão (API + front)  | Executar imagem sem sobrescrever comando                                                            |
| CLI one-shot          | `docker run ... --entrypoint python IMAGE main.py --config /data/config.yaml`                       |
| Build                 | `docker build -t data_boar:latest .` ou `docker build -t fabioleitao/data_boar:latest .`            |
| Push                  | `docker tag ... fabioleitao/data_boar:latest` e `docker push ...`                                   |
| **Container único (Linux)**   | `docker run -d --network host -e API_HOST=127.0.0.1 -v ./data:/data data_boar:latest`  |
| **Compose**           | `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml up -d`           |
| **Swarm**             | `docker stack deploy -c deploy/docker-compose.yml -c deploy/docker-compose.override.yml data-boar-audit` |
| **Kubernetes**        | `kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/deployment.yaml -f deploy/kubernetes/service.yaml`                                                               |
| **Backup / restore**  | Dados em `/data` (seção 9): backup do volume ou bind mount; restaurar com o mesmo layout e validar `/health` |
| **Podman (rootless)** | `podman pull fabioleitao/data_boar:latest` e `podman run -d --network host -e API_HOST=127.0.0.1 -v ./data:/data:z ...` (seção 10) |

## Atrás de NAT, load balancer ou proxy reverso

A aplicação funciona corretamente atrás de **NAT**, **load balancer** ou **proxy reverso** (nginx, Traefik, Caddy). Se HTTPS for terminado no proxy, defina **X-Forwarded-Proto: https** nas requisições e configure **`api.trusted_proxy_cidrs`** com o CIDR do peer direto do proxy; sem isso os cabeçalhos forwarded são ignorados e o banner de HTTP em texto claro pode permanecer. Com peer confiável + `https`, **`GET /status`** expõe **`effective_external_transport`** (`tls_termination: trusted_proxy`) enquanto **`dashboard_transport`** no processo permanece HTTP. Veja [SECURITY.md](../../SECURITY.md) e [SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md](../ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.pt_BR.md) §B.1. Nos exemplos de Docker e Kubernetes, a porta 8088 é exposta via bindings do container/Service, então é seguro manter o bind interno da API em `0.0.0.0` **dentro do container**, enquanto, em estações de trabalho (CLI direto), o padrão recomendado é `127.0.0.1` (loopback), com `api.host: 0.0.0.0` usado apenas quando o ambiente estiver devidamente cercado por políticas de rede, Ingress ou proxy reverso.

**Índice da documentação** (todos os tópicos, ambos os idiomas): [../README.md](../README.md) · [../README.pt_BR.md](../README.pt_BR.md). **Guia técnico:** [../TECH_GUIDE.md](../TECH_GUIDE.md) · [../TECH_GUIDE.pt_BR.md](../TECH_GUIDE.pt_BR.md).

**Guias relacionados:** [Início rápido](../../QUICKSTART.pt_BR.md) · [Configuração Docker](../DOCKER_SETUP.pt_BR.md).
