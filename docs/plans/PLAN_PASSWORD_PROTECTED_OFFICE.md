# Plan: password-protected Office and OpenDocument files (`file_passwords`)

<!-- plans-hub-summary: Read password-protected OOXML (msoffcrypto); ODF is NOT decrypted — encrypted ODF records scan_failures with decrypt_error, never clean. -->

**Status:** Active
**Date:** 2026-12-13
**Priority:** H0 (P0 bug)
**Issue:** [#2459](https://github.com/DataBoar/data-boar/issues/2459)

## Problem

`docs/USAGE.md` promises that `file_scan.file_passwords` opens password-protected Office files. The filesystem connector did not decrypt them, and an encrypted ODF file (`.odt`, `.ods`, `.odp`) was read as an empty sample: a silent "clean" result for a file that may hold personal data.

## Scope and behaviour

- **OOXML** (`.docx`, `.pptx`, `.xlsx`, `.xlsm`, legacy `.xls`): `msoffcrypto-tool` (already a dependency).
- **ODF** (`.odt`, `.ods`, `.odp`): **NOT decrypted**. Any encrypted ODF file records a scan failure with reason `decrypt_error` (unsupported encryption), never a clean result. This applies to all ODF encryption variants (ODF 1.2 per-entry AES-256-CBC / Blowfish CFB, and ODF 1.4 `encrypted-package` AES-256-GCM + Argon2id).
- Decrypted bytes never touch the disk.
- Failure states in `scan_failures`: `encrypted_no_password`, `wrong_password` (for OOXML), `decrypt_error` (unsupported encryption, unreadable package or manifest, size ceiling, corrupt content).

## Known limit

ODF decryption was implemented but later removed (see #2459 follow-up). Supporting ODF 1.4 `encrypted-package` needs a design decision (the package layout is not declared per entry in the manifest). The decision was to fail-closed for all encrypted ODF rather than partially support older variants.

## To-do

| # | To-do | Status |
| - | ----- | ------ |
| 1 | OOXML via `msoffcrypto` (`.docx`, `.pptx`, `.xlsx`, `.xlsm`, `.xls`) | ✅ Done |
| 2 | ODF decryption removed; encrypted ODF records `decrypt_error` | ✅ Done |
| 3 | `scan_failures` for missing / wrong password (OOXML) and unsupported encryption (ODF) — never clean | ✅ Done |
| 4 | USAGE EN + pt-BR updated | ✅ Done |

**Synced with:** [PLANS_TODO.md](PLANS_TODO.md) · [USAGE.md](../USAGE.md) · [USAGE.pt_BR.md](../USAGE.pt_BR.md)