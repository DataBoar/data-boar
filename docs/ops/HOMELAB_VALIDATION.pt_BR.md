# Home lab: checagens de deploy e validação de alvos (roteiro manual)

**English:** [HOMELAB_VALIDATION.md](HOMELAB_VALIDATION.md)

**Objetivo:** Fazer **checagens concretas** numa **segunda máquina** (VM ou host de contêineres) para comprovar **deploy**, **smoke** e **cobertura de conectores** com dados **sintéticos** e, opcionalmente, **reais** em pequena escala, sem depender só do CI ou do laptop de desenvolvimento.

**Fatos específicos do operador** (hostnames reais, IPs da LAN, números de série, consumo medido, inventários) ficam na árvore **gitignored** **`docs/private/homelab/`**, não neste arquivo. A visão pública permanece **genérica**; layout e segurança em [PRIVATE_OPERATOR_NOTES.pt_BR.md](../PRIVATE_OPERATOR_NOTES.pt_BR.md).

**Não é aconselhamento jurídico.** Para dados pessoais **reais**, exija **base legal**, **minimização** e contas técnicas **somente leitura**; na dúvida, prefira dados **sintéticos** ou **amostras públicas**.

**"Completão" multi-host (rodada completa de laboratório):** Este arquivo é a **base de uma máquina** (clone, `check-all`, smoke Docker, filesystem sintético). Para o **E2E ordenado em vários hosts** (pilha Postgres/MariaDB, fixtures compactadas, caminhos opcionais de filesystem sobre SMB/NFS/**SSHFS**/WebDAV/**iSCSI**), siga **[LAB_SMOKE_MULTI_HOST.pt_BR.md](LAB_SMOKE_MULTI_HOST.pt_BR.md)** (ordem dos hosts, checklist **A–M**, definição de *completão*). **PII / publicação:** não coloque linhas de montagem reais, credenciais, endereços da LAN nem caminhos de home em documentos versionados ou issues públicas; veja [ADR 0018](../adr/ADR-0018-pii-anti-recurrence-guardrails-for-tracked-files-and-branch-history.md) e [ADR 0019](../adr/ADR-0019-pii-verification-cadence-and-manual-review-gate.md). As evidências do operador ficam em `docs/private/homelab/` (**gitignored**).

**Relacionado:** [deploy/DEPLOY.pt_BR.md](../deploy/DEPLOY.pt_BR.md) · [SONARQUBE_HOME_LAB.pt_BR.md](SONARQUBE_HOME_LAB.pt_BR.md) (servidor de qualidade, opcional) · [OPERATOR_IT_REQUIREMENTS.pt_BR.md](OPERATOR_IT_REQUIREMENTS.pt_BR.md) · [TESTING.pt_BR.md](../TESTING.pt_BR.md) · [SECURITY.pt_BR.md](../SECURITY.pt_BR.md) · **Stack mínima do lab-op (Podman + k3s):** [LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md](LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md) · **ThinkPad LAB-NODE-01 + LMDE 7:** [guia de setup](LMDE7_T14_DEVELOPER_SETUP.pt_BR.md) · **Observabilidade opcional:** [PLAN_LAB_OP_OBSERVABILITY_STACK.pt_BR.md](../plans/PLAN_LAB_OP_OBSERVABILITY_STACK.pt_BR.md) · **SIEM opcional (Wazuh):** [LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md](LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md) §6

---

## 0. Princípios

1. **Automatize localmente primeiro (qualquer máquina):** na raiz do repositório, `.\scripts\check-all.ps1` (Windows) ou o equivalente, pre-commit + `uv run pytest -v -W error` (Linux/macOS). Corrija as falhas antes de gastar tempo com a rede do lab.
1. **O lab serve para integração:** caminhos do SO, volumes Docker, portas reais de banco, firewall e "esta config roda mesmo aqui?".
1. **Sintético por padrão:** `.txt` / `.csv` feitos à mão, com padrões **falsos** de CPF/e-mail (os testes do projeto têm exemplos em formato válido; não use dados de pessoas reais).
1. **Dados reais só com permissão:** cópias de bancos de não produção, extratos anonimizados ou documentos seus ou que você tem permissão para varrer.
1. **Rotatividade de contêineres Docker:** Prefira `docker run --rm` em checagens pontuais. Se mantiver um contêiner **Data Boar** nomeado entre execuções, tenha **uma** instância principal, ou **duas** só para um **A/B** explícito (imagem ou config). Remova os descartáveis ao terminar, para portas (`8088`) e volumes ficarem previsíveis. Veja [DOCKER_SETUP.pt_BR.md](../DOCKER_SETUP.pt_BR.md) §7.
1. **Docker CE + Swarm já ativo:** Num **manager** do Swarm (inclusive homelab de **um só nó**), `docker build` e `docker run -p …` continuam servindo para as §1.3–1.5: a CLI é a mesma, e as portas publicadas ficam no host, salvo se outro serviço já usar a `8088`. Se você padroniza em **stacks** (`docker stack deploy`), traduza o `docker run` do roteiro para um Compose pequeno, com `ports:` e um bind mount para `/data`; em redes overlay, os **nomes dos serviços** funcionam como DNS (como no exemplo `lab-net` da §4). Mantenha **nomes de serviço e papéis dos nós** em notas privadas, não neste repositório.

### 0.1 Acesso pela LAN a partir de outro host do lab (dashboard / API)

Para usar o **dashboard HTTP** e a **API REST** do Data Boar a partir de **outra máquina na LAN do laboratório** (navegador num segundo PC, `curl` numa VM de teste, etc.):

| Item | Detalhe |
| ---- | ------- |
| **Porta** | **TCP 8088** por padrão (igual para `uv run` nativo e Docker `--network host -e API_HOST=127.0.0.1`). |
| **Endereço de bind** | O processo precisa escutar em **`0.0.0.0`**, não só em **`127.0.0.1`**. Use `--web --host 0.0.0.0 --port 8088` (e `--allow-insecure-http` se não estiver usando TLS na app). Imagens Docker que já fazem bind em todas as interfaces costumam estar OK; confira com `ss -tlnp` / `curl` a partir do outro host. |
| **Firewall no host (Linux)** | Liberar **entrada** **8088/tcp** **só da sub-rede da LAN** (exemplo de padrão — ajuste o CIDR: `sudo ufw allow from 10.0.0.0/16 to any port 8088 proto tcp comment 'Data Boar lab LAN'`). Mais contexto: [LMDE7_LAB-NODE-01_DEVELOPER_SETUP.pt_BR.md](LMDE7_LAB-NODE-01_DEVELOPER_SETUP.pt_BR.md). |
| **Roteador / UniFi (VLANs, Wi‑Fi, convidado)** | Se o cliente não estiver no mesmo segmento L2 do servidor, inclua regra **permitindo** a rede cliente a alcançar **servidor:8088** (e DNS se usar nomes). **IPs/VLAN reais** só em notas **gitignored**. |
| **WAN** | **Não** exponha **8088** na internet para testes casuais; use VPN ou túnel SSH se precisar de acesso remoto. |
| **TLS / proxy reverso** | Se nginx/Caddy ficar na frente na **443**, abra **443** até o proxy em vez de publicar **8088** cru na borda. |

**Dependências no host de lab:** `uv sync` (e **pacotes de sistema** do [TECH_GUIDE.pt_BR.md](../TECH_GUIDE.pt_BR.md) conforme a distro) antes do §1.1; não há pacote Python extra só para “escutar na LAN”.

**Pilha de segurança no host (firewall, AppArmor, fail2ban, EDR, integridade):** controles em camadas podem bloquear portas ou gerar ruído durante runs de lab. Veja **[DATA_BOAR_LAB_SECURITY_TOOLING.pt_BR.md](DATA_BOAR_LAB_SECURITY_TOOLING.pt_BR.md)** para o que ajustar, por quê e scripts auxiliares (`scripts/lab-allow-data-boar-inbound.ps1`, `scripts/lab-allow-data-boar-inbound.sh`).

---

## 1. Checklist base do lab (copiar e colar)

| Passo | Ação | Critério de sucesso |
| ----- | ---- | ------------------- |
| 1.1 | Clone o repositório no lab (ou `git pull`); `uv sync` | Dependências instaladas |
| 1.2 | `uv run pytest -v -W error` ou o script de checagem do projeto | Todos os testes verdes |
| 1.3 | `docker build -t data_boar:lab .` | Build concluído (reutilize esta tag em todo smoke de lab; não crie uma tag por execução; veja [DOCKER_SETUP.pt_BR.md](../DOCKER_SETUP.pt_BR.md) §7) |
| 1.4 | Crie `./data/config.yaml` a partir de [deploy/config.example.yaml](../../deploy/config.example.yaml) | YAML válido |
| 1.5 | `docker run` da imagem `data_boar:lab` com o volume `/data` e `CONFIG_PATH=/data/config.yaml` (comando completo em [DEPLOY.pt_BR.md](../deploy/DEPLOY.pt_BR.md)) | Dashboard abre em `:8088`, `/health` OK |
| 1.6 | **Inicie a varredura** (dashboard ou `POST /scan`) com `targets: []` | Termina a execução vazia, sem crash |
| 1.7 | *(Opcional)* Abra o dashboard em **mais de um** navegador de desktop | As páginas principais carregam; confira o **console do DevTools** em **Start scan** / **Config** se algo parecer errado |

**Modo Swarm:** Se o host já for **manager** do Swarm, os passos acima continuam valendo. Use uma porta **livre** se a `8088` estiver ocupada por outra stack; registre os conflitos no seu runbook privado.

**§1.7 — Motores de navegador (opcional):** Você **não** precisa de todos os navegadores do mundo. Busque **uma checagem sólida por família de motor** que importe para os **seus** usuários:

| Família | Exemplos (ilustrativos) | Por quê |
| ------- | ----------------------- | ------- |
| **Chromium** | **Microsoft Edge**, **Google Chrome**, **Vivaldi**, **Brave**, muitos forks Chromium de "privacidade" | Maior fatia dos usuários de desktop; na prática, o dashboard do Data Boar é testado principalmente em navegadores da **classe Chromium**. |
| **Gecko (Firefox)** | **Mozilla Firefox**, **Floorp** | Segundo maior motor; pega detalhes de CSS/JS que o Chromium não mostra. |
| **WebKit** | **Safari** (macOS/iOS) | Relevante se você faz demonstrações em dispositivos **Apple**; o smoke em **iPhone/iPad** já está em [HOMELAB_MOBILE_OPERATOR_TOOLS.pt_BR.md](HOMELAB_MOBILE_OPERATOR_TOOLS.pt_BR.md). |

**Helium** e outros builds de nicho: trate como **variantes extras do Chromium**, se forem baseados nele; na dúvida, um **Edge** + um **Firefox/Floorp** + o **Safari**, quando disponível, bastam para o lab. **Playwright** / **Selenium** (QA planejado) podem automatizar execuções em vários navegadores depois; veja [PLANS_TODO.md](../plans/PLANS_TODO.md) (Selenium QA).

---

## 1.5 VMs no **laptop principal** (GNOME Boxes / virt-manager) — smoke **antes** do Proxmox

**Objetivo:** Se a **torre x86 + Proxmox** ainda não estiver pronta, você já pode rodar **VMs isoladas** na **mesma** máquina usada como **lab principal** (ex.: **laptop corporativo de 14"**, desktop da família Ubuntu, muitas vezes com teto de **≤ 8 GB de RAM** em unidades antigas), com **GNOME Boxes** (simples) ou **virt-manager** / **libvirt** + **KVM** (mais controle). Isso **não** substitui a linha de hipervisor **dedicado** da §9, mas **reduz o risco** das checagens de "segundo SO" desde cedo. **Marca e modelo exatos** → `docs/private/homelab/`.

**Recursos reais (laptop de lab principal típico, mais antigo):** a **RAM** total costuma ser **≤ 8 GB**, e o **SO do host + navegador** já consome boa parte. Dê **1,5 a 3 GB** a cada VM só se aceitar swap; **Docker completo + ML/DL** dentro da VM pode ficar **apertado**. Prefira as **§1.1–1.2** (clone + `uv sync` + **pytest**) e o smoke de filesystem da **§2**, não os extras pesados de DL.

| Tipo de VM | Adequação ao roteiro do Data Boar | Notas |
| ---------- | --------------------------------- | ----- |
| **Linux** (Debian, Ubuntu, Fedora, Alpine, …) | **Sim** — os mesmos passos das §1 / §2 **dentro** da VM | Use **NAT** (padrão) para saída simples de `git`/`uv`; para testar o dashboard **visível na LAN**, como o `0.0.0.0:8088` em bare metal, configure rede em **bridge** no virt-manager ou nas opções avançadas do Boxes, se o driver de Wi‑Fi/Ethernet permitir. |
| **FreeBSD** (ex.: **15.x**) | **Exploratório** — não equivale à linha **Linux** da matriz | Instale **Python 3.12+** e dependências via **pkg**; `uv`/wheels podem diferir do Linux. Trate o sucesso como **documentação** das lacunas, não como alvo suportado de CI, salvo se você o incluir explicitamente. |
| **Haiku** | **Não** é alvo prático deste repositório hoje | Interessante como exploração pessoal de SO; **não** espere `uv sync` nem a pilha completa de conectores sem um port grande. |
| **IBM OS/2** (Warp etc.) | **Não** — só **museu / hobby** | Não há caminho para **Python 3.12+**, **`uv`** nem a pilha moderna do Data Boar. Serve para VMs de **preservação** ou **arquivo de drivers**; impacto **zero** no planejamento de compatibilidade. |
| **OpenSolaris / illumos** (ex.: **OpenIndiana**) | **Exploratório** — **não** é Linux | O **OpenSolaris** (projeto encerrado) é **legado**; prefira as distros **illumos** atuais. **Sem** wheels de Linux; Python **3.12+** e **`uv`** são **incertos**. Veja [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md), **Tier 4**. Use uma VM no **Proxmox** ou um host sobressalente quando tiver tempo. |

**Higiene:** Faça snapshots antes de experiências arriscadas com pacotes; mantenha as **imagens de disco das VMs** fora de partições pequenas; registre **nomes de VMs e caminhos de disco** só em `docs/private/homelab/`, **gitignored** (veja [PRIVATE_OPERATOR_NOTES.pt_BR.md](../PRIVATE_OPERATOR_NOTES.pt_BR.md)).

---

## 2. Alvo de filesystem sintético (o teste real de conector mais rápido)

1. No host de lab, crie um diretório, ex.: `~/lab-scan/fs-sample/`.
1. Adicione os arquivos:
   - `notes.txt` — uma linha com um CPF **sintético** em formato válido (ex.: um padrão de teste conhecido dos comentários de `tests/test_audit.py`; **não** o de uma pessoa real).
   - `sheet.csv` — cabeçalho `email` e uma linha com `test@example.invalid`.
1. No `config.yaml`, defina:

```yaml
targets:
  - name: lab-fs
    type: filesystem
    path: /data/fs-sample   # dentro do contêiner: monte o diretório do host em /data/fs-sample
    recursive: false
file_scan:
  extensions: [.txt, .csv]
  recursive: false
  scan_sqlite_as_db: false
  sample_limit: 5
```

1. Monte: `-v ~/lab-scan/fs-sample:/data/fs-sample` (ajuste o caminho do host).
1. Rode a CLI uma vez ou a varredura pelo dashboard.
1. **Passa se:** os achados aparecem no SQLite/relatório; achados de filesystem &gt; 0 para os padrões óbvios.

**Opcional:** habilite `use_content_type: true` ou a caixa de **tipo de conteúdo** do dashboard; adicione um `disguised.txt` cujos bytes começam com `%PDF-1.` para confirmar o caminho dos magic bytes (veja [USAGE.pt_BR.md](../USAGE.pt_BR.md)).

---

## 3. SQLite como arquivo de "banco" (um arquivo, sem servidor)

1. Crie ou copie um `.db` pequeno, com uma tabela e algumas colunas de texto (ou use o `sqlite3` do Python uma vez para inserir linhas sintéticas).
1. Use um alvo do tipo **filesystem** com `scan_sqlite_as_db: true` **ou** um alvo **database** com a string de conexão do SQLite; siga o [USAGE.pt_BR.md](../USAGE.pt_BR.md) para a forma escolhida.
1. **Passa se:** a sessão termina; os achados de banco ou de filesystem mostram que o SQLite foi lido.

---

## 4. PostgreSQL ou MySQL/MariaDB em Docker (SQL de lab)

1. Suba um contêiner de banco descartável no lab (na mesma rede Docker da aplicação, ou com a porta publicada no host).

```bash
# Exemplo: Postgres
docker network create lab-net
docker run -d --name lab-pg --network lab-net -e POSTGRES_PASSWORD=labpass -e POSTGRES_DB=labdb postgres:16-alpine
```

1. Crie a tabela `customers (id serial, full_name text, doc_id text)`; insira linhas **sintéticas**.
1. Adicione um alvo **database** no `config.yaml` com host `lab-pg` (se o contêiner da aplicação estiver na `lab-net`) ou `host.docker.internal` / IP da LAN, conforme a documentação de rede do host.
1. Use um usuário **somente leitura**, se possível.
1. **Passa se:** a varredura conecta; há achados, ou resultado vazio sem erros de conexão; confira `scan_failures` na sessão.

**MySQL/MariaDB:** a mesma ideia; instale as dependências do conector conforme o [TECH_GUIDE.pt_BR.md](../TECH_GUIDE.pt_BR.md).

**Compose e dados prontos:** Para uma pilha **pronta** com dois bancos (Postgres + MariaDB), tabelas sintéticas `lab_customers` / `lab_notes` e o exemplo `config.lab-smoke.example.yaml`, use **`deploy/lab-smoke-stack/`** e siga **[LAB_SMOKE_MULTI_HOST.pt_BR.md](LAB_SMOKE_MULTI_HOST.pt_BR.md)** (ordem dos hosts, firewall, fixtures compactadas, compartilhamentos).

---

## 5. NoSQL (extras opcionais)

- **MongoDB:** exige `uv sync --extra nosql` (ou equivalente); coleção pequena com documentos sintéticos.
- **Redis:** valores string com e-mails sintéticos; respeite memória e TTL no lab.

**Passa se:** o conector roda; registre qualquer `ModuleNotFoundError` como "instalar o extra" no seu runbook.

---

## 6. Alvo de API REST (opcional)

- Aponte para um **mock** ou uma API JSON trivial no lab (ex.: um contêiner Flask pequeno que devolve JSON estático com campos sintéticos).
- **Passa se:** o conector de API termina; os achados ou os motivos de pulo registrados são compreensíveis.

---

## 7. Arquivos compactados (`scan_compressed`)

1. Adicione um `.zip` com um `.txt` que contenha um padrão sintético de PII.
1. Defina `file_scan.scan_compressed: true`, ou use `--scan-compressed` na CLI / a caixa do dashboard.
1. Instale o extra **compressed** se usar `.7z` (`uv sync --extra compressed`).
1. **Passa se:** o arquivo interno gera achados.

---

## 8. Smoke de licenciamento (opcional, modo enforced)

1. Com `licensing.mode: enforced` e **sem** `.lic` válido, espere o **bloqueio** da CLI/API (veja [LICENSING_SPEC.pt_BR.md](../LICENSING_SPEC.pt_BR.md)).
1. Volte para `open` nos testes gerais de lab, salvo se estiver validando de propósito o empacotamento comercial.

---

## 9. Vários hosts Linux (matriz opcional: DNS, SSH, distros diferentes)

**Objetivo:** O "homelab acidental" costuma crescer para **várias máquinas** (ex.: laptop do dia a dia, mini-PC, Raspberry Pi e, depois, um **hipervisor + VMs**). O roteiro é o mesmo da §1, mas **repita uma fatia mínima** em cada classe de SO para pegar surpresas de **glibc e musl**, **ARM e x86_64**, **gerenciador de pacotes**, **RAM** e **virtual ou bare metal**.

**Política (operador + agente):** **não** instale pacotes de sistema (`apt`, `xbps`, `apk`, …) por automação sem a aprovação do operador. Se faltarem o `uv` ou os headers do Python, registre e deixe o operador instalar; então repita as §1.1–1.2.

| Papel do host (exemplo) | Checagens sugeridas | Notas |
| ----------------------- | ------------------- | ----- |
| **Lab principal / dashboard** (ex.: Debian/Ubuntu ou **desktop baseado em Ubuntu**, como Linux Mint, **Zorin OS**, Pop!_OS, com Docker CE; nome DNS interno só em notas privadas) | §1.1–1.2; `uv run python main.py --web --host 0.0.0.0 --port 8088`; `/health`; uma varredura pelo dashboard; §2 opcional | Comprova **bind na LAN**, firewall e o `config.yaml` real (gitignored). Trate como Ubuntu para pacotes `apt` e documentação do Docker. O **modo Swarm** no mesmo host não impede as §1.3–1.5; atenção a conflitos de porta. As §1.3–1.5 com Docker são opcionais se você já roda pelo venv. |
| **Segundo Linux x86_64** (ex.: Void, Alpine, baseado em musl) | §1.1–1.2 no mínimo; o mesmo **filesystem sintético** da §2, se os caminhos diferirem | Atenção a **wheels / dependências nativas** (ex.: `cryptography`, `lxml`); podem exigir ferramentas de build, que o **operador** instala conforme a distro. O **Void rolling** pode trazer **Python 3.14+** enquanto a documentação ainda cita exemplos **3.12–3.13**; isso atende a **`requires-python >=3.12`**. Confirme com **`uv sync`** + **`pytest`** nesse host (**`LAB_SOFTWARE_INVENTORY.md`** privado, §3.3). |
| **RHEL/Fedora/AlmaLinux** (família corporativa) | §1.1–1.2 + §2; use **`dnf`** para dependências de sistema (veja [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md), Tier 1) | **AlmaLinux 9** ou **Fedora 40+** recomendados; o **RHEL 8** pode precisar de **SCL** para o Python 3.12. Registre diferenças de **nome de pacote** (ex.: `python3.12-devel` e `python3.12-dev`) em notas privadas ou no troubleshooting público. |
| **Arch/Manjaro/BigLinux** (rolling, `pacman`) | §1.1–1.2 + §2; veja [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md), Tier 2 | **Arch** ou **Manjaro** primeiro; o **BigLinux** deve se comportar de modo parecido. **Rolling** pode expor cedo problemas **novos** de dependência. |
| **Gentoo** (baseado em código-fonte, `emerge`) | §1.1–1.2 só se houver tempo; veja [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md), Tier 3 | Instalação **lenta**; as **USE flags** importam; teste para casos extremos de **compilação**, não como primeiro smoke. |
| **illumos** (OpenIndiana, OmniOS, …) / mídia legada do **OpenSolaris** | **Exploratório** — [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md), **Tier 4** | **Não** é Linux com glibc; espere dificuldade com **build/pip**. Prefira o **illumos atual** às ISOs sem manutenção do **OpenSolaris** em qualquer máquina ligada à rede. |
| **SBC ARM** (ex.: Raspberry Pi 3) | §1.1–1.2; **CLI de execução única** num alvo de filesystem minúsculo; evite o extra **DL** completo, salvo em experiências | Prefira `scan.max_workers: 1` e pule o sentence-transformers, a menos que a RAM permita; documente o "perfil Pi" em notas privadas. |
| **Hipervisor "servidor principal"** (ex.: **Proxmox VE**, baseado em Debian, numa torre **x86_64** com bastante RAM/disco) | Rode as §1–§2 (e, opcional, o lab de banco da §4) **dentro de uma VM Linux ou LXC**, não na raiz do hipervisor, salvo escolha deliberada | **VM:** Debian/Ubuntu (ou derivado) combina com a maior parte da documentação e dos exemplos de Docker. **Rede:** vmbr/bridge ou VLAN, para a VM alcançar os contêineres de banco ou alvos da LAN conforme o seu desenho; use **nomes DNS da VM** no `config.yaml` da §4. **Armazenamento:** disco suficiente para repositório + cache do `uv` + camadas do Docker. Registre nome do nó Proxmox, VMID e bridges só em notas privadas. |
| **Mac Intel antigo** (ex.: um **Mac mini** mais velho, fora de serviço até o conserto) | **Adie** a linha inteira até a máquina **ligar** e aceitar um Python **suportado** (3.12+); depois, §1.1–1.2 e Docker opcional (**Docker Desktop** ou **Colima**) | **Menor prioridade** da matriz; não bloqueia os outros hosts. Um macOS muito antigo pode não suportar o Python atual; registre o limite em notas privadas quando a máquina voltar. |
| **Desktop x86_64 comum sobressalente** (ex.: torre antiga classe **Core i3**, sem marca/OEM; **opcional**, só se precisar de mais máquina) | **§1.1–1.2** + **§2** pela CLI ou dashboard leve; evite **DL** pesado e varreduras paralelas grandes, a menos que RAM (≥8 GB) e disco sobrem | **Não é exigido** pelo plano. Use quando a principal estiver ocupada, quando quiser uma máquina **dedicada** a varreduras longas ou quando precisar de mais um Linux **glibc** sem tocar na torre Proxmox. Prefira **distro leve** + SSD, se houver; SSD + RAM melhoram o `uv`/Docker com menos custo que CPU. Registre modelo/RAM/disco só em notas privadas. |
| **Laptop x86_64 secundário (classe corporativa moderna, ex.: ThinkPad LAB-NODE-01 Gen 3–4 ou similar)** | **§1.1–1.2** + **§2** + **§1.3–1.6** opcionais; veja a **§9.2** para ideias de Docker / pytest em **paralelo** | Muitas vezes **bem mais rápido** e com **mais RAM** que um laptop de lab principal **antigo**. **Habilite cedo** se quiser uma máquina **dedicada** a picos: vários smokes com **`docker run`**, **`pytest -n`** (`pytest-xdist`) ou stacks **Compose**, **sem** carregar a máquina do dia a dia. **Linux direto + Docker CE** costuma ser melhor que **Proxmox em laptop** (Wi‑Fi, suspensão, dificuldade com passthrough de GPU). **Orquestração:** primeiro **Docker Compose** ou **Swarm de um nó**; **k3s** só se quiser mesmo praticar Kubernetes; reserve **Proxmox + muitas VMs** para a **torre**. A **TI corporativa** pode publicar **imagens base espelhadas** num **registry local** neste host; o seu trabalho continua sendo o smoke da **§1.5** por tag de imagem. **SO:** família **Ubuntu/Zorin** nativa ou **Win11+WSL2**; **MTM/RAM** exatos só em **`docs/private/homelab/`**. |
| **Laptop de desenvolvimento Windows 11, distros WSL2 extras** (a mesma máquina física do **dev principal**) | **§1.1–1.2** + **§2** **dentro de cada** distro que importa (clone em **ext4**, não em `/mnt/c/…`) | Ampliação **opcional** da matriz: ex.: **Debian** (padrão) + **Ubuntu 24.04** para paridade com a linha Ubuntu, **só** se o espaço livre em **`C:`** e a **RAM** permitirem ([WINDOWS_WSL_MULTI_DISTRO_LAB.pt_BR.md](WINDOWS_WSL_MULTI_DISTRO_LAB.pt_BR.md)). **Não** conta como outro laptop físico; veja o quadro dos **três laptops** abaixo. |

**Três laptops (hardware do operador, papéis genéricos):** **(1)** dev **Windows + WSL**, **(2)** lab principal em **Linux nativo** (ex.: derivado do Ubuntu com Docker), **(3)** laptop **secundário** (muitas vezes com silício **mais novo**, bom para trabalho de lab em **paralelo**; veja a linha acima). As distros **WSL** no **(1)** somam diversidade de **software**, não um quarto **equipamento**.

### 9.2 Estação de testes em paralelo (opcional — laptop secundário ou VM na torre)

**Objetivo:** Rodar muitos jobs curtos de **Docker** ou **pytest** **ao mesmo tempo**, para ganhar tempo e poupar **CPU/RAM** da máquina principal de desenvolvimento.

| Abordagem | Complexidade | Quando |
| --------- | ------------ | ------ |
| **Laço de shell / `GNU parallel`** + `docker run --rm …` | **Baixa** | N imagens ou N configs mínimas; bom num Linux **recém-instalado** com Docker. |
| **Docker Compose** com `profiles` ou vários serviços | **Baixa** | Poucas stacks fixas (ex.: aplicação + Postgres falso) lado a lado, em portas diferentes. |
| **Docker Swarm de um nó** + stacks | **Média** | Você já usa Swarm em outro lugar: mesmo modelo mental; DNS **overlay** para smokes com vários serviços. |
| **pytest-xdist** (`-n auto`) no repositório clonado | **Baixa** | Paralelismo de **CPU** em testes unitários/integração; não substitui as checagens **multicontêiner** da §4. |
| **k3s / k0s** no laptop | **Mais alta** | Só para aprender ou simular um deploy de produção; **não** é exigido para validar o Data Boar. |
| **Hipervisor completo no laptop** (Proxmox etc.) | **Em geral, pule** | Prefira **torre + Proxmox** para VMs 24/7; laptops somam atrito de **energia/rede**. |

**Imagens feitas pela TI:** Se a **TI** fornece imagens base **endurecidas** ou **air-gapped**, aponte o **`docker pull`** para o **registry** dela e rode o mesmo smoke das **§1.3–1.5**. A TI não precisa rodar o Data Boar, salvo se a política exigir.

**SSH:** `you@<hostname>` (o seu usuário de lab) com chaves é ideal para checagens **somente leitura** (`git rev-parse HEAD`, `uv run pytest -q`, `ls report.output_dir`). Use **nomes DNS internos** definidos por você (ex.: `audit-laptop`, `mini-pc`, `arm-sbc`). **Não coloque hostnames reais, IPs da LAN nem caminhos de home no repositório público do GitHub**; registre-os só em `docs/private/homelab/`, **gitignored**, ou na sua wiki ([PRIVATE_OPERATOR_NOTES.pt_BR.md](../PRIVATE_OPERATOR_NOTES.pt_BR.md)).

### 9.3 Simulação de cluster, Alpine / AlmaLinux e quando a escala horizontal importa

**Depois** que a **torre x86 + Proxmox** (ex.: classe HP ML310e) estiver disponível, você pode rodar **várias VMs Linux** (**Alpine**, **AlmaLinux** ou outras linhas da **matriz** em [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md)), cada uma com **Docker** e/ou **Podman**, para **simular** um ambiente de **vários nós** (VMs independentes ≈ "nós" independentes) em trabalho **guiado por plano**: ingress + réplicas, divisão de workers, ensaios de resiliência. **Escala horizontal** e **HA** viram **prioridade de plano** quando os interessados precisam de **histórias de SLA**, quando testes de carga mostram **saturação de um nó** ou quando o produto/documentação supõe **N réplicas**, não na primeira passada **–1L**. Detalhes e a tabela de **quando se preocupar**: [LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md](LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md) §5.

### 9.1 Quando ter o hardware pronto (operador; em sincronia com a ordem –1L do PLANS_TODO)

Estas são tarefas manuais **suas**; o plano do repositório só precisa que você esteja **pronto o bastante** antes de uma sessão focada de validação.

| Critério | Tenha isto pronto antes de reservar tempo para a **–1L / §9** nesse alvo |
| -------- | ------------------------------------------------------------------------ |
| **Siga em frente agora** | Nada espera pela torre futura nem pelo Mac quebrado. Continue com o **principal** + **segundo x86_64** (ex.: musl) + **ARM**, como já consta no [PLANS_TODO](../plans/PLANS_TODO.md) (§ H1, item 0). |
| **Proxmox / x86 "servidor principal do lab"** (ex.: classe torre com **Xeon**, hipervisor **baseado em Debian**) | **Proxmox instalado**; **≥1 VM Linux ou LXC privilegiado** com CPU/RAM/disco suficientes; **rede** (bridge/VLAN) coerente com o modo como você vai rodar o Data Boar e os contêineres de banco da §4; a **VM** com `git` + **`uv`** e/ou **Docker**. Depois, rode as **§1 + §2 completas** na **VM** (trate-a como qualquer outra linha Linux da tabela). Opcional: tire de um laptop os labs Postgres/MySQL duradouros da **§4** quando isto estiver estável. |
| **Mac mini Intel (ou similar), hoje sem funcionar** | **Nenhuma** preparação para este plano até o hardware ser **consertado e ligar**; aí releia a linha **Mac Intel antigo** e confira o suporte a Python/Docker naquela versão do macOS. |
| **Desktop sobressalente classe i3** (opcional) | **Sem** prazo. Ligue só se quiser **mais capacidade x86_64** (veja a linha na tabela da §9). Antes de uma sessão: instalação limpa de **Linux** (a família Debian/Ubuntu mantém paridade com a documentação), **≥8 GB de RAM** se possível, SSD recomendado; depois, as mesmas **§1.1–1.2 + §2** de qualquer outra linha Linux. |
| **Laptop secundário (classe corporativa moderna, ex.: classe LAB-NODE-01 Gen 3–4)** | **Priorize logo** se ele superar os laptops de lab antigos em **CPU/RAM**: **Linux + Docker** direto ou **Win11+WSL2**; depois, **§1.1–1.2 + §2** e, opcionais, os smokes paralelos da **§9.2**. Registre **MTM/RAM** em **`docs/private/homelab/`**. |

**Quando atualizar o PLANS_TODO:** Depois que **cada** host concluir as §1.1–1.2 e **ou** as §1.3–1.6 **ou** a §2, acrescente uma nota **datada de uma linha** em **`docs/private/homelab/`** (gitignored) e, se quiser, marque a **ordem –1L** como *Tracked (partially done)* na lista central; **não** como **Done** até os critérios da §12 serem atendidos.

---

## 10. SonarQube (opcional)

Se você mantém um servidor SonarQube no lab, siga [SONARQUBE_HOME_LAB.pt_BR.md](SONARQUBE_HOME_LAB.pt_BR.md). A validação lá é de **qualidade de código**, não de conectividade de dados.

---

## 11. Registrar os resultados (leve)

Mantenha uma **nota datada** (ex.: em **`docs/private/homelab/`** ou numa wiki pessoal): data, hostnames testados, tag da imagem, alvos testados, passou/falhou e **uma** lição (ex.: "o Postgres precisou de `host` = nome do serviço na lab-net"). Atualize o **PLANS_TODO** só quando mudar comportamento suportado ou encontrar uma lacuna de documentação que valha corrigir no repositório.

### 11.1 Lockfile e imagem publicada (alinhar a –1L com –1 / –1b)

Quando **`uv.lock`**, **`requirements.txt`** ou **`Dockerfile`** mudarem no **`main`**, mantenha **Docker Hub** e **lab** no mesmo ritmo: atualize uma imagem **local** com **`scripts/docker-lab-build.ps1`**, **publique** conforme **[DOCKER_IMAGE_RELEASE_ORDER.pt_BR.md](DOCKER_IMAGE_RELEASE_ORDER.pt_BR.md)** (semver no `pyproject.toml`, critério do Scout, descrição do Hub quando preciso) e depois rode as **§1.3–1.6** num host de lab com **`fabioleitao/data_boar:latest`** ou a mesma tag **semver**, para o digest testado ser o mesmo que o usuário recebe no pull. Registre o **`git` HEAD**, o hash do **`uv.lock`** e o **image ID** só em **`docs/private/homelab/`**, não neste arquivo.

---

## 12. Quando uma passada de lab está concluída

- A imagem é construída; licenciamento **open** padrão; **pelo menos uma** execução de filesystem sintético; **opcional**, uma execução com contêiner SQL.
- A **produção** ainda exige backup, segredos, TLS, limites de taxa e revisão jurídica da sua organização. Este roteiro dá **confiança técnica**, não aprovação para produção.

---

## Ver também

- [LAB_SMOKE_MULTI_HOST.pt_BR.md](LAB_SMOKE_MULTI_HOST.pt_BR.md) — lab **multi-host** de banco + filesystem, **SSHFS / WebDAV / iSCSI→FS** opcionais, checklist **A–M** e o que "**completão**" significa em relação à base da §1 deste arquivo.
- [OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md](OS_COMPATIBILITY_TESTING_MATRIX.pt_BR.md) — **quais distros Linux** testar (RHEL/Fedora/AlmaLinux, Arch/Manjaro/BigLinux, Gentoo, musl), por **relevância em produção** e disponibilidade de **Python 3.12+**.
- [LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md](LAB_OP_MINIMAL_CONTAINER_STACK.pt_BR.md) §5 — **torre / Alpine / AlmaLinux**, simulação de "cluster" com várias VMs e **quando** priorizar **HA / escala horizontal** (em relação à base **–1L**).
- [HOMELAB_LOCAL_REPOSITORIES.pt_BR.md](HOMELAB_LOCAL_REPOSITORIES.pt_BR.md) — **registry Docker local** e **repositório apt** no Proxmox, **depois** que o servidor estiver pronto; permite validação **offline**, pulls **mais rápidos** e **teste** de builds `.deb` antes do lançamento público.
- [HOMELAB_HOST_PACKAGE_INVENTORY.pt_BR.md](HOMELAB_HOST_PACKAGE_INVENTORY.pt_BR.md) — o que o repositório **espera** no Linux e os pacotes instalados na **sua** máquina (script de inventário; o GitHub/CI não os enxerga).
- [HOMELAB_POWER_AND_ELECTRICAL_PLANNING.pt_BR.md](HOMELAB_POWER_AND_ELECTRICAL_PLANNING.pt_BR.md) — calcule **consumo**, **dimensionamento de nobreak** e capacidade dos **disjuntores** antes de faltar tomada ou desarmar o disjuntor.
- [Rede do lab com UniFi](HOMELAB_UNIFI_UDM_LAB_NETWORK.pt_BR.md) — **UniFi Dream Machine SE**: padrões de **VLAN/firewall** do lab e consulta **SNMP** a partir de um laptop **antes** de existir um servidor de monitoração.
- [HOMELAB_MOBILE_OPERATOR_TOOLS.pt_BR.md](HOMELAB_MOBILE_OPERATOR_TOOLS.pt_BR.md) — **iPhone / tablet Android** como ferramentas do operador: app UniFi, notificações do GitHub, Bitwarden, SSH na LAN, smoke da interface web, inventário por **foto** (só em notas privadas).
- [WINDOWS_WSL_MULTI_DISTRO_LAB.pt_BR.md](WINDOWS_WSL_MULTI_DISTRO_LAB.pt_BR.md) — **laptop de desenvolvimento Windows:** distros **WSL2** extras para a matriz da §9, se **disco/RAM** permitirem; inventário com **`windows-dev-report.ps1`**.
- [PRIVATE_OPERATOR_NOTES.pt_BR.md](../PRIVATE_OPERATOR_NOTES.pt_BR.md) — fatos **reais** do homelab e documentação **pública** (`docs/private/homelab/`; sem links Markdown para caminhos privados no GitHub).
- [TOKEN_AWARE_USAGE.md](../plans/TOKEN_AWARE_USAGE.md) — depois da validação no lab, volte ao trabalho de uma linha por sessão ([PLANS_TODO.md](../plans/PLANS_TODO.md)).
- [CODE_PROTECTION_OPERATOR_PLAYBOOK.pt_BR.md](../CODE_PROTECTION_OPERATOR_PLAYBOOK.pt_BR.md) — faixa de prioridade A (dependências, Scout, Hub) antes de picos de trabalho em features, quando urgente.
