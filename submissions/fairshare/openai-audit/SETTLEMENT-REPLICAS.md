# Credit clearing and validator replicas

PR #8 provides opt-in credit settlement and validator replication for the local synthetic gateway. Keep the existing private identity file and use a new state directory for each run. The following funds the request credit pool and enables validator replication.

~~~sh
.venv-secure/bin/python -m inferentienet.openai_audit \
  --identity "$scratch/credentials/identity.json" --state "$scratch/escrow-demo" \
  --replicate-blobs --escrow-credits 2000
~~~

Use the printed API URL and the organisation's authorised credential. Submit eight text completions through the existing endpoint to fill one configured proof interval. An administrator or FinOps principal can read `GET /v1/network/credits`. Authorised reporting roles can see both extensions in `GET /v1/network/status` and the Dutch dashboard.

## Funded request escrow and provider payouts

1. The organisation administrator signs `audit_fund` on the existing market ledger. Validators move the approved amount from its balance into a dedicated pool and bind funding to a digest of the origin generation. The private allocator is durable before funding. This profile supports one funding transaction per payer per generation.
2. The gateway derives a conservative maximum from the effective input estimate, requested output cap and governed tariff. The origin registers the hold in the same SQLite transaction as the native admission intent after persisting the encrypted input. A shortage returns HTTP 429 before dispatch. Duplicate requests reuse the existing admission fence. Confirmed rejection or cancellation releases the hold. Unknown outcomes keep the full hold.
3. The audit ledger verifies the existing Groth16 proof of the committed aggregate charge. The registrar recomputes the private committed leaves, matches each billed receipt to its authenticated executor and mapped provider organisation, and requires at least five new billable events per provider. The registrar signs the provider allocation with its existing hybrid key, and the scoped auditor submits `provider_invoice`. Audit validators verify the signature, predecessor, aggregate charge, eligible recipients and exact allocation sum.
4. The payer's market administrator submits the certified invoice with the audit quorum certificate and Merkle inclusion proof. The market atomically debits the funding pool, credits each audited provider account and updates its cumulative settlement cursor. The origin persists an aggregate payout plan before certification and releases its covered holds after checking the certified market cursor. A retry resolves a lost acknowledgement against that cursor.

Only organisation-level funding and payout totals enter the permanent chain. The Groth16 circuit verifies the aggregate charge. The provider split and the per-provider cohort check depend on the trusted registrar. Provider-exposed counters in this profile are mock estimates. Credit units and supplier accounts are fictional. The catalogue gates provider recipients to organisations with owned sites. External payee enrolment, pool top-up and withdrawal, multi-origin allocation, and operator reconciliation of uncertain amounts require further work.

The credits endpoint reports the prefunded amount, last acknowledged cumulative payout, remaining pool balance, active reserved amount, spendable amount and expired unresolved amount. `payouts` is the latest certified split. A small or uneven workload can stay below the per-provider cohort threshold and temporarily exhaust the spendable pool. If source evidence expires before a plan can be prepared, the individual hold is erased and its maximum is carried forward as an aggregate blocked liability. Audit gaps and adjustments pause new automated invoices. The launcher provisions a new generation on each run. Recovery of a payout acknowledgement was exercised against the same origin registry and validator history.

## Single clearing organisation

The legacy cohort profile sends certified charges for `gemeenten` to `ministerie`. Use `--settle-to` as an alternative to `--escrow-credits`.

~~~sh
.venv-secure/bin/python -m inferentienet.openai_audit \
  --identity "$scratch/credentials/identity.json" --state "$scratch/clearing-demo" \
  --replicate-blobs --settle-to ministerie
~~~

1. The audit ledger verifies the existing Groth16 usage batch. The explicit clearing option authorises its organisation-level disclosure under the existing cohort rules. At least five new attempts and five new billable events are required for an invoice that moves credits.
2. On the audit ledger, the organisation's auditor certifies `credit_invoice` against the latest cumulative disclosure. Validation checks the epoch, amount, gap state, adjustment state and prior invoice. The invoice transaction carries the organisation, epoch and cumulative credits.
3. The existing compute market accepts `audit_settle` from that organisation's administrator only. Validators check the pinned audit chain ID and roster, a three-of-four block certificate and the invoice's Merkle inclusion. They transfer the increment to the genesis-pinned clearing organisation. The payer balance and last settled epoch and amount update in the same certified state.
4. Requests for the same or earlier settlement fail on-chain. A retried clearing operation reads the certified cursor and finishes its own prepared transfer when possible. An insufficient balance leaves the invoice unpaid. The dedicated market genesis admits cohort settlement and refuses legacy per-job bids.

A new audit gap or adjustment pauses new automated invoices for review. In this profile the signed receipt has no per-request credit amounts. Read certified aggregates from the credits endpoint. Both credit profiles use classical ledger votes and hybrid gateway receipts.

On clean shutdown the launcher writes `public-credit-evidence.json` and `public-proof-evidence.json` in the private generation directory. The credit export contains the market genesis and certified history. The audit export contains the original proof and disclosure history. Independent replay uses the existing `audit_chain` verifier with a trusted genesis digest and the repo catalogue. Individual request IDs, per-request usage counters, prompts and outputs remain outside the market chain.

## Validator replication and pruning

The eight-row profile seals a fixed 1 MiB sidecar after an audit interval is finalized. It carries the private registrar records, original and effective requests, observed outputs and signed receipts. The gateway rejects an input too large for the bounded replica profile before execution. Access events created after finalization stay in the originating vault.

The existing audit ledger certifies the organisation stream, epoch, ciphertext digest, size and expiry. Each voting validator matches the digest and size and durably stages its copy before signing. An offline validator can synchronize certified blocks and then repair a missing, unexpired sidecar from a holder. An origin-held locator records the exact ciphertext digest before sending to the validators, so reattempts after an uncertain acknowledgement reuse the same bytes. Once certified, the extra staged ciphertext at the origin is erased.

The separate bundle key stays in the organisation's vault, scoped to the interval and no longer-lived than its earliest included record. The ChaCha20-Poly1305 bundle binds the chain and interval, size and expiry as associated data. The existing vault encrypts the bundle key with its AES-256-GCM-SIV profile. The origin can recover from a current validator copy while it still possesses the key and journal metadata. Recovery checks the ciphertext, registrar leaf, signed receipt and salted content commitment. Earlier erasure destroys the interval key before the originating erasure returns, ending recovery for the entire replica.

Validator workers prune during idle polling. Expiry denies retrieval and repair immediately, and each online worker securely deletes its managed SQLite row and checkpoints its WAL. Its permanent commitment remains available for replay. Offline validators and blocked checkpoints can leave pruning unconfirmed. Snapshot copies and storage outside managed custody require operational controls. The prototype retains the existing no-view-change limit of the sequencer when a prepared proposal loses quorum beyond its retry boundary.

The sidecar framing and vote-on-possession design build on the candidate implementation at `7ba0e55`. See the [integration tests](tests) for payout recovery, validator process recovery, ciphertext expiry and independent ledger replay.
