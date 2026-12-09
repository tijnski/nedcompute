# Credit clearing and validator replicas

PR #8 provides two opt-in extensions for the local synthetic gateway. Keep the existing private identity file and use a new state directory for each run. With the example organisation `gemeenten`, the following starts both extensions and makes `ministerie` the clearing organisation for this generation.

~~~sh
.venv-secure/bin/python -m inferentienet.openai_audit \
  --identity "$scratch/credentials/identity.json" --state "$scratch/clearing-demo" \
  --replicate-blobs --settle-to ministerie
~~~

Use the printed API URL and the organisation's authorised credential. Submit eight text completions through the existing endpoint to fill one configured proof interval. An administrator or FinOps principal can read `GET /v1/network/credits`. Authorised reporting roles can see both extensions in `GET /v1/network/status` and the Dutch dashboard. A smaller cohort can qualify once the configured privacy minimum and proof finality are reached.

## Credit flow

1. The audit ledger verifies the existing Groth16 usage batch. The explicit clearing option authorises its organisation-level disclosure under the existing cohort rules. At least five new attempts and five new billable events are required for an invoice that moves credits.
2. On the audit ledger, the organisation's auditor certifies `credit_invoice` against the latest cumulative disclosure. Validation checks the epoch, amount, gap state, adjustment state and prior invoice. The invoice transaction carries the organisation, epoch and cumulative credits.
3. The existing compute market accepts `audit_settle` from that organisation's administrator only. Validators check the pinned audit chain ID and roster, a three-of-four block certificate and the invoice's Merkle inclusion. They transfer the increment to the genesis-pinned clearing organisation. The payer balance and last settled epoch and amount update in the same certified state.
4. Requests for the same or earlier settlement fail on-chain. A retried clearing operation reads the certified cursor and finishes its own prepared transfer when possible. An insufficient balance leaves the invoice unpaid. The dedicated market genesis admits cohort settlement and refuses legacy per-job bids.

The funds are fictional credits in the existing market ledger. Settlement happens after proof and disclosure. Per-request escrow and distribution from the clearing organisation to individual providers remain separate. Provider-exposed counters in the synthetic profile are mock estimates. Proofs establish the existing audit arithmetic and commitments. The lab uses classical ledger votes and hybrid gateway receipts. A new audit gap or an adjustment pauses new automated invoices for review. Per-request receipt fields for reserved and settled credits remain unavailable. Read certified aggregate values from the credits endpoint.

On clean shutdown the launcher writes `public-credit-evidence.json` and `public-proof-evidence.json` in the private generation directory. The credit export contains the market genesis and certified history. The audit export contains the original proof and disclosure history. Independent replay uses the existing `audit_chain` verifier with a trusted genesis digest and the repo catalogue. Individual request IDs, per-request usage counters, prompts and outputs remain outside the market chain.

## Validator replication and pruning

The eight-row profile seals a fixed 1 MiB sidecar after an audit interval is finalized. It carries the private registrar records, original and effective requests, observed outputs and signed receipts. The gateway rejects an input too large for the bounded replica profile before execution. Access events created after finalization stay in the originating vault.

The existing audit ledger certifies the organisation stream, epoch, ciphertext digest, size and expiry. Each voting validator matches the digest and size and durably stages its copy before signing. An offline validator can synchronize certified blocks and then repair a missing, unexpired sidecar from a holder. An origin-held locator records the exact ciphertext digest before sending to the validators, so reattempts after an uncertain acknowledgement reuse the same bytes. Once certified, the extra staged ciphertext at the origin is erased.

The separate bundle key stays in the organisation's vault, scoped to the interval and no longer-lived than its earliest included record. The ChaCha20-Poly1305 bundle binds the chain and interval, size and expiry as associated data. The existing vault encrypts the bundle key with its AES-256-GCM-SIV profile. The origin can recover from a current validator copy while it still possesses the key and journal metadata. Recovery checks the ciphertext, registrar leaf, signed receipt and salted content commitment. Earlier erasure destroys the interval key before the originating erasure returns, ending recovery for the entire replica.

Validator workers prune during idle polling. Expiry denies retrieval and repair immediately, and each online worker securely deletes its managed SQLite row and checkpoints its WAL. Its permanent commitment remains available for replay. Offline validators and blocked checkpoints can leave pruning unconfirmed. Snapshot copies and storage outside managed custody require operational controls. The prototype retains the existing no-view-change limit of the sequencer when a prepared proposal loses quorum beyond its retry boundary.

Both extensions reuse the existing permissioned audit and market profiles. The sidecar framing and vote-on-possession design build on the candidate implementation at `7ba0e55`. The two options introduce no external payment service or second scheduler. See the [integration tests](tests) for validator process recovery, ciphertext expiry and independent ledger replay.
