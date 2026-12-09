# Integration status

[Draft PR #1](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1) tracks `hackathon/integration`. All twelve implementation workstreams are integrated: the ten ordinary contributions plus the compute market and confidential audit. Promotion to `main`, public submission and production use remain gated by the [release checklist](RELEASE_CHECKLIST.md). Official upstream remains `govtechnl/onegov3-inferentie-netwerk@c81608da3e368592b72e409346fea0f96d481634`.

## Current combined qualification

The complete local qualification of the portal/backend alignment source **`711e3fe37bb38b4d4c399a20e139e2e652d7b1fe`** passed with exit status 0 in **333.7 seconds**. The resulting evidence and status commit adds documentation and evidence only; the `tooling`, `submissions`, `data`, `gateways` and `.github` trees remain those recorded in the manifest. [Current portal evidence](../../evidence/integration/20261209-portal/README.md)

| Local stage | Recorded result |
|---|---|
| Python suite | 475 passed, no failures or skips |
| Separate trust suite | 22 passed |
| Scenario replay | All 18 scenario/mode reports reproduced byte for byte |
| Backend and UI alignment | Capability discovery, actual market response, profile navigation, fixed report timestamps and source failure/recovery passed |
| Browser and accessibility | Gateway and audit pages, keyboard/focus, responsive layouts and automated axe checks passed |
| Actual runtime/browser | Displayed security status and request counts match the secure mock gateway snapshot |
| Audit replay | 7 certified blocks and 3 proofs independently verified |
| Static, Go, dependency and history checks | Passed; no known dependency vulnerabilities or secret leaks found |

The portal now links the configured market and audit modules, separates active borrowing from completed work, distinguishes chosen routes from completed requests, and treats live configuration separately from a completed provider response. Recorded reports preserve their own timestamps. [Discovery contract](../../submissions/fairshare/contracts/portal.md)

The local environment uses Python 3.15.2, OpenSSL 3.5.10 1 Dec 2026 and go1.26.8. Current-head Google Cloud and hosted validation states are tracked on [PR #1](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1). This macOS record does not establish a current Linux pass. Earlier remote runs were constrained by runner capacity and hosted account payment/spending restrictions; no infrastructure limit or unrelated job was changed by this patch.

The earlier [combined run](../../evidence/integration/20261209-combined/README.md) remains historical evidence for `33d2d891` and its documented code-equivalent revisions.

## Integrated profiles and remaining boundaries

- **Ordinary federation:** four strict mock gateways, local and peer routes, local-only refusal, receiver protection, authenticated capacity, listener outage/restart and the seven-page runtime dashboard. Hybrid mTLS and signed native receipts remain connected to actual mock dispatch. Manual assistive-technology qualification remains open.
- **Compute market:** a separate launch profile adds four local validators, signed offers, internal credit escrow and receipt-based settlement over mock government routes. The simplified quorum log has one sequencer and no view-change protocol.
- **Confidential audit:** another launch profile adds encrypted local records, registrar attestations, Groth16 batch proofs, an organisation-scoped auditor API and managed-record expiry. Confidential financial settlement is unavailable. The vault lifecycle does not erase native runtime receipt copies or legacy market transactions; automatic runtime generation teardown is still open. The requested temporary on-chain encrypted blobledger is not implemented.

Native receipts and registrar attestations use Ed25519 + ML-DSA-65; peer key establishment uses hybrid TLS. Outer market/audit transactions and validator votes remain classical Ed25519, and Groth16 is classical with a development trusted setup. Integration does not establish post-quantum security for the entire network. [Current architecture](CURRENT_ARCHITECTURE.md)

The bounded GreenPT EU smoke test remains separate live evidence: HTTP 200 on `glm-5.3-flash` at `25d27e6a53bb08bf609b0121243d82f6179a2c68`, with 29 input and 64 output tokens reported for the public synthetic fixture. No new live-provider result is claimed by this combined mock qualification. [Sanitised provider evidence](../../submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json)

## Benchmark interpretation

Same-input policy 0.2 simulations use the share of all originally offered reference work completed within its tier norm. On `drukke-dag`, naive reached **53.28%**, coordinated **51.71%** and fair-share **49.98%**. The execution agency's interactive results were **30.78%**, **26.04%** and **23.39%** respectively. Ministry, province and municipalities each reached 100% on interactive work in the two coordinated modes. The fair-share trace records 53,617 attempts for 7,936 original chunks. Agent 8's optional `deadline-spread` planner reached **83.32%** on the same busy-day workload at integration revision `060cad56836e820254dcfed66695ca95eb565fdd`, with the same critical trace. Its p95 completed-chunk delay rose from **5.88 to 9.29 simulated hours**. Retain the current runtime policy pending review of that trade-off. [Paired evidence](../../evidence/integration/060cad5/busy-day.json) The simulated workload units cannot establish physical accelerator or energy savings.

## Maintainer handoff

The [agent matrix](AGENT_MATRIX.md) records ownership, included tips and deliberate reference-branch exclusions. [Blockers](BLOCKERS.md) records remaining gates. [Decisions](DECISIONS.md) documents the trust branch selection, strict capacity access and evaluator compatibility.
