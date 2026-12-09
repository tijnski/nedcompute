# Retention and deletion matrix

What each storage tier of the confidential-audit profile holds, which rule applies, which bound the code actually enforces, what happens when deletion fails, and which test shows it.

Related: [data inventory](DATA_INVENTORY.md) · [deployment and DPIA inputs](DEPLOYMENT_DPIA_INPUTS.md) · [key governance](KEY_GOVERNANCE.md) · [ADR](ADR.md)

**Status.** Hackathon prototype, synthetic data. The 30-day maximum is a product requirement of this prototype, not a legal conclusion.

**Verified against.** Commit `6cf8977` of branch `hackathon/confidential-audit-zk`, read on 2026-12-09. No test was run for this document: code and tests were read, and test names are cited as the place where a behaviour is asserted.

**Paths.** `ca/` is `tooling/inferentienet/confidential_audit/`. Vault tests are in `tooling/tests/test_confidential_audit_vault.py`, lifecycle tests in `tooling/tests/test_confidential_audit_lifecycle.py`, ledger and API tests in `tooling/tests/test_confidential_audit.py`.

Licence of this document: CC BY 4.0.

## 1. The product rule

1. A retained private item lives **at most 30 × 24 hours (2 592 000 s) from its first persistence** (`MAX_RETENTION_S` in `ca/profile.py` and `ca/vault.py`). The label `max-720h-from-first-persistence` is part of every stream's domain separator (`ca/profile.py`, `stream_domain`).
2. The vault computes

   ```
   deadline = min(first_persisted_at + retention_s,
                  source_deadline,
                  floor((first_persisted_at + max_retention_s) / bucket_s) * bucket_s)
   ```

   With the default hourly bucket the default deadline is up to 3599 s **shorter** than 30 × 24 h, never longer (`test_deadline_is_thirty_days_from_first_persistence_and_never_more`).
3. **Nothing restarts the clock**: not an idempotent retry, not a restart, not re-encryption, not completion of an interrupted write, not a backup restore (`test_idempotent_retry_and_restart_never_move_the_deadline`, `test_retry_after_a_crash_does_not_restart_the_clock`, `test_restore_of_a_valid_item_keeps_the_original_clock`, `test_restore_then_retry_does_not_restart_the_clock`, `test_failed_put_with_failed_cleanup_stays_visible_and_a_retry_keeps_the_clock`). A caller may pass an earlier first-persistence time, never a later one.
4. **Derived items inherit the earliest source deadline** through `source_deadline`: the result content inherits from the request content, the interval blinding from the earliest record of the interval, the batch opening from the interval. An adjustment record copies identifiers of the attempt it corrects and therefore inherits that attempt's first persistence and deadline; an adjustment of an expired target is refused (`test_adjustments_need_authorization_and_are_appended_not_rewritten`).
5. **Shorter and zero retention are supported.** Content has its own `retention_s` per content rule, capped at the maximum. Zero retention, or a deadline that has already passed, writes nothing at all (`test_zero_retention_writes_nothing_at_all`, `test_content_retention_is_off_by_default_bounded_when_enabled_and_zero_persists_nothing`).
6. **A proof backlog is not a retention exception** (section 6).
7. **There is no setting that lengthens the bound.** The vault rejects `max_retention_s` above 30 days (`invalid_config`) and the registrar rejects `retention_s` above it (`invalid_retention`). There is no legal-hold switch.

## 2. Clocks

| Clock | Used by | Origin |
|---|---|---|
| Retention clock | Vault, registrar, intake, generation gate | Trusted server UTC in whole seconds: `int(time.time())` of the host by default. Injected in tests and in the demo (`Clock` with an offset) so that 30 days pass in seconds |
| First persistence of a record | Record and everything derived from it | The `intent` event: the gateway's write that fences the attempt, in the same SQLite transaction (`ca/outbox.py`, `intent`; `ca/journal.py`, `apply`). Late delivery or late registration does not move it. An intent that is delivered after its own deadline stores nothing private; it keeps a sequence position and is later declared as an unproven event (counter `expired_before_registration`) |
| First persistence of content | Request and result content | The vault write of the request part, just before the intent |
| Ledger time | Block time, attestation freshness | Validators' wall clock in milliseconds. It is not a retention clock |

The vault never trusts a clock that moves backwards: it uses `max(clock, persisted high-water mark)` and reports the rollback (`clock_rollback_detected`, `clock_behind_s`; `test_clock_rollback_keeps_the_high_water_mark`). The registrar compares deadlines with the raw clock and has no high-water mark, so a rolled-back host clock would delay the registrar's row purge while the vault still refuses access.

The host clock is the trust anchor. No external time source is used.

## 3. Three different bounds

The word "deleted" hides three things. This document keeps them apart.

| Code | Bound | When | Depends on a cleanup run |
|---|---|---|---|
| **A** | Access refused | At the deadline, on every read and every internal key release (`ca/vault.py`, `_release`) | No |
| **B** | Physical deletion within the managed scope | At the next `Pipeline.retain()`: `Registrar.purge()`, `reap_staged()`, `reap_open()`, `vault.sweep()` | Yes |
| **C** | Cryptographic unrecoverability from backups | When the epoch key-encryption key is destroyed: the first sweep after the epoch ended. The epoch ends less than one bucket (default one hour) after the item's deadline and never later than first persistence plus 30 × 24 h | Yes |

**Nothing starts the cleanup by itself.** `Pipeline.retain()` runs inside `Pipeline.tick()`. `Pipeline.run(stop, interval_s=1.0)` is a loop that calls `tick()` until told to stop; its docstring names it as the scheduler a deployment runs, and it survives a failing pass (`test_storage_errors_never_become_gaps_and_the_scheduler_survives_a_failing_pass`). **`ca/deploy.py` `install()` does not start it, and neither does the demo**, which calls `tick()` and `drain()` directly. A deployment must start and supervise that loop itself. If it does not, bound A still holds, bounds B and C do not advance, and the gateway refuses new work after `gate_ttl_s` (default 120 s) with reason `audit_pipeline_stalled` (`ca/pipeline.py`, `unavailable`; `test_gateway_refuses_work_when_durable_audit_intake_cannot_be_guaranteed`, `test_scheduler_loop_finalizes_work_reaps_markers_and_logs_api_access_without_identifiers`).

## 4. Matrix

"Clock" refers to section 2. "Failure" is what an operator or auditor can see when the bound is missed.

### 4a. Evidence vault (`ca/vault.py`)

| Tier | Holds | Rule | Enforced bound | On failure | Evidence |
|---|---|---|---|---|---|
| Objects `objects/<id>` | Ciphertext of records with blinding, optional content, interval blindings, batch openings | Formula of section 1, clock of the item or its source | A at the deadline. B at the next sweep: wrapped key row, object file, staging remnant, index row, in that order. C at epoch-key destruction | The item stays `purge_pending` with `failures` and `last_error`; the sweep report and `health()` show `purge_failed` and `missed_bound`; access stays refused. When a failed item is past its deadline `intake_ok` turns false and the gateway refuses new work (`evidence_vault_unavailable`) | `test_expiry_is_enforced_on_read_without_any_sweep_and_after_restart`, `test_expiry_holds_even_when_only_a_stale_process_never_swept`, `test_key_release_itself_refuses_at_the_deadline`, `test_partial_purge_failure_stays_visible_and_is_retried`, `test_health_reports_when_durable_intake_is_not_assured` |
| Staging `staging/*.part` and rows in state `staged` | Ciphertext being written; interrupted uploads | Never readable. Abandoned after `staging_grace_s` (default 900 s) or at the deadline, whichever is first. Unindexed files are judged by file age | B at the next sweep after the grace period | Counted in `purge_failed`; reported as `orphaned_staging_removed` when removed | `test_crash_while_staging_leaves_nothing_readable_and_is_swept`, `test_crash_between_publish_and_index_leaves_an_unreadable_object`, `test_unindexed_files_are_never_readable_and_removed_after_the_grace_period`, `test_size_limit_for_bytes_and_streams_removes_partial_staging` |
| Wrapped keys `meta.db.keys` | The per-object data key, wrapped under the epoch key | Removed first. On erasure: right after the transaction that records the request. On expiry: at sweep | A at the deadline or at the erasure request. B as above | A failed key deletion leaves the item `purge_pending` with `purge_key_failed`; it is never reported as done | `test_earlier_erasure_revokes_a_whole_group_immediately`, `test_erasure_request_and_revocation_are_one_transaction`, `test_failed_key_revocation_during_erasure_is_never_reported_as_done` |
| Epoch key-encryption keys `keystore/<epoch>.kek` | One random 256-bit key per hourly epoch. Never in a backup | Destroyed once the epoch has ended and no retained item needs it. Never recreated or released again, even if a file with that name reappears | C at the first sweep after the epoch end. Release is refused from the epoch end on, without any sweep | `kek_epochs_overdue` in `health()`; a failed destruction counts in `purge_failed` and makes a receipt incomplete | `test_epoch_keys_are_destroyed_per_epoch_and_never_recreated`, `test_failed_epoch_key_destruction_is_reported`, `test_stray_link_from_an_interrupted_key_creation_never_damages_the_live_key` |
| Index `meta.db.items`, `meta.db.idem` | Lifecycle row, idempotency tag | Removed in the last purge step, after key and files | B | A failed index step leaves `purge_pending` with `purge_index_failed` | `test_partial_purge_failure_stays_visible_and_is_retried` (step `index`), `test_idempotent_retry_and_restart_never_move_the_deadline` |
| Tombstones `meta.db.tombstones` | `item_id` and key epoch of an item erased before its deadline. Nothing else | Kept until the epoch key of that item is destroyed, so a restore cannot revive it | Dropped at the sweep that follows epoch-key destruction | Count visible in `health()["tombstones"]` | `test_earlier_erasure_revokes_a_whole_group_immediately`, `test_backup_cannot_revive_an_item_erased_before_its_deadline`, `test_newer_backup_carries_tombstones_into_a_rebuilt_index` |
| Access log `meta.db.access_log` | Time, purpose, kind, outcome. No item, no actor | 30 × 24 h from each entry | B at sweep | Not reported separately | `test_access_log_is_minimal_and_pruned` |
| Vault backups | Retained items only: reduced index, wrapped keys, live tombstones, ciphertext. No keystore, no access log | The code never deletes a backup. Restore re-validates every row against the formula, applies expiry, tombstones and key destruction first, and rejects a row that claims more retention | C: a backup is undecryptable once the live epoch key is gone. Until then it can be restored only into a vault whose live keystore still holds that epoch key | Restore returns counters: `skipped_expired`, `skipped_erased`, `skipped_key_destroyed`, `rejected` | `test_backup_cannot_revive_content_after_the_epoch_key_was_destroyed`, `test_backup_holds_only_retained_items_and_no_logs`, `test_tampered_backup_row_that_extends_retention_is_rejected`, `test_backup_with_swapped_ciphertext_or_other_settings_is_refused`, `test_partial_purge_failure_is_visible_retried_and_restore_cannot_revive_expired_records` |

### 4b. Registrar journal (`ca/journal.py`, file `audit.db`)

| Tier | Holds | Rule | Enforced bound | On failure | Evidence |
|---|---|---|---|---|---|
| `attempts`, `jobs`, `journal` | Deduplication and job-linkage mappings: attempt and job identifier (`attempts`), a keyed tag of the job identifier (`jobs`), sequence number, attempt id, record commitment and vault item reference (`journal`) | Row deadline equals the record deadline (`jobs`: the deadline of the job's first attempt) | A for what the audit API returns: detail lookups fail at the deadline because the vault refuses, and the listing query filters on the deadline. B for the rows themselves: `DELETE ... WHERE deadline<=now` in `Registrar.purge()`, with `secure_delete` on. An operator with file access can read expired rows until that purge | A failing purge is caught by `tick()` and shows as `last_error` in `Pipeline.status()`, as a stable code or an exception class name. It is not part of `/audit/v1/status`, and the intake gate does not close because of it | `test_accepted_proofs_verify_after_expiry_while_details_and_new_proofs_are_unavailable` (all three tables empty after `retain()`), `test_expiry_is_enforced_on_read_and_abandoned_work_expires_from_its_first_persistence`, `test_scheduler_loop_finalizes_work_reaps_markers_and_logs_api_access_without_identifiers` (listing empty at the deadline before any purge) |
| `opening` | Current cumulative accumulator opening: aggregate totals and blinding, plaintext | Replaced when an epoch is finalized. The last value has no expiry | None | n/a | `test_lost_ledger_acknowledgements_are_reconciled_instead_of_resubmitted` (rotation) |
| `intervals` | Per epoch: first sequence, gap count, record count, root, state, close and finalize time, error, tries | Interval deadline: the earliest record deadline of the interval. `blinding_item` and `batch_item` are cleared at the deadline; `proof`, `new_opening`, `attestation` are cleared at finalization | B: `purge()` deletes a finalized interval whose deadline has passed, or that has none, **except the latest interval**, which stays until a newer one exists | n/a | `test_scheduler_loop_finalizes_work_reaps_markers_and_logs_api_access_without_identifiers` (one interval row left after `retain()`) |
| `access_log` | Time, role, endpoint shape, HTTP status of every audit API call. No identifiers, no person | 30 × 24 h from each entry | B: `purge()` | n/a | Same test (log entries without identifiers) |
| `counters`, `meta` | Counts, journal identity, cursor | No deletion | None | n/a | n/a |

Every connection to `audit.db` sets `PRAGMA secure_delete=ON`, so deleted rows are overwritten in the file. The file is not vacuumed. The vault's `meta.db` also enables `secure_delete` and truncates its write-ahead log. All of this is best effort with respect to the storage medium.

### 4c. Runtime database and native ledger (`runtime.db`)

| Tier | Holds | Rule | Enforced bound | On failure | Evidence |
|---|---|---|---|---|---|
| Outbox retry payloads `audit_outbox` | Intent, outcome and receipt events with job and attempt ids, workload, group, content references, metering | Deleted when the registrar has applied the event, with `secure_delete` on that connection | No time bound. Count bound: at 1024 rows per organisation the gateway refuses new work (`audit_outbox_full`) | A stopped pipeline leaves rows in place; the stalled gate is the only signal | `test_restart_between_delivery_and_acknowledgement_registers_each_event_once`, `test_no_private_material_in_ledger_exports_state_validator_stores_or_logs` (outbox empty after delivery) |
| In-flight markers `audit_open` | Attempt id, group, content reference | Deleted in the transaction that records a terminal state. Deleted by an erasure of that attempt. A marker whose attempt never reports a terminal state is removed by `reap_open()` once it is older than `abandon_after_s` (default 600 s) | B at the next `retain()` after that delay | Count visible as `backlog()["in_flight"]` | `test_scheduler_loop_finalizes_work_reaps_markers_and_logs_api_access_without_identifiers`, `test_earlier_erasure_revokes_access_at_once_and_cancels_pending_witness_use` |
| Staged-upload markers `audit_staged` | Random group id, organisation, time | Deleted at intent, or reaped after 900 s together with the orphaned upload | B at the next `retain()` | n/a | Read from `reap_staged` |
| Runtime per-attempt tables: `runtime_outgoing`, `runtime_workload_authorizations`, `runtime_executions`, `runtime_receipts`, `runtime_reconciliations`, `messages`, `sequences` | Job and attempt identifiers, classification, executor, replay markers | **No per-row deletion exists** | None. Only destroying the whole runtime generation | See section 5 | Read from `secure_runtime/registry.py`, `post_quantum/signing.py` |
| Native ledger `events` and the four replicas `audit-*-replica.db` | Full signed receipt envelopes in plaintext | **Deletion is forbidden by triggers** | None. Only destroying the whole runtime generation | See section 5 | Read from `submissions/fairshare/trust/ledger.py` |

### 4d. Everything else

| Tier | Holds | Rule | Enforced bound | On failure | Evidence |
|---|---|---|---|---|---|
| Prover witness memory | Circuit projection of every record of one batch, blindings, accumulator opening | In memory of the Python process and the Go worker for the duration of a call. Never on disk, in arguments or in the environment | None that can be verified: neither Python nor Go scrubs memory. A worker that misses its deadline is killed | n/a | `test_prover_failure_and_worker_crash_are_retried_without_double_counting`; `ca/prover.py` |
| Gateway process memory | Response per attempt, including output text (pre-existing) | Process lifetime | None | n/a | Read from `providers/gateway_runtime.py` |
| Exports | The certified chain export and the demo report: genesis, chain, summary. Separately, the demo's private transcript with values of one synthetic job and per-batch totals, written to standard error unless a file is named | Outside the system once written | None | n/a | n/a |
| Unmanaged backups | Any copy of `audit.db`, `runtime.db`, replicas, validator stores, key files, or of the keystore | Not managed by this code | None | n/a | n/a |
| The audit ledger itself | Commitments, proofs, attestations, governance, disclosed aggregates | Immutable and replicated to every validator | None, by design | n/a | n/a |

### 4e. Validator sidecars: only on a chain with the blob ledger enabled

| Tier | Holds | Rule | Enforced bound | On failure | Evidence |
|---|---|---|---|---|---|
| `sidecars` table in each validator store | Ciphertext of one encrypted bundle per finalized interval: the interval's private records, zero-padded to the chain's one replica size. No key | The expiry stated in the `blob` transaction: the earliest record deadline of the bundle rounded down to the hour, never more than 720 hours after the block (ledger rule `blob_retention_out_of_bounds`) and never rewritten by a later transaction | A at the expiry, on every read, by the validator's wall clock. B at that validator's next request of any kind, at most once a second, with `secure_delete` and a truncating checkpoint of the write-ahead log. An honest validator is assumed for both | A validator that does not delete keeps ciphertext it cannot read once the key is destroyed. Nothing reports it | `test_validators_delete_the_blob_at_its_expiry_and_the_commitment_stays` |
| Replica key: vault item of kind `replica_key` | The 256-bit key of one bundle | Formula of section 1 with the earliest record deadline of the bundle as source deadline. Destroyed earlier when the replica's row is purged at the replica's expiry | A, B and C as for any vault item. On erasure of any record the bundle holds, adjustments included: A in the same call | A failed destruction leaves a durable mark; the pipeline finishes it on its next pass and before any replica is read | `test_erasure_revokes_every_replica_that_holds_a_record_of_the_attempt`, `test_a_revocation_that_fails_is_finished_before_any_replica_is_read_or_placed`, `test_chain_retention_shorter_than_the_records_destroys_the_key_with_the_replica_row` |
| Sealed bytes kept for placing: vault item of kind `replica_blob` | The same ciphertext the validators receive | From sealing until the validators hold it; deadline the replica's expiry | Erased by vault group when the replica is placed, dropped, revoked or purged, so that a copy without a reference goes too; otherwise as any vault item | As for any vault item | `test_finalized_interval_is_replicated_at_one_fixed_size_and_recovered_from_a_validator` |
| `replicas` and `replica_revocations` tables in `audit.db` | Per interval: sequence range, blob digest, key and blob item references, expiry, state. Sequence positions of erased attempts whose replica keys still have to be destroyed | A row is deleted at its expiry, after its key; skipped rows expire at once. A mark is deleted when the keys it concerns are gone | B: `Registrar.purge()`, `Registrar.revoke_pending()` | As for the journal | Same tests |
| `blob` transaction | Stream, interval, digest, size, expiry | Immutable, as every transaction | None, by design | n/a | n/a |

Details and limits: [BLOB_LEDGER.md](BLOB_LEDGER.md).

## 5. The runtime generation: an open deployment gate

The pre-existing secure runtime keeps per-attempt rows and an append-only ledger of full receipts. The audit profile cannot delete from them.

What is implemented:

- `ca/deploy.py` `generation_start()` writes `generation.json` once, with the first-persistence time of the generation.
- `Pipeline.refresh_gate()` returns `runtime_generation_expired` once the retention clock reaches `started_at + generation_limit_s` (default 30 × 24 h). From then on the gateway refuses new work (`test_gateway_refuses_work_when_durable_audit_intake_cannot_be_guaranteed`, second deployment).
- `EvidenceVault.destroy()` removes a vault's whole footprint, epoch keys first (`test_destroy_removes_the_whole_managed_footprint`).

What is not implemented:

- No rotation or teardown procedure. Nothing calls `destroy()`, nothing deletes `runtime.db`, the replicas or the key files, and nothing starts a new generation.
- The gate stops intake. It deletes nothing. Rows written on day 29 are still there on day 60 unless an operator destroys the generation.
- The marker file lives in the audit directory, not in `runtime.db`. Recreating the audit directory while keeping `runtime.db` would restart the generation clock.
- In the demo and the tests the whole state sits in a temporary directory that is removed when the process exits. That is the only teardown that has ever run.

To keep the oldest row within 30 × 24 h, the generation has to be destroyed no later than the moment the gate closes. Until a tested rotation procedure exists, **the 30-day rule is not met for the native runtime tier**.

## 6. A proof backlog is not a retention exception

Proving is asynchronous. If a proof is not made in time, the private opening is deleted on schedule and the proof covers less.

- A record counts as usable for proving only while its vault deadline is more than `proof_margin_s` (default 60 s) away (`ca/journal.py`, `usable`).
- When an interval is composed, **the leading run of events whose opening is gone** becomes a declared gap. The proof advances the cursor past the gap, counts those events as `gap_records`, and sets the public gap bit. A usable record is never written off because a later one became unavailable: the interval simply ends before the next unusable event, which then leads the following interval (`ca/journal.py`, `_compose`; circuit constraint on `GapFlag`).
- If an opening expires or is erased after the source was attested, the interval is re-attested with a higher `revision` (`reclose`). The openings of the superseded interval, its blinding and any batch totals, are revoked. At most one re-attestation happens per pipeline pass; a witness that keeps changing is reported as `witness_unstable`.
- **Only a definite "gone" from the vault counts.** A storage error is not evidence that a record expired: `usable()` and `witness()` raise `evidence_vault_unavailable` and no gap is created (`test_storage_errors_never_become_gaps_and_the_scheduler_survives_a_failing_pass`).
- An intent that reaches the registrar after its own deadline, and an attempt erased while still in flight, keep a sequence position without an opening. They are declared as unproven events instead of vanishing from the accounting.
- Usage counters outside the 32-bit range are recorded as unknown usage, not refused, so one bad counter does not hold up the events behind it (`test_adjustment_cannot_be_written_off_and_bad_usage_counters_do_not_stall_the_stream`).

Evidence: `test_proof_backlog_is_no_retention_exception_and_yields_a_visible_incomplete_interval` (three events expire unproven: `gap_records` 3, `attempts` 0, gap bit 1, one incomplete interval).

Separately, the queue is bounded: when unproven events exceed `max_unproven` the gateway refuses new work (`proof_backlog_exceeded`).

### A tariff change is the one case where unproven work can be stranded

Every interval names the governed tariff it was normalized under. When three organisations adopt another tariff:

- an interval that was already attested stays provable against the tariff it was attested with;
- the pipeline closes everything registered so far at once, so that it can still be attested under the old tariff inside the grace window (`policy_grace_ms`, default one hour), and the gateway refuses new work (`audit_policy_out_of_date`) until the registrar is restarted with the new tariff;
- **work that is not attested before the grace window ends cannot be attested any more** (`ungoverned_policy`). Nothing in the code re-normalizes it. Such events can only be erased, which declares them as gaps, or left to expire, which does the same at their deadline.

Evidence: `test_wrong_policy_is_refused_and_a_tariff_change_keeps_attested_intervals_provable` (with a grace window of zero one event stays unproven; with the default window it is closed in time). This is an open operational risk: a pipeline that is not running during the grace window strands work.

## 7. Lifecycle

### 7a. Vault item states (`info().state`)

```
staged ──► retained ──► erasure_requested ──► access_revoked ──► purge_pending ──► purged
                   └──► expired ───────────────────────────────►      ▲
                                                                       └── retried by every sweep while a step fails
not_retained   (zero retention or a passed deadline: nothing was written)
```

| State | Meaning | Reads |
|---|---|---|
| `staged` | Index row exists, ciphertext is being written | Refused (`not_ready`) |
| `retained` | Readable until the deadline | Allowed while `now < deadline` |
| `expired` | Deadline reached. The check is made on every read whether or not the state label was updated | Refused (`expired`) |
| `erasure_requested` | The erasure request is recorded. The same transaction makes reads fail | Refused (`erased`) |
| `access_revoked` | The wrapped key row is gone | Refused |
| `purge_pending` | Physical deletion is outstanding or a step failed; `failures` and `last_error` say which | Refused |
| purged | The index row is gone | `unknown_item`, or `erased` while a tombstone exists |

At the audit API all of these, and identifiers that never existed, answer `410 unavailable_or_expired` (`ca/service.py`).

### 7b. Earlier erasure

`POST /audit/v1/attempts/<uuid>/erase` with the role `erasure_officer` calls `Registrar.erase()`. The answer is the same whether or not the attempt existed. In one transaction the call deletes the `attempts` row and, in the `journal` row, clears the commitment and the item reference and blanks the attempt id and the group. It then deletes the runtime's in-flight marker for that attempt (if that deletion fails the marker is reaped later, see section 4c) and requests erasure of the vault group of that attempt (record, content parts, any adjustment record that shares the group) and of any staged content items. Access is revoked by that call, before any purge. What stays in the journal row is the sequence position, the deadline and the registration time.

**Erasure is sticky** (`test_erasure_is_sticky_against_a_registration_or_a_result_that_arrives_afterwards`):

- If the erasure is acknowledged while the registration of that attempt is still under way, the registration re-checks the attempt in its final transaction, revokes the opening it has just stored and reports `erased`.
- If the attempt is erased while in flight and its result arrives afterwards, nothing is stored for it: the in-flight marker is gone.
- If a result was staged just before the erasure and its receipt is delivered afterwards, the receipt is treated as stale and the staged content is erased.

Erasure cancels pending witness use. `test_earlier_erasure_revokes_access_at_once_and_cancels_pending_witness_use` covers three moments of a registered event and a fourth case for an attempt that is still in flight:

| Moment of erasure | What the pipeline does | Asserted outcome |
|---|---|---|
| Before the interval is closed | Only the erased event is declared unproven. The events before it are proven in one interval; the erased event leads the next interval as its gap, followed by the events after it | `gap_records` 1, `attempts` 2; gap bits `0`, `1`; both neighbours are proven and not marked as gap; the journal row of the erased event holds no identifier |
| After the source was attested on the ledger | `prove` finds the opening unavailable and re-attests the interval without the record; the erased event is declared in the next interval | The re-attested interval has `source_revision` 1 and a different source root; the next interval carries gap bit 1 |
| After the proof was made, before it was submitted | `submit` checks availability again and discards the finished proof; the batch totals of the discarded proof are revoked | The epoch is finalized with gap bit 1; the erased attempt is not counted; the superseded batch opening can no longer be read |
| While the attempt is still in flight, before any record exists | The attempt gets a sequence number without an opening, so it is later declared as an unproven event instead of vanishing from the accounting; the runtime marker is deleted | The call revokes nothing (returns 0), `in_flight` is 0, `gap_records` rises by one, `attempts` is unchanged, the `attempts` row is gone |

The cost is visible and intended: the erased event stays in the sequence as a declared gap, and the public gap bit and, where a source was already attested, the revision number show that something became unavailable.

What earlier erasure does **not** remove:

- The sequence position of the event, with its deadline and registration time, until the original deadline.
- The keyed tag of the job in `jobs`, until the deadline of that job's first attempt. The tag is an HMAC of the job identifier; the key is in the same file (`meta.job_key`).
- The receipt of the same job in the native runtime ledger, the per-attempt runtime rows and the replay markers (section 5).
- The contribution of an already proven event to the hidden running totals, and to a batch opening that was already stored. These are aggregates.
- Anything already on the ledger.
- Anything an auditor already read.

## 8. What a purge receipt does and does not prove

`EvidenceVault.signed_purge_receipt()` turns one sweep report into a statement. `Pipeline.purge_receipt()` signs the last report with the registrar's hybrid identity of that organisation (Ed25519 and ML-DSA-65, audience `audit-purge/<chain>`).

It states:

- the counts one sweep observed: `expired`, `purged`, `purge_pending`, `purge_failed`, `missed_bound`, `orphaned_staging_removed`, `kek_epochs_destroyed`, `oldest_pending_deadline`, at `observed_at`;
- the scope `local_vault:objects,staging,wrapped_keys,index,keystore` and the claim `actions_observed_within_managed_scope_only`;
- `complete: false` whenever anything is pending, failed or past its deadline. It never reads as complete in those cases (`test_receipt_claims_only_the_managed_scope`, `test_sweep_limit_reports_the_remaining_backlog`, `test_partial_purge_failure_is_visible_retried_and_restore_cannot_revive_expired_records`).

It does not prove:

- that a particular job was deleted: it carries counts, no identifiers;
- anything outside the vault: not the registrar's row purge, not the outbox, not `runtime.db`, the native ledger or its replicas, not backups, exports, process memory or an auditor's copy;
- physical overwrite on the storage medium, or the absence of file-system snapshots;
- that the statement is true. It is the operator's own signed observation. The signature shows who said it;
- anything about a later moment. It describes one sweep.

It is not recorded on the ledger. No transaction shape exists for it.

## 9. Where the code still falls short of the rule

Found by reading the code. Each is an open item, not a hidden one.

| Finding | Where | Effect |
|---|---|---|
| **The generation gate stops intake only** | Section 5 | No bound for the native runtime ledger, its replicas and the per-attempt runtime rows. Rotation is not automated |
| **Nothing starts or supervises the cleanup loop** | `Pipeline.run()` exists; `ca/deploy.py` `install()` and the demo do not start it | Bounds B and C are "at the next run", and a deployment has to provide the run |
| **The latest interval row has no expiry** | `ca/journal.py`, `purge()` keeps the newest interval | Record count, gap count and second-precision times of the latest interval stay until a newer interval exists |
| **A tariff change that misses the grace window strands work** | Section 6 | The stranded events can only be erased or expire; either way they become declared gaps |
| **A failing registrar purge does not close the intake gate** | `ca/pipeline.py`, `tick()` and `refresh_gate()` | The failure is visible as `last_error` to the operator only. Vault purge failures, by contrast, are in the status endpoint and close the gate once an item is overdue |
| **The registrar has no high-water mark for its clock** | `ca/journal.py` | A rolled-back host clock delays the registrar's row purge; the vault is not affected |
| **The job tag outlives an erasure, and its key is never rotated** | `ca/journal.py`: `jobs`, `meta.job_key` | The holder of the file can test a candidate job identifier against the tag until the deadline |
| **A later attempt of the same job has its own clock** | By design: the clock belongs to the retained item | The job identifier lives as long as its youngest attempt record. After the `jobs` row is purged, a further attempt with the same job id would be counted as a new logical job; this needs a registrar retention shorter than the generation |
| **Overwriting in `runtime.db` covers the audit tables only** | `ca/outbox.py` and `ca/journal.py` set `secure_delete` for every deletion from `audit_outbox`, `audit_open` and `audit_staged` | The pre-existing runtime tables and the native ledger are never deleted from at all; see the runtime generation gate |

## 10. Tiers with no enforced bound

Stated bluntly. For each of these, the 30-day rule is a statement of intent at most.

1. **Native runtime ledger `events` and its four replicas**: full receipt envelopes, deletion forbidden by triggers, teardown not automated.
2. **Runtime per-attempt tables and replay markers** in `runtime.db`.
3. **The latest interval row** in `audit.db.intervals`, and **the last accumulator opening**.
4. **Outbox rows while the pipeline is stopped**: bounded in number, not in time.
5. **Unmanaged backups** of `audit.db`, `runtime.db`, validator stores, key files, and any backup of the keystore made outside the vault.
6. **Physical overwrite on SSDs and similar media**: one overwrite, fsync and unlink is best effort. No claim about wear levelling, copy-on-write or journaling file systems, snapshots or swap (`ca/vault.py`, module docstring).
7. **Process memory**: Python cannot zeroize; keys, plaintext and witnesses live until garbage collected. The Go worker is not scrubbed either. The gateway keeps responses in memory for the process lifetime.
8. **Recipients' unmanaged copies**: an export, a demo transcript, a restored backup elsewhere.
9. **Anything an auditor copied during retention**: API responses leave the system, including a batch opening with its blinding.
10. **The audit ledger**: immutable by design. This is why it carries only commitments, proofs and approved aggregates.
11. **Historical transactions of the legacy v1 market chain**, where that chain was used.

## 11. Failure visibility, in one place

| Signal | Where it shows | Meaning |
|---|---|---|
| `purge_pending` | Sweep report, `health()["states"]`, `/audit/v1/status` → `vault`, `last_purge` | Deletion is outstanding |
| `purge_failed` | Same | A deletion step, an epoch-key destruction or an orphan removal failed |
| `missed_bound` | Same | Items still present after their deadline. Late deletion is reported, not hidden |
| `complete: false` | `Pipeline.last_purge`, purge receipt, `/audit/v1/status` → `last_purge` | Any of the three above is non-zero |
| `intake.accepting: false` with a reason | `/audit/v1/status`, organisation view of the dashboard | The gateway refuses new work: `evidence_vault_unavailable`, `proof_backlog_exceeded`, `runtime_generation_expired`, `audit_pipeline_stalled`, `audit_pipeline_not_started`, `audit_policy_out_of_date` |
| `Pipeline.last_error` | `Pipeline.status()` and the result of `tick()`. Not in the status endpoint | The last pass failed: a stable code such as `evidence_vault_unavailable`, `witness_unstable`, `ungoverned_policy`, `circuit_not_active`, or the class name of an unexpected error (`pipeline_pass_failed:<class>` when a whole pass failed inside `run()`) |
| `Intake.refused` counters | Process memory only | Refusals by reason, including `audit_outbox_full` and `workload_authorization_required`, which do not appear in the status endpoint |
| `clock_rollback_detected`, `clock_behind_s` | `health()` | The host clock went backwards |
| `kek_epochs_overdue`, `tombstones` | `health()` | Key destruction is late; erasure tombstones still held |

The registrar's row purge has no counter of its own. When it fails, the only trace is `last_error`.
