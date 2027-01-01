# Pasta de deploy

Esta pasta contém **artefatos de implantação** (arquivos Compose, manifestos Kubernetes, exemplos de config). A **documentação de deploy** está centralizada em `docs/`:

- **Guia de deploy (inglês):** [docs/deploy/DEPLOY.md](../docs/deploy/DEPLOY.md)
- **Guia de implantação (português):** [docs/deploy/DEPLOY.pt_BR.md](../docs/deploy/DEPLOY.pt_BR.md)

Imagem de container e extras opcionais:

- **Extras na imagem:** `sql-community`, `mssql`, `oracle` (o mesmo conjunto de `IMAGE_BASE_EXTRAS`). Nada para instalar com pipx ou pip dentro da imagem.
- **Outro extra** (por exemplo `nosql` ou `shares`): monte um pack de wheels ABI-compatível somente leitura em `/extras`, sem reconstruir a imagem — veja [DOCKER_SETUP.md — Extras e licenciamento em pool](../docs/DOCKER_SETUP.md) ([pt-BR](../docs/DOCKER_SETUP.pt_BR.md)); depois confirme com `python main.py --check-extras` dentro do container.

### Pack `nosql`: MongoDB e Redis (#2518)

A imagem publicada continua **enxuta**: `pymongo` e `redis` **não** estão nela. Gere o pack compatível com o Python da imagem (`cp314t`) com o script do repositório e monte em `/extras:ro`. O script deixa diretórios `0755` / arquivos `0644`, então o pack fica legível pelo usuário da imagem **UID 65532** mesmo com umask `007` no host; packs vindos de storage compartilhado também precisam estar legíveis por esse UID:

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

- **Docker Swarm (stack):** gere o pack em cada nó (ou em storage compartilhado) e publique com `docker stack deploy -c deploy/docker-compose.yml -c deploy/docker-compose.extras-nosql.example.yml data-boar-audit` — veja [docker-compose.extras-nosql.example.yml](docker-compose.extras-nosql.example.yml).
- **Kubernetes:** preencha `targets` em `deploy/kubernetes/configmap.yaml` (ele vem vazio, então nada é varrido) e coloque o pack em `/srv/data-boar/extras-pack` em cada nó que pode receber o pod. Depois, `kubectl apply -f deploy/kubernetes/configmap.yaml -f deploy/kubernetes/extras-nosql.example.yaml`, e inicie a varredura com `kubectl exec deploy/data-boar-nosql -- python main.py --config /data/config.yaml`. O Deployment monta o pack somente leitura em `/extras` via `hostPath` ([extras-nosql.example.yaml](kubernetes/extras-nosql.example.yaml)); sem cluster, `podman play kube --configmap deploy/kubernetes/configmap.yaml deploy/kubernetes/extras-nosql.example.yaml` executa o mesmo YAML de Kubernetes localmente.
- Os `targets` de config para `driver: redis` e `driver: mongodb` e o passo a passo completo estão em [DOCKER_SETUP.pt_BR.md — Varredura de MongoDB e Redis com o pack nosql](../docs/DOCKER_SETUP.pt_BR.md) ([EN](../docs/DOCKER_SETUP.md)).

Conteúdo desta pasta:

- `config.example.yaml` — Exemplo de config; copie para `/data/config.yaml` (ou `./data/config.yaml` para bind mount).
- `docker-compose.yml` — Stack Docker Compose (API web + frontend), compatível com Docker Swarm.
- `docker-compose.override.example.yml` — Exemplo de override para bind-mount de `./data`; copie para `docker-compose.override.yml`.
- `docker-compose.extras-nosql.example.yml` — Override de stack Swarm com o pack `nosql` em `/extras:ro` (#2518).
- `kubernetes/` — Manifestos Kubernetes (Deployment, Service, ConfigMap) e exemplos opcionais (NetworkPolicy, PDB, extras `nosql`).
- `ansible/` — Playbooks para hosts Debian/Ubuntu; veja `ansible/README.md`.
- `opentofu/` — Módulo OpenTofu/Terraform de runtime, portas e volumes.
- `lab-smoke-stack/` — Bundle Compose para smoke multi-DB em LAN.
- `compat-matrix-config-ref/` — Harness de config comparável pós-GA; veja `compat-matrix-config-ref/README.md` (#1368).
- `samples/` — Configs iniciais para avaliadores; veja `samples/README.md`.

Todos os caminhos nos guias de deploy partem da **raiz do repositório** ou desta pasta, conforme indicado.
