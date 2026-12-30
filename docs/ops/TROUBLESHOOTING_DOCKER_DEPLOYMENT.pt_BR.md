# Resolução de problemas: Implantação Docker e rede do container

**English:** [TROUBLESHOOTING_DOCKER_DEPLOYMENT.md](TROUBLESHOOTING_DOCKER_DEPLOYMENT.md)

**Ver também:** [TROUBLESHOOTING.pt_BR.md](../TROUBLESHOOTING.pt_BR.md) (visão geral e dicas rápidas).

Este documento ajuda quando o Data Boar roda **dentro de um container Docker ou Podman** e precisa conectar a **bancos remotos**, **shares NFS/SMB** ou **APIs**. Aborda alcance de rede a partir do container, DNS e como usar shares montadas no host vs alvos NFS/SMB. Hostnames e rede rootless do Podman estão na **§ 6**. O **`HEALTHCHECK`** da imagem / `healthcheck` do Compose (`GET /health` no loopback **8088**, distroless) está na **§ 7**. O **gate de GIL** vs `args` de Compose/K8s está na **§ 8**. A **recusa de inicialização** (loopback vs a chave de API), a propriedade de `/data` e o passo a passo da chave estão na seção **Recusa de inicialização** logo abaixo.

---

## Recusa de inicialização, loopback e a chave de API

A imagem publicada define **`API_HOST=0.0.0.0`** (`Dockerfile`), então um simples `docker run -p 8088:8088` escuta em todas as interfaces. Esse caminho é recusado de propósito (**exit 2**) a menos que você exija uma chave de API. O caminho recomendado mantém o Data Boar em **`127.0.0.1`** sem chave.

| Como está configurado | Chave | Inicialização |
| --- | --- | --- |
| Data Boar em `127.0.0.1`, compartilhando essa rede com o proxy reverso | opcional (recomendado) | nunca recusada |
| Seu próprio load balancer ou proxy, Data Boar em `0.0.0.0` | **obrigatória** | recusada sem ela |

**Por quê:** em `127.0.0.1` apenas a mesma máquina (ou o proxy que compartilha a rede) alcança o app, então o caminho recomendado já está fechado. Em `0.0.0.0` qualquer um na rede poderia ler achados e iniciar varreduras (#1202, #1714). `api.host` no config vence `API_HOST`.

### As mensagens e o que fazer

| Sintoma (literal) | Causa | Correção |
| --- | --- | --- |
| `Refusing startup with non-loopback API bind and unresolved auth boundary` (exit 2) | escutando em `0.0.0.0` sem chave obrigatória | rode em loopback (abaixo), ou exija uma chave |
| `api.require_api_key is true but no API key is available` (exit 2) | a variável não está definida no processo | passe `--env-file`; confira o nome |
| `api.require_api_key is true but the API key is shorter than 32 characters. Generate one with: openssl rand -hex 32` (exit 2) | chave fraca | `openssl rand -hex 32` |
| `unable to open database file` (exit 3) | `/data` sem escrita pelo UID 65532 | `chown` (abaixo) |
| rodando, mas `-p 8088:8088` não responde | app ligado a `127.0.0.1` dentro de uma rede isolada do container | compartilhe a rede (abaixo) |
| 400 `Invalid host header` | o nome ou IP da URL não é aceito pelo `TrustedHostMiddleware` | liste o nome/IP em `api.trusted_hosts` (abaixo) |
| 401 | header ausente ou errado | envie `X-API-Key` / Bearer |
| 429 | 5 tentativas falhas em 60 s (padrão) | aguarde `Retry-After`; corrija a chave no cliente |

**Imagem atual** — recusa (texto completo):

```
ERROR: Refusing startup with non-loopback API bind and unresolved auth boundary.
Why: the API would listen on <host>, reachable from the network, without requiring an API key, so anyone there could read findings and start scans.
Way out 1 (no key, recommended): keep Data Boar on 127.0.0.1 and share that network with your browser or reverse proxy. Container: --network host -e API_HOST=127.0.0.1
  Note: 127.0.0.1 together with -p makes the app unreachable. api.host in the config wins over API_HOST.
Way out 2 (to expose it): require an API key.
  1. Generate it: (umask 077; echo "DATA_BOAR_API_KEY=$(openssl rand -hex 32)" > data-boar.env)
  2. In the config: api.require_api_key: true and api.api_key_from_env: DATA_BOAR_API_KEY
  3. Container: add --env-file data-boar.env . Without a container: set -a; . ./data-boar.env; set +a
A key or WebAuthn secret without require_api_key does not protect the JSON routes.
Help: https://github.com/DataBoar/data-boar/blob/main/docs/ops/TROUBLESHOOTING_DOCKER_DEPLOYMENT.md
```

**Imagem publicada `1.8.1.post1` e anteriores** ainda imprimem a recusa curta:

```
ERROR: Refusing startup with non-loopback API bind and unresolved auth boundary. Set host to 127.0.0.1, or set api.require_api_key: true with a resolved api.api_key / api_key_from_env (a key or WebAuthn secret without require_api_key does not protect JSON routes). See docs/ops/SECURE_DASHBOARD_AUTH_AND_HTTPS_HOWTO.md.
```

Mesma causa e correção; atualize para a imagem atual para ter a mensagem com as duas saídas e o link para esta página.

### Caminho recomendado: loopback, sem chave

1. Deixe `/data` gravável pelo UID 65532: `sudo chown -R 65532:65532 data` (Podman rootless: `podman unshare chown -R 65532:65532 data`).
2. Rode compartilhando a rede do host (recomendado em Linux; o Docker Desktop 4.34+ suporta, mas o host networking está desligado por padrão — não testado aqui; caso contrário, use o proxy sidecar):

```bash
docker run -d --network host -e API_HOST=127.0.0.1 -v "$PWD/data:/data" fabioleitao/data_boar:latest
# http://127.0.0.1:8088
```

Compose: `network_mode: host` + `API_HOST: 127.0.0.1` (veja `deploy/docker-compose.yml`). Swarm: `docker service create --network host ...`; `docker stack deploy` ignora `network_mode`, então anexe o serviço à rede externa `host`.

No Podman, troque por `podman` / `podman-compose`. Veja [deploy/DEPLOY.pt_BR.md](../deploy/DEPLOY.pt_BR.md) e [DOCKER_SETUP.pt_BR.md](../DOCKER_SETUP.pt_BR.md) para o passo a passo por runtime.

### A chave de API (opcional)

**Quando usar, e por quê.** Use quando o Data Boar escutar além de `127.0.0.1` (obrigatório), ou quando um script, hub ou outras pessoas o alcançarem pela rede e você quiser controlar isso (recomendado). Pule na sua própria máquina, ou atrás de um proxy que compartilha a rede e já controla quem entra.

| Você ganha | Você perde |
| --- | --- |
| Só quem tem o segredo lê achados ou inicia varreduras | Um navegador comum recebe 401 no dashboard |
| Tentativas falhas são limitadas (429 após 5 em 60 s por padrão) | Todo script, probe, proxy e hub precisa enviar o header |
| Cada 401 e 429 fica no Audit Trail, sem a chave | Um segredo compartilhado: não diz quem está usando |
| Pode ser exposto em `0.0.0.0` | Trocar exige reiniciar e atualizar todos os clientes |

A chave não criptografa o tráfego: em HTTP puro ela viaja em texto claro, então use TLS (no proxy, ou `--https-cert-file` / `--https-key-file`) quando cruzar uma rede.

**O que é:** uma senha que você inventa para o seu próprio Data Boar. Ninguém a emite; não é licença nem chave de provedor de IA. Toda requisição precisa apresentá-la em `X-API-Key` (ou `Authorization: Bearer`); `GET /health` continua aberto.

**Gere uma vez e guarde** (no mínimo 32 caracteres):

```bash
(umask 077; echo "DATA_BOAR_API_KEY=$(openssl rand -hex 32)" > data-boar.env)
```

**Configure** a chave:

```yaml
api:
  require_api_key: true
  api_key_from_env: DATA_BOAR_API_KEY
```

Inicie com `--env-file data-boar.env`.

**Use** a chave:

```bash
set -a; . ./data-boar.env; set +a
curl -H "X-API-Key: $DATA_BOAR_API_KEY" http://HOST:8088/status
```

O `HOST` que você digita na URL (sem a porta) precisa ser aceito pelo `TrustedHostMiddleware`: `127.0.0.1`, `localhost`, `api.host` ou um nome/IP listado em `api.trusted_hosts` no `config.yaml`. Qualquer outro (o IP LAN do servidor, um nome DNS) responde **400 `Invalid host header`**:

```yaml
api:
  trusted_hosts: [192.168.1.50, databoar.example]
```

Um navegador comum não envia esse header e recebe **401**; essa chave serve scripts e clientes de API. Para pessoas, use o caminho recomendado, ou WebAuthn ([USAGE.pt_BR.md](../USAGE.pt_BR.md)).

**Para trocar:** reinicie o Data Boar; depois, todo script, probe, proxy e hub (`--hub-report`) com o valor antigo recebe 401 até ser atualizado. A chave só é comparada para conceder acesso; nenhum dado armazenado é criptografado com ela. Troque quando vazar ou numa rotação planejada.

### `/data` precisa ser gravável pelo UID 65532

A imagem roda como distroless **nonroot** (`USER 65532:65532`). Se o `/data` montado for do seu usuário (UID 1000) ou só de root, o app não consegue criar o SQLite e os relatórios, e você recebe `unable to open database file` (ou um enganoso "config not found"). Correção: `sudo chown -R 65532:65532 data` (Podman rootless: `podman unshare chown -R 65532:65532 data`). Um volume nomeado (o padrão do Compose) costuma ser inicializado com o dono correto.

---

## 1. Bancos de dados remotos de dentro do container

**Cenário:** Config tem alvo de banco (PostgreSQL, MySQL, etc.) mas a varredura falha com **unreachable** ou connection refused.

Use **hostname ou IP** que o container consiga resolver e alcançar. **Não** use `localhost` no config para um DB que roda no **host** ou em outra máquina (dentro do container, `localhost` é o próprio container). Use o **IP do host** na bridge Docker (ex.: `172.17.0.1`) ou o **hostname** do servidor de DB. No Docker Desktop (Windows/Mac), muitas vezes dá para usar **`host.docker.internal`** como host do DB. Garanta que o servidor de DB escute em um endereço acessível pelo container (ex.: `0.0.0.0`), não só `127.0.0.1`.

**Checklist:** (1) No **host**, teste com psql/mysql. (2) A imagem publicada é **distroless** (sem `/bin/sh`, sem `nc`). `docker exec <container> nc -zv …` **falha** em `fabioleitao/data_boar`. Use um container de debug descartável na **mesma rede**, ou teste no host (`docker inspect`, `docker port`). Veja **§ 6** e **§ 7**. (3) **DNS:** Se o config usa hostname, o container precisa resolvê-lo; use `--dns` ou `--network host` (Linux) conforme necessário.

**Passos:** Defina `host` no config como IP ou hostname alcançável pelo container (`host.docker.internal` para serviços no host no Docker Desktop). Garanta que o servidor de DB permita conexões do IP do container. Se a resolução falhar, corrija o DNS do container ou use IP no config.

---

## 2. NFS ou SMB a partir do container (duas abordagens)

**Abordagem A (recomendada quando possível):** Monte o share **no host** (ex.: `/mnt/nfs-audit`). Rode o container com bind mount: `-v /mnt/nfs-audit:/data/shared`. No config, use um alvo **filesystem** com `path: /data/shared`. O app só lê arquivos nesse caminho; não precisa de cliente NFS/SMB no container. **Prós:** Sem cliente no container; sem firewall extra do container para o servidor NFS/SMB.

**Abordagem B:** Use alvo **NFS/SMB** no config (host, share, path, credenciais). A **imagem** precisa incluir o extra **shares** (bibliotecas NFS/SMB). O **container** precisa alcançar o servidor NFS (portas 2049, 111) ou SMB (445). Abra o firewall de saída do container para essas portas; use DNS se usar hostnames. **Prós:** Config autocontido. **Contras:** Rede e firewall corretos; imagem com suporte a shares.

**Quando falha:** "Missing host" / "Missing share name" → preencha host, share (SMB) e path. "unreachable" → container não alcança o servidor; verifique firewall e teste com `docker exec <container> nc -zv <server> 445` (SMB) ou `2049` (NFS). "smbprotocol not installed" → instale o extra e reconstrua a imagem. "auth_failed" → credenciais do share; veja [TROUBLESHOOTING_CREDENTIALS_AND_AUTH.pt_BR.md](../TROUBLESHOOTING_CREDENTIALS_AND_AUTH.pt_BR.md).

---

## 3. DNS de dentro do container

Se o config usa **hostnames**, o container precisa resolvê-los. Sintoma: "unreachable" ou "name or service not known" com hostname em Details. **Solução:** Rode com `--dns <ip-dns>` (ex.: 8.8.8.8) ou use **IPs** no config para teste. No Compose/Kubernetes, defina `dns` no serviço.

---

## 4. Volumes e caminho do config

O config deve estar disponível **dentro** do container. Setup típico: diretório no host `./data` com `config.yaml` → monte com `-v "$(pwd)/data:/data"` e defina `CONFIG_PATH=/data/config.yaml`. **sqlite_path** e **report.output_dir** devem ficar no volume montado (ex.: `/data/audit_results.db`, `/data/reports`) para persistência e leitura dos relatórios no host. Se o app reportar "config not found", confira `CONFIG_PATH` e o mount (`docker exec <container> cat /data/config.yaml`).

---

## 5. Resumo

| Objetivo                                | Abordagem recomendada                                                                                                                                    |
| ----------                              | ------------------------                                                                                                                                 |
| Varrer DB no host a partir do container | Use `host.docker.internal` (ou IP do host) como host do DB; garanta que o DB escute e o firewall permita o container.                                    |
| Varrer arquivos em NFS/SMB              | A) Monte o share no host, bind mount no container, alvo filesystem. B) Alvo NFS/SMB no config; imagem com `.[shares]`; rede do container até o servidor. |
| Container não resolve hostname          | Defina `--dns` ou use IP no config.                                                                                                                      |
| Config ou relatórios não encontrados    | Monte volume em `/data`; CONFIG_PATH=/data/config.yaml; sqlite_path e report.output_dir em `/data`.                                                      |
| DB no host a partir do **Podman**       | Use `host.containers.internal` (não `host.docker.internal`); rootless usa slirp4netns/pasta, não a bridge do Docker.                                     |
| Status **unhealthy** do container       | A sonda é `GET http://127.0.0.1:8088/health` **dentro** do container (`urllib` da stdlib, exec JSON). Mantenha o processo escutando na porta **8088** no container. |
| `-X gil=0` / `-E` ignorados fora de Enterprise | O gate remove essas flags antes do `execve`. YAML vazio é OPEN de lab (GIL continua ligado). |

---

## 6. Diferenças do Podman (rootless e rootful)

Se você roda o Data Boar com **Podman** em vez do Docker Engine, a maior parte da orientação acima ainda vale. Exemplos de pull/run: [DEPLOY.pt_BR.md](../deploy/DEPLOY.pt_BR.md) §10 ([EN](../deploy/DEPLOY.md)).

| Tópico | Docker | Podman |
| ------ | ------ | ------ |
| Serviços do host a partir do container | `host.docker.internal` (Docker Desktop; no Linux costuma precisar de host-gateway extra) | `host.containers.internal` (Podman típico — **não** assuma `host.docker.internal`) |
| Rede | Bridge via `dockerd` | Rootless: **slirp4netns** ou **pasta**; rootful: netavark/CNI |
| Bind de porta abaixo de 1024 | Em geral precisa de root | Rootless: ajuste `net.ipv4.ip_unprivileged_port_start` ou use porta ≥ 1024 (o padrão do Data Boar **8088** serve) |
| Volumes | `-v /host/path:/container/path` | Mesma sintaxe; no rootless costuma precisar de `:Z`/`:z` (SELinux) e às vezes `--userns=keep-id` para o UID **65532** da imagem ler o bind mount |

**Correção comum:** um banco no **host** fica inacessível a partir de um container Podman **rootless** se o config ainda usa `host.docker.internal`. Defina o `host` do alvo como **`host.containers.internal`**, ou um IP que o container consiga roteiar (LAN do host / gateway em `podman inspect` — **não** `localhost`).

A imagem publicada do Data Boar é **distroless**: **não** há `/bin/sh` nem `ip`/`nc` dentro do container. Não espere que `podman exec <nome> ip route` ou `sh -c 'nc …'` funcione em `data_boar`. Depure no **host** (`podman port`, `podman inspect`) ou use um container de debug descartável na mesma rede.

Hosts de laboratório **completão** / Maestro que usam Podman seguem os mesmos padrões de hostname no config e de volumes; substitua `docker` / `docker compose` por `podman` / `podman-compose`.

---

## 7. HEALTHCHECK da imagem vs “unhealthy” (distroless)

A imagem publicada declara um **`HEALTHCHECK`** Docker (`Dockerfile`). O Compose repete a mesma sonda em `deploy/docker-compose.yml` (`healthcheck.test`). Os dois chamam **`urllib` da biblioteca padrão** — **não** `curl`, **não** um shell — porque o distroless não tem `/bin/sh`.

**O que a sonda faz:** `GET http://127.0.0.1:8088/health` **de dentro** do container. `GET /health` permanece **público** mesmo com `api.require_api_key` ligado ([USAGE.pt_BR.md](../USAGE.pt_BR.md)). Mapear uma porta no **host** (`-p 9002:8088`) **não** altera a sonda: ela continua no **8088 do loopback**.

| Origem | Intervalo | Timeout | Período inicial | Tentativas |
| ------ | --------- | ------- | --------------- | ---------- |
| `HEALTHCHECK` da imagem | 30s | 10s (timeout HTTP da sonda 8s) | 15s | 3 |
| `healthcheck` do Compose | 15s | 5s | 20s | 3 |

### Causas comuns de “unhealthy”

1. **O CMD não é o dashboard na 8088.** O `CMD` padrão é `main.py --web --port 8088`. Um override CLI de uma só varredura (`--config …` sem `--web`), `--check-extras`, ou `--port` diferente de **8088** deixa a URL da sonda sem listener. O Docker marca **unhealthy** mesmo que o processo CLI esteja fazendo trabalho útil.
1. **O processo ainda não escuta.** Respeite `start-period` / `start_period`. Bind mount lento ou criação do SQLite na primeira subida pode perder as primeiras sondas.
1. **Você esperava `docker exec … curl /health`.** Esse binário **não** está na imagem. No host: `curl http://127.0.0.1:<porta-publicada>/health` (depois do publish da porta). De outro container na mesma rede: use o **nome do serviço** e a porta **8088**.
1. **HEALTHCHECK em forma de shell num Dockerfile próprio.** `HEALTHCHECK CMD curl …` falha no distroless. Mantenha a forma exec JSON com `/usr/local/bin/python3.14t` como no `Dockerfile` do repositório.

**Como confirmar:** `docker inspect --format '{{.State.Health.Status}}' <nome>` (ou `podman inspect`). Em seguida `curl` em `/health` na porta **publicada** no host. O JSON esperado inclui `"status"` (em geral `"ok"`) — veja [DOCKER_SETUP.pt_BR.md](../DOCKER_SETUP.pt_BR.md) e [deploy/DEPLOY.pt_BR.md](../deploy/DEPLOY.pt_BR.md).

---

## 8. Gate de GIL vs args de Compose/K8s (imagem free-threaded)

O ENTRYPOINT da imagem é `python3.14t -m core.licensing.gil_container_gate` ([DOCKER_SETUP.pt_BR.md](../DOCKER_SETUP.pt_BR.md) *Imagem free-threaded*). Em tiers **que não são Enterprise** o filho recebe **`PYTHON_GIL=1`**. No CPython, `-X gil=0` **vence** essa variável; `-E` / `-I` fazem o interpretador **ignorar** `PYTHON*`.

**O que o gate faz:** fora de Enterprise ele **remove** `-X gil=*`, `-Xgil=*`, `-E`, `-I` e clusters como `-EI` do `CMD`/`args` antes do `execve`. **Enterprise** mantém essas flags. Tokens depois de `--` não são removidos.

| Sintoma | O que conferir |
| ------- | -------------- |
| Você passou `-X gil=0` no `command:` do Compose e esperava no-GIL em Community/Pro | O gate remove. Use `licensing.effective_tier: enterprise` (lab OPEN) ou grant Enterprise de verdade. |
| Você definiu `DATA_BOAR_CONTAINER_PYTHON` para outro binário | Ignorado a menos que o caminho seja **exatamente** `/usr/local/bin/python3.14t`. |
| YAML de config ausente ou ilegível | Config vazia → **OPEN** de lab (GIL continua ligado, não Enterprise). Erros em `resolve_tier` → **Community**. |
| HEALTHCHECK saudável com GIL ligado | A sonda **não passa** pelo ENTRYPOINT (comentário no `Dockerfile`). Inspecione o env do PID 1, não `/health`. |

**Como confirmar o GIL no processo:** `docker inspect` / `podman inspect` no env do container, ou `--entrypoint /usr/local/bin/python3.14t` só para imprimir `sys._is_gil_enabled()` (isso **pula** o gate — só lab).

---

**Índice da documentação:** [README.md](../README.md) · [README.pt_BR.md](../README.pt_BR.md). **Visão geral:** [TROUBLESHOOTING.pt_BR.md](../TROUBLESHOOTING.pt_BR.md). **Deploy:** [deploy/DEPLOY.pt_BR.md](../deploy/DEPLOY.pt_BR.md).

**Guias relacionados:** [Início rápido](../../QUICKSTART.pt_BR.md) · [Guia técnico](../TECH_GUIDE.pt_BR.md).
