# Limpeza de branches Git e imagens Docker (fluxo seguro)

**English:** [BRANCH_AND_DOCKER_CLEANUP.md](BRANCH_AND_DOCKER_CLEANUP.md)

**Objetivo:** Liberar espaço em disco e reduzir ruído **sem** perder histórico que já está no `main` e sem apagar trabalho não integrado. **Apagar uma branch não apaga commits** já mergeados no `main`: eles continuam no histórico. Só correm risco os commits do topo de uma branch **não mergeada**, se você a apagar sem merge e sem enviar uma ref de backup.

**Repositórios:** O trabalho do dia a dia é no **`DataBoar/data-boar`** (`origin`). O remote **`python3-lgpd-crawler-legacy-and-history-only`** é legado; trate as branches dele em separado (não misture as políticas de limpeza).

---

## 1. Git: atualizar e ver o que é seguro apagar localmente

Na raiz do repositório:

```powershell
# Atualiza as refs remotas; remove refs de acompanhamento cujo remoto foi apagado
git fetch origin --prune

# Mostra a branch atual
git branch --show-current

# Branches cujo topo já está em origin/main (em geral seguras para apagar localmente)
git branch --merged origin/main

# Branches que ainda têm commits FORA de origin/main: revise antes de apagar
git branch --no-merged origin/main
```

## Regras:

- **Não apague** uma branch listada em `--no-merged` sem ter certeza de que o trabalho foi abandonado ou está salvo em outro lugar (outra branch, um patch ou um fork no GitHub).
- **Não apague** a branch em que você está; mude antes: `git checkout main` (ou outra branch).
- Depois dos merges, as branches remotas no GitHub podem continuar existindo até você apagá-las (veja a §3).

**Exemplo: apagar uma branch local já mergeada** (depois de `checkout main`):

```powershell
git branch -d nome-da-branch
```

Force a remoção só se o Git disser "not fully merged" e você **aceitar** perder os commits exclusivos daquele topo:

```powershell
git branch -D nome-da-branch
```

**PR mergeado com squash:** Depois de um **squash merge** no `main`, a branch antiga pode continuar localmente com SHAs diferentes dos do `main` (`git branch --merged` pode não listá-la). Se o PR já foi mergeado no GitHub e você não precisa da branch, apague pelo nome (exemplo após o PR **#93**): `git branch -D pr/docker-scout-high-slice`. Veja [MAINTENANCE_FRONT_OF_WORK.md](../plans/MAINTENANCE_FRONT_OF_WORK.md) § Slice S4 *Quick housekeeping*.

---

## 2. O que vimos numa máquina de desenvolvimento típica (retrato de exemplo)

Depois de `git fetch origin --prune`:

- **`git branch --no-merged origin/main`** mostrou só **`plans-done-07ab7`**: **mantenha ou revise** até o merge ou o descarte intencional.
- Muitas outras branches locais estavam em **`--merged origin/main`**: candidatas a remoção **local** quando não estiverem em uso.
- Várias mostravam **`[origin/...: gone]`**: a branch do GitHub já foi removida e a cópia local está obsoleta; é seguro apagá-la quando o nome não servir mais de referência.

**O seu `main` pode estar atrás do `origin/main`** se você não fez pull recentemente. Antes de limpar, alinhe:

```powershell
git checkout main
git pull origin main
```

---

## 3. GitHub (`data-boar`): listar e remover branches remotas obsoletas

**Listar as branches do remoto** (exige a GitHub CLI com `gh auth login`):

```powershell
gh api repos/DataBoar/data-boar/branches --paginate -q ".[].name"
```

**PRs abertos** (não apague branch de PR ainda aberto antes de ele ser fechado ou mergeado):

```powershell
gh pr list --repo DataBoar/data-boar --state open
```

**Conferir se uma branch remota já está toda no `main`** (sem commits exclusivos):

```powershell
git fetch origin
git log origin/main..origin/NOME-DA-BRANCH
```

- **Saída vazia** → o topo da branch é alcançável a partir do `main` (seguro apagar a branch remota, do ponto de vista do histórico).
- **Saída não vazia** → restam commits exclusivos; faça merge ou cherry-pick antes de apagar, salvo se quiser mesmo abandoná-los.

**Apagar uma branch remota** (quando tiver certeza):

```powershell
git push origin --delete NOME-DA-BRANCH
```

Ou use a interface do GitHub: **Repository → Branches →** apague as branches de feature obsoletas (de preferência depois do merge do PR).

**Branches do Dependabot:** em geral, apague depois de mergear ou substituir a atualização; o PR ou o commit de merge no `main` fica como registro.

---

## 4. Docker: política de retenção das imagens do Data Boar

**Objetivo:** Manter localmente cerca de **dois** **digests** distintos deste produto, por exemplo:

1. **`fabioleitao/data_boar:latest`** (ou a tag semver em uso, ex.: `1.6.2`).
1. **Um digest anterior** (tag semver mais antiga ou o último `docker build` local), para comparar ou voltar atrás rapidamente.

**Builds de smoke / lab não são especiais:** testes de smoke repetidos **não** precisam de uma tag única a cada vez (`data_boar:smoke-93`, `data_boar:smoke-foo`, …). Esse padrão **gasta disco** e atenção. Prefira **uma** tag sobrescrita, **`docker build -t data_boar:lab .`** (igual ao passo 1.3 de [HOMELAB_VALIDATION.pt_BR.md](HOMELAB_VALIDATION.pt_BR.md)), e apague as tags experimentais antigas quando terminar.

Digests mais antigos podem ser removidos localmente; use **`docker pull`** para trazer tags históricas do Docker Hub quando precisar.

**Automação:** Na raiz do repositório, **`.\scripts\docker-hub-pull.ps1`**, **`.\scripts\docker-lab-build.ps1`**, **`.\scripts\docker-prune-local.ps1 -WhatIf`** (veja [scripts/docker/README.md](../../scripts/docker/README.md)).

**Listar as imagens locais** (Windows PowerShell):

```powershell
docker images --format "table {{.Repository}}\t{{.Tag}}\t{{.ID}}\t{{.CreatedSince}}\t{{.Size}}" | Select-String -Pattern "data_boar|fabioleitao/data_boar"
```

**Remover uma tag específica** (o digest só sai quando todas as tags que apontam para ele forem removidas):

```powershell
docker rmi fabioleitao/data_boar:TAG_ANTIGA
```

**Remover uma imagem por ID** (depois de remover ou renomear todas as tags que a referenciam):

```powershell
docker rmi IMAGE_ID
```

Se um contêiner ainda usar a imagem, pare e remova o contêiner antes, ou use `docker rm -f CONTAINER` e tente de novo.

**Imagens soltas e cache de build** (em geral seguro; recupera espaço sem tocar nas releases com tag):

```powershell
docker image prune -f
docker builder prune -f
```

Para uma limpeza mais profunda do cache (opcional):

```powershell
docker builder prune -af
```

---

## 5. Ordem recomendada

1. `git fetch origin --prune` e `git pull` no `main`.
1. Anote o resultado de `git branch --no-merged origin/main`: **não apague** nada dali sem revisar.
1. Apague as branches **locais** já mergeadas de que não precisa (`git branch -d …`).
1. No GitHub, apague as branches **remotas** mergeadas e sem uso (ou `git push origin --delete …`).
1. Docker: liste as imagens → mantenha **latest + um** digest anterior → `docker rmi` nas tags/IDs antigos → `docker image prune` / `docker builder prune`.

---

## 6. Documentos relacionados

- [COMMIT_AND_PR.pt_BR.md](COMMIT_AND_PR.pt_BR.md) — fluxo de PR; **push só para `data-boar`**.
- [REMOTES_AND_ORIGIN.md](REMOTES_AND_ORIGIN.md) — `origin` e o remote legado.
- [DOCKER_SETUP.pt_BR.md](../DOCKER_SETUP.pt_BR.md) — convenções de build e de tags.
- [HOMELAB_VALIDATION.pt_BR.md](HOMELAB_VALIDATION.pt_BR.md) — testes de smoke depois da limpeza.
- [PLANS_TODO.md](../plans/PLANS_TODO.md) — faixa de prioridade A (Dependabot, Scout, higiene de tags).
- [OPERATOR_NOTIFICATION_CHANNELS.pt_BR.md](OPERATOR_NOTIFICATION_CHANNELS.pt_BR.md) — alertas em vários canais (GitHub, Slack, Telegram, Signal) para pessoas e CI.

---

## 7. Só o remote legado (`python3-lgpd-crawler-legacy-and-history-only`)

**Backlog, não bloqueante.** O trabalho e os pushes do dia a dia ficam no **`DataBoar/data-boar`** (`origin`). O remote extra ([REMOTES_AND_ORIGIN.md](REMOTES_AND_ORIGIN.md)) aponta para a URL de um repositório **arquivado** no GitHub (só fetch, `pushurl = no-push`).

### Objetivos da arrumação

1. **Branches locais** que ainda acompanham `python3-lgpd-crawler-legacy-and-history-only/*`: liste com `git branch -vv | Select-String legacy` (ou `grep legacy` no Unix). Para cada uma, **apague localmente** se estiver abandonada, ou **reaponte** o upstream para `origin` no `data-boar` se o trabalho continuar lá ([REMOTES_AND_ORIGIN.md](REMOTES_AND_ORIGIN.md), seção sobre reatribuir o upstream).
1. **Nenhum push** para o repositório legado a partir deste workspace; a política é intencional.
1. **Repositório antigo no GitHub** (se ainda for seu): arquivar é opcional, ou deixe-o somente leitura como histórico. **Não** apague se houver forks de outras pessoas; prefira o estado **arquivado** com um README apontando para o **data-boar**.

Isto é **documentação e disciplina**, não um recurso da aplicação. Reserve um período curto de manutenção quando o `main` estiver estável.

---

## Última atualização

Alinhado ao fluxo do **data-boar**, à limpeza opcional do **Docker** e à arrumação do remote legado da **§7**; refaça as §1 a §4 sempre que quiser uma passada de higiene.
