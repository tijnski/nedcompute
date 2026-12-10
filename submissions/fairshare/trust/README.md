# Optional cryptographic trust layer (Agent 5)

**Status:** implemented and synthetic-testable; integrated in the cumulative source as a separate module (see the [current architecture](../../../docs/integration/CURRENT_ARCHITECTURE.md)). No real government deployment, live GreenPT execution, production invoicing, or HELD connection is demonstrated.

The architecture is inspired by HELD's separation of work, verifiable claims and accountability. It does not depend on HELD, cryptocurrency, a blockchain, or consensus on the inference path.

## Run

From the repository root, with Python >= 3.10 and OpenSSL >= 3 supporting Ed25519:

```sh
python3 -m unittest discover -s submissions/fairshare/trust/tests -v
python3 -m submissions.fairshare.trust.demo
```

No new shared Python dependency. The trust sidecar uses standard-library SQLite, SHA-256 and OpenSSL's Ed25519 CLI. It needs no API token, real data or network access. The demo creates ephemeral synthetic keys (owner-only permissions), one source database and four separate replica databases in a temporary directory. Roots and signatures vary between demo runs because keys are generated afresh; serialization and state transitions are deterministic for the same inputs and keys.

## What the module demonstrates

| Capability | Implementation |
|---|---|
| Identity | Four synthetic organisation IDs; explicit operator-approved enrollment with Ed25519 proof of possession; unique keys; persistent irreversible revocation. |
| Capacity | Signed organisation, sorted model IDs, integer reference-work capacity, policy version, sequence, issuance and expiry. Reject stale, future (beyond 5 seconds), duplicate/out-of-order and revoked claims. Maximum lifetime 120 seconds. Receiver admission is still authoritative. |
| Receipts | Executor gateway signs a completed usage claim. The shared logical `request_id` is the job ID; `attempt_id` is unique within this ledger. Include model, provider, mode, token counts, cost, tariff, policy, completion time. Unavailable numbers stay null. |
| Persistent audit | SQLite append-only events, atomic writers, owner-only file on POSIX. SHA-256 Merkle leaf and node domain separation, compact inclusion and prefix-consistency proofs, explicit network and ledger context. |
| Checkpoint | Four distinct logical audit identities with their own keys and replica files. Three valid signatures on exactly the same tree size/root form a certificate. A node checks its local replica, prior signed root and consistency proof before signing. |
| Settlement | Only confirmed, non-disputed, non-local claims with known payable costs. Integer micro-EUR, atomic batch, zero-sum bilateral net positions, no repeated attempt or double-payment of logical job. Mock and live labels are kept separate. |
| Disputes | Pending -> confirmed (payer signature); pending/confirmed -> disputed (counterparty signature); disputed -> confirmed (both counterparties sign the identical resolution). Confirmed -> settled (operator calculation). Actions are bound to receipt hash and monotonic version. |
| Privacy | Exact schemas, no prompt or response fields, no provider request ID or free-text dispute reason. Dashboard projection contains aggregate counts and net balances only, plus checkpoint. |
| Future HELD | Optional `HELDAdapter` protocol in `audit.py`; a future worker may anchor an attested checkpoint. No implementation, call or chain dependency. |

## Architecture

```mermaid
flowchart LR
    R["Router and receiving gateway"] --> I["Inference backend"]
    I --> U["Return response to caller"]
    I -. "completed metadata only; optional outbox" .-> W["Trust sidecar worker"]
    W --> L["Authoritative append-only log"]
    L -. "append-only suffix (demo: local copy)" .-> A["Four audit replicas"]
    A --> C["3-of-4 signed checkpoint"]
    L --> S["Confirmed receipts / integer settlement"]
    S --> D["Aggregate trust summary"]
    C -. "future optional adapter" .-> H["HELD"]
```

The optional outbox/worker is an integration boundary, not implemented in the existing gateway. It must not be used as a synchronous precondition for inference. If the primary or audit replicas are unavailable, inference policy remains independent. Missing accounting evidence must surface as missing/pending; never fabricate a receipt or a zero cost.

## Signed data and proofs

- `crypto.canonical`: restricted JSON primitives with ASCII keys, sorted keys, compact separators, ASCII escapes and integers within ±(2^53−1); no floating-point numbers or NaN. This is a versioned encoding profile, **not** a general RFC 8785 implementation.
- Ed25519 signs the domain-separated canonical object containing both signer ID and payload. The payload includes kind, network ID and ledger ID. Keys are lowercase hex raw 32-byte Ed25519 public keys; signatures lowercase hex 64 bytes.
- `ledger.checkpoint()`: kind, network ID, ledger ID, size, SHA-256 root. Merkle empty root is SHA-256 of empty input; leaves hash 0x00 plus canonical event bytes; internal nodes hash 0x01 plus child hashes. Tree split is at the largest power of two strictly smaller than the size.
- `ledger.inclusion_proof(index)` returns event, index, proof, checkpoint. Verify the canonical event against the size/root of a **trusted** checkpoint with `merkle.verify_inclusion`.
- `ledger.consistency_proof(old_size)` returns old and new checkpoints and a compact proof. Verify `merkle.verify_consistency(old_size, new_size, old_root, new_root, proof)`. An empty old tree gives no nontrivial historical assurance.
- A verifier must have an independently provisioned roster of exactly four different audit keys. `CheckpointQuorum.verify(checkpoint, votes)` requires three or four unique configured signers. Duplicate nodes, signatures from unknown nodes, mismatched roots and insufficient votes fail.

An individual valid signature authenticates a claim under a registered key. A payer confirmation authenticates acceptance of that same claim, not a sensor measurement. A checkpoint certificate authenticates the replicated log root, not the truth of events, completion of inference, token counts, tariffs, legal compliance or settlement finality.

## Settlement and failure semantics

All financial fields use integer micro-EUR (1 EUR = 1,000,000 micro-EUR). Conversion from exact decimal EUR is provided by `adapter.exact_eur_micros`; ambiguous binary floats, fractions smaller than one micro-EUR and overflow are rejected instead of rounded silently. An unknown cost is null. Estimated costs are not payable. For live-labelled records, both token counts must be present and provider-reported; this branch exercises only synthetic records.

The executor gateway is responsible for a claim even if it uses GreenPT EU; its signature is not a GreenPT signature. The original organisation must sign the exact receipt hash. Self-claims are allowed as local records but cannot enter inter-organisation settlement. Confirmed and settled receipts are distinct. Settlement is an administrative calculation with no transfers, bank calls, external billing or cryptocurrency.

An exact repeat of an accepted receipt is idempotent and does not append another event. A changed claim with an existing attempt ID is rejected even with a valid signature. Distinct attempts of the same original request may be recorded, but only one can be confirmed/settled; a conflicting disputed attempt blocks automatic payment. The prototype deliberately does not resolve actual costs of ambiguous overlapping executions automatically. Unresolved disputes stay disputed. Corrections, rejection/withdrawal, partial billing, post-settlement reversal, and administrative adjudication need a later governed workflow. A revocation freezes un-settled bilateral claims involving the revoked organisation, and does not erase historical evidence.

## Security assumptions and limitations

- The primary is an authoritative single log writer, not a decentralised orderer. The demo's four logical replicas share a laptop, have separately generated keys and separate databases, but **do not** demonstrate independent organisations, network partitions, TLS, distributed availability, Byzantine fault tolerance or real consensus. A 3-of-4 certificate is a threshold of ordinary independent signatures, not a threshold signature scheme. Two offline nodes prevent a new certificate; they do not stop inference.
- Replica sync compares the existing prefix byte-for-byte; it copies canonical events and does not independently validate all business claims. Nodes validate their local root and extension of their persisted last vote. Dishonest/colluding signers, stolen keys, operator-approved false claims, alternate job IDs, or a replaced replica/vote database are not prevented. Retain prior signed roots externally and exchange certificates to detect truncation or equivocation; there is no gossip or fork-resolution protocol.
- The SQLite append-only triggers block normal updates, deletes, replacements and gaps, not privileged database administrators. Owner-only file mode is not encryption at rest. The event projection trusts a locally validated primary; do not restore an arbitrary database without independently checking retained checkpoints. One database/ledger is the duplicate-payment boundary; cross-ledger clearing is not implemented.
- Enrollment and revocation are local trusted operator calls, not authenticated production administrative endpoints. Key rotation, HSM custody, certificate federation, authenticated transport, secure clock service, enrolment governance and rollback-resistant storage remain future work. Revoked keys cannot re-register in this demo.
- The signed receipt is a **proof of attribution**, not a proof of useful work or independent inference verification. Counterparties can misreport work, costs or policy. There is no remote attestation, execution proof, model integrity proof, metering validation, or tariff recalculation by auditors.
- Signed capacity is a fresh claim, not proof of actual GPU telemetry, reservation or admission. The recipient scheduler's hard policy and reservation stay authoritative.
- This is a small-demo implementation: log projection and Merkle generation scan existing events; OpenSSL subprocesses are invoked per signature. No throughput/latency/production scalability claim. A production worker needs durable delivery, backpressure, incremental indexing, audited crypto key handling, observability and separately benchmarked limits.

## Metadata privacy

Only synthetic records are used. Exact times, organisation-to-organisation routes, model IDs, reference workload, token counts and costs may nevertheless reveal operational patterns or sensitive workloads, even without prompts. Opaque identifiers may become personal data if linked to people or another system. Never embed names, emails, case numbers, document IDs or user identifiers in signed IDs. The runtime adapter accepts only bounded technical identifiers from approved configuration and should generate opaque request/attempt IDs; the module cannot infer whether an identifier encodes PII.

The shared audit log contains signed metadata and public keys, not secrets, prompts or answers. It is not public; replicas need role-based authorisation, encrypted transport and storage, limited retention, access auditing and a clear legal/administrative basis. An append-only history complicates erasure; do not admit real personal data. Share aggregated, delayed or coarse capacity/settlement views where appropriate; do not make underlying leaves public. A Merkle root alone may still be sensitive or enable confirmation attacks against guessed low-entropy inputs. Do not send it to a public chain without a separate governance and privacy decision.

See [INTEGRATION.md](INTEGRATION.md) for precise handoff and [worklogs/agent-5.md](../../../worklogs/agent-5.md) for verified evidence.
