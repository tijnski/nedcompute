# ADR: confidential compute auditing with expiring evidence

**Status:** implemented as a synthetic prototype on `hackathon/confidential-audit-zk`. Reviewed internally by an independent reviewer ([record](REVIEW.md)); not externally reviewed. Not production ready. No legal certification is claimed.

**Decision in one sentence.** Individual jobs are inspectable by an authorized organisation auditor while their encrypted evidence exists, for at most 30 days. After that, only approved aggregate totals and the proofs already accepted on the permissioned ledger remain verifiable, and the private data needed to identify a job is gone.

Related: [circuit specification](SPEC.md) · [review record](REVIEW.md) · [measurements and prover choice](BENCHMARK.md) · [key governance](KEY_GOVERNANCE.md) · [data inventory](DATA_INVENTORY.md) · [retention matrix](RETENTION.md) · [deployment and DPIA inputs](DEPLOYMENT_DPIA_INPUTS.md)

## 1. Assurance matrix

| Statement | Established by | Not established |
|---|---|---|
| A gateway issued a receipt | The existing hybrid verifier: Ed25519 and ML-DSA-65 under the issuer key that was authorized at acceptance time (`journal.verify_receipt`) | That the signed statement is physically true |
| A record belongs to an admitted audit batch | The registrar's hybrid attestation of the interval commitment, accepted by the ledger, plus the proof relation over that exact commitment | Validators do not see or verify hidden receipts. They trust the registrar |
| Reported totals follow the accounting rules | Constrained integer arithmetic, tariff and policy bound to the governed root, complete coverage of the interval ([SPEC](SPEC.md) §6) | Correctness of the tariff itself |
| An attempt is counted once | Durable registration keyed by attempt, one sequence number per event, one accepted transition per epoch, transaction nonces | — |
| Every registered event in a closed interval is covered | The interval commitment binds cursor, declared gap, count and every record in order. The hidden cursor must continue from the previous state | Compute that never reached the journal |
| A provider ran a particular model or used particular GPU resources | **Not established** by a receipt or by this proof | — |
| Every copy of content has been erased everywhere | **Not established** by a ledger entry, a proof or a purge receipt | — |

Completeness is **relative to the admitted source journal**. To narrow the gap towards the runtime, execution intent is durable before dispatch, and an intent without a terminal state is registered as an attempt with unknown outcome and unknown usage.

### Accounting semantics

Logical jobs, execution attempts, delivered receipts, completions, billable events and usage measurements are separate counters. A retry is a second attempt of the same logical job. Only a completed or partial attempt with known usage is billable, and that rule is a circuit constraint, not a prover choice. Failed, cancelled, rejected and unknown attempts stay in the totals. `mock_token_estimate`, `provider_reported` and `independently_measured` units are summed separately. Unknown usage is encoded as absent and counted as `unknown_usage_attempts`; it is never zero. Corrections are appended as explicit adjustments that reference the original event. They are counted separately and never rewrite history or add compute.

## 2. Two audit capabilities

1. **During retention.** An organisation auditor can look up a job and its attempts and see destination, model, policy and tariff version, outcome, usage with measurement source, charge or adjustment, the native receipt re-verified under its historical key, and whether the event's commitment is included in an attested, proven interval (`service.py`). Content needs a separate role and a stated purpose, and exists only if a content rule with an explicit audit purpose was configured.
2. **After expiry.** The same lookup answers `unavailable_or_expired`. Nothing is reconstructed from logs, backups or ledger transactions. No lookup table survives, so an expired job and one that never existed are indistinguishable. Every accepted proof still verifies from public artifacts, and published cumulative totals stay checkable against the accumulator chain.

We do not promise both at once for the same job.

## 3. Privacy boundary and migration

### Explicit profile boundary

The audit runs as a separate ledger profile, `onegov-audit/v1`, on the existing quorum log. It has its own genesis and therefore its own chain identifier: transactions and votes of one profile cannot be replayed on the other. `chain.rules()` selects the state machine by genesis version, and the v1 market remains the default with unchanged behaviour and replay.

The legacy v1 market state stores per-job metadata on-chain: job reference, class, tier, task, estimates, site, price, timestamps and receipt hash. Deleting blobs cannot fix that. So:

- A v1 genesis may declare `sealed_classes`. A bid in a sealed class is rejected before it becomes a transaction (`confidential_profile_requires_audit_path`). Existing genesis documents have no such key and keep their state roots.
- A gateway with the audit sink installed refuses to dispatch sealed classes through the market adapter.
- **The new profile does not erase historical v1 transactions or copies.**
- **Confidential financial settlement is unavailable.** The audit profile proves charge totals and moves no credits. Sealed classes cannot use v1 escrow. This combination is deliberately not offered rather than routed through v1.

Minimum follow-up for settlement: an institution-level batch settlement transaction on the audit profile that moves credits between organisation accounts by the proven `charge` delta of a batch, with the per-provider split proven as additional hidden totals against authenticated balances. That needs a second stream per provider, or per-counterparty totals in the circuit, and the existing dispute rules.

### What a replicated record may contain

Four closed transaction shapes exist (`ledger.py`), each checked with a strict field allowlist at ledger admission:

| Transaction | Fields |
|---|---|
| `source` | organisation stream, epoch, revision, source commitment, the governed policy root the interval was normalized under, digest of the verification policy, registrar's hybrid attestation |
| `batch` | stream, epoch, governed circuit identifier, proof, new accumulator commitment, batch commitment, gap bit |
| `disclose` | stream, epoch, opening of the cumulative accumulator |
| `govern` | proposal, action, subject, value (circuit registry entry or policy document) |

No prompt, output, personal identifier, employee account, job or attempt identifier, blob location, access token, commitment opening or individual receipt fingerprint enters a transaction. Individual record commitments are not on the ledger either: only a blinded root over a batch.

Decision on public input versus ledger state: the proof's public statement is seven field elements. `domain`, `policy_root`, `source_root` and `prev_acc` are *not supplied by the proof submission*: the ledger takes them from authenticated state. `new_acc`, `batch_commitment` and the gap bit come from the transaction and are bound by the proof. The circuit identifier selects a governed key; a submission cannot bring its own.

The policy root is the one the registrar named in its signed source attestation, and the ledger accepts that name only if it is the current governed tariff, or the one it replaced while a governed grace window is open (default one hour). So a prover cannot pick a convenient tariff, and a tariff change by three organisations does not strand intervals that were already normalized. After a change the pipeline stops accepting new work until the registrar is reloaded with the new tariff (`audit_policy_out_of_date`).

### Audiences

| Audience | Sees |
|---|---|
| Public dashboard, consortium observers | Approved cumulative totals, proof envelopes, gap bits, circuit and key identifiers |
| Validators | The same, plus the timing of source and batch transactions and the registrar attestations |
| The organisation's auditor | Its own jobs, attempts, receipts and batch openings during retention; content only with the content role |
| The registrar and prover (the gateway owner) | Full receipts and private records; the prover process sees only the circuit projection, evidence digest limbs and blindings |

A permissioned chain is still replicated disclosure. What validators can still learn: which organisation is active, when it submits batches, how many epochs it has, whether an interval was incomplete, whether a source was re-attested (a witness became unavailable), and the circuit capacity as an upper bound on batch size.

### Disclosure policy

Counts and totals are hidden in commitments. They become public only through `disclose`, which opens the *cumulative* accumulator of the *latest* epoch. The ledger refuses a disclosure unless, since the previous disclosure, the attempts form a full cohort of `min_cohort` (default 5), and the billable completions and the adjustments are each either zero or a full cohort. Per-batch totals are never published. This covers:

- **Small cohorts.** A batch of one stays committed. The organisation's own auditor can open it privately during retention.
- **Subtraction.** Only cumulative checkpoints exist, and consecutive checkpoints must differ by a full cohort, so two reports cannot be subtracted to isolate fewer attempts.
- **Timing.** The cursor and counts are hidden, and each interval has a blinding, so an empty interval is indistinguishable from a full one. By default intervals close on activity, so the time of an attestation still shows that work arrived. With `cadence_s` the pipeline closes an interval on a fixed cadence, empty or not, and never earlier.
- **Unusual usage.** Not solved by a threshold. A cohort of five with one extreme job still hints at it, and a split inside a cohort, such as usage per measurement source or an outcome count of one, can describe a single event. Deployments should combine reporting periods for small teams.

No statistical noise is added to billing quantities.

## 4. Private evidence and commitments

The private record schema `onegov-audit-record/v1` and its canonical positional encoding are in `records.py`. Unknown usage is absent, not zero. The `requester` field exists and is always empty in this prototype, because the runtime authenticates organisation-scoped workload grants and not individual employees. Organisation-level metadata can still identify people in small teams.

Raw prompts and outputs are disabled by default. A content rule with an explicit purpose enables bounded retention for chosen workloads. Content is encrypted before and outside the registry transaction, has its own shorter deadline, and zero retention persists nothing. The record then carries a commitment to a content manifest.

**Content predicate.** The manifest digest is computed by the origin gateway over the request it dispatched and the result it accepted. The result is bound to the executor's signature through the receipt's result digest, checked by the existing runtime at acceptance. The proof binds the record to that manifest commitment. It does **not** prove knowledge of the content preimage inside the circuit, and it makes no claim about semantic classification, absence of personal data or correct model execution.

**Hiding.** The record commitment is a Poseidon2-based hash with a fresh uniform blinding. It is binding, and computationally hiding under a pseudorandomness assumption on Poseidon2. It is not a perfectly hiding commitment, and a salted hash must not be relabelled as one. Deployment restriction that follows: individual record commitments stay off the ledger. We did not introduce a Pedersen-style commitment, because the homomorphic property was not needed for cumulative-only disclosure and it would add elliptic-curve arithmetic to every row.

## 5. Authenticated source of the witness

A prover-chosen root over invented records would be worthless even with correct arithmetic. The bridge is `journal.py`:

1. The registrar verifies each native receipt with the existing hybrid code and the issuer key authorized at acceptance: both signatures, issuer, audience, policy version, key epoch, job and attempt linkage, workload authorization, and freshness judged at the *recorded acceptance time*, not at a later clock.
2. It normalizes the accepted fields into the versioned record and registers the event idempotently under the next sequence number in a durable ordered journal.
3. It closes an interval and signs its commitment, epoch, revision and a digest of the verification policy with a governed hybrid registrar identity pinned in the ledger genesis.
4. The ledger verifies that attestation and stores the commitment. The proof is then checked against exactly that commitment.

Who sees what: the registrar sees full receipts and private records and signs roots. Validators verify the registrar's signature and nothing inside the commitment. Running the registrar next to the gateway on one host is role separation, not independent institutional custody.

Receipts are valid for at most 300 seconds. Historical verification uses the acceptance context the runtime recorded while the receipt was eligible, so an arbitrarily backdated receipt is not accepted. Historical public keys are preserved; expired private evidence is not preserved for convenience.

Repeated delivery is ignored; a genuine additional attempt has its own attempt identifier and is registered. Evidence for an attempt whose deduplication mapping has expired is refused as stale, so those mappings can be deleted without letting old jobs be registered again.

## 6. Prover

gnark 0.16.5 in Go, Groth16, one bounded relation. Default curve BLS12-381, with BN254 measured as the efficiency baseline. The reasoning and all measurements are in [BENCHMARK.md](BENCHMARK.md). In short: BN254's classical security is commonly estimated near 100 bits, below a 128-bit target, so we do not label it a 128-bit choice. BLS12-381 is the stronger classical candidate and its measured cost on this circuit is modest. Neither is post-quantum, which this task accepts for the proof system only.

The proof exemption does not extend to the rest of the system. Native receipts and the registrar attestation keep hybrid Ed25519 + ML-DSA-65 signatures. The market transaction and validator vote layer is classical Ed25519, so the network as a whole is not post-quantum secure. Signing a weak proof later does not repair its soundness.

The Python side talks to one local worker process over pipes (`prover.py`): empty environment, private working directory, stderr discarded, request and response size limits, a deadline per request, and a kill-and-restart lease on timeout. Witness data never appears in arguments, environment, files or diagnostics, and never leaves the host.

## 7. Runtime durability

The audit is wired into the execution lifecycle, not into a success handler:

- `registry.start_outgoing` writes the audit-outbox intent in the same SQLite transaction that fences the attempt. If durable intake cannot be guaranteed, that transaction is refused and the gateway rejects the request.
- `accept_receipt`, `reject_outgoing` and `note_outcome` write the terminal outbox event in the same transaction as the runtime's own state change.
- Delivery is at-least-once; registration is idempotent. Registration fixes the sequence number first, stores the opening with an idempotency key, then publishes the journal row, so a crash at any point resumes with the same sequence number and the same blinding.
- The pipeline (`pipeline.py`) advances through separate durable states: registered → interval closed → source attested → proved → transition finalized. A lost ledger acknowledgement is reconciled against ledger state instead of resubmitted. Financial settlement is a further, separate state that this profile never reaches.
- Proving is asynchronous and outside every admission lock. `Pipeline.run` is the scheduler loop a deployment runs; the demonstration and most tests step it explicitly. The queue is bounded: when unproven events exceed the limit, when the evidence vault is unhealthy, when the governed tariff changed, when the pipeline stops refreshing its health gate, or when the runtime generation is past its limit, new work is refused.

Existing invariants are untouched: receiver admission stays authoritative, the critical reserve stays inside capacity, credit conservation is unchanged, an ambiguous execution keeps its hold and is never retried elsewhere, and no refund or adjustment path exists without an authorization verifier.

## 8. Retention

Details and evidence are in [RETENTION.md](RETENTION.md). The decisions:

- Maximum 30 × 24 hours from the first persistence of the private item, on trusted server UTC time. Derived items inherit the earliest source deadline. Nothing restarts the clock.
- Fresh random data key per object, wrapped under an hourly epoch key that is destroyed when its epoch ends, so an old backup cannot revive expired content.
- Expiry is enforced on every read and key release, independent of cleanup.
- A proof backlog is not a retention exception. An opening that expires before its proof is deleted. The lost events are then declared as a gap: the proof advances the cursor past them, counts them as `gap_records`, and sets the public gap bit. A gap covers only events whose opening is gone, never a usable neighbour, and a storage error is not treated as an expiry. Nothing is fabricated and nothing is kept.
- Earlier erasure revokes access at once, blanks the identifiers in the journal, and cancels pending witness use, including a finished proof that was not yet submitted. It is sticky: a registration in progress or a result that arrives later cannot bring anything back. An attempt erased while still in flight keeps its sequence position and is later declared as an unproven event.
- An adjustment copies identifiers of the attempt it corrects and therefore inherits that attempt's clock. Content digests are salted, and the salt exists only inside the encrypted content, so a digest that outlives the content cannot confirm a guessed prompt.
- Physical deletion, unlike refusal on read, happens when the pipeline's scheduler loop runs. A missed bound is reported, not hidden.

**Open gate.** The pre-existing native runtime ledger and its audit replicas hold full receipt envelopes and forbid row deletion. They can only be purged as a whole runtime generation. The pipeline refuses new work once a generation is older than its limit, but rotation and teardown are an operator action that is not automated here.

**Optional replica at the validators.** A chain may enable a blob ledger at genesis. It does not move private data onto the ledger: the ledger commits to the digest, the one fixed size and the expiry of an encrypted bundle per finalized interval, the validators hold the ciphertext as a sidecar that they delete at that expiry, at most 720 hours after the block, and the key stays in the organisation's vault with the deadline of the earliest record. Writing the ciphertext itself into a block was rejected, because a block cannot be deleted and the protection of an expired record would then rest on a key and a cipher for good. See [BLOB_LEDGER.md](BLOB_LEDGER.md).

## 9. Remaining limitations

- Receipt authenticity is not metering truth. All usage in the demo is a mock token estimate.
- The registrar is trusted for verification and normalization. Completeness is relative to its journal.
- The gateway owner's prover sees the circuit projection of every record.
- Organisation, batch timing, epoch count, gap bit and re-attestation are visible to validators.
- The trusted setup is a single-party local development setup. A ceremony is planned, not executed.
- Storage deletion claims cover the managed local vault only. No claim about SSD overwrite, unmanaged backups or copies an auditor made.
- The proof system has classical security only.
- Consensus is four validator processes on one host with a single sequencer, a static roster and no view change. A partially prepared block can halt the log for good. The audit profile adds a dependency on a verifier helper process to block validation, which makes that more likely; see [REVIEW.md](REVIEW.md), H6.
- The registry holds at most eight verification keys for the life of a chain. A new setup for the same circuit shape is registered under a labelled identifier.
