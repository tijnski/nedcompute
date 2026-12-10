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
4. Validator votes and ledger transactions are Ed25519 only on the `hackathon/netcompute-demo` branch. The stacked branch `hackathon/netcompute-pq-votes` makes both hybrid as a genesis option and turns it on for the live profile.
5. GreenPT is not on the live job path. No paid inference was started for this work.
6. The request named an "on-chain encrypted blob ledger with 30-day retention". The `hackathon/netcompute-demo` branch does not add one. The stacked branch `hackathon/netcompute-blob-ledger` adds it as a genesis option in the form the constraint allows: the ledger commits to digest, fixed size and expiry; the validators hold the ciphertext as a sidecar they delete at the expiry; the key stays in the organisation's vault. See `submissions/fairshare/zk-audit/BLOB_LEDGER.md`.

## Observed results

`tooling/scripts/qualify.sh` from a clean detached worktree of `d9fc4b3e45909b8bb111ca7e6127a31720793542`, exit status 0, on 9 December 2026 on an Apple M3 Pro with Python 3.15.2, Go 1.26.8 (selected by the module toolchain), OpenSSL 3.5.7 and Chromium 158. That commit holds all code and documents of this branch; the commit after it only adds this record.

| Stage | Observed |
|---|---|
| Ruff on `tooling`, curated static checks on `submissions` | All checks passed |
| Go module: `gofmt`, `go vet`, `go mod verify` | Clean |
| Gitleaks | 105 commits scanned, no leaks |
| `pip-audit` | No known vulnerabilities found |
| Python tests | 483 passed, 0 skipped (475 on the base plus 8 in `test_netcompute_live.py`) |
| Trust tests | 22 passed |
| Scenario replay | Reproduced byte for byte |
| Browser checks: dashboard, portal UI, security, audit, **live pages**, evaluation | All passed; live pages: axe-core 0 violations in 14 scans of 7 states at 1440 and 390 px |
| Confidential-audit demonstration and independent verifier | "Verified 7 certified blocks and 3 proofs" |
| Live profile selftest | "both job paths finished with a verified proof" |

Further runs on the same code, outside the gate:

- All 128 combinations of organisation, class, tier and task in one session of the 8-row circuit: 128 finished in 10.2 s; 56 sealed-class jobs completed, 8 refused by policy and audited, 41 open-class jobs completed with matching market cost, audit charge and receipt digest, and the remaining 23 open-class jobs refused with `market_ledger_capacity_reached` at the earlier budget of 58,000 bytes. No job failed. The budget is now 63,000 bytes.
- The 64-row circuit in a browser against the real session: an open-class, a sealed-class and a policy-refused job each finished in 2.2 to 2.6 s from the click, with a proof time of about 0.9 to 1.0 s.
- Without a live session, 110 responses of the portal (ten configurations of `/api/config`, the market and audit pages and APIs, 404 and 405 on the new routes) were identical in status, headers and body to the base.
- The launcher leaves no process and no scratch directory behind after `SIGTERM`.

Not run: the hosted `validate` workflow and the Google Cloud workflow. No workflow file was changed. Python 3.15.3 named in the quickstart was not obtainable here; 3.15.2 was used.

Trial merges, local only: PR #5 (`hackathon/mock-validator-roster`) merges cleanly into this branch. PR #6 (`hackathon/physical-gpu-runtime`) conflicts in `dashboard/portal_shell.py`, `dashboard/server.py` and `dashboard/style.css`.

## 10 December 2026, morning: measured settlement for the auction's real answers

Owner's instruction: the real answers were charged by an estimate and their receipts did not show that a GPU worker did the work; make that real.

- New `tooling/inferentienet/netcompute/meter.py` (a signing meter on the engine's host) and `tooling/tests/test_netcompute_meter.py`.
- Changed `netcompute/engine.py`, `auction.py`, `api.py`; the auction page (`dashboard/auction_view.py`, `auction.js`, `test_auction_view.py`) shows per job whether it was settled on measured tokens.
- **Integrator note, files of the block-driven market (#14):** `block_market/state.py` gets an optional meter roster in genesis and a second usage source for settlements (`worker_metered_v1`), verified by every validator; `block_market/service.py` puts a verified meter count in the place of the estimate and shows the usage source in a job's status; `block_market/__main__.py` passes the roster into a new enrollment. Nothing changes for a market without meters.
- Remaining mock or unknown: the credits, the four organisations and their sites; the meter's key is not hardware-bound; the token count is the engine's own report. Decisions and observed results are in `docs/integration/RELEASE_CANDIDATE.md` (fourth follow-up).

## 10 December 2026, morning: real post-quantum evidence on the security page

Owner's instruction: the "Cryptografisch bewijs" section showed three unavailable cards and zero checkpoints; it has to be tested and working on real post-quantum cryptography.

- `netcompute/session.py`: a three-of-four hybrid checkpoint of the runtime's receipt log after every accepted receipt.
- New `tooling/scripts/record_security_evidence.py` and `tooling/tests/test_security_evidence_record.py`: records the existing demonstrations of the hybrid profile (Agent 6's `post_quantum` package, unchanged) and test results in the layout the dashboard's `security_view.py` (unchanged) accepts.
- `netcompute/__main__.py` and `huggingface-chat/ops/serve-network.py`: option `--security-evidence-dir`.
- Remaining limits are in `docs/integration/RELEASE_CANDIDATE.md` (fifth follow-up).
- **Integrator note, `tooling/inferentienet/runtime_admission.py` (starter runtime):** new method `ReceiverRuntime.widen`, additive; nothing calls it except the auction with a demonstration engine.
- **Integrator note, `submissions/fairshare/dashboard/server.py` (portal backend):** `make_handler(..., hidden=())` and `without_sections`: a deployment may ship named sections of the page hidden. Default unchanged. Used on the demo host for the network map, at the owner's request.
- GreenPT EU in the live profile (owner's key, cap and assurances, 10 December): `netcompute/session.py` and `__main__.py` start the gateways with the existing adapter of the runtime workstream (#2, unchanged) and can send its one fixed synthetic question; `tooling/tests/test_netcompute_cloud.py` uses a transport double only.
- **Integrator note, `submissions/fairshare/dashboard/index.html` (portal UI):** three sentences on the home page no longer say that the chat's answers are simulated or that the capacity page holds a scenario comparison; with a demonstration engine the first is untrue, and the demo host leaves the comparison out. The new wording holds with and without an engine.

## 10 December 2026: the remaining pull requests, at the owner's request

- #19 was already contained. #21 (German worker profile) merged without conflict.
- #22 (chat speed and compute controls, compact receipt) was written without being built or run. Merged with these repairs, each in the merge commit: one conflict in `netcompute/api.py` (the chat sentences for refusals kept, with the pull request's own `chat` flag); a syntax error in its test (`True",`); an over-long line in `block_market/service.py`; an inline style on the new transaction page that the portal's content policy refuses. Its compact chat receipt said "Demo-engine buiten EU" for every engine and dropped the measured count: it now names the engine and its own location, the measured tokens when a meter signed them, and what the charge was based on. A test for the transaction page was added.
- #22 received a further commit (data-class selector) during the merge; merged as well, conflicts in the compact receipt and its test resolved keeping both sides. The Chat UI was rebuilt on the demo host with the merged patch and replaced the running one after a check on a side port.

## 10 December 2026, late morning: chat controls corrected, the site in its own words, the owner's logo

Owner's instructions: the #22 chat panel closed when a slider was pressed and its speed slider did not work correctly with the model selection; remove the Models entry from the chat menu; do not use words like "fictief" on the site or the chat; use the supplied logo files.

- `submissions/fairshare/huggingface-chat/patch_upstream.py`, `adapter.ts`, tests: the chat control no longer closes on focus changes, takes the speed slider only on the automatic model (five stops, Auto first), locks on a priority-named model, sends no speed for those, and writes the length into the engine's brief. The Models link is removed from the menu. The mark replaces the upstream logo, icon and favicons.
- `tooling/inferentienet/netcompute/engine.py`, `auction.py`, `api.py`, tests: the output limit decides the answer's length, its time and the brief's wording; the reservation is the answer plus the margin a measured count needs; an earlier answer's receipt is taken out of the conversation before bidding; a speed that contradicts a named model is refused; the receipt says "Automatisch koos" when the auction chose.
- `submissions/fairshare/dashboard/server.py`, `netcompute/__main__.py`, `ops/serve-network.py`, test: option `--wording FILE`, default unchanged.
- `submissions/fairshare/dashboard/portal_shell.py`, `index.html`, `style.css`, new SVG files: the owner's logo in the portal header.
- **Integrator note, block market (#14):** `block_market/service.py` refuses a metered answer whose engine cap was... (no change in this follow-up; the engine changes are in `netcompute/`).
- **Integrator note, portal UI and server (starter dashboard workstream):** `server.py` gets `make_handler(..., wording=())`, applied to every text response it sends; `portal_shell.py`, `index.html` and `style.css` get the logo markup. Default responses are byte-identical to before.
- **Integrator note, chat package (#16/#22):** `patch_upstream.py` writes the logo and icon assets and removes the Models link; `adapter.ts` sends the speed only for the automatic model; the generated control component is rewritten.
- Remaining mock or unknown: unchanged from the fourth follow-up, with one addition: the wording table changes what the pages say, never what the backend did; a recorded digest or identifier containing a replaced phrase would be shown changed, which the table's own rules (whole phrases of visible text) are meant to avoid.

## 10 December 2026, midday: repairs on the demo host, the auction's ledger in the Verkenner, two home cards

Owner's instructions: two quick widgets on the home page for Verkenner and Veiling; remove the notice under the Veiling heading; push to production without running the tests first. Commits `3fbca26`, `31243ea` and the test and document commit after them.

- Found on the live site and repaired: the launcher never passed `--wording` to the portal (`netcompute/__main__.py`); the chat patch named an icon file the pinned Chat UI does not have, so the chat build of the morning had failed and the chat was still the #22 build; the web server's allowlist lacked the logo file.
- `tooling/inferentienet/block_market/sequencer.py`, `netcompute/auction.py`, `submissions/fairshare/dashboard/server.py`, `auction_view.py`, `live_view.py`, `live.js`: the auction's ledger as a third ledger in the Verkenner, a link from a settlement's page to its block.
- `submissions/fairshare/dashboard/index.html`, `app.js`, `style.css`: the section "Live in deze sessie" with the two cards.
- `submissions/fairshare/huggingface-chat/patch_upstream.py`: the mark under its own file names, because of the edge cache; `ops/wording-public-demo.json`: four more pairs; `ops/macos.md`: the allowlist, the cache and the new section name.
- Tests: `tooling/tests/test_netcompute_live.py` (the wording test, rewritten so that it runs and checks the launcher's handover), `test_netcompute_auction.py` (the explorer view and what it must not show), four dashboard scripts (the header logo is the one image a page may hold).
- Demo host: backend release `3fbca2613f38`, chat UI `hf-4c3e8dbcc6af-20261210g`; agent arguments gained `--hide-section auction-notice`; backups in `config/backups/pre-3fbca2613f38-20261210-123530`. Rollback: the previous backend is `a0e160b6d7bf` (restore the agent plist from that backup first, the older release does not know the new section name), the previous chat UI `hf-4c3e8dbcc6af-20261210b`.
- **Integrator note, block market (#14):** `Sequencer.recent` is new and read-only for the market itself.
- Remaining mock or unknown: unchanged; the full gate has not run on this head.

## 10 December 2026, early afternoon: every data class through the auction, no mock models in the chat, block status on the home page

Owner's instructions: no mock data in the chat, only real answers; do the allocation for this demo for all classifications and put that on the ledger; the block status on the home page, counting up; the auction ledger's block list there too, smaller; add the SVG logos to the site. Commits `2951875`, `cf674f8`, `5209edb`.

- `tooling/inferentienet/block_market/service.py` (`Profile.classes`), `netcompute/auction.py`, `netcompute/api.py`: the auction's chat profile may declare each class of the policy per request. The class is in the bid on the ledger, the allocation holds the sites to it, the receipt and the auction page's job list name it.
- `netcompute/api.py`, `__main__.py` (`--api-auction-models-only`), `ops/serve-network.py` (`--auction-models-only`): the API's model list without the mock-runtime models. Default unchanged.
- `submissions/fairshare/huggingface-chat/adapter.ts`, `patch_upstream.py`: the chat sends every class through the auction; no routing to the mock model.
- `submissions/fairshare/dashboard/index.html`, `app.js`, `style.css`: Blokstatus and the newest eight blocks with a transaction on the home page; the white logo in the footer.
- Observed on the demo host (backend `5209edb49fa9`, chat UI `hf-4c3e8dbcc6af-20261210h`): one synthetic request per class settled on measured tokens on the rented GPU in Germany, all four at site `min-rc1`, with the four classes in the bids on the ledger; in a browser on the public site a question with the class Bijzonder came back with "Bijzonder" in its receipt; the home page's block height moved from 152 to 156 in 2.5 s.
- A mistake on the way: with the new option the host wrapper waited for the mock model in the list and stopped the service in a loop. The chat was unreachable for about five minutes around 13:06–13:12 CET; repaired in `cf674f8`.
- **Integrator note, block market (#14):** `Profile.classes` is new and empty by default; a profile without it behaves as before.
- Remaining mock or unknown: the class is a declaration about synthetic text. Every engine of this demo is a rented GPU, whatever the class, and the receipt keeps saying not to enter personal data. When no engine is reachable the auction still answers with the simulated sentence and says so. The full gate has not run on this head.

