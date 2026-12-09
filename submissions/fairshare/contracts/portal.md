# Portal profile and data contract

The read-only portal discovers the backend profile through `GET /api/config`. This additive response leaves snapshot `0.1.0`, market `onegov-market/v1` and audit `onegov-confidential-audit/v1` unchanged. The configured gateway snapshot, recorded market result and recorded audit result are separate data sources.

## Discovery

The response contains `source`, `profile` and `capabilities`. `source` retains `fixture` or `runtime`. `profile` is derived from the supplied summary inputs:

| Profile | Supplied summaries |
|---|---|
| `federation` | Neither market nor confidential audit |
| `market` | Market only |
| `confidential_audit` | Confidential audit only |
| `combined` | Both summaries, still separate ledger profiles |

Both `capabilities.market` and `capabilities.audit` are always present. Each entry contains:

| Field | Meaning |
|---|---|
| `available` | True only when a configured summary passes its closed-shape validation |
| `status` | `available`, `not_configured` or `error` |
| `page` | Fixed `/markt` or `/audit` |
| `endpoint` | Fixed `/api/market/v1` or `/api/audit/v1` |
| `data_mode` | `recorded_demo`; never a live runtime indicator |
| `as_of_ms` | Original recorded summary timestamp; null when unavailable |
| `execution` | `secure_loopback_mock` for a valid available summary, otherwise null |

The audit entry additionally contains `retention_clock`: `injected_demo` for an available summary, otherwise null. This labels the demo's forward jump of its retention clock; it does not change the ledger's wallclock timestamps.

The profile identifies which inputs were supplied, even if a supplied summary is invalid. The capability status determines whether its data may be displayed. An absent module retains HTTP 404 on its page/API. An invalid configured summary returns HTTP 502 with a fixed message; neither its fields nor its error input are echoed. The main navigation links only available modules. The overview explains an unavailable capability without assigning zero balances or proof totals.

## Source and rendering rules

- Gateway metadata is refreshed through `/api/snapshot`. Snapshot availability, each provider observation and their age determine current-status labels.
- The snapshot's `source` does not identify every attempt's execution mode. Non-fixture aggregate data uses neutral runtime provenance. Individual attempts retain their own execution mode, state, measurement source and usage source. A configured live attempt is not a completed provider response.
- Market and audit values are loaded only from their advertised summary endpoints. Their original `as_of_ms` remains fixed when the gateway snapshot refreshes. An unavailable/failed summary must not be presented as a successful run or replaced by example data.
- Native runtime receipts/checkpoints are distinct from market certification and confidential Groth16 proofs. Market credits are fictional internal accounting units, separate from runtime EUR fields. Do not infer settlement balances from token or cost rows.
- `combined` means that two separately recorded profiles are mounted. It does not establish one shared ledger, one job path, confidential financial settlement or a live combined runtime.
- All pages remain read-only. Private auditor lookup, erasure and signed market submission are outside this unauthenticated public-summary surface.

## Capacity and routing semantics

The shared snapshot fields retain their producer's meaning:

| Field | Meaning in the runtime producer |
|---|---|
| `reserved_work_units` | Outstanding active reservations |
| `borrowed_work_units` | The active reserved work admitted through borrowing |
| `served_work_units` | Work completed during the accounting window |

Borrowed active reservations are part of reserved work, not an additional amount of completed work. Completed work must not be stacked with borrowed reservations or labelled as work delivered from an own share. Missing numeric values remain unknown.

Routing decisions describe chosen, excluded or refused routes. A chosen local destination does not establish completed execution; completion is recorded in the corresponding attempt state. Network labels therefore describe route choice, while execution outcomes remain in the attempt counts and records.

## Audit scope

The audit page renders its recorded observation time and separates proof verification, permitted aggregate disclosure and organisation-scoped retention. It preserves large disclosed integer totals as decimal strings and the existing public-view restrictions. The demo's retention findings apply to managed confidential-audit vault/journal records. Native runtime receipts, replicas and unmanaged copies require their separate lifecycle; on-chain encrypted job blobs are not implemented.

[Current architecture](../../../docs/integration/CURRENT_ARCHITECTURE.md) · [Dashboard guide](../dashboard/README.md) · [Snapshot schema](snapshot.schema.json)
