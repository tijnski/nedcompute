# Architecture and threat model

## Boundaries

Four loopback gateways each own an admission runtime, a TLS credential and a hybrid signing identity. They share one owner-provisioned SQLite security database. The database is the serialization point for identity changes, replay records, execution fences and receipt acceptance. The authority that provisions credentials and the host that runs SQLite are trusted. Collaborating gateways can lie about capacity or execution. The receiver still applies its own admission policy and the audit log records attributed claims.

```mermaid
sequenceDiagram
    participant App as Local client
    participant O as Origin gateway
    participant R as Receiving gateway
    participant D as Local registry and ledger
    participant A as Audit replicas
    App->>O: Authenticated chat with job and attempt IDs
    O->>D: Claim job and attempt
    O->>R: mTLS and signed capacity challenge
    R->>D: Verify active identity, signatures and replay
    R-->>O: Signed policy and capacity bound to challenge
    O->>R: mTLS and signed inference binding
    R->>D: Validate and reserve execution fence
    R->>R: Authoritative scheduling, admission and execution
    R-->>O: Response and hybrid receipt
    O->>D: Accept receipt, consume replay marker and append audit leaf
    O-->>App: Completion after commit
    D->>A: Replicate immutable receipt prefix
    A-->>D: Persist and verify at least three hybrid checkpoint votes
```

## Enforced checks

- **Peer impersonation and downgrade.** Each peer proves possession of a certificate chaining to the local CA. Its exact fingerprint must match the registry entry for the active hybrid key and expected organization. The certificate check happens before sending or dispatching application payloads. TLS 1.3 has a single allowed key exchange group, and both endpoints require the negotiated group and ALPN. The application rejects individual missing, invalid or unexpected signatures. TLS endpoint certificates use classical ECDSA. The post-quantum properties here are hybrid key establishment and hybrid application signatures.
- **Capacity manipulation and replay.** Capacity queries use a one-use challenge. Both signatures cover the announcement's challenge, policy version and digest of the returned status. Wrong-policy, expired, wrong-audience or altered responses never enter the router's peer snapshots. Query and response replay markers use separate typed namespaces.
- **Request and receipt substitution.** The signed request binds origin, receiver, job, attempt, policy, selected site, model, execution mode and a salted commitment to the body and routing headers. The receipt adds a salted commitment to the completion response. Federated salts travel only within the TLS exchange. Local salts stay in process memory. Live verification checks the persisted execution binding, fresh signatures, registered identities and the pending job. Receipt approval binds the reply as received. Provider execution and metering require independent evidence.
- **Duplicate dispatch and crash recovery.** The origin registers its attempt before dispatch. The receiver records a durable execution fence before entering admission. Only a definitive rejection can release a job for a fresh attempt, and an attempt ID remains consumed. Provider I/O runs outside the SQLite transaction. If a completion is uncertain or the process dies after dispatch, the fence survives and the job stays unresolved. Receipt replay state, completion state, unique origin/job and origin/attempt bindings, and the audit leaf commit together under SQLite `BEGIN IMMEDIATE` and `synchronous=FULL`. A process-death test interrupts after the writes and before commit. Recovery verifies that all writes rolled back and that one valid receipt can subsequently commit.
- **Audit tampering.** The native receipt leaf includes the entire signed envelope. Four distinct audit identities use separate replica and vote databases. Each voter checks the replicated receipts against retained keys and receipt indexes before signing the same checkpoint. The verifier checks a pinned roster, three distinct hybrid votes, the retained prefix and a versioned SHA-384 inclusion proof. The paired SHA-256 root uses Agent 5's tree rules over the same secure receipt prefix. The new ledger starts at a pinned empty anchor. The legacy receipt bridge and semantic checkpoint profile remain available for their own legacy ledger format.
- **Confidentiality, budgets and settlement.** The original router and authoritative receiver retain their classification, capacity, queue, priority and fairness rules. Cross-organization provider execution is mock in this profile. Local GreenPT use retains the original bounded budget and reconciliation behavior. A secure receipt records an accepted claim and creates no payable balance. Unknown amounts stay unavailable and signed mock receipts never incur a payment. The existing Agent 5 settlement rules and standalone legacy settlement ledger remain intact.
- **Disclosure.** Persisted claims contain policy metadata, opaque IDs and commitments. Prompts, answers, commitment salts and credentials stay out of receipt leaves, dashboard snapshots and qualification evidence. The proof endpoint is an operator CLI. Keep exported proofs and the persistent state within the authorized operator boundary.

## Residual risk

The CA, registry, four gateways and all four audit nodes are on one host. The 3-of-4 certificate demonstrates distinct hybrid votes over a replicated prefix. It gives no independent organizational custody, distributed consensus, trusted timestamp or external rollback resistance. A privileged operator can replace local state. Clock accuracy and durable local filesystem behavior are assumptions.

A malicious gateway can deny service, misreport utilization or allege execution it did not perform. Signed receipts record the executor's claim. Waiting for an audit quorum is separate from request completion and pending coverage is visible in the snapshot. Request rows can describe receiver observations. Secure status counts identify the claims accepted by the registry and covered by the audit checkpoint. The audit checks log semantics against the local authoritative receipt indexes. This model cannot independently reconstruct or prove model execution.

Loopback app and dashboard traffic relies on local host isolation. Admission counters remain runtime state and a process can lose live in-memory reservations. Durable execution fences and the existing one-use provider allocation markers prevent automatic replay or budget reuse. Reconciliation of ambiguous attempts and key or ledger recovery require an operator. This prototype has no automated retention or cross-host registry replication. High-volume exposed or real-data operation needs separate qualification.
