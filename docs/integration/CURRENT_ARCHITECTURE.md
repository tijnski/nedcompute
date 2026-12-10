# NetCompute: integrated architecture

**Source snapshot, 9 December 2026.** The cumulative branch combines the ordinary federation at `fc9abe0`, the compute market at `70e8460` (merge `33b04b8`) and confidential audit at `34e613d` (merge `17f4b96`). The release candidate then added the live profile, the OpenAI-compatible gateway, the physical compute profile, opt-in hybrid ledger signatures and the opt-in blob ledger; see [what was combined](RELEASE_CANDIDATE.md). This describes the integrated source and its boundaries. Exact executed revisions and results belong in the [evidence index](EVIDENCE_INDEX.md). The [initial architecture](../team/ARCHITECTURE.md) is retained as historical design.

## Shared gateway and its profiles

Four synthetic government organisations keep their own gateway, classification policy and receiving capacity limits. Hard policy filters precede placement and pricing. `bijzonder` stays at its owner; `vertrouwelijk` may use an authorised government peer under the demo policy. The receiver makes the final admission decision. An ambiguous execution retains its reservation until reconciliation.

| Profile | Entry point | Data flow and boundary |
|---|---|---|
| Ordinary federation | `python -m submissions.fairshare.demo` | Authenticated local or peer request → admission → mock execution → durable receipt → operational dashboard. The legacy bearer profile is an explicit option. |
| Compute market | `python -m inferentienet.onchain_market.demo` | Signed offer and authorised bid → policy/fair-share choice → credit escrow → existing secure gateway dispatch → verified execution receipt → atomic settlement. The demo executes government local/peer mock routes. |
| Confidential audit | `python -m inferentienet.confidential_audit.demo` | Gateway intent and terminal event → durable outbox → encrypted private record and registrar interval → Groth16 batch → validator verification → authorised auditor lookup. This is a separate ledger profile selected by genesis. |
| Live profile | `python -m inferentienet.netcompute` | One submitted synthetic job followed through routing, market reservation, mock execution, receipt, settlement, audit registration, proof and finalization, with an explorer of both ledgers. Both ledgers use hybrid signatures, and its audit ledger uses the blob ledger. Open classes settle on the market; sealed classes are proven only. |
| OpenAI-compatible gateway | `python -m inferentienet.openai_audit`, or `--api` on the live profile | Authenticated Chat Completions with mandatory auditing, credit reservation and provider payouts on its own audit and market ledgers. It runs the secure mock runtime only. |

Use the [root quickstart](../../README.md#quickstart) for the environment and the [profile commands](../../README.md#additional-demo-profiles) for the portal views. Ordinary pages use the gateway snapshot; optional `/markt` and `/audit` routes mount the corresponding read-only views. Depending on the launcher the portal also mounts `/demo` and `/verkenner` (live profile), `/gateway` (inference audit) and `/rekeninfrastructuur` (physical compute). Three routes accept one bounded POST each, only when their backend is mounted: the live job request, the content request of the inference-audit page and the local compute run. The market, audit and native runtime ledgers are distinct stores. The audit profile does not make confidential jobs payable through the legacy per-job market; sealed classes are rejected on that route.

The shared portal now discovers its supplied profile and validated optional summaries through `GET /api/config`. Overview, settlement and security presentation keep the refreshed gateway snapshot separate from the recorded market and confidential-audit observations. Navigation exposes only the mounted valid modules. The recorded pages share the NetCompute navigation and display their original observation times. This presentation adapter does not combine the underlying ledgers or create a missing backend module. [Portal discovery and interpretation contract](../../submissions/fairshare/contracts/portal.md)

The GreenPT adapter belongs to the ordinary runtime and has [one recorded, bounded live EU request](../../submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json). That receipt is separate evidence from the mock demonstrations. The market and audit flows do not establish live external-provider settlement or physical GPU savings. GreenPT is not on the path of the live profile or the OpenAI-compatible gateway. Two Vast.ai vLLM workers on a host outside the EU were measured and are not enrolled in any scheduler or ledger ([handoff](DUAL_GPU_VLLM.md)). The [HELD adapter](../../submissions/fairshare/held-adapter/README.md) is a fixture-tested client seam that is not wired into any gateway.

## Opt-in physical compute profile

Registered worker sites can execute the approved synthetic workload on dedicated private inference runtimes. The independent profile enrolls public worker keys and makes the worker validate certified dispatch, persist its own replay fence and sign settlement locally. The [distributed validator profile](DISTRIBUTED_VALIDATORS.md) extends this with four node-local voting keys, independent replicas and authenticated private sequencer RPC. The physical market uses the same receiver admission and hybrid receipts with its own replayable genesis profile. A separate path registers real runtime counters in the Groth16 audit pipeline. See the [physical compute operations guide](PHYSICAL_COMPUTE.md) for the trust boundary, independent replay, Linux adapter and evidence.

## Cryptographic boundaries

| Layer | Implemented mechanism | What it establishes |
|---|---|---|
| Secure peer transport | TLS 1.3 hybrid `X25519MLKEM768` key establishment and mutual authentication | The configured local peer transport profile; independent cross-host custody remains unqualified. |
| Native execution receipts | Ed25519 + ML-DSA-65 dual signatures | An authorised issuer signed the accepted receipt. It is not independent proof of physical model execution. |
| Registrar source attestations | Ed25519 + ML-DSA-65 dual signatures | The registrar attested the source interval bound to the audit statement. |
| Outer market/audit transactions and validator votes | Ed25519 by default; Ed25519 + ML-DSA-65 when the genesis asks for it | Actor authentication and a 3-of-4 certificate over the proposed block. The default signatures are not post-quantum secure. The [opt-in hybrid mode](../../submissions/fairshare/onchain-market/README.md#hybrid-signatures-on-the-ledger-opt-in) requires both signatures on every vote and transaction and is used by the live profile; the recorded market and audit demonstrations keep the default. |
| Confidential usage proof | Groth16, default BLS12-381, development trusted setup | The specified bounded usage/accounting relation for the committed inputs. The proof system is classical and the production ceremony has not run. |

The ledger is a simplified quorum log with one sequencer and four local validator processes. Each validator replays transitions and signs its matching commitments. A partially prepared conflicting proposal can stop progress; there is no view-change protocol or general Byzantine-liveness qualification. A hybrid receipt inside a classically signed transaction does not make the entire blockchain post-quantum secure. See the [market protocol](../../submissions/fairshare/onchain-market/README.md#block-protocol-and-operational-limits) and [audit trust decisions](../../submissions/fairshare/zk-audit/ADR.md).

## Storage and retention

| Store | Contents | Retention boundary |
|---|---|---|
| Audit ledger | Blinded source commitments, registrar attestations, batch/running commitments, proofs, governance and permitted aggregate disclosures; with the blob ledger enabled also the digest, fixed size and expiry of each encrypted replica | Replicated immutable history; no managed private job records or encrypted job blobs are stored here. |
| Validator sidecars, only with the blob ledger enabled | One encrypted, fixed-size bundle of each finalized interval's private records; ciphertext only | Held by the validators next to the ledger and deleted at the stated expiry, at most 720 hours later. The key stays in the organisation's vault. |
| Audit vault and registrar journal | Encrypted event records, receipts, optional synthetic content, private openings and job mappings | Access deadline at most 30 days from first persistence; managed purge and key lifecycle described in the retention matrix. Expiry tests use an injected clock. |
| Native runtime ledger and replicas | Existing per-attempt state and receipt envelopes | The audit profile cannot delete these rows. The generation gate stops intake; it does not rotate or destroy the generation. Automatic teardown remains unimplemented. |
| Legacy market ledger and exported/unmanaged copies | Per-job market transactions or copied evidence | Outside the managed audit erasure lifecycle. |

Previously accepted audit proofs can still verify after the managed private records expire. This does not establish that all copies across the system have been erased. The opt-in [blob ledger](../../submissions/fairshare/zk-audit/BLOB_LEDGER.md) does not put ciphertext into a block: the audit ledger commits to an encrypted replica, and the validators hold it as a sidecar and delete it at expiry. The live profile enables it; the recorded audit demonstration does not. [Data inventory](../../submissions/fairshare/zk-audit/DATA_INVENTORY.md) · [Retention matrix](../../submissions/fairshare/zk-audit/RETENTION.md)

## Source and qualification map

| Component | Source or implementation guide |
|---|---|
| Routing, admission and runtime | [Runtime](../../submissions/fairshare/runtime/README.md), [admission contract](../../submissions/fairshare/contracts/admission.md) |
| Hybrid gateway execution | [Secure runtime](../../submissions/fairshare/secure_runtime/README.md) |
| Market transitions and certified replay | [Market package](../../tooling/inferentienet/onchain_market/), [market guide](../../submissions/fairshare/onchain-market/README.md) |
| Confidential audit intake, vault, proof pipeline and API | [Audit package](../../tooling/inferentienet/confidential_audit/), [circuit specification](../../submissions/fairshare/zk-audit/SPEC.md) |
| Full combined verification | [Qualification command](../../tooling/scripts/qualify.sh), [revision-specific evidence](EVIDENCE_INDEX.md) |

All default demonstrations use synthetic workloads and mock inference. Cross-host operations, independent key custody, a production trusted setup, complete runtime retention and confidential financial settlement remain open. The governance arrangement is a [pilot proposal](../team/GOVERNANCE.md). Source integration does not itself close these gates or establish a legal or production qualification.
