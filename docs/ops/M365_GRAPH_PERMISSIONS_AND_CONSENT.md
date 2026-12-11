# Microsoft 365 via Graph: permissions and consent guide (customer DPO/IT)

**Português (Brasil):** [M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md](M365_GRAPH_PERMISSIONS_AND_CONSENT.pt_BR.md)

**Status (read first).** The `sharepoint_online` reader runs in **delegated** mode (a person signs in with the device code). It is in **pilot**. Its real-account proof covers a **personal OneDrive** test account only; operator evidence from **2026-11-18** is in [m365_graph_onedrive_delegated_2260_2026-11-18.md](evidence/m365_graph_onedrive_delegated_2260_2026-11-18.md) ([#2260](https://github.com/DataBoar/data-boar/issues/2260)). The **synthetic-folder** evidence chain from T8.1 ([#2260](https://github.com/DataBoar/data-boar/issues/2260)) is **pending**; this document does not claim it until that file exists. The reader has **not** been tested against SharePoint Online or a work or school tenant. The **app-only** mode ([#2262](https://github.com/DataBoar/data-boar/issues/2262), design T8.4) is **implemented in the product, not validated, and not run against any work tenant**. CI and acceptance tests use a simulated Graph only; proof items P-1 through P-11 in the design remain **not validated**. Nothing here claims a successful scan of a customer's production tenant.

**What this document is.** Technical evidence about Graph permissions, who grants consent, and the least-privilege models the tool supports. It is **not legal advice**. The customer decides the purpose, the legal basis, the scope, the retention and the communication to employees. Its CISO, DPO and legal team make those decisions, not Data Boar. Nothing here promises compliance with any law or regulation.

**State clearly everywhere:** no real work tenant was validated; all behavior verified against a simulated Graph only. Do not claim validation.

---

## 1. Permission models per mode

### 1.1 Delegated mode (pilot, delivered today)

| Aspect | Detail |
| --- | --- |
| **Authentication** | Device code flow (user signs in interactively). Requires MFA if Conditional Access enforces it. |
| **Permissions (scopes)** | `Files.Read`, `offline_access` (only these two). |
| **Consent** | **User consent** (not admin consent). The signed-in user grants consent to `Files.Read` for their own account. |
| **Reach of the token** | `Files.Read` gives read access to the **entire OneDrive** of the signed-in user. The **reader** limits the scan to the configured `root_folder`. The customer should treat the token as broader than the scan and keep the scope small in the configuration (`root_folder`, `include_names`, `max_depth`). |
| **Who grants consent** | The **user** who signs in. No admin consent required. |
| **App registration** | "Allow public client flows" = **Yes**. No client secret, no certificate. |
| **Tenant requirement** | Works on any tenant where the user can sign in and grant consent. |

**Configuration snippet (delegated):**

```yaml
m365:
  graph:
    mode: delegated
    tenant_id: "<TENANT_ID>"
    client_id: "<APP_CLIENT_ID>"
    root_folder: "Documents/ScanScope"
    include_names: ["*.xlsx", "*.csv", "*.pdf"]
    max_depth: 3
    # pass_from_env not used for delegated
```

### 1.2 App-only mode (implemented, not validated, no tenant)

| Aspect | Detail |
| --- | --- |
| **Authentication** | Certificate credential (`auth.mode: app_only`). No interactive sign-in. |
| **Permissions (application permissions)** | Default: `Files.Read.All` (tenant-wide at API level). The reader enforces the YAML scope (`users.source`, `users.root_folder`, `include_names`, `max_depth`, `users.exclude_folders`, `users.max_users`). |
| **Consent** | **Admin consent** required. The tenant admin grants `Files.Read.All` to the application. Each permission is granted by the tenant admin. |
| **Reach of the token** | `Files.Read.All` reaches **every OneDrive** in the tenant at the API level. The reader enforces the YAML scope per user (`users.root_folder`, `users.exclude_folders`, `include_names`, `max_depth`, `users.max_users`). The customer should treat the token as broader than the scan and keep the scope small in the configuration. |
| **Who grants consent** | **Tenant administrator** (Global Admin or Application Admin). |
| **Credentials** | Certificate (recommended) or client secret. The client ID is not a secret, but keep the customer's configuration (with the tenant and the client ID) outside any shared repository. |
| **Audit log** | Microsoft 365 is expected to record app access with the registered app identity (P-3, **not confirmed** on a customer tenant). The reader identifies itself with `User-Agent` and does not add headers to disguise traffic. Confirming P-3 is part of [#2262](https://github.com/DataBoar/data-boar/issues/2262). Until that confirmation exists, do not describe the audit log entry as proven. |
| **Narrower permission (future)** | `Sites.Selected` remains a documented future option when P-6 is proven on a tenant. |

**Configuration snippet (app-only):**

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

## 2. Sites.Selected vs Sites.Read.All (narrower permission model)

| Permission | Scope | Status |
| --- | --- | --- |
| `Files.Read.All` | Tenant-wide read access to all OneDrive files. Reader enforces YAML scope. | **Default for app-only** (implemented). |
| `Sites.Selected` | Only the site collections explicitly granted by the admin. Narrower, aligns with least privilege per site. | **Future option** (not implemented). P-6 in design [T8.4]. Requires admin to grant specific sites via Graph. |

**Recommendation:** Use `Files.Read.All` with tight YAML scope (`users.root_folder`, `users.exclude_folders`, `users.max_users`) until `Sites.Selected` is proven on a tenant (P-6). The reader already enforces scope at the application level.

---

## 3. Consent types and who grants them

| Mode | Consent type | Who grants | When |
| --- | --- | --- | --- |
| **Delegated** | User consent (`Files.Read`) | The **user** signing in | At first sign-in (device code flow) |
| **App-only** | Admin consent (`Files.Read.All`) | **Tenant admin** (Global Admin / Application Admin) | Once, at app registration / consent grant |

**Admin consent steps (app-only):**
1. Register the app in Azure AD (App registrations → New registration → Accounts in this organizational directory only).
2. Add application permission: `Files.Read.All` (Microsoft Graph → Application permissions).
3. **Grant admin consent** for the tenant (requires Global Admin or Application Admin).
4. Upload certificate or create client secret.
5. Configure `auth.mode: app_only`, `cert_path`, and YAML scope in Data Boar config.

**No public client flows** for app-only. The app must be registered as a web app or daemon.

---

## 4. Least privilege checklist

- [ ] **Delegated:** Only `Files.Read` + `offline_access`. No client secret, no certificate.
- [ ] **App-only:** Only `Files.Read.All` (or `Sites.Selected` when available). No `Files.ReadWrite.All`.
- [ ] **YAML scope:** `users.root_folder` as narrow as possible; `exclude_folders` for sensitive paths; `max_depth` and `max_users` set.
- [ ] **Read-only only:** Config rejects any write permission (`Files.ReadWrite.All`, `Sites.Manage.All`, etc.).
- [ ] **Certificate > client secret** for app-only (rotation, revocation).
- [ ] **Review scope before each run** (delegated and app-only).
- [ ] **Token cache (delegated):** Optional; if enabled, store securely and set retention policy.

---

## 4. What Data Boar reads and never reads

| Reads (metadata findings) | Never reads / writes |
| --- | --- |
| File location (path, site, drive) | File **content** (text, binary) is never written to reports |
| Personal data type detected (CPF, email, health, etc.) | File **content** text is never stored in SQLite or reports |
| Sensitivity level (HIGH/MEDIUM/LOW) | File **identifiers, account names, links** to files |
| Count of findings per type | Any **label, tag, or modification** to the source file |
| Scan location, sensitivity, counts | **No notification** to users, employees, or file owners |
| | No artefact visible to the user in their OneDrive |

**Evidence:** findings are metadata-only. The temporary file copy is deleted after analysis. See [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md) §2 for full list.

---

## 5. Revoking access

| Mode | How to revoke |
| --- | --- |
| **Delegated** | Admin removes user consent for the app (Azure AD → Enterprise applications → Permissions → Remove). User revokes refresh token (My Account → Sign-ins → Revoke). |
| **App-only** | Admin removes admin consent for the app (Azure AD → Enterprise applications → Permissions → Remove admin consent). Remove or rotate the certificate. Remove the app registration if no longer needed. |

---

## 5. Data subject requests (LGPD art. 18 / GDPR arts. 15–22)

- Data Boar **does not answer** data subject requests, does not verify identity, and does not automate the answer.
- The tool can help **locate** where a data type was found within the scan scope (location, file path, data type).
- The **answer, deadlines, and legal assessment** belong to the **controller** (customer's privacy team).

---

## 6. Optional notice to employees (controller's decision)

Whether to inform employees, and how, is the **controller's decision**, taken with the DPO and legal. Data Boar does not recommend or require that employees be told about a scan.

**Optional templates** (controller may use, adapt, or ignore):

### 7.1 Acceptable use policy clause (optional)

> **[Organization]** may use automated tools, authorised by its IT and privacy teams, to inventory personal data stored in corporate accounts, within a defined scope and for a defined purpose. These tools work in read-only mode. The results are kept under the access rules of the [Organization]'s security policy, for the period set in [retention period]. The legal basis and the rules for employees' data are described in [policy or notice reference].

### 7.2 Short notice to employees (optional)

> **Template (optional, edit before use). Data inventory in Microsoft 365**
>
> [Organization] uses an automated tool, Data Boar, to build an inventory of personal data stored in [scope, for example: OneDrive accounts of the following teams]. The purpose is [purpose defined by the organization].
>
> The tool works in read-only mode through an application authorized by [Organization]'s Microsoft 365 administrator. It records findings as metadata (file location, type of data detected and sensitivity level) and does not keep copies of file contents. *[Use only after the customer has confirmed the record in its tenant:]* Access by the tool can be reviewed in [Organization]'s Microsoft 365 audit log.
>
> Legal basis, retention of the results and contact for questions: [defined by the organization].

### 7.3 FAQ for employees (optional)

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

---

## 7.4 Short notice for app-only scans (optional)

> **Template (optional, edit before use). Data inventory in Microsoft 365 (app-only)**
>
> [Organization] uses an automated tool, Data Boar, to build an inventory of personal data stored in [scope, for example: OneDrive accounts of the following teams]. The purpose is [purpose defined by the organization].
>
> The tool works in read-only mode through an application authorized by [Organization]'s Microsoft 365 administrator. It records findings as metadata (file location, type of data detected and sensitivity level) and does not keep copies of file contents.
>
> Legal basis, retention of the results and contact for questions: [defined by the organization].

**Do not** state that audit-log review is available until the customer has confirmed P-3 on its tenant.

---

## 8. Impact assessment: RIPD (LGPD art. 38) and DPIA (GDPR art. 35) — step by step

The steps below organise the evidence. The law sets the content (see [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md) §5). The order, the owners and the review cycle are a **method suggested** by Data Boar, not a legal requirement. The customer's DPO adapts it.

**Who leads:** the controller, with the DPO. The CISO provides the technical facts. Data Boar provides the configuration file, the findings report and, when enabled, the scan manifest.

1. **Describe the processing (LGPD art. 38; GDPR art. 35(7)(a)).** Purpose, accounts/folders in scope, personal data types the rules look for, sensitivity levels reported.
2. **Describe the collection method (LGPD art. 38).** Read-only delegated sign-in or app-only certificate; scan of the configured folder only; content not written to the report; temporary copies removed after analysis.
3. **Explain necessity and proportionality (GDPR art. 35(7)(b); LGPD art. 10 §1).** Why this scope answers the question; why a smaller scope does not; why each permission is needed.
4. **Identify risks to data subjects (GDPR art. 35(7)(c)).** E.g., data seen by reviewer, token stolen, result file kept too long, scope wider than purpose.
4. **Record measures (GDPR art. 35(7)(d); LGPD art. 38).** Narrow scope, read-only permissions, findings without content, revocation steps, storage/access rules for the report, retention period set by the customer.
5. **Record the DPO's advice (GDPR art. 35(2)).** The advice, the decision taken by the controller, and the reasons, in writing.
6. **Views of data subjects, where appropriate (GDPR art. 35(9)).** Decide whether to consult employees or their representatives, and record the decision.
7. **Approve, file and review.** The controller approves the document and stores it. Review when the scope, the permissions, the tool version or the purpose changes.

---

## 9. Pitch separation: Delivered vs Roadmap (CISO / DPO)

**Delivered today (pilot, delegated mode):**
- Proven only on a **personal OneDrive** test account (operator evidence 2026-11-18).
- Read-only, delegated, device code flow, `Files.Read` + `offline_access`.
- OneDrive folder scope only (`root_folder`, `include_names`, `max_depth`).
- Findings without content; no file modification; no user notification.
- **Not tested on a work tenant or SharePoint Online.**

**Roadmap (app-only, #2262): planned, not validated, no tenant.**
- App-only with certificate, `Files.Read.All` (default) or `Sites.Selected` (future).
- Admin consent; scheduled scans without interactive sign-in.
- Least privilege: `Sites.Selected` where tenant allows; certificate rotation/revocation; zero trust.
- Audit log record of app access (expected, **not confirmed** on a work tenant — P-3).
- **No work tenant validated.** All CI/acceptance tests use simulated Graph only. Proof items P-1 through P-11 remain not validated.

## Do not present the second as if it were the first.

---

## 10. Placeholders

Use placeholders in every document and ticket: `<APP_CLIENT_ID>`, `<TENANT_ID>`, `user@example.com`. Never paste real identifiers, tokens or codes.

---

## 11. Related documents

- [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md) — full governance text, RIPD/DPIA steps, templates, RIPD/DPIA steps, who to inform, data subject requests.
- [M365_GRAPH_CUSTOMER_PILOT.md](M365_GRAPH_CUSTOMER_PILOT.md) — pilot script for the customer's administrator.
- [M365_GRAPH_DELEGATED_RUNBOOK.md](M365_GRAPH_DELEGATED_RUNBOOK.md) — delegated operator steps.
- [M365_GRAPH_APP_ONLY_RUNBOOK.md](M365_GRAPH_APP_ONLY_RUNBOOK.md) — app-only operator steps (not tenant-validated).
- [M365_GRAPH_CUSTOMER_PILOT.md](M365_GRAPH_CUSTOMER_PILOT.md) — pilot script for the customer's administrator.
- [TECH_GUIDE.md](../TECH_GUIDE.md#microsoft-365-via-graph) — how the reader works and what is tested.
- [USAGE.md](../USAGE.md) — configuration keys, including the read-only scope rules.
- [pitch/PITCH_CISO.md](../pitch/PITCH_CISO.md#microsoft-365-discovery-without-an-agent) — CISO briefing.
- [pitch/PITCH_DPO.md](../pitch/PITCH_DPO.md#microsoft-365-responsibility-sits-with-the-controller) — DPO briefing.
- [pitch/PITCH_CISO.md](../pitch/PITCH_CISO.md) and [pitch/PITCH_DPO.md](../pitch/PITCH_DPO.md) — delivered vs roadmap separation.