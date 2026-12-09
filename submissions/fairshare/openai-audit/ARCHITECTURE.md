# Architecture and verification boundary

```mermaid
flowchart LR
    Client["OpenAI SDK / client"] --> Ingress["Organisation ingress · bearer identity and workload policy"]
    Ingress --> Runtime["Existing secure gateway · fair-share router"]
    Runtime --> Receiver["Existing admission · government mock provider"]
    Runtime --> Vault["Origin evidence vault · expiring encrypted objects"]
    Runtime --> Outbox["Existing runtime outbox"]
    Outbox --> Registrar["Existing confidential-audit registrar"]
    Registrar --> Vault
    Registrar --> Prover["Existing gnark Groth16 worker"]
    Prover --> Validators["Existing audit-genesis quorum log"]
    Ingress --> Portal["Existing portal · scoped status and receipt view"]
```

```mermaid
sequenceDiagram
    participant C as OpenAI client
    participant G as Origin gateway
    participant V as Origin encrypted vault
    participant R as Secure fair-share runtime
    participant P as Local or hybrid mTLS peer
    participant L as Audit quorum ledger
    C->>G: Authenticate, validate and enforce application policy
    G->>V: Fsync salted original request and effective messages
    G->>R: Atomically fence attempt and enqueue audit intent
    R->>P: Route through existing receiving admission
    P-->>R: Completed mock result and hybrid attestation
    R->>V: Fsync observed result and all planned SSE frames
    R->>R: Accept native hybrid receipt and enqueue terminal event
    G->>V: Persist signed MVIA receipt
    G-->>C: Send persisted JSON or buffered SSE frames
    R->>L: Registrar closes source interval, proves and submits batch asynchronously
```

Native receipt acceptance binds the signed result to the authenticated executor. The separate MVIA envelope binds the complete staged input and output to a randomized private audit commitment. The proof pipeline commits a blinded source root and verifies a batch statement on the existing confidential-audit ledger. The two envelopes attest observations made by trusted code. They do not prove physical model execution.

The existing compute-market ledger pins the audit genesis and verifies the quorum certificate and Merkle inclusion before settling an invoice. In the funded profile, the origin transaction holds each request's maximum charge against the on-chain organisation pool and the market pays the provider organisations from a certified batch. The alternative clearing profile transfers the invoice to one configured organisation. For configured validator replication, a finalized proof interval can also publish a commitment to its encrypted sidecar. [Credit and replica flow](SETTLEMENT-REPLICAS.md)

## Proof statement

Use the existing BLS12-381 Groth16 circuit and its development setup. The private witness includes up to the configured interval capacity of blinded audit records, their metering and routing codes, source/usage openings and previous totals. Public inputs include the governed policy root, the blinded source interval commitment and running commitment transition, the stream/epoch binding and gap flag. Validators independently verify the source attestation and proof under the genesis-governed circuit. The [existing circuit specification](../zk-audit/SPEC.md) gives exact field layout, ranges and encoding. The [existing benchmark](../zk-audit/BENCHMARK.md) compares BLS12-381 and BN254. This branch uses the stronger existing curve and measures the 8-row demo.

It establishes consistency of bounded committed rows and aggregate usage under the circuit's eligibility and tariff relation, given the registrar attestation and circuit trust assumptions. A scoped auditor can recompute a retained receipt's leaf and interval membership with its openings. This lookup is authorised audit evidence. The gateway adds no standalone individual ZK membership, identity or budget proof. The circuit constrains codes and stated measurements. It does not inspect a private prompt, verify JWTs, enforce physical sovereignty, reconcile an actual payment, decrypt a vault object, or validate the truth of a provider's statement. Encrypted payload consistency is checked separately by AEAD, the salted manifest and the signed receipt, and by linking that manifest to the retained registrar record.

## Failure boundaries

- Input vault or intake failure refuses dispatch. A rejected receiver attempt still has the originating input and terminal status where an intake transaction exists.
- Output write or native receipt acceptance failure stops the response before the SSE headers. Execution with ambiguous outcome is fenced and the audit pipeline registers it as unknown. The system cannot guarantee full output capture during a storage outage.
- A disconnected client receives no further frames. The backend returns a whole buffer and cannot interrupt remote generation through this API. The retained buffer describes output observed at the gateway, including any parts the client never received.
- Process death after intent leaves a durable row and encrypted input. A recovery pass can record an unresolved ingress row as unknown without rerouting it. If the result reached the vault before the crash, the pass restores its reference and commits the observed output with an unavailable provider attestation. The original secure runtime can block restart if it finds running or ambiguous receiver reservations. Reconciliation remains operator-driven. The demo executable always provisions a fresh generation and is not a restart supervisor.
- Finalised local receipts can precede validator finality. The existing durable outbox and registrar retry the proof transition. A proof error, outstanding work or declared gap remains visible through the live audit state. The HTTP completion status does not mean proof finality or financial settlement.
