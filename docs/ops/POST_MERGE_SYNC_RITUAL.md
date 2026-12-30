# Post-Merge Sync Ritual

O ritual obrigatório após qualquer merge no `main` (seja por `merge-green` ou operador) para garantir integridade e consistência entre espelhos:

1. **Sincronização**: `scripts/private-git-sync.ps1 -Push` (garante espelhamento GitLab/VeraCrypt).
2. **Integridade local**: `git fetch origin main && git pull --ff-only origin main` + `scripts/check-all.sh --enforced` (prova de integridade na head canônica atual).
3. **Reporte**: Registro no `docs/ops/AUDIT_MERGE_LOG.md` (data, PR mesclada, resultado do check-all).

---
*Assistant ritual*: ao usar `merge-green`, o agente deve disparar este ritual automaticamente.
