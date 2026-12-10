# Microsoft 365 via Graph: guia de permissões e consentimento (DPO/IT do cliente)

**English:** [M365_GRAPH_PERMISSIONS_AND_CONSENT.md](M365_GRAPH_PERMISSIONS_AND_CONSENT.md)

**Situação (leia primeiro).** O leitor `sharepoint_online` roda no modo **delegado** (uma pessoa entra com o código de dispositivo). Está em **piloto**. A prova com conta real cobre apenas uma conta de teste de **OneDrive pessoal**; a evidência do operador em **2026-11-18** está em [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2260)). O leitor **não** foi testado contra o SharePoint Online nem contra um tenant de trabalho ou escola. O modo **app-only** ([#2262](https://github.com/DataBoar/data-boar/issues/2262), desenho T8.4) está **implementado no produto, não validado e não executado em nenhum tenant de trabalho**. Testes de CI e de aceitação usam apenas um Graph simulado; os itens de prova P-1 a P-11 do desenho seguem **não validados**. Nada aqui afirma varredura bem-sucedida em tenant de produção do cliente.

**O que este documento é.** Evidência técnica sobre permissões do Graph, quem concede consentimento e os modelos de menor privilégio que a ferramenta suporta. **Não é aconselhamento jurídico.** O cliente decide a finalidade, a base legal, o escopo, a retenção e a comunicação aos colaboradores. Seu CISO, DPO e jurídico tomam essas decisões, não o Data Boar. Nada aqui promete conformidade com qualquer lei ou regulamento.

**Deixe claro em todo lugar:** nenhum tenant real de trabalho foi validado; todo comportamento verificado apenas contra Graph simulado. Não afirme validação.

---

## 1. Modelos de permissão por modo

### 1.1 Modo delegado (piloto, entregue hoje)

| Aspecto | Detalhe |
| --- | --- |
| **Autenticação** | Fluxo de código de dispositivo (usuário entra interativamente). Exige MFA se Acesso Condicional exigir. |
| **Permissões (scopes)** | `Files.Read`, `offline_access` (apenas estas duas). |
| **Consentimento** | **Consentimento do usuário** (não consentimento de admin). O usuário que entra concede consentimento a `Files.Read` para a própria conta. |
| **Alcance do token** | `Files.Read` dá acesso de leitura a **todo o OneDrive** do usuário que entrou. O **leitor** limita a varredura ao `root_folder` configurado. O cliente deve tratar o token como mais amplo do que a varredura e manter o escopo pequeno na configuração (`root_folder`, `include_names`, `max_depth`). |
| **Quem concede consentimento** | O **usuário** que entra. Não exige consentimento de admin. |
| **Registro do app** | "Allow public client flows" = **Sim**. Sem client secret, sem certificado. |
| **Requisito de tenant** | Funciona em qualquer tenant onde o usuário possa entrar e conceder consentimento. |

**Trecho de configuração (delegado):**

```yaml
m365:
  graph:
    mode: delegated
    tenant_id: "<TENANT_ID>"
    client_id: "<APP_CLIENT_ID>"
    root_folder: "Documents/ScanScope"
    include_names: ["*.xlsx", "*.csv", "*.pdf"]
    max_depth: 3
    # pass_from_env não usado para delegado
```

### 1.2 Modo app-only (implementado, não validado, sem tenant)

| Aspecto | Detalhe |
| --- | --- |
| **Autenticação** | Credencial de certificado (`auth.mode: app_only`). Sem entrada interativa. |
| **Permissões (permissões de aplicativo)** | Padrão: `Files.Read.All` (em nível de tenant na API). O leitor aplica o escopo do YAML (`users.source`, `users.root_folder`, `include_names`, `max_depth`, `users.exclude_folders`, `users.max_users`). |
| **Consentimento** | **Consentimento de admin** obrigatório. O admin do tenant concede `Files.Read.All` ao aplicativo. Cada permissão é concedida pelo admin do tenant. |
| **Alcance do token** | `Files.Read.All` alcança **todo OneDrive** do tenant no nível da API. O leitor aplica o escopo do YAML por usuário (`users.root_folder`, `users.exclude_folders`, `include_names`, `max_depth`, `users.max_users`). O cliente deve tratar o token como mais amplo do que a varredura e manter o escopo pequeno na configuração. |
| **Quem concede consentimento** | **Admin do tenant** (Global Admin ou Application Admin). |
| **Credenciais** | Certificado (recomendado) ou client secret. O client ID não é segredo, mas guarde a configuração do cliente (com o tenant e o client ID) fora de qualquer repositório compartilhado. |
| **Audit log** | Espera-se que o Microsoft 365 registre o acesso do app com a identidade registrada (P-3, **não confirmado** em tenant de cliente). O leitor se identifica com `User-Agent` e não adiciona cabeçalhos para disfarçar tráfego. Confirmar P-3 faz parte da [#2262](https://github.com/DataBoar/data-boar/issues/2262). Até essa confirmação existir, não descreva a entrada do audit log como comprovada. |
| **Permissão mais restrita (futuro)** | `Sites.Selected` permanece opção futura documentada quando P-6 for provado em tenant. |

**Trecho de configuração (app-only):**

```yaml
m365:
  graph:
    mode: app_only
    tenant_id: "<TENANT_ID>"
    client_id: "<APP_CLIENT_ID>"
    cert_path: "/etc/data-boar/certs/m365.pem"
    users:
      source: "group"
      group_id: "<GROUP_ID>"
      root_folder: "Documents/ScanScope"
      include_names: ["*.xlsx", "*.csv", "*.pdf"]
      exclude_folders: ["Archive", "Personal"]
      max_depth: 3
      max_users: 100
```

---

## 2. Sites.Selected vs Sites.Read.All (modelo de permissão mais restrito)

| Permissão | Escopo | Status |
| --- | --- | --- |
| `Files.Read.All` | Acesso de leitura em nível de tenant a todos os arquivos OneDrive. O leitor aplica o escopo do YAML. | **Padrão para app-only** (implementado). |
| `Sites.Selected` | Apenas as coleções de sites explicitamente concedidas pelo admin. Mais restrito, alinhado com menor privilégio por site. | **Opção futura** (não implementado). P-6 no desenho [T8.4]. Exige que o admin conceda sites específicos via Graph. |

**Recomendação:** Use `Files.Read.All` com escopo YAML restrito (`users.root_folder`, `users.exclude_folders`, `users.max_users`) até `Sites.Selected` ser provado em tenant (P-6). O leitor já aplica o escopo no nível da aplicação.

---

## 3. Tipos de consentimento e quem concede

| Modo | Tipo de consentimento | Quem concede | Quando |
| --- | --- | --- | --- |
| **Delegado** | Consentimento do usuário (`Files.Read`) | O **usuário** que entra | No primeiro login (fluxo de código de dispositivo) |
| **App-only** | Consentimento de admin (`Files.Read.All`) | **Admin do tenant** (Global Admin / Application Admin) | Uma vez, no registro / concessão de consentimento do app |

**Passos de consentimento de admin (app-only):**
1. Registrar o app no Azure AD (App registrations → New registration → Accounts in this organizational directory only).
2. Adicionar permissão de aplicativo: `Files.Read.All` (Microsoft Graph → Application permissions).
3. **Conceder consentimento de admin** para o tenant (exige Global Admin ou Application Admin).
4. Carregar certificado ou criar client secret.
5. Configurar `auth.mode: app_only`, `cert_path` e escopo YAML no config do Data Boar.

**Sem fluxos de cliente público** para app-only. O app deve ser registrado como web app ou daemon.

---

## 4. Checklist de menor privilégio

- [ ] **Delegado:** apenas `Files.Read` + `offline_access`. Sem client secret, sem certificado.
- [ ] **App-only:** apenas `Files.Read.All` (ou `Sites.Selected` quando disponível). Sem `Files.ReadWrite.All`.
- [ ] **Escopo YAML:** `users.root_folder` o mais restrito possível; `exclude_folders` para caminhos sensíveis; `max_depth` e `max_users` definidos.
- [ ] **Somente leitura:** config rejeita qualquer permissão de escrita (`Files.ReadWrite.All`, `Sites.Manage.All`, etc.).
- [ ] **Certificado > client secret** para app-only (rotação, revogação).
- [ ] **Revisar escopo antes de cada execução** (delegado e app-only).
- [ ] **Cache de token (delegado):** Opcional; se habilitado, armazenar com segurança e definir política de retenção.

---

## 5. O que o Data Boar lê e nunca lê

| Lê (achados de metadados) | Nunca lê / grava |
| --- | --- |
| Localização do arquivo (caminho, site, drive) | **Conteúdo do arquivo** (texto, binário) nunca escrito nos relatórios |
| Tipo de dado pessoal detectado (CPF, e-mail, saúde, etc.) | **Texto do conteúdo** nunca armazenado no SQLite ou relatórios |
| Nível de sensibilidade (HIGH/MEDIUM/LOW) | **Identificadores de arquivo, nomes de conta, links** para arquivos |
| Contagem de achados por tipo | Qualquer **rótulo, tag ou modificação** no arquivo de origem |
| Local da varredura, sensibilidade, contagens | **Nenhuma notificação** a usuários, colaboradores ou donos de arquivos |
| | Nenhum artefato visível ao usuário no OneDrive dele |

**Evidência:** achados são apenas metadados. A cópia temporária do arquivo é apagada após análise. Ver [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md) §2 para lista completa.

---

## 5. Revogação de acesso

| Modo | Como revogar |
| --- | --- |
| **Delegado** | Admin remove o consentimento do usuário para o app (Azure AD → Enterprise applications → Permissions → Remove). Usuário revoga o refresh token (My Account → Sign-ins → Revoke). |
| **App-only** | Admin remove o consentimento de admin para o app (Azure AD → Enterprise applications → Permissions → Remove admin consent). Remover ou rotacionar o certificado. Remover o registro do app se não for mais necessário. |

---

## 6. Pedidos dos titulares (LGPD art. 18 / GDPR arts. 15–22)

- O Data Boar **não responde** a pedidos de titulares, não verifica identidade e não automatiza a resposta.
- A ferramenta pode ajudar a **localizar** onde um tipo de dado foi encontrado dentro do escopo da varredura (localização, caminho do arquivo, tipo de dado).
- A **resposta, prazos e avaliação legal** pertencem ao **controlador** (equipe de privacidade do cliente).

---

## 6. Aviso opcional aos colaboradores (decisão do controlador)

Se informar colaboradores, e como, é **decisão do controlador**, tomada com o DPO e o jurídico. O Data Boar não recomenda nem exige que colaboradores sejam informados sobre uma varredura.

**Modelos opcionais** (o controlador pode usar, adaptar ou ignorar):

### 7.1 Cláusula para a política de uso aceitável (opcional)

> **[Organização]** pode usar ferramentas automatizadas, autorizadas por suas equipes de TI e de privacidade, para inventariar dados pessoais armazenados em contas corporativas, dentro de um escopo definido e para uma finalidade definida. Essas ferramentas funcionam em modo somente leitura. Os resultados ficam sob as regras de acesso da política de segurança da [Organização], pelo prazo de [prazo de retenção]. A base legal e as regras sobre os dados dos colaboradores são descritas em [referência à política ou ao aviso].

### 7.2 Aviso curto ao colaborador (opcional)

> **Modelo (opcional, edite antes de usar). Inventário de dados no Microsoft 365**
>
> A [Organização] usa uma ferramenta automatizada, o Data Boar, para inventariar dados pessoais armazenados em [escopo, por exemplo: contas de OneDrive das seguintes equipes]. A finalidade é [finalidade definida pela organização].
>
> A ferramenta funciona somente em leitura, por meio de um aplicativo autorizado pelo administrador do Microsoft 365 da [Organização]. Ela registra os achados como metadados (local do arquivo, tipo de dado encontrado e nível de sensibilidade) e não guarda cópia do conteúdo dos arquivos. *[Use somente depois de o cliente confirmar o registro no próprio tenant:]* O acesso da ferramenta pode ser consultado no registro de auditoria do Microsoft 365 da [Organização].
>
> Base legal, retenção dos resultados e contato para dúvidas: [definidos pela organização].

### 7.3 FAQ do colaborador (opcional)

**Quem vê os resultados?**
[Descreva quem tem acesso, conforme a política da organização, para [finalidade]. Os resultados são guardados por [prazo de retenção].]

**A ferramenta altera meus arquivos?**
Não. A ferramenta só lê. Ela não edita, move, renomeia, compartilha nem apaga arquivos.

**O relatório contém o que está nos meus arquivos?**
Não. O relatório registra onde um tipo de dado pessoal foi encontrado e quantas vezes. Ele não registra o texto que foi encontrado.

**O que acontece com a cópia que a ferramenta baixa para analisar um arquivo?**
A ferramenta guarda a cópia em uma pasta temporária durante a análise e a apaga em seguida.

**Com quem posso tirar dúvidas?**
[Contato do DPO ou da equipe de privacidade, definido pela organização].

**Posso perguntar quais dados a organização tem sobre mim?**
[Descreva como enviar um pedido sobre dados pessoais à organização, e o contato. Os pedidos são respondidos pela organização, e não pela ferramenta.]

---

## 7.4 Aviso curto para varreduras app-only (opcional)

> **Modelo (opcional, edite antes de usar). Inventário de dados no Microsoft 365 (app-only)**
>
> A [Organização] usa uma ferramenta automatizada, o Data Boar, para inventariar dados pessoais armazenados em [escopo, por exemplo: contas OneDrive das seguintes equipes]. A finalidade é [finalidade definida pela organização].
>
> A ferramenta funciona somente em leitura, por meio de um aplicativo autorizado pelo administrador do Microsoft 365 da [Organização]. Ela registra os achados como metadados (local do arquivo, tipo de dado encontrado e nível de sensibilidade) e não guarda cópia do conteúdo dos arquivos.
>
> Base legal, retenção dos resultados e contato para dúvidas: [definidos pela organização].

**Não** afirme que o audit log pode ser consultado até o cliente confirmar P-3 no tenant dele.

---

## 8. Avaliação de impacto: RIPD (LGPD art. 38) e DPIA (GDPR art. 35) — passo a passo

Os passos abaixo organizam as evidências. A lei define o conteúdo (ver [M365_GRAPH_GOVERNANCE.pt_BR.md](M365_GRAPH_GOVERNANCE.pt_BR.md) §5). A ordem, os responsáveis e o ciclo de revisão são um **método sugerido** pelo Data Boar, não uma exigência legal. O DPO do cliente adapta.

**Quem conduz:** o controlador, com o DPO. O CISO fornece os fatos técnicos. O Data Boar fornece o arquivo de configuração, o relatório de achados e, quando habilitado, o manifesto da varredura.

1. **Descrever o tratamento (LGPD art. 38; GDPR art. 35(7)(a)).** Finalidade, contas/pastas no escopo, tipos de dados pessoais que as regras procuram, níveis de sensibilidade informados.
2. **Descrever o método de coleta (LGPD art. 38).** Login delegado somente leitura ou certificado app-only; varredura apenas da pasta configurada; conteúdo não gravado no relatório; cópias temporárias apagadas após a análise.
3. **Explicar a necessidade e a proporcionalidade (GDPR art. 35(7)(b); LGPD art. 10 §1).** Por que este escopo responde à pergunta; por que um escopo menor não responde; por que cada permissão é necessária.
4. **Identificar riscos para os titulares (GDPR art. 35(7)(c)).** Ex.: dados de uma pessoa vistos por quem revisa, token roubado, arquivo de resultados guardado por tempo demais, escopo maior que a finalidade.
4. **Registrar as medidas (GDPR art. 35(7)(d); LGPD art. 38).** Escopo restrito, permissões somente leitura, achados sem conteúdo, passos de revogação, regras de armazenamento/acesso ao relatório, prazo de retenção definido pelo cliente.
5. **Registrar o parecer do DPO (GDPR art. 35(2)).** O parecer, a decisão tomada pelo controlador e as razões, por escrito.
6. **Opiniões dos titulares, quando couber (GDPR art. 35(9)).** Decidir se os colaboradores ou seus representantes serão consultados, e registrar a decisão.
7. **Aprovar, arquivar e revisar.** O controlador aprova o documento e o guarda. Revisar quando o escopo, as permissões, a versão da ferramenta ou a finalidade mudarem.

---

## 9. Separação no pitch: Entregue vs Roadmap (CISO / DPO)

**Entregue hoje (piloto, modo delegado):**
- Provado apenas em conta de teste de **OneDrive pessoal** (evidência do operador 2026-11-18).
- Somente leitura, delegado, fluxo de código de dispositivo, `Files.Read` + `offline_access`.
- Escopo de pasta do OneDrive apenas (`root_folder`, `include_names`, `max_depth`).
- Achados sem conteúdo; sem modificação de arquivo; sem notificação de usuário.
- **Não testado em tenant de trabalho nem no SharePoint Online.**

**Roadmap (app-only, #2262): planejado, não validado, sem tenant.**
- App-only com certificado, `Files.Read.All` (padrão) ou `Sites.Selected` (futuro).
- Consentimento de admin; varreduras agendadas sem entrada interativa.
- Menor privilégio: `Sites.Selected` onde o tenant permitir; rotação/revogação de certificado; zero trust.
- Registro no audit log do acesso do app (esperado, **não confirmado** em tenant de trabalho — P-3).
- **Nenhum tenant de trabalho validado.** Todos os testes de CI/aceitação usam Graph simulado apenas. Itens de prova P-1 a P-11 seguem não validados.

## Não apresente o segundo como se fosse o primeiro.

---

## 10. Marcadores (placeholders)

Use marcadores em todo documento e ticket: `<APP_CLIENT_ID>`, `<TENANT_ID>`, `user@example.com`. Nunca cole identificadores, tokens ou códigos reais.

---

## 11. Documentos relacionados

- [M365_GRAPH_GOVERNANCE.pt_BR.md](M365_GRAPH_GOVERNANCE.pt_BR.md) — texto completo de governança, passos de RIPD/DPIA, modelos, quem informar, pedidos de titulares.
- [M365_GRAPH_CUSTOMER_PILOT.pt_BR.md](M365_GRAPH_CUSTOMER_PILOT.pt_BR.md) — roteiro do piloto para o administrador do cliente.
- [M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md](M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md) — passos do operador (delegado).
- [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md) — passos do operador app-only (não validado em tenant).
- [M365_GRAPH_CUSTOMER_PILOT.pt_BR.md](M365_GRAPH_CUSTOMER_PILOT.pt_BR.md) — roteiro do piloto para o administrador do cliente.
- [TECH_GUIDE.pt_BR.md](../TECH_GUIDE.pt_BR.md#microsoft-365-via-graph) — como o leitor funciona e o que foi testado.
- [USAGE.pt_BR.md](../USAGE.pt_BR.md) — chaves de configuração, incluindo as regras de escopo somente leitura.
- [pitch/PITCH_CISO.pt_BR.md](../pitch/PITCH_CISO.pt_BR.md#microsoft-365-discovery-without-an-agent) — briefing CISO.
- [pitch/PITCH_DPO.pt_BR.md](../pitch/PITCH_DPO.pt_BR.md#microsoft-365-responsibility-sits-with-the-controller) — briefing DPO.
- [pitch/PITCH_CISO.pt_BR.md](../pitch/PITCH_CISO.pt_BR.md) e [pitch/PITCH_DPO.pt_BR.md](../pitch/PITCH_DPO.pt_BR.md) — separação entregue vs roadmap.