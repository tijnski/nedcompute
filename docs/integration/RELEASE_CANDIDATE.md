# Release candidate: what was combined and how

Branch `hackathon/release-candidate`, built on `hackathon/integration` at `b413677` on 9 December 2026. It is a proposal for the integration branch: nothing was merged on GitHub, nothing was pushed to `hackathon/integration` or `main`, the repository's visibility was not changed and nothing was submitted.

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
6. **One test changed in another workstream.** `test_validator_blobs.py` of #8 crafted a commitment that expires after ten seconds. The minimum lifetime now refuses that first, so it uses two minutes and asserts the same refusal for missing ciphertext.

## One command for the portal

`python -m inferentienet.netcompute --api` starts the live session and the OpenAI-compatible gateway in one process and mounts both in one portal: Live demo, Verkenner and Inference-audit, next to the network pages. The API listens on its own loopback port. `tooling/tests/test_netcompute_unified.py` covers it. The physical compute page of #6 and the Vast.ai page of #10 keep their own launchers, because they need hardware and operator configuration.

## What is still separate

The parts are in one codebase and one portal, and they pass one gate. They are not one job path:

- The **live profile** settles open classes per job on the market ledger and proves every job on its audit ledger, with hybrid signatures and replicas.
- The **OpenAI-compatible gateway** audits every request on its own audit ledger and clears credits from audit invoices on its own market ledger. It runs the secure mock runtime only.
- The **physical compute profile** runs real local inference through a worker market profile on its own ledger.
- The **Vast.ai workers** are measured and shown; they are not enrolled in any scheduler or ledger, and their host is outside the EU. They may be used only in a separately permitted synthetic profile.
- **GreenPT** and **HELD** are not on any of these paths.
- The **distributed validator nodes** of #6 run the classical market profile. They were not combined with hybrid votes or with the blob ledger's sidecars.

## Open points for the owner

1. Which blob design is wanted: the commitment-plus-sidecar design here, or ciphertext inside blocks. See `submissions/fairshare/zk-audit/BLOB_LEDGER.md`.
2. #5 names four real public organisations as illustrative mock validators and replaces the sentence that the portal shows no real organisations. That is a presentation decision.
3. Evidence and documents of #6 and #10 contain machine, instance and account identifiers, an SSH host alias and billing observations. See the release check below before the repository is made public.
4. The hosted workflows do not run: the account's payment or spending limit stops them before the first step.

## Observed results

RESULTS
