# OneGov permissioned compute market

This profile is an optional synthetic demonstration of credit-backed inference, integrated in the cumulative source. Four local validator processes certify the blocks. Four existing OneGov gateways enforce the same receiver rules and use their existing hybrid mTLS path for peer inference. The demo leaves the original runtime and seven dashboard pages available through their normal entry points.

## Start and verify

Use the repository [quickstart](../../../README.md#quickstart) to install Python 3.15 with hybrid-capable OpenSSL and the pinned qualification dependencies. From the repository root, run:

```bash
PYTHONPATH="$PWD/tooling:$PWD" .venv-secure/bin/python -m inferentienet.onchain_market.demo --dashboard
```

Open the printed loopback **Computemarkt** URL. The report shows a finalized run. The existing dashboard continues to read the live loopback mock gateway snapshot. The validators, databases and synthetic keys are kept in a temporary directory. Ctrl+C exits the portal and cleans it up. For a finite run and an export, use:

```bash
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m inferentienet.onchain_market.demo --output /tmp/onegov-market.json
.venv-secure/bin/python -m inferentienet.onchain_market.demo \
  --verify /tmp/onegov-market.json --genesis "$TRUSTED_ONEGOV_GENESIS"
.venv-secure/bin/python -m pytest tooling/tests/test_onchain_market.py
```

For a local self-check, use the export's `genesis_hash` as `TRUSTED_ONEGOV_GENESIS`. An external auditor needs the hash from an independently trusted governance channel. The verification command checks certificates, parent links, replayed state roots, final balances and issued credits. The export contains synthetic public keys and signed transactions. Private keys remain local. The [OpenAPI document](openapi.yaml) describes the demo ingress and read-only portal endpoint.

### What the demo shows

1. Genesis fixes the four organisations, four validator keys, gateway receipt keys, policy/world commitment and the 100,000-credit initial allocation. The ministry has 40,000 credits, executive agency 25,000, province 20,000 and municipal cooperation 15,000. Use `--allocations PATH` for another JSON allocation and `--budget-period-days N` for an alternative cap window.
2. An org administrator delegates to a department, team and employee with a 500-credit cap. A synthetic public request enters the authenticated OpenAI-compatible loopback ingress. The market compares eligible offers, escrows credits and dispatches to the selected government gateway. The untrusted HTTP caller cannot choose an organisation. A missing classification, unauthorized client and replay are refused.
3. The provider signs a hybrid market receipt bound to the policy, request, model, attempt, price, estimated usage and native receipt hash. Validators validate both signatures and post the debit, provider credit and unused escrow release atomically.
4. A cheaper fictional commercial offer remains excluded for a confidential request. A special-category classification request executes only at its own site. A synthetic capacity pressure run observes borrowed share, ordinary work deferral and locally protected critical capacity. It cancels test holds after observing the result.
5. The demo stops a validator process, certifies a block with three validators, restarts the missing process and catches it up. It verifies three signed native mock receipts and their separate hybrid audit checkpoint, then measures loaded block production.

## Architecture and ownership

| Boundary | Implementation |
|---|---|
| Ingress and policy | Market code authenticates the synthetic HTTP client. `data/policy.yaml`, the shared router and secure gateway retain classification and receiver authority. Organisation restrictions only tighten the base policy. |
| Scheduling | The market calls the existing fair-share planner with attributed reservations and offers. The runtime verifies placement policy and independently rechecks capacity at the receiver. There is no cross-site automatic retry. |
| Runtime and trust | The adapter calls the existing mock backend through the existing local or hybrid peer path. It verifies the native audit entry before the executing synthetic gateway signs the market attestation. The chain verifies the market attestation against a key pinned in genesis. |
| Portal | `/markt` and `/api/market/v1` are optional on the existing local server. They show issued and available credits, finalized allocations, the tip's commitments and benchmark values from a demo run. Snapshot schema 0.1.0 is shared with the existing UI and requires no new fields. |
| Integration | The market branch owns its model, verifier, demo and tests. The only existing portal change is an optional read-only route mount. The market is integrated in the cumulative source; the live profile and the physical compute profile build on it. |

## Block protocol and operational limits

A local sequencer proposes an ordered block. Every validator independently applies the signed transactions against its local finalized state and votes only for the matching commitments and parent. Its SQLite vote lock is durable before it signs another proposal for that height. Three distinct signatures from the pinned four-member roster form a certificate. A certificate binds the block height, parent, timestamp, transaction Merkle root and authenticated state commitment. The demo returns success after recording the certified block on its available replicas. Resynchronization replays and validates the certificate chain. A commitment proves inclusion relative to the trusted genesis and accepted head.

The implemented protocol is a **simplified quorum log**. With at most one equivocating validator, two 3-of-4 certificates intersect in at least one honest durable signer. Safety assumes independently held keys, no honest rollback of vote state, deterministic validation and a trusted genesis. Availability requires a reachable quorum and a single orderly sequencer. Conflicting partial proposals can stop progress. The prototype has no view-change, fork choice, dynamic admission or validator key rotation. It does not claim general Byzantine fault tolerance. The demo starts all keys and processes from one host under one operator. Multi-host custody, transport and recovery are separate qualification work.

The block cadence is driven by the benchmark loop. Transactions may finalize immediately in the demo service path. Capacity offers are actor-signed. Due expiry runs on each proposed block. A stopped service therefore pauses timeout cleanup until block production resumes.

### Hybrid signatures on the ledger (opt-in)

By default validator votes and actor transactions are signed with Ed25519, as described above. A genesis document can ask for Ed25519 **and** ML-DSA-65 on both, for either ledger profile:

| Genesis | Effect |
|---|---|
| `validators_pq`: one ML-DSA-65 public key per validator | Every block vote is a pair of signatures over the same domain-separated bytes. A certificate needs three such pairs. A vote that carries only the classical signature is refused. The post-quantum roster is part of the genesis, so the chain identifier differs from that of the classical chain with the same validators |
| `pq` on an actor record: the SHA-256 of that actor's ML-DSA-65 public key | Every transaction of that actor carries both signatures and the public key; the key must match the fingerprint. The actor's valid Ed25519 signature alone is refused. An actor registered this way can only enrol actors that are registered the same way |

`chain.hybrid_votes(genesis, validators)` and `chain.hybrid_transactions(genesis, keys)` produce such a genesis and the key pairs. Only the 64-character fingerprint enters the consensus state, which stays within the 64 KiB canonical limit; the 1,952-byte public key and the 3,309-byte signature travel with each transaction and add about 10.6 kB to it in the hexadecimal encoding used here. A certificate of four hybrid votes is about 27 kB.

What this does and does not give: a forged vote or transaction now requires breaking both signature schemes. There is no fallback and no negotiation. It does not change the consensus limits above, it adds no key rotation, and it does not make the Groth16 proofs of the confidential-audit profile post-quantum: their soundness rests on pairing assumptions. A genesis without these keys behaves exactly as before, with the same chain identifier and state roots.

## Economy and roles

Prices are integer credits per 100 milli-RWU. Usage is rounded upward in milli-RWU using decimal versions of the existing fictional model coefficients. Tier multipliers come from the policy catalogue. Compare price after eligibility, receiver limits, the selected tier's delay and local preference. Available credit plus active escrow equals all issued credit. A delegate's cap limits use of an ancestor balance without issuing or transferring credits. Each request jointly checks every ancestor's balance or caps. Fixed duration windows are measured from the Unix epoch. Outstanding reservations count against later windows until resolved. This profile retains unspent credit while delegated usage caps reset each period.

| Actor | State-machine authority |
|---|---|
| Three distinct organisation administrators | Approve the same issuance proposal together. An individual administrator cannot issue credits. |
| Organisation administrator | Delegate to their department, tighten their organisation's policy, revoke scoped descendants or a provider associated with their organisation, resolve scoped disputes. |
| Department administrator | Delegate capped access to a team under their department. |
| Team manager | Delegate capped access to employees under their team. |
| Employee | Bid within granted tiers, dispatch and cancel their reserved work, and open a dispute on dispatched work. |
| Provider | Sign offers for its site, settle completed work with a matching hybrid attestation, and confirm a disputed refund. |
| Auditor | Read the exported demo evidence and verify certificates and state independently. |

Providers can sign a timed offer with `service_rate` in milli-RWU per second and `regular_capacity` in milli-RWU. The regular budget is inside the offer's aggregate capacity. The router checks total capacity, the ordinary budget, provider-local protection and price bounds. For critical work it estimates held and requested work at the applicable provider rate and adds transfer delay. Federated estimates use the provider's allowed external share of its rate. Timed reservations must fit the remaining bid and offer windows. Later bids cannot worsen an existing critical hold beyond its deadline. Dispatch rechecks the remaining time. Legacy offers keep their original capacity-only behavior when no eligible timed offer is available for that bid. A signed rate is a provider claim. The receiver still applies its own authoritative admission rules.

Reserve and budget writes share a block transition. Cancellation and expiry release only undispatched holds. A dispatched but unconfirmed job retains its escrow. A dispute freezes settlement pending an organisation administrator's resolution. Refund requires the provider and consumer administrator to sign the same opaque reconciliation reference. The other resolution permits settlement with a valid receipt. Terminal states reject repeat settlement and refunds. The prototype tracks financially relevant transitions and reasons. Runtime-local executing and completed details are attested as settlement metadata.

Emergency monetary budgets, configurable expiry/rollover of minted balances, discretionary transfers, general participant onboarding, federated audit-role access control and live admin writes are outside this demo. The receiver's critical compute reserve is present. Deferral requires a fresh authorized submission. The demo does not include sustained starvation or continuous-auction qualification.

## Privacy and governance proposal

Use the [team pilot covenant and SLA](../../../docs/team/GOVERNANCE.md) as the legal starting point. Each participant would operate its gateway and validator, own its key custody and service obligations, and accept a recorded accession and change control process. Agree on quorum and incident escalation, workload-classification authority, budget issuance liability, provider review and fees, dispute deadlines and appeal, and a mechanism to suspend or remove an organisation. Draft any required controller/processor arrangements before testing real workloads. Procurement, fiscal secrecy, the AVG/GDPR, BIO2 and EU AI Act require review against the precise pilot scope. Legal, organisational, semantic and technical interoperability are addressed separately in the [team proposal](../../../docs/team/GOVERNANCE.md). [Official legal context](../../../docs/legal-context.md) · [GDPR](https://eur-lex.europa.eu/eli/reg/2016/679/oj) · [EU AI Act](https://eur-lex.europa.eu/eli/reg/2024/1689/oj)

| Threat | Control and residual risk |
|---|---|
| Prompts, answers or credentials leak through the ledger | Closed fields in every transition and synthetic-only HTTP admission. Only a native receipt hash, compact signed claims and opaque IDs enter the chain. Detailed execution evidence remains in the gateway ledger. |
| Shared metadata allows reconstruction of sensitive activity | Counterparties, classification, timestamps, prices and usage remain visible to the validators. Low-entropy hashes and stable identifiers can be correlatable. Real deployments need a visibility design, retention review and a privacy impact assessment before onboarding real identities. |
| Stolen key or compromised provider signs a false claim | Domain and genesis binding, dual receipt signatures, role checks and an exportable audit trail authenticate the claim. The proof cannot establish physical execution. Real custody, key rotation and cross-host provenance remain open. |
| A crash creates two charges, or repeated requests move to another provider | Per-actor transaction nonces, stable job/attempt ID, durable locks, atomic settlement and reconciliation holds. An uncertain inference response stays fenced. |
| Clock abuse or quorum interruption halts work | Validators reject new vote timestamps more than five seconds from their wall clock. Parent ordering and durable locks bound consistency. Coordinated clock operation, independent recovery and conflict resolution need separate design. |

The approved production status of the challenge's four labels and provider assurances must be established separately. The demo's research and commercial catalogue entries are fictional and market-eligible where the policy allows. The dispatcher currently executes government local and peer mock routes only. GreenPT live generation remains gated by the existing funded EU secret and service assurances. No paid call is made.

## Criteria and evidence

[Official criteria](../../../docs/judging-criteria.md)

| Criteria | Demonstration and limit |
|---|---|
| M1, M2, S1 | Four government gateways, local and peer mock execution, exact class/tier/task input, offer and decision record and a versioned policy commitment. Research and commercial execution are unqualified. |
| M3, S2, C1 | Covenant, SLA, review and escalation are documented proposals with the team architecture and interoperability framework. |
| M4, C2 | Integer internal compute credits, delegated caps, receiver protections, escrow and signed settlement. No real monetary transfer or crypto asset. |
| M5 | Source, startup/verification commands and tests are reviewable. Publication of the repository and the formal submission remain owner actions. |
| S3, C3 | Four local validator processes, tested one-node outage/restart and quorum recovery. Cross-host governance, state growth, validator reconfiguration and scaling beyond four are unqualified. |

The measurement covers one machine, with four signed synthetic offers per timed block. It records observed interval, finality, achieved throughput at that offered load, aggregate replica storage and OS process statistics. It does not estimate saturation throughput, physical GPU utilization or energy. The existing [native evaluation](../../../docs/team/EVALUATION.md) measures the earlier routing modes. The [market benchmark and sampled comparison](BENCHMARK.md) compare four modes over bounded probes from all six starter scenarios. A full-day market replay remains open, alongside live provider qualification and a full administration UI.
