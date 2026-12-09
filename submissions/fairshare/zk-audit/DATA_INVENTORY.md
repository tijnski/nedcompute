# Data inventory: confidential compute audit

Field-level inventory of every place where the confidential-audit profile, and the runtime it runs on, writes or shows data.

Related: [retention matrix](RETENTION.md) · [deployment and DPIA inputs](DEPLOYMENT_DPIA_INPUTS.md) · [key governance](KEY_GOVERNANCE.md) · [ADR](ADR.md) · [circuit specification](SPEC.md)

**Status.** Hackathon prototype. All workloads, capacity and tariffs are synthetic or fictional. This is an engineering inventory, not a legal qualification of any field as personal data.

**Verified against.** Commit `6cf8977` of branch `hackathon/confidential-audit-zk`, read on 2026-12-09. Nothing was executed for this inventory: code and tests were read, and test names are cited as the place where a behaviour is asserted.

**Paths.** Code paths are relative to the repository root. `ca/` stands for `tooling/inferentienet/confidential_audit/`.

Licence of this document: CC BY 4.0.

## How to read the tables

One table per storage location. Columns:

- **Field group**: the fields, with the table or file they live in.
- **Purpose**: why the code writes it.
- **Audience**: who can read it, using the codes below.
- **Linkage risk**: what it can be joined with, and what that could reveal about a person or a small team.
- **Clock**: where the expiry clock starts. "None" means nothing expires it.
- **Deletion**: the mechanism in code, or "none: open gate".

| Code | Audience |
|---|---|
| PD | Public dashboard: reader of the `/audit` page or `/api/audit/v1` summary |
| CO | Consortium observer: anyone given the certified chain export (genesis plus blocks) |
| V | Validators: the four validator nodes, which replicate every block and the state |
| AUD | Authorized auditor of the owning organisation, through the role-scoped audit API |
| PRV | The prover: the local `zkaudit serve` process |
| OP | Gateway operator: whoever has file-system and process access on the host that runs the gateway, registrar, vault and prover of an organisation |

Timestamps are UTC. Precision is stated per field: **s** for seconds, **ms** for milliseconds.

There is no individual identity anywhere in this prototype. The runtime authenticates organisation-scoped workload grants, not employees (`secure_runtime/runtime.py`, `authenticate_client`). The record field `requester` exists in the schema (`ca/records.py`, `SCHEMA`) and is always `None` (`ca/journal.py`, `normalize` and `adjust`). Organisation-level metadata can still point at a person when a team is small, a workload is unusual, or a job can be matched by its time.

## 1. Audit-ledger genesis

Created by `ca/deploy.py` `provision()`. Its SHA-256 is the chain identifier. Each validator process receives it as a start argument; the demo export contains it in full.

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `version`, `time_ms` (ms), `world` (SHA-256 of the synthetic world model) | Select the ledger profile, fix the chain start, bind the catalogue | PD (profile only), CO, V | None found | None | None: immutable |
| `validators`: organisation id → Ed25519 public key | Block vote verification | CO, V; PD sees the count and the names of the voters of the last block | Organisation identity | None | None: immutable. The roster is static (`onchain_market/chain.py`) |
| `actors`: `<role>-<org>` → role, organisation, Ed25519 public key; roles are `registrar`, `prover`, `auditor`, `governor` | Transaction authorization per organisation and role | CO, V | Organisation identity. A role key is organisational here. If a deployment hands a role key to one named official, the key and every transaction it signs become an identifier of that person | None | None: immutable. No transaction changes the actor list (`ca/ledger.py`) |
| `actors.registrar-<org>.attest_key`: Ed25519 and ML-DSA-65 public keys | Verify the registrar's hybrid source attestation | CO, V | Organisation identity | None | None: immutable |
| `policy`: `version`, `relations` bitmap, tariff `rows` (site code, model code, tier, two coefficients, price), `source` (`policy_sha256`, `policy_version`, `tariff_version`, `codes` mapping site and model names to small integers, `unit_scale`, `price_unit`) | The public, governed tariff and placement rule every proof is bound to (`ca/profile.py`) | CO, V | Site and model names and fictional prices are public configuration. No per-job data | None | Replaced by `set_policy`; the old document stays in block history |
| `min_cohort`, optional `policy_grace_ms` and `proposal_ttl_ms`, `streams`: organisation id → curve | Disclosure threshold, tariff change-over window, lifetime of an open governance proposal, one stream per organisation | PD (`min_cohort`), CO, V | Organisation identity | None | None: immutable |
| `circuits`: id → `curve`, `scheme`, `rows`, `tariff_rows`, `vk`, `vk_sha256`, `cs_sha256`, `setup`, `active_from_ms` (ms). An id is the circuit shape, optionally followed by `_<setup label>`. At most 8 entries | Governed verification-key registry, see [KEY_GOVERNANCE.md](KEY_GOVERNANCE.md) | PD (one circuit: id, curve, scheme, status, setup label, key digest), CO, V | `rows` is the upper bound of a batch | None | None. Status can change to `disabled` or `retired`; the entry stays |

## 2. Audit-ledger transactions and blocks

`ca/ledger.py` `apply()` accepts exactly four payload shapes. Field names are checked as a closed set (`fields(...)`), so an extra field is rejected (`test_ledger_rejects_unauthorized_altered_and_malformed_submissions`, `test_no_private_material_in_ledger_exports_state_validator_stores_or_logs` in `tooling/tests/test_confidential_audit.py`).

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| Envelope of every transaction: `actor`, `nonce`, `kind`, `payload`, `signature` (Ed25519) | Authorization and replay protection | CO, V | Organisation and role. The nonce counts the transactions of that role | None | None: immutable |
| `source`: `stream` (organisation id), `epoch`, `revision`, `root`, `policy`, `verification`, `attestation` | Registrar-attested commitment to one closed, ordered interval of the source journal | CO, V | `stream` plus block time shows when an organisation had activity. `revision` above 0 shows that a witness became unavailable, for example through an erasure, and the interval was re-attested. `root` is a blinded commitment over first sequence number, gap count, record count and the record commitments; its opening is private and expires. `policy` is the commitment to the public tariff. `verification` is a SHA-256 over the registrar's verification context (profile, schema, network id, policy and tariff version, issuer key ids with activation time): no per-job input (`ca/journal.py`, `verification_context`) | None | None: immutable |
| `source.attestation`: hybrid envelope with `issuer`, `audience` (`audit/<chain>`), `kind`, `message_id` (`<org>.<epoch>.<revision>`), `sequence`, `issued_at` and `expires_at` (s), `key_id`, the claim, Ed25519 and ML-DSA-65 signatures | Proof that the registrar key of that organisation vouches for the interval | CO, V | Signing time to the second | None | None: immutable |
| `batch`: `stream`, `epoch`, `circuit`, `proof`, `new_acc`, `batch_commitment`, `gap` | The proof and the public statement that advance the stream once | CO, V; PD sees stream, epoch, block height, circuit id, gap bit, source revision and proof size | `circuit` reveals the capacity. `gap` is a public bit: the interval declared registered events that could not be proven. `new_acc` and `batch_commitment` are blinded commitments to running totals and to this batch's totals. Per-batch totals are never published | None | None: immutable |
| `disclose`: `stream`, `epoch`, `opening` (`next_seq`, `batches`, 22 `totals`, `blinding`) | Publish cumulative, institution-level totals by opening the current accumulator | PD, CO, V | Aggregate by design. `next_seq` is the total number of registered events including gaps and adjustments. The ledger refuses a disclosure unless, compared with the previous one, the new attempts form a full cohort and the new billable completions and the new adjustments are each zero or a full cohort (`ca/ledger.py`, `cohort_allows`). What remains: splits inside a cohort, such as usage per measurement source or a single outcome or `policy_exceptions` count, can still describe fewer events (section 16) | None | None: immutable. A disclosed total cannot be withdrawn |
| `govern`: `proposal`, `action`, `subject`, `value` (a full registry entry, a full policy document, or null) | Key registry and policy changes by three organisations | CO, V | Shows which organisations voted for what and when | None | None: immutable |
| Block header: `version`, `chain`, `height`, `parent`, `time_ms` (ms), `tx_root`, `tx_count`, `state_root`; votes: validator name → Ed25519 signature | Ordering and finality | CO, V; PD sees height, time of the latest block and the voter names | `time_ms` of a block that carries a `source` or `batch` is the main timing signal. **By default an interval is closed on activity** (when it is full, or its oldest record is `max_batch_delay_s`, default 30 s, old), so a `source` transaction follows work within roughly that delay. With the option `cadence_s` an interval is closed every N seconds whether or not it holds anything, and never earlier (`ca/pipeline.py`; `test_fixed_cadence_closes_empty_and_full_intervals_alike`). The option is off unless a deployment sets it | None | None: immutable |

Not in any transaction, confirmed by reading `ca/ledger.py` and by the scan in `test_no_private_material_in_ledger_exports_state_validator_stores_or_logs`: job or attempt identifiers, requester, model or classification per job, per-job timestamps, token counts, prices or charges per job, receipt fingerprints, signatures of native receipts, vault item ids, group ids, storage paths, record or interval or batch blindings.

The circuit has no nullifiers. Uniqueness comes from the hidden sequence cursor in the accumulator, not from a published per-record tag (`submissions/fairshare/zk-audit/circuit/circuit.go`).

## 3. Replicated ledger state and validator stores

Each validator keeps a SQLite file `<run>/<validator>.db` with tables `metadata`, `blocks`, `locks`, `state` (`onchain_market/chain.py`, `Validator`). No table has a deletion path except `locks`, which holds a prepared block until it is committed.

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `blocks`: every block and its votes | Certified history | V, CO through export | Everything in section 2 | None | None: open gate. Erasing a replicated block needs all validators to agree and breaks replay |
| `state.actors`, `nonces`, `circuits` (with `status`, `status_changed_ms`), `policy`, `policy_roots` (for active circuits), `policy_previous`, `policy_grace_ms`, `policy_changes`, `proposal_ttl_ms`, `min_cohort` | Current authenticated configuration. A policy document must have exactly the keys `version`, `relations`, `rows`, `source`, with a bounded `source`; the canonical state has a soft size limit below the log's 65,536-byte limit (`ca/ledger.py`, `check_policy`, `STATE_LIMIT`) | V, CO by replay | As section 1. `nonces` counts transactions per role | None | Overwritten by later transactions; history keeps the old values |
| `state.streams.<org>`: `curve`, `domain`, `epoch`, `acc`, `source` (`root`, `revision`, `policy_root`, `verification`) while pending, `incomplete`, `last` (`epoch`, `circuit`, `source_revision`, `gap`, `time_ms`), `disclosure` (`epoch`, `events`, `batches`, `totals`), `disclosures` | Per-organisation cursor, hidden running totals, latest disclosure | V, CO; PD sees epochs finalized, incomplete intervals, pending source, disclosures and the disclosed totals | Organisation-level activity: number of epochs, number of incomplete intervals, time of the last batch to the millisecond | None | None |
| `state.approvals`: proposal → `action`, digest of subject and value, voter organisations, opening organisation (`by`), `expires_ms` | Open governance proposals, at most 16 in total and 4 per opening organisation | V, CO | Voting behaviour per organisation | `proposal_ttl_ms` from the first vote, default seven days | Dropped from state when decided or expired; block history keeps the votes |
| Validator private key (Ed25519; on a chain with hybrid votes also the ML-DSA-65 seed) | Vote signing | OP of that validator | Organisation identity | None | In process memory only in this prototype (`ca/deploy.py` generates it, `onchain_market/chain.py` passes raw bytes to the child process). No custody, rotation or destruction procedure exists |

### 3a. Validator sidecars: only on a chain with the blob ledger enabled

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `blob` transaction: `stream`, `epoch`, `digest`, `size`, `expires_ms` | Commitment to one encrypted replica of a finalized interval's private records | V, CO; PD through an explorer | Organisation-level: that the interval has a replica, and when it expires. The size is one constant per chain and reveals no count | None | None: it is ledger history |
| `state.streams.<org>.blobs`, `blob_epoch`, `blob_window` and `state.blob_ledger` (`size`, `retention_ms`, `min_lifetime_ms`, `max_per_retention`) | Counters, the quota period and the chain's replica rule | V, CO | Number of replicated intervals per organisation, in total and in the current retention period | None | None |
| `sidecars` table of each validator store: digest, ciphertext, size, expiry, block height | Replica of the organisation's evidence, so that it survives the loss of the organisation's own store during retention | OP of each validator, as ciphertext. Nobody without the key in the organisation's vault | None without the key. The bundle holds full private records: identifiers, classification, usage, charge and the native receipt | The expiry in the transaction: the earliest record deadline of the bundle rounded down to the hour, at most 720 hours after the block | By each validator at the expiry, at its next call. Not verifiable by the organisation. See [BLOB_LEDGER.md](BLOB_LEDGER.md) |

## 4. Native receipts

A native receipt is the executor's hybrid-signed envelope (`post_quantum/signing.py`, `secure_runtime/runtime.py` `seal_result`). It exists in three places: the native runtime ledger and its replicas (section 7), the private record in the vault (section 5), and transiently in gateway memory.

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| Header: `schema`, `profile`, `issuer` (executor organisation), `audience` (`<network>/<origin>/<attempt>`), `kind`, `message_id` (the attempt UUID), `sequence`, `issued_at` and `expires_at` (s), `key_id` | Bind the statement to issuer, recipient and one exchange | OP; AUD sees only key id, acceptance time and byte length | Attempt UUID, origin and executor organisation, time to the second | Depends on the copy, see sections 5 and 7 | Depends on the copy |
| Payload: `origin`, `executor`, `job` (UUID), `attempt` (UUID), `policy` (version), `site`, `model`, `execution_mode`, `workload` (`classification`, `tier`, `task`), `request_digest`, `result_digest` | What the executor states it ran | OP; AUD sees the normalized fields | Full per-job metadata. The two digests are SHA-384 with a fresh 32-byte salt per message (`secure_runtime/registry.py` `digest`, `secure_runtime/runtime.py`); the code I read does not persist the salts | As above | As above |
| `signatures`: Ed25519 and ML-DSA-65 | Authenticity of the statement. A valid signature authenticates the executor's statement, not the physical execution (`ca/service.py`, `receipt_check`) | OP | A signature is a stable fingerprint of one receipt | As above | As above |
| Ledger event wrapper: `kind`, `accepted_at` (s) | Acceptance context used for later verification | OP | Time to the second | As above | As above |

## 5. Evidence vault (per organisation)

`ca/vault.py`. Directory `<audit>/<org>/vault/` with `objects/`, `staging/`, `keystore/` and `meta.db`, all owner-only. Each object is encrypted with its own random 256-bit key (ChaCha20-Poly1305), wrapped with AES-256-GCM-SIV under an hourly epoch key. Details and limits are in the module docstring and in [RETENTION.md](RETENTION.md).

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `record` object: the canonical private record plus its blinding (`ca/records.py`, `seal`). Record fields: `network`, `origin`, `requester` (always `None`), `job`, `attempt`, `kind`, `first_attempt`, `executor`, `site`, `model`, `classification`, `tier`, `task`, `relation`, `policy_version`, `tariff_version`, `outcome`, `source` (measurement source), `in_tokens`, `out_tokens`, `units`, `charge`, `adj_credit`, `adj_debit`, `ref_seq`, `evidence_kind`, `receipt` (the full native envelope bytes), `receipt_key`, `accepted_at` (s), `first_persisted_at` (s), `deadline` (s), `content_manifest`, `content_purpose`, `content_blinding` | Everything an auditor needs for one event, and the opening of its commitment | AUD through the API (not the blinding, not the receipt bytes); OP with the keystore | The complete per-job picture: identifiers, placement, classification, usage, price, native signature | Intent time: the gateway's `audit_outbox` write that fences the attempt (`ca/outbox.py` `intent`, `ca/journal.py` `apply`). An adjustment record inherits first persistence and deadline of the attempt it refers to | Access refused at the deadline on every read; object, wrapped key and index row deleted by `sweep()`; epoch key destroyed at epoch end. Earlier erasure through the erasure role |
| `content` objects, part `request` and part `result`. The plaintext is a random 32-byte digest salt followed by the content: `{"messages": [...]}` for the request, the output text for the result | Optional prompt and output for a stated audit purpose. Written only when a content rule returns a purpose for that workload (`ca/outbox.py`, `stage_request`); zero retention writes nothing | AUD with role `content_auditor` and a stated purpose; OP with the keystore | Free text. Highest sensitivity in the system | Staging time of the request part, just before the intent. The result part inherits first persistence and deadline of the request part | As above, with its own shorter deadline (`retention_s` of the rule, capped at the maximum) |
| `opening` object, interval: the 32-byte blinding of one source root | Lets the prover and an auditor recompute the source commitment | PRV, AUD indirectly (inclusion check), OP | With the record commitments it opens the interval: count and order | Close time of the interval, capped by the earliest deadline of its records | As above |
| `opening` object, batch: `first_seq`, `gap`, `count`, 22 per-batch `totals`, `blinding` | Private opening of one batch commitment for independent recomputation | AUD (`GET /audit/v1/epochs/<n>` returns it including the blinding), OP | Per-batch totals. A batch of one is one job's usage and charge | Capped by the interval deadline | As above |
| Index `meta.db.items`: `item_id` (random), `kind`, `grp`, `state`, `first_persisted_at`, `deadline`, `size`, `kek_epoch`, `chunk_bytes`, `aad`, `staged_at`, `cause`, `failures`, `last_error` | Lifecycle and integrity binding | OP | `size` is the plaintext length in bytes. `grp` joins the items of one attempt. `aad` holds stream, epoch or part name, no identifiers | Same as the item | Row deleted in the last purge step |
| `meta.db.keys`: `item_id`, `epoch`, `nonce`, `wrapped` | Wrapped data key | OP | Useless without the epoch key | Same as the item | Deleted first, at erasure request or sweep |
| `keystore/<epoch>.kek`: 32 random bytes per hourly epoch | Key-encryption key. Never part of a backup | OP | Decrypts every wrapped key of that epoch | Epoch end, never later than first persistence plus the maximum | One overwrite, fsync, unlink at the first sweep after the epoch ended |
| `meta.db.idem`: HMAC tag → `item_id` | Idempotent retries | OP | The tag is an HMAC with a per-vault salt over a key derived from the attempt id; a candidate attempt id can be confirmed by someone holding the salt while the item exists | Same as the item | Deleted with the item |
| `meta.db.tombstones`: `item_id`, `kek_epoch` | Stop a restore from reviving an erased item | OP | Item id only | Until the epoch key is destroyed | Deleted by sweep |
| `meta.db.access_log`: `at` (s), `purpose`, `kind`, `outcome` | Minimal record of key releases and refusals | OP | No item, no actor, no organisation. It cannot answer who read which job | 30 × 24 h from each entry | Deleted by sweep |
| `meta.db.meta`: format, bucket size, maximum retention, `idem_salt`, clock high-water mark, rollback counter, destroyed-epoch watermark; `destroyed_epochs` | Configuration and anti-rollback | OP | None found | None | None. Plain integers and one salt |
| `staging/<item_id>.part` | Ciphertext being written | OP | As the object | Staging grace, default 900 s | Removed by sweep; unindexed files by file age |

## 6. Registrar journal `audit.db` (per organisation)

`ca/journal.py`. Plain SQLite file `<audit>/<org>/audit.db`, owner-only, not encrypted. `Registrar.purge()` deletes by deadline. Every connection to this file sets `PRAGMA secure_delete=ON`, so a deleted row is overwritten in the file and not only unlinked. The file is not vacuumed, and no claim is made about the storage medium below the file.

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `attempts`: `attempt` (UUID), `job` (UUID), `grp`, `workload` (classification, tier, task), `content` (purpose, vault item ids of the request and result parts, a salted SHA-256 of each, first persistence, deadline), `intent_at` (s), `deadline` (s), `state`, `seq` | Deduplication and normalization input | AUD (identifiers through listing and detail), OP | Direct job and attempt linkage, classification, time to the second. This is the only table of the journal that holds the job identifier. The content digests are computed over salt plus content, and the salt exists only inside the encrypted content item, so once the content item has expired a digest cannot confirm a guessed prompt. An intent that is delivered after its own deadline leaves a blank row (a keyed tag of the attempt id, intent time, deadline, nothing else) that only absorbs redelivery; the attempt identifier itself is not written | Intent time | `DELETE ... WHERE deadline<=now` in `purge()`; deleted at once on erasure. The blank row of a late intent goes at the next purge |
| `jobs`: `job`, `deadline` (s). The `job` column holds a **keyed tag**: HMAC-SHA-256 of the job identifier under a random per-journal key. The job identifier itself is not stored here | Decide whether an attempt is the first of its logical job | OP | The tag is the same for every attempt of one job in this journal. Someone who holds the key (`meta.job_key`, below) and a candidate job identifier can confirm it while the row exists. Without the key the tag does not reveal the identifier | Deadline of the first attempt of that job | `purge()`. **Erasure does not delete this row**; the tag stays until the deadline |
| `journal`: `seq`, `attempt` (UUID), `leaf` (record commitment), `item` (vault item id), `grp`, `deadline` (s), `registered_at` (s) | Ordered source journal; maps a sequence number to its private opening | AUD (`GET /audit/v1/attempts` lists sequence, attempt, job, deadline), OP | Attempt identifier, order of events, registration time | Record deadline | `purge()`. On erasure `leaf` and `item` are set to NULL and `attempt` and `grp` are blanked at once, so only the sequence position, the deadline and the registration time remain. An attempt erased while still in flight gets such a row without an opening |
| `intervals`: `epoch`, `revision`, `first_seq`, `gap`, `count`, `root`, `blinding_item`, `state`, `closed_at` (s), `deadline` (s), `verification`, `attestation`, `proof`, `new_opening`, `batch_item`, `error`, `tries`, `finalized_at` (s) | Pipeline state per epoch | OP; AUD sees epoch, state, root, revision | Per-batch record and gap counts with second-precision close and finalize times. A count of 1 with its timestamps describes one job's timing. `new_opening` holds the candidate cumulative totals with blinding until the epoch is finalized | Earliest record deadline of the interval | `purge()` deletes a finalized interval once its deadline has passed, or when it has none, **except the latest interval**, which stays because the cursor continues from it. `blinding_item` and `batch_item` are cleared at the deadline, and `proof`, `new_opening`, `attestation` at finalization |
| `opening`: the current cumulative accumulator opening (`next_seq`, `batches`, 22 totals, blinding), in plaintext | Needed for the next proof and for disclosure | OP | Aggregate totals, readable by the operator even when the cohort rule forbids publishing them | None | Replaced at each finalized epoch; the last value stays indefinitely |
| `counters`: name → integer, including `rejected_<code>`, `gap_events`, `incomplete_intervals` | Operational counts | OP; a subset reaches AUD and observers through status | Counts only | None | None |
| `access_log`: `at` (s), `role`, `action`, `status` | Security log of the audit API: which role called which endpoint with which HTTP status. The action is the method plus fixed endpoint words; identifiers and unknown path segments are replaced by `*` (`ca/service.py`, `route`; `ca/journal.py`, `log_access`) | OP | No job, attempt or item identifier and no person: a token stands for a role. It can show misuse of a role, not who read which job | 30 × 24 h from each entry | `purge()` |
| `meta`: `identity` (organisation, chain, curve, schema), `next_seq`, `job_key` (32 random bytes, hex), transient `first:<seq>` | Journal identity, cursor, key of the job tags | OP | `job_key` lets its holder test candidate job identifiers against the `jobs` tags. It is created once, never rotated and never deleted | None | None |
| `<audit>/generation.json`: `started_at` (s) | First-persistence time of the runtime generation (`ca/deploy.py`, `generation_start`) | OP | None | None | None. It lives in the audit directory, not inside `runtime.db` |

## 7. Runtime database `runtime.db`, native ledger and replicas

`secure_runtime/registry.py` on top of `post_quantum/signing.py` and `submissions/fairshare/trust/ledger.py`. One file `<runtime>/runtime.db`, shared by the four organisations in the single-host demo. Plain SQLite, owner-only, not encrypted.

### 7a. New tables written by the audit intake (`ca/outbox.py`)

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `audit_outbox`: `id`, `origin`, `attempt`, `kind`, `body`, `created_at` (s). Bodies: `intent` (job, attempt, workload, group, content reference, time), `outcome` (attempt, state, time, site, model), `receipt` (attempt, ledger leaf index, acceptance time, metering source and token counts, content reference, time) | At-least-once delivery to the registrar | OP | Job and attempt identifiers, classification, token counts, content item ids and salted content digests when content retention is on. Token counters outside the 32-bit range are not recorded as numbers: the metering source becomes `unknown` | None | Deleted when the registrar acknowledged the event (`acknowledge`, with `secure_delete` on that connection). Bounded at 1024 rows per organisation; a full outbox makes the gateway refuse new work. No time-based deletion: a stopped pipeline leaves rows in place |
| `audit_open`: `origin`, `attempt`, `grp`, `content`, `created_at` (s) | In-flight marker so the result can be bound to the request content | OP | Attempt identifier, content reference | Creation time of the marker | Deleted in the transaction that records a terminal state (`outcome`, `receipt`); deleted by an erasure of that attempt (`ca/journal.py`, `erase`), so a result that arrives later is not stored; otherwise removed by `reap_open` after `abandon_after_s` (default 600 s), at the next `retain()` |
| `audit_staged`: `grp`, `origin`, `created_at` (s) | Write-ahead marker of a content upload | OP | Random group id only | None | Deleted at intent, or by `reap_staged` after the grace period, which also erases the orphaned upload |

### 7b. Pre-existing per-attempt tables

None of these has a per-row deletion path in the code I read.

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `runtime_outgoing`: `origin`, `job`, `attempt`, `state` | Fence one attempt per job at the origin | OP | Job and attempt identifiers | Generation start | None: open gate (whole generation) |
| `runtime_workload_authorizations`: `origin`, `attempt`, `classification`, `tier`, `task` | Bind the receipt to the authorized workload | OP | Classification per attempt | Generation start | None: open gate |
| `runtime_executions`: `origin`, `job`, `attempt`, `executor`, `binding` (SHA-384), `state` | Fence execution at the executor | OP | Identifiers, executor | Generation start | None: open gate |
| `runtime_receipts`: `origin`, `job`, `attempt`, `leaf` | Index a receipt to its ledger leaf | OP | Identifiers | Generation start | None: open gate |
| `runtime_reconciliations`: `origin`, `attempt`, `executor`, `reference`, `recorded_at` (s) | Operator reconciliation of unresolved executions | OP | Identifiers, time | Generation start | None: open gate |
| `messages`: `org`, `kind`, `audience`, `message_id`; `sequences`: `org`, `kind`, `audience`, `highest` | Replay protection | OP | For inference exchanges both `audience` and `message_id` contain the attempt UUID | Generation start | None: open gate |
| `events` (native append-only ledger): `idx`, `body` = `kind`, `accepted_at` (s) and the **full signed receipt envelope** (section 4) | Tamper-evident receipt log | OP | Everything in section 4, in plaintext | Generation start | **None. Triggers `no_update_events` and `no_delete_events` abort any UPDATE or DELETE** (`trust/ledger.py`) |
| `runtime_checkpoints`: `tree_size`, `bundle` (root, hybrid votes, proofs, time) | Signed checkpoints over the ledger | OP | Root only | Generation start | None |
| `key_records`: `key_id`, `org`, Ed25519 and ML-DSA-65 public keys, `active_from`, `status`, `retired_at`, `revoked_at`; `runtime_certs`: TLS fingerprint → key id | Historical issuer keys for verification | OP | Organisation identity | None | None by design: historical keys must stay to verify old receipts |

### 7c. Audit replicas and files next to the database

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `<runtime>/audit-{a,b,c,d}-replica.db`, table `events` | Replicas of the native ledger for checkpoint voting (`secure_runtime/audit.py`) | OP | Each replica is a full copy of the receipt leaves once `RuntimeAudit.checkpoint()` has run. The confidential-audit demo and tests do not call it, so there the replicas stay empty; any deployment that checkpoints has four more copies | Generation start | None: same append-only triggers |
| `<runtime>/audit-*-votes.db` | Last checkpoint vote per auditor | OP | None found | None | None |
| `<runtime>/<org>/<key_id>/ed.pem`, `pq.pem`, `tls-key.pem`, `tls-cert.pem`; `<runtime>/audit-*/ed.pem`, `pq.pem`; `<runtime>/ca-key.pem` | Gateway receipt identity, TLS identity, checkpoint signers, demo CA key (`secure_runtime/cluster.py`) | OP | Private keys are stored as unencrypted PEM, owner-only | None | None |
| `<runtime>/<org>-clients.json` (workload bearer tokens in clear), `<runtime>/<org>/workload-grants.json` (their digests) | Workload authentication | OP | Organisation and classification scope | None | None |

In the single-host demo all of section 7 sits in one temporary directory that is deleted when the process exits (`ca/demo.py`, `main`). That is the only teardown that exists.

## 8. Prover inputs, outputs and artifacts

`ca/prover.py`, `ca/journal.py` `witness()`, `ca/records.py` `circuit_record()`, `submissions/fairshare/zk-audit/cmd/zkaudit/main.go`.

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| Request over a pipe: `circuit`, `domain`, `policy` (public tariff), previous accumulator opening (`next_seq`, `batches`, totals, blinding), `gap_count`, interval blinding, new accumulator blinding, batch blinding | Private witness, statement-level part | PRV, OP | Cumulative totals | In memory only | Python drops its reference after the call (`del witness`); process memory is not scrubbed in Python or Go |
| Per record in the request: `is_adj`, `first_attempt`, `has_receipt`, `has_content`, `outcome`, `source`, `class`, `relation`, `tier`, `site` and `model` (small integer codes), `in_tokens`, `out_tokens`, `units`, `charge`, `adj_credit`, `adj_debit`, `ref_plus1`, `evidence_hi` and `evidence_lo` (two 128-bit limbs of the SHA-256 of the canonical record), `content_c` (blinded content commitment), `blinding` | Circuit projection of one record | PRV, OP | Classification, placement, usage and charge per event, in order, without identifiers. No job or attempt id, no requester, no content, no receipt bytes. The evidence digest covers the full record including identifiers; it is a hash, and its preimage contains two random UUIDs | In memory only | As above |
| Response: `proof`, 7 public inputs, `count`, `new_next_seq`, `new_batches`, `new_totals`, `batch_totals`, timings | Result | OP | Per-batch totals and count come back to the gateway process | In memory only | Not scrubbed |
| Artifacts `<artifacts>/<circuit id>/cs.bin`, `pk.bin`, `vk.bin`, `manifest.json` | Constraint system, proving key, verification key, manifest with digests, sizes, setup label, tool versions | OP; the verification key is public on the ledger | No job data. The proving key is not secret in the sense of the setup trapdoor, see [KEY_GOVERNANCE.md](KEY_GOVERNANCE.md) | None | None |
| Worker environment | Isolation | n/a | The worker gets an empty environment and a private temporary working directory; witness data is never passed in arguments, environment or files (`ca/prover.py`) | Process lifetime | Temporary directory removed when the worker stops |

No witness is sent to an external proving service.

The binary also has a `record` operation that decodes a full canonical private record. It is a second implementation of the serialization (`submissions/fairshare/zk-audit/record/record.go`). It is called only by the agreement test `test_python_and_go_agree_on_the_canonical_record_serialization` with synthetic vectors; the pipeline does not send records to it. If a deployment ever did, the full record, identifiers included, would reach the worker process.

Validators call the same binary to verify proofs (`ca/prover.py`, `verify`). The verifier receives only public material: curve, the governed key, the proof and the seven public inputs. A proof must have the exact serialized length for its curve and declare zero commitments before it is decoded (`cmd/zkaudit/main.go`, `proofLayout`).

## 9. Logs, metrics, traces and process memory

Checked by searching `ca/` for `print`, `logging` and `log`, and by reading the handlers.

| Item | What exists | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| Application logs of `ca/` | No use of the `logging` module. `ca/demo.py` prints to standard error: progress (circuit name and constraint count), the local portal URL, the output path and the genesis hash. **It also prints the private demonstration transcript to standard error unless `--transcript` names a file**. With no `--output` it prints the report to standard output | Whoever runs the demo, and whatever captures its standard error | The transcript holds values of one synthetic job and per-batch totals (section 10). A deployment must not route that stream into a log collector | n/a | n/a |
| Prover diagnostics | Standard error of the worker and of the build is discarded; the Go logger is disabled (`zerolog.SetGlobalLevel(zerolog.Disabled)`, `logger.Disable()`); errors are stable codes | n/a | None found | n/a | n/a |
| Audit API request log | The HTTP handler inherits `JSONHandler` with `quiet = True` (`tooling/inferentienet/httpjson.py`): no request line is printed. Every call is recorded in the registrar's `access_log` table instead (section 6) | OP | Role, endpoint shape and status only. There is still no record of which person read which job | 30 × 24 h per entry | `purge()` |
| Dashboard request log | `log_message` is a no-op (`submissions/fairshare/dashboard/server.py`) | n/a | None | n/a | n/a |
| Error texts | Stable codes without values: `VaultError`, `AuditError`, `RecordError`, `FieldError`, `ProverError`, `MarketRejected`. `Pipeline.last_error` holds such a code or, for an unexpected failure, only the exception class name (`pipeline_pass_failed:<class>`), never a message | Callers; OP through `Pipeline.status()` | Tested for the vault in `test_no_sensitive_strings_in_errors_reports_or_repr` | n/a | n/a |
| Metrics, in memory | `Pipeline.timings` (epoch, **record count of the batch**, proving times), `Intake.refused` (counts by reason), `Pipeline.last_error` | OP; `timings` is copied into the demo transcript | The record count per epoch is hidden on the ledger | Process lifetime | None |
| Metrics, persistent | Registrar `counters`, vault `health()` counts | OP, AUD and observer through `/audit/v1/status` | Counts only | None | None |
| Traces | None. No tracing library is used in `ca/` | n/a | n/a | n/a | n/a |
| Gateway process memory (pre-existing) | `StrictGateway.outgoing` keeps, per attempt id, the response returned to the client, which includes the output text; the map is capped at 10 000 entries and I found no eviction (`tooling/inferentienet/providers/gateway_runtime.py`) | OP with process access | Output text and identifiers in memory | Process lifetime | None until the process exits |
| Pre-existing gateway and peer servers | Not audited for logging in this inventory | | | | |

Evidence that nothing private reaches standard output or error during a run with content retention enabled: `test_no_private_material_in_ledger_exports_state_validator_stores_or_logs` (captures both streams and scans them).

## 10. Exports

| Item | Content | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| Base export (`ca/demo.py`, `export`): `profile`, `genesis_hash`, `genesis`, `chain` (all blocks with votes), `summary` | Independent replay of certificates, state roots and every proof | CO | Sections 1 to 3 | None | Outside the system once written |
| Demo report (`--output`, or standard output): the base export plus `execution`, `trusted_setup`, `retention_clock`, `sealed_classes_for_legacy_market` | Evidence of one demo run that anyone can replay | Whoever receives the file | Sections 1 to 3 only | None | Outside the system once written |
| Demo transcript (`--transcript` file, or standard error by default): what the run's auditor saw | Evidence of the private half of the demo | Whoever runs the demo | **Not ledger material.** For one synthetic job: outcome, destination site, model, policy and tariff version, measurement source, units and charge (`inspection`); the per-batch totals of that job's epoch (`batch_totals_recomputed`); per-epoch record counts with proving times (`pipeline.proving`). No job or attempt identifier | None | Outside the system once written |
| Benchmark output (`bench/measured/*.json`, `ca/benchmark.py --out`) | Timing and size measurements on synthetic input, with the digests `cs_sha256` and `vk_sha256` of development setups | Public (repository) | Top-level keys checked for one file: no key bytes, no witness. Not reviewed field by field; see [BENCHMARK.md](BENCHMARK.md) | None | Tracked in git |
| Committed test vectors `submissions/fairshare/zk-audit/vectors/*.json` | Cross-language agreement | Public (repository) | `usage-batch-v1-*.json`: a fully synthetic witness, including synthetic blindings. `record-v1.json`: 4 valid and 19 invalid encodings of **synthetic** canonical records with fixed synthetic identifiers (network `onegov-vector`), shared by the Python and Go implementations of the record encoding. Not operational data | None | n/a |

The test scan (`test_no_private_material_in_ledger_exports_state_validator_stores_or_logs`) covers the base export and the standard streams of the test run. It does not cover the demo transcript.

## 11. Backups

| Item | Content | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| Vault backup (`export_backup`): a copy of `meta.db` reduced to retained items, their wrapped keys, live tombstones, four configuration values, plus the ciphertext objects. No keystore, no access log | Disaster recovery of the vault | OP of the backup location | Ciphertext and wrapped keys. Unreadable without the live epoch key | The original deadlines travel with the rows and are re-validated on restore | Not deleted by this code. It becomes undecryptable when the live epoch key is destroyed. `restore_backup` applies expiry, tombstones and key destruction before serving anything |
| Backups of `audit.db`, `runtime.db`, replicas, validator stores, key files, artifacts | Not managed by this code at all | Unknown | Full plaintext copies of sections 6 and 7 | None | None: open gate |
| Backups of the keystore made outside the vault | Not managed | Unknown | Would defeat epoch-key destruction | None | None: open gate |

## 12. Browser and API responses

### 12a. Public and organisation summary (`ca/service.py` `public_summary`, served by the dashboard at `/api/audit/v1` and rendered at `/audit`)

The dashboard accepts only loopback Host headers and validates the summary against a closed shape before serving or rendering it (`submissions/fairshare/dashboard/audit_view.py`, `validate`).

| Field group | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `schema_version`, `audience`, `execution`, `as_of_ms` (ms) | Context | PD | None | n/a | Response only; `Cache-Control: no-store` |
| `ledger`: `profile`, `chain`, `height`, `validators` (count), `finalized_by` (validator names) | Which chain, how far | PD | Organisation names | n/a | Response only |
| `circuit`: `id`, `curve`, `scheme`, `status`, `setup`, `vk_sha256` | Which key verifies | PD | None. Only the first circuit id in sorted order is shown | n/a | Response only |
| `min_cohort`; `streams[]`: `organisation`, `epochs_finalized`, `incomplete_intervals`, `source_pending`, `proof_status`, `disclosures`, `disclosure` (`epoch`, `events`, 22 named `totals`) | Approved aggregates and proof status per organisation | PD | Organisation-level activity and the disclosed aggregates | n/a | Response only |
| `envelopes[]`: `stream`, `epoch`, `height`, `circuit`, `gap`, `source_revision`, `proof_bytes`, `verified` | One line per finalized epoch | PD | Number and order of epochs per organisation, gap bit, re-attestation | n/a | Response only |
| `retention` (only when `audience` is `organisation`): the status block of 12b | An organisation's own operator view | The organisation's own portal user | Aggregate counts of one organisation. The demo portal serves this variant for `gemeenten` on a loopback port without a token | n/a | Response only |

### 12b. Auditor API (`ca/service.py`, loopback listener from `ca/deploy.py` `serve`)

Every endpoint needs a bearer token that maps to one role of that organisation. Responses carry `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Query strings are refused. The six endpoints are also described in [`openapi.yaml`](openapi.yaml), which was not compared field by field with this table.

| Endpoint and fields | Purpose | Audience | Linkage risk | Clock | Deletion |
|---|---|---|---|---|---|
| `GET /audit/v1/status`: organisation, `max_retention_hours`, counts of registered, proven, unproven, gap, retained, open, content items, vault states, last purge, intake state and reason | Aggregate pipeline and retention status | Roles `observer`, `auditor`, `content_auditor`, `erasure_officer` | Counts only | n/a | Response only |
| `GET /audit/v1/attempts`: `sequence`, `attempt`, `job`, `available_until` (s) per retained journal row | Index of inspectable events | `auditor` | Identifiers. The query returns only rows whose deadline lies in the future | Record deadline | Refused at the deadline; rows purged afterwards |
| `GET /audit/v1/attempts/<uuid>`: per event the readable record (organisation, requester, job, attempt, kind, executor, destination, model, classification, tier, task, relation, policy and tariff version, outcome, usage with measurement source, charge, adjustment, evidence kind with key id, acceptance time and byte length, retention times, content purpose and manifest digest), the evidence check, and the lifecycle status with epoch and source root | Job inspection during retention | `auditor` | Complete per-job view. The response leaves the system: what the auditor's client stores is unmanaged | Record deadline | `410 unavailable_or_expired` after expiry, erasure or purge, and for identifiers that never existed |
| `GET /audit/v1/epochs/<n>`: batch opening (`first_seq`, `gap`, `count`, totals, **blinding**), named totals, recomputed commitment, source root, revision, domain, curve | Independent recomputation of one batch statement | `auditor` | Per-batch totals and a commitment opening leave the system | Interval deadline | `410` afterwards |
| `POST /audit/v1/attempts/<uuid>/content` with `purpose`: `retention_purpose`, `access_purpose`, `digests_match`, `request`, `result` | Read retained content | `content_auditor` | Free text leaves the system. Both parts are returned and checked against their salted digests | Content deadline | `410` afterwards |
| `POST /audit/v1/attempts/<uuid>/erase`: `state` | Earlier erasure | `erasure_officer` | The body is `{"state": "erasure_requested"}` whether or not the attempt existed, so the answer does not reveal existence (`test_earlier_erasure_revokes_access_at_once_and_cancels_pending_witness_use`) | n/a | n/a |

Tokens are generated at install time, shown once and kept only as digests by the service (`provision_grants`). A token stands for a role, not for a person.

## 13. Where each category lives

| Category | Locations |
|---|---|
| Account and role keys | Public: genesis `validators`, `actors`, `attest_key`; `key_records`. Private: validator, role and registrar attestation keys in process memory only (`ca/deploy.py`); gateway, TLS, checkpoint and CA keys as PEM files in the runtime directory; vault data keys (wrapped) and epoch keys; audit API tokens in memory, digests in the service; workload tokens in `<org>-clients.json` |
| Organisation and provider identities | Everywhere. On the ledger: stream, actor and validator names. Privately: `origin`, `executor`, `site` in receipts, records and runtime tables |
| Job and attempt identifiers | Native receipts and `events`; `runtime_*` tables; `messages` and `sequences`; `audit_outbox`, `audit_open`; registrar `attempts` (job and attempt) and `journal` (attempt); vault `record` objects; auditor API responses. The registrar's `jobs` table holds a keyed tag of the job identifier, not the identifier. Never on the ledger |
| Model names | Publicly: the code table in the governed policy. Per job: receipts, vault records, `outcome` outbox bodies, auditor responses, the demo report's `inspection` block. In the prover only as a small integer code |
| Classification | Per job: `runtime_workload_authorizations`, receipts, outbox bodies, registrar `attempts.workload`, vault records, prover projection (code), auditor responses. Never per job on the ledger |
| Timestamps | Seconds: intent, acceptance, registration, close, finalize, deadlines, attestation validity, vault access log. Milliseconds: genesis and block time, `active_from_ms`, `status_changed_ms`, proposal expiry |
| Token counters | Outbox `receipt` body, vault record, prover projection, auditor responses. On the ledger only as hidden running totals, public after a disclosure as `input_tokens` and `output_tokens` sums |
| Prices | Public tariff in the policy. Per job: `charge` in the vault record, prover projection, auditor responses, demo report. Summed in disclosures |
| Signatures | Ed25519: transactions and block votes. Hybrid Ed25519 plus ML-DSA-65: source attestations (on the ledger), native receipts (private), purge receipts |
| Commitment openings | Record blinding: vault `record` object. Interval blinding and batch opening: vault `opening` objects. Accumulator opening: `audit.db.opening` in plaintext, `intervals.new_opening` while proving, and on the ledger only when disclosed. Content blinding: inside the record |
| Proof inputs | Public inputs: on the ledger and in envelopes. Private witness: prover pipe and process memory only |
| Storage paths | Not stored in any record, transaction, error or response. The registrar stores vault item ids, not paths. The test scan forbids the run directory in exports and standard streams |
| Nullifiers | None. The circuit has no nullifiers |

## 14. The legacy v1 market chain

Not part of this profile, but it runs on the same quorum log code and can be correlated with it.

- For existing genesis documents nothing changed: `onchain_market/state.py` adds `sealed_classes` to the state only when the genesis has that key (`test_legacy_market_rejects_sealed_classes_and_keeps_legacy_genesis_unchanged`).
- The v1 chain stores per job, on-chain and without expiry: job reference, classification, tier, task, input and output estimates, maximum price, expiry, site, model, unit price, escrow, cost, the bidding account, a time window in milliseconds, and at settlement the attempt, units, token counts, measurement source, the SHA-256 of the native receipt and a hybrid settlement envelope (`onchain_market/state.py`, `onchain_market/market.py`).
- A v1 genesis that carries `sealed_classes` rejects a bid in those classes before it becomes a transaction, and a gateway with the audit sink installed refuses to dispatch sealed classes through the market adapter (`onchain_market/runtime.py`).
- None of this erases historical v1 transactions or copies of them.
- Confidential financial settlement is deliberately unavailable: the audit profile proves charge totals and moves no credits (`ca/service.py`, `financial_settlement_finalized` is always false).

## 15. What is deliberately not stored anywhere

- An identity of the individual requester. `requester` is always `None`.
- Prompts and outputs, unless a content rule with an explicit purpose is configured for that workload; with zero retention nothing is written (`test_content_retention_is_off_by_default_bounded_when_enabled_and_zero_persists_nothing`, `test_zero_retention_writes_nothing_at_all`).
- Per-job data of any kind on the audit ledger.
- Per-batch totals on the audit ledger. They exist privately until the batch opening expires.
- A lookup table of expired jobs. After purge the registrar holds no attempt, job or journal row for them (`test_accepted_proofs_verify_after_expiry_while_details_and_new_proofs_are_unavailable`).
- The job identifier in the registrar's job-linkage table. It holds a keyed tag; the key is in the same file.
- Nullifiers or any per-record public tag.
- Witness data in command arguments, environment variables, temporary files or diagnostics.
- The setup randomness of the development setup. The tool states it was generated in process and not retained; this is a statement of the tool, not something an outsider can verify.
- The salts of the request and result digests in native receipts, in the code I read.
- Financial settlement state for confidential work.
- A legal-hold switch.

## 16. Open risks in this inventory

1. **Native runtime ledger and replicas.** `events` holds full receipt envelopes in plaintext and forbids deletion. So do the per-attempt runtime tables and the replay markers. The only purge is destroying the whole runtime generation, and that teardown is not automated. See [RETENTION.md](RETENTION.md).
2. **The latest interval row and the accumulator opening have no expiry.** `audit.db.intervals` keeps the record count, gap count and second-precision times of the latest interval until a newer one replaces it; older intervals are deleted at their deadline. The accumulator opening is plaintext: the operator can read cumulative totals at any time, including while the cohort rule forbids publication.
3. **Splits inside a cohort.** The cohort rule covers new attempts, new billable completions and new adjustments. A disclosure that passes it can still describe fewer events in one cell: usage per measurement source, a single outcome count, a single `policy_exceptions` count (`ca/ledger.py`, `cohort_allows`, whose docstring says so).
4. **Activity timing on the ledger by default.** Organisation, block time of each source and batch, epoch count, gap bit, source revision and circuit capacity are visible. Unless a deployment sets `cadence_s`, intervals are closed on activity, so block times track when work arrived.
5. **The demo transcript goes to standard error by default.** It contains values of one job and per-batch totals. Synthetic here; a real deployment must not reuse that output path.
6. **Access is recorded per role, not per person.** The registrar's access log has role, endpoint shape and status; the vault access log has purpose, kind and outcome. Neither names a person or an item.
7. **Outbox rows have no time bound** while the pipeline is stopped. They carry job and attempt identifiers. `Pipeline.run()` exists, but `ca/deploy.py` `install()` and the demo do not start it.
8. **The job-tag key sits next to the tags.** `meta.job_key` is in the same unencrypted file as `jobs`, is never rotated, and outlives every tag. The tag of an erased attempt's job stays until the original deadline.
9. **Unmanaged copies**: backups of `audit.db` and `runtime.db`, anything an auditor's client stored, the gateway's in-memory response map, process memory of Python and Go, SSD remnants.
10. **Keys without custody.** Validator, role and attestation keys live in process memory; gateway and CA keys are unencrypted files; there is no HSM, rotation or revocation for ledger actors.
11. **Legacy chain correlation.** Where the v1 market chain is also used, its per-job transactions can be joined with audit-chain timing for the same organisation.
12. **Live provider journal.** `tooling/inferentienet/providers/journal.py` writes a per-attempt dispatch table for live provider calls. It is not exercised by the confidential-audit runs (mock execution only) and is not inventoried here.
13. **Overwriting in `runtime.db` covers the audit tables only.** Every deletion from `audit_outbox`, `audit_open` and `audit_staged` sets `secure_delete` on its connection. The pre-existing runtime tables and the native ledger are never deleted from at all (item 1).
