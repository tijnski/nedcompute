# Blob ledger: encrypted, expiring replicas at the validators

An optional extension of the confidential-audit ledger profile. It is off unless the genesis of a chain enables it. Synthetic prototype; no legal, anonymization or production claim.

## The request and the constraint

The request was an on-chain encrypted blob ledger with thirty days of retention. A ledger cannot delete: every block and every state value is replicated and kept for good. Anything that must expire therefore cannot be written into a block or into the state, encrypted or not. A ciphertext on an immutable ledger outlives its retention period, and its protection then depends on a key never leaking and a cipher never breaking.

The design keeps both properties by splitting the blob from its commitment:

| | Where | Lifetime |
|---|---|---|
| Commitment: stream, interval, SHA-256 of the ciphertext, size, expiry | A `blob` transaction in a certified block | Permanent |
| Ciphertext | A **sidecar** of that block, stored by every validator that voted for it | Deleted by each validator at the expiry the transaction states, at most 720 hours after the block |
| Key | One item in the organisation's own vault | Destroyed with the earliest record of the interval, at the replica's expiry, or earlier on erasure, whichever is first |

A validator votes for a block only when it holds every sidecar the block commits to, with the stated size, digest and label, and with its expiry still ahead on the validator's own clock. The ledger refuses an expiry less than a minute after the block. Three of four votes therefore attest that at least three validators held the blob when they voted.

## What it adds

- The private records of a finalized interval survive the loss of the vault's record objects during retention. `Pipeline.recover(epoch)` reads them back from any validator. It needs the registrar journal, which knows the replica, and the vault's key store, which holds the key; it does not survive the loss of those.
- The consortium has attested, in a certified block, that the evidence existed and when its copies expire.

## What it does not change

- **Validators see ciphertext only.** The bundle is sealed with ChaCha20-Poly1305 under a fresh 256-bit key and a random nonce. The associated data binds chain, stream, interval, size and expiry.
- **The replica does not reveal the number of events.** Every replica of a chain has one size, fixed at genesis: `rows × 8,192 + 4,096` bytes for a circuit of `rows` events, 528,384 bytes at 64 rows. The plaintext is zero-padded inside the authenticated encryption.
- **Nothing per job reaches the ledger.** The transaction names an organisation's stream and an interval, as `source` and `batch` already do.
- **Retention is not extended.** The key item takes the deadline of the earliest record in the bundle. The vault refuses the key at that deadline and destroys it at the next sweep, exactly as for the records. When the replica's row is purged at its expiry, the key is destroyed with it.
- **Erasure revokes every replica that holds a record of the attempt**, its adjustments in other intervals included. The sequence positions are marked in the transaction that erases the attempt and the keys are destroyed in the same call. If that destruction fails, the mark stays. It is finished at the start of the pipeline's next pass, when the erasure is requested again, and before any replica is read or placed; a replica is never readable through `recover` while a mark is open.
- **Proving never waits for it.** Replication runs after finalization, at most one replica per pass. A replica that cannot be sealed or placed is tried again with growing pauses for ten minutes and reported as `replica_error`; intake and proofs continue. After that it is given up and its key destroyed.

## Rules enforced by the ledger

`blob` is accepted only on a chain whose genesis has `blob_ledger` with `size` (1,024 to 1,048,576 bytes) and `retention_ms` (at most 2,592,000,000, which is 720 hours), and optionally `min_lifetime_ms` (default 60,000) and `max_per_retention` (default 4,096). On any other chain it is `unsupported_transaction`, and state roots are unchanged.

| Rule | Refusal |
|---|---|
| Signed by the registrar of that stream | `registrar_required`, `stream_forbidden` |
| The interval is finalized, has no replica yet and is not older than one that has | `wrong_blob_epoch` |
| `size` equals the chain's replica size | `wrong_blob_size` |
| `expires_ms` lies at least `min_lifetime_ms` and at most `retention_ms` after the block | `blob_retention_out_of_bounds` |
| `digest` is 64 lowercase hexadecimal characters | `invalid_digest` |
| The stream has committed fewer than `max_per_retention` replicas in the current retention period | `blob_quota_exceeded` |

The state keeps three small values per stream. It does not grow with the number of replicas. The quota uses fixed periods, so at most twice `max_per_retention` replicas of one stream are alive at any time.

## Rules enforced by each validator

- **No vote without the blob.** A missing blob, other bytes, another length, an expiry that has passed, or bytes that do not start with the label of the transaction's chain, stream and interval are `sidecar_unavailable`, and with fewer than three votes no block exists. Because of the label, the ciphertext of one interval cannot be committed again under another stream or interval, which would let someone shorten or prolong how long the validators keep it.
- **A stored vote stands.** A validator that voted repeats its vote for the same block also after the blob expired, so that a block a quorum voted for stays completable. A vote attests that the validator held the blob when it voted.
- **An expiry is never rewritten.** A digest that a validator already knows keeps the expiry of its first transaction.
- **Read access checks the expiry on every call.** Physical deletion happens at the validator's next request of any kind after the expiry, at most once a second; every round of the sequencer sends one. It uses SQLite `secure_delete` and a truncating checkpoint of the write-ahead log. A validator that is never called keeps the bytes until it is.
- **Repair.** A validator that was offline learns from the committed block which sidecars it lacks and accepts them from a peer only when size and digest match. The pipeline asks for this every fiftieth pass. An expired blob cannot be put back.
- **A storage error refuses the request and leaves the validator running.**

## How a replica is made

1. **Seal.** The key is stored in the vault and the replica is registered, so that an erasure can find it. The records that go into the replica are read after that, sealed, and the sealed bytes stored in the vault.
2. **Place.** Those bytes are offered with the `blob` transaction. If the round fails after some validators voted, the next pass offers the same bytes and the same transaction body. That completes the prepared block instead of contradicting it, provided the validators that had not voted yet still accept the block's time, about five seconds, or a quorum had already voted. Before each offer and after every failed one the ledger is asked whether the interval was already decided, so a lost acknowledgement is recognized and not answered with a second transaction. A validator that cannot be asked settles nothing: the replica stays as it is.
3. **Done.** Every copy kept for placing is erased from the vault, by the replica's vault group; the validators hold the bytes.

An interval without any remaining record gets no replica, except on a fixed cadence. There every interval gets one, and the expiry is derived from the time of sealing alone, two periods early, so that it is the same for an interval with and without work. This holds while the stream stays inside its quota and no record of the interval is older than those two periods; such an interval falls back to its own earliest deadline.

## Limits

- **A validator can keep a copy.** Deletion at the validators is a protocol rule, not something the organisation can verify. A validator that keeps a ciphertext past its expiry learns nothing once the key is destroyed. This is the same residual as for an old backup, and it depends on the cipher.
- **Deletion at a validator is best effort within its database file.** No claim about file-system journals, snapshots, SSD remapping or copies made by an operator.
- **A validator's deletion follows its own wall clock**, as the ledger's block time does. The vault's retention clock is separate and governs the key.
- **Erasure of one record revokes the whole interval's replica.** Redundancy for the remaining records of that interval is lost, not the records.
- **An erasure that arrives while a replica is being placed** can find the bytes already on their way. The key is destroyed, so the validators receive ciphertext that nobody can open; the plaintext existed only in the memory of the registrar process, which holds the records anyway.
- **Size.** At 64 rows every replica is about half a megabyte per validator, whether the interval holds one event or sixty-four. This is the price of not revealing the count. A record with its receipt is about 6.5 kB against a budget of 8,192 bytes per row; an interval whose records do not fit is not replicated and reported as `replica_too_large`.
- **What the transaction still shows.** Without a cadence, an interval whose records are all gone has no `blob` transaction, so the difference between finalized intervals and replicas is visible, and the expiry dates the earliest event of the interval to the hour. (For a chain retention under a day the rounding step is one twenty-fourth of the retention.) On a cadence the two exceptions named above remain. Sealing takes a few milliseconds longer for a full interval than for a nearly empty one, which is a weak signal in the time between `batch` and `blob`.
- **A partially prepared block that cannot be completed still halts the ledger**, as before (review item H6). In particular a round that failed with fewer than three votes and is not offered again within about five seconds cannot be completed. Placing a blob adds work to a vote: each validator receives, hashes and stores up to a megabyte inside the same time limits. The retry with identical bytes removes the case in which the registrar itself made completion impossible; it does not add a view change.
- **Availability is attested at certification only.** There is no continuing proof that validators still hold a blob. `Pipeline.replica_status` asks them.
- **The quorum log is otherwise unchanged**: one sequencer, one host in this prototype.
- **Not reviewed externally.** The internal review and its dispositions are in [REVIEW.md](REVIEW.md#second-review-ledger-signatures-and-blob-ledger).

## Where the code is

| Part | Path |
|---|---|
| Sidecar transport, storage, expiry and repair | `tooling/inferentienet/onchain_market/chain.py` (`Rules.sidecars`, `Validator.prepare`, `prune`, `sidecar`, `holds`, `store_sidecar`, `Network.repair_sidecars`) |
| `blob` transaction and genesis option | `tooling/inferentienet/confidential_audit/ledger.py` (`register_blob`, `blob_rules`, `sidecars`) |
| Bundle format, label and encryption | `tooling/inferentienet/confidential_audit/replica.py` |
| Bookkeeping, revocation marks and purge | `tooling/inferentienet/confidential_audit/journal.py` (`replicas`, `replica_revocations`, `revoke_pending`) |
| Seal, place, recover | `tooling/inferentienet/confidential_audit/pipeline.py` (`replicate`, `seal_replica`, `place_replica`, `recover`, `replica_status`) |
| Enable it | `deploy.provision(..., blob_ledger=deploy.blob_ledger(manifest))` |
| Tests | `tooling/tests/test_confidential_audit_replicas.py` |

## Tests

| Property | Test |
|---|---|
| One fixed size for one event and for three; ciphertext only; every validator holds the same labelled bytes; expiry on the hour; recovery matches the journal; independent replay accepts the commitments | `test_finalized_interval_is_replicated_at_one_fixed_size_and_recovered_from_a_validator` |
| No vote without the blob or with bytes of another stream or interval; every ledger rule; genesis bounds | `test_validators_vote_only_for_a_blob_they_hold_and_the_ledger_bounds_what_it_commits_to` |
| Off by default | `test_a_chain_without_the_option_has_no_blob_transaction_and_no_replica` |
| Deleted from the validators' files at the expiry; the commitment stays; an expired blob cannot return, by hand or by a second commitment | `test_validators_delete_the_blob_at_its_expiry_and_the_commitment_stays` |
| Erasure revokes every replica of the attempt, an adjustment in another interval included; a record erased before replication never enters a replica | `test_erasure_revokes_every_replica_that_holds_a_record_of_the_attempt` |
| A revocation that fails is finished before any replica is read or placed | `test_a_revocation_that_fails_is_finished_before_any_replica_is_read_or_placed` |
| A validator that missed the blob gets the committed bytes from a peer, and only those; malformed requests do not stop a validator | `test_a_validator_that_missed_the_blob_gets_it_from_its_peers` |
| A round that failed after two votes is completed with the same bytes; proving and other organisations continue | `test_a_failed_round_is_completed_with_the_same_bytes_and_never_blocks_proving` |
| A lost acknowledgement, a crash after certification and validators that cannot be asked neither destroy nor repeat a replica; no sealed copy stays in the vault | `test_a_lost_acknowledgement_a_crash_and_silent_validators_do_not_destroy_or_repeat_a_replica` |
| A chain retention shorter than the records': the key goes with the replica row; the interval is not taken up again | `test_chain_retention_shorter_than_the_records_destroys_the_key_with_the_replica_row` |
| On a cadence every interval has a replica, empty or not | `test_on_a_fixed_cadence_every_interval_gets_a_replica_whether_or_not_it_held_work` |
| Quota per stream | `test_a_quota_bounds_what_one_stream_can_make_the_validators_store` |
| A bundle that does not fit, an unreadable record and a replica nobody takes are reported, bounded, and do not hold up the next interval; a store that fails once is asked again | `test_an_interval_that_cannot_be_replicated_is_reported_and_does_not_hold_up_the_next` |
| Format: label, binding, padding, tampering | `test_replica_format_is_labelled_bound_padded_and_fails_closed` |
