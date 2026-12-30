# Cross-platform script pairing (Windows `.ps1` ↔ Linux/macOS `.sh`)

**Português (Brasil):** [SCRIPTS_CROSS_PLATFORM_PAIRING.pt_BR.md](SCRIPTS_CROSS_PLATFORM_PAIRING.pt_BR.md)

## Purpose

Some **developer gates** and **thin wrappers** exist in **two forms**: **PowerShell** (historical primary workstation: Windows 11) and **bash** (Linux / macOS, CI-like shells, collaborators). This document is the **contract** to keep them **behaviourally aligned** when either side changes — similar in spirit to **code → English docs → pt-BR docs**, but for **automation entry points**.

**Related:** **`.cursor/rules/repo-scripts-wrapper-ritual.mdc`** (always skim the hub before reinventing shell), **`docs/ops/TOKEN_AWARE_SCRIPTS_HUB.md`**, **`.cursor/skills/token-aware-automation/SKILL.md`**.

## Rules (maintainers + assistants)

1. **Paired scripts:** When you **add** or **change behaviour** (flags, order of steps, exit codes, retry logic) in one member of a pair, update the **sibling** in the **same PR** when practical; if not, add a **tracked TODO** (e.g. `PLANS_TODO.md` row) and link both filenames so the gap is visible.
2. **New gate wrapper:** If you introduce a **new** Windows-first **`scripts/*.ps1`** that operators are expected to run routinely from the repo root, consider whether a **`scripts/*.sh`** twin is warranted for Linux — and vice versa if you add a **Linux-first** **`*.sh`** that Windows contributors would miss.
3. **Not everything is paired:** Lab-only **`*.sh`** (SSH targets), Windows-only **`es-find.ps1`**, and large orchestrators may stay **single-platform**; document that in the hub row or script header instead of inventing a hollow twin. Example: **`deploy/demo/bin/demo-restore-baseline.sh`** runs only on the Linux demo host (rootless Podman `ExecStartPre`), so it has no `.ps1` twin.
   The local demo harness **`deploy/demo-local/*.sh`** (`up`, `down`, `rehearsal`, `build-extras`, `boar`, `web`; #1447) is the same case: Linux host-only (rootless Podman, `/proc`, cgroup v2), so there is no `.ps1` twin. Each script says so in its header.
4. **Canonical behaviour:** The **`.ps1`** remains the **reference** for Windows-first docs strings today; **`.sh`** mirrors **intent** (`uv`, `pre-commit`, `pytest` flags). If behaviour diverges, fix the drift — do not “paper over” with docs-only claims.

## Current paired gates (dev PC)

| Intent | Windows | Linux / macOS |
| ------ | ------- | ------------- |
| Full gate (gatekeeper + plans + pre-commit + pytest + security scans) | `scripts/check-all.ps1` (`-Enforced` = + Semgrep) | `scripts/check-all.sh` (`--enforced` = + Semgrep) |
| Audit `scripts/*.ps1` vs `.sh` + pairing doc (report only; no empty twins) | `scripts/check-cross-platform-gaps.ps1` | `scripts/check-cross-platform-gaps.sh` |
| Security scans only (Bandit + Zizmor; fail-collect) | `scripts/check-all-security-scans.ps1` | `scripts/check-all-security-scans.sh` |
| Lint / hooks only | `scripts/lint-only.ps1` | `scripts/lint-only.sh` |
| Pytest subset (`-Path` / `-Keyword`) | `scripts/quick-test.ps1` | `scripts/quick-test.sh` |
| Pre-commit + full pytest (no gatekeeper / no plans-stats) | `scripts/pre-commit-and-tests.ps1` | `scripts/pre-commit-and-tests.sh` |
| Grype release image gate (`--fail-on high --only-fixed` + `.grype.yaml`) | `scripts/grype-image-gate.ps1` | `scripts/grype-image-gate.sh` |
| PyPI publish dispatch (OIDC via `publish-pypi.yml`; zero workstation token) | `scripts/pypi-publish.ps1` | `scripts/pypi-publish.sh` |
| PowerShell logic (Pester, pinned) | `scripts/run-pester.ps1` | *(same — `check-all.sh` calls `pwsh run-pester.ps1` when `pwsh` on PATH)* |
| Stacked private repo sync (`docs/private/`) | `scripts/private-git-sync.ps1` | `scripts/private-git-sync.sh` |
| Gate trailer SSH attestation (`Gate-*-Approved-By:` decorative sig) | `scripts/gate-trailer-attest.ps1` | `scripts/gate-trailer-attest.sh` |
| Pinned uv resolver for `check-all` (#2232): `.github/uv-version` → cache, exact uv on PATH, or SHA256-verified download (`KNOWN_ASSET_SHA256` in `tests/test_uv_version_single_source.py`); idempotent | `scripts/pinned-uv.ps1` | `scripts/pinned-uv.sh` |

**Note:** `check-all.ps1` calls **`gatekeeper-audit.ps1`**, then **`gate_change_tripwire.py --base origin/main`** (same range as CI — issue **#1385**), the **Rust guard** (`cargo fmt` / `check` / `test` under `rust/boar_fast_filter/`), then **`plans-stats.py --write`**, **`check_hubs.py`**, **`run-pester.ps1`** (Pester **5.6.1** under `tests/pester/` — issue **#984**), then delegates to **`pre-commit-and-tests.ps1`**, then **`check-all-security-scans.*`** (Bandit + Zizmor; optional Semgrep with **`-Enforced`** / **`--enforced`** — issue **#1044**, fail-collect; Semgrep engine tag from **`semgrep.yml`** — **#1793**). **`check-all.sh`** mirrors that order: PII seeds through **`uv run python scripts/gatekeeper_audit.py`** (no **`pwsh`** dependency — issue **`#560`**), same tripwire, same Rust guard with **`PYO3_USE_ABI3_FORWARD_COMPATIBILITY`**, **`plans-stats.py`**, **`check_hubs.py`**, **`run-pester.ps1`** when **`pwsh`** is available, then **`pre-commit-and-tests.sh`**, then **`check-all-security-scans.sh`**. The **`pre-commit`** bundle also invokes **`gatekeeper_audit.py`** on each commit alongside the other guards. **`pre-commit-and-tests.*`** skips gatekeeper, Rust, and plans-stats by design; it runs **`tests/security/test_mem_integrity.py`** first (Hypothesis + PyO3), then the full pytest suite with **`--deselect`** on that file so the gate stays explicit without duplicating Hypothesis examples.

**Linux/macOS Rust extension build (#2186 / #2417):** After the Rust **guard**, **`check-all.sh`** (not **`check-all.ps1`** today) runs a second subshell: **`cargo fetch --locked --manifest-path rust/boar_fast_filter/Cargo.toml`**, then sets **`CARGO_NET_OFFLINE=true`**, uninstalls any stale **`boar_fast_filter`** wheel from the uv venv, **`cargo clean -p boar_fast_filter --release`**, and **`uv run maturin develop --release`** into that venv. It then exports **`BOAR_REQUIRE_RUST=1`** so pytest fails loudly if the extension is missing (parity tests do not **`importorskip`**). **`#2417`:** the fetch step must run **inside** that subshell **before** offline mode — a cold Cargo cache otherwise fails the maturin step (e.g. missing **`portable-atomic`**). CI regression: **`tests/test_scripts.py`** (`test_check_all_rust_build_fetches_locked_crates_before_offline`). Troubleshooting hints: [TROUBLESHOOTING.md](../TROUBLESHOOTING.md) *Local publish gate (`check-all`): Rust extension build*.

## Verification

- **Linux / CI:** `bash -n scripts/<name>.sh` (see **`tests/test_scripts.py`**).
- **Windows:** PowerShell parse checks for **`*.ps1`** in the same test module.
