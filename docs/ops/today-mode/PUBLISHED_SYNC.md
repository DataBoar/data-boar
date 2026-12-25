# Published release vs repo version (anti-stale)

**Português (Brasil):** [PUBLISHED_SYNC.pt_BR.md](PUBLISHED_SYNC.pt_BR.md)

**Purpose:** After you cut a **Git tag**, **GitHub Release**, or **Docker Hub** push, dated “today mode” files and **PLANS** tables can still say “operator pending” elsewhere. This page is the **short reconciliation record**: refresh it when reality changes.

**Guard:** **`tests/test_published_sync.py`** fails when this file (or the pt-BR twin) drifts from **`pyproject.toml`** (`version` + `maturity_build`), lacks the matching **`v*`** release tag line, or still links the pre-org personal GitHub path. Network checks (PyPI / Hub) are optional/`skipif`.

---

## Last verified (operator or agent)

| Field | Value |
| ----- | ----- |
| **Verified** | **2026-12-25** |
| **`pyproject.toml` on `main`** | **`1.8.1.post1`** (`maturity_build=201`) — fix: the published `1.8.1` PyPI wheel/sdist shipped without the signed integrity manifest (ADR-0093), so the installed package reports `-alpha`/`TAMPER`. Map: [`docs/releases/1.8.1.post1.md`](../../releases/1.8.1.post1.md). |
| **PyPI** (published) | [**data-boar `1.8.1.post1`**](https://pypi.org/project/data-boar/1.8.1.post1/) — fixed, ships the signed integrity manifest (wheel uploaded **2026-12-24T22:50:19Z** sha256 `bd44ec1a105204f969a896146228a7ef6e8aa4550ec5cd97659945d32e117ad6`). The defective `1.8.1` wheel (uploaded 2026-12-23T23:42:10Z) remains on PyPI as a yanked/superseded release; never reupload to it. |
| **GitHub Release Latest** (published) | [**v1.8.1.post1**](https://github.com/DataBoar/data-boar/releases/tag/v1.8.1.post1) — title **Data Boar 1.8.1.post1** (not pre-release), published **2026-12-24T22:21:45Z**. |
| **Docker Hub** (published) | **`fabioleitao/data_boar:1.8.1.post1`** + **`latest`** = `sha256:18e17ac45ae05090f1b473f4ddb7d1e3ffb81ed09a04129bc1fa4dd110c0bb83` (linux/amd64, pushed **2026-12-24T23:59:47Z**). |
| **Wheelhouse** | [**`wheelhouse-x86-64-v1-2026-07-29`**](https://github.com/DataBoar/data-boar-site/releases/tag/wheelhouse-x86-64-v1-2026-07-29) — **58** `.whl` (incl. **14× `cp314t`**: 10 ML + 4 SQL extras `linux_x86_64`); predates `1.8.1`. |
| **Next publishable** | none pending — `1.8.1.post1` is live on PyPI, GitHub Release and Docker Hub. Historical published line: **`1.7.4.post12`**. |

---

## How to re-check (copy/paste)

From repo root (needs **`gh`** auth + network):

```bash
git fetch origin --tags
git tag -l "v1.8.*" --sort=-version:refname | head -5
grep -nE '^(version|maturity_build)' pyproject.toml
gh release list --repo DataBoar/data-boar --limit 5
uv run pytest tests/test_published_sync.py -q
```

Docker Hub: confirm **`1.8.0`** and **`latest`** on [hub.docker.com/r/fabioleitao/data_boar/tags](https://hub.docker.com/r/fabioleitao/data_boar/tags) or the Registry API; **Full description** matches **[`docs/ops/DOCKER_HUB_REPOSITORY_DESCRIPTION.md`](../DOCKER_HUB_REPOSITORY_DESCRIPTION.md)**. **GitHub:** **`v1.8.0`** Release exists. **PyPI:** [project page](https://pypi.org/project/data-boar/) shows **`1.8.0`** as latest.

---

## When to update this file

- **Immediately after** tag + GitHub Release + Docker push for a new version.
- **Optionally** on a slow week: confirm row still true so carryover tables do not resurrect **done** work.
- **Always** align **`docs/plans/PLANS_TODO.md`** release bullets if they still say “in-repo / operator pending” for the same number.

Automation: **`tests/test_published_sync.py`** (offline core) + **`tests/test_about_version_matches_pyproject.py`** (`pyproject.toml` ↔ runtime/man `.TH`). Network PyPI/Hub probes in the sync test are optional.
