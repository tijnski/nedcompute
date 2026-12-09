# Agent integration matrix

State before the release candidate: this matrix does not list the live profile, the opt-in hybrid ledger signatures, the blob ledger, the OpenAI-compatible gateway, the physical compute profile, the Vast.ai measurement or the HELD adapter; see [what the release candidate combined](RELEASE_CANDIDATE.md). Remote branch inventory checked 9 December 2026. All ten ordinary implementation branch tips are ancestors of `fc9abe0`. The market was then merged in `33b04b8`, followed by confidential audit in `17f4b96`; both preserve the later GreenPT and browser fixes from `fc9abe0`. A short commit identifies a revision in this repository. Branch-level evidence and combined evidence are linked separately in the [evidence index](EVIDENCE_INDEX.md); source integration alone is not a new qualification result.

| Agent | Latest contribution | Integrated revision | Qualification and dependency |
|---|---|---|---|
| 1 · Fair-share scheduler | `cfce937` | `cfce937` via `2e85dcd` | Combined scheduler lifecycle, admission and simulation. Benchmark gaps under saturation remain open. |
| 2 · Runtime and GreenPT | `c4fb2ee` | `c4fb2ee` via `8afb969`, strict status integration in `3a22f2a` | Real loopback HTTP with mock execution. The bounded GreenPT EU `glm-5.3-flash` request completed under integration. [Evidence](../../submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json) |
| 3 · Dashboard | `0e766d3` | `0e766d3` via `d09e514` | Combined runtime snapshot and browser tests. Native report consumer supports current and historical formats. |
| 4 · Evaluation | `ce12e01` | `ce12e01` via `8d1ae8c`, native history in `1a9ed44` | Original workload, request counts, native attempts and retry state reconciled. Governance proposal also integrated. |
| 5 · Distributed trust | `5a05ee5` | `5a05ee5` via `0acbca7` | Synthetic Ed25519 enrollment, receipts, settlement and semantic replay. The alternative `7c9f89c` review branch has a competing layout and stays a reference. |
| 6 · Post-quantum security | `71d798e` | `71d798e` via `94e13b8` | Synthetic atomic bridge, semantic quorum, replay/downgrade checks. TLS is a separate loopback proof. The secure mock runtime uses a distinct signed native ledger. Cross-host deployment is unqualified. |
| 7 · Government UI/UX | `df91973` | Seven-page portal with hybrid snapshot compatibility | Chromium direct links, keyboard, reflow, reduced-motion, fixture and recorded-evidence checks are required. Manual assistive-technology qualification remains open. |
| 8 · Performance optimisation | `68ec540` | `68ec540` via `4698ff1` | Optional simulator planner and paired benchmark. Deadline-spread improved on-time work while increasing p95 delay. Critical trace, receiver policy and original workload checked. |
| 9 · Secure runtime integration | `e9c3f34` | `e9c3f34` via `11fb61f` | Hybrid mTLS mock peers, signed capacity, durable receipts and checkpoint coverage integrated. Single-host custody, reconciliation and cross-host deployment remain open. |
| 10 · Independent red team | `13309d9` | `13309d9` via `fbc881f` | Independent review on `25d2191` and `aef7b9a`. Three High production findings open. RT-06 fix passes the inherited test; independent retest pending. |
| 11 · Economics and sustainability | No dedicated ref found | — | Fictional tariff and settlement examples from Agents 4/5. Physical energy, GPU utilisation and savings remain unmeasured. |
| 12 · Governance and compliance | No dedicated ref found | — | Agent 4 pilot covenant/SLA and decision rights integrated. Roles and classification remain proposals for participant approval. |
| 13 · Jury and AI Techscan | `9d827c1` | Criterion findings and improvements incorporated | Private audit validates M1–M4 for prototype/design scope and identifies M5 as blocked. Rehearsal scores are internal estimates. Official intake remains open. |
| 14 · Demonstration and presentation | No dedicated implementation ref found | — | Canonical demo and six-slide PDF prepared for review. Private third-party slide reference `a65647e` stays on its private branch. |
| Compute market | `70e8460` | `70e8460` via `33b04b8` | Optional four-validator credit market, mock gateway execution, escrow and receipt-based settlement. Branch qualification remains revision-specific; see combined evidence separately. |
| Confidential compute audit | `34e613d` | `34e613d` via `17f4b96` | Separate audit-ledger profile, encrypted managed records and Groth16 proof verification. Requires Go 1.26.8+. Native runtime retention, trusted setup and confidential financial settlement remain open gates. |

## Deliberate reference branches

`hackathon/distributed-trust-pinned-review@7c9f89c` is an alternative implementation of the canonical trust paths. `hackathon/private-presentation-references@a65647e` contains third-party slide reference material. `hackathon/techscan-audit@9d827c1` contains internal scoring and research whose applicable findings are already incorporated. These branches remain outside the cumulative source; they are not missing runtime workstreams. The UI tip from PR #2 (`df91973`) is already in the cumulative history.
