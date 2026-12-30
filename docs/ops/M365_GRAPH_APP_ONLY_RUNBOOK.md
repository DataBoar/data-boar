# Microsoft Graph reader, app-only mode: operator runbook (English)

**Português (Brasil):** [M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md](M365_GRAPH_APP_ONLY_RUNBOOK.pt_BR.md)

**Issue:** [#2262](https://github.com/DataBoar/data-boar/issues/2262) (app-only / client credentials). Epic [#2206](https://github.com/DataBoar/data-boar/issues/2206).

**Status:** **Implemented in the product, not validated against any work tenant.** Automated tests use a simulated Graph only. Proof items P-1 through P-11 in [T8.4 design](../desenho/T8.4.md) remain **not validated**. Do not claim that a production tenant scan works until the customer completes its own proof.

**Governance:** customer roles, legal basis, scope, audit log expectations and optional employee notice templates: [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md) (section on app-only).

---

## 1. What the reader does (app-only)

- Type `sharepoint_online`, read-only, **Enterprise** tier.
- **No human sign-in.** The customer's Entra app uses a **certificate** (no client secret). The reader obtains an access token with the OAuth 2.0 client credentials flow and a signed JWT assertion (PS256).
- `drive: users` — the reader walks OneDrive for each user in a **fixed list** or the **direct members** of a group (nested groups are not expanded).
- `Files.Read.All` gives the token technical read access to every OneDrive in the tenant. The **reader** restricts work to `users.root_folder`, `users.exclude_folders`, `include_names`, `max_depth` and `users.max_users`.
- Tokens live **in memory only** for the run. There is **no** refresh token and **no** `auth.token_cache_path`.
- Scheduled runs, the API and the dashboard may start a scan **without** a terminal (unlike delegated mode).
- Findings use paths such as `onedrive:users/<user-object-guid>/...` (no UPN, e-mail or display name in findings, failures or logs).

## 2. Register the application (customer administrator)

Do this in the Microsoft Entra admin center (App registrations). Never copy tenant IDs, client IDs, certificates or keys into the repository or a public ticket.

1. **Supported account types:** accounts in the customer's organization only (single tenant).
2. **Authentication:** upload the **public** certificate. Do **not** create a client secret (certificate-only in this release).
3. **API permissions (application, not delegated):**
   - `Files.Read.All` — read files in OneDrives the app can reach (the reader still limits scope in YAML).
   - `GroupMember.ReadBasic.All` — **only if** `users.source: group`.
   - `User.Read.All` — **only if** `users.include_disabled: false` (to read `accountEnabled` without scanning disabled accounts).
4. **Admin consent** for the application permissions.
5. Note `<APP_CLIENT_ID>` and `<TENANT_ID>` (tenant GUID) in private operator notes only.

`Sites.Selected` may offer tighter Microsoft-side limits later; it is **not** validated for OneDrive in this release. See [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md).

## 3. Generate and store the certificate (operator)

Generate a key pair **outside the repository**. Example (3072-bit RSA):

```bash
openssl genrsa -out app-key.pem 3072
openssl req -new -x509 -key app-key.pem -out app-cert.pem -days 825 \
  -subj "/CN=DataBoar M365 reader"
chmod 600 app-key.pem
chmod 644 app-cert.pem
```

- Store `app-key.pem` at mode **0600**, owned by the scanning OS user, in a directory outside any Git tree (for example `/etc/databoar/m365/`, mode **0700**).
- Upload **only** `app-cert.pem` to Entra. Never put the private key in YAML, logs, findings or reports.
- Compute SHA-256 of the DER certificate and set `auth.credential.certificate_sha256` to the 64-character hex digest (see [USAGE.md](../USAGE.md)).

If the private key is encrypted, set `auth.credential.private_key_passphrase_from_env` to the name of an environment variable; the passphrase is read at runtime and not stored in config.

## 4. Configuration (outside the repository)

Create a YAML file outside the repository. **Every key is required**; missing keys fail with `config_error` naming the key. Full key reference: [USAGE.md](../USAGE.md).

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

For `users.source: list`, replace `group_id` with `user_ids: [<GUID>, ...]` (object IDs only, not UPN or e-mail).

**Host approval:** with `DATA_BOAR_CREDENTIAL_STRICT=1`, `login.microsoftonline.com` and `graph.microsoft.com` must appear in `DATA_BOAR_CREDENTIAL_ALLOWED_HOSTS` (same rules as delegated mode).

## 5. Run and schedule

```bash
uv run python main.py --config /path/to/m365-app-only.yaml
```

The same command form works in cron, systemd or a container entrypoint. There is no device code step.

## 6. Certificate rotation and revocation

**Rotation:** generate a new key pair, upload the new public certificate to Entra, update paths and `certificate_sha256` in the YAML, run a test scan, then remove the old certificate from Entra.

**Revocation:** remove admin consent for the app, delete the app registration, or remove the certificate from Entra. Delete local `app-key.pem` when decommissioning.

## 7. Audit log (not proven yet)

Microsoft 365 is **expected** to record app-only file access in the tenant audit log. Data Boar has **not** confirmed this on a customer tenant (proof P-3 in [T8.4 design](../desenho/T8.4.md)). The reader sends an identifying `User-Agent` and does not add headers to disguise traffic. After P-3 is confirmed, the optional notice text in [M365_GRAPH_GOVERNANCE.md](M365_GRAPH_GOVERNANCE.md) may mention the audit log.

## 8. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `config_error` citing a key | Missing or invalid YAML key; see [USAGE.md](../USAGE.md). |
| `config_error` on private key path | File not 0600, wrong owner, inside a Git repo, or bad passphrase env. |
| `auth_failed` on token | Wrong tenant, client ID, certificate mismatch, or clock skew. |
| `permission_denied` for one user | Missing permission or no OneDrive for that user (counted as `no_drive`). |
| Group larger than `max_users` | Raise `max_users` or narrow the group in Entra before scanning. |