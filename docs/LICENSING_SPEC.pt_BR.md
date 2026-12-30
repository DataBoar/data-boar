# Especificação de licenciamento (runtime)

**English:** [LICENSING_SPEC.md](LICENSING_SPEC.md)

Especificação técnica do enforcement comercial **opcional**. O padrão é o modo **open** (nenhum token exigido).

## Modos

| Modo       | Config / env                                                                      | Comportamento                                                                                                        |
| ----       | ------------                                                                      | ----------                                                                                                           |
| `open`     | `licensing.mode: open` ou ausente; `DATA_BOAR_LICENSE_MODE=enforced` pode escalar | Funcionalidade completa; token de licença opcional; status mostra **OPEN**                                           |
| `enforced` | `licensing.mode: enforced`                                                        | Token assinado válido é exigido para ingest/digest; estados inválido/expirado/revogado/adulterado bloqueiam os scans |

### Sem bypass por ambiente (#719)

O estado de enforcement é determinado **somente** por `licensing.mode: enforced` mais uma licença assinada válida. Variáveis de ambiente nunca podem desabilitá-lo:

- `DATA_BOAR_LICENSE_MODE=open` é **ignorado** quando o YAML define `mode: enforced`

  (a tentativa é registrada como evento de auditoria CRITICAL). A variável de ambiente só pode
  **escalar** `open` → `enforced`.

- `DATA_BOAR_ENV=development`, `DEBUG=1` e o antigo

  `DATA_BOAR_TIER_OVERRIDE` têm efeito **zero** sobre o licenciamento. O override de tier de dev/CI
  foi removido — use uma licença de QA assinada e emitida localmente
  (`scripts/issue_dev_license_jwt.py`).

- Sem uma licença válida no modo enforced, o runtime **falha fechado** (fail-closed):

  os scans são negados (Safe-Hold / HTTP 403) e o tier de recursos é limitado a
  Community — nunca "open".

Toda decisão de enforcement (allow / deny / clamp / expire) é registrada no
logger `data_boar.licensing.audit` com o prefixo `LICENSE_AUDIT`.

Variáveis de ambiente sobrescrevem o YAML quando definidas:

- `DATA_BOAR_LICENSE_MODE` — `enforced` (somente escalada; `open` não rebaixa o `enforced` do YAML)
- `DATA_BOAR_LICENSE_PATH` — caminho do arquivo JWT assinado (`.lic` ou `license.jwt`)

### Precedência do caminho do arquivo de licença (#1940)

O `LicenseGuard` chama `core.licensing.paths.resolve_license_path`. Ordem:

1. **`DATA_BOAR_LICENSE_PATH`** — vence quando definida para um caminho não vazio após strip. Env só com espaços conta como ausente.
2. **`licensing.license_path`** no YAML — mesma regra de strip; usada quando (1) está ausente ou em branco.
3. **Caminho canônico da org** — só quando (1) e (2) estão ambos ausentes/em branco **e** o arquivo existe:
   - Linux: `$XDG_CONFIG_HOME/databoar/license.jwt` ou `~/.config/databoar/license.jwt`
   - macOS: `~/Library/Application Support/databoar/license.jwt`
   - Windows: `%AppData%\databoar\license.jwt`

O nome do diretório é **`databoar`** (org), não o slug do repositório `data-boar`. O `license-studio sign -deploy auto` grava aqui. Um caminho explícito de env ou config nunca é substituído em silêncio: arquivo explícito ausente permanece fail-closed (`missing_license_file`, #719). O fallback canônico só escolhe **de onde ler**; a validação de assinatura e claims não muda. QA do operador: [QA_LOCAL_LICENSE.pt_BR.md](ops/QA_LOCAL_LICENSE.pt_BR.md) ([EN](ops/QA_LOCAL_LICENSE.md)).

`DATA_BOAR_LICENSE_PUBLIC_KEY_PEM`, `DATA_BOAR_LICENSE_PUBLIC_KEY_PATH`, `DATA_BOAR_LICENSE_MLDSA_PUBLIC_KEY_PEM`, `DATA_BOAR_LICENSE_MLDSA_PUBLIC_KEY_PATH`, `licensing.public_key_path` e `licensing.mldsa_public_key_path` **não** são chaves de verificação. Se qualquer uma estiver definida, o modo enforced falha fechado com `untrusted_key_override` (#1992). Não existe flag de ambiente só de teste que transforme isso em override. A chave ML-DSA de `dbmldsa_sig` é a âncora empacotada ou a metade ML-DSA de uma rotação aceita.

### Resolução da chave pública (#1331, #1992)

O modo enforced verifica o `.lic` contra a chave **pública** Ed25519 que vai **dentro do wheel** em `core/licensing/license-pub-v1.pem` (carregada via `importlib.resources`). Uma instalação limpa com um `.lic` válido e vinculado à máquina **não** precisa de caminho de pubkey.

A âncora ML-DSA-65 de **rotação / híbrido** vai em `core/licensing/license-mldsa-pub-v1.pem` (mesmo empacotamento que a Ed25519). SHA-256 canônico do arquivo em disco (bytes LF): `37faef8ff167cf01a0fc6a2bc8b7cfcac6bfe5651360051b1eb00a0a60fa85b8`. O claim `dbmldsa_sig` é **obrigatório** em todo token enforced (#2042). Token sem esse claim é inválido. Reemita licenças só-Ed25519 da 1.7.4 antes de atualizar um deployment com `licensing.mode: enforced`.

A rotação de chave é uma atestação JSON em `licensing.rotation_attestation_path`. Ela só é aceita quando **as duas** âncoras embarcadas (Ed25519 e ML-DSA-65) assinam a mesma mensagem e `epoch` é `>= MIN_ACCEPTED_KEY_EPOCH` em `core/licensing/trust_anchor.py`. Os bytes assinados são `data-boar/license-key-rotation/v1\\0` mais a época como inteiro de 8 bytes big-endian mais o JSON canônico das chaves públicas novas. A época fica dentro dessa mensagem; mudá-la depois de assinar invalida a assinatura. Uma âncora só, um PEM cru ou uma época antiga falham fechado (`rotation_rejected:…`). `missing_public_key` só ocorre quando o recurso Ed25519 empacotado está ausente e não há rotação aceita.

Outras variáveis de ambiente:

- `DATA_BOAR_LICENSE_REVOCATION_PATH` — arquivo JSON listando IDs de licença revogados
- `DATA_BOAR_RELEASE_MANIFEST_PATH` — manifesto JSON opcional para integridade (ver [RELEASE_INTEGRITY.md](RELEASE_INTEGRITY.md) ([pt-BR](RELEASE_INTEGRITY.pt_BR.md)))
- `DATA_BOAR_EXPECTED_BUILD_DIGEST` — SHA-256 hex opcional; se definido, é comparado ao digest de build embutido

## YAML (`config.yaml`)

```yaml
licensing:
  mode: open                    # open | enforced
  public_key_path: ""           # rejeitado se definido (#1992); não é chave de verificação
  mldsa_public_key_path: ""     # rejeitado se definido (#1992); não é chave de verificação
  rotation_attestation_path: "" # rotação cross-signed Ed25519+ML-DSA, ou vazio
  license_path: ""              # JWT assinado; vazio + env ausente → databoar/license.jwt canônico se o arquivo existir (#1940)
  revocation_list_path: ""      # lista JSON de revogação opcional
  manifest_path: ""             # manifesto de release opcional
  machine_bind_strict: false    # se true, o mfp do token precisa bater com o fingerprint do host
```

## Payload do JWT de licença (claims)

Assinado com **Ed25519** (JWS `EdDSA`). Claims padrão:

| Claim | Significado           |
| ----- | -------               |
| `sub` | ID da licença (único) |
| `iat` | Issued-at (unix)      |
| `exp` | Expiração (unix)      |

Claims customizados (com namespace para evitar colisões):

| Claim                  | Tipo     | Significado                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |                                                                                                                                                                                                                                                                                                                           |
| -----                  | ----     | -------                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |                                                                                                                                                                                                                                                                                                                           |
| `dbcid`                | string   | ID do cliente                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |                                                                                                                                                                                                                                                                                                                           |
| `dbcname`              | string   | Nome de exibição do cliente                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |                                                                                                                                                                                                                                                                                                                           |
| `dbenv`                | string   | Ambiente alvo: `production`, `qa`, `uat`, `homologation`, `debug`, `trial`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |                                                                                                                                                                                                                                                                                                                           |
| `dbmfp`                | string \ | array                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | Fingerprint(s) de máquina esperado(s). String hex única = um host; **array de strings hex = pacote de deployment** (#718 + #846): o runtime aceita quando o seu próprio fingerprint ∈ pacote. Cada entrada precisa ter exatamente 64 caracteres hex (sem diferenciar maiúsculas; o runtime só remove espaço em branco ASCII). **Ausente = qualquer host.** Um claim **presente** que seja `null`, vazio, só espaço ou caracteres de controle, não-hex, de tamanho errado, pacote vazio ou de tipo errado **falha fechado** (`INVALID`, `malformed_dbmfp_claim`) — nunca degrada para "unbound" (#1939). |
| `dbtrial`              | bool     | Trial / POC: limita as linhas do relatório e aplica marca-d'água                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |                                                                                                                                                                                                                                                                                                                           |
| `dbmaxrows`            | int      | Máximo de linhas de dados no relatório quando trial (ex.: 15)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |                                                                                                                                                                                                                                                                                                                           |
| `dbissuer`             | string   | ID do operador emissor (ex.: fingerprint de chave SSH ou e-mail)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |                                                                                                                                                                                                                                                                                                                           |
| `dbkid`                | string   | ID da chave de assinatura para rotação                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |                                                                                                                                                                                                                                                                                                                           |
| `dbgrace`              | int      | Fim do período de graça (unix); após `exp`, permanece **GRACE** até este horário                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |                                                                                                                                                                                                                                                                                                                           |
| `dbmax_workers`        | int      | Máximo de workers de scan em paralelo (#551) — na prática, o número de **alvos varridos simultaneamente**. **Somente modo enforced:** o engine limita `scan.max_workers` a `min(scan.max_workers, dbmax_workers)`. Ausente/zero numa licença usável → aplicam-se os padrões do tier (Community **2** / Std **2** / Pro **4** / Pro+ **8** / Enterprise **ilimitado** / Partner **por contrato**; #2047). Pro+ é um tier (`Tier.PRO_PLUS`); um claim `dbmax_workers` positivo ainda vence o padrão do tier. O modo open nunca limita. O clamp é fail-soft e auditado (`workers_clamped`, WARNING). |                                                                                                                                                                                                                                                                                                                           |
| `dbmax_deployments`    | int      | Máximo de **sites de produção licenciados** distintos (fingerprints) para este token (#846). **Enforced na emissão:** o emissor gera o pacote `dbmfp` com no máximo essa quantidade de entradas; o runtime lê o claim em `LicenseContext.max_deployments` (superfície de auditoria/relatório) e valida apenas o **próprio** fingerprint ∈ pacote. **0** pode significar **ilimitado** quando o contrato permite (Enterprise). Padrão Pro = **2** (ratificado pelo operador em 2026-06-11: on-prem + 1 cloud/branch) — ver `DEFAULT_PRO_DEPLOYMENTS` em `core/licensing/guard.py`. |                                                                                                                                                                                                                                                                                                                           |
| `dbdeployment_pack_id` | string   | ID de um **add-on comercial** (ex.: "+5 sites") para trilha de auditoria/refill (#846); exposto em `LicenseContext.deployment_pack_id`. Emissor: `scripts/issue_dev_license_jwt.py --dbmfp-pack <hex,hex,...> [--pack-id ...]`.                                                                                                                                                                                                                                                                                                                                                   |                                                                                                                                                                                                                                                                                                                           |
| `dbmldsa_sig` | string | Claim híbrido ML-DSA-65 obrigatório no modo enforced (#2042). **Não** é algoritmo JOSE. Ver [Overlay híbrido Ed25519 + ML-DSA-65](#overlay-híbrido-ed25519--ml-dsa-65-48). |

### Overlay híbrido Ed25519 + ML-DSA-65 (#48)

O `alg` JOSE permanece **EdDSA** (Ed25519). O License Studio pode anexar o claim `dbmldsa_sig` (`CLAIM_MLDSA_SIG` em `core/licensing/verify.py`): base64url de uma assinatura **ML-DSA-65** sobre `header_b64` + `.` + base64url do JSON do payload **sem** esse claim.

| Superfície | O que executa |
| ---------- | ------------- |
| `decode_license_jwt` | Verifica só EdDSA. `dbmldsa_sig` extra é ignorado (retrocompat). |
| `decode_license_jwt_hybrid` | EdDSA primeiro; ML-DSA quando o claim está presente. |
| `LicenseGuard` | Sempre chama **`decode_license_jwt_hybrid`**. A chave ML-DSA é a âncora empacotada ou uma rotação aceita, nunca um override por ambiente/YAML (`untrusted_key_override`). Claim ausente é `hybrid_claim_required`. Âncora ausente é `missing_mldsa_anchor`. Token verificado define `license_detail=hybrid_mldsa65_verified`. |

**Restrições (confira no código; não invente um gate de runtime):**

- Claim presente + `mldsa_pub is None` → `ValueError` (`hybrid claim present: ML-DSA public key required`).
- "Presente" significa que a **chave** `dbmldsa_sig` existe no payload. Um claim presente com valor `null`, string vazia ou não-string falha fechado (`ValueError`; o `LicenseGuard` retorna `INVALID`). Chave ausente também é inválida (`hybrid_claim_required`, #2042). #1996 continua cobrindo o valor presente porém inválido.
- Assinatura ML-DSA inválida → `cryptography.exceptions.InvalidSignature`.
- O JSON do payload precisa bater com `pkg/verify/hybrid.go` do license-studio: `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False)` mais os escapes HTML-safe do Go (`<` `>` `&` U+2028 U+2029).
- O PEM público é `-----BEGIN ML-DSA-65 PUBLIC KEY-----` com bytes **brutos** (`MLDSA65PublicKey.from_public_bytes`), **não** PKIX/`SubjectPublicKeyInfo`.
- Testes: `tests/test_licensing_hybrid_mldsa_verify.py` (pula se o OpenSSL não tiver ML-DSA: `backend.mldsa_supported()`).
- **Barra de forja:** omitir `dbmldsa_sig` não cai no caminho só-Ed25519. As duas assinaturas são obrigatórias (#2042).

**Verificação multi-site (fronteira honesta, #718 + #846):** Implementada via opção (1) — **array** de fingerprints permitidos no claim `dbmfp` (pacote de deployment). O runtime valida apenas que o **seu próprio** `compute_machine_fingerprint()` (hostname + `DATA_BOAR_MACHINE_SEED` opcional) está no pacote — a contagem **global** de deployments é enforced na **emissão** (o emissor assina um pacote com no máximo `dbmax_deployments` fingerprints); o runtime não consegue contar outros sites. Alternativas mantidas como referência: (2) registro **online** (custo de privacidade + operação); (3) **múltiplos JWTs** com o mesmo `dbcid`, um fingerprint cada. Ver [LICENSING_OPEN_CORE_AND_COMMERCIAL.md](LICENSING_OPEN_CORE_AND_COMMERCIAL.md) ([pt-BR](LICENSING_OPEN_CORE_AND_COMMERCIAL.pt_BR.md)) §Deployments, cópias e sites.

## Estados do ciclo de vida

| Estado             | Significado                                                                     |
| -----              | -------                                                                         |
| `OPEN`             | Enforcement desligado; build de comunidade / dev                                |
| `VALID`            | Assinatura do token OK, não expirado (ou em graça), não revogado, máquina OK    |
| `GRACE`            | Após `exp` mas antes de `dbgrace`                                               |
| `EXPIRED`          | Após a graça                                                                    |
| `REVOKED`          | ID da licença na lista de revogação                                             |
| `UNLICENSED`       | Enforced mas sem token ou token ilegível                                        |
| `INVALID`          | Assinatura ruim ou JWT malformado                                               |
| `MACHINE_MISMATCH` | `dbmfp` definido e não bate com o host                                          |
| `TAMPERED`         | Verificação de integridade de release / manifesto falhou                        |
| `CRACKED`          | Reservado para futuros sinais anti-tamper (ex.: falhas de checagem de bytecode) |

## Quando a licença é avaliada

Na inicialização, no início de cada scan e no início de cada relatório ou exportação restrita por tier. Um processo de longa duração (dashboard, API) não precisa ser reiniciado para perceber um vencimento, uma renovação ou uma revogação. `/health` e `/about` mostram a avaliação mais recente.

Uma licença que **vence durante um scan** não o interrompe: o scan termina e o relatório dele sai completo, com o tier com que o scan começou e o estado `EXPIRED`. O scan seguinte é recusado. Relatórios de sessões mais antigas seguem a licença atual. `REVOKED`, `TAMPERED` e os outros estados recusados limitam o tier na avaliação seguinte, mesmo com um scan em andamento.

## Fingerprint de máquina

Computado como hex **SHA-256** sobre uma string estável construída a partir de:

- Hostname (curto)
- Opcional: `DATA_BOAR_MACHINE_SEED` (definido no deployment para estabilidade em Docker/VM)

Docker: defina `DATA_BOAR_MACHINE_SEED` com um segredo específico do deployment para que containers da mesma imagem compartilhem um fingerprint licenciado.

## Formato do arquivo de revogação

JSON:

```json
{
  "revoked_license_ids": ["license-uuid-1", "license-uuid-2", "jti-token-id", "k1"],
  "generated_at_unix": 1714000000
}
```

Arquivo companheiro **`revocation.json.sig`**: Base64 padrão (com quebra de linha no fim) da assinatura **Ed25519** bruta de 64 bytes sobre os **bytes exatos em disco** de `revocation.json` (não uma re-serialização). Mesma chave de emissão do JWT da licença. Leitor de referência: `revoke.Verify` do License Studio (`DataBoar/license-studio`).

Quando `DATA_BOAR_LICENSE_REVOCATION_PATH` / `licensing.revocation_list_path` **está definido** no modo **enforced**, lista ausente, `.sig` ausente/malformado ou assinatura que não verifica é **falha fechada** (`TAMPERED`, detalhe `revocation_unverified:…`) — nunca um conjunto vazio em silêncio (#1753). Sem caminho configurado, o kill-switch é ignorado (opt-in).

**Kill-switch matching (#717):** cada entrada pode nomear um **ID de licença** (claim `sub`), um **ID de token** (claim `jti`) ou um **ID de chave de assinatura** (claim `dbkid`). Qualquer match falha **fechado**: estado `REVOKED`, marca-d'água `REVOKED`, tier efetivo limitado a **Community**, mais um evento de auditoria `license_revoked` dedicado (WARNING) com o campo correspondente (`license_revoked:sub|jti|dbkid`). Revogar um `dbkid` desabilita **todos** os tokens assinados com aquela chave — a alavanca de emergência para uma chave de assinatura comprometida.

**Distribuição:** a lista é lida de `DATA_BOAR_LICENSE_REVOCATION_PATH` (env) ou `licensing.revocation_list_path` (YAML) no momento da avaliação. A licença, a lista e o relógio são lidos de novo no início de cada scan e de cada relatório, então uma lista atualizada vale sem reiniciar. Um arquivo local é o padrão amigável a ambientes air-gapped.

## Comportamento de trial / POC

Quando `dbtrial` é true:

- O scan pode rodar (se válido em tudo mais), mas a **geração do relatório** limita os achados a `dbmaxrows` e anexa linhas sintéticas de "teaser" (com marca-d'água).
- Logs e a aba de info do relatório indicam **TRIAL**.

## Regra de bloqueio

Quando o modo é **enforced** e o estado não é `VALID` nem `GRACE` (e não é `OPEN`):

- **CLI**: `start_audit` lança `LicenseBlockedError`; mensagem impressa em stderr.
- **API**: `POST /scan`, `POST /start`, `POST /scan_database` retornam **403** com `detail.license_state`.

Health e About continuam respondendo para que os operadores vejam **por que** o sistema está restrito.

## Extensões futuras (lembrete de planejamento — tiers de parceiro / SKUs de consultoria)

Quando você **mudar ou endurecer** o licenciamento por IP e lucratividade, poderá introduzir **programas comerciais separados** (ex.: **cliente final direto** vs **parceiro / pro / enterprise** — nomes e contratos exatos a definir com a área jurídica). Um objetivo: permitir que **parceiros** usem um direito de uso de **nível parceiro** para atender aos engajamentos dos **clientes deles** sem colapsar no mesmo SKU de um usuário final single-tenant.

**Não implementado hoje.** Direções possíveis (a validar jurídica e produtualmente):

| Ideia                       | Observações                                                                                                                                                       |             |                                                                                                      |
| ----                        | -----                                                                                                                                                             |             |                                                                                                      |
| **Claims JWT customizados** | ex.: `dbprogram` ou `dbtier` (`direct` \                                                                                                                          | `partner` \ | `enterprise`, …) e `dbmax_customers` / `dbconsulting_allowed` opcionais — nomes ilustrativos apenas. |
| **Enforcement**             | `LicenseGuard` e os metadados do relatório leriam os claims e bloqueariam ou marcariam com marca-d'água o uso **não autorizado** de consultoria ou multi-cliente. |             |                                                                                                      |
| **Emissão**                 | O emissor privado ([`DataBoar/license-studio`](https://github.com/DataBoar/license-studio) — só operador) emite **templates** de token diferentes por SKU; o log de auditoria registra o programa/tier.              |             |                                                                                                      |

Mantenha esta seção em sincronia com [LICENSING_OPEN_CORE_AND_COMMERCIAL.md](LICENSING_OPEN_CORE_AND_COMMERCIAL.md) ([pt-BR](LICENSING_OPEN_CORE_AND_COMMERCIAL.pt_BR.md)) ("Tiers futuros de produto" e **IP de marca, narrativa e experiência** — mascote, data soup, dashBOARd, apresentação de relatório/UI, recursos complementares). **Não adicione claims a tokens de produção até que contratos e preços estejam definidos.**

### Extensão futura: pacotes de recursos dirigidos por direito de uso e kill switch

Ainda não implementado. Alvo de planejamento: quando os contratos de tier estiverem congelados, os claims de licença poderão dirigir
quais capacidades opcionais ficam disponíveis em runtime e quais extras de instalador são permitidos.

| Ideia de claim / controle                             | Propósito                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ---                                                   | ---                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `dbtier` (`standard`, `pro`, `partner`, `enterprise`) | Fonte única de verdade para o tier de direito de uso em runtime, info do relatório e trilha de auditoria. **Implementação (2026-04):** quando `licensing.mode` é **enforced** e o token é **VALID** ou **GRACE**, o caminho de verificação copia este claim para `LicenseContext.dbtier` e `GET /status` → `license.dbtier` (`GET /health` é só liveness, #2077); o código do dashboard o mapeia para o tier interno em gates de recurso **opcionais** (ex.: POC de maturidade) ao lado de `licensing.effective_tier` (só de lab) no YAML. **Gate do POC de maturidade:** `docs/plans/completed/PLAN_MATURITY_SELF_ASSESSMENT_GRC_QUESTIONNAIRE.md` § *Next slice*; regressão: `tests/test_api_assessment_poc.py` (`test_assessment_enforced_jwt_dbtier_*`). |
| `dbmax_workers` (int)                                 | **Implementado (#551/#853)** — limite de **workers de scan em paralelo** (≈ alvos concorrentes). Padrões por faixa: Community **2** · Std **2** · Pro **4** · Pro+ **8** (`Tier.PRO_PLUS`; um claim `dbmax_workers` ainda vence o padrão do tier) · Enterprise **ilimitado** · Partner **por contrato** — escada canônica em [SUBSCRIPTION_TIERS.pt_BR.md](SUBSCRIPTION_TIERS.pt_BR.md) (não é lista de preços).                                                                                                                                                                                                                                                                                                                                                     |
| `dbmax_targets` (int)                                 | Limite opcional de **alvos configurados** por sessão ou envelope de deployment; **0** pode significar ilimitado quando o contrato permite.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `dbfeatures` (lista de strings)                       | Flags de recurso explícitas, independentes dos padrões do tier (ex.: `compressed_scan`, `content_type_cloaking`, futuro `ai_heuristics_plus`).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `dbkill` / overlays de revogação                      | Desabilitação de emergência de capacidades vulneráveis/abusadas sem precisar publicar uma atualização completa do app.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `dbextras_profile` (`core`, `plus`, `full`)           | Mapeia o direito de uso para os pacotes de dependência permitidos (`.[nosql]`, `.[datalake]`, etc.) em ambientes controlados.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |

## Esboço de política operacional (a refinar no plano + jurídico):

1. **Enterprise**: permite todos os perfis de extras homologados (`full`) e todos os controles opcionais de runtime; **workers/targets**: **ilimitado** no direito de uso (sujeito ao host), salvo se o contrato restringir.
1. **Pro / Partner**: permite um subconjunto curado (por exemplo cloaking/checagens de content-type e heurísticas premium selecionadas), nega pacotes de alto custo por padrão; **workers/targets**: **acima dos limites open-core**, não necessariamente ilimitado; alguns **ingredientes premium** podem ser **exclusivos de Enterprise**.
1. **Open core / community** (sem token pago): quando o enforcement está ativo para um **build** que embute padrões de faixa, alinhe com a política de **1–2 workers** e **alvos limitados** — ver [SUBSCRIPTION_TIERS.pt_BR.md](SUBSCRIPTION_TIERS.pt_BR.md).
1. **Standard** (se usado como rótulo): apenas o runtime core, com uma allowlist curta de opções de baixo risco (exemplo: scan de arquivo compactado).
1. **Postura de enforcement**: falha fechado para opções premium não permitidas no modo `enforced`, mas mantém orientação explícita ao operador em logs/docs.

**Nota sobre `uv`/extras:** a instalação automática de dependências precisa ser **opt-in** e auditável (prefira comando explícito do operador ou perfil de instalador), nunca mutação silenciosa de pacotes durante o runtime do scan. Registre as decisões de direito de uso nas superfícies de auditoria quando implementadas.
