# Reliability and failure recovery

The initial evidence applies to integration revision `25d21918ed10f6e14c1af5c9f295081b64a55ee8`. **Pass** covers the named synthetic check. **Gap** is an observed discrepancy or source-confirmed missing control. **Open** requires a new environment or an implementation change.

The follow-up at `aef7b9a` confirmed authenticated discovery, the opt-in receipt transaction and persistent certificate tracking. Agent 10 reproduced the same readiness discrepancy and in-process partition recovery. The canonical demo restarts a listener around the same gateway object. It provides evidence for network recovery, while process restart and reconstruction of in-flight work remain open. [Follow-up assessment](README.md#follow-up-at-aef7b9a).

| Fault or condition | Observed behavior and evidence | Recovery requirement | Status |
|---|---|---|---|
| Peer unavailable during planning | The origin omits the peer's old site observations. The first successful poll after reconnection makes the peer visible again. Independent in-process partition test. | Re-poll. Authenticate freshness before relying on peer observations across hosts. | Pass locally. RT-04 open for federation. |
| Deadline expires with all workers occupied | Deterministic clock advances across one, two or five policy windows. Queued work cancels and unknown reservations stay held. | Reconcile unknown work through the owner. Never release just because a window rolled. | Pass locally. |
| Provider accepts work but delivery is unclear | Existing strict runtime tests preserve the unknown state and prevent a replacement logical attempt in the same process. Independent timeout fixture verifies that worker slots stay held. | Persist the attempt and resolve by provider status or accountable operator action. Publish degraded status while all slots are held. | Pass for preservation in process. RT-02 and RT-06 open. |
| Gateway stops while work may have been accepted | Source inspection shows process-local runtime state and a durable one-use live allocation marker. Attempt recovery is unavailable. | Replay a durable dispatch and reconciliation journal before admitting or funding new live work. | Gap. RT-02. |
| Concurrent admission and tight reserve boundaries | Existing concurrent tests pass with real policy. Independent finite-grid check exercises 4,800 combinations of request size, capacity, origin, tier and reserves against a separate arithmetic oracle. | Preserve the atomic receiver check and reservation path. Keep authoritative counters if adding workers or replicas. | Pass for the tested configuration. |
| Fair-share contention and changing capacity | Existing deterministic lifecycle and weighted scheduling tests pass. Queue fairness applies to the modelled demand and nonpreemptive dispatch. | Publish tail wait, service by organisation/tier and the workload assumptions. Validate mixed workloads over multiple windows before promising a starvation bound. | Pass for tested synthetic workload. Production guarantees open. |
| Mock organisation site has no available worker slots | The independent readiness test observes `ready` and two in-flight unknown attempts at `uvo-rc1`. | Report degraded/unavailable and the associated unresolved state. Keep reservations intact. | Reproduced gap. RT-06. |
| Dashboard's upstream is stale or unreachable | Existing Chromium checks keep stale data visibly stale, then refresh when the upstream returns. Strict runtime-to-Chromium check passes. | Preserve source labels and staleness during outage. Monitor clearance on recovery. | Pass locally. |
| Audit replica absent or its state disagrees | Existing tests exercise a three-of-four certificate, durable local last vote and prefix checks. Audit nodes are logical replicas using local files. | Require a valid quorum and preserve each node's durable vote state. Compare consumer checkpoints forward against retained trusted history. | Pass for local logical replicas. Distributed operations open. |
| Hybrid negotiation unavailable or incompatible | Existing exact-head loopback TLS test passes on a capable OpenSSL. The previous trusted runner exposed a rejection-evidence parsing issue. | Fail closed if capability is missing and document the expected unsupported-host skip. | Pass for the standalone test on this host. |
| Dependency resolution differs or CI is unavailable | Local install, reports and cloud integration pass. Default hosted workflow hit account billing limits. Several dependency ranges remain. | Resolve and hash-lock all supported profiles and attach both build and CI results to the tested revision. | Qualified native path. RT-10. |

## Coverage against the assignment

| Area | Evidence and remaining boundary |
|---|---|
| 1 · Malicious or compromised organisation identity | **Source-reviewed.** Credential isolation missing for separate operators. Existing synthetic identity rejection checks pass. RT-01. |
| 2 · Forged capacity or stale peers | **Source-reviewed and locally fault-tested.** Unavailable peers leave planning and return after recovery. Deployment requires authenticated freshness. RT-04. |
| 3 · Duplicate requests or receipts | **Existing tests passed.** Runtime guards in-process IDs and sidecar guards replay in its own store. Transactional combined lifecycle and restart continuity are open. RT-02, RT-05. |
| 4 · Unauthorised cross-organisation inference | **Existing synthetic control passed.** Strict receiver checks demo credentials and sender context. Cross-host identity enforcement remains open. RT-01. |
| 5 · Confidential routing | **Existing synthetic control passed.** The declared local-only class is rejected on a non-owner route. Independent classification authority remains open. RT-03. |
| 6 · Quota and reservation bypass | **Locally tested.** Source review, arithmetic oracle and existing concurrent limits. Independent replicas and restart continuity remain open. |
| 7 · Fair-share manipulation and starvation | **Locally tested within the model.** Existing deterministic dispatch and fairness cases. No adversarial cross-host fairness or real-work starvation bound established. |
| 8 · False capacity and resource accounting | **Source-reviewed.** Status and signed claims have distinct trust levels. Receiver counters cover configured reference work. Physical metering and payment integrity remain open. RT-04, RT-05. |
| 9 · Cryptographic downgrade and revoked keys | **Standalone tests passed.** The strict gateway does not enforce the hybrid registry. RT-01, RT-11. |
| 10 · Audit conflicts and inconsistency | **Standalone tests passed.** Replica prefix and last-vote checks are local. Consumer checkpoint continuity and real multi-host recovery remain open. RT-05. |
| 11 · Partition, crash or delay | **Partition and delay locally fault-tested.** Crash recovery is source-reviewed. RT-02, RT-04. |
| 12 · Ambiguous provider failure or duplicate execution | **Locally fault-tested.** Holds capacity and does not retry blindly within the active process. Durable reconciliation remains open. RT-02. |
| 13 · Concurrent admission and races | **Existing tests passed.** In-process admission and reservation under the receiver lock. No multi-process stress claim. |
| 14 · Malformed or oversized input and exhaustion | **Existing validation tests and source review.** Bounds exist for strict body, message and queue size. Long-running ingress and ledger behavior remain unqualified. RT-08. |
| 15 · Dashboard and evaluation claims | **Independently reproduced.** Wrong Ready flag under uncertain execution. Nine offline report sets reconciled and dashboard checked in Chromium. RT-06, RT-09. |
| 16 · Logs, receipts and metadata privacy | **Local content omission passed.** Metadata disclosure and access boundaries assessed from source. RT-07. |
| 17 · Dependencies and credentials | **Scanned.** No rule-based secret hits or known advisory matches in the scanned inputs. Binaries, provider infrastructure and secret-store state remain outside that result. RT-10. |
| 18 · Reproducibility and deployability | **Locally reproduced.** Native tool and trusted-runner checks passed on named SHA. Default hosted run, release dependency locks and production deployment remain open. RT-10. |
