# Credenciais e segredos do lab — entrega segura (sem colar no chat)

**English:** [CREDENTIALS_AND_LAB_SECRETS.md](CREDENTIALS_AND_LAB_SECRETS.md)

**Objetivo:** Permitir que o operador e o assistente trabalhem com **SNMP, chaves de API e senhas** do LAB-OP (ex.: UniFi LAB-ROUTER-01-SE) **sem** colar segredos no chat do Cursor nem em arquivos **versionados** do repositório.

---

## Regras (inegociáveis)

1. **Nunca** cole senhas, community strings, tokens de API ou chaves privadas **no chat**.
1. **Nunca** commite segredos no **`main`**: nem em regras `.mdc`, nem no `AGENTS.md`, nem em skills, nem em `docs/` públicos.
1. **Pode** guardar cópias **só do operador** em **`docs/private/`** (gitignored), se aceitar o risco em **disco** (backup, criptografia, política de sync do pCloud). Prefira fluxos **de curta duração** ou com **cofre** quando possível.

---

## Ordem recomendada (do mais forte para o mais fraco)

| Método | Quando usar |
| ------ | ----------- |
| **Bitwarden CLI (`bw`)** | Já citado no `homelab-host-report.sh`; bom para buscar o segredo na hora em que o script roda, sem arquivo estático. |
| **Cofre do sistema operacional** (Windows Credential Manager, macOS Keychain) | Para jobs interativos ou agendados numa máquina. |
| **Variáveis de ambiente só da sessão** | Você define **`$env:VAR`** no **terminal integrado** **antes** de pedir ao agente que rode um script; a **mesma** sessão de shell executa o comando. **Não** conte só com "a IA limpa a variável": **feche o terminal** ou **encerre a sessão** ao terminar. |
| **Arquivo gitignored**, ex.: **`docs/private/homelab/.env.snmp.local`** | Um arquivo por máquina; copie do modelo **`env.snmp.local.example`** desta pasta; **nunca** commite. |

---

## Variáveis de ambiente (exemplo no estilo SNMP / UniFi)

Defina **só os nomes** nos documentos versionados; os **valores** vêm da sua cabeça ou do cofre.

Nomes sugeridos (ajuste como preferir):

- `LAB_LAB-ROUTER-01_SNMP_HOST` — IP de gerência (RFC1918; algumas políticas ainda o tratam como sensível).
- `LAB_LAB-ROUTER-01_SNMP_V3_USER` / `LAB_LAB-ROUTER-01_SNMP_AUTH_PASS` / `LAB_LAB-ROUTER-01_SNMP_PRIV_PASS` — SNMPv3 (preferível à community do v2c).

A **community do SNMPv2c** é, na prática, uma senha; no LAB-ROUTER-01-SE, prefira o **SNMPv3** (veja [HOMELAB_UNIFI_LAB-ROUTER-01_LAB_NETWORK.pt_BR.md](../../ops/HOMELAB_UNIFI_LAB-ROUTER-01_LAB_NETWORK.pt_BR.md)).

---

## O que o assistente faz

- Usa **`read_file`** em **`docs/private/...`** só para **layout** ou inventários **com dados ocultados**, **não** para espalhar segredos em Markdown **versionado**.
- Roda **scripts** que **leem** `$env:...` no **seu** terminal, quando você já exportou as variáveis naquela sessão.
- **Recusa** repetir valores secretos no chat ou em arquivos commitados.

---

## "Métricas" de monitoração (caminho realista)

1. **Agora:** um **`snmpwalk`** pontual / contadores de interface a partir de um host na LAN (o script em `scripts/` lê as variáveis de ambiente).
1. **Depois:** **SNMP exporter** do Prometheus + Grafana, ou a própria interface do UniFi; **não** são necessários para começar a validar o SNMP.

---

## Arquivos para copiar (só locais)

Crie em **`docs/private/homelab/`** (não vai para o GitHub):

- **`.env.snmp.local`** — linhas `KEY=value`; no Windows, ajuste chmod / ACLs como preferir.
- **`LAB_SNMP_NOTES.md`** — só o que **não é segredo**: quais OIDs você consulta, IDs de VLAN, nomes de regras de firewall.

### SNMPv3 + `scripts/snmp-LAB-ROUTER-01-lab-probe.ps1` — passos concretos

**Importante:** O assistente **não consegue** ler as variáveis de ambiente do seu PC. **Não** cole senhas SNMP no chat. Você informa os segredos **só** na sua máquina (variáveis da sessão ou arquivo gitignored) e depois roda o script localmente.

**Variáveis da sessão não criam o arquivo:** `$env:...` vale só naquela janela do PowerShell. Para o Agendador de Tarefas e para `snmp-LAB-ROUTER-01-lab-probe-to-log.ps1`, crie o `.env.snmp.local`.

#### SNMP no Windows (PowerShell + WSL) — caminho validado

O `snmpwalk` **não** é uma ferramenta nativa do Windows. O **`apt-get` roda dentro do Linux**, não no PowerShell. Faça assim:

1. **Instale o WSL** (uma vez): num PowerShell **elevado**, `wsl --install` (instala o Ubuntu por padrão em muitos ambientes). Reinicie se o Windows pedir. Veja [Microsoft: instalar o WSL](https://learn.microsoft.com/en-us/windows/wsl/install).
1. **Abra a sua distro Linux** (menu Iniciar → Ubuntu, ou rode `wsl` num terminal).
1. **Dentro da mesma distro que você passa em `-WslDistro`** (ex.: abra o **Debian** se usar `-WslDistro "Debian"`), instale o Net-SNMP **uma vez**:

   ```bash
   sudo apt update
   sudo apt install -y snmp
   command -v snmpwalk
   ```

   Deve aparecer um caminho como **`/usr/bin/snmpwalk`**. Se vier vazio, a instalação não valeu para aquela distro (erro comum: instalar só no Ubuntu enquanto o script usa o Debian).

   **Debian 13 (trixie) / LMDE 7:** **não** exija o **`snmp-mibs-downloader`**; ele pode mostrar "no installation candidate" se o **`non-free`** não estiver habilitado, e é **opcional** (nomes de arquivos MIB). A sonda deste repositório usa só **OIDs numéricos**; o pacote **`snmp`** basta.

1. **De volta ao PowerShell** (raiz do repositório, mesma máquina), defina as `LAB_LAB-ROUTER-01_SNMP_*` e rode:

   ```powershell
   .\scripts\snmp-LAB-ROUTER-01-lab-probe.ps1
   ```

   O script usa o **`wsl.exe`** e repassa as variáveis do PowerShell para o WSL via **`WSLENV`** (não é preciso ter `snmpwalk` no PATH do Windows).

Se `wsl -l -v` mostrar várias distros e a padrão for a errada, use **`wsl --set-default <Name>`** ou rode:
`.\scripts\snmp-LAB-ROUTER-01-lab-probe.ps1 -WslDistro "Ubuntu-22.04"` (use o valor exato da coluna **Name**).

**Alternativa:** dispense o Windows e rode o `snmpwalk` num **host Linux da LAN** (ex.: o laptop de lab), com o mesmo OID e as mesmas flags v3; veja [HOMELAB_UNIFI_LAB-ROUTER-01_LAB_NETWORK.pt_BR.md](../../ops/HOMELAB_UNIFI_LAB-ROUTER-01_LAB_NETWORK.pt_BR.md).

**Não recomendado aqui:** procurar um `snmpwalk.exe` não oficial para Windows; o WSL é o caminho suportado neste repositório.

**Nomes das variáveis** (precisam ser exatamente os que o script espera):

| Variável | Significado |
| -------- | ----------- |
| `LAB_LAB-ROUTER-01_SNMP_HOST` | IP do alvo (ex.: IP de gerência do gateway ou switch na LAN) |
| `LAB_LAB-ROUTER-01_SNMP_V3_USER` | Usuário SNMPv3 |
| `LAB_LAB-ROUTER-01_SNMP_AUTH_PASS` | Senha de **autenticação** SNMPv3 |
| `LAB_LAB-ROUTER-01_SNMP_PRIV_PASS` | Senha de **privacidade** SNMPv3 |

## A) Só na sessão (PowerShell, na mesma janela do script):

```powershell
$env:LAB_LAB-ROUTER-01_SNMP_HOST = "192.0.2.10"
$env:LAB_LAB-ROUTER-01_SNMP_V3_USER = "your_v3_user"
$env:LAB_LAB-ROUTER-01_SNMP_AUTH_PASS = "your_auth_secret"
$env:LAB_LAB-ROUTER-01_SNMP_PRIV_PASS = "your_priv_secret"
.\scripts\snmp-LAB-ROUTER-01-lab-probe.ps1
```

**B) Arquivo gitignored** `docs/private/homelab/.env.snmp.local` — **caminho e nome exatos** (com o ponto inicial). Modelo versionado para copiar: **`docs/private.example/homelab/env.snmp.local.example`** →
`Copy-Item docs\private.example\homelab\env.snmp.local.example docs\private\homelab\.env.snmp.local`, e depois edite com os valores reais.

Formato: um `KEY=value` por linha, sem espaços em volta do `=`; linhas iniciadas por `#` são ignoradas:

```text
LAB_LAB-ROUTER-01_SNMP_HOST=192.0.2.10
LAB_LAB-ROUTER-01_SNMP_V3_USER=your_v3_user
LAB_LAB-ROUTER-01_SNMP_AUTH_PASS=your_auth_secret
LAB_LAB-ROUTER-01_SNMP_PRIV_PASS=your_priv_secret
```

Carregue no **processo atual** e rode a sonda:

```powershell
$envPath = "docs\private\homelab\.env.snmp.local"
Get-Content $envPath | Where-Object { $_ -and $_ -notmatch '^\s*#' } | ForEach-Object {
  $pair = $_ -split '=', 2
  if ($pair.Count -eq 2) {
    Set-Item -Path "Env:$($pair[0].Trim())" -Value $pair[1].Trim().Trim('"')
  }
}
.\scripts\snmp-LAB-ROUTER-01-lab-probe.ps1
```

**Pré-requisitos:** No **Windows**, instale o **`snmp`** dentro do **WSL** (veja **"SNMP no Windows (PowerShell + WSL)"** acima); o script chama o `wsl.exe` sozinho. No **Linux**, basta o `snmpwalk` no `PATH`. O script usa **SHA** + **AES**; se o seu equipamento usar outros algoritmos, ajuste o script ou chame o `snmpwalk` manualmente com as flags certas.

**Vários equipamentos:** use um arquivo env por alvo (com as mesmas quatro chaves) e **`-EnvFile`** em `snmp-LAB-ROUTER-01-lab-probe.ps1` / `snmp-LAB-ROUTER-01-lab-probe-to-log.ps1`. Veja **[SNMP_LAB_TARGETS.pt_BR.md](SNMP_LAB_TARGETS.pt_BR.md)** e **`env.snmp.switch.local.example`**.

**Compartilhar resultados com o assistente:** cole só a saída **com dados ocultados** (OIDs de interface / contadores). Nunca cole valores das variáveis nem senhas.

---

**Vários equipamentos SNMP (switch etc.):** [SNMP_LAB_TARGETS.pt_BR.md](SNMP_LAB_TARGETS.pt_BR.md) — arquivos `.env` por alvo, `-EnvFile`, `snmp-lab-ifwalk.sh` no Linux, `snmpwalk` v2c opcional.

**Relacionado:** [PRIVATE_OPERATOR_NOTES.pt_BR.md](../../PRIVATE_OPERATOR_NOTES.pt_BR.md) · [HOMELAB_UNIFI_LAB-ROUTER-01_LAB_NETWORK.pt_BR.md](../../ops/HOMELAB_UNIFI_LAB-ROUTER-01_LAB_NETWORK.pt_BR.md) · AGENT_LAB_ACCESS.md (se existir).
