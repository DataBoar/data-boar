# PLAN: Outbound integrations (SIEM/alert push, Slack, ITSM)

<!-- plans-hub-summary: Outbound track for a partner POC: generic authenticated webhook/API push with templated JSON payload (S1), Slack notification (S2), Jira/ServiceNow incident (S3); extends findings_push.py, never carries PII values. -->
<!-- plans-hub-related: PLAN_VECTOR_EXPOSURE_PROBE.md, PLAN_CONNECTOR_TIER_GATING.md -->

**Status:** In progress
**Date:** 2026-12-09
**Priority:** P1
**GitHub:** [#2487](https://github.com/DataBoar/data-boar/issues/2487) (extends #2397 and #1658; Signal #1490 and WhatsApp #1577 are out of scope)
**Epic PR:** one PR with #2488 (`PLAN_VECTOR_EXPOSURE_PROBE.md`); plan tasks T19.1, T19.6, T19.7.

## Goal

Deliver findings from Data Boar into a partner alerting, ITSM and chat flow (POC: enterprise partner, Cortex-like platform).

## Starting point

`core/findings_push.py` already has the `webhook` and `splunk_hec` channels (retry, redacted destination, pinned-IP connection). Splunk HEC stays as is.

## Slices

| Slice | Scope | Demo |
|---|---|---|
| S1 | Generic HTTPS channel: bearer token from env, templated JSON mapping per consumer, retries, redaction, private-endpoint posture | yes |
| S2 | Slack notification on scan complete and new high-risk finding; counts and resource identifiers only | later |
| S3 | Jira REST and ServiceNow Table API incident, risk-based priority, dedupe by stable finding id; create or link only, no workflow | later |

## Rules

- No PII value in any outbound payload or log (test required).
- Tier gating per `PLAN_CONNECTOR_TIER_GATING.md`.
- S1 acceptance: contract test against a local mock endpoint; sample payload in USAGE and TECH_GUIDE (EN and pt-BR).
- Evidence, not legal conclusion.
