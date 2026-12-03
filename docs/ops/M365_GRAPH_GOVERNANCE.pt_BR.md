# Microsoft 365 via Graph: governança (responsabilidade do cliente)

**English:** [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md)

**Situação (leia primeiro).** O leitor `sharepoint_online` roda no modo **delegado** (uma pessoa entra com o código de dispositivo). Está em **piloto**. A prova com conta real cobre apenas uma conta de teste de **OneDrive pessoal**; a evidência do operador em **2026-11-18** está em [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2260)). A cadeia de evidência com **pasta sintética** da T8.1 ([#2260](https://github.com/DataBoar/data-boar/issues/2260)) está **pendente**; este documento não afirma nada até esse arquivo existir. **Não** foi testado contra o SharePoint Online nem contra um tenant de trabalho ou escola. O modo **app-only** ([#2262](https://github.com/DataBoar/data-boar/issues/2262), desenho T8.4) está **implementado no produto, não validado e não executado em nenhum tenant de trabalho**. Testes de CI e de aceitação usam apenas um Graph simulado; os itens de prova P-1 a P-11 do desenho seguem **não validados**. Nada aqui afirma varredura bem-sucedida em tenant de produção do cliente.

**O que este documento é.** Evidência técnica sobre como a ferramenta se comporta e como o cliente pode configurá-la. **Não é aconselhamento jurídico.** O cliente decide a finalidade, a base legal, o escopo, a retenção dos resultados e a comunicação aos colaboradores. Quem decide são o CISO, o DPO e o jurídico do cliente, e não o Data Boar. Nada aqui promete conformidade com qualquer lei ou regulamento.

Contexto: [TECH_GUIDE.pt_BR.md, "Microsoft 365 via Graph"](../TECH_GUIDE.pt_BR.md#microsoft-365-via-graph). Roteiro do piloto: [M365_GRAPH_CUSTOMER_PILOT.pt_BR.md](M365_GRAPH_CUSTOMER_PILOT.pt_BR.md). Runbooks do operador: [M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md](M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md) (delegado), [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md) (app-only, não validado).

Use marcadores em todo documento e ticket: `<APP_CLIENT_ID>`, `<TENANT_ID>`, `user@example.com`. Nunca cole identificadores, tokens ou códigos reais.

## 1. Papéis

| Papel | Quem | O que decide ou faz |
| --- | --- | --- |
| **Controlador** (LGPD: *controlador*; GDPR: *controller*) | A organização cliente | Finalidade, base legal, escopo da varredura, retenção dos resultados, comunicação aos colaboradores, respostas aos titulares. |
| **CISO / segurança** | A equipe de segurança do cliente | Aprova o registro do aplicativo e suas permissões, o consentimento, o certificado (quando existir o app-only), o armazenamento dos relatórios e os passos de revogação. |
| **DPO** (encarregado de dados) | O cliente | Orienta sobre a base legal, revisa o relatório de impacto (seção 6) e decide como os pedidos dos titulares são atendidos. |
| **Jurídico** | A equipe jurídica do cliente | Interpreta a lei para a organização. Decide se um aviso, uma cláusula de política ou uma consulta aos colaboradores se aplica. |
| **Administrador do Microsoft 365** | A TI do cliente | Concede ou recusa o consentimento do administrador, mantém as configurações do tenant e o registro de auditoria. |
| **Data Boar** | O software | Uma ferramenta. Executa a varredura que o cliente configurou, lê o que as permissões permitem e grava os achados e os relatórios. Não decide nada sobre os dados do cliente. |

## 2. O que o Data Boar faz e o que não faz

### Entregue hoje (piloto, modo delegado)

- **Evidência:** prova em OneDrive pessoal (**2026-11-18**) — [m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.pt_BR.md). Prova com pasta sintética (T8.1) — **pendente**.
- Lê os arquivos da pasta do OneDrive que a configuração indica (`root_folder`), e só dentro dela. Pode filtrar por nome de arquivo (`include_names`) e por profundidade (`max_depth`).
- Faz apenas requisições de leitura ao Microsoft Graph (`GET`). Não há caminho de código que grave, mova, renomeie, compartilhe ou apague um arquivo no Microsoft 365.
- Baixa um arquivo apenas para analisá-lo. A cópia vai para uma pasta temporária privada da execução, é apagada logo depois da análise, e a pasta é removida ao fim da execução.
- Grava **achados sem conteúdo**: a localização do arquivo, o tipo de dado pessoal detectado e as contagens. Não grava o texto encontrado.
- Mantém os tokens na memória durante a execução. O refresh token só é gravado em arquivo se o cache opcional de token estiver ligado ([TECH_GUIDE, "Cache opcional do refresh token"](../TECH_GUIDE.pt_BR.md#cache-opcional-do-refresh-token)).
- Identifica as suas chamadas com o `User-Agent` do Data Boar.

### Que a ferramenta não faz

- Não altera nem rotula os arquivos varridos.
- Não notifica usuários, colaboradores nem os donos dos arquivos.
- Não grava achados com identificadores de item, nomes de conta ou links para os arquivos.
- Não cria artefato visível ao usuário no OneDrive dele.
- Não entra sem uma pessoa presente. O leitor delegado precisa de uma pessoa no terminal (veja o roteiro do piloto).
- Não decide a base legal, a licitude do tratamento nem se um achado é uma violação. Os achados são sinais técnicos para a revisão do cliente.

### Modo app-only (responsabilidade do cliente, não validado em tenant)

1. **Quem decide:** o cliente é o controlador. Finalidade, base legal, escopo da varredura, retenção e eventual aviso aos colaboradores são decisões do cliente (CISO, DPO, jurídico), não do Data Boar.
2. **Finalidade:** inventariar dados pessoais em contas OneDrive indicadas na configuração (somente leitura, achados em metadados). A ferramenta não copia conteúdo de arquivo para relatórios, não altera arquivos e não notifica usuários.
3. **Base legal:** a definir pelo cliente; o Data Boar não recomenda uma base específica.
4. **Escopo:** `users.source` (grupo ou lista), `users.root_folder`, `users.exclude_folders`, `include_names`, `max_depth` e `users.max_users` no YAML do cliente; revisar antes de cada execução.
5. **Consentimento do administrador e permissões:** cada permissão de aplicativo é concedida pelo administrador do cliente. `Files.Read.All` alcança todo OneDrive do tenant na API; o leitor aplica o escopo do YAML.
6. **Audit log:** espera-se que o Microsoft 365 registre o acesso do aplicativo com a identidade registrada (**não confirmado** em tenant de cliente — prova P-3). O leitor se identifica com `User-Agent` e não acrescenta cabeçalhos para disfarçar o tráfego.
7. **Retenção dos resultados:** onde os achados ficam e quem pode acessá-los é decisão do cliente.
8. **Aviso opcional aos colaboradores:** seção 7.4 abaixo; o cliente pode usar, adaptar ou ignorar.

### Registrado pela plataforma (comportamento esperado, ainda não confirmado em tenant)

O Microsoft 365 registra no registro de auditoria do tenant o acesso de um aplicativo registrado, sob o controle do administrador do cliente. Este é o comportamento **esperado** da plataforma. O Data Boar **ainda não** confirmou esse registro em um tenant de trabalho. Confirmar isso faz parte da validação do modo app-only ([#2262](https://github.com/DataBoar/data-boar/issues/2262)). Até essa confirmação existir, não descreva a entrada do registro de auditoria como comprovada.

### App-only (implementado, não validado, sem tenant)

**Entregue no software (sem prova em tenant):** varreduras sem pessoa com credencial de certificado (`auth.mode: app_only`), lista de usuários ou membros diretos de grupo, chamadas Graph somente leitura, achados sem conteúdo de arquivo, sem `auth.token_cache_path`. Passos do operador: [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md).

**Ainda não validado:** qualquer prova em tenant de trabalho (P-1 a P-11), inclusive visibilidade no audit log (P-3), visibilidade ao usuário final (P-4), sufixos de host de download em tenant real (P-5) e `Sites.Selected` como modelo de permissão mais restrito.

## 3. Menor privilégio

- **Modo delegado (hoje):** as permissões são `Files.Read` e `offline_access`. O aplicativo não tem segredo de cliente nem certificado. "Permitir fluxos de cliente público" é a única configuração do aplicativo que o piloto precisa ([roteiro do piloto, seção 1](M365_GRAPH_CUSTOMER_PILOT.pt_BR.md)).
- **Alcance do token:** `Files.Read` dá ao token leitura de todo o drive do usuário que entrou. O **leitor** é quem limita a varredura ao `root_folder`. O cliente deve tratar o token como mais amplo do que a varredura e manter o escopo pequeno na configuração.
- **Escopo na configuração:** mantenha `root_folder`, `include_names` e `max_depth` tão restritos quanto a pergunta exige. Revise o escopo antes de cada execução.
- **Escopos somente leitura:** a configuração aceita apenas permissões de leitura (`<Recurso>.Read`, `.Read.All` ou `.Read.Selected`, mais `offline_access`). Qualquer permissão de escrita faz a verificação da configuração falhar.
- **App-only (sem validação em tenant):** permissão de aplicativo padrão é `Files.Read.All`; o leitor limita o escopo no YAML. `Sites.Selected` permanece opção futura documentada quando P-6 for provado em tenant.
- **Credenciais:** o client ID não é segredo, mas guarde a configuração do cliente (com o tenant e o client ID) fora de qualquer repositório compartilhado.

## 4. Zero trust

Zero trust aqui significa: verificar explicitamente cada acesso, supor que uma credencial pode ser mal usada e limitar o acesso no tempo e no escopo. O que existe hoje e o que está planejado estão marcados separadamente.

| Princípio | Hoje (piloto delegado) | App-only (implementado, não validado) |
| --- | --- | --- |
| **Verificar explicitamente** | A pessoa entra com a própria conta e MFA; o administrador decide se o fluxo de código de dispositivo é permitido pelo Acesso Condicional. | O aplicativo comprova a sua identidade com certificado, e não com segredo compartilhado. O Acesso Condicional para identidades de carga de trabalho depende da licença do tenant do cliente e não foi verificado. |
| **Supor violação** | Para cortar o acesso, o administrador remove o consentimento do aplicativo, e o usuário revoga o refresh token ([TECH_GUIDE, "Revogar o consentimento"](../TECH_GUIDE.pt_BR.md#revogar-o-consentimento)). | Rotação do certificado em calendário e revogação imediata, removendo o certificado ou o consentimento. |
| **Limitar o acesso no tempo e no escopo** | Cada execução pede login, a não ser que o cache opcional de token esteja ligado. O escopo é definido na configuração. | A permissão de aplicativo (`Files.Read.All`) vale para o tenant inteiro; o leitor limita o que lê ao escopo da configuração, no agendamento que o cliente escolher. |

## 5. Base legal e princípios (fontes oficiais)

Cada citação abaixo aponta para o texto oficial. As linhas com **[H]** **não** foram relidas contra a fonte oficial nesta rodada de reconciliação (**2026-12-02**). O texto de cada dispositivo é resumido, não copiado por inteiro. Leia o texto oficial antes de citá-lo em um documento jurídico.

| Dispositivo | O que diz (resumo) | Fonte oficial | Verificado |
| --- | --- | --- | --- |
| LGPD art. 6 | Princípios: finalidade (I), adequação (II), necessidade (III), livre acesso (IV), qualidade dos dados (V), **transparência** (VI), segurança (VII), prevenção (VIII), não discriminação (IX), responsabilização e prestação de contas (X). | [Lei 13.709/2018, Planalto](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm) | [H] não verificado nesta rodada |
| LGPD art. 7, IX | O tratamento pode se apoiar no legítimo interesse do controlador ou de terceiro, salvo se prevalecerem os direitos e as liberdades fundamentais do titular. | idem | [H] não verificado nesta rodada |
| LGPD art. 9 | As informações sobre o tratamento devem estar disponíveis de forma clara e de fácil acesso. | idem | [H] não verificado nesta rodada |
| LGPD art. 10 | O legítimo interesse vale só para finalidades legítimas, em situações concretas; apenas dados estritamente necessários (§1); transparência (§2); a ANPD pode solicitar o relatório de impacto (§3). | idem | [H] não verificado nesta rodada |
| LGPD art. 18 | Direitos do titular, incisos I a IX: confirmação, acesso, correção, anonimização, bloqueio ou eliminação, portabilidade, informação sobre compartilhamento, informação sobre a possibilidade de não consentir, revogação do consentimento. | idem | [H] não verificado nesta rodada |
| LGPD art. 37 | O controlador e o operador mantêm registro das operações de tratamento. | idem | [H] não verificado nesta rodada |
| LGPD art. 38 | A ANPD pode determinar ao controlador o relatório de impacto à proteção de dados pessoais (RIPD). Conteúdo mínimo: tipos de dados coletados, metodologia da coleta, medidas de segurança e análise de mitigação de riscos. | idem | [H] não verificado nesta rodada |
| GDPR art. 5(1)(a) a (f) e 5(2) | Licitude, lealdade e **transparência**; limitação da finalidade; **minimização dos dados**; exatidão; limitação da conservação; integridade e confidencialidade. No §2: o controlador é responsável e deve poder demonstrar a conformidade. | [Regulamento (UE) 2016/679, EUR-Lex](https://eur-lex.europa.eu/eli/reg/2016/679/oj) (JO L 119, 4.5.2016) | [H] não verificado nesta rodada |
| GDPR art. 6(1)(f) | O tratamento é lícito quando necessário para os interesses legítimos do controlador ou de terceiro, salvo se prevalecerem os interesses ou direitos fundamentais do titular. | idem | [H] não verificado nesta rodada |
| GDPR art. 13 | Informações a prestar quando os dados são coletados **do** titular, inclusive a base legal, os interesses legítimos quando invocados (13(1)(d)), o prazo de conservação, os direitos, o direito de reclamar e as decisões automatizadas. | idem | [H] não verificado nesta rodada |
| GDPR art. 14 | Informações a prestar quando os dados **não** são coletados do titular: as categorias de dados, a origem (14(2)(f)) e o prazo de **um mês, no máximo**, após obter os dados (14(3)(a)). O §5 lista as exceções, inclusive o esforço desproporcional (5(b)) e a obrigação legal (5(c)). | idem | [H] não verificado nesta rodada |
| GDPR art. 15 a 22 | Direitos do titular, pelos títulos: acesso (15), retificação (16), apagamento (17), limitação do tratamento (18), notificação sobre retificação, apagamento ou limitação (19), portabilidade (20), oposição (21), decisões automatizadas (22). | idem | [H] não verificado nesta rodada |
| GDPR art. 35 | Avaliação de impacto sobre a proteção de dados (DPIA) antes de um tratamento que possa gerar alto risco (35(1)). O parecer do DPO é solicitado quando houver DPO designado (35(2)). Conteúdo mínimo no 35(7): descrição sistemática do tratamento e das finalidades; avaliação da necessidade e da proporcionalidade; avaliação dos riscos aos direitos e liberdades; medidas para tratá-los. Opiniões dos titulares, quando couber (35(9)). | idem | [H] não verificado nesta rodada |
| GDPR art. 88 | Os Estados-membros podem fixar regras mais específicas, por lei ou convenção coletiva, para o tratamento de dados de empregados, com medidas adequadas de transparência e dignidade. | idem | [H] não verificado nesta rodada |
| Conselho de trabalhadores ou negociação coletiva | Depende do país e do empregador. No Brasil não há equivalente geral. | — | [H] não verificado nesta rodada. A equipe jurídica do cliente deve checar a própria jurisdição. |

Observações:

- **RIPD é o art. 38 da LGPD.** **DPIA é o art. 35 do GDPR.** O art. 30 do GDPR é o registro das atividades de tratamento (RoPA), não a avaliação de impacto.
- Qual regime se aplica a um dado colaborador ou a um fluxo de dados é decisão jurídica do cliente. Este documento não a decide.
- **[H]** O número da lei que alterou a LGPD não é citado aqui até ser confirmado no texto oficial.

## 6. Avaliação de impacto: passo a passo (RIPD e DPIA)

Os passos abaixo organizam as evidências. O conteúdo é definido pela lei (seção 5). A ordem, os responsáveis e o ciclo de revisão são um **método sugerido** pelo Data Boar, e não uma exigência legal. O DPO do cliente o adapta.

**Quem conduz:** o controlador, com o DPO. O CISO fornece os fatos técnicos. O Data Boar fornece o arquivo de configuração, o relatório de achados e, quando habilitado, o manifesto da varredura.

1. **Descrever o tratamento (LGPD art. 38; GDPR art. 35(7)(a)).** Escreva a finalidade, as contas ou pastas no escopo, os tipos de dados pessoais que as regras procuram e os níveis de sensibilidade informados.
2. **Descrever o método de coleta (LGPD art. 38).** Login delegado somente leitura feito pelo usuário escolhido pelo administrador, varredura apenas da pasta configurada, conteúdo não gravado no relatório e cópias temporárias apagadas após a análise.
3. **Explicar a necessidade e a proporcionalidade (GDPR art. 35(7)(b); LGPD art. 10 §1).** Por que este escopo responde à pergunta. Por que um escopo menor não responde. Por que cada permissão é necessária (seção 3).
4. **Identificar os riscos para os titulares (GDPR art. 35(7)(c)).** Por exemplo: os dados de uma pessoa vistos por quem revisa, um token roubado, um arquivo de resultados guardado por tempo demais, um escopo maior do que a finalidade.
5. **Registrar as medidas (GDPR art. 35(7)(d); LGPD art. 38).** Por exemplo: escopo restrito, permissões somente leitura, achados sem conteúdo, passos de revogação, regras de armazenamento e de acesso ao relatório, prazo de retenção definido pelo cliente.
6. **Registrar o parecer do DPO (GDPR art. 35(2)).** O parecer, a decisão tomada pelo controlador e as razões, por escrito.
7. **Opiniões dos titulares, quando couber (GDPR art. 35(9)).** Decida se os colaboradores ou seus representantes serão consultados, e registre a decisão.
8. **Aprovar, arquivar e revisar.** O controlador aprova o documento e o guarda. Revise quando o escopo, as permissões, a versão da ferramenta ou a finalidade mudarem. O intervalo de revisão é decisão do cliente.

## 7. Modelos opcionais

Estes modelos são **opcionais**. O cliente pode usá-los, adaptá-los ou não usá-los. O Data Boar não recomenda nem exige que os colaboradores sejam informados sobre uma varredura. Informar ou não, e como, é decisão do controlador, tomada com o DPO e o jurídico.

O texto entre colchetes é para o cliente preencher.

### 7.1 Cláusula para a política de uso aceitável (opcional)

> **[Organização]** pode usar ferramentas automatizadas, autorizadas por suas equipes de TI e de privacidade, para inventariar dados pessoais armazenados em contas corporativas, dentro de um escopo definido e para uma finalidade definida. Essas ferramentas funcionam em modo somente leitura. Os resultados ficam sob as regras de acesso da política de segurança da [Organização], pelo prazo de [prazo de retenção]. A base legal e as regras sobre os dados dos colaboradores são descritas em [referência à política ou ao aviso].

### 7.2 Aviso curto ao colaborador (opcional)

Use o aviso só se o controlador decidir informar os colaboradores. Inclua a frase sobre o registro de auditoria só depois de o cliente ter confirmado esse registro no próprio tenant.

> **Modelo (opcional, edite antes de usar). Inventário de dados no Microsoft 365**
>
> A [Organização] usa uma ferramenta automatizada, o Data Boar, para inventariar dados pessoais armazenados em [escopo, por exemplo: contas de OneDrive das seguintes equipes]. A finalidade é [finalidade definida pela organização].
>
> A ferramenta funciona somente em leitura, por meio de um aplicativo autorizado pelo administrador do Microsoft 365 da [Organização]. Ela registra os achados como metadados (local do arquivo, tipo de dado encontrado e nível de sensibilidade) e não guarda cópia do conteúdo dos arquivos. *[Use somente depois de o cliente confirmar o registro no próprio tenant:]* O acesso da ferramenta pode ser consultado no registro de auditoria do Microsoft 365 da [Organização].
>
> Base legal, retenção dos resultados e contato para dúvidas: [definidos pela organização].

### 7.3 FAQ do colaborador (opcional)

Use estas perguntas e respostas só se o controlador decidir publicá-las. Adapte cada resposta às decisões que o cliente tomou.

**Quem vê os resultados?**
[Descreva quem tem acesso, conforme a política da organização, para [finalidade]. Os resultados são guardados por [prazo de retenção].]

**A ferramenta altera meus arquivos?**
Não. A ferramenta só lê. Ela não edita, move, renomeia, compartilha nem apaga arquivos.

**O relatório contém o que está nos meus arquivos?**
Não. O relatório registra onde um tipo de dado pessoal foi encontrado e quantas vezes. Ele não registra o texto encontrado.

**O que acontece com a cópia que a ferramenta baixa para analisar um arquivo?**
A ferramenta guarda a cópia em uma pasta temporária durante a análise e a apaga em seguida.

**Com quem posso tirar dúvidas?**
[Contato do DPO ou da equipe de privacidade, definido pela organização].

**Posso perguntar quais dados a organização tem sobre mim?**
[Descreva como enviar um pedido sobre dados pessoais à organização, e o contato. Os pedidos são respondidos pela organização, e não pela ferramenta.]

### 7.4 Aviso curto para varreduras app-only (opcional)

Use somente se o controlador decidir informar os colaboradores. **Não** afirme que o audit log pode ser consultado até o cliente confirmar P-3 no tenant dele.

> **Modelo (opcional, edite antes de usar). Inventário de dados no Microsoft 365 (app-only)**
>
> A [Organização] usa uma ferramenta automatizada, o Data Boar, para inventariar dados pessoais armazenados em [escopo, por exemplo: contas OneDrive das seguintes equipes]. A finalidade é [finalidade definida pela organização].
>
> A ferramenta funciona somente em leitura, por meio de um aplicativo autorizado pelo administrador do Microsoft 365 da [Organização]. Ela registra os achados como metadados (local do arquivo, tipo de dado encontrado e nível de sensibilidade) e não guarda cópia do conteúdo dos arquivos.
>
> Base legal, retenção dos resultados e contato para dúvidas: [definidos pela organização].

## 8. Quem informar, quando e como; pedidos dos titulares

- **Quem decide:** o controlador, com o DPO e o jurídico. O Data Boar não entra em contato com colaboradores, donos de arquivos nem titulares.
- **Deveres de transparência:** a LGPD exige informação clara e acessível sobre o tratamento (arts. 6, VI, e 9). O GDPR exige informações específicas ao titular, nos artigos 13 (dados coletados da própria pessoa) e 14 (dados não coletados dela). Pelo art. 14(3)(a) do GDPR, a informação deve ser prestada em prazo razoável e **no máximo em um mês** após a obtenção dos dados, salvo se se aplicar uma exceção do art. 14(5). Se e como esses deveres valem para uma varredura específica é decisão do controlador.
- **Pedidos dos titulares:** pelo art. 18 da LGPD (incisos I a IX) e pelos arts. 15 a 22 do GDPR, quem responde aos pedidos é o controlador. O Data Boar não responde, não verifica identidade e não automatiza a resposta. Ele pode ajudar a localizar onde um tipo de dado foi encontrado, dentro do escopo da varredura. A equipe de privacidade do cliente decide a resposta e os prazos.
- **Se o cliente optar por informar:** use a seção 7 como base e registre, na avaliação de impacto, quem foi informado, quando e por qual canal.

## 9. Documentos relacionados

- [TECH_GUIDE.pt_BR.md, "Microsoft 365 via Graph"](../TECH_GUIDE.pt_BR.md#microsoft-365-via-graph): como o leitor funciona e o que foi testado.
- [USAGE.pt_BR.md](../USAGE.pt_BR.md): chaves de configuração, incluindo as regras de escopo somente leitura.
- [M365_GRAPH_CUSTOMER_PILOT.pt_BR.md](M365_GRAPH_CUSTOMER_PILOT.pt_BR.md): roteiro do piloto para o administrador do cliente, inclusive o que dizer sobre transparência.
- [M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md](M365_GRAPH_DELEGATED_RUNBOOK.pt_BR.md): passos do operador (delegado).
- [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md): passos do operador (app-only, não validado em tenant).
- [pitch/PITCH_CISO.pt_BR.md](../pitch/PITCH_CISO.pt_BR.md) e [pitch/PITCH_DPO.pt_BR.md](../pitch/PITCH_DPO.pt_BR.md): o material para cada papel, com a parte entregue separada do roadmap.
