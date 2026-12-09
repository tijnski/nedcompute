# Independent review record

**What this is.** A second reviewer, with no part in writing the code, reviewed the circuit statement, the ledger admission rules, the registrar, the pipeline, the auditor API and the prover boundary on 9 December 2026, and demonstrated its findings with proofs of concept in a scratch copy. A separate documentation pass read every store for retention gaps. Both were automated reviewers working from the code, not from the authors' conclusions.

**What this is not.** It is not an external audit, a cryptographic review by a qualified third party, or a legal assessment. Nothing in this prototype has been externally verified. The reviewed tree was still changing; the dispositions below refer to commit `6cf8977` and later.

## Result

**No Critical finding.** The reviewer could not get a false statement accepted by the circuit or by the ledger, and found no cross-tenant or content disclosure.

For the circuit it added ten adversarial witnesses that the checked-in suite lacked, each keeping every hash and equation consistent so that a single constraint stood in the way: units and charge off by one with a compensating remainder, a padding row counted as completed, a cursor of 2^64, a running total above 2^80, a gap flag without a gap, a tariff selector of (2, −1), and an active flag of 2. All were rejected on both curves. It confirmed the bit widths (no wraparound), the derived sequence numbers, the binding of cursor and gap by both the previous accumulator and the source commitment, the tag-and-length prefix of every hash, and that every commitment except the public policy root and the genesis accumulator carries a fresh blinding. It found no disagreement between [SPEC.md](SPEC.md) and the relation.

For the ledger it confirmed that the public statement is pinned from state, that proofs cannot be replayed across streams, epochs, chains, curves or circuits, and that attestations are bound to chain, stream, epoch and revision.

## Findings and disposition

| | Finding | Disposition |
|---|---|---|
| H1 | Erasure was not sticky: a registration in progress, or a result arriving later, could store data for an erased attempt | **Fixed.** Erasure wins a race with registration, removes the runtime marker, and revokes content staged before or after it. `test_erasure_is_sticky_against_a_registration_or_a_result_that_arrives_afterwards` |
| H2 | An adjustment could report success and then be written off as a gap, because its sequence number existed before its record | **Fixed.** The record is stored first; the number and the journal row appear in one transaction. Amounts are range checked before anything is allocated. `test_adjustment_cannot_be_written_off_and_bad_usage_counters_do_not_stall_the_stream` |
| H3 | A usage counter outside the committed range, reported by the executor, downgraded a completed job and stalled the stream | **Fixed.** Such a counter becomes unknown usage; outcome and receipt are kept. Everything that can refuse an event runs before a sequence number is assigned. Same test |
| H4 | One transient storage error turned intact records into a declared gap and caused a burst of re-attestations | **Fixed.** Only a definite "expired or erased" makes an opening unusable. A gap covers only the leading events whose opening is gone, never a usable neighbour. One re-attestation per pass. `test_storage_errors_never_become_gaps_and_the_scheduler_survives_a_failing_pass` |
| H5 | The cohort rule counted attempts only, so a disclosure could isolate one job's usage or one adjustment | **Narrowed.** Billable completions and adjustments must now each be zero or a full cohort. **Residual:** a split inside a cohort, such as usage per measurement source or a single outcome count, can still describe fewer events. `test_cohort_rule_also_covers_billable_completions_and_adjustments` |
| H6 | A partially prepared block halts the quorum log for good | **Open.** This is the lock behaviour of the existing simplified quorum log, which has no view change. The audit profile makes it more likely, because validation now depends on a helper process. Mitigated only: a verifier that cannot start no longer takes the validator down, and a dead verifier is replaced once before a proof is refused. A real fix belongs to the consensus layer |
| H7 | An adjustment restarted the retention clock for copied identifiers | **Fixed.** It inherits the clock of the attempt it corrects. `test_adjustments_need_authorization_and_are_appended_not_rewritten` |
| M1 | Purged journal rows stayed readable in the database file | **Fixed** for the database file (`secure_delete`); checked on the raw bytes in `test_accepted_proofs_verify_after_expiry_while_details_and_new_proofs_are_unavailable`. **Residual:** rollback journals, file-system and SSD remnants |
| M2 | The scheduler thread died on the first unexpected error | **Fixed.** A pass reports its failure; the loop continues |
| M3 | A tariff change stranded work registered under the old tariff | **Narrowed.** The pipeline closes outstanding work at once when it sees the change, inside the grace window, and a restart loads the governed tariff. **Residual:** work that still misses the window can only be erased, which declares it unproven, or left to expire |
| M4 | The independent replay did not expire lapsed proposals and could disagree with validators | **Fixed.** `test_governance_inputs_are_bounded_and_replay_matches_validators_after_a_proposal_lapses` |
| M5 | A quorum-approved policy document could fill the 64 KiB canonical state and stop the ledger | **Fixed.** Policy documents have exact keys and a bounded provenance note, and no transaction may grow the state past a soft limit. Same test |
| M6 | Registry traps: key digest not checked, one organisation could fill every proposal slot, a retired small table capped the tariff, no new key for the same circuit shape | **Fixed** for those four: digest checked against the key bytes, per-organisation proposal cap, roots only for active keys, and a `_<setup label>` suffix in the circuit identifier. **Residual:** the registry holds at most eight keys for the life of the chain |
| M7 | A verifier that could not start terminated the validator process | **Fixed** |
| M8 | Intervals close on activity, so the timing of attestations reveals when work arrived and bounds the hidden count | **Optional control added.** With `cadence_s` an interval closes on a fixed cadence, empty or not, and never earlier. `test_fixed_cadence_closes_empty_and_full_intervals_alike`. **The default still closes on activity** |
| L1 | Proof decoding allocated memory on a length chosen by the sender | **Fixed.** Exact proof length and a zero commitment count are checked before decoding |
| L2 | The verification digest in an attestation binds no evidence | **Accepted.** It is the registrar's statement of the verification policy it applied, for auditors. The ledger cannot check it |
| L3 | Usage counters cannot be re-verified later; retired keys were not considered | **Partly fixed.** Key retirement is now honoured. The counters are authenticated by the gateway at acceptance, through the receipt's result digest, and are trusted from there on |
| L4 | The erase response told an erasure officer whether an attempt existed | **Fixed.** The answer is constant. Unauthenticated requests still cost one log write |
| L5 | Work whose intent was delivered after its deadline vanished without a trace | **Fixed.** It keeps a sequence position and is declared unproven |
| L6 | The batch totals of a discarded proof survived the re-attestation | **Fixed** |
| L7 | A retry after an erasure was counted as a new logical job | **Fixed.** Job linkage is a keyed tag that survives the erasure; the job identifier itself is not stored |

The documentation pass separately found, and the code now fixes: adjustments starting their own clock, identifiers left in the journal after erasure, a job listing that was not gated by the deadline, in-flight markers of abandoned attempts that were never removed, unsalted content digests that outlived the content, a result content item that the API could not return, per-interval metadata that never expired, and a demonstration report that contained one job's values while claiming to be public.

## Still open after both reviews

- The quorum log can halt on a partially prepared block (H6).
- The native runtime ledger and its replicas cannot delete rows; rotation of a runtime generation is not automated.
- The default interval policy leaks activity timing unless a cadence is configured (M8).
- Cohort protection does not cover splits inside a cohort (H5).
- A tariff change needs the registrar to close outstanding work inside the grace window (M3).
- At most eight verification keys per chain (M6).
- The trusted setup is a development setup. The proof system is classical. Consensus, gateways, registrar and prover share one host.
- No external or legal review has taken place.

## Second review: ledger signatures and blob ledger

**What this is.** On 9 December 2026 a second automated reviewer, with no part in writing the code, reviewed the opt-in hybrid signatures on votes and transactions and the optional [blob ledger](BLOB_LEDGER.md), and demonstrated its findings with in-process scripts against real validator, registrar, vault and pipeline objects. It is not an external audit. The dispositions refer to the commit that adds this section.

**Result.** No Critical finding. The reviewer could not get a vote or transaction accepted with one valid signature, with a signature of another key, or for another chain, scope or body, found no downgrade from hybrid to classical, and confirmed by a differential run that a genesis without the new keys gives byte-identical chain identifier, state roots, transactions, block digests and votes. It did find two High and seven Medium issues in the blob ledger and in liveness under hybrid signatures.

| | Finding | Disposition |
|---|---|---|
| H1 | Erasing an attempt revoked only the replica of its own interval. An adjustment of that attempt in another interval stayed readable through its replica | **Fixed.** Every sequence position of the attempt is marked in the erasing transaction and every replica that covers one loses its key. `test_erasure_revokes_every_replica_that_holds_a_record_of_the_attempt` |
| H2 | A blob block prepared by some validators could not be completed: the retry was sealed again with a fresh nonce, so it was another transaction. With hybrid signatures the same held for every transaction kind, because ML-DSA signing is randomized | **Fixed for both causes.** The sealed bytes are kept and offered again unchanged, and the sequencer completes a prepared block when the resubmitted transactions do the same thing, whatever their signature bytes. `test_a_failed_round_is_completed_with_the_same_bytes_and_never_blocks_proving`, `test_a_prepared_block_is_completed_although_a_hybrid_signature_never_repeats`. **Residual:** a prepared block that nobody completes still halts the ledger, and a vote now includes receiving and storing up to a megabyte (H6 of the first review) |
| M1 | Sidecars were keyed by digest and replaced on a second commitment, so another registrar could shorten, or anyone could prolong, how long validators keep a blob | **Fixed.** Every replica starts with a label of its chain, stream and interval, which the validator checks against the transaction; an existing expiry is never rewritten. `test_validators_vote_only_for_a_blob_they_hold_and_the_ledger_bounds_what_it_commits_to`, `test_validators_delete_the_blob_at_its_expiry_and_the_commitment_stays` |
| M2 | A lost acknowledgement made the pipeline seal again, be refused and destroy the key of a replica that was in fact committed | **Fixed.** The ledger is asked first; the digest is stored before anything is sent. `test_a_lost_acknowledgement_and_a_restart_do_not_destroy_or_repeat_a_replica` |
| M3 | Once the replica's row was purged, a later erasure could not find the key any more | **Fixed.** The key is destroyed before its row is dropped. `test_chain_retention_shorter_than_the_records_destroys_the_key_with_the_replica_row` |
| M4 | A revocation that failed could not be repeated | **Fixed.** The marks are durable and are worked off on every pass and before any replica is read or placed. `test_a_revocation_that_fails_is_finished_before_any_replica_is_read_or_placed` |
| M5 | The `blob` transaction showed which intervals were empty and dated the earliest event through its expiry | **Narrowed.** On a cadence every interval gets a replica; the expiry is rounded down to the hour or the cadence period. `test_on_a_fixed_cadence_every_interval_gets_a_replica_whether_or_not_it_held_work`. **Residual:** without a cadence an interval with no remaining record has no `blob` transaction, and the expiry still dates the earliest event to the hour |
| M6 | A block could be certified for a blob that expired a millisecond later | **Fixed.** The ledger requires a minimum lifetime, by default a minute; a validator votes only with the expiry ahead on its own clock and repeats a stored vote only while it holds the blob |
| M7 | A malformed request or a storage error could stop a validator process; nothing bounded what one stream could make validators store | **Fixed.** Such a request is refused and the validator keeps running; a per-stream quota per retention period. `test_a_validator_that_missed_the_blob_gets_it_from_its_peers`, `test_a_quota_bounds_what_one_stream_can_make_the_validators_store` |
| L1 | Too many hybrid transactions for one block failed at vote time as a missing quorum | **Fixed.** Refused at proposal as `block_too_large`. `test_a_block_that_would_exceed_the_canonical_limit_is_refused_before_any_vote` |
| L2 | One unreadable record stopped every later replica; a sealed replica was offered without limit | **Fixed.** Reported and skipped; at most eight offers. `test_an_interval_that_cannot_be_replicated_is_reported_and_does_not_hold_up_the_next` |
| L3 | Rows of skipped replicas were never purged and the latest interval was replicated again after its row was purged | **Fixed.** Every row has an expiry; a cursor remembers the last decided interval |
| L4 | An erasure arriving while a replica is being placed can find the bytes already on their way | **Narrowed.** Marks are worked off and the row is checked again just before the bytes leave. In the remaining window the validators receive ciphertext whose key is destroyed |
| L5 | Upper-case hexadecimal verified in hybrid signatures; a digest with whitespace was accepted | **Fixed.** One encoding only |
| L6 | An interval of large records was silently skipped | **Fixed.** Reported as `replica_too_large` |
| L7 | Sealing takes measurably longer for a full interval | **Accepted.** Stated as a limit |
| L8 | Repair had no caller and took no lock | **Fixed.** The pipeline calls it through its ledger client |

Documents were corrected where the reviewer found them ahead of the code: what a replica survives, when a certificate attests availability, and what the `blob` transaction reveals.

**Still open after this review:** the items marked residual above; the points under "Still open after both reviews"; and that neither the hybrid mode nor the blob ledger has been reviewed by an external party.
