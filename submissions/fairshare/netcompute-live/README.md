# NetCompute live profile

One interactive demonstration in which a visitor submits a synthetic compute job from the portal and follows it through the whole system: routing, market reservation, execution, signed receipt, settlement, encrypted audit registration, zero-knowledge proof and finalization. A second page shows the blocks and transactions of both ledgers.

It joins the three existing profiles (federated gateways, compute market, confidential audit) into one job path. It adds no new protocol: every step is performed by the existing modules, unchanged.

**Everything is synthetic and local.** Mock inference, one fixed synthetic prompt, fictional credits, a single-party development trusted setup, and gateways, validators, registrar and prover on one host. It is a prototype for demonstration, not a production service, and it makes no legal or anonymization claim.

## Start

```bash
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m inferentienet.netcompute
```

The command builds the pinned prover (Go 1.26.8 or newer on `PATH`), prepares the circuit, starts four secure mock gateways and two ledgers with four validator processes each, and opens `http://127.0.0.1:<port>/demo`. The first start takes about 25 seconds on the development machine (M3 Pro), most of it the 64-row circuit setup. Pass `--artifacts <directory>` to keep and reuse the setup, about 110 MB; later starts then take a few seconds. Stop any other demo first.

| Option | Meaning |
|---|---|
| `--artifacts DIR` | Reuse development setup artifacts between starts |
| `--rows N` | Batch capacity of the circuit (default 64; 8 gives a setup of a few seconds) |
| `--port N` | Fixed loopback port |
| `--no-browser` | Do not open a browser |
| `--selftest` | Run one job of each path, print both timelines and exit non-zero on failure |

```bash
.venv-secure/bin/python -m inferentienet.netcompute --selftest --rows 8
```

## What a visitor does

On **Live demo** (`/demo`) the visitor chooses an organisation, a data class, a priority and a task, and submits. The request body is fixed: the visitor cannot enter text, so no real data can be entered. The page states this and does not show the prompt text. The page then follows that job step by step and shows where each step is anchored. **Verkenner** (`/verkenner`) lists the latest blocks of both ledgers with their transactions, validator signatures and hashes.

The data class decides the path:

| Step | Open class (`openbaar`, `intern`) | Sealed class (`vertrouwelijk`, `bijzonder`) |
|---|---|---|
| Routing | Chosen by the market rules from signed capacity offers, under the fair-share policy | Chosen by the organisation's own gateway under the same policy |
| Reservation | `bid` transaction on the market ledger; credits held in escrow | Skipped: a sealed class never becomes a per-job transaction. The market ledger itself refuses it |
| Execution | Dispatched through the secure gateways, locally or at a peer over hybrid mTLS (mock inference) | The same gateways and the same checks |
| Receipt | Hybrid Ed25519 + ML-DSA-65 receipt of the executing gateway, verified | The same |
| Settlement | `settle` transaction: cost debited, remainder of the escrow refunded, provider credited | Skipped: confidential financial settlement is not available in this prototype |
| Audit registration | Private record, encrypted, kept for at most 720 hours | The same |
| Proof | Groth16 proof over the organisation's interval | The same |
| Finalization | `batch` transaction on the audit ledger, verified by all four validators before they vote | The same |

A request that the policy refuses (for example `bijzonder` with the task `analyse`) is not executed. It is still registered and proven as a refused attempt.

## One job, two ledgers

For an open class the two ledgers describe the same job independently, and the timeline checks that they agree:

- `charge_matches_market`: the charge in the private audit record, computed from the governed audit tariff, equals the cost settled on the market ledger. Both use the same catalogue price list.
- `matches_market_settlement`: the SHA-256 of the receipt stored inside the encrypted audit record equals the `native_receipt` named by the market's `settle` transaction.

What each ledger holds differs on purpose, and the explorer shows it:

| | Market ledger (`onegov-market/v1`) | Audit ledger (`onegov-audit/v1`) |
|---|---|---|
| Per job | Job reference, class, tier, task, token estimates, site, units, cost, receipt digest | Nothing |
| Per organisation and interval | – | Blinded source commitment with the registrar's hybrid attestation, hiding commitments to batch and running totals, one gap bit, the proof; the digest, fixed size and expiry of the encrypted replica |
| Aggregates | Balances | Cumulative totals, only after a disclosure that meets the cohort rule (five attempts by default) |

The step timeline on the demo page is the submitter's own view, kept in memory by the launcher. It is not on any ledger. The organisation's auditor can inspect the same attempt through the existing organisation-scoped audit API while the private record exists.

## Limits of this profile

- **About 45 open-class jobs per session.** The market ledger keeps every job in its consensus state, which the canonical encoding caps at 64 KiB. The session refuses further open-class jobs with `market_ledger_capacity_reached` before the cap; sealed-class jobs continue. A restart begins a new ledger. The audit ledger's state does not grow with the number of jobs.
- **Intervals close one second after the first event**, so a visitor sees a proof per job. On a real network that timing would reveal when work arrived; a fixed cadence exists as an option in the audit profile and is not used here.
- **One sequencer, no view change.** Both ledgers are the existing simplified quorum log: four local validator processes, three signatures needed, a single sequencer.
- **Signatures are hybrid; the proofs are not.** In this profile every validator vote and every transaction on both ledgers carries an Ed25519 and an ML-DSA-65 signature, as the gateway receipts, the registrar's attestations and the gateway transport already did. Neither ledger accepts a classical signature. The Groth16 proofs rest on pairing assumptions and are not post-quantum. See the [ledger signature option](../onchain-market/README.md#hybrid-signatures-on-the-ledger-opt-in).
- **No external provider on the job path.** GreenPT stays out of the live path; its bounded smoke test remains [recorded evidence](../runtime/evidence). No paid inference is started.
- **The private record stays off the ledger.** The encrypted record lives in the organisation's vault and is deleted after at most 30 days; the ledger keeps commitments and proofs. A ledger cannot delete, so nothing that must expire is written to it. In this profile the audit ledger additionally commits to an encrypted, fixed-size replica of each finalized interval's records, which the four validators hold as a sidecar and delete at its expiry; the last step of a job shows how many validators hold it. The validators have ciphertext only, and each replica takes about half a megabyte per validator with the 64-row circuit. See the [blob ledger](../zk-audit/BLOB_LEDGER.md).
- The one writable endpoint accepts a request only from the portal's own loopback origin, with four fixed choices. The session holds at most eight queued jobs and five hundred in total.

## Interface

`inferentienet.netcompute.session.LiveSession` exposes four calls; the portal serves them under `/api/live/v1/` and reduces every answer to the closed `netcompute-live/v1` shape described in the [portal contract](../contracts/portal.md#live-demonstration-profile).

| Call | Portal route | Answer |
|---|---|---|
| `state()` | `GET /api/live/v1/state` | Choices, credit balances, both ledger heads, audit streams, the latest twenty jobs |
| `submit(request)` | `POST /api/live/v1/jobs` | `202` with a handle, or `400 invalid_request`, `429 queue_full`, `503 not_accepting` |
| `job(handle)` | `GET /api/live/v1/jobs/<handle>` | Nine steps with status, time, facts from a closed list and the ledger anchor |
| `explorer()` | `GET /api/live/v1/explorer` | The latest thirty blocks of each ledger with a closed list of transaction fields |

## Tests

`tooling/tests/test_netcompute_live.py` runs the whole path for real on loopback: both job paths, a policy refusal, request validation and backpressure, the capacity refusal, the agreement of the explorer with the certified history of each ledger, the absence of job data on the audit ledger, and the portal routes including the same-origin rule. `submissions/fairshare/dashboard/test_live_view.py` checks the two pages in a browser.
