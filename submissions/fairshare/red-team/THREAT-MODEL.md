# OneGov independent threat model

The original review covers integration revision `25d21918ed10f6e14c1af5c9f295081b64a55ee8`. At follow-up revision `aef7b9a`, peer observation reads require a demo bearer credential and the opt-in trust components add a receipt transaction and a persistent checkpoint tracker. The operational boundaries below still apply.

## Trust boundaries and protected assets

- **Client to origin gateway.** The origin controls client access and associates a request with an organisation. The data classification and task supplied with the request influence routing. Protect prompt and response content, classification, request identity and access to critical capacity.
- **Origin to receiving gateway.** The planner consumes peer observations. The receiver authoritatively checks destination policy, reserves reference work and dispatches. Protect principal identity, freshness, authoritative reservations, execution status and idempotency across retry and failure.
- **Receiver to provider.** A provider may accept work before the caller learns the outcome. Protect the provider credential, approved input boundary, spend allocation, billable usage and supplier reconciliation. A local marker protects reuse of a named GreenPT allocation on the same state directory.
- **Runtime to dashboard and evidence.** The read-only dashboard consumes metadata about workloads and institutions. Protect access, retention, integrity and the meaning of readiness, measurements and uncertainty. Evaluation independently consumes fictional demand and reference-work coefficients.
- **Trust sidecar to audit replicas and verifiers.** Trust modules exercise operator-approved identities, claim intake, countersignatures, append-only checkpoints and hybrid verification on local logical replicas. Protect roster and key control, replay state, prior roots and business semantics. These modules are outside strict gateway request enforcement.

## Threat actors and failures

Consider a compromised organisation or local gateway process, an authenticated client with improper workload entitlements, a peer reporting incorrect capacity, a provider whose result or usage differs from its claim, an operator with access to allocation or replica state, and an observer of dashboard or audit metadata. Model ordinary failures such as a receiver restart, a peer partition, lost responses, skewed clocks, a provider timing out after possible acceptance and multiple callers sharing the same capacity.

## Invariants for qualification

1. Authenticate each request to a specific principal and audience. Enforce that principal's allowed classification, route and tier at the receiving boundary. Reject revoked identities and stale observations before relying on them.
2. Keep local-only inputs at the owning organisation. Limit GreenPT requests to the explicit, public synthetic profile. Keep prompt and answer bodies out of operational views and logs.
3. Keep the receiver's external and noncritical reservations within the same hard reference-work limit. Charge admitted work once. Reconcile ambiguous work without releasing spend or scheduling a replacement prematurely.
4. Bind business receipts to the execution identity and attempt. Persist the transition from provider intent to resolution. Keep replay state and the audit append recoverable as one operation. Verify a new checkpoint against a retained trusted prior checkpoint.
5. Attribute every measurement to its source. Display missing observations and unresolved executions honestly. Include all original work in the evaluation denominator. Reference work represents configured simulation units.

## Review boundary

Local checks use synthetic fixtures, in-process faults and existing loopback tests. Dependency and CI checks query package/advisory or repository metadata. The security findings use source inspection and defensive controls as evidence. Operational exploitability, multi-host failover, real membership, real government workloads, successful live inference, production metering and billing remain unqualified.
