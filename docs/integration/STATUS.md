# Integration status

[Draft PR #1](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1) tracks `hackathon/integration`. All twelve original workstreams were integrated at `b413677`: the ten ordinary contributions plus the compute market and confidential audit. The **release candidate** `hackathon/release-candidate` added pull requests #5 to #12 on top of it and was merged into the integration branch on 9 December at 21:34 CET ([pull request #13](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/13), merge commit `ea40bf0`, candidate head `dbcf337`). Its follow-up, with the open pull requests #14 to #19, the chat on the block-driven market and a demonstration engine for the demo host, was merged with [pull request #17](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/17) on 10 December. [What was combined and how](RELEASE_CANDIDATE.md). Promotion to `main`, public submission and production use remain gated by the [release checklist](RELEASE_CHECKLIST.md). Official upstream remains `govtechnl/onegov3-inferentie-netwerk@c81608da3e368592b72e409346fea0f96d481634`.

## Current combined qualification

The complete local qualification of the candidate's follow-up head **`a33bf7ce209b1a8b5ac4954709b67657343cb550`** passed with exit status 0 on 9 December 2026, from a clean checkout. The adopted head was qualified before it at `3825795` with 552 Python and 14 gateway tests. [Observed results](RELEASE_CANDIDATE.md#observed-results)

| Local stage | Recorded result |
|---|---|
| Python suite | 563 passed, no failures or skips |
| OpenAI-compatible gateway suite | 15 passed, no skips |
| Separate trust suite | 22 passed |
| Scenario replay | All comparison scores and evaluation artifacts reproduced byte for byte |
| Backend and UI alignment | Capability discovery, actual market response, profile navigation, fixed report timestamps and source failure/recovery passed |
| Browser and accessibility | Gateway, audit, live demo and explorer pages: keyboard/focus, responsive layouts and automated axe checks passed |
| Actual runtime/browser | Displayed security status and request counts match the secure mock gateway snapshot |
| Audit replay | 7 certified blocks and 3 proofs independently verified |
| Live profile selftest | An open and a sealed job each finished with a verified proof; the replica was held by 4 validators |
| Static, Go, dependency and history checks | Passed; no known dependency vulnerabilities or secret leaks found |

The portal now links the configured market and audit modules, separates active borrowing from completed work, distinguishes chosen routes from completed requests, and treats live configuration separately from a completed provider response. Recorded reports preserve their own timestamps. [Discovery contract](../../submissions/fairshare/contracts/portal.md)

The local environment uses Python 3.15.2, OpenSSL 3.5.10 1 Dec 2026 and go1.26.8. On Linux, the self-hosted Google Cloud runner passed the same gate on the adopted candidate, `ea40bf0`, on 9 December at 21:47 CET ([run 48399192878](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48399192878)); its tree differs from `3825795` in documents and workflow files only. The follow-up head `a33bf7c` passed there as well ([run 48405577346](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48405577346)). Hosted validation is still refused by the account's payment/spending restriction before the first step; a re-run on 9 December at 21:14 CET was refused again ([run 48385948163](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48385948163)). No infrastructure limit or unrelated job was changed.

The [portal/backend qualification](../../evidence/integration/20261209-portal/README.md) of `711e3fe3` (475 Python tests) and the earlier [combined run](../../evidence/integration/20261209-combined/README.md) of `33d2d891` remain historical evidence for those revisions.

## Integrated profiles and remaining boundaries

- **Ordinary federation:** four strict mock gateways, local and peer routes, local-only refusal, receiver protection, authenticated capacity, listener outage/restart and the seven-page runtime dashboard. Hybrid mTLS and signed native receipts remain connected to actual mock dispatch. Manual assistive-technology qualification remains open.
- **Compute market:** a separate launch profile adds four local validators, signed offers, internal credit escrow and receipt-based settlement over mock government routes. The simplified quorum log has one sequencer and no view-change protocol.
- **Physical compute:** a worker profile of the market runs one approved synthetic chat workload on enrolled Apple Silicon workers, and market validators can run as separately enrolled nodes. Both need hardware and operator configuration and are outside the gate's default path. [Physical compute](PHYSICAL_COMPUTE.md) · [Distributed validators](DISTRIBUTED_VALIDATORS.md)
- **Confidential audit:** another launch profile adds encrypted local records, registrar attestations, Groth16 batch proofs, an organisation-scoped auditor API and managed-record expiry. Confidential financial settlement is unavailable. The vault lifecycle does not erase native runtime receipt copies or legacy market transactions; automatic runtime generation teardown is still open. An opt-in blob ledger commits to an encrypted replica of each audit interval on the audit ledger and keeps the ciphertext as a prunable sidecar at the validators for at most 720 hours. Ciphertext is not stored inside blocks. [Design and limits](../../submissions/fairshare/zk-audit/BLOB_LEDGER.md)
- **Live profile:** one command follows a synthetic job from a portal form through the gateways, the market ledger and the audit ledger, with a block explorer. Open classes settle per job on the market ledger; sealed classes are audited only. [Live profile](../../submissions/fairshare/netcompute-live/README.md)
- **OpenAI-compatible gateway:** one organisation's API with mandatory auditing, credit reservation and provider payouts on its own ledgers. It runs the secure mock runtime only and can be started inside the live portal with `--api`. [Gateway](../../submissions/fairshare/openai-audit/README.md)
- **Not enrolled:** the two rented vLLM workers are in no scheduler or ledger, and their host is outside the EU. In the auction's synthetic chat profile they can write the answer text as a demonstration engine, with the mock runtime's accounting and a simulated answer as fallback. The HELD adapter is a fixture-tested client seam. [Rented workers](DUAL_GPU_VLLM.md) · [HELD adapter](../../submissions/fairshare/held-adapter/README.md)

These are separate job paths in one codebase and one portal. They pass one gate; they are not one system. [What is still separate](RELEASE_CANDIDATE.md#what-is-still-separate)

Native receipts and registrar attestations use Ed25519 + ML-DSA-65; peer key establishment uses hybrid TLS. Outer market/audit transactions and validator votes are classical Ed25519 by default and Ed25519 + ML-DSA-65 when the genesis asks for it; the live profile asks for it, the gateway's credit clearing and the distributed validator nodes do not support it. Groth16 is classical with a development trusted setup. Integration does not establish post-quantum security for the entire network. [Current architecture](CURRENT_ARCHITECTURE.md)

The bounded GreenPT EU smoke test remains separate live evidence: HTTP 200 on `glm-5.3-flash` at `25d27e6a53bb08bf609b0121243d82f6179a2c68`, with 29 input and 64 output tokens reported for the public synthetic fixture. No new live-provider result is claimed by this combined mock qualification. [Sanitised provider evidence](../../submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json)

## Benchmark interpretation

Same-input policy 0.2 simulations use the share of all originally offered reference work completed within its tier norm. On `drukke-dag`, naive reached **53.28%**, coordinated **51.71%** and fair-share **49.98%**. The execution agency's interactive results were **30.78%**, **26.04%** and **23.39%** respectively. Ministry, province and municipalities each reached 100% on interactive work in the two coordinated modes. The fair-share trace records 53,617 attempts for 7,936 original chunks. Agent 8's optional `deadline-spread` planner reached **83.32%** on the same busy-day workload at integration revision `060cad56836e820254dcfed66695ca95eb565fdd`, with the same critical trace. Its p95 completed-chunk delay rose from **5.88 to 9.29 simulated hours**. Retain the current runtime policy pending review of that trade-off. [Paired evidence](../../evidence/integration/060cad5/busy-day.json) The simulated workload units cannot establish physical accelerator or energy savings.

## Maintainer handoff

The [agent matrix](AGENT_MATRIX.md) records ownership, included tips and deliberate reference-branch exclusions. [Blockers](BLOCKERS.md) records remaining gates. [Decisions](DECISIONS.md) documents the trust branch selection, strict capacity access and evaluator compatibility.
