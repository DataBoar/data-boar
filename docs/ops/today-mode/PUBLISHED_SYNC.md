# Published release vs repo version (anti-stale)

**Português (Brasil):** [PUBLISHED_SYNC.pt_BR.md](PUBLISHED_SYNC.pt_BR.md)

**Purpose:** After you cut a **Git tag**, **GitHub Release**, or **Docker Hub** push, dated “today mode” files and **PLANS** tables can still say “operator pending” elsewhere. This page is the **short reconciliation record**: refresh it when reality changes.

**Guard:** **`tests/test_published_sync.py`** fails when this file (or the pt-BR twin) drifts from **`pyproject.toml`** (`version` + `maturity_build`), lacks the matching **`v*`** release tag line, or still links the pre-org personal GitHub path. Network checks (PyPI / Hub) are optional/`skipif`.

---

## Last verified (operator or agent)

| Field | Value |
| ----- | ----- |
| **Verified** | **2026-12-31** |
| **`pyproject.toml` on `main`** | **`1.8.1.post3`** (`maturity_build=282`), prepared, not yet published. Map: [`docs/releases/1.8.1.post3.md`](../../releases/1.8.1.post3.md). |
| **PyPI** (published) | [**data-boar `1.8.1.post2`**](https://pypi.org/project/data-boar/1.8.1.post2/) — ships the signed integrity manifest (wheel uploaded **2026-12-31T22:43:26Z** sha256 `4eeaa04754110ecb0804751822ac48d867102228d711d38999d2a9d9987efb37`). The defective `1.8.1` wheel (uploaded 2026-12-23T23:42:10Z) remains on PyPI as a superseded release; never reupload to it. |
| **GitHub Release Latest** (published) | [**v1.8.1.post2**](https://github.com/DataBoar/data-boar/releases/tag/v1.8.1.post2) — title **Data Boar 1.8.1.post2** (not pre-release), published **2026-12-31T21:10:34Z**. |
| **Docker Hub** (published) | **`fabioleitao/data_boar:1.8.1.post2`** + **`latest`** = `sha256:74fb60891aa39468c55556eba50942d6482b0a64db22e98217e50e4697fbf378` (linux/amd64, pushed **2026-12-31T22:39:51Z**). |
| **Wheelhouse** | [**`wheelhouse-x86-64-v1-2026-07-29`**](https://github.com/DataBoar/data-boar-site/releases/tag/wheelhouse-x86-64-v1-2026-07-29) — **58** `.whl` (incl. **14× `cp314t`**: 10 ML + 4 SQL extras `linux_x86_64`); predates `1.8.1`. |
| **Next publishable** | **`1.8.1.post3`** (prepared; tag, GitHub Release, PyPI and Docker Hub wait for the operator). **`1.8.1.post2`** is live on all channels. Historical published line: **`1.7.4.post12`**. |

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

Docker Hub: confirm **`1.8.1.post2`** and **`latest`** on [hub.docker.com/r/fabioleitao/data_boar/tags](https://hub.docker.com/r/fabioleitao/data_boar/tags) or the Registry API; **Full description** matches **[`docs/ops/DOCKER_HUB_REPOSITORY_DESCRIPTION.md`](../DOCKER_HUB_REPOSITORY_DESCRIPTION.md)**. **GitHub:** **`v1.8.1.post2`** Release exists (Latest). **PyPI:** [project page](https://pypi.org/project/data-boar/) shows **`1.8.1.post2`** as latest.

---

## When to update this file

- **Immediately after** tag + GitHub Release + Docker push for a new version.
- **Optionally** on a slow week: confirm row still true so carryover tables do not resurrect **done** work.
- **Always** align **`docs/plans/PLANS_TODO.md`** release bullets if they still say “in-repo / operator pending” for the same number.

Automation: **`tests/test_published_sync.py`** (offline core) + **`tests/test_about_version_matches_pyproject.py`** (`pyproject.toml` ↔ runtime/man `.TH`). Network PyPI/Hub probes in the sync test are optional.
