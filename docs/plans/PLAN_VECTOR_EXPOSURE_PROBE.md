# PLAN: Vector exposure probe (pgvector embeddings)

<!-- plans-hub-summary: Opt-in, default-off probe for PII exposure in pgvector embeddings: V1 provenance flag, V2 canary nearest-neighbour probe with the customer's own model, V3 inversion spike measured only; evidence, never a clean claim. -->
<!-- plans-hub-related: PLAN_OUTBOUND_INTEGRATIONS_SIEM_ITSM_CHAT.md, PLAN_CONNECTOR_TIER_GATING.md -->

**Status:** In progress
**Date:** 2026-12-09
**Priority:** P1
**GitHub:** [#2488](https://github.com/DataBoar/data-boar/issues/2488) (ties #1734 and #2487)
**Epic PR:** one PR with #2487; plan tasks T19.2, T19.3, T19.4, T19.8.

## Goal

Test whether PII reaches or can be read from embedding columns. Today the RAG table detector (T1.5) scans the sibling text column and the `vector` column is skipped (T1.8); that stays the default.

## Slices

| Slice | Scope | Demo |
|---|---|---|
| V1 | Provenance flag: if the sibling text or source documents have PII findings, mark the vector table/column `derived from PII`. No vector math | yes |
| V2 | Canary probe: embed PII-shaped probes with the customer's model (stub in tests), nearest-neighbour query on the vector column, report similarity evidence | yes |
| V3 | Inversion attempt: documented spike with measured results, no product claim | later |

## Rules

- Opt-in config key, off by default; read-only DB role; bounded row sample and time budget.
- Endpoint of the model is customer-side; no embedding or probe leaves the customer estate.
- Output carries counts, row identifiers and similarity scores only, never PII values; a clean probe never means a clean vector.
- Open points with the partner: real `kb`/`memory` schema and the embedding model and dimension (plan questions P18, P19).
- Demo fixture: synthetic Postgres + pgvector (`kb`, `memory`), 100% synthetic data.
- Sidecar or plugin per the open-core boundary; check licensing before choosing the license.
