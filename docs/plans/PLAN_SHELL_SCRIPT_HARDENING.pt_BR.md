# Plano: Endurecimento de scripts shell (shellcheck + bats seletivo)

<!-- plans-hub-summary: Inventário de `.sh` versionados, shellcheck severity=error no check-all e bats hermético para helpers de parse (#1926 parte 2). -->

**Status:** Em progresso
**Data:** 2026-10-11
**Autores:** Fabio Leitao
**Prioridade:** P3
**GitHub:** [#1926](https://github.com/DataBoar/data-boar/issues/1926)

**Sincronizado com:** [PLANS_TODO.md](PLANS_TODO.md)

## Objetivo

Endurecer os scripts Bash versionados sem transformar cada wrapper de lab em ruído de CI: exigir **shellcheck severity=error** nos dois `check-all` gêmeos (#1926 parte 1, já no `main`), documentar um **veredito concreto por arquivo** e acrescentar uma fatia **pequena e hermética de bats**, ligada como passo local **opcional** (pula com aviso visível quando o `bats` não está instalado). **Sem job de bats no CI.**

## Critério para bats

Um script **se qualifica para bats** quando tem **ramificação real, interpretação de argumentos ou orquestração de subprocessos** que possa ser exercitada de forma **hermética** (só diretórios temporários, sem rede, sem `sudo`, sem Docker). Scripts que só envolvem fluxos longos de lab/ansible/docker entram no inventário, mas ficam **adiados**. Bibliotecas `.sh` feitas para **source** se qualificam quando as funções puras podem ser testadas sem efeitos colaterais.

| Veredito bats | Significado |
| ------------- | ----------- |
| **yes** | Bats hermético em `tests/bats/` |
| **pester** | Coberto por `tests/pester/` (bash chamado pelo PowerShell) |
| **defer** | Qualifica-se pela lógica, mas precisa de lab/rede/privilégio |
| **no** | Wrapper fino ou meta gate; só shellcheck |
| **n/a** | Exemplo/modelo em `docs/private.example/` |

## Inventário de `.sh` versionados (73 arquivos)

Avaliado na branch `epic/boar-ga-hygiene-3` com `git ls-files '*.sh'`. **Lógica** = ramificação, interpretação de argumentos ou orquestração que vale uma revisão de endurecimento.

| Caminho | Lógica | Bats | Notas |
| ---- | ----- | ---- | ----- |
| `audit.sh` | no | no | Repassa a saída ao wrapper check-all |
| `deploy/compat-matrix-config-ref/run-across-corners.sh` | yes | defer | Orquestração Docker/matriz |
| `deploy/compat-matrix-config-ref/run-config-matrix.sh` | yes | defer | Matriz de config + contêineres |
| `deploy/lab-smoke-stack/init/mssql/apply_lab_smoke.sh` | yes | defer | Init de banco na stack de lab |
| `deploy/lab-smoke-stack/init/oracle/apply_lab_smoke_pdb.sh` | yes | defer | Init Oracle do lab |
| `deploy/lab-smoke-stack/init/redis/01_lab_smoke_seed.sh` | yes | defer | Dados iniciais Redis para o smoke de lab |
| `docs/private.example/homelab/lab-op-vc-container-rsync.example.sh` | n/a | n/a | Só exemplo para o operador |
| `docs/private.example/scripts/session-b-git-filter-repo.example.sh` | n/a | n/a | Só exemplo destrutivo |
| `prep_audit.sh` | no | no | Chama o caminho audit/check-all |
| `scripts/ansible-syntax-check.sh` | yes | defer | Ansible + subprocesso |
| `scripts/check-all-security-scans.sh` | yes | defer | Orquestração de varreduras de segurança |
| `scripts/check-all.sh` | yes | no | Meta gate de publicação (evita testar a si mesmo) |
| `scripts/check-cross-platform-gaps.sh` | yes | **yes** | Espelho de argumentos do `.ps1` → Python |
| `scripts/check-hubs.sh` | no | no | Wrapper fino da checagem dos hubs de docs |
| `scripts/check-sbom.sh` | yes | defer | Ferramenta externa de SBOM |
| `scripts/ci-install-gitleaks-pinned.sh` | yes | defer | Download/instalação no CI |
| `scripts/ci_dependabot_requirements_sync.sh` | no | no | Uma única entrada Python |
| `scripts/databoar-env-load.sh` | yes | defer | Carga de arquivo env para o lab |
| `scripts/db-tool-bootstrap.sh` | yes | defer | Bootstrap de clientes de banco |
| `scripts/demo.sh` | yes | **yes** | `--help` / flags de caso (o caminho headless exige `uv`) |
| `scripts/docker/apply_wheelhouse_v1.sh` | yes | defer | Contexto de build Docker |
| `scripts/docker/build-nogil-local.sh` | yes | defer | Build Docker local |
| `scripts/docker/collect-runtime-rootfs.sh` | yes | defer | Inspeção Docker |
| `scripts/docker/compare-gil-nogil-demo-timing.sh` | yes | defer | Comparação de tempos em Docker |
| `scripts/docker/docker-image-smoke.sh` | yes | defer | Smoke da imagem |
| `scripts/dump-context.sh` | no | no | Auxiliar de dump de contexto |
| `scripts/emit-provenance.sh` | yes | defer | Ferramenta de emissão de proveniência |
| `scripts/export_public_gemini_bundle.sh` | yes | defer | Orquestração da exportação do bundle |
| `scripts/gate-trailer-attest.sh` | yes | defer | Assinatura / atestação git |
| `scripts/generate-sbom.sh` | yes | defer | Geração de SBOM |
| `scripts/grype-image-gate.sh` | yes | defer | Varredura da imagem com Grype |
| `scripts/homelab-host-report.sh` | yes | defer | Relatório de lab por SSH/coleta |
| `scripts/lab-allow-data-boar-inbound.sh` | yes | defer | Firewall/rede do lab |
| `scripts/lab-completao-container-smoke-original.sh` | yes | defer | Smoke completão em contêiner |
| `scripts/lab-completao-container-smoke.sh` | yes | defer | Smoke completão em contêiner |
| `scripts/lab-completao-container-smoke2.sh` | yes | defer | Smoke completão em contêiner |
| `scripts/lab-completao-host-smoke.sh` | yes | defer | Smoke completão no host |
| `scripts/lab-node-01-ansible-labop-podman-apply.sh` | yes | defer | Ansible + podman |
| `scripts/lab-node-01-ansible-preflight.sh` | yes | defer | Checagem prévia do Ansible |
| `scripts/labop-dep-doctor.sh` | yes | defer | Diagnóstico de lab com vários ramos |
| `scripts/labop-firewall-lib.sh` | yes | defer | Backends de firewall + sudo |
| `scripts/labop-fw-guard-ensure.sh` | yes | defer | Ajuste privilegiado |
| `scripts/labop-gate-readiness.sh` | yes | defer | Prontidão do gate + SSH |
| `scripts/labop-nfs-server-ensure.sh` | yes | defer | Ajuste de NFS + sudo |
| `scripts/labop-rfc1918-cidr-lib.sh` | yes | **yes** | Comparador CIDR puro, carregado via source |
| `scripts/labop-share-client-install.sh` | yes | defer | Orquestração da instalação de clientes |
| `scripts/labop-smb-server-ensure.sh` | yes | defer | Ajuste de SMB + sudo |
| `scripts/labop-sudoers-load-order-lib.sh` | yes | **pester** | `tests/pester/SudoersLoadOrder.Tests.ps1` |
| `scripts/lint-only.sh` | no | no | Wrapper do pre-commit |
| `scripts/native-nfpm-populate-staging.sh` | yes | defer | Staging do nfpm |
| `scripts/pre-commit-and-tests.sh` | no | no | Wrapper interno do check-all |
| `scripts/primary-linux-agent-sessions.sh` | yes | defer | Orquestração de sessões |
| `scripts/private-git-sync.sh` | yes | defer | Git aninhado + remotes |
| `scripts/pypi-publish.sh` | yes | defer | Orquestração de publicação |
| `scripts/quick-test.sh` | yes | no | Wrapper do pytest |
| `scripts/run-gitleaks-strict.sh` | no | no | Wrapper do gitleaks |
| `scripts/run-homelab-host-report.sh` | yes | defer | Wrapper do relatório por SSH |
| `scripts/run-osv-scanner.sh` | no | no | Wrapper do osv-scanner |
| `scripts/snmp-lab-ifwalk.sh` | yes | defer | Consulta SNMP no lab |
| `scripts/*-bitwarden-cli-bootstrap.sh` | yes | defer | Bootstrap de host (Bitwarden CLI) |
| `scripts/*-docker-remove-live-restore-and-restart.sh` | yes | defer | Mudança no daemon do Docker |
| `scripts/*-fix-docker-list.sh` | yes | defer | Correção da lista do Docker |
| `scripts/*-install-veracrypt-console-debian13.sh` | yes | defer | Instalação do VeraCrypt |
| `scripts/*-session-warm.sh` | yes | defer | Orquestração de aquecimento de sessão |
| `scripts/*-veracrypt-mount-private-repo.sh` | yes | defer | Montagem do VeraCrypt |
| `scripts/tool-pins.sh` | no | no | Auxiliar que imprime pins |
| `scripts/void-xbps-podman-validate.sh` | yes | defer | Validação Void/podman |
| `scripts/wheelhouse/build_glibc_incontainer.sh` | yes | defer | Build de wheel no contêiner |
| `scripts/wheelhouse/build_musl_incontainer.sh` | yes | defer | Build de wheel no contêiner |
| `scripts/wheelhouse/run_cell.sh` | yes | defer | Executor de célula do wheelhouse |
| `scripts/wheelhouse/verify_connector_c_checksum.sh` | yes | defer | Conferência de checksum |
| `scripts/wheelhouse/verify_release_sha256sums.sh` | no | no | Conferência de sha256sum |
| `scripts/workflow-security-lint.sh` | yes | defer | Lint de workflow com zizmor |

**Fatia bats (esta fase):** 3 arquivos, 11 testes — `check_cross_platform_gaps.bats`, `demo_help.bats`, `labop_rfc1918_cidr.bats`.

## Fases

| Etapa | Status |
| ----- | ------ |
| shellcheck `--severity=error` em todos os `*.sh` no `check-all.sh` / `.ps1` | ✅ Feito (em `main`) |
| Inventário por arquivo + este plano | ✅ Feito |
| `tests/bats/` hermético + passo opcional no `check-all` | ✅ Feito |
| Expandir bats para `labop-sudoers-load-order-lib` no Linux (duplicar pester) | ⬜ Pendente |
| Cobertura adicional das linhas defer via labs com fixture | ⬜ Pendente |

## Fora de escopo

- Job de bats em workflow de CI (política do operador: só local e opcional).
- Substituir o bash de Maestro/completão do lab por testes de integração em bats.
