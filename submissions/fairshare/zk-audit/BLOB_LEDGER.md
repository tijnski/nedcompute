# Blob ledger: encrypted, expiring replicas at the validators

An optional extension of the confidential-audit ledger profile. It is off unless the genesis of a chain enables it. Synthetic prototype; no legal, anonymization or production claim.

## The request and the constraint

The request was an on-chain encrypted blob ledger with thirty days of retention. A ledger cannot delete: every block and every state value is replicated and kept for good. Anything that must expire therefore cannot be written into a block or into the state, encrypted or not. A ciphertext on an immutable ledger outlives its retention period, and its protection then depends on a key never leaking and a cipher never breaking.

The design keeps both properties by splitting the blob from its commitment:

| | Where | Lifetime |
|---|---|---|
| Commitment: stream, interval, SHA-256 of the ciphertext, size, expiry | A `blob` transaction in a certified block | Permanent |
| Ciphertext | A **sidecar** of that block, stored by every validator that voted for it | Deleted by each validator at the expiry the transaction states, at most 720 hours after the block |
| Key | One item in the organisation's own vault | Destroyed with the earliest record of the interval, or earlier on erasure |

A validator votes for a block only when it holds every sidecar the block commits to, with the stated size and digest. Three of four votes therefore attest that at least three validators held the blob when the block was certified.

## What it adds

- The private records of a finalized interval survive the loss of the organisation's own store during retention. `Pipeline.recover(epoch)` reads them back from any validator and the auditor checks them against the journal commitments.
- The consortium has attested, in a certified block, that the evidence existed and when its copies expire.

## What it does not change

- **Validators see ciphertext only.** The bundle is sealed with ChaCha20-Poly1305 under a fresh 256-bit key. The associated data binds chain, stream, interval, size and expiry.
- **The replica does not reveal the number of events.** Every replica of a chain has one size, fixed at genesis: `rows × 8,192 + 4,096` bytes for a circuit of `rows` events, 528,384 bytes at 64 rows. The plaintext is zero-padded inside the authenticated encryption.
- **Nothing per job reaches the ledger.** The transaction names an organisation's stream and an interval, as `source` and `batch` already do.
- **Retention is not extended.** The key item takes the deadline of the earliest record in the bundle. The vault refuses the key at that deadline and destroys it at the next sweep, exactly as for the records.
- **Erasure stays immediate.** Erasing one record destroys the key of its interval's replica in the same call. The other records of that interval stay in the vault; they only lose their copy at the validators.
- **Proving never waits for it.** Replication runs after finalization, at most one replica per pass. A replica that cannot be placed is offered again and reported as `replica_error`; intake and proofs continue.

## Rules enforced by the ledger

`blob` is accepted only on a chain whose genesis has `blob_ledger: {size, retention_ms}`, with `retention_ms` at most 2,592,000,000 (720 hours) and `size` between 1,024 and 1,048,576 bytes. On any other chain it is `unsupported_transaction`, and state roots are unchanged.

| Rule | Refusal |
|---|---|
| Signed by the registrar of that stream | `registrar_required`, `stream_forbidden` |
| The interval is finalized, has no replica yet and is not older than one that has | `wrong_blob_epoch` |
| `size` equals the chain's replica size | `wrong_blob_size` |
| `expires_ms` lies after the block and at most `retention_ms` after it | `blob_retention_out_of_bounds` |
| `digest` is 64 lowercase hexadecimal characters | `invalid_digest` |

The state keeps two counters per stream. It does not grow with the number of replicas.

## Rules enforced by each validator

- No vote without the sidecar: a missing blob, other bytes or another length is `sidecar_unavailable`, and with fewer than three votes no block exists.
- Read access checks the expiry on every call. Physical deletion happens at the validator's next request of any kind after the expiry, at most once a second; every round of the sequencer sends one. It uses SQLite `secure_delete` and a truncating checkpoint of the write-ahead log. A validator that is never called keeps the bytes until it is.
- A validator that was offline learns from the committed block which sidecars it lacks and accepts them from a peer only when size and digest match (`Network.repair_sidecars`). An expired blob cannot be put back.

## Limits

- **A validator can keep a copy.** Deletion at the validators is a protocol rule, not something the organisation can verify. A validator that keeps a ciphertext past its expiry learns nothing once the key is destroyed. This is the same residual as for an old backup, and it depends on the cipher.
- **Deletion at a validator is best effort within its database file.** No claim about file-system journals, snapshots, SSD remapping or copies made by an operator.
- **A validator's deletion follows its own wall clock**, as the ledger's block time does. The vault's retention clock is separate and governs the key.
- **Erasure of one record revokes the whole interval's replica.** Redundancy for the remaining records of that interval is lost, not the records.
- **Size.** At 64 rows every replica is about half a megabyte per validator, whether the interval holds one event or sixty-four. This is the price of not revealing the count.
- **Timing is still visible.** A `blob` transaction follows each finalized interval, so it adds no timing information beyond `batch`, and removes none.
- **Availability is attested at certification only.** There is no continuing proof that validators still hold a blob. `Pipeline.replica_status` asks them.
- **The quorum log is unchanged**: one sequencer, no view change, one host in this prototype.
- **Not reviewed externally.**

## Where the code is

| Part | Path |
|---|---|
| Sidecar transport, storage, expiry and repair | `tooling/inferentienet/onchain_market/chain.py` (`Rules.sidecars`, `Validator.prepare`, `prune`, `sidecar`, `store_sidecar`, `Network.repair_sidecars`) |
| `blob` transaction and genesis option | `tooling/inferentienet/confidential_audit/ledger.py` (`register_blob`, `blob_rules`, `sidecars`) |
| Bundle format and encryption | `tooling/inferentienet/confidential_audit/replica.py` |
| Bookkeeping and revocation on erasure | `tooling/inferentienet/confidential_audit/journal.py` (`replicas` table, `revoke_replicas`) |
| Replication step and recovery | `tooling/inferentienet/confidential_audit/pipeline.py` (`replicate`, `recover`, `replica_status`) |
| Enable it | `deploy.provision(..., blob_ledger=deploy.blob_ledger(manifest))` |
| Tests | `tooling/tests/test_confidential_audit_replicas.py` |

## Tests

| Property | Test |
|---|---|
| One fixed size for one event and for three; ciphertext only; every validator holds the same bytes; recovery matches the journal; independent replay accepts the commitments | `test_finalized_interval_is_replicated_at_one_fixed_size_and_recovered_from_a_validator` |
| No vote without the blob; every ledger rule; genesis bounds | `test_validators_vote_only_for_a_blob_they_hold_and_the_ledger_bounds_what_it_commits_to` |
| Off by default | `test_a_chain_without_the_option_has_no_blob_transaction_and_no_replica` |
| Deleted from the validators' files at the expiry; the commitment stays; an expired blob cannot return | `test_validators_delete_the_blob_at_its_expiry_and_the_commitment_stays` |
| Erasure revokes the replica key at once; a record erased before replication never enters a replica | `test_erasing_one_record_revokes_the_replica_of_its_interval` |
| A validator that missed the blob gets the committed bytes from a peer, and only those | `test_a_validator_that_missed_the_blob_gets_it_from_its_peers` |
| A failed placement is retried and never blocks proving or intake | `test_a_replica_that_cannot_be_placed_is_offered_again_and_never_blocks_proving` |
| Format: binding, padding, tampering | `test_replica_format_is_bound_padded_and_fails_closed` |
