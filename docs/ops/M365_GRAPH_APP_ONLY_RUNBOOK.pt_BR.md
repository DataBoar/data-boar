# Leitor Microsoft Graph, modo app-only: runbook do operador (Português – Brasil)

**English:** [M365_GRAPH_APP_ONLY_RUNBOOK.md](M365_GRAPH_APP_ONLY_RUNBOOK.md)

**Issue:** [#2262](https://github.com/DataBoar/data-boar/issues/2262) (app-only / client credentials). Épico [#2206](https://github.com/DataBoar/data-boar/issues/2206).

**Status:** **Implementado no produto, não validado em nenhum tenant de trabalho.** Os testes automatizados usam apenas um Graph simulado. Os itens de prova P-1 a P-11 em [T8.4 design](../desenho/T8.4.md) seguem **não validados**. Não afirme que uma varredura em tenant de produção funciona até o cliente concluir a própria prova.

**Governança:** papéis do cliente, base legal, escopo, expectativas de audit log e modelos opcionais de aviso aos colaboradores: [M365_GRAPH_GOVERNANCE.pt_BR.md](M365_GRAPH_GOVERNANCE.pt_BR.md) (seção sobre app-only).

---

## 1. O que o leitor faz (app-only)

- Tipo `sharepoint_online`, somente leitura, camada **Enterprise**.
- **Sem login humano.** O app Entra do cliente usa **certificado** (sem segredo de cliente). O leitor obtém token de acesso com o fluxo client credentials e uma asserção JWT assinada (PS256).
- `drive: users` — o leitor percorre o OneDrive de cada usuário em uma **lista fixa** ou nos **membros diretos** de um grupo (grupos aninhados não são expandidos).
- `Files.Read.All` dá ao token leitura técnica de todo OneDrive do tenant. O **leitor** restringe o trabalho a `users.root_folder`, `users.exclude_folders`, `include_names`, `max_depth` e `users.max_users`.
- Tokens ficam **só na memória** durante a execução. **Não há** refresh token e **não há** `auth.token_cache_path`.
- Agendamentos, API e dashboard podem iniciar a varredura **sem** terminal (diferente do modo delegado).
- Achados usam caminhos como `onedrive:users/<guid-do-objeto-usuario>/...` (sem UPN, e-mail ou nome de exibição em achados, falhas ou logs).

## 2. Registrar o aplicativo (administrador do cliente)

No centro de administração do Microsoft Entra (Registros de aplicativo). Nunca copie IDs de tenant, client ID, certificados ou chaves para o repositório ou ticket público.

1. **Tipos de conta com suporte:** somente contas da organização do cliente (locatário único).
2. **Autenticação:** envie o certificado **público**. **Não** crie segredo de cliente (somente certificado nesta entrega).
3. **Permissões de API (aplicativo, não delegadas):**
   - `Files.Read.All` — ler arquivos nos OneDrives que o app alcança (o leitor ainda limita o escopo no YAML).
   - `GroupMember.ReadBasic.All` — **somente se** `users.source: group`.
   - `User.Read.All` — **somente se** `users.include_disabled: false` (para ler `accountEnabled` sem varrer contas desabilitadas).
4. **Consentimento do administrador** para as permissões de aplicativo.
5. Anote `<APP_CLIENT_ID>` e `<TENANT_ID>` (GUID do tenant) só em notas privadas do operador.

`Sites.Selected` pode oferecer limites mais rígidos do lado Microsoft depois; **não** está validado para OneDrive nesta entrega. Veja [M365_GRAPH_GOVERNANCE.pt_BR.md](M365_GRAPH_GOVERNANCE.pt_BR.md).

## 3. Gerar e guardar o certificado (operador)

Gere o par de chaves **fora do repositório**. Exemplo (RSA 3072 bits):

```bash
openssl genrsa -out app-key.pem 3072
openssl req -new -x509 -key app-key.pem -out app-cert.pem -days 825 \
  -subj "/CN=DataBoar M365 reader"
chmod 600 app-key.pem
chmod 644 app-cert.pem
```

- Guarde `app-key.pem` com modo **0600**, dono do usuário OS da varredura, em diretório fora de qualquer árvore Git (por exemplo `/etc/databoar/m365/`, modo **0700**).
- Envie **somente** `app-cert.pem` ao Entra. Nunca coloque a chave privada em YAML, logs, achados ou relatórios.
- Calcule o SHA-256 do certificado DER e defina `auth.credential.certificate_sha256` com o digest hex de 64 caracteres (veja [USAGE.pt_BR.md](../USAGE.pt_BR.md)).

Se a chave privada for cifrada, defina `auth.credential.private_key_passphrase_from_env` com o nome de uma variável de ambiente; a senha é lida em tempo de execução e não fica na config.

## 4. Configuração (fora do repositório)

Crie um YAML fora do repositório. **Toda chave é obrigatória**; chave ausente falha com `config_error` citando a chave. Referência completa: [USAGE.pt_BR.md](../USAGE.pt_BR.md).

```yaml
targets:
  - name: m365-onedrive-rh
    type: sharepoint_online
    auth:
      mode: app_only
      tenant: <TENANT_ID>
      client_id: <APP_CLIENT_ID>
      login_host: login.microsoftonline.com
      scopes: https://graph.microsoft.com/.default
      credential:
        type: certificate
        certificate_path: /etc/databoar/m365/app-cert.pem
        private_key_path: /etc/databoar/m365/app-key.pem
        private_key_passphrase_from_env: null
        certificate_sha256: <64_HEX_SHA256_OF_CERT_DER>
        assertion_lifetime_seconds: 300
    graph:
      base_url: https://graph.microsoft.com/v1.0
    download_host_suffixes: [".sharepoint.com"]
    drive: users
    users:
      source: group
      group_id: <GROUP_OBJECT_GUID>
      include_disabled: false
      max_users: 500
      root_folder: /
      exclude_folders: []
    include_names: []
    max_depth: 32
    max_file_bytes: 104857600
    page_size: 200
    max_pages_per_folder: 10000
    http_timeout_seconds: 30
    throttle_max_wait_seconds: 120
```

Para `users.source: list`, troque `group_id` por `user_ids: [<GUID>, ...]` (somente IDs de objeto, não UPN nem e-mail).

**Aprovação de host:** com `DATA_BOAR_CREDENTIAL_STRICT=1`, `login.microsoftonline.com` e `graph.microsoft.com` devem constar em `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (mesmas regras do modo delegado).

## 5. Executar e agendar

```bash
uv run python main.py --config /caminho/para/m365-app-only.yaml
```

O mesmo comando vale em cron, systemd ou entrypoint de contêiner. Não há etapa de device code.

## 6. Rotação e revogação do certificado

**Rotação:** gere novo par, envie o certificado público novo ao Entra, atualize caminhos e `certificate_sha256` no YAML, rode um teste e remova o certificado antigo do Entra.

**Revogação:** remova o consentimento do administrador, exclua o registro do app ou remova o certificado no Entra. Apague o `app-key.pem` local ao descomissionar.

## 7. Audit log (ainda não comprovado)

Espera-se que o Microsoft 365 registre acesso app-only a arquivos no audit log do tenant. O Data Boar **não** confirmou isso em tenant de cliente (prova P-3 em [T8.4 design](../desenho/T8.4.md)). O leitor envia um `User-Agent` identificável e não acrescenta cabeçalhos para disfarçar o tráfego. Depois da confirmação de P-3, o texto opcional de aviso em [M365_GRAPH_GOVERNANCE.pt_BR.md](M365_GRAPH_GOVERNANCE.pt_BR.md) pode citar o audit log.

## 8. Solução de problemas

| Sintoma | Causa provável |
| --- | --- |
| `config_error` citando uma chave | Chave YAML ausente ou inválida; veja [USAGE.pt_BR.md](../USAGE.pt_BR.md). |
| `config_error` no caminho da chave privada | Arquivo não 0600, dono errado, dentro de repositório Git ou senha de ambiente incorreta. |
| `auth_failed` no token | Tenant, client ID, certificado ou relógio incorretos. |
| `permission_denied` para um usuário | Permissão ausente ou OneDrive inexistente (contado como `no_drive`). |
| Grupo maior que `max_users` | Aumente `max_users` ou reduza o grupo no Entra antes de varrer. |