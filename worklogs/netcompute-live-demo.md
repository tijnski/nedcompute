# Worklog: NetCompute live demo

Branch `hackathon/netcompute-demo`, based on `hackathon/integration` at `b413677`. Draft PR against `hackathon/integration`. Not merged, not deployed, nothing submitted.

## Assignment

Owner's priority list of 9 December 2026, P0: one joint end-to-end demonstration; an interactive compute job from the front-end; a blockchain explorer with transactions and blocks; market, receipts and ZK audit connected. P1 items (encrypted blob ledger, post-quantum validator signatures, HELD provider adapter) are not part of this branch.

## What was added

| Path | Content |
|---|---|
| `tooling/inferentienet/netcompute/session.py` | `LiveSession`: four secure mock gateways, a market ledger and an audit ledger with four validator processes each, the registrar, vault and prover of every organisation, one job queue. Calls `state()`, `submit()`, `job()`, `explorer()` |
| `tooling/inferentienet/netcompute/__main__.py` | Launcher `python -m inferentienet.netcompute` with `--selftest` |
| `tooling/tests/test_netcompute_live.py` | Eight tests on the real path, no mocks beyond the mock inference backend |
| `submissions/fairshare/dashboard/live_view.py`, `live.js`, `test_live_view.py` | Pages `/demo` and `/verkenner`, closed projection of every backend answer, browser test |
| `submissions/fairshare/netcompute-live/README.md` | Guide, job path per data class, limits |

No existing module's behaviour was changed. The session composes `onchain_market.demo.provision`, `Operator`, `runtime.execute`, `seal_settlement`, `secure_runtime.cluster` and `confidential_audit.deploy.install` as they are.

## Design decisions

- **One job, existing rules.** An open class is bid, dispatched and settled on the market ledger by the existing state machine; the registry's audit sink registers the same attempt for the confidential audit. A sealed class goes through the gateway's own ingress and is registered by the same sink. The market genesis is provisioned with `sealed_classes`, so the market ledger itself refuses a sealed bid.
- **One price list.** Offers are published at `profile.base_price(site)`, the catalogue price that the governed audit tariff uses. The settled cost and the proven charge of a job are therefore equal, and the timeline checks it per job together with the receipt digest.
- **Ledger mirrors.** Request handlers never touch a validator connection. One scheduler thread drives the audit pipelines, copies new certified blocks into bounded mirrors and follows the jobs that wait for a proof. One worker thread runs jobs in order.
- **The timeline is not ledger data.** It is the submitter's local view. The explorer shows only what certified blocks contain, with a closed list of field names.
- **No free text.** The request has four fixed choices; the prompt is the existing synthetic message. The single writable route requires the portal's own loopback origin.

## Shared files changed: for the integrator and owners

| File | Owner | Change | Reason |
|---|---|---|---|
| `submissions/fairshare/dashboard/server.py`, `portal_shell.py`, `app.js`, `index.html`, `style.css` | Dashboard | Optional `live=` argument of `make_handler`; two pages, three read routes and one writable route exist only when a session is mounted; navigation entries for them | The interactive job and the explorer. Without `live` every response is byte-for-byte what it was; the existing portal tests pass unchanged |
| `submissions/fairshare/contracts/portal.md` | Integrator | New section "Live demonstration profile"; two sentences scoped to "recorded profiles" | The portal is no longer read-only in one, explicitly mounted profile |
| `README.md` | Evaluation and docs | One section, one table row, one sentence in the introduction | Pointer to the launcher |
| `tooling/scripts/qualify.sh` | Integrator | Two lines: the browser test of the live pages and the launcher selftest | So that the gate exercises the profile |

Not changed and left to their owners: `docs/integration/STATUS.md`, `CURRENT_ARCHITECTURE.md`, `EVIDENCE_INDEX.md`, `docs/team/DEMO.md`, the pitch deck, both workflow files.

## Open points

1. The market ledger holds every job in its 64 KiB canonical state: about 45 open-class jobs per session. The session refuses further ones before the cap. A real fix is pruning of settled jobs in the market state machine, which is a consensus change for its owner.
2. Intervals close one second after the first event so that a visitor sees a proof per job. This leaks activity timing by design of the demonstration; see review item M8 of the audit profile.
3. The quorum log can halt on a partially prepared block (review item H6 of the audit profile). The live profile inherits it on both ledgers. A restart of the launcher starts new ledgers.
4. Validator votes and ledger transactions are Ed25519 only in this branch.
5. GreenPT is not on the live job path. No paid inference was started for this work.
6. The request named an "on-chain encrypted blob ledger with 30-day retention". This branch does not add one. The confidential-audit design keeps expiring data off the ledger on purpose, because a ledger cannot delete. A consensus-level variant would have to keep only a commitment on the ledger and hold the encrypted blobs as prunable sidecars at the validators.

## Observed results

Filled in below from the runs on the final commit.
