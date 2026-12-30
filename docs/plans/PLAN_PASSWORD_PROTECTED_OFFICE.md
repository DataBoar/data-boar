# Plan: password-protected Office and OpenDocument files (`file_passwords`)

<!-- plans-hub-summary: Read password-protected OOXML (msoffcrypto); ODF 1.4 encrypted-package (AES-256-GCM + Argon2id) is decrypted in memory; older ODF variants record scan_failures with decrypt_error, never clean. -->

**Status:** Active
**Date:** 2026-12-13
**Priority:** H0 (P0 bug)
**Issue:** [#2459](https://github.com/DataBoar/data-boar/issues/2459), [#2513](https://github.com/DataBoar/data-boar/issues/2513)

## Problem

`docs/USAGE.md` promises that `file_scan.file_passwords` opens password-protected Office files. The filesystem connector did not decrypt them, and an encrypted ODF file (`.odt`, `.ods`, `.odp`) was read as an empty sample: a silent "clean" result for a file that may hold personal data.

## Scope and behaviour

- **OOXML** (`.docx`, `.pptx`, `.xlsx`, `.xlsm`, legacy `.xls`): `msoffcrypto-tool` (already a dependency).
- **ODF 1.4 `encrypted-package`** (`.odt`, `.ods`, `.odp`): **decrypted in memory** when the correct password is supplied in `file_passwords`. Uses AES-256-GCM + Argon2id (LibreOffice 24.8+ default). Decrypted bytes never touch the disk. Wrong/missing password, unsupported algorithm, KDF parameters out of bounds, oversized entry, corrupt file → `decrypt_error` in `scan_failures`.
- **ODF 1.2/1.1 per-entry encryption** (AES-256-CBC / Blowfish CFB): **NOT decrypted**. Records `decrypt_error` (unsupported encryption), never a clean result.
- Decrypted bytes never touch the disk.
- Failure states in `scan_failures`: `encrypted_no_password`, `wrong_password` (for OOXML), `decrypt_error` (unsupported encryption, unreadable package or manifest, size ceiling, corrupt content, KDF parameter bounds).

## To-do

| # | To-do | Status |
| - | ----- | ------ |
| 1 | OOXML via `msoffcrypto` (`.docx`, `.pptx`, `.xlsx`, `.xlsm`, `.xls`) | ✅ Done |
| 2 | ODF 1.4 `encrypted-package` decryption in memory (AES-256-GCM + Argon2id) | ✅ Done |
| 3 | Older ODF variants (1.2/1.1) record `decrypt_error` | ✅ Done |
| 4 | `scan_failures` for missing / wrong password (OOXML + ODF 1.4) and unsupported encryption (ODF 1.2/1.1) — never clean | ✅ Done |
| 5 | USAGE EN + pt-BR updated | ✅ Done |

**Synced with:** [PLANS_TODO.md](PLANS_TODO.md) · [USAGE.md](../USAGE.md) · [USAGE.pt_BR.md](../USAGE.pt_BR.md)