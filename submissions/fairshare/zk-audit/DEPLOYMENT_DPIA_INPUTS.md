# Deployment and DPIA inputs

Structured inputs for the organisations that would be responsible for a deployment, and for their jurists and data protection officers. These are engineering facts and open questions. They are **not legal conclusions**.

Related: [data inventory](DATA_INVENTORY.md) · [retention matrix](RETENTION.md) · [key governance](KEY_GOVERNANCE.md) · [ADR](ADR.md) · [circuit specification](SPEC.md)

**Verified against.** Commit `6cf8977` of branch `hackathon/confidential-audit-zk`, read on 2026-12-09. No test was run for this document: code and tests were read, and test names are cited as the place where a behaviour is asserted. External sources were fetched on 2026-12-09; section 15 states exactly what was and was not confirmed.

**Paths.** `ca/` is `tooling/inferentienet/confidential_audit/`.

Licence of this document: CC BY 4.0.

## 1. Scope and status

- **Prototype.** A two-day hackathon prototype in which four simulated Dutch government organisations (`ministerie`, `uitvoering`, `provincie`, `gemeenten`) share AI inference capacity through gateways.
- **Synthetic data only.** All workloads, capacity and tariffs are synthetic or fictional. Inference is a mock; usage is a mock token estimate.
- **No legal certification.** Nothing here has been assessed by a supervisory authority, a certification body or an external reviewer.
- **No claim of automatic anonymization.** The design keeps identifying data off the ledger and deletes private evidence on a schedule. Whether what remains is anonymous in a given deployment is a contextual legal assessment that this document does not make.
- **No claim of production readiness.** Open gates are listed in section 12 and in [RETENTION.md](RETENTION.md).
- **"GDPR-proof logger" is a product objective.** Reaching it needs technical evidence and organizational evidence: decided roles, a legal basis per purpose, a completed DPIA, key custody, an operated deletion procedure, and incident procedures. The code supplies part of the technical evidence and none of the organizational evidence.

What the feature does: compute usage and accounting are made independently verifiable on a permissioned quorum log with zero-knowledge proofs, while the evidence about individual jobs stays in encrypted off-chain blobs that expire after at most 30 × 24 hours.

Two audit capabilities, never both for the same job at the same time:

1. **During retention**, an authorized auditor of the owning organisation can inspect jobs, attempts and receipts and, with a separate role and a stated purpose, optional content.
2. **After expiry**, only approved aggregate statements and the proofs already accepted remain verifiable. Individual jobs cannot be reconstructed, and the lookup answers `unavailable_or_expired` for expired and for never-existing identifiers alike (`ca/service.py`).

## 2. Data flows

```
 client (holds an organisation-scoped workload token; no personal identity is authenticated)
   │  prompt, classification, tier, task, job id, attempt id
   ▼
 ORIGIN GATEWAY (organisation A)
   │  ① optional: prompt encrypted into A's vault, only if a content rule with a purpose exists
   │  ② intent written to runtime.db: runtime_outgoing, workload authorization, audit_outbox, audit_open
   │     (if durable audit intake cannot be guaranteed the request is refused here)
   │  ③ signed inference request over mutual TLS: job id, attempt id, site, model, workload, salted digests, prompt
   ▼
 EXECUTOR GATEWAY (organisation B, or A itself)
   │  runs the model (mock in this prototype)
   │  writes runtime_executions; signs a hybrid receipt (Ed25519 + ML-DSA-65)
   ▼
 RECEIPT back to A
   │  A verifies it and appends the full envelope to the native runtime ledger (events) in runtime.db
   │  optional: output text encrypted into A's vault
   ▼
 AUDIT OUTBOX (runtime.db, A)        retry payloads, deleted once applied
   ▼
 REGISTRAR (A)                       re-verifies the receipt with the historical issuer key,
   │                                 normalizes it into the private record, assigns a sequence number
   ├──► VAULT (A)                    encrypted record + blinding, optional content, openings; expires ≤ 30 × 24 h
   └──► JOURNAL audit.db (A)         sequence → attempt → commitment → vault item; rows deleted at the deadline
   ▼
 interval closed ──► blinded source commitment, attested by A's registrar key ──► AUDIT LEDGER ("source")
   ▼
 PROVER (local Go process of A)      sees the circuit projection of each record and the blindings; in memory only
   ▼
 proof + blinded running totals ──► AUDIT LEDGER ("batch"), verified and replicated by all four VALIDATORS
   ▼
 optional, cohort rule permitting: cumulative totals opened ──► AUDIT LEDGER ("disclose")
   ▼
 ┌─ AUDITOR of A, role-scoped API: jobs, attempts, receipts, batch openings; content with a separate role
 └─ DASHBOARD / consortium observers: approved aggregates, proof envelopes, gap bits, key identifiers
```

What crosses an organisational boundary:

| Flow | From → to | Content |
|---|---|---|
| Inference request and result | Origin → executor → origin | Prompt and output (processed, not stored by the audit code at the executor), job and attempt ids, workload, receipt |
| Ledger transactions | Each organisation → all validators | Commitments, proofs, attestations, governance votes, disclosed aggregates. No per-job data (see [DATA_INVENTORY.md](DATA_INVENTORY.md) sections 1 to 3) |
| Certified chain export | Any validator → observers | The same |
| Auditor API responses | An organisation's audit service → its own auditors | Per-job detail during retention |

In the single-host demo every arrow stays on one machine.

## 3. Roles: assumptions to be decided

The code defines technical roles. It does not and cannot decide who is controller or processor. The EDPB blockchain guidelines ask for "a careful assessment of the roles and responsibilities for each processing activity" (paragraph 36) and note that a permissioned design "offers a clearer allocation of responsibilities" (paragraph 40). The questions below have to be answered per deployment, in writing, before production.

| Technical role in the code | What it does | To be decided |
|---|---|---|
| Origin organisation's gateway, registrar, vault, journal | Receives the workload, keeps the private record and the retention clock, serves the auditor API | Is the origin organisation the controller for its own records? For which purposes? Is the operator of its gateway host the same legal entity or a processor under an Article 28 contract? |
| Executor organisation's gateway | Runs another organisation's workload and signs the receipt; keeps `runtime_executions` rows and, in the single-host demo, shares `runtime.db` | Is the executor a processor of the origin, a separate controller, or a joint controller for the shared capacity arrangement (Article 26)? What does it keep, for how long, and on whose instruction? |
| Validators (one per organisation) | Replicate every block and the state; verify proofs | Are validators recipients of the replicated metadata (Article 4(9))? Is any of that metadata personal data in this deployment? Does a validator determine purposes and means, or only apply fixed rules (compare paragraph 42 of the blockchain guidelines)? |
| Registrar | Verifies receipts, normalizes records, attests the source commitment | The registrar is trusted by everyone else for verification and normalization. Who operates it, and who answers for a wrong attestation? |
| Prover | Sees the circuit projection of every record | Same host and same organisation as the registrar in this prototype. If proving were ever outsourced, that party would be a processor with access to per-event classification, placement, usage and charge. The code sends no witness to an external service today |
| Auditor roles (`observer`, `auditor`, `content_auditor`, `erasure_officer`) | Role tokens per organisation | Which natural persons hold which role? A token stands for a role, not a person. The code records role, endpoint shape and status of each call, not the person and not the job |
| Governors (one key per organisation) | Three of four decide key registry and tariff changes | Who holds the key, under what mandate, with what custody? |
| The consortium as a whole | Runs the ledger, sets `min_cohort`, the tariff, the circuits | Is there a joint-controller arrangement for the ledger and its governance? Who is the contact point for data subjects? |

The single-host demo implements role separation in code. It is **not institutional custody**: one operating-system user holds every organisation's database, vault, keystore and keys (`ca/journal.py`, module docstring).

## 4. Purposes

Purposes the design serves, as engineering statements. Each needs confirmation and a legal basis from the responsible organisation.

| Purpose | Data used | Where |
|---|---|---|
| Accountability of shared compute: prove that reported usage and charges follow from registered, receipt-backed events under the governed tariff | Private records as witness; commitments and proofs on the ledger | Vault, prover, ledger |
| Internal audit during retention: answer what ran, where, under which policy, with what outcome, usage and charge | Private records, receipts | Vault, auditor API |
| Aggregate reporting to the consortium and the public | Cumulative totals, only when the cohort rule allows | `disclose` transactions, dashboard |
| Optional content review for a stated audit purpose | Prompt and output | Vault `content` items; off by default, own shorter deadline |
| Replay protection and tamper evidence of the runtime (pre-existing) | Per-attempt rows, full receipts | `runtime.db` |
| Operations: detect a stalled pipeline, a failing purge, a backlog | Counts and states | Status endpoint, dashboard |

Purposes the design does **not** serve: monitoring of individual employees (no requester identity is stored), financial settlement of confidential work (deliberately unavailable), long-term archiving of job detail.

## 5. Legal-basis questions

Listed, not answered. For public authorities performing their tasks, do not assume legitimate interest or consent.

Why not assume them: the last subparagraph of Article 6(1) GDPR reads "Point (f) of the first subparagraph shall not apply to processing carried out by public authorities in the performance of their tasks." For consent, the blockchain guidelines recall that it must be freely given and withdrawable without detriment (paragraph 71) and recommend against it where the architecture cannot delete on withdrawal (paragraph 116).

1. Which legal basis applies to each purpose of section 4, per organisation? If Article 6(1)(c) or (e): which provision of Union or Member State law lays it down, as Article 6(3) requires?
2. Is audit use of workload metadata compatible with the purpose for which the workload data was collected (Article 5(1)(b))?
3. Can prompts or outputs contain special categories of personal data (Article 9(1))? The classification `bijzonder` exists. If so, which Article 9(2) exception covers processing and, separately, optional content retention?
4. Are employees of the organisations data subjects of the audit trail even though no requester identity is stored? Consider small teams, unusual workloads and matching by time.
5. Is any value that reaches the validators personal data in this deployment (organisation activity timing, epoch counts, disclosed aggregates with small cells)? If so, what is the basis for disclosing it to the other organisations?
6. Does the executor organisation need its own basis for what it keeps about the origin's jobs?
7. Is there a legal obligation to keep any of this **longer** than 30 days (section 6)? Is there one to keep it **shorter**?
8. Does national law add conditions (for the Netherlands for example the implementation act for the GDPR, archival law, open-government law)? Not researched for this document.
9. Do the organisations' existing records of processing (Article 30) and privacy notices cover this processing?

## 6. Retention and deletion

Technical detail and evidence: [RETENTION.md](RETENTION.md).

- **The GDPR prescribes no universal 30-day period.** Article 5(1)(e) requires that personal data be "kept in a form which permits identification of data subjects for no longer than is necessary for the purposes for which the personal data are processed". How long is necessary depends on the purpose.
- **30 × 24 hours is this product's requirement**, chosen by its designers as a hard upper bound for private job evidence. It is not derived from a legal rule and it is not a legal safe harbour.
- **The responsible organisation has to decide** the purpose-specific period within that bound, the exceptions, and how to handle any conflicting statutory preservation duty, for example under archival law. The EDPB design guidelines put it this way: "The controller shall be able to justify why the period of storage is necessary for the purpose and the personal data in question" (Guidelines 4/2019, paragraph 82).
- **There is deliberately no legal-hold switch in the code.** No setting lengthens retention: the vault rejects a maximum above 30 days and the registrar rejects a longer period. A deployment that needs longer retention of job-level evidence is **incompatible with the stated maximum**. That has to be flagged and decided, not worked around by copying evidence elsewhere, by exporting auditor responses on a schedule, or by keeping backups of the keystore.
- **What actually expires in 30 days**: the vault (records, content, openings) and the registrar's job-linkage rows, provided the pipeline is driven. See the three kinds of bound in [RETENTION.md](RETENTION.md) section 3.
- **What does not**: the native runtime ledger with full receipts, the runtime's per-attempt rows, the latest interval row with its per-batch counts, unmanaged backups, anything exported or copied, and the ledger itself. For the native runtime tier the code only stops new intake after 30 days; destroying and rotating the generation is an operator procedure that does not exist yet.
- The same design guidelines list, among storage-limitation elements, "Automation – Deletion of certain personal data should be automated" and "Backups/logs – Controllers shall determine what personal data and length of storage is necessary for back-ups and logs" (paragraph 82). Measured against that: the code has a cleanup loop (`Pipeline.run`) that nothing starts or supervises by default, and backups of `audit.db` and `runtime.db` are not managed at all.

## 7. Data-subject rights: what the system can and cannot do

| Right | What exists | Limits |
|---|---|---|
| Access (Article 15) | During retention, an auditor can list retained events and read a job's record through the audit API | There is no index by person: `requester` is always empty. The organisation must map a person to job or attempt identifiers from its own client systems. After expiry nothing can be produced. The API records role, endpoint shape and status of each call, not the person and not the job |
| Erasure (Article 17) | The `erasure_officer` role erases one attempt. The vault group is revoked at once, physical deletion follows at the next sweep, and pending proofs that would use it are cancelled (`test_earlier_erasure_revokes_access_at_once_and_cancels_pending_witness_use`). Erasure is sticky: a registration or a result that arrives afterwards brings nothing back (`test_erasure_is_sticky_against_a_registration_or_a_result_that_arrives_afterwards`). The endpoint answers the same whether or not the attempt existed | Not erased by that call: **the receipt of the same job in the native runtime ledger and the per-attempt runtime rows**, which have no row deletion; the sequence position of the event, which stays as a declared gap; a keyed tag of the job identifier in the registrar, which stays until the original deadline; the contribution to already proven running totals; exports; whatever an auditor already read |
| Erasure of ledger content | None. Ledger transactions cannot be erased | This is the reason the ledger carries only commitments, proofs and approved aggregates. The blockchain guidelines ask that personal data on a chain can be "effectively rendered anonymous" on an erasure request, which "presupposes" that on-chain data does not allow direct identification and that off-chain data allowing indirect identification is erased (paragraph 103). Whether this design meets that in a deployment is for the DPIA |
| Rectification (Article 16) | Appended, authorized accounting adjustments. History is never rewritten (`test_adjustments_need_authorization_and_are_appended_not_rewritten`). The guidelines accept a subsequent transaction as a way to meet rectification "in some cases" (paragraph 106) | An adjustment corrects an amount only. A wrong non-monetary field in a record (classification, model, site) cannot be corrected; the options are erasure or waiting for expiry. Adjustments are disabled unless an authorization verifier is configured. An adjustment record copies the identifiers of the attempt it refers to and inherits that attempt's retention clock |
| Restriction (Article 18), objection (Article 21) | No mechanism. There is no restriction flag and no legal hold | To be handled organizationally, or the gap accepted and documented |
| Information (Articles 13 and 14) | None in the code | Organizational |
| Automated individual decision-making (Article 22) | The audit profile makes no decision about a person. I found none in `ca/` | The pre-existing routing and admission logic was not assessed here |

A disclosed aggregate cannot be withdrawn. If a disclosure turns out to have exposed a small cell, there is no remedy on the ledger.

## 8. Regional storage and transfers

- **The reference implementation stores locally.** The vault is a directory on the gateway host (`ca/vault.py`). `audit.db` and `runtime.db` are local SQLite files. The prover is a local process. No witness or evidence is sent to an external service.
- **A future regional object-store adapter** must meet the contract in the vault docstring: durable put with an atomic publish step, read, delete with an observable result, listing for orphan detection, and no provider-side versioning, replication or soft delete outside the managed scope. Metadata, wrapped keys and the keystore stay with the gateway owner, the keystore in a KMS or HSM with real key destruction.
- **Such an adapter must document its real deletion bound.** An asynchronous object-lifecycle rule ("delete after N days") is not automatically a strict 30-day physical guarantee: lifecycle deletion can lag, versioned buckets keep prior versions, replication and provider backups keep copies. What the design can still rely on in that case is bound C: the ciphertext is useless once the epoch key is destroyed, provided the keystore is not in that store.
- **Validators determine where ledger data lives.** Every validator holds every block. The blockchain guidelines note that transfers arise "when data is shared across nodes that are based outside of the EU" (paragraph 74). In this prototype all four validators are local processes on one host. A deployment has to fix the location of each validator and of each export recipient.
- **Live inference providers** are outside the confidential-audit runs, which use mock execution only. A live provider call is a separate data flow with its own journal (`tooling/inferentienet/providers/journal.py`) and is not assessed here.

## 9. Operator access

Who can read what, technically. "Operator" means whoever has file-system and process access on the host.

| Party | Can read |
|---|---|
| Operator of an organisation's gateway host | Everything of that organisation: `runtime.db` including full receipts, `audit.db`, the vault **and its keystore**, so every record and content item within retention; process memory with keys, plaintext and witnesses; the accumulator opening with cumulative totals at any time |
| Operator of the executor's host | Prompts and outputs of jobs it executes, in transit and in process memory; its own `runtime_executions` rows; in the single-host demo, the shared `runtime.db` |
| Validators | Ledger only: organisation, block times, epochs, gap bits, revisions, circuit ids, commitments, proofs, attestations, governance votes, disclosed aggregates |
| Auditor of the owning organisation | Per-job records and batch openings during retention, through the API |
| Content auditor | Retained request and result content, with a stated purpose. The purpose is written to the vault access log without the actor |
| Erasure officer | Can erase; cannot read |
| Observer | Aggregate status |
| Another organisation's auditor | Nothing: its token matches no grant (`test_authorized_job_lookup_and_denial_across_tenant_and_role_boundaries`) |
| Public dashboard reader | Approved aggregates, proof envelopes, key identifiers |

Points for the deployment:

- The vault is explicitly not an authorization layer: the caller performs role checks (`ca/vault.py`, module docstring). Encryption at rest protects against a stolen disk or backup, not against the operator who also holds the keystore.
- Separation of duties between the party that holds the ciphertext and the party that holds the keystore is possible by design (the keystore is a separate directory and is never in a backup) and is not implemented.
- In the single-host demo there is no separation between organisations at the operating-system level.
- Access by auditors is logged per role, not per person.

## 10. Incident responsibility

To be assigned. Article 33(1) GDPR places notification on the controller, "without undue delay and, where feasible, not later than 72 hours after having become aware of it". Who that is here depends on section 3.

| Event | How it becomes visible | To be decided |
|---|---|---|
| A purge is failing or late | `purge_failed`, `missed_bound`, `complete: false` in the status endpoint and the organisation's dashboard view; the gateway refuses new work when a failed item is overdue | Who watches, who acts, within what time |
| The cleanup is not being run | The gateway refuses new work after 120 s without a pipeline tick | Who starts and supervises the cleanup loop, which nothing starts by default |
| The runtime generation passed 30 days | The gateway refuses new work (`runtime_generation_expired`) | Who destroys and rotates the generation, with which evidence |
| Host clock moved backwards | `clock_rollback_detected` in vault health | Who investigates |
| Compromise of an epoch key, a vault, or a host | Not detected by the code | Breach assessment per organisation |
| Compromise of a role key, governor key, registrar attestation key or validator key | Not detected by the code. No rotation or revocation exists for ledger actors | Consortium procedure; a new genesis is the only technical answer today |
| A forged proof under the development key | Not detectable by validators | See [KEY_GOVERNANCE.md](KEY_GOVERNANCE.md) |
| A flaw in the proof system, a gadget or the hash | External disclosure | Three-organisation disabling; the guidelines recommend "an emergency plan to update algorithms when a vulnerability is identified" (paragraph 114) |
| A tariff change is decided while work is still unattested | The gateway refuses new work (`audit_policy_out_of_date`); the pipeline tries to close outstanding work inside the grace window (default one hour) | Who makes sure the pipeline is running during the window, and who restarts the registrars with the new tariff. Work that misses the window can only be erased or expire, and is then a declared gap |
| The ledger stops accepting blocks | Submissions fail (`recover_prepared_block_first`, `verifier_unavailable`, `quorum_unavailable`); unproven events accumulate until the gateway refuses new work | A block prepared by only some validators can halt the simplified quorum log. Each validator also needs a local helper process to verify proofs. Who recovers the log, and what happens to evidence that expires meanwhile |
| A disclosure that exposed a small cell | After the fact only | Irreversible on the ledger; who assesses and communicates |
| An auditor exported job detail | Not detected by the code | Organizational control |

## 11. DPIA question list

The blockchain guidelines list what a DPIA for blockchain-related processing should address (paragraph 98): a systematic description, necessity and proportionality, the risks, and the measures. The questions below are specific to this design.

**Necessity and proportionality of each on-chain field**

1. Is a replicated, immutable log necessary for the accountability purpose, or would a less invasive mechanism do (paragraphs 47 and 98 ask for this justification)?
2. For each field of the `source`, `batch`, `disclose` and `govern` transactions and of the block header: why is it needed, and could it be coarser? In particular the organisation id per transaction, millisecond block times, the source revision number and the gap bit.
3. Is publishing the circuit capacity acceptable as an upper bound on batch size?

**Small cohorts, timing and subtraction**

4. Is `min_cohort` (default 5; the tests use 3) adequate for the smallest organisation and team?
5. The ledger refuses a disclosure unless the new attempts form a full cohort and the new billable completions and the new adjustments are each zero or a full cohort (`test_cohort_rule_also_covers_billable_completions_and_adjustments`). Splits inside a cohort are not covered: usage per measurement source, or a single outcome or `policy_exceptions` count, can still describe fewer events than the cohort. Is that acceptable, or should disclosures be coarsened further?
6. Can two disclosures be subtracted to isolate fewer attempts than the cohort? The ledger refuses a disclosure whose difference with the previous one is below `min_cohort` and discloses only the latest cumulative state (`test_small_cohorts_stay_protected_and_reports_cannot_be_subtracted`). Does that also hold against combination with other sources, for example the organisation's own reports?
7. By default intervals are closed on activity (within 30 s of the oldest waiting record), so block times track an organisation's activity. The option `cadence_s` closes an interval every N seconds whether or not it holds anything, and an empty interval then looks like a full one (`test_fixed_cadence_closes_empty_and_full_intervals_alike`). Nothing sets that option by default. Should a deployment be required to set it, and to what period?
8. Is one extreme job inside a cohort still recognisable in the totals? A threshold does not solve that.

**Metadata correlation**

9. Where the legacy v1 market chain is also in use, its per-job transactions (job reference, class, tier, task, estimates, site, price, bidding account, time, receipt hash) can be joined by organisation and time with audit-chain batches. Sealed classes never enter v1, but historical v1 transactions are not erased. What is the residual risk?
10. Can validators or observers combine ledger timing with network-level observations of gateway traffic?

**The native-ledger generation gap**

11. Full receipts stay in the native runtime ledger and its replicas until the whole generation is destroyed, and that procedure does not exist. Is production use acceptable before it does? Who owns it?
12. Erasure of one job does not reach the native ledger. How is an erasure request answered for that tier?

**Private stores and access**

13. Interval metadata holds per-batch counts and second-precision times. Older intervals are deleted at their deadline; the latest interval row has no expiry. Is that personal data for batches of one?
14. The accumulator opening is plaintext on the operator's disk. Acceptable?
15. When content retention is enabled, a digest of the prompt and of the output is stored next to the job identifiers. It is salted, and the salt lives only inside the encrypted content item. Is such a digest needed at all once the content is gone?
16. Access to the audit API is recorded per role, endpoint shape and status. There is no record of which person accessed which job. Is that compatible with the accountability the organisation needs?
17. The registrar keeps job linkage as a keyed tag, and the key sits in the same file and is never rotated. The tag of an erased attempt's job stays until the original deadline. Acceptable?
18. Which workloads, if any, get a content rule, for which purpose and how long?

**Key custody**

19. Who holds each key (validator, role, governor, registrar attestation, gateway identity, CA, epoch keys), on what hardware, with what backup, rotation and destruction? Today most are in process memory or unencrypted files.
20. Who can combine ciphertext and keystore?

**Prover visibility**

21. The prover sees classification, placement, usage and charge of every event in order, without identifiers. Is the prover host in the same trust domain as the vault? It is today.
22. Process memory is not scrubbed. Is that acceptable on a shared host?

**Setup and cryptographic assumptions**

23. The only setup that exists is a single-party development setup. Who would take part in a ceremony, and when?
24. The proof system has classical security only and the ledger is immutable. The guidelines ask to weigh "the potential impact of technical advances such as cryptanalytically-relevant quantum computers" against the sensitivity of the data (paragraph 96). What is on the ledger that would matter if the hiding assumption or the proof system fell in ten years?
25. The on-chain commitments are computationally hiding, not perfectly hiding (section 13). Does the DPIA treat them as personal data, as pseudonymised data, or as anonymous once the openings are deleted?

**Exports and reports**

26. The demo writes a private transcript with values of one synthetic job and per-batch totals, by default to standard error. What may leave an organisation in production, and through which channel?

## 12. Remaining limitations

| Limitation | Meaning |
|---|---|
| Receipt authenticity is not metering truth | A valid hybrid signature authenticates the executor's statement, not the physical execution. `mock_token_estimate`, `provider_reported` and `independently_measured` are kept distinct; unknown usage is recorded as absent and counted as `unknown_usage_attempts`, never as zero. All usage in the tested runs is a mock estimate |
| Registrar trust | Validators see only the registrar-attested commitment. They trust the registrar's receipt verification and normalization. Completeness is relative to the admitted source journal: the proof cannot discover compute that never reached it |
| Prover visibility | The gateway owner's prover sees the circuit projection of every record |
| Metadata correlation and timing | Organisation, block time, epoch count, gap bit, source revision and circuit capacity are visible to validators and observers. **Default operation leaks activity timing**: intervals close when work arrives. A fixed cadence exists as an option and is off by default |
| Setup assumptions | Single-party development setup, visibly labelled. Not a ceremony |
| Actual storage deletion scope | Deletion claims cover the managed local vault and the registrar's linkage rows. No claim about SSD overwrite, snapshots, unmanaged backups, process memory, or copies held by recipients and auditors. The native runtime ledger has no deletion at all |
| Classical proof security | Groth16 on BLS12-381 or BN254 is not post-quantum. Transactions and validator votes are classical Ed25519 |
| Same-host consensus, and it can halt | Four validator processes on one host, a single sequencer, a static roster, no view change. A partially prepared block can halt this simplified quorum log; that predates the audit profile, which adds a dependency on a local verifier process per validator |
| Commitment hiding | Poseidon2-based hash with a fresh uniform blinding: binding, and only computationally hiding under a pseudorandomness assumption. Not a perfectly hiding commitment |
| No individual identity | Authentication is by organisation-scoped workload grant. `requester` is always empty. Organisation-level metadata can still identify people in small teams or unusual workloads |
| Cleanup and rotation must be operated | `Pipeline.run()` exists, but `ca/deploy.py` `install()` and the demo do not start it, so a deployment must. Teardown and rotation of the runtime generation are not implemented: the native runtime ledger and its replicas have no row deletion |
| A tariff change can strand work | Work that is not attested inside the grace window after a tariff change can only be erased or expire. Either way it becomes a declared gap |
| Small cells inside a cohort | The cohort rule covers attempts, billable completions and adjustments. Splits per measurement source and single outcome counts are not covered |
| Key registry budget | At most 8 verification keys for the lifetime of the chain, with no removal ([KEY_GOVERNANCE.md](KEY_GOVERNANCE.md)) |
| Metadata of the latest interval | The registrar keeps record count, gap count and second-precision times of the latest interval until a newer one exists |
| Confidential financial settlement | Deliberately unavailable. The profile proves charge totals and moves no credits |

## 13. How the guidance relates to this design

This section connects two EDPB documents to the design. **It is not a certification shortcut.** The blockchain guidelines themselves say of privacy-enhancing technologies that "they should be carefully tested, validated and will also need to be accompanied by other appropriate technical and organisational measures" (paragraph 56), and the design guidelines say that "Article 25 does not require the implementation of any specific technical and organizational measures" and that effectiveness depends "on the context of the processing in question" (Guidelines 4/2019, paragraph 14). Using commitments and zero-knowledge proofs does not replace the contextual assessment.

### What the blockchain guidelines say about hashes and commitments

In section 4.2 the guidelines describe measures to avoid storing personal data in directly identifying form on a chain. Two paragraphs matter here.

Paragraph 52, on a salted or keyed hash: the unhashed data and the secret key or salt are kept off-chain; "the hash will also be considered personal data"; and after deletion of the secret key or salt "the hash should not be linkable to the original data, provided that the algorithm has not been broken, the keys have not been compromised or leaked, and the salt was not leaked or poorly chosen."

Paragraph 53, in full:

> "Cryptographic commitments: the third measure to avoid storing personal data in a directly identifying form on the chain consists in storing a cryptographic commitment on the blockchain instead. If the commitment has been computed using a perfectly hiding state-of-the art scheme, then once the original data and its witness are deleted, the commitment persisting in the blockchain is useless. It will be neither possible to recover nor to recognise the original personal data."

Elsewhere the guidelines state that "it is not advisable to store personal data on the blockchain" (paragraph 48), that the lifetime of a blockchain is not by itself an appropriate retention period (paragraph 78), and that it is "not advisable" to register personal data on a blockchain as clear text, encrypted or hashed data, which "should be stored off-chain" (paragraph 104).

### Where this design stands, honestly

1. **Our record commitment is not perfectly hiding.** It is `TH(TAG_RECORD; domain, packed fields, evidence digest limbs, content commitment, blinding)` over Poseidon2 with a fresh uniform blinding (`ca/fieldhash.py`). It is binding under collision resistance and hiding only computationally, under the assumption that Poseidon2 with a secret uniform input behaves like a pseudorandom function. In the vocabulary of the guidelines it is closer to the salted or keyed hash of paragraph 52 than to the perfectly hiding scheme of paragraph 53. **It must not be relabelled as perfectly hiding**, and the conclusion of paragraph 53 ("useless" once data and witness are deleted) must not be claimed for it.
2. **The mitigation is structural: individual record commitments are never placed on the ledger.** What goes on-chain per epoch is a blinded root over a whole batch (first sequence number, gap count, record count, the record commitments, and an interval blinding), a blinded commitment to the running totals, and a blinded commitment to the batch totals. Each record commitment inside the root carries its own blinding.
3. **Those on-chain values are hash-style commitments too.** The source root, the accumulator and the batch commitment use the same construction and are therefore also computationally hiding. They commit to batches and aggregates, not to one person's data, and their openings are private.
4. **The openings are deleted on schedule, with one exception.** Record blindings, the interval blinding and the batch opening expire with the records, at most 30 × 24 h after first persistence. The opening of the running-totals accumulator is kept by the registrar, because it is needed for the next proof and for disclosure; it contains aggregate totals only.
5. **What remains after deletion.** To relate an on-chain root to a record, someone would need the deleted blindings or a break of the hiding assumption. That is a computational guarantee about a comparatively young hash design, on a ledger that is kept indefinitely. It is not an information-theoretic one.
6. **Whether the remaining on-chain values are personal data** in a given deployment is the identifiability question of Recital 26 GDPR ("all the means reasonably likely to be used"), to be answered in the DPIA. This document does not answer it. A cautious DPIA would start from paragraph 52's position for hashes and then weigh that the committed object is a batch, that every element is separately blinded, and that the openings are destroyed.
7. **Metadata is outside both paragraphs.** Organisation ids, times, gap bits and revisions are on-chain in clear. The guidelines remind that on-chain metadata "may constitute personal data when they enable direct or indirect identification" (footnote 12) and that the retention period "also applies to these identifiers" (paragraph 80).

The [ADR](ADR.md) (section 4, "Private evidence and commitments") and the [SPEC](SPEC.md) (section 3, "Committed record") state the same property: binding, computationally hiding, not perfectly hiding. Replacing the construction by a perfectly hiding scheme would change every commitment and need a new circuit, setup and key ([KEY_GOVERNANCE.md](KEY_GOVERNANCE.md)).

### What the design guidelines add

Guidelines 4/2019 put effectiveness at the centre: "Effectiveness is at the heart of the concept of data protection by design" (paragraph 13), and ask the controller to "make sure that it is not possible to re-identify anonymized data or recover deleted data, and should test whether this is possible" (paragraph 82). For this design that points at the items that are implemented and tested (expiry on read, epoch-key destruction, restore that cannot revive) and equally at the ones that are not (the native runtime ledger, unmanaged backups, automation of cleanup).

## 14. Claims, split by evidence

Nothing in this table has been externally verified.

### Implemented and tested

Tests were read, not run, for this document. File names: `tooling/tests/test_confidential_audit.py`, `test_confidential_audit_lifecycle.py`, `test_confidential_audit_vault.py`.

| Claim | Test |
|---|---|
| Gateway job → native receipt → encrypted record → registration → proof → ledger verification → auditor lookup → independent replay | `test_gateway_receipts_become_a_verified_proof_and_replay_independently` |
| No private material in exports, state, validator stores or standard streams; the `source`, `batch` and `disclose` transactions of the run have exactly the listed fields. The closed set of four shapes itself is enforced in `ca/ledger.py` (`apply`, `fields`) | `test_no_private_material_in_ledger_exports_state_validator_stores_or_logs` |
| Unauthorized, altered or malformed submissions are rejected; a proof cannot bring its own key | `test_ledger_rejects_unauthorized_altered_and_malformed_submissions` |
| A subset or a reordering cannot pass as the registered interval | `test_selected_subset_cannot_masquerade_as_the_complete_registered_interval` |
| Role and tenant boundaries of the auditor API; content needs its own role and a purpose; request and result are returned and match their salted digests | `test_authorized_job_lookup_and_denial_across_tenant_and_role_boundaries` |
| Cohort rule on attempts, billable completions and adjustments; no subtraction between disclosures | `test_small_cohorts_stay_protected_and_reports_cannot_be_subtracted`, `test_cohort_rule_also_covers_billable_completions_and_adjustments` |
| Sealed classes are refused by the legacy market path; legacy genesis unchanged | `test_legacy_market_rejects_sealed_classes_and_keeps_legacy_genesis_unchanged` |
| Tariff change and key disabling by three organisations; archival verification after disabling returns the key's current status; governance inputs are bounded and an independent replay matches the validators after proposals lapse | `test_wrong_policy_is_refused_and_a_tariff_change_keeps_attested_intervals_provable`, `test_disabled_key_stops_new_admissions_but_not_archival_checks_and_state_stays_bounded`, `test_governance_inputs_are_bounded_and_replay_matches_validators_after_a_proposal_lapses` |
| Content retention off by default, bounded when enabled, zero persists nothing | `test_content_retention_is_off_by_default_bounded_when_enabled_and_zero_persists_nothing`, `test_zero_retention_writes_nothing_at_all` |
| 30 × 24 h maximum from first persistence; nothing restarts the clock | `test_deadline_is_thirty_days_from_first_persistence_and_never_more`, `test_idempotent_retry_and_restart_never_move_the_deadline`, `test_restore_of_a_valid_item_keeps_the_original_clock` |
| Expiry enforced on read without cleanup; abandoned work expires from its intent | `test_expiry_is_enforced_on_read_without_any_sweep_and_after_restart`, `test_expiry_is_enforced_on_read_and_abandoned_work_expires_from_its_first_persistence` |
| A proof backlog is not a retention exception | `test_proof_backlog_is_no_retention_exception_and_yields_a_visible_incomplete_interval` |
| Earlier erasure revokes at once, cancels pending witness use, and is sticky against a registration or result that arrives afterwards | `test_earlier_erasure_revokes_access_at_once_and_cancels_pending_witness_use`, `test_erasure_is_sticky_against_a_registration_or_a_result_that_arrives_afterwards`, `test_earlier_erasure_revokes_a_whole_group_immediately` |
| Partial purge failure is visible and retried; a receipt never reads complete while something is pending | `test_partial_purge_failure_stays_visible_and_is_retried`, `test_partial_purge_failure_is_visible_retried_and_restore_cannot_revive_expired_records`, `test_receipt_claims_only_the_managed_scope` |
| Old backups cannot revive expired or erased content | `test_backup_cannot_revive_content_after_the_epoch_key_was_destroyed`, `test_backup_cannot_revive_an_item_erased_before_its_deadline` |
| Accepted proofs verify after the private details are gone; new proofs are then impossible | `test_accepted_proofs_verify_after_expiry_while_details_and_new_proofs_are_unavailable` |
| The gateway refuses work when durable audit intake cannot be guaranteed, including after the generation limit | `test_gateway_refuses_work_when_durable_audit_intake_cannot_be_guaranteed` |
| Adjustments need authorization, are appended, and inherit the retention clock of the attempt | `test_adjustments_need_authorization_and_are_appended_not_rewritten` |
| A scheduler loop finalizes work asynchronously; abandoned in-flight markers are reaped; the audit API logs role, action and status without identifiers; the listing is gated by the deadline; expired interval rows are deleted | `test_scheduler_loop_finalizes_work_reaps_markers_and_logs_api_access_without_identifiers` |
| A storage error never turns a record into a gap; the scheduler loop survives a failing pass; an adjustment cannot be written off; a usage counter out of range becomes unknown usage without stalling the stream | `test_storage_errors_never_become_gaps_and_the_scheduler_survives_a_failing_pass`, `test_adjustment_cannot_be_written_off_and_bad_usage_counters_do_not_stall_the_stream` |
| With a fixed cadence, empty and full intervals are closed alike | `test_fixed_cadence_closes_empty_and_full_intervals_alike` |
| The audit API description names every served endpoint | `test_audit_api_document_is_valid_and_names_every_served_endpoint` |
| Python, native Go and circuit agree on every commitment; Python and Go agree on the canonical record encoding; circuit soundness suite | `test_python_go_and_circuit_commitments_agree`, `test_python_and_go_agree_on_the_canonical_record_serialization`, `test_go_circuit_soundness_suite_passes` |

### Implemented, not covered by a test I found

- `register_circuit` and `retire_circuit` carried through to a decision, including the registration of a labelled key next to an existing one.
- The generation marker and its behaviour when the audit directory is recreated.
- Starting and supervising the cleanup loop in a deployment: `ca/deploy.py` `install()` and the demo do not start `Pipeline.run()`.

### Simulated

- Inference: mock execution on loopback gateways.
- Usage metering: `mock_token_estimate` only.
- Four organisations and four validators: processes on one host under one user.
- Retention time: an injected clock, so that 30 days pass in seconds. The ledger keeps real time.
- Institutional separation, custody, identities of auditors.

### Externally verified

**Nothing.** No external audit, penetration test, cryptographic review, legal assessment or supervisory-authority consultation has taken place. An internal review by a separate reviewer is recorded in [REVIEW.md](REVIEW.md); it is not external verification, and its findings were not re-checked for this document beyond the code read here.

### Unqualified

- Any deployment across hosts or organisations.
- A trusted-setup ceremony.
- Rotation and teardown of the native runtime generation.
- Operation and supervision of the cleanup loop.
- A regional object-store adapter and its deletion bound.
- Key custody, rotation, revocation.
- Real identities, real workloads, personal data of any kind.
- Legal basis, roles, DPIA, records of processing, notices.
- Confidential financial settlement.
- Long-term security of the hiding and proof assumptions.

## 15. References and what was confirmed

All accessed on 2026-12-09.

**Regulation (EU) 2016/679 (GDPR).**
Official address: <https://eur-lex.europa.eu/eli/reg/2016/679>.
What happened: EUR-Lex answered automated requests to that address, to `/eli/reg/2016/679/oj/eng` and to the CELEX HTML and PDF addresses with HTTP 202 and an empty body. The text could **not** be read from EUR-Lex itself. It was read instead from the Publications Office repository, <http://publications.europa.eu/resource/celex/32016R0679> (English XHTML), which served the Official Journal version headed "4.5.2016 EN Official Journal of the European Union L 119/1". That is the original text as published; later corrigenda were not checked. Provisions quoted or relied on above were read there: Recital 26; Articles 4(1), 4(5), 4(7) to 4(9), 5(1)(b), 5(1)(e), 5(2), 6(1)(c), 6(1)(e), the last subparagraph of 6(1), 6(3), 9(1), 15(1), 16, 17(1), 17(3), 18(1), 21(1), 25(1), 26(1), 28(1), 33(1), 35(1), 44. Articles 13, 14, 22, 23, 30 and 89 are referred to by number only.

**EDPB, Guidelines 02/2025 on processing of personal data through blockchain technologies.**
Landing page: <https://www.edpb.europa.eu/documents/guideline/guidelines-022025-on-processing-of-personal-data-through-blockchain_en>, which shows "07 July 2026" and labels the document "Final version".
Document read: <https://www.edpb.europa.eu/system/files/2026-07/edpb_guidelines_202502_blockchain_v2_en.pdf> (SHA-256 of the file as fetched: `e90cc80ef9ba6c26341c85774134f8cc3a7adafc8db4b42697e3529e80786b4c`).
Confirmed from the document itself: the title page reads "Version 2.0" and "Adopted on 07 July 2026"; the version history lists version 1.1 of 08 April 2025 (adoption before public consultation) and version 2.0 of 07 July 2026 (adoption after public consultation). **Paragraph 53 does address commitments computed with a "perfectly hiding" scheme**; it sits in section 4.2 and is quoted in full in section 13. Paragraphs cited above: 36, 40, 42, 47, 48, 52, 53, 56, 71, 74, 78, 80, 96, 98, 103, 104, 106, 114, 116, and footnote 12. Also read, not cited: 34, 63, 93. The text was extracted from the PDF with a text tool; the layout of footnotes and page breaks was checked by eye for the quoted passages only.
Not done: the track-changes file and the consultation report linked on the landing page were not read.

**EDPB, Guidelines 4/2019 on Article 25 Data Protection by Design and by Default.**
Landing page: <https://www.edpb.europa.eu/our-work-tools/our-documents/guidelines/guidelines-42019-article-25-data-protection-design-and_en>.
Document read: <https://www.edpb.europa.eu/system/files/documents/files/file1/edpb_guidelines_201904_dataprotection_by_design_and_by_default_v2.0_en.pdf> (SHA-256 as fetched: `179c669a3aac9a2c6cd9b5765d262a2150347eec88e1b73e4e6cf3eb6dfb46ac`).
Confirmed from the document itself: "Version 2.0", "Adopted on 20 October 2020"; version history: version 1.0 of 13 November 2019 for public consultation, version 2.0 of 20 October 2020 after public consultation. Paragraphs read and cited: 13, 14, 82.

**Not consulted.** National law, case law, guidance of the Dutch supervisory authority, the EDPB guidelines on controller and processor, on pseudonymisation and on DPIAs. Where this document mentions national archival or open-government law it does so as a pointer only.
