# Plan: password-protected Office and OpenDocument files (`file_passwords`)

<!-- plans-hub-summary: Read password-protected OOXML (msoffcrypto) and ODF (manifest-declared AES-256-CBC / Blowfish CFB, in memory) with file_scan.file_passwords; missing, wrong or unsupported encryption records scan_failures, never clean (#2459). -->

**Status:** Active
**Date:** 2026-12-12
**Priority:** H0 (P0 bug)
**Issue:** [#2459](https://github.com/DataBoar/data-boar/issues/2459)

## Problem

`docs/USAGE.md` promises that `file_scan.file_passwords` opens password-protected Office files. The filesystem connector did not decrypt them, and an encrypted ODF file (`.odt`, `.ods`, `.odp`) was read as an empty sample: a silent "clean" result for a file that may hold personal data.

## Scope and behaviour

- **OOXML** (`.docx`, `.pptx`, `.xlsx`, `.xlsm`, legacy `.xls`): `msoffcrypto-tool` (already a dependency).
- **ODF** (`.odt`, `.ods`, `.odp`): decryption of `content.xml` as declared per entry in `META-INF/manifest.xml` (ODF 1.2 part 3, packages encryption), with only `cryptography` and `defusedxml`:
  - start key: SHA-1 (default) or SHA-256 of the UTF-8 password;
  - key derivation: PBKDF2-HMAC-SHA1 (iteration count capped at 1,000,000);
  - cipher: AES-256-CBC (ODF 1.2 per-entry encryption) or Blowfish CFB (ODF 1.0/1.1);
  - checksum: `SHA1/1K` or `sha256-1k` over the first 1024 decrypted bytes (wrong password);
  - raw deflate inflated in memory with a fixed ceiling; XML parsed with `defusedxml`.
- Decrypted bytes never touch the disk.
- Failure states in `scan_failures`: `encrypted_no_password`, `wrong_password`, `decrypt_error` (unsupported encryption, unreadable package or manifest, size ceiling, corrupt content). Unsupported encryption is reported first, because a password would not help.

## Known limit (decision pending)

Recent LibreOffice releases (verified with 26.8) save with a password, by default, the **ODF 1.4 `encrypted-package`** (AES-256-GCM + Argon2id, whole package encrypted). This is **not** read: it records `decrypt_error` ("unsupported"), never clean. Supporting it needs a design decision (the package layout is not declared per entry in the manifest). Only `content.xml` is decrypted; headers and footers in `styles.xml` are not sampled.

## To-do

| # | To-do | Status |
| - | ----- | ------ |
| 1 | OOXML via `msoffcrypto` (`.docx`, `.pptx`, `.xlsx`, `.xlsm`, `.xls`) | ✅ Done |
| 2 | ODF AES-256-CBC and Blowfish CFB, in memory, real LibreOffice fixtures (`tests/fixtures/odf_encrypted/`) | ✅ Done |
| 3 | `scan_failures` for missing / wrong password and unsupported encryption (never clean) | ✅ Done |
| 4 | USAGE EN + pt-BR updated | ✅ Done |
| 5 | ODF 1.4 `encrypted-package` (AES-GCM + Argon2id) | ⬜ Pending (design decision) |

**Synced with:** [PLANS_TODO.md](PLANS_TODO.md) · [USAGE.md](../USAGE.md) · [USAGE.pt_BR.md](../USAGE.pt_BR.md)
