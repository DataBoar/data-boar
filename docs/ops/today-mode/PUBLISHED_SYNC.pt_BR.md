# Publicado (release) vs versão no repositório (anti-stale)

**English:** [PUBLISHED_SYNC.md](PUBLISHED_SYNC.md)

**Objetivo:** Depois de um **tag Git**, **GitHub Release** ou push no **Docker Hub**, arquivos “today mode” datados ou tabelas nos **PLANS** podem ainda dizer “pendente no operador”. Este arquivo é o **registro curto de reconciliação**: atualize quando a realidade mudar.

**Guarda:** **`tests/test_published_sync.py`** falha se este arquivo (ou o EN) divergir de **`pyproject.toml`** (`version` + `maturity_build`), não citar a tag **`v*`** correspondente, ou ainda linkar o caminho pessoal pré-org no GitHub. Checagens de rede (PyPI / Hub) são opcionais/`skipif`.

---

## Última verificação (operador ou agente)

| Campo | Valor |
| ----- | ----- |
| **Verificado** | **2026-12-23** |
| **`pyproject.toml` em `main`** | **`1.8.1`** (`maturity_build=200`) |
| **PyPI** (publicado) | [**data-boar `1.8.1`**](https://pypi.org/project/data-boar/1.8.1/) — `pip install data-boar` (`data_boar-1.8.1-py3-none-any.whl` **2026-12-23T23:42:10Z** sha256 `b8d2fd931a0507e4836c610bf1351a2ed2cb23e01c460f4b6cd3073d6b610813`; `data_boar-1.8.1.tar.gz` **2026-12-23T23:42:13Z** sha256 `ef9c05ec0b2de937e3ee4ab1e6cca1531c929f01041d0dda6fb29fc36274d46b`). Anterior: `1.8.0`. |
| **GitHub Release Latest** (publicado) | [**v1.8.1**](https://github.com/DataBoar/data-boar/releases/tag/v1.8.1) — publicada em **2026-12-23T23:04:07Z**, tag assinada no commit `2f8fee4d` (notas: **`docs/releases/1.8.1.md`**). Anterior: `v1.8.0`. |
| **Docker Hub** (publicado) | **`1.8.1` pendente**: `fabioleitao/data_boar:latest` ainda é **`1.8.0`**. |
| **Wheelhouse** | [**`wheelhouse-x86-64-v1-2026-07-29`**](https://github.com/DataBoar/data-boar-site/releases/tag/wheelhouse-x86-64-v1-2026-07-29) — **58** `.whl` (incl. **14× `cp314t`**: 10 ML + 4 extras SQL `linux_x86_64`) |
| **Próximo publicável** | **`1.8.2`**. |

---

## Como reconfirmar (copiar/colar)

Na raiz do repo (precisa **`gh`** autenticado + rede):

```bash
git fetch origin --tags
git tag -l "v1.8.*" --sort=-version:refname | head -5
grep -nE '^(version|maturity_build)' pyproject.toml
gh release list --repo DataBoar/data-boar --limit 5
uv run pytest tests/test_published_sync.py -q
```

Docker Hub: confirma **`1.8.0`** e **`latest`** em [hub.docker.com/r/fabioleitao/data_boar/tags](https://hub.docker.com/r/fabioleitao/data_boar/tags) ou na API do registry; **descrição longa** alinhada a **[`docs/ops/DOCKER_HUB_REPOSITORY_DESCRIPTION.md`](../DOCKER_HUB_REPOSITORY_DESCRIPTION.md)**. **GitHub:** existe Release **`v1.8.0`**. **PyPI:** [página do projeto](https://pypi.org/project/data-boar/) mostra **`1.8.0`** como latest.

---

## Quando atualizar este arquivo

- **Logo após** tag + GitHub Release + push Docker de uma versão nova.
- **Opcional** numa semana calma: confirmar que a tabela ainda é verdade para os carryovers não reabrirem trabalho **já feito**.
- **Sempre** alinhar bullets de release em **`docs/plans/PLANS_TODO.md`** se ainda disserem “só no repo / pendente” para o mesmo número.

Automação: **`tests/test_published_sync.py`** (núcleo offline) + **`tests/test_about_version_matches_pyproject.py`** (`pyproject.toml` ↔ runtime / man `.TH`). Sondas de rede PyPI/Hub no teste de sync são opcionais.
