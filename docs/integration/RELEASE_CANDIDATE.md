# Release candidate: what was combined and how

Branch `hackathon/release-candidate`, built on `hackathon/integration` at `b413677` on 9 December 2026.

**Adopted.** On 9 December at 21:34 CET [pull request #13](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/13) was merged into `hackathon/integration` on GitHub from the repository owner's account, at candidate head `dbcf337`. The merge commit `ea40bf0` has the same tree as `dbcf337`. The integrator who built this branch did not perform that merge. Pull requests #5 to #10 are thereby merged; #11 and #12 were closed, their content being part of #7's branch.

**Follow-up.** Commits after `dbcf337` on this branch: the self-hosted gate on this branch, the repairs from the reviews, the other open pull requests, the chat connected to the block-driven market, a demonstration engine and corrected documents. They were merged into the integration branch with [pull request #17](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/17) on 10 December 2026, by the integrator on the owner's advance approval for that night. Nothing was pushed to `main`, the repository's visibility was not changed and nothing was submitted.

Synthetic prototype. The limits of each part are those of its own documents; combining the parts verified that they work side by side, not that they form one production system.

## What it contains

| Pull request | Head | Content | Merge |
|---|---|---|---|
| #5 `hackathon/mock-validator-roster` | `77cd9dc` | Four mock validator organisations in the portal | Clean |
| #9 `hackathon/held-provider-adapter` | `6210b5e` | HELD realtime provider adapter: client seam, fixture-tested, not wired | Clean |
| #10 `hackathon/dual-gpu-vllm` | `849fabd` | Two Vast.ai vLLM workers: deployment, telemetry and benchmarks, outside the scheduler | Clean |
| #7, #11, #12 `hackathon/netcompute-blob-ledger` | `1022773` | Live profile with explorer; opt-in hybrid signatures on ledger votes and transactions; blob ledger | Clean |
| #6 `hackathon/physical-gpu-runtime` | `d653586` | Apple Silicon workloads through a market worker profile; compute infrastructure page; market validators on independently enrolled nodes | Six files resolved by hand, one more for the later commit |
| #8 `hackathon/openai-compatible-audit-gateway` | `950201b` | OpenAI-compatible inference with mandatory auditing, credit clearing, provider payouts, replicas | Six files resolved by hand |

Later commits on those branches are not included. `git merge-base --is-ancestor <head> hackathon/release-candidate` confirms each head above.

## Decisions taken while combining

1. **One blob ledger.** #8 and #12 each carried one, both grown from the same first version.
   - *Validator side:* the sidecar store of #8 (`onchain_market/sidecars.py`). It counts a blob as held only once a block commits to it and prunes while idle. It gained the label check of #12, so bytes sealed for another stream or interval fit no vote.
   - *Ledger rule:* the rule of #12, which went through two review rounds: minimum lifetime, quota per stream, strict digest. The credit and provider invoices of #8 stand next to it. The older copy of the rule was removed.
   - *Format:* `confidential_audit/replica.py` of #12, with the label. The publisher of #8 uses it unchanged.
   - *One publisher per chain:* the pipeline replicates in the default profile. A profile that installs its own audit sink, as the gateway of #8 does, publishes its own replicas, which also hold request and result content, and the pipeline leaves the chain's blob transactions to it.
   - *Erasure:* the hook of #8 is called for every sequence position of an attempt, adjustments included.
2. **Certificates of a hybrid chain.** `verify_header` takes the post-quantum roster. The credit clearing of #8 pins a classical audit roster on the market ledger; it refuses an audit chain with hybrid votes explicitly (`clearing_requires_classical_audit_votes`) instead of failing at settlement.
3. **Portal.** `make_handler` takes `live`, `compute`, `compute_token` and `inference`. Three writable routes exist, each only when its backend is mounted: the live job request, the content request of the inference-audit page, and the local compute run. Every other method and path stays read-only.
4. **Market operator.** `Operator.enroll` accepts a key supplied by a worker (#6) and still adds a post-quantum key under a hybrid admin (#11).
5. **Gate.** `tooling/scripts/qualify.sh` now also runs the gateway's test suite, which needs the SDK and JWT library from `submissions/fairshare/openai-audit/requirements.txt`, and the live profile's browser test and selftest.
6. **Two lines changed in a test of another workstream.** `test_validator_blobs.py` of #8 crafted a commitment that expires after ten seconds. The minimum lifetime now refuses that first, so it uses two minutes and asserts the same refusal for missing ciphertext. Its chain with a retention of five seconds now states a minimum lifetime of half a second, because the default is a minute. Its wait for the validators to prune an expired blob now covers all four validators within the same bound; it used to wait for the first and then assert on all four, although each prunes on its own idle pass, up to half a second apart.

## One command for the portal

`python -m inferentienet.netcompute --api` starts the live session and the OpenAI-compatible gateway in one process and mounts both in one portal: Live demo, Verkenner and Inference-audit, next to the network pages. The API listens on its own loopback port. `tooling/tests/test_netcompute_unified.py` covers it. The physical compute page of #6 and the Vast.ai page of #10 keep their own launchers, because they need hardware and operator configuration.

## What is still separate

The parts are in one codebase and one portal, and they pass one gate. They are not one job path:

- The **live profile** settles open classes per job on the market ledger and proves every job on its audit ledger, with hybrid signatures and replicas.
- The **OpenAI-compatible gateway** audits every request on its own audit ledger and clears credits from audit invoices on its own market ledger. It runs the secure mock runtime only.
- The **physical compute profile** runs real local inference through a worker market profile on its own ledger.
- The **Vast.ai workers** are not enrolled in any scheduler or ledger, and their host is outside the EU. They may be used only in a separately permitted synthetic profile: since the third follow-up they can write the answer text of the auction's requests as a demonstration engine, with the mock runtime's accounting. Nothing else reaches them.
- **GreenPT** and **HELD** are not on any of these paths.
- The **distributed validator nodes** of #6 run the classical market profile. They were not combined with hybrid votes or with the blob ledger's sidecars.

## Open points for the owner

1. Which blob design is wanted: the commitment-plus-sidecar design here, or ciphertext inside blocks. See `submissions/fairshare/zk-audit/BLOB_LEDGER.md`.
2. #5 names four real public organisations as illustrative mock validators and replaces the sentence that the portal shows no real organisations. That is a presentation decision.
3. Evidence and documents of #6 and #10 contain machine, instance and account identifiers, an SSH host alias and billing observations. See [Before publication](#before-publication).
4. **Hosted CI does not start.** The account's payment or spending limit stops every hosted `validate` job before its first step; a re-run on 9 December at 21:14 CET ([run 48385948163](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48385948163)) was refused the same way. Only the account owner can lift that. A pull request against the integration branch starts `validate` by itself once it is lifted.
5. **Self-hosted CI.** The Google Cloud workflow passed on the adopted candidate: [run 48399192878](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48399192878) on `ea40bf0`, the gate itself in 606 seconds, the job in under eleven minutes of its 18. On the owner's instruction the same workflow now also runs on a push to this branch and to the branches of the open pull requests; the autoscaler's list of branches was extended to match. Each such run uses paid runner time, and a commit that reaches two listed branches is qualified twice.

## Independent review of the merges

A second reviewer, who made none of the merges, compared every hunk of both sides of the three hand-resolved merges with the result at `3825795` and checked the combined tree for duplicate definitions, changed signatures and weakened rules. It read the code and ran small in-process checks; it did not run the test suite.

Verdict: no high finding. One change of one side was lost, one rule was weaker than reviewed and one guard was dropped. All three are repaired:

| Finding | Repair |
|---|---|
| **Medium.** A validator's storage refusal got a new name in the merged worker, which the pipeline's retry rule did not know. A replica was then destroyed on the first refusal instead of being offered again. | One constant, `STORAGE_UNAVAILABLE`, used by the worker and by the retry rule; a test at the pipeline. |
| **Low.** The sidecar store could rewrite the expiry of a committed blob when called on its own; only the validator's call order prevented it. | The store refuses a committed digest itself. Tests on the store alone. |
| **Low.** The default minimum lifetime had been relaxed for retentions under two minutes to keep a test of #8 passing, and its comment was wrong below ten seconds. That test also became sensitive to load. | The reviewed default is back. The test states its own minimum. |
| **Low.** Nothing stopped a second replica publisher on a chain where the pipeline already publishes. | The gateway's publisher refuses to start there. |
| **Low.** A length check of #8 in the replica reader was dropped. | Restored, with a test. |
| **Low.** Three comments described the code before the merge. | Corrected. |

Known and left as they are:

- **Ed25519 half of a hybrid vote.** A verifier that pins only the Ed25519 roster of a hybrid chain accepts the Ed25519 halves of its votes as a classical certificate. Every verifier in the tree takes both rosters from the genesis, and the credit clearing refuses a hybrid audit chain, so no shipped path does this. A light client must pin both rosters.
- **Distributed validator nodes of #6.** They compare re-signed transactions exactly, take no sidecars and do not catch a storage error per request. All of it fails closed: a hybrid genesis is refused at start. They stay a classical market profile.
- **The gateway's publisher and the rule of #12.** A staged replica with less than the minimum lifetime left is offered every second until it expires, at most a minute. A stream that exhausts its quota of 4,096 replicas per retention period keeps retrying and holds later intervals.
- **A block whose blob expired** before three validators stored a vote cannot be completed.

The reviewer confirmed, among other things: one validator-side sidecar implementation and one `register_blob`; no duplicate definitions and no import of a missing name; hybrid votes signed and stored correctly in both branches of the lock logic, with no silent downgrade; the erasure hook called for every sequence position before the durable marks; three writable portal routes, each behind a loopback host check, with PUT, PATCH, DELETE and every other POST path answering 405; and conserved credits across escrow, job holds and worker settlement.

## Second follow-up: #14, #15, #16 and the auction behind the chat

On the owner's instruction to bring all the latest code to the demo host and to make the pitch's claims run there, the candidate branch took three more pull requests and one new connection between them.

| Pull request | Head | Content | Merge |
|---|---|---|---|
| #16 `hackathon/huggingface-chat` | `42f34db` | Hugging Face Chat UI at `/chat`, public portal profile, Mac mini operations | Clean |
| #14 `hackathon/block-driven-compute-market` | `4079462` | Block-driven market: a block every 500 ms, four priorities and Automatisch, delegated credit limits | Clean |
| #15 `hackathon/jury-acceptance-check` | `1d9f4b3` | Jury criteria map and rehearsal cases; documentation only | Clean |

Three test expectations were stale on #16, whose branch had not run the full gate: the portal's new name on two detail pages, the chat link in the navigation, and the chat button as first focus stop. The gate failed on each in turn; the assertions now match the portal.

**New: the chat bids in the market.** #14 ran only behind its own token-protected API with a fixed request body, and the public chat talked to the audited gateway alone, so the priorities and the auction of the pitch were not reachable from the site.

- `python -m inferentienet.netcompute --api --auction` starts the block-driven market in the same process (`netcompute/auction.py`).
- The API lists `nedcompute-veiling-automatisch`, `-spoed`, `-normaal`, `-laag` and `-batch` before the audited `nedcompute-auto`. A chat completion for one of them is a bid of one synthetic employee. It is answered after a certified block allocated it, the mock runtime executed it and the receipt was settled; the answer ends with class, multiplier, block, site, credits charged and what is left of the limit. The gateway's handler is subclassed in `netcompute/api.py`, not edited.
- The market accepts free text from a profile that was given it, in the public class only; the special-category path keeps its fixed corpus.
- The portal has a public, read-only page `/veiling` with blocks, priorities, queue, providers, recent jobs and the employee's budget. It shows no content, account names or tokens.
- Requests through the audited API are now kept for the profile's maximum of 30 days instead of one hour; the employee's budget period is a week, next to the daily limit.

**Not one path.** A request through a priority model is settled in the market with a hybrid receipt. It does not pass the Groth16 audit pipeline or the blob ledger; a request through `nedcompute-auto` does, and has no priority auction. The live demo page joins the older per-job market with the audit pipeline for one job.

**Deployed and observed on the demo host** (Mac mini, `https://tijnhoorneman.com`, release `2a47ab78bdd9`, 10 December 2026, 00:02 CET), in a headless browser from another machine:

- Portal pages, `/chat/`, `/demo`, `/verkenner` and `/veiling` answer 200; `/gateway`, `/v1/models` and the gateway's status route answer 404; `www` redirects.
- A first-time visitor at phone size opens `/chat`, gets Automatisch as the model, sends one message and receives the simulated answer with the auction's outcome in under three seconds. Spoed charged 6 credits, Normaal 4, Batch 1; the limit counted down from 2,000.
- Blocks arrived between 0.38 and 0.55 seconds apart after the service left the background priority band; before, between 0.4 and 1 second.
- A live demo job finished all nine steps: escrow of 38 credits, a verified hybrid receipt, settlement of 3 credits with 35 refunded, an encrypted record with 720 hours retention, a 244-byte proof and a replica at four validators.
- Special-category jobs ran at the organisation's own site for all four organisations; where that site has no model for the task, the job was refused and not sent elsewhere.
- Through the audited model, a request was registered and proven within twelve seconds and its replica held by four validators, expiring after 29.96 days. Its receipt is readable without content. Content is refused without an approved disclosure; the positive case is covered by the gateway's tests, not exercised on the host.

All of it is simulated inference with fictional credits, local validator processes and one shared synthetic employee. The host's ledgers reset when the service restarts.

Gate on this second follow-up, same machine: exit 0 on `5c0ee73` and on `70ad9c3`, each with 579 Python tests, 15 gateway tests and 22 trust tests, none failed or skipped, and all browser checks including the new auction page. Later commits change the order of the model list and these documents; their run is on the pull request.

## Third follow-up: a real model writes the auction's answers

The owner has two rented RTX 5070 Ti running Qwen models and asked, with advance approval for the night, for a demo that works in full. Until then every answer on the site was the mock runtime's one sentence.

- `netcompute/engine.py` is a backend with the mock's interface. Started with `--demo-engines <private file>`, it asks a model on a rented GPU for the text of the requests of the auction's market, and of no other profile.
- **What stays the mock runtime's.** Execution mode and usage. Receipts, settlement and every check on them are unchanged. They do not attest that a physical GPU did the work, and a request is charged by the token estimate of its answer, not by the engine's count. The fourth follow-up below changes this for engines that stand behind a meter.
- **What is real.** The text. The engine's own measurements travel with the answer; the API marks it as not simulated; the chat's answer names model, GPU and location, and the first real answer of a conversation says once that no personal or confidential data belongs in the demo. The chat's own caveat says the same but is hidden by the chat UI on phone screens.
- **When the engines are gone.** An engine is probed every thirty seconds. One that is gone is skipped, another is its reserve, and when none answers in the time its priority allows the request gets the mock sentence, labelled as simulated. A request never fails or waits longer for it.
- **The restriction is kept.** The host is outside the EU. The live session, the audited API and the routing policy that excludes such hosts for every class are untouched; the engine is off unless the operator names the file; engines are loopback addresses reached through the operator's tunnel.
- The auction's employee has a limit of 20,000 credits a week on the demo host, because real answers are longer than the mock sentence and one employee is shared by all visitors. A chat visitor reads a sentence, not an error, when the limit is used up.

**Observed on the demo host** (release `9357b7853f28`, 10 December 2026, 00:35 CET), in a headless browser from another machine:

- A first-time visitor at phone size opens `/chat`, sends one question and gets an answer written by Qwen3-8B on an RTX 5070 Ti in five to ten seconds, with the auction's outcome and the notice. Spoed answers arrived in about five seconds, the engine's part about three.
- With the tunnel to the GPUs cut, the same visitor got the simulated sentence in about two seconds and the page showed both engines as unreachable. After the tunnel was restored the next answers were real again without a restart.
- `/veiling` lists both engines as reachable. The audited model, the live demo job and every route checked before behave as before.

Not established: how long the rental lasts. The account's balance cannot be read from here; the record of 9 December projected it to run out around 03:24 CET on 10 December unless refilled. When the instance stops, the site keeps working with simulated answers. After a restart of the instance the workers have to be started again as the operator runbook describes, and the tunnel's address may have changed.

**Found under load and repaired.** Eight visitors at once: both Spoed requests answered 409 although the market settled and charged them a second later. With a real model an execution can outlast the five-second class; the market then marks the job unknown until its receipt arrives, and the API took that for final. The wait now rides through that state, and an urgent request counts its deadline from submission, so the time it waited comes off the engine's budget and it gets the mock sentence on time when too little is left. Afterwards sixteen at once: all answered, thirteen by the model, three urgent ones with the mock sentence within four seconds, every job settled.

**Two more pull requests, merged and not deployed.** Another workstream opened #18 and #19 during the night (`hackathon/kr-live-chat` at `d6ee0c6`, stacked on `hackathon/kr-synthetic-worker-enrollment` at `c896484`; clean merge). They enrol the same two GPUs as workers with their own keys on an isolated ledger, settle on the tokens the workers measure and sign, and add a chat at `/chat/kr/` behind an access code and an explicit consent, for a controller that runs for a bounded time. That is the stricter path: its receipts do bind measured usage, which the demonstration engine's do not. It is not running on the demo host: its own guide asks for an operator who hands out the code and starts the bounded controller. Both paths use the same two vLLM engines; while the public chat is busy, a worker of that profile can find its engine occupied.

Gate, same machine, exit 0 each time with no failed or skipped test and all browser checks: `8470f19` (the engine; 590 Python, 15 gateway, 22 trust tests), `1dbc866` (the watch; 592) and `d903011` (these documents; 592). The run of the final head, with the repair above and the two merged pull requests, is on the pull request.

## Fourth follow-up: the real answers are settled on measured tokens

The owner's instruction on the morning of 10 December: make the accounting real as well. Until then a real answer was charged by the mock runtime's estimate, and its receipt was signed by the controller alone.

- **A meter on the GPU host.** `netcompute/meter.py` is a small service next to each inference engine. Its hybrid key (Ed25519 and ML-DSA-65) is generated on the GPU host and stays there. It passes one bounded request for one named job to the engine on loopback, and signs the job, the ledger, the model, the token usage the engine reported, and digests of the prompt and of the answer.
- **Enrollment.** The public keys of the meters go into the genesis of the auction's market (`meters`), each with the sites it may stand in for. A market without that key is exactly what it was, state roots included.
- **Settlement.** A settlement may name `worker_metered_v1` as its usage source and then carries the meter's receipt. Every validator verifies the signature against the enrolled key, the binding to this ledger and this job, the model, that the measurement lies after the certified dispatch, and that the meter ran the request this job was bid for: in a market with meters the employee's signed bid commits to a digest of its request, and a receipt for any other request under the job's name is refused. The charge follows from the measured tokens with the same work units and the same price as before. The job keeps the digest of the receipt, and the provider's own hybrid receipt signs for that digest.
- **Bounds.** The reserved work still bounds the charge; a measured count above it is not settled as measured. The engine's brief is now part of the request that is reserved and paid for, and the reservation holds a small output margin, because the engines count about 1.25 times the ledger's input estimate (measured on both; about twice for unusual text).
- **Fallback.** No receipt, a receipt that does not verify, or a count that does not fit: the estimate stands as before and the job's receipt says `mock_token_estimate`. The chat footer and `/veiling` say per answer which of the two it was.
- **What this does not establish.** The key attests the meter process on that host, not a piece of hardware. The count is what the inference engine reports. There is no hardware attestation and no proof of correct inference. The credits are fictional. The provider in the ledger is one of the four synthetic organisations, for which a rented GPU stands in; the answer line names the GPU and that it is outside the EU. The audited API and the live session are untouched and stay simulated, and the routing policy that excludes such hosts is unchanged.
- **Independent review before deployment.** A second reader, given the code and not the conclusions, found no defect in consensus safety, liveness, accounting or backwards compatibility, and one gap: the receipt was bound to the job but not to its request, so a provider could have had a padded prompt measured under a job's name (within the escrow). The commitment in the bid closes that. Also repaired from that review: a count had to equal the meter's but was not required to be an integer; other meters than those of an existing enrollment were ignored without a word and are now refused; the roster's maximum did not fit a signable genesis and is four; a meter's directory keeps one meter. Left as it is: a provider may still settle on the estimate although a meter is enrolled, and may ask a meter more than once for the same request and choose among the receipts, which differ only in the output it then also has to pay for.
- **Found under load on the demo host and repaired.** Twelve requests at once: all answered, but only five by the model. An urgent answer that missed its deadline paused the engine for twenty seconds for everyone, although it had answered others a moment before, and the second GPU stayed idle as a mere reserve. An engine with a recent answer is no longer paused by one late answer; a busy engine yields to one with fewer requests in flight; the number of tokens an answer may take now allows for an engine that serves several requests at once; and a meter gives up on its engine when its caller does. A second run then showed urgent requests refused with an error: each site's receiving runtime ran two executions at once while it offered four to the market, which no one had noticed while the mock answered at once. A site of this market now runs as many executions as it offers, and a chat visitor whose request the auction could not serve in time reads a sentence that says so and what was charged, where other clients keep the status and the code.
- **Other workstream's files.** The settlement rule and its bridge are in `block_market/state.py`, `service.py` and `__main__.py` of the block-driven market (#14). The change is additive: existing transactions, genesis documents and tests are unaffected.

**Observed on the demo host** (release `d6a8f1f3fc43`, 10 December 2026, 08:44 to 09:05 CET):

- One synthetic question per priority through the API: all five answered by the model and settled as `worker_metered_v1`. Automatisch: 422 tokens in and 49 out measured, 6 credits. Normaal: 428 in, 71 out, 28 credits. Spoed: 424 in, 28 out, 26 credits, answered in 3.5 seconds. The ledger's estimate of the same input was about 326 tokens.
- A first-time visitor at phone size on the public chat: an answer by Qwen3-8B in 7.4 seconds with the lines "Bonnetje · gemeten door de GPU-worker: 427 tokens in, 50 uit · ondertekend met de sleutel van de worker (hybride) en gecontroleerd door de validators" and "6 credits afgerekend op de gemeten tokens". `/veiling` lists both engines with their meter and the job as "Gemeten en ondertekend".
- Twelve, sixteen and twenty-four requests at once: all answered; ten, fifteen and twenty by the model and settled on measured tokens. The others were urgent requests that got the simulated sentence on time or, when no slot came free within five seconds, the sentence that says so. No engine was paused; the two GPUs served 24 and 21 answers.
- With both meters stopped, a request got the labelled simulated sentence in 1.4 to 1.7 seconds, settled on the estimate. About 36 seconds after the meters were started again the engines were back without a restart of the site, and the next answer was real and measured.

**What went wrong while deploying.** The first switch left the portal and the API down from 08:14 to 08:19 CET: the deploy script took a service that was still stopping for one that had started. The script now waits for the stop and for the running state; the later switches took about thirty seconds. Twice a command meant to restart the meters also ended the loops that keep them running; answers were simulated for under a minute each time. The meters now have a `restart` command of their own.

**Known limits of this state.** An urgent job that is dispatched but not confirmed in time ends as disputed: its reserved credits and one of its site's four slots stay held until the ledger is reconciled, which in this demo only a restart of the service does. This showed for a few of the urgent requests under the simultaneous load above, not for the default priority. An answer now costs 6 to 28 credits instead of about 3, because the brief is part of what is measured; the employee's 20,000 credits are enough for roughly 700 to 3,000 answers. After a restart of the rented instance the engines and then the meters have to be started again. How long the rental lasts cannot be read from here.

## Fifth follow-up: the security page shows real post-quantum test results

The owner pointed at the portal's "Cryptografisch bewijs" section on the demo host: three cards said "Niet beschikbaar" and the runtime reported "Accepted receipts 1, covered by 3-of-4 checkpoints 0". Instruction: this has to be tested and working on real post-quantum cryptography.

- **Checkpoints in the live runtime.** The live session never asked its audit nodes for a checkpoint, so every accepted receipt stayed uncovered. It now does after each receipt: the four audit nodes replicate the runtime's receipt log, verify every receipt in it and sign the log root with their hybrid keys (Ed25519 and ML-DSA-65); three matching votes make the checkpoint. The gateway's own snapshot then reports the receipt as covered. A checkpoint that cannot be taken does not fail the job, and the snapshot keeps saying that a receipt waits.
- **Recorded evidence, from real runs.** `tooling/scripts/record_security_evidence.py` runs the existing demonstrations of the hybrid profile on the machine and checkout it is started on: a hybrid receipt that is accepted and three that are refused (changed, replayed, without its post-quantum signature); a TLS 1.3 handshake with X25519MLKEM768 between two local processes, a classical control and both mixed pairings, which must fail; a three-of-four hybrid checkpoint with its sixteen cases; every inclusion and consistency proof of trees up to 64 leaves; signature sizes and timings. It adds the focused tests, the linter and the result of the full suite on the same commit, and writes nothing unless every run shows what the page would say.
- **Shown by the portal.** `python -m inferentienet.netcompute --security-evidence-dir <directory>` (and the same option of the host's `serve-network.py`) loads that directory. The portal recomputes the SHA-256 of every file against the manifests and shows the evidence, or says that it refused it.
- **What this does not establish.** The cards show separate tests on synthetic data, recorded on a development machine at a named commit; matching hashes show that the files belong to the manifest, not who wrote it. The TLS test authenticates with a classical certificate. The Groth16 proofs are classical. The page keeps its statement that no quantum-safe status is given to the network, a gateway or a provider.

**Observed** (10 December 2026):

- On the demo host itself, with the deployed code and the service's own environment: the four demonstrations ran for real. The genuine receipt was accepted and the changed, the replayed and the one without its ML-DSA-65 signature were refused; the TLS 1.3 handshake negotiated X25519MLKEM768 and both mixed pairings were refused (OpenSSL 4.1.0 command line; the service's Python is linked against OpenSSL 3.5.10); the three-of-four hybrid checkpoint passed its sixteen cases; an ML-DSA-65 signature is 3,309 bytes. The existing four-gateway demonstration of the secure runtime, over mutual TLS with the hybrid group, ended with "Accepted receipts 4, covered by 3-of-4 checkpoints 4".
- On the live site, after one demo job: "Accepted receipts 1, covered by 3-of-4 checkpoints 1", where it said 0 before. A job of the confidential path then showed one receipt still waiting: the checkpoint was only taken on the open path. It is now taken after every job, whichever path it took.
- The public security page, read in a browser from another machine: the three cards show the recorded evidence and a fourth lists the recomputed hashes, all matching; "Niet beschikbaar" is gone; the statement that no quantum-safe status is given is still there.
- The evidence on the page was recorded on the development machine (Apple M3 Pro, Python 3.15.2, OpenSSL 3.5.7 command line) from a clean checkout of the deployed commit, with the JUnit report of that commit's gate: 114 focused tests and the full suite passed, none skipped.

## Sixth follow-up: GreenPT EU configured in the live gateways, and the network map left out

Two further instructions from the owner on 10 December.

- **Sections left out of the public site.** `--hide-section` on the launcher: the portal serves its page with the named sections marked hidden. On the demo host these are the network map, the evidence ladder on the home page ("Wat is aangetoond, en hoe sterk") and the scenario comparison on `/capaciteit`, which showed a fixed copy of earlier offline simulations; the owner wants the site to show what the running backend reports. A section stays in the document for the scripts that fill it. A name that is no section of the page stops the service at start. The labels on the data itself stay: an attempt executed by the mock runtime still says so.
- **A site a new visitor can take in.** The owner found the public site too much to digest. `--hide-page PATH` leaves a page out of the menu on every page (it stays reachable), and `--hide-section` now works on every page of the portal. The demo host keeps a menu of six, a home page of three parts (what it is and the chat, the state of the network, the cryptographic evidence), and leaves the configured-capacity table off the auction page. Nothing is removed from the code or from the data's own labels.
- **Security evidence on the home page.** `--home-section security` on the launcher moves the section "Cryptografisch bewijs" from the Veiligheid page to the home page of the demo host, at the owner's request. Markup and ids are unchanged, so the scripts that fill it do not notice.
- **Two more GPUs, in Germany.** The owner asked to integrate the two RTX 3080 Ti workers that another session started on a rented instance in Germany (draft #21). They are demonstration engines of the auction like the Korean ones, each behind its own meter with a key generated on that instance, enrolled in the market's genesis: four meters, the roster's maximum. An engine now has its own location; an answer, its notice and the auction page name the place of the engine that wrote it. On the demo host the German engines come first and the Korean ones are the reserve. The regular scheduler's exclusion of these hosts, pending verified zero data retention, is untouched.
- **GreenPT EU.** The owner supplied an API key, a cap of EUR 20 of existing credit, and confirmed EU jurisdiction and zero data retention for the provider (recorded as `owner-confirmed-2026-12-10` in the private provider file on the demo host). `--greenpt-config`, `--greenpt-key-file` and `--greenpt-state-dir` start the live session's four gateways with the existing GreenPT adapter (#2) under fixed budgets of EUR 5 each; `--greenpt-check` sends the one fixed synthetic question once after start and logs counts and timing.
  - The key is read from a private file, is in the process environment only while the gateways read it, and is in no log, commit or document.
  - Each start of the service claims a new allocation of those budgets, because the adapter refuses to reuse one. The owner was told and agreed. The cap therefore bounds one run of the service, not the day.
  - If the provider cannot be set up (no budget, no assurance, unreachable, a price above the configured ceiling, an unreadable key), the gateways start as before without it and the log says why.
  - Unchanged: the adapter still permits only its one fixed synthetic question; no page of the public site can send anything to GreenPT; the demo's job paths, the chat and the audited API do not use it.

## Seventh follow-up: the remaining pull requests

The owner asked, on 10 December, to integrate the pull requests that were still open.

- **#19** was already contained since #17.
- **#21, German dual-GPU worker profile** merged without conflict. Its two workers are the German demonstration engines of the demo host; the regular scheduler's exclusion of those hosts, pending verified zero data retention, comes with it unchanged.
- **#22, chat speed and compute controls, compact receipt, data-class selector** was written without being built or run, and received one more commit while it was being merged. Repairs made in the merge commits: two rounds of conflicts in `netcompute/api.py`, `netcompute/auction.py` and the test; a syntax error in its test; an over-long line; an inline style on the new transaction page that the portal's content policy refuses. Its compact chat receipt named every engine as outside the EU and dropped the measured count; it now names the declared class, the engine and its own location, the measured tokens when a meter signed them, and what the charge was based on.
- **What #22 changes for a visitor.** The chat composer has a "Compute" chip with two sliders (speed: one of the four auction priorities; compute: 64, 128 or 256 output tokens) and a selector of the four data classes of the policy. The auction's free-text profile takes public text only: "Intern" is pointed to the audited mock model, "Vertrouwelijk" and "Bijzonder" are refused with a pointer to the fixed synthetic job, by the chat's server and again by the API. A chat answer ends with one line and a link to `/veiling/tx/<digest>`, a page with the digest, the block and the kind of the certified settlement and nothing of the job. Without a stored preference the chat asks for the Normaal priority, where it used to let the auction choose the cheapest.
- **Observed on the demo host** (backend `b2a28be0f644`, chat build `hf-4c3e8dbcc6af-20261210b`): the pinned Chat UI built with the patch on the host; on a side port and then publicly, at phone and desktop size, the chip, both sliders and the selector work; a question at Spoed was answered in 3.7 seconds and one at Batch with 256 tokens in 7.4, each with the matching receipt and measured settlement; "Intern" and "Vertrouwelijk" on a public model were refused with status 403 and the explanation, without an inference; the transaction link opens its page.

## Review of the follow-up commits

A further review read the follow-up commits for bugs and ran the affected tests. Its findings, with what was done:

| Finding | Repair |
|---|---|
| A proof was thrown away when a validator's storage refused the block, and the interval was proved again. The second proof does not fit the block the validators prepared, so the chain stopped. Older than the merges. | A storage refusal is now one of the answers after which the same proof is offered again. Tested at the pipeline and against a real validator process. |
| With the reviewed default restored, a chain with a retention under two minutes and no stated minimum lifetime was accepted but could never hold a replica, and nothing said so. | Such a genesis is refused (`blob_min_lifetime_required`). A stated minimum must lie below the retention. The pipeline reports `replica_lifetime_too_short` when a chain's own rule leaves no room. |
| A validator that voted for a proposal that never got its quorum kept that proposal's expiry when the others certified the same bytes with another one. Older than the merges. | The certified block decides: on commit an existing row takes the committed expiry and height. |
| A new test compared a constant with itself. | It now drives a validator process into a storage refusal and checks the answer against the retry rules. |
| The workflow listed the branches of pull requests, but a push starts a run only if the pushed commit carries that list, and those branches carried the old file. | Moot after adoption. The list is now the integration branch, this branch and the branches of the open pull requests #14, #15 and #16, each of which runs once its own commits carry the list. |
| Two worklogs of other workstreams had been edited to remove absolute home paths, against the rule that each workstream updates only its own worklog. | Reverted. The paths are listed under [Before publication](#before-publication). |
| These documents still described the state before the adoption and before the Linux run. | Corrected. |

## Eighth follow-up: the chat control, the site's wording and the logo

The owner reported on 10 December that the chat's "Compute" panel closed when a slider was pressed and that the speed slider did not work correctly with the model selection; then asked to remove the Models entry from the chat menu, to stop using words like "fictief" on the site and in the chat, to use the supplied NEDcompute logo files, and whether a chat's blockchain transaction is in the Verkenner.

- **Why the panel closed.** In Safari, pressing a range slider with the mouse moves focus to the form around it, outside the panel; the control from #22 closed its panel on any focus change. Reproduced in WebKit on the live site, not in Chromium. It now closes on a press outside it, on Escape and when the message is sent. Its open state is kept outside the component, so a re-render of the composer cannot close it.
- **One control for speed.** #22 offered five priority models and a speed slider that overrode them, so a visitor who had touched the slider got that speed whatever model was selected, and the model line contradicted the receipt. Now only the automatic model takes the slider, which gains a fifth stop: Auto (the auction chooses the cheapest class that fits; the receipt says "Automatisch koos …"), Batch, Laag, Normaal, Spoed. A model named after a priority keeps that priority: its slider is locked and links to the automatic chat. The adapter sends the speed for the automatic model only, and the API refuses (400 `auction_speed_conflicts_with_model`) a speed that contradicts a named model.
- **A length that is real.** The length slider (Kort, Gemiddeld, Lang) changed the reservation but not the answer: 128 and 256 tokens gave the same text, and the shortest setting lost the measured settlement. The engine (`netcompute/engine.py`) now takes the caller's output limit as the length asked: a brief for one or two sentences, at most four sentences, or a few paragraphs, with the time each needs (up to 17 s for Lang). It writes no more than was asked, and the market reserves the answer plus the margin a measured count needs. Without a limit a request gets the ordinary length. Sites give an execution the time the longest answer takes and the auction waits 30 s (was 20).
- **Observed on a side instance of this backend with the four real GPUs** (same engine file, own state): Kort 64 tokens in 5.7 s, Gemiddeld 91–107 in about 7 s, Lang 217 in about 14 s, all settled on measured tokens with a meter-signed receipt; Spoed stays one short line (21 tokens, 2.6 s) ending at a whole word; a four-turn chat had exactly one receipt per answer and stayed measured every turn (10, 10, 11, 12 credits); a speed that contradicts the model is refused.
- **Receipts no longer feed back into the conversation.** The Chat UI sends earlier answers back as history, including the receipt line; from the third turn on the model wrote receipts of its own above the real one. The API now strips the receipt from earlier assistant messages before bidding, so the engine never sees one and a turn is not charged for the receipts before it.
- **The Models entry is gone from the chat menu** (owner's request). The model pages stay reachable by address; the control's links to the automatic and internal chats use those addresses.
- **Wording.** The demo host starts the portal with a wording table (`ops/wording-public-demo.json`): "fictieve/fictief" phrases are replaced by "voorbeeld"/"rekeneenheden zonder geldwaarde" wording on pages, scripts and JSON names. Default (no `--wording`) is unchanged, so the repository's tests and data rule ("names say fictief") are untouched. The chat receipt itself no longer says "(fictief)" in the source, and the model's brief describes credits as "rekeneenheden zonder geldwaarde" and the organisations as "voorbeelden".
- **Logos.** The portal header shows the owner's NEDcompute logo (white variant in dark mode); the portal favicon and the chat's logo, icon and SVG favicons are the mark, in the owner's colours on light tabs and white on dark ones.


The history of this branch was scanned with Gitleaks (143 commits, no leaks found). That scan finds credentials, not private material. Before the repository is made public, the owner decides on the following; none of it was changed here.

- **Publish the release branch only.** Three other branches hold internal review notes, an internal scoring rehearsal and third-party presentation references. Making the whole repository public publishes them too.
- **Commit metadata.** Author e-mail addresses in the history include a personal domain. A fresh export of the release tree avoids publishing the history; rewriting it is the alternative.
- **Identifiers and billing.** `evidence/dual-gpu-vllm/`, `submissions/fairshare/dual-gpu-vllm/workers.json` and `docs/integration/DUAL_GPU_VLLM.md` contain rented instance, machine and GPU identifiers and observations about an account balance. `docs/integration/PHYSICAL_COMPUTE.md` names an SSH host alias.
- **Local paths.** `worklogs/portal-backend.md` and `worklogs/portal-tests.md` contain absolute home-directory paths.
- **Organisation names.** See open point 2.

## Observed results

`tooling/scripts/qualify.sh` on `38257951ed12d2d911f8dace09833c444d4e3970`, from a clean detached checkout on the integrator's macOS machine (Python 3.15.2), finished on 9 December 2026 at 21:13 CET with exit status 0.

| Stage | Observed |
|---|---|
| Static checks | Ruff on both source sets, `gofmt`, `go vet` and `go mod verify` passed |
| History and dependencies | Gitleaks scanned 143 commits and found no leaks; pip-audit found no known vulnerabilities |
| Python suite | 552 passed, none failed, none skipped |
| Gateway suite | 14 passed, none skipped |
| Trust suite | 22 passed |
| Scenario replay | All comparison scores and evaluation artifacts reproduced byte for byte |
| Browser checks | Contract, portal, security evidence, audit view, live view and evaluation view checks passed |
| Audit demo | 7 certified blocks and 3 proofs verified |
| Live selftest | An open and a sealed job each finished with a verified proof; the replica was held by 4 validators |

The earlier head `9f0fe4b` passed the same gate with 546 Python tests.

**Linux.** The self-hosted Google Cloud runner passed the same gate on `ea40bf0`, the merge of candidate head `dbcf337` into the integration branch, on 9 December at 21:47 CET: [run 48399192878](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48399192878). `dbcf337` differs from `3825795` in documents and the two workflow files only. Hosted runners have not run it; see open point 4.

**Follow-up head.** `tooling/scripts/qualify.sh` on `a33bf7ce209b1a8b5ac4954709b67657343cb550`, the head with the repairs of both reviews and the corrected documents, from a clean checkout on the same machine, finished on 9 December at 22:17 CET with exit status 0: 563 Python tests, 15 gateway tests and 22 trust tests, none failed or skipped; scenario replay byte for byte; all browser checks; 7 certified blocks and 3 proofs verified; the live selftest passed; Gitleaks scanned 153 commits and found no leaks; pip-audit found no known vulnerabilities. On Linux the self-hosted runner passed the same gate on the same commit at 22:31 CET ([run 48405577346](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48405577346)), the gate in 707 seconds and the job in under thirteen minutes. Two earlier heads of this branch also passed there: `d1f8d92` ([run 48400528001](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48400528001)) and `08fdff4` ([run 48402929971](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48402929971)). Commits after `a33bf7c` change documents, the workflow's list of branches and the wait in one test. The first of them, `776b6e1`, failed once on Linux in that test of #8 ([run 48410174760](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48410174760)): 563 Python tests passed, then the gateway suite found one validator that had not pruned yet. The test waited for the first validator only; it now waits for all four. The run of the head with that change is on the pull request.

Observed by hand with `python -m inferentienet.netcompute --api`, outside the gate: a request through the OpenAI SDK and one through OpenCode 2.4.2, both against the local API, returned the mock answer. Each was registered and proven on the gateway's audit ledger within about 18 seconds, its credits were reserved in provider escrow, and its replica was held by 4 validators. A payout needs a cohort of five requests and was not observed. A live job completed next to it in the same portal. The answers are simulated: no model ran.

## Tenth follow-up: the chat controls stay open, one control for speed, a length that is real, and the owner's logo

The owner reported on 10 December 2026 that the chat's "Compute" panel closed when a slider was pressed, and that the speed slider did not work correctly with the model selection. The owner then asked to remove the Models entry from the chat menu, to stop using words like "fictief" on the site and in the chat, to use the supplied NEDcompute logo files, and whether a chat's blockchain transaction is in the Verkenner. Two background checks, one of the backend path and one of the settlement link, were run against the live demo host and their findings are included here.

- **Why the panel closed.** Safari moves focus to the form around a range slider when it is pressed with the mouse; Chromium does not. The panel of #22 closed on any focus change, so in Safari a press on a slider closed it. Reproduced in WebKit on the live site. The panel now closes on a press outside it, on Escape and when the message is sent; its open state lives outside the component, so a re-render of the composer cannot close it. Observed in WebKit and Chromium, desktop and phone: the panel stays open through presses, drags and the labelled stops (90 checks, none failing).
- **One control for speed.** #22 offered five priority models in the chat's menu and a speed slider that overrode them: after one touch of the slider, picking the model "spoed" still gave the slider's priority, and the model line contradicted the receipt. The chat now has one model in its menu, the automatic one, and the slider has five stops: Auto (the auction chooses the cheapest class that fits; the receipt says "Automatisch koos …"), Batch, Laag, Normaal, Spoed. A model that is named after a priority keeps that priority, with the slider locked and a link to the automatic chat. The adapter sends a speed for the automatic model only, and the API refuses a speed that contradicts a named model (400 `auction_speed_conflicts_with_model`).
- **A length that is real.** The length slider changed the reservation but not the answer: 128 and 256 tokens gave the same text, because each priority had a fixed length and time of its own, and the shortest setting lost the measured settlement. The demonstration engine (`netcompute/engine.py`) now takes the length that was asked: a brief for one or two sentences (at most 64 tokens, 6 s), at most four sentences (128 tokens, 10.5 s), or a few paragraphs (256 tokens, 17 s). Spoed keeps its own deadline and stays one short sentence, and the slider says so. The market reserves the asked answer plus the margin a measured count needs, and the engine writes no more than was asked. A site gives an execution up to 18 s and the auction waits 30 s (was 20).
- **Observed on a side instance of this backend with the four real GPUs** (same engine file, own state): Kort 64 tokens out in 5.7 s; Gemiddeld 91–107 in about 7 s; Lang 217 in about 14 s; all settled on measured tokens with a meter-signed receipt. Spoed remained one short line (21 tokens, 2.6 s) ending at a whole word. A four-turn chat had exactly one receipt per answer and stayed measured in every turn (10, 10, 11, 12 credits at Auto).
- **Receipts no longer feed back into the conversation.** The Chat UI sends earlier answers back as history, including the receipt under them; from the third turn on, the model wrote receipts of its own above the real one, and every turn paid for the receipts before it. Reproduced on the live site. The API now takes the receipt out of earlier assistant messages before bidding. Observed in the same four-turn chat: input tokens grew by the conversation only.
- **The receipt says when the auction chose.** With Auto the receipt reads "Automatisch koos Batch (0,25×)". A request with a named speed keeps the plain class name.
- **The Models entry is gone from the chat menu** (owner's request). The model pages stay reachable by address. The chat patch (`huggingface-chat/patch_upstream.py`) removes the link and the Models chip from the composer footer.
- **Wording** (owner's request: no words like "fictief"). A deployment may now present the same demonstration in its own words: `--wording FILE` on the launcher takes a JSON list of `[phrase, replacement]` pairs, applied in order to every page, script and JSON response the portal sends. The demo host uses `submissions/fairshare/huggingface-chat/ops/wording-public-demo.json`, which replaces "fictieve credits" by "credits", "fictief referentiewerk" by "referentiewerk", "(fictief)" in organisation names by nothing, and so on. The default is unchanged, so the repository's tests and the data rule that names say "fictief" are untouched. The chat's own receipt line (`netcompute/auction.py`) and the model's brief (`netcompute/engine.py`) were reworded at the source.
- **Logos** (owner's files). The portal header, the favicon and the chat's logo, icon and SVG favicons are the supplied NEDcompute mark, in the owner's colours on light tabs and white on dark ones. The files live in `submissions/fairshare/dashboard/` (portal) and `submissions/fairshare/huggingface-chat/assets/` (chat); `patch_upstream.py` writes the chat's copies into `static/chatui/` at build time. The PNG app icons and `favicon.ico` of the chat are still the upstream Chat UI defaults: generating those needs an SVG rasteriser, which this change does not add.
- **Blockchain transaction in the Verkenner** (owner's question). It was not: the Verkenner showed only the live session's market and audit ledgers. This follow-up's commit did not change that yet; the eleventh follow-up did.
- **Tests.** Not run for this follow-up's commit, at the owner's instruction ("skip testing for now, push to production"). Run afterwards, they showed what the eleventh follow-up repairs.
- Not changed: the full gate is still to be run on this head (see observed results).

## Eleventh follow-up: repairs found on the demo host, the auction's ledger in the Verkenner, two cards on the home page

The owner asked on 10 December 2026 for two quick widgets on the home page, for Verkenner and Veiling; to remove the notice under the Veiling heading from the site; and to push to production straight away, without running the tests first. Commits `3fbca26` and `31243ea` went to the demo host that way; the test updates and this text followed in the next commit.

**What the tenth follow-up had left broken on the host, found by looking at the live site:**

- **The wording table changed nothing.** The launcher took `--wording`, read the file and never handed it to the portal (`netcompute/__main__.py`, `serve`). The live pages still said "fictieve credits" with the option set. It is passed on now, and `tooling/tests/test_netcompute_live.py` checks the handover itself: a page, a script and a JSON answer in the table's words through the launcher's own `serve`, and a stylesheet and the icon unchanged. The earlier test of this option could not run: it imported a name the launcher does not have, and it had been placed in the middle of the hide-section test.
- **The chat build stopped.** The chat patch replaced `static/chatui/favicon-dark.svg`, which the pinned Chat UI does not ship, so the build on the host failed and the chat stayed on the build of #22: the panel still closed in Safari and the Models entry was still there. The patch now touches only files that exist.
- **The logo did not show.** The host's web server allowlist did not have the logo file, so the header showed a broken image. The allowlist has the four files now. The header is light, so it shows the colour logo; the earlier emblem beside it on the home page is gone.

**New:**

- **The auction's ledger in the Verkenner.** The block-driven market's sequencer keeps the newest 48 certified blocks that hold a transaction (`block_market/sequencer.py`, `RECENT_BLOCKS`); the empty blocks between them, two a second, are left out. `Auction.explorer()` gives them in the explorer's shape: height, time, hash, parent, both roots, the signing validators, and per transaction its kind, size, the role that signed it and a short allowlist of public fields (`EXPLORER_FIELDS`). A signer is shown as "medewerker (synthetisch)", "aanbieder" or "deelnemer", never by account name; prompt digests, submissions and signed receipts are not in it. `/api/live/v1/explorer` lists it first when the auction runs, still reduced to the explorer's closed shape; `/verkenner` has a section "Veilinggrootboek" and opens `/verkenner#auction-<height>`. The page of a settlement (`/veiling/tx/<id>`) links to "Bekijk blok N in de verkenner". A block that has left the window of 48 is reported as no longer shown, not as missing.
- **Two cards on the home page** (`index.html`, `app.js`, section `quick`): Veiling (block height, settled jobs, settled credits, queue, last transaction) and Verkenner (the height of each ledger), each with a button to its page. They read the pages' own endpoints every 3 seconds while the home page is in view and are absent when a deployment has neither page.
- **The notice under the Veiling heading is a section** (`auction-notice`), so a deployment can leave it out. The repository's default shows it. The demo host leaves it out at the owner's instruction; the banner on every page still says this is a hackathon prototype and no official government service, and the chat keeps its own line under the message field.
- **Chat logo under its own file names.** The edge cache in front of the host keeps `/chat/chatui/*` for four hours, so a new build under the upstream names (`logo.svg`, `favicon.svg`, `icon.svg`) kept showing the old logo. The patch also writes `nedcompute-mark.svg` and `nedcompute-mark-white.svg`, and the logo component and the page's icon links name those.

**Observed on the demo host, 10 December 2026, about 12:35–12:45 CET** (backend `3fbca2613f38`, chat UI build `hf-4c3e8dbcc6af-20261210g` from `31243ea`):

- Before the switch, the staged backend ran on side ports with the production options. All 29 pages, scripts, JSON answers and logo files answered 200 and none held "fictie" in any spelling. One synthetic chat request settled on measured tokens (436 in, 64 out, 7 credits, Qwen3-8B on the rented GPU in Germany); its receipt linked to a settlement page that linked to block 82 of the auction's ledger, and the explorer answer held that block with a settle transaction signed by "aanbieder".
- After the switch (backend ready after 21 s): the same on the live ports and from outside through the public address, 26 addresses including the chat's pages. A browser on the public site, desktop and phone: the home page shows both cards with live figures; `/verkenner#auction-106` opened and marked block 106; the notice on `/veiling` is not displayed; no script errors.
- The chat panel on the public site in WebKit, desktop and iPhone profile: 51 checks, none failing (stays open through presses, drags and stops; Escape and a press outside close it; a priority model locks the slider; no Models entry).

**Tests, run after the switch from a copy of the commit:** the dashboard scripts `test_dashboard`, `test_auction_view`, `test_audit_view`, `test_government_ui` and `test_live_view` pass; the auction, live-session and block-market suites pass (28 tests); the chat runtime tests pass with one skipped (it needs a pinned Chat UI checkout). Four dashboard scripts had pinned "no image on any page" and the list of files a page loads; they now allow exactly the header logo. Ruff is clean on `tooling` and on the dashboard's error rules. Not run: the full gate (`tooling/scripts/qualify.sh`) on this head, and the three dashboard scripts that need the gate's arguments.

- **Integrator note, block market (#14):** `block_market/sequencer.py` gains `Sequencer.recent`, a bounded in-memory list filled where `refresh` already reads each new certified block. Nothing else in the market changes.
- **Integrator note, portal UI and server:** `server.py` adds the auction's ledger to the explorer answer and serves three more logo files; `auction_view.py` gains `AuctionView.chain()`; `live_view.py` and `live.js` know a third ledger name, `auction`.
- Remaining mock or unknown: unchanged. The auction's ledger in the Verkenner is the same local four-validator ledger as before, shown; it is not a public chain, and a restart of the service starts it again from block 0.
