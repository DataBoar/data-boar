# PLAN — Metadata plane projection session UUID (#2456)

<!-- plans-hub-summary: Host-side MetadataProjection mirror (SDK trust.rs): canonical UUID session_id per column projection; scan session id stays internal on L3 audit scan_session_id. -->

**Status:** 🟢 Ready for PM PR (slice complete on branch; `Closes #2456`, `Closes #2458`)
**Issues:** [#2456](https://github.com/DataBoar/data-boar/issues/2456) (projection UUID), [#2458](https://github.com/DataBoar/data-boar/issues/2458) (L1/L3 pins 1.1.0)
**ADR:** [ADR-0003](../adr/ADR-0003-session-id-format.md) (session token shapes; internal scan id unchanged)
**SDK pin:** `ed5bb564ecb679a504810514c75ef65c01e7fe5d` — contract **1.1.0**

## Motivation

The metadata plane (`MetadataProjection` in data-boar-sdk) must carry a **session token** distinct from the host scan `session_id` (`core.session`, hex+timestamp). Correlation stays on the producer; the four-field envelope exposed to plugins uses a dedicated UUID per projection.

## Phases

| # | Item | Status |
| - | ---- | ------ |
| 1 | Bump L1/L3 pins to sdk#84 (`ed5bb564…`, `contract_version` 1.1.0) | ✅ |
| 2 | Producer tests against pinned schemas (L1 manifest, L3 rows) | ✅ |
| 3 | `core/sdk/metadata_projection.py` + unit tests (`test_metadata_projection.py`) | ✅ |
| 4 | L3 audit: `scan_session_id` + `metadata_plane_projections` (SDK envelope per column) | ✅ |
| 5 | `PLAN_PROJECTION_SESSION_UUID.md` + hub sync + PLANS_TODO row | ✅ |
| 6 | Issue close via PR (`Closes #2456`, `Closes #2458`) | ⬜ PM |

## Design notes

- **`build_metadata_projection`:** returns four SDK fields plus producer-only `scan_session_id`; use `sdk_envelope_fields()` before handing to plugins.
- **L3 JSON rows:** unchanged (schema L3 still has no top-level session); projection lives in stderr/audit JSON only.
- **`core/session.py::new_session_id()`:** not modified.

## Acceptance (#2456)

- [x] Projection `session_id` is canonical UUID (or other SDK session token), never the internal scan id
- [x] Tests prove inequality vs scan session id
- [x] L3 export audit lists per-column projections with distinct UUIDs
- [x] Plan file + `plans_hub_sync.py --write` + PLANS_TODO pointer

## Acceptance (#2458)

- [x] `docs/sdk/*pin.json` and schemas at **1.1.0** / `ed5bb564…`
- [x] `test_pin_offline_matches_schema_id` expects **1.1.0**
- [x] L1/L3 producer contract tests green against new pin