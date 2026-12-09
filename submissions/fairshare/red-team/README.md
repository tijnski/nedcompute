# OneGov red-team release assessment

The initial review covers `25d21918ed10f6e14c1af5c9f295081b64a55ee8`. The follow-up below records independently verified changes on `aef7b9a689f1e3a05a4d077a0f1c372442902a34`. Both were fetched from `origin/hackathon/integration` and tested in separate worktrees. [Threat model](THREAT-MODEL.md) · [Failure and recovery matrix](RECOVERY.md) · [Run record](../../../worklogs/agent-10.md).

**Decision.** Qualified for a supervised single-host synthetic demonstration with the dashboard degradation limitation disclosed. Hold cross-host federation, confidential workloads, live-inference claims and payable settlement. The current team evidence records authenticated GreenPT EU discovery and an HTTP 402 inference outcome. A successful response under the team-required live profile remains an open release gate. [Runtime evidence](../runtime/evidence/424edb91-d8b7-4479-895d-43590949159f.json). These two sentences describe the evidence at the time of the review. Later team evidence records one bounded request that completed with HTTP 200 on `glm-5.3-flash`: [runtime evidence](../runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json).

**Severity.** Critical requires observed or directly established severe impact in the authorized deployment. High identifies a release-blocking trust or continuity gap. Medium identifies material degradation or a missing control with additional prerequisites or bounded scope. Low identifies reproducibility or evidence defects. Informational records a verified limitation or positive control. Security gaps below are source-confirmed control gaps. Operational exploitability remains unverified.

## Findings on the initial review revision

### Critical

No Critical finding established on the reviewed synthetic, loopback configuration.

### High

**RT-01 · Gateway credentials lack organisation-level blast-radius containment.** The strict adapter receives maps of all configured client, peer and critical credentials. Its HTTP path uses bearer checks on loopback. Membership, key revocation and hybrid verification operate in separate components. An organisation/process compromise is consequential if this layout is used for independent operators. Likelihood is conditional on a compromised host or process. Before federation, scope private credentials to one principal, isolate trust domains, authenticate peers with audience-bound identities and make revocation effective at admission. [Credential construction and request handling](../../../tooling/inferentienet/providers/gateway_runtime.py#L69) · [Hybrid registry](../../../tooling/inferentienet/post_quantum/signing.py#L375).

**RT-02 · Ambiguous execution has no durable runtime reconciliation.** Attempt IDs, reservations and outgoing decisions are in memory. An indeterminate result holds capacity in the current process. The live allocation marker prevents accidental reuse of the same named allocation in its local state directory, while leaving individual provider outcomes and liabilities unrecorded across restart. A crash or operator recovery could strand work or lose the evidence needed to rule out duplicate execution or spend. Persist dispatch intent, provider identifiers, outcomes and conservative liability. Require reconciliation before reopening capacity or issuing a replacement allocation. [Receiver lifecycle](../../../tooling/inferentienet/runtime_admission.py#L50) · [Origin lifecycle](../../../tooling/inferentienet/providers/gateway_runtime.py#L389) · [Allocation guard](../../../tooling/inferentienet/providers/config.py#L32).

**RT-03 · Workload classification is asserted at the client/gateway boundary.** Logic applies destination rules to the declared class and separates critical credentials. There is no independent binding of that class to an authorised workload policy in the strict path. Before processing confidential workloads, derive permissible classes and destinations from an organisation-managed workload profile and record its authorisation. Likelihood rises when clients classify material themselves. Impact is unintended cross-organisation disclosure. The fixed GreenPT input fixture is an additional separate control. [Parsing and routing](../../../tooling/inferentienet/providers/gateway_runtime.py#L149) · [Receiver policy](../../../tooling/inferentienet/router.py#L179).

### Medium

**RT-04 · Planning consumes peer capacity without authenticated freshness.** A new request fetches status and skips unavailable peers. Trust in the returned capacity data rests on configured loopback origin, organisation and policy checks. Authoritative receiver admission bounds its own reservations. Under a wrong local peer observation or inconsistent configuration, the residual impact is incorrect planning, lost service and retry pressure. Verify signed, audience-bound, expiring observations from enrolled peers, apply catalogue ceilings and attach measurements and provenance. [Peer snapshot intake](../../../tooling/inferentienet/providers/gateway_runtime.py#L238).

**RT-05 · Signed accounting and distributed audit are separate from runtime dispatch.** The sidecar has replay, confirmation, dispute and local checkpoint controls. Hybrid freshness and replay state use a separate store, and the hybrid certificate verifier has no client-persisted view of the latest trusted checkpoint. Authentic signatures identify the claim's issuer. They leave the underlying execution and metering to other evidence. Risks materialize when the components are composed or their outputs are used for payment. Require crash-safe ingestion, separately validated metering, a consumer-persisted checkpoint and an explicit cutover policy before settlement. [Receipt and settlement code](../trust/store.py#L184) · [Hybrid verifier](../../../tooling/inferentienet/post_quantum/audit_quorum.py#L162) · [Integration caveat](../post_quantum/README.md#agent-5-compatibility-and-responsibilities).

**RT-06 · A mock organisation site can show Ready with zero execution slots available.** Reproduced with deterministic backend timeouts. Both slots at `uvo-rc1` held unresolved outcomes and the snapshot reported `ready`. Queued work expired and the reservations remained, so the correctness gap is the readiness signal. Set organisation provider status and an operator-readable reason from actual available slots and unresolved work. Likely when all slots are occupied by unresolved work, with impact on operator triage and the demo's claims. [Readiness producer](../../../tooling/inferentienet/providers/gateway_runtime.py#L580) · [Regression test](tests/test_reliability.py).

**RT-07 · Dashboard and audit metadata can reveal operational patterns.** Prompt and reply text were absent in a normal synthetic snapshot. Inspection shows detailed routes, classes, timestamps, identifiers and usage remain visible at loopback observation routes. This is bounded on a single demo host. Exposure becomes material when those views are shared with other users or replicas. Enforce audience-specific access, aggregate or delay operational views, and define retention for per-request records. [Observation routes](../../../tooling/inferentienet/gateway.py#L428) · [Snapshot metadata](../../../tooling/inferentienet/runtime_admission.py#L277).

**RT-08 · Ingress and recovery have unqualified availability limits.** The strict runtime bounds JSON body size, message size, output and queued work. The server is threaded per connection, and the attempt ledger has a fixed in-memory ceiling. Queue expiry covers work that has yet to start. A slow or long-running deployment still needs request-read bounds, bounded concurrency at ingress, and a durable expiry/reconciliation policy for terminal and ambiguous records. That matters for availability even with legitimate traffic in a long-lived pilot. [HTTP server](../../../tooling/inferentienet/gateway.py#L428) · [Receiver lifecycle](../../../tooling/inferentienet/runtime_admission.py#L91).

### Low

**RT-09 · The main evidence narrative mixes historical and current status.** The README introduction recognises the integrated scheduler and GreenPT adapter, while its baseline status table presents those capabilities as unavailable. The exact-head rerun verified nine reports. Fair-share on-time offered work was 49.98% versus 53.28% naive on `drukke-dag`. Label historical sections with their revision and review per-organisation protection alongside the aggregate result before presenting it. Successful live inference remained unverified at the reviewed revision. [README](../../../README.md#what-the-prototype-demonstrates) · [Run record](../../../worklogs/agent-10.md).

**RT-10 · Clean-build inputs and hosted CI evidence need a single release record.** The hosted default workflow was blocked by the account billing/spending gate. The trusted cloud integration workflow passed on the reviewed SHA. Its interpreter is pinned while several installed dependencies are version ranges. Capture a hash-locked environment per profile, attest installed versions, and maintain dependency and credential scanning in the release build. [Starter validation](../../../.github/workflows/validate.yml) · [Trusted integration](../../../.github/workflows/gcp-onegov-integration.yml) · [Tooling dependencies](../../../tooling/pyproject.toml).

### Informational

**RT-11 · Hybrid TLS downgrade test passes at the reviewed revision.** The review reran the local suite with a capable OpenSSL. The previous trusted runner failed the combined test stage, and the trusted runner succeeded at the revision with the TLS reporting fix. This exercises the standalone handshake's hybrid key establishment and refusal behavior on loopback. Gateway transport, endpoint PKI and independent institutional quorum remain open. [TLS demo](../../../tooling/inferentienet/post_quantum/tls_demo.py) · [Trusted runner result](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48281378269).

## Follow-up at aef7b9a

- **RT-04 partially addressed.** Discovery now requires the existing peer credential. The combined runtime check covers authorised discovery and missing/mismatched identity, and Agent 10's partition test independently verifies that the planner sends an authorised identity and discards observations during outage. Advertisements still lack signed freshness and peer-response provenance suitable for independent operators.
- **RT-05 partially addressed.** The new opt-in bridge validates both receipt encodings and writes replay state and the ledger event in a local transaction. The semantic quorum and persistent consumer tracker demonstrate retained checkpoint continuity. The gateway still does not wire these controls into inference. Production metering, signer independence and proof of settlement remain open.
- **RT-06 remains open.** The independent test reproduced the same `ready` signal with both slots unresolved on both revisions. The High findings remain open after reviewing the runtime delta.
- **RT-09 addressed in the root release narrative.** Current architecture and evidence are clearly labelled in the revised README. Native attempt histories and the expanded scenario set improve the evidence behind operational claims. The busy-day result still calls for a trade-off explanation.
- **RT-10 partially addressed.** The new qualification entry point pins direct dependencies, audits the resolved environment, runs Chromium and replays simulation artifacts. Full transitive hash locks and the default hosted billing gate remain open.

The expanded local qualification passed at `aef7b9a` with 324 existing tests and 18 verified simulation reports. The independent suite passed six cases and reproduced one expected failure. The default hosted workflow was blocked by the account billing gate. The expanded trusted workflow was queued at review close. [Run record](../../../worklogs/agent-10.md#follow-up-on-aef7b9a).

## Reproduce the independent checks

From the repository root with the tooling development dependencies installed, run the scoped suite. It uses no sockets or provider credentials and needs no separate test dependency.

```bash
PYTHONPATH="$PWD/tooling:$PWD" python -m pytest submissions/fairshare/red-team/tests -q -rx
```

## Integration disposition

The integrator changed the strict runtime snapshot to report a degraded site when unresolved work occupies all execution slots. Reservations remain held. RT-06 now runs as an ordinary required test, with no expected-failure marker, on the integration branch. Agent 10 should independently retest the new revision. RT-01, RT-02 and RT-03 remain open for inter-organisation deployment.

Qualify a future production release in order. Establish the enforceable identity and workload boundaries, then durable dispatch and reconciliation, then signed observations and authorised operational reporting. Require independent tests on the new integration SHA before closing any finding. This branch carries the review and tests while owners retain responsibility for implementation changes.
