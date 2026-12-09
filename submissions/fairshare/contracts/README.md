# Shared contracts — version 0.1.0

These are **target interfaces**, frozen for the four parallel implementation assignments. They were written before the implementations; the modules have since been integrated, and the [current architecture](../../../docs/integration/CURRENT_ARCHITECTURE.md) describes what exists.

The integrator owns this directory. Agents propose changes in their own worklog rather than modifying these files independently.

| File | Purpose |
|---|---|
| `admission.md` | Pure scheduling/admission seam between agents 1 and 2 |
| `backend.md` | Provider execution, lifecycle, budgets and sanitised live evidence |
| `snapshot.schema.json` | Read-only dashboard response, JSON Schema Draft 2020-12 |
| `portal.md` | Additive portal discovery, profile availability and data interpretation |
| `fixtures/snapshot.mock.json` | Explicitly synthetic UI fixture, not runtime/test evidence |
| `evaluation.md` | Offered workload, attempts, terminal outcomes and denominator semantics |

## Common conventions

- JSON `schema_version` is `0.1.0`. Times are UTC ISO 8601 with `Z`; pure Python admission uses UTC Unix seconds for deterministic comparisons. Each adapter converts explicitly.
- Organisation IDs: `ministerie`, `uitvoering`, `provincie`, `gemeenten`. GreenPT provider ID: `greenpt-eu`.
- Service tiers retain Dutch starter IDs: `kritiek`, `interactief`, `batch`. Data classes: `openbaar`, `intern`, `vertrouwelijk`, `bijzonder`.
- `request_id` identifies a logical API request; `attempt_id` identifies one possible execution. Simulator `workload_id` identifies original offered work. A retry gets a new attempt ID, not new offered work.
- `execution_mode`: `mock` or `live`. A dashboard can aggregate both and labels the mode of every record. `fixture=true` is a separate flag and never counts as a run.
- `usage_source`: `estimated`, `provider_reported`, `unavailable`.
- `measurement_source`: `simulator`, `gateway_clock`, `provider_response`, `gpu_telemetry`. A clock duration does not imply GPU telemetry.
- Money is EUR, with an explicit tariff version and source. Unknown numeric values are `null`; zero is a measured/configured zero.
- Request states: `reserved`, `queued`, `running`, `completed`, `rejected`, `failed`, `cancelled`, `unknown`. A `failed` state is confirmed failure; an ambiguous outcome is `unknown`.
- Stable reasons: `accepted`, `policy_denied`, `unauthorized`, `invalid_request`, `deadline_expired`, `duplicate_attempt`, `capacity_exhausted`, `queue_full`, `local_protection`, `critical_reserve`, `fair_share_wait`, `budget_exhausted`, `provider_unavailable`, `provider_error`, `outcome_unknown`, `completed`, `cancelled`. A producer may give an explanatory message without inventing a new enum in its own branch.

An unchanged `attempt_id` must be idempotent for reservation and billing. The runtime can return the existing attempt state instead of performing another admission or execution. Never disclose or override an attempt owned by a different identity.

The starter's public Python functions and existing HTTP routes remain compatible. The new dashboard API is additive. No streaming contract is included in P0.
