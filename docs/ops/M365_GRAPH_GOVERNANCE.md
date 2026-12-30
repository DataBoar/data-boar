# Microsoft 365 via Graph: governance (customer responsibility)

**Português (Brasil):** [M365_GRAPH_GOVERNANCE.pt_BR.md](M365_GRAPH_GOVERNANCE.pt_BR.md)

**Status (read first).** The `sharepoint_online` reader runs in **delegated** mode (a person signs in with the device code). It is in **pilot**. Its real-account proof covers a **personal OneDrive** test account only; operator evidence from **2026-11-18** is in [m365_graph_onedrive_delegated_2260_2026-11-18.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2260)). The **synthetic-folder** evidence chain from T8.1 ([#2260](https://github.com/DataBoar/data-boar/issues/2260)) is **pending**; this document does not claim it until that file exists. The reader has **not** been tested against SharePoint Online or a work or school tenant. The **app-only** mode ([#2262](https://github.com/DataBoar/data-boar/issues/2262), design T8.4) is **implemented in the product, not validated, and not run against any work tenant**. CI and acceptance tests use a simulated Graph only; proof items P-1 through P-11 in the design remain **not validated**. Nothing here claims a successful scan of a customer's production tenant.

**What this document is.** Technical evidence about how the tool behaves and how the customer can configure it. It is **not legal advice**. The customer decides the purpose, the legal basis, the scope, the retention and the communication to employees. Its CISO, DPO and legal team make those decisions, not Data Boar. Nothing here promises compliance with any law or regulation.

Background: [TECH_GUIDE.md, "Microsoft 365 via Graph"](../TECH_GUIDE.md#microsoft-365-via-graph). Customer pilot script: [M365_GRAPH_CUSTOMER_PILOT.md](M365_GRAPH_CUSTOMER_PILOT.md). Operator runbooks: [M365_GRAPH_DELEGATED_RUNBOOK.md](M365_GRAPH_DELEGATED_RUNBOOK.md) (delegated), [M365_GRAPH_APP_ONLY_RUNBOOK.md](M365_GRAPH_APP_ONLY_RUNBOOK.md) (app-only, not validated).

Use placeholders in every document and ticket: `<APP_CLIENT_ID>`, `<TENANT_ID>`, `user@example.com`. Never paste real identifiers, tokens or codes.

## 1. Roles

| Role | Who | What this role decides or does |
| --- | --- | --- |
| **Controller** (LGPD: *controlador*; GDPR: *controller*) | The customer organisation | Purpose, legal basis, scope of the scan, retention of results, communication to employees, answers to data subjects. |
| **CISO / security** | The customer's security team | Approves the app registration and its permissions, the consent, the certificate (when app-only exists), the storage of the reports and the revocation steps. |
| **DPO** (privacy officer) | The customer | Advises on the legal basis, reviews the impact assessment (section 6), decides how the data subject requests are answered. |
| **Legal** | The customer's legal team | Interprets the law for the organisation. Decides whether a notice, a policy clause or a consultation with employees applies. |
| **Microsoft 365 administrator** | The customer's IT | Grants or refuses admin consent, keeps the tenant settings and the audit log. |
| **Data Boar** | The software | A tool. It runs the scan the customer configured, reads what the permissions allow, and writes the findings and reports. It does not decide anything about the customer's data. |

## 2. What the Data Boar does and does not do

### Delivered today (pilot, delegated mode)

- **Evidence:** personal OneDrive operator proof (**2026-11-18**) — [m365_graph_onedrive_delegated_2260_2026-11-18.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md). Synthetic-folder proof (T8.1) — **pending**.
- Reads files in the OneDrive folder that the configuration names (`root_folder`), and only below it. It can filter by file name (`include_names`) and by depth (`max_depth`).
- Makes only read requests to Microsoft Graph (`GET`). It has no code path that writes, moves, renames, shares or deletes a file in Microsoft 365.
- Downloads a file only to scan it. The copy goes to a private temporary folder of the run, is deleted after the file is analysed, and the folder is removed at the end of the run.
- Writes **findings without content**: the location of the file, the type of personal data detected and the counts. It does not write the text that was found.
- Keeps the tokens in memory for the run. The refresh token is written to a file only if the optional token cache is enabled ([TECH_GUIDE, "Optional refresh-token cache"](../TECH_GUIDE.md#optional-refresh-token-cache)).
- Identifies its calls with the Data Boar `User-Agent`.

### Not done by the tool

- It does not change or label the scanned files.
- It does not notify users, employees or the owners of the files.
- It does not write findings with item identifiers, account names or links to the files.
- It does not create an artefact visible to the user in the user's OneDrive.
- It does not sign in unattended. The delegated reader needs a person at a terminal (see the pilot script).
- It does not decide the legal basis, the lawfulness of the processing or whether a finding is a breach. The findings are technical signals for the customer's review.

### App-only mode (customer responsibility, not validated on a tenant)

1. **Who decides:** the customer is the controller. Purpose, legal basis, scan scope, retention and any notice to employees are the customer's decisions (CISO, DPO, legal), not Data Boar's.
2. **Purpose:** inventory personal data in OneDrive accounts named in configuration (read-only, metadata findings). The tool does not copy file contents into reports, does not modify files and does not notify users.
3. **Legal basis:** for the customer to define; Data Boar does not recommend a specific basis.
4. **Scope:** `users.source` (group or list), `users.root_folder`, `users.exclude_folders`, `include_names`, `max_depth` and `users.max_users` in the customer's YAML; review before each run.
5. **Admin consent and permissions:** each application permission is granted by the customer's administrator. `Files.Read.All` reaches every OneDrive in the tenant at the API level; the reader enforces the YAML scope.
6. **Audit log:** Microsoft 365 is expected to record app access with the registered app identity (**not confirmed** on a customer tenant — proof P-3). The reader identifies itself with `User-Agent` and does not add headers to disguise traffic.
7. **Retention of results:** where findings are stored and who may access them is the customer's decision.
8. **Optional notice to employees:** section 7.4 below; the customer may use, adapt or ignore it.

### Recorded by the platform (expected behaviour, not yet confirmed on a tenant)

Microsoft 365 records the sign-in and the access of a registered app in the tenant's audit log, under the control of the customer's administrator. This is the **expected** behaviour of the platform. Data Boar has **not** yet confirmed the record for a work tenant. Confirming it is part of the validation of app-only mode ([#2262](https://github.com/DataBoar/data-boar/issues/2262)). Until that confirmation exists, do not describe the audit log entry as proven.

### App-only (implemented, not validated, no tenant)

**Delivered in software (not tenant-proven):** unattended scans with a certificate credential (`auth.mode: app_only`), user list or direct group members, read-only Graph calls, findings without file content, no `auth.token_cache_path`. Operator steps: [M365_GRAPH_APP_ONLY_RUNBOOK.md](M365_GRAPH_APP_ONLY_RUNBOOK.md).

**Still not validated:** any work-tenant proof (P-1 through P-11), including audit log visibility (P-3), end-user visibility (P-4), download host suffixes on a real tenant (P-5), and `Sites.Selected` as a narrower permission model.

## 3. Least privilege

- **Delegated mode (today):** the permissions are `Files.Read` and `offline_access`. The app has no client secret and no certificate. "Allow public client flows" is the only app setting the pilot needs ([pilot script, section 1](M365_GRAPH_CUSTOMER_PILOT.md)).
- **Reach of the token:** `Files.Read` gives the token read access to the whole drive of the signed-in user. The **reader** limits the scan to `root_folder`. The customer should treat the token as broader than the scan and keep the scope small in the configuration.
- **Scope in the configuration:** keep `root_folder`, `include_names` and `max_depth` as narrow as the question requires. Review the scope before each run.
- **Read-only scopes:** the configuration accepts only read permissions (`<Resource>.Read`, `.Read.All` or `.Read.Selected`, plus `offline_access`). Any write permission fails the configuration check.
- **App-only (not tenant-validated):** default application permission is `Files.Read.All`; the reader limits scope in YAML. `Sites.Selected` remains a documented future option when P-6 is proven on a tenant.
- **Credentials:** the client ID is not a secret, but keep the customer's configuration (with the tenant and the client ID) outside any shared repository.

## 4. Zero trust

Zero trust here means: check each access explicitly, assume that a credential may be misused, and limit access in time and in scope. What exists today and what is planned is marked separately.

| Principle | Today (delegated pilot) | App-only (implemented, not validated) |
| --- | --- | --- |
| **Verify explicitly** | The person signs in with their own account and MFA; the admin decides whether the device code flow is allowed by Conditional Access. | The app proves its identity with a certificate, not a shared secret. Conditional Access for workload identities depends on the customer's tenant licence and is not verified. |
| **Assume breach** | To stop access, the administrator removes the consent of the app, and the user revokes the refresh token ([TECH_GUIDE, "Revoking consent"](../TECH_GUIDE.md#revoking-consent)). | Certificate rotation on a schedule and immediate revocation by removing the certificate or the consent. |
| **Limit access in time and in scope** | Each run asks for a sign-in unless the optional token cache is enabled. The scope is set in the configuration. | The application permission (`Files.Read.All`) is tenant-wide; the reader limits what it reads to the scope in the configuration, on the schedule the customer chooses. |

## 5. Legal basis and principles (official sources)

Each citation below points at the official text. Rows marked **[H]** were **not** re-read against the official source in this reconciliation round (**2026-12-02**). The text of each provision is summarised, not copied in full. Read the official text before quoting it in a legal document.

| Provision | What it says (summary) | Official source | Verified |
| --- | --- | --- | --- |
| LGPD art. 6 | Principles: purpose (I), adequacy (II), necessity (III), free access (IV), data quality (V), **transparency** (VI), security (VII), prevention (VIII), non-discrimination (IX), accountability and the demonstration of compliance (X). | [Lei 13.709/2018, Planalto](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm) | [H] not verified in this round |
| LGPD art. 7, IX | Processing may rest on the controller's or a third party's legitimate interests, unless the rights and fundamental freedoms of the data subject prevail. | idem | [H] not verified in this round |
| LGPD art. 9 | Information about the processing must be available in a clear and easily accessible form. | idem | [H] not verified in this round |
| LGPD art. 10 | Legitimate interest applies only to legitimate purposes in concrete situations; only strictly necessary data (§1); transparency (§2); the national authority (ANPD) may request the impact report (§3). | idem | [H] not verified in this round |
| LGPD art. 18 | Rights of the data subject, items I to IX: confirmation, access, correction, anonymisation, blocking or deletion, portability, sharing information, information about consent, revocation of consent. | idem | [H] not verified in this round |
| LGPD art. 37 | The controller and the processor keep a record of the processing operations. | idem | [H] not verified in this round |
| LGPD art. 38 | The ANPD may order the controller to prepare the impact report (RIPD). Its minimum content: types of data collected, the collection method, security measures, and the analysis of risk mitigation. | idem | [H] not verified in this round |
| GDPR art. 5(1)(a) to (f) and 5(2) | Lawfulness, fairness and **transparency**; purpose limitation; **data minimisation**; accuracy; storage limitation; integrity and confidentiality. Paragraph 2: the controller is responsible for and must be able to demonstrate compliance. | [Regulation (EU) 2016/679, EUR-Lex](https://eur-lex.europa.eu/eli/reg/2016/679/oj) (OJ L 119, 4.5.2016) | [H] not verified in this round |
| GDPR art. 6(1)(f) | Processing is lawful where necessary for the legitimate interests of the controller or a third party, unless the interests or fundamental rights of the data subject override them. | idem | [H] not verified in this round |
| GDPR art. 13 | Information to give when the data are collected **from** the data subject, including the legal basis, the legitimate interests where relied on (13(1)(d)), the retention period, the rights, the right to complain, and the automated decisions. | idem | [H] not verified in this round |
| GDPR art. 14 | Information to give when the data are **not** collected from the data subject: the categories of data, the source (14(2)(f)), and the deadline of **one month at the latest** after obtaining the data (14(3)(a)). Paragraph 5 lists the exceptions, including disproportionate effort (5(b)) and an obligation of law (5(c)). | idem | [H] not verified in this round |
| GDPR art. 15 to 22 | Data subject rights, by title: access (15), rectification (16), erasure (17), restriction (18), notification of rectification, erasure or restriction (19), portability (20), objection (21), automated decision-making (22). | idem | [H] not verified in this round |
| GDPR art. 35 | Data protection impact assessment (DPIA) before processing that is likely to result in a high risk (35(1)). The DPO's advice is sought where designated (35(2)). Minimum content in 35(7): a systematic description of the processing and its purposes; an assessment of necessity and proportionality; an assessment of the risks to rights and freedoms; the measures to address them. Views of the data subjects, where appropriate (35(9)). | idem | [H] not verified in this round |
| GDPR art. 88 | Member States may set more specific rules, by law or by collective agreement, for the processing of employees' personal data, with suitable measures for transparency and dignity. | idem | [H] not verified in this round |
| Workers' council or collective bargaining | Depends on the country and on the employer. No general equivalent exists in Brazil. | — | [H] not verified in this round. The customer's legal team must check its own jurisdiction. |

Notes:

- **RIPD is LGPD art. 38.** **DPIA is GDPR art. 35.** Article 30 of the GDPR is the record of processing activities (RoPA), not the impact assessment.
- Which regime applies to a given employee or data flow is the customer's legal decision. This document does not decide it.
- **[H]** The number of the amendment law that changed the LGPD is not cited here until it is confirmed in the official text.

## 6. Impact assessment: step by step (RIPD and DPIA)

The steps below organise the evidence. The law sets the content (section 5). The order, the owners and the review cycle are a **method suggested** by Data Boar, not a legal requirement. The customer's DPO adapts it.

**Who leads:** the controller, with the DPO. The CISO provides the technical facts. Data Boar provides the configuration file, the findings report and, when enabled, the scan manifest.

1. **Describe the processing (LGPD art. 38; GDPR art. 35(7)(a)).** Write the purpose, the accounts or folders in scope, the types of personal data the rules look for, and the sensitivity levels reported.
2. **Describe the collection method (LGPD art. 38).** Read-only delegated sign-in by the administrator's chosen user, a scan of the configured folder only, content not written to the report, temporary copies removed after analysis.
3. **Explain necessity and proportionality (GDPR art. 35(7)(b); LGPD art. 10 §1).** Why this scope answers the question. Why a smaller scope does not. Why each permission is needed (section 3).
4. **Identify the risks to the data subjects (GDPR art. 35(7)(c)).** For example: a person's data seen by the reviewer, a token that is stolen, a result file that is kept too long, a scope wider than the purpose.
5. **Record the measures (GDPR art. 35(7)(d); LGPD art. 38).** For example: the narrow scope, the read-only permissions, the findings without content, the revocation steps, the storage and access rules for the report, the retention period set by the customer.
6. **Record the DPO's advice (GDPR art. 35(2)).** The advice, the decision taken by the controller, and the reasons, in writing.
7. **Views of the data subjects, where appropriate (GDPR art. 35(9)).** Decide whether to consult employees or their representatives, and record the decision.
8. **Approve, file and review.** The controller approves the document and stores it. Review it when the scope, the permissions, the tool version or the purpose changes. The review interval is the customer's decision.

## 7. Optional templates

These templates are **optional**. The customer may use them, adapt them, or not use them. Data Boar does not recommend or require that employees be told about a scan. Whether to tell them, and how, is the controller's decision, taken with the DPO and legal.

Text in square brackets is for the customer to fill in.

### 7.1 Clause for the acceptable use policy (optional)

> **[Organization]** may use automated tools, authorised by its IT and privacy teams, to inventory personal data stored in corporate accounts, within a defined scope and for a defined purpose. These tools work in read-only mode. The results are kept under the access rules of the [Organization]'s security policy, for the period set in [retention period]. The legal basis and the rules for employees' data are described in [policy or notice reference].

### 7.2 Short notice to employees (optional)

Use the notice only if the controller decides to inform employees. Add the audit-log sentence only after the customer has confirmed the record in its own tenant.

> **Template (optional, edit before use). Data inventory in Microsoft 365**
>
> [Organization] uses an automated tool, Data Boar, to build an inventory of personal data stored in [scope, for example: OneDrive accounts of the following teams]. The purpose is [purpose defined by the organization].
>
> The tool works in read-only mode through an application authorized by [Organization]'s Microsoft 365 administrator. It records findings as metadata (file location, type of data detected and sensitivity level) and does not keep copies of file contents. *[Use only after the customer has confirmed the record in its tenant:]* Access by the tool can be reviewed in [Organization]'s Microsoft 365 audit log.
>
> Legal basis, retention of the results and contact for questions: [defined by the organization].

### 7.3 FAQ for employees (optional)

Use these questions and answers only if the controller decides to publish them. Adapt each answer to the decisions the customer has taken.

**Who sees the results?**
[Describe who has access, as defined by the organization's policy, for [purpose]. The results are kept for [retention period].]

**Does the tool change my files?**
No. The tool only reads. It does not edit, move, rename, share or delete files.

**Does the report contain what is in my files?**
No. The report records where a personal data type was found and how many times. It does not record the text that was found.

**What happens to the copy the tool downloads to scan a file?**
The tool stores the copy in a temporary folder during the analysis and deletes it afterwards.

**Who can I ask about this?**
[Contact of the DPO or the privacy team, defined by the organization].

**Can I ask what the organisation holds about me?**
[Describe how to submit a request about personal data to the organization, and the contact. Requests are answered by the organization, not by the tool.]

### 7.4 Short notice for app-only scans (optional)

Use only if the controller decides to inform employees. **Do not** state that audit-log review is available until the customer has confirmed P-3 on its tenant.

> **Template (optional, edit before use). Data inventory in Microsoft 365 (app-only)**
>
> [Organization] uses an automated tool, Data Boar, to build an inventory of personal data stored in [scope, for example: OneDrive accounts of the following teams]. The purpose is [purpose defined by the organization].
>
> The tool works in read-only mode through an application authorized by [Organization]'s Microsoft 365 administrator. It records findings as metadata (file location, type of data detected and sensitivity level) and does not keep copies of file contents.
>
> Legal basis, retention of the results and contact for questions: [defined by the organization].

## 8. Who to inform, when and how; data subject requests

- **Who decides:** the controller, with the DPO and legal. Data Boar does not contact employees, owners of files or data subjects.
- **Transparency duties:** the LGPD requires clear and accessible information about the processing (arts. 6 VI and 9). The GDPR requires specific information to the data subject, in articles 13 (data collected from the person) and 14 (data not collected from the person). Under GDPR art. 14(3)(a), the information must be given within a reasonable period and **at the latest within one month** after the data are obtained, unless an exception in art. 14(5) applies. Whether and how these duties apply to a given scan is the controller's decision.
- **Data subject requests:** under LGPD art. 18 (items I to IX) and GDPR arts. 15 to 22, the controller answers the requests. Data Boar does not answer them, does not verify identity and does not automate the answer. It can help locate where a type of data was found, within the scope of the scan. The customer's privacy team decides the response and the deadlines.
- **If the customer chooses to inform:** use section 7 as a base, and record in the impact assessment who was informed, when and by which channel.

## 9. Related documents

- [TECH_GUIDE.md, "Microsoft 365 via Graph"](../TECH_GUIDE.md#microsoft-365-via-graph): how the reader works and what is tested.
- [USAGE.md](../USAGE.md): configuration keys, including the read-only scope rules.
- [M365_GRAPH_CUSTOMER_PILOT.md](M365_GRAPH_CUSTOMER_PILOT.md): the pilot script for the customer's administrator, including what to say about transparency.
- [M365_GRAPH_DELEGATED_RUNBOOK.md](M365_GRAPH_DELEGATED_RUNBOOK.md): delegated operator steps.
- [M365_GRAPH_APP_ONLY_RUNBOOK.md](M365_GRAPH_APP_ONLY_RUNBOOK.md): app-only operator steps (not tenant-validated).
- [pitch/PITCH_CISO.md](../pitch/PITCH_CISO.md) and [pitch/PITCH_DPO.md](../pitch/PITCH_DPO.md): the briefing for each role, with the delivered and roadmap parts separated.
