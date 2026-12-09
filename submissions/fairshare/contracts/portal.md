# Portal profile and data contract

The portal discovers the backend profile through `GET /api/config`. It is read-only in every recorded profile. The [live demonstration profile](#live-demonstration-profile) adds one writable route, and the inference-audit and compute pages add one each when a launcher mounts their backend; those two are outside this contract. This additive response leaves snapshot `0.1.0`, market `onegov-market/v1` and audit `onegov-confidential-audit/v1` unchanged. The configured gateway snapshot, recorded market result and recorded audit result are separate data sources.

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
- All pages of these profiles remain read-only. Private auditor lookup, erasure and signed market submission are outside this unauthenticated public-summary surface.

## Live demonstration profile

A launcher that owns a running session may mount it with `make_handler(..., live=session)` ([`python -m inferentienet.netcompute`](../netcompute-live/README.md)). Only then:

- `profile` is `live_demo` and `capabilities.live` and `capabilities.explorer` are present, each with `available: true`, `status: "available"`, its `page` (`/demo`, `/verkenner`), its `endpoint`, `data_mode: "live_demo"` and `execution: "secure_loopback_mock"`. They carry no `as_of_ms`: the values are current, not recorded. Without a session neither capability, page nor route exists, and every response of the other profiles is unchanged.
- This is the one profile with **one job path**: an open-class job is reserved and settled on the market ledger and proven on the audit ledger; a sealed-class job is proven on the audit ledger only. The two ledgers stay separate chains with separate genesis documents. Confidential financial settlement remains unavailable.

| Route | Answer |
|---|---|
| `GET /api/live/v1/state` | `schema_version` `netcompute-live/v1`, `execution`, `trusted_setup`, `as_of_ms`, `accepting`, `options` (organisations, classes with their `path`, tiers, tasks, and a note that the prompt is fixed; the prompt text is not served), `credits`, `chains` (profile, chain identifier, height, validator count per ledger), `audit` (circuit, cohort minimum, one row per organisation stream), `jobs` (latest twenty) |
| `GET /api/live/v1/jobs/<handle>` | One job: the nine steps `intake`, `routing`, `reservation`, `execution`, `receipt`, `settlement`, `registration`, `proof`, `finalized`, each with `status` (`pending`, `active`, `done`, `skipped`, `refused`, `failed`), `at_ms`, `facts` and `ledger` (`chain`, `height`, `kind`, or null). 404 for an unknown handle |
| `GET /api/live/v1/explorer` | Per ledger: profile, chain identifier, height, quorum, validators and the latest thirty blocks with height, time, hash, parent, transaction root, state root, signers and transactions (`index`, `kind`, `actor`, `bytes`, `fields`) |
| `POST /api/live/v1/jobs` | `202 {"handle"}`; `400 invalid_request`, `403 cross_origin_refused`, `413 request_too_large`, `415 unsupported_media_type`, `429 queue_full`, `503 not_accepting`, `502 live_backend_unavailable` |

Rules:

- The request is a JSON object with exactly `organisation`, `class`, `tier` and `task`, each a short string from the advertised choices. There is no free-text field; the prompt is fixed and synthetic. The `Origin` header must equal the portal's own loopback origin and the `Host` rule of every other route applies. Every other method and path keeps answering 405.
- `facts` and `fields` are closed lists of names with text values. The portal reduces every backend answer to the contract's names before serving it; an unknown name is dropped, an unexpected type becomes null and is shown as unknown, never as zero. A backend failure is answered with a fixed code and is not echoed.
- The step timeline is the submitter's view, held in memory by the launcher. It is not ledger data. The explorer shows exactly what the certified blocks contain; the audit ledger's transactions therefore name no job, attempt, class, task, usage or receipt.
- A handle is a per-session counter and not a credential. The profile is for a single presenter on loopback: anyone who can open the page can read every timeline of that session.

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

The audit page renders its recorded observation time and separates proof verification, permitted aggregate disclosure and organisation-scoped retention. It preserves large disclosed integer totals as decimal strings and the existing public-view restrictions. The demo's retention findings apply to managed confidential-audit vault/journal records. Native runtime receipts, replicas and unmanaged copies require their separate lifecycle; the opt-in blob ledger commits to an encrypted replica that the validators hold as a sidecar and delete at expiry; no ciphertext is written into a block, and the recorded audit demonstration does not enable it.

[Current architecture](../../../docs/integration/CURRENT_ARCHITECTURE.md) · [Dashboard guide](../dashboard/README.md) · [Snapshot schema](snapshot.schema.json)
