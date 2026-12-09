# Key governance: setup, verification keys and proof acceptance

How the Groth16 keys of `UsageBatchV1` come to exist, what is trusted about them today, how the ledger decides which key a proof is checked against, and what a key or library problem would mean in operation.

Related: [circuit specification](SPEC.md) · [measurements and prover choice](BENCHMARK.md) · [ADR](ADR.md) · [data inventory](DATA_INVENTORY.md) · [retention matrix](RETENTION.md) · [deployment and DPIA inputs](DEPLOYMENT_DPIA_INPUTS.md)

**Status.** Hackathon prototype. The only setup that has ever been run is a single-party development setup. No ceremony has been executed. Nothing here has been externally reviewed; an internal review by a separate reviewer is recorded in [REVIEW.md](REVIEW.md), which was added after the commit named below.

**Verified against.** Commit `6cf8977` of branch `hackathon/confidential-audit-zk`, read on 2026-12-09. The pinned gnark module was read from the local Go module cache (`github.com/consensys/gnark@v0.16.5`). No test or setup was run for this document.

**Paths.** `ca/` is `tooling/inferentienet/confidential_audit/`; `zk/` is `submissions/fairshare/zk-audit/`.

**Sources.** Statements about this repository are checked against the named files. Statements about gnark are checked against the pinned module source or its GitHub security advisories. Background statements about Groth16 and its multi-party setup rest on the two papers in section 11, of which only the abstract pages were read; they are marked as background.

Licence of this document: CC BY 4.0.

## 1. Why Groth16 needs a setup, and what the "toxic waste" endangers

Groth16 is a preprocessing SNARK: before any proof can be made, a proving key and a verification key are computed for one specific constraint system (background: Groth 2016). The keys are derived from random values that must not survive the computation. gnark calls these values toxic waste in its own source (`backend/groth16/bls12-381/setup.go`, `sampleToxicWaste`) and warns at `groth16.Setup`:

> "groth16.Setup uses some randomness to precompute the Proving and Verifying keys. If the process or machine leaks this randomness, an attacker could break the ZKP protocol."

What is endangered is **soundness**. Whoever knows the setup randomness can produce a proof that the verification key accepts for a statement that is false, for example running totals that do not follow from any registered records. Validators cannot tell such a proof from an honest one.

What is not endangered by a leaked trapdoor is **zero-knowledge** of honest proofs. Groth's paper states that the scheme is zero-knowledge; the usual reading is that an honest proof reveals nothing about the witness even to someone who knows the trapdoor. That reading is background and was not re-derived here. A separate concern is a malformed proving key, which is why key material must come from a verified transcript and not from an unverified file (section 3).

Two consequences for this project:

- The setup is **circuit-specific**. Every circuit shape (curve, batch capacity, tariff capacity) and every change to the constraints needs its own setup and its own key pair.
- A proof is only as trustworthy as the setup of the key it was verified against. A later signature on an old proof does not change that (section 8).

## 2. What exists now

| Item | State | Where |
|---|---|---|
| Setup | Single-party, local, development only. `zkaudit setup` compiles the circuit and calls `groth16.Setup` in one process. With `--label <name>` the same command writes the result under the identifier `<shape>+<name>` | `zk/cmd/zkaudit/main.go`, `setup()` |
| Label in the manifest | `"DEVELOPMENT-ONLY single-party local setup. The setup randomness was generated in this process and not retained by the tool. This is not a ceremony and gives no soundness against the party that ran it."` | `main.go`, constant `devSetup` |
| Label in the governed registry | `setup: dev-local-single-party` | `ca/deploy.py`, `DEV_SETUP`, `circuit_spec()` |
| Label for readers | The public summary carries `circuit.setup`; the Dutch audit page adds that the trusted setup is a local single-party development setup and not a ceremony; the demo report carries `trusted_setup: development_only_not_a_ceremony` | `ca/service.py`, `submissions/fairshare/dashboard/audit_view.py`, `ca/demo.py` |
| Artifacts | `cs.bin`, `pk.bin`, `vk.bin`, `manifest.json` in a private directory per circuit id, files owner-only. The manifest records the SHA-256 of the constraint system, proving key and verification key, sizes, constraint count and the Go, gnark and gnark-crypto versions | `main.go`, `setup()` |
| When the setup runs | When a manifest is missing, at deployment time, never on a request path. The demo and the tests generate a fresh development key per run unless an artifact directory is reused | `ca/deploy.py`, `artifacts()` |

What "not retained by the tool" means: the tool does not write the randomness anywhere. Nobody outside the process can verify that. **With a development key, the party that ran the setup must be assumed able to forge proofs.**

The registry label is a declared string. Validators do not and cannot check setup provenance. The same holds for the `+<name>` part of a circuit identifier: `zkaudit setup --label ceremony-2027` still runs the single-party development setup and still writes the development text into the manifest. A label names a setup; it proves nothing about how the setup was made. `ca/deploy.py` `artifacts()` never passes a label.

### What is in the repository

At commit `6cf8977` the directory `submissions/fairshare/zk-audit` has 28 tracked files: the four documents `ADR.md`, `BENCHMARK.md`, `README.md`, `SPEC.md`; the API description `openapi.yaml`; seven measurement files under `bench/measured/`; the Go sources under `circuit/`, `cmd/zkaudit/` and `record/`; `go.mod` and `go.sum`; `params/poseidon2-bls12-381.json` and `params/poseidon2-bn254.json`; `vectors/usage-batch-v1-bls12-381.json`, `vectors/usage-batch-v1-bn254.json` and `vectors/record-v1.json`.

- No `cs.bin`, `pk.bin`, `vk.bin` or `manifest.json` is tracked: **no proving key and no setup output is committed.**
- No setup randomness is committed. None is ever written to disk by the tool.
- The measurement files hold sizes, timings and the digests `cs_sha256` and `vk_sha256` of development setups. No key bytes.
- `record/` is a second, Go implementation of the canonical private record encoding, and `vectors/record-v1.json` holds encoded **synthetic** records with fixed synthetic identifiers, valid and invalid, shared with the Python implementation (`test_python_and_go_agree_on_the_canonical_record_serialization`). No key material.
- The two `usage-batch-v1` vector files do contain a complete witness, including blindings. It is a **synthetic, deterministic test witness** used to check that Python, native Go and the circuit agree (`test_python_go_and_circuit_commitments_agree` in `tooling/tests/test_confidential_audit.py`). It is not operational data. No operational witness is committed.

## 3. Production ceremony: a plan that has not been executed

Nothing in this section has been run. It describes what the pinned library offers and what a ceremony for this circuit would need.

### 3.1 What the pinned library provides

gnark v0.16.5 ships a multi-party setup package per curve: `backend/groth16/bn254/mpcsetup` and `backend/groth16/bls12-381/mpcsetup`. Both expose the same functions. The source cites Bowe, Gabizon and Miers (ePrint 2017/1050) for phase 1.

| Phase | Depends on | Library calls (same in both packages) | Secret contributed |
|---|---|---|---|
| **Phase 1**, "Powers of Tau" | Curve and FFT domain size `N` only. Not on the circuit | `NewPhase1(N)`; each participant: `Contribute()`; between consecutive contributions: `Phase1.Verify(next)`; at the end: `VerifyPhase1(N, beaconChallenge, contributions...)` returns the common parameters `SrsCommons` | τ, α, β |
| **Phase 2** | The exact constraint system | Coordinator: `Phase2.Initialize(r1cs, commons)`, which uses no randomness and can be re-run by any verifier; each participant: `Contribute()`; `Phase2.Verify(next)`; at the end: `VerifyPhase2(r1cs, commons, beaconChallenge, contributions...)` returns the proving key and the verification key | δ (and one value per Groth16 commitment; this circuit has none) |

Each contribution object carries the hash of the previous contribution (`Challenge`) and proofs of a correct update, and can be written and read with `WriteTo` and `ReadFrom`. The final step of each phase takes a random beacon value "evaluated at a time later than the latest contribution" and is reproducible by any verifier (`phase1.go`, `phase2.go`, `setup.go`).

What the library does **not** provide: a coordinator service, participant authentication, transport, a public transcript log, or attestation of the machines that contribute. Those would have to be built or taken from an existing ceremony tool. None exists in this repository.

### 3.2 Participants

The security argument of this protocol family is that the result is sound if **at least one** contribution was made with honestly generated randomness that was then destroyed (background: Bowe, Gabizon, Miers 2017; not re-derived here). So the participants must be independent enough that not all of them would collude or be compromised together.

For this consortium the natural set is:

- each of the four participating organisations (`ministerie`, `uitvoering`, `provincie`, `gemeenten`), each on hardware and under staff it controls;
- at least one party outside the consortium, so that the four members together cannot forge proofs about one another's totals without an outsider's collusion.

Per participant, to be agreed and recorded before the ceremony: who runs the contribution, on which machine, how the randomness is generated, how the machine state is destroyed afterwards, and who witnesses it.

### 3.3 Artifacts and their provenance

To be published, with digests, by the coordinator:

1. The exact circuit source revision, the `go.mod` and `go.sum` of the prover module, and the toolchain version.
2. The constraint system for each circuit id and its SHA-256. This is the value the registry calls `cs_sha256`.
3. Every phase 1 and phase 2 contribution file, in order, each with its SHA-256 and the identity of its contributor.
4. The beacon values and how they were obtained.
5. The resulting proving key and verification key with their SHA-256 (`pk_sha256`, `vk_sha256`).
6. The circuit identifier under which the key is to be registered. For a new setup of an existing shape that is the shape followed by a setup label, for example `usage-batch-v1.bls12-381.groth16.n64.t64_ceremony-2027`.

### 3.4 Verification steps

Any party, including one that did not contribute, should be able to do all of the following from published material alone:

1. **Rebuild the constraint system** from the pinned source and toolchain and compare its SHA-256 with the published `cs_sha256`. Open point: that two independent builds produce byte-identical constraint systems has not been tested in this repository. It has to be confirmed before a ceremony, because phase 2 is bound to the exact constraint system.
2. **Check the chain of contributions**: each contribution's `Challenge` equals the hash of the previous one, and each update proof verifies (`Phase1.Verify`, `Phase2.Verify`).
3. **Re-derive the keys deterministically** from the transcript: `VerifyPhase1` then `VerifyPhase2` with the published beacon values return the proving key and verification key. Compare their SHA-256 with the published digests.
4. **Compare with the registry**: the `vk` bytes proposed for the ledger equal the re-derived verification key, `cs_sha256` equals the published digest, and the `setup` field and the identifier's label name the ceremony. The ledger itself checks that `vk_sha256` is the SHA-256 of the proposed key bytes; it cannot check `cs_sha256` or the provenance.
5. **Each contributor confirms its own contribution hash** is in the published transcript.

Only after these checks should three organisations approve the registry entry (section 4).

On the prover side, the worker currently loads the proving key with `UnsafeReadFrom`, which skips curve and subgroup checks, after matching the file's SHA-256 to the local manifest (`main.go`, `load()`). That is acceptable for an operator's own development artifact. For a ceremony key, the expected digest must come from the verified transcript, not from a manifest that sits next to the file.

### 3.5 What must be re-run when something changes

| Change | Phase 1 | Phase 2 |
|---|---|---|
| Any change to the constraints, the record layout, the hash parameters or the capacities `rows` and `tariff_rows` | Reusable if the curve is the same and the domain size is still covered. Whether a larger phase 1 can be reused for a smaller domain with this library version was not checked | **Must be re-run** |
| Curve change | **Must be re-run** | **Must be re-run** |
| Library upgrade that changes the compiled constraint system or its serialization | Not affected by itself | **Must be re-run** if `cs_sha256` changes |

### 3.6 If PLONK with KZG were chosen later

gnark's own comment names the alternative: "using a ZKP backend like PLONK where the per-circuit Setup is deterministic". The per-circuit step is deterministic, but it takes a structured reference string as input: `plonk.Setup(ccs, srs, srsLagrange)`, with the comment that the SRS is "generated through MPC" (`backend/plonk/plonk.go`). **A universal SRS is still a setup with a trust assumption**: someone generated it, and its soundness again rests on at least one honest contributor to that generation (background, no source fetched for this sentence). What changes is that the SRS is not tied to one circuit, so a circuit change needs no new ceremony as long as the SRS is large enough. Proof size, verification cost and the gadgets used would all change; see [BENCHMARK.md](BENCHMARK.md) for the prover choice.

## 4. The governed verification-key registry

Implemented in `ca/ledger.py`. The registry is part of replicated ledger state (`state["circuits"]`), starts from the genesis document and changes only through `govern` transactions.

### 4.1 What a registry entry binds

| Field | Meaning | Checked by validators |
|---|---|---|
| Circuit id (the key of the entry) | `usage-batch-v1.<curve>.groth16.n<rows>.t<tariff_rows>`, optionally followed by `_<setup label>` with a label of 1 to 32 lowercase letters, digits or hyphens | The part before the `_` must equal the shape computed from `curve`, `rows`, `tariff_rows`, and the label must have that form (`circuit_name`, `circuit_id_mismatch`) |
| `curve` | `bls12-381` or `bn254` | Allowlist |
| `scheme` | `groth16` | Only this value is accepted |
| `rows`, `tariff_rows` | Batch capacity and tariff table capacity | Ranges 1 to 4096 and 1 to 256 |
| `vk` | The verification key bytes, base64 | Non-empty, at most 4096 characters (`MAX_VK_TEXT`). Parsed with curve and subgroup checks only when a proof is verified |
| `vk_sha256` | Digest of the key bytes | **Checked.** Must be 64 lowercase hex characters and equal the SHA-256 of the base64-decoded `vk` of the same entry (`check_circuit`, `invalid_circuit`) |
| `cs_sha256` | Digest of the constraint system the key was set up for | **Format only**: 64 lowercase hex characters. It is setup provenance. Validators do not hold the constraint system and cannot recompute it |
| `setup` | Provenance label, at most 64 characters | Declared text |
| `active_from_ms` | Activation time | A proof is refused before it (`circuit_not_active`) |
| `status`, `status_changed_ms` | `active`, `disabled` or `retired`, and when that changed | Set by governance only |

So the key digest is bound to the key by the ledger, and the constraint-system digest is a declared value. Anyone who relies on `cs_sha256` has to obtain it independently by rebuilding the constraint system (section 3.4). What decides acceptance of a proof is the `vk` itself, which is in replicated state in full. Evidence: `test_governance_inputs_are_bounded_and_replay_matches_validators_after_a_proposal_lapses` (a wrong key digest and a malformed constraint-system digest are refused).

### 4.2 A submission can never supply its own key

A `batch` transaction has exactly the fields `stream`, `epoch`, `circuit`, `proof`, `new_acc`, `batch_commitment`, `gap`. It **names** a governed circuit. The validator then takes everything else from authenticated state (`accept_batch`):

- the verification key from the registry entry of that id, which must be `active` and past its activation time (`ungoverned_circuit`, `circuit_not_active`);
- the curve of the stream, which must equal the curve of the circuit (`circuit_curve_mismatch`);
- the seven public inputs: the stream's domain, the policy root that the registrar attested for this interval and that must be a governed root for this circuit's tariff capacity (`policy_circuit_mismatch`), the attested source root, the stream's previous accumulator, and the submitted `new_acc`, `batch_commitment` and `gap`.

Evidence in `test_ledger_rejects_unauthorized_altered_and_malformed_submissions`: an unknown circuit id is refused (`ungoverned_circuit`); a transaction that carries a `vk` field is refused (`invalid_fields`); a valid proof made under **another setup of the same circuit** is refused (`invalid_proof`); a malformed proof is refused before any pairing check (`malformed_proof`). The verifier binary additionally requires the exact serialized proof length for the curve and a commitment count of zero before it decodes anything (`zk/cmd/zkaudit/main.go`, `proofLayout`).

### 4.3 Three-organisation approval

`govern` carries `proposal`, `action`, `subject`, `value`. The sender must hold the `governor` role. Rules (`govern()`):

| Rule | Code |
|---|---|
| Actions | `register_circuit`, `disable_circuit`, `retire_circuit`, `set_policy` |
| Quorum | `APPROVALS = 3` distinct organisations. With four organisations this is three of four |
| One vote per organisation | A second vote from the same organisation is refused (`duplicate_approval`) |
| Votes must agree on the content | The proposal is bound to a digest of subject and value; a differing vote is refused (`proposal_mismatch`) |
| Bounded state | At most 16 open proposals in total and 4 opened by one organisation (`too_many_open_proposals`); a proposal expires `proposal_ttl_ms` after its first vote, a genesis parameter with a default of 7 days; a decided proposal is removed, so deciding the same thing again needs three new approvals; at most 8 circuits, the genesis ones included (`too_many_circuits`); a policy document must have exactly the keys `version`, `relations`, `rows`, `source` with a bounded `source` (`invalid_policy`, `invalid_fields`); no transaction may grow the canonical state beyond a soft limit of 56,000 bytes, below the log's 65,536-byte limit (`ledger_state_limit`) |

What each action does once the third approval arrives:

- **`register_circuit`** adds a new entry as `active`. The id must not exist yet and must be the entry's shape, optionally with a setup label.
- **`disable_circuit`** sets an `active` entry to `disabled`.
- **`retire_circuit`** sets an entry to `retired`, from any status.
- **`set_policy`** replaces the governed policy and tariff document and recomputes its commitments for the circuits that are still `active`. The roots of the replaced tariff stay acceptable for intervals that were normalized under it: an interval that was already attested stays provable against the root it was attested with, and new attestations under the old tariff are accepted only inside a grace window (`policy_grace_ms`, default one hour).

Evidence: `test_disabled_key_stops_new_admissions_but_not_archival_checks_and_state_stays_bounded` (two approvals decide nothing, the third disables; open proposals are capped; an oversized key is refused), `test_wrong_policy_is_refused_and_a_tariff_change_keeps_attested_intervals_provable` (three approvals for `set_policy`, duplicate and mismatching votes, a non-governor) and `test_governance_inputs_are_bounded_and_replay_matches_validators_after_a_proposal_lapses` (key digest check, labelled identifiers accepted by `circuit_name`, bounded policy documents, the per-organisation cap, and an independent replay that reaches the validators' state after proposals lapsed). In the tests I read, `register_circuit` and `retire_circuit` are not carried through to a decision: the labelled identifier is checked as a name, not registered through three approvals.

### 4.4 Limits of this governance that follow from the code

- **One key per identifier, and at most 8 identifiers for the life of the chain.** `register_circuit` refuses an identifier that exists, and no action removes an entry: disabled and retired keys keep their slot. A new setup for the same circuit shape, for example a ceremony key replacing a development key, can be registered next to the old one under `<shape>_<label>`. That path has a hard budget: 8 keys in total, the genesis ones included, across all shapes, curves and re-setups. When the budget is used up, only a new genesis helps.
- **No re-enable.** No action returns a `disabled` or `retired` entry to `active`.
- **No single-party emergency stop.** Disabling takes three approvals like everything else.
- **Governor, role and validator keys are fixed at genesis.** No transaction adds, rotates or revokes an actor or a validator. They are classical Ed25519 keys and, in this prototype, are generated in process memory by `ca/deploy.py` with no custody arrangement. A compromised governor key can only be answered with a new genesis.
- **The version in the id is a constant, not a derived value.** `usage-batch-v1` comes from `circuit.Version` and `fieldhash.PROFILE`. If the constraints change and the constant is not bumped, the id stays the same. Only `cs_sha256`, a declared value, would show the difference.
- **The public summary shows one circuit.** `public_summary` reports id, status, setup label and key digest for one key only: the last active identifier in sorted order, or the last identifier when none is active (`ca/service.py`). A labelled identifier sorts after the unlabelled one of the same shape, so a newly registered key is the one shown. The full registry is in ledger state.
- **A pipeline is bound to one manifest.** `ca/deploy.py` `install()` takes one manifest; `artifacts(..., label=...)` produces a labelled one. Moving an organisation to a newly registered key means restarting its registrar and pipeline with that manifest. The stream continues from its hidden state (`test_a_new_setup_is_registered_by_three_organisations_and_replaces_the_retired_key`).

## 5. Emergency disabling and historical evidence

After `disable_circuit` or `retire_circuit` is decided:

- **New admissions stop.** `accept_batch` requires `status == "active"`; a batch under that key is refused with `circuit_not_active`, and the pipeline reports that code as its last error.
- **The key and every accepted statement stay in place.** The registry entry keeps its `vk`. Block history keeps every `batch` transaction. `ledger.envelopes()` rebuilds, for each finalized epoch, the full public statement, the proof and the key identifier, and `ledger.verify_envelope()` checks it against the registry without consulting the status. Archival verification therefore keeps working.
- **How the evidence is labelled.** The registry entry carries `status` and `status_changed_ms`. `ledger.verify_envelope()` returns the key's **current** status (`active`, `disabled` or `retired`) together with a successful check, so an archival verifier gets the label with the verification. A rebuilt envelope itself carries the key identifier and key digest, not a status. `circuit.status` in the public summary shows the same label, subject to the one-circuit limit above. Every epoch admitted under a key before its `status_changed_ms` is evidence under a key that was later withdrawn. Nothing rewrites or removes it.

Evidence: `test_disabled_key_stops_new_admissions_but_not_archival_checks_and_state_stays_bounded` asserts `circuit_not_active` for a new batch, the `disabled` status with a change time, `verify_envelope` returning `active` before the decision and `disabled` after it for the same earlier epoch, and a still-passing replay of the whole export.

Operational consequence that follows from the pipeline code: if the only registered circuit is disabled, no interval can be finalized. Unproven events accumulate until the gateway refuses new work (`proof_backlog_exceeded`), and private evidence that expires in the meantime turns into declared gaps (see [RETENTION.md](RETENTION.md)). A replacement key therefore has to be registered, with three approvals and under a different identifier (the same shape with a setup label, or another shape), before or together with the disabling, and each registrar and pipeline has to be restarted with the new manifest (`ca/deploy.py`, `install()` takes one manifest).

## 6. Versioning rules

A new setup of **unchanged** constraints, for example a ceremony replacing a development setup, gets the same shape with a new setup label (section 4.1). A change to anything in the table below needs a new setup, a new key **and** an identifier that differs in more than the label: another capacity, another curve, or a new profile version. The label must not carry a change of constraints, because validators cannot check `cs_sha256`.

| Changed | Why | Where it is pinned |
|---|---|---|
| Field or curve | Different scalar field, so different hash outputs and a different constraint system | `curve` in the id and in the stream domain |
| The relation or its constraints | The key is bound to the exact constraint system | `zk/circuit/circuit.go`; `cs_sha256` |
| The record layout: bit widths, offsets, tags, totals vector | Changes the committed values and the constraints | `zk/circuit/layout.go`, whose header says so; mirrored in `ca/fieldhash.py` |
| Hash parameters: Poseidon2 width, rounds, S-box, round keys | Every commitment changes | `zk/params/poseidon2-*.json`, checked on load by `ca/fieldhash.py` and against the Go binary by `test_python_go_and_circuit_commitments_agree` |
| Library serialization of the constraint system, key or proof | Digests and stored proofs depend on gnark's encoding | `go.mod`, `go.sum`; versions recorded in every manifest |
| Capacity `rows` or `tariff_rows` | Different constraint system | Part of the id |

**A curve change also changes every commitment.** Record commitments, source roots, accumulators and batch commitments are Poseidon2 values over the scalar field of the curve, and the stream's domain separator includes the curve (`ca/profile.py`, `stream_domain`). A stream is bound to its curve in the genesis document (`streams: {organisation: curve}`), and `accept_batch` refuses a circuit on another curve. There is no transaction that changes a stream's curve or adds a stream. **Migrating to another curve means a new stream, and in this implementation a new stream means a new genesis**, starting again from the zero accumulator. The old chain stays verifiable as an archive under its own keys.

Archival verification needs the old verifier. The key bytes and proofs are stored in gnark's serialization; to re-verify old epochs after a library upgrade, keep a verifier built from the pinned module versions of that time.

## 7. Pinned versions

From `zk/go.mod`:

| Module | Version |
|---|---|
| Go language version | `go 1.26.8` |
| `github.com/consensys/gnark` | `v0.16.5` |
| `github.com/consensys/gnark-crypto` | `v0.22.1-0.20261109214502-1b28c4e97311` |
| `github.com/rs/zerolog` | `v1.35.1` |
| Indirect | `bits-and-blooms/bitset v1.25.0`, `blang/semver/v4 v4.0.0`, `fxamacker/cbor/v2 v2.9.2`, `google/pprof v0.0.0-20260802141513-ef3492d7dac3`, `mattn/go-colorable v0.1.15`, `mattn/go-isatty v0.0.24`, `ronanh/intcomp v1.1.1`, `stretchr/testify v1.12.1`, `x448/float16 v0.8.4`, `go.yaml.in/yaml/v3 v3.0.5`, `golang.org/x/crypto v0.57.0`, `golang.org/x/sync v0.24.0`, `golang.org/x/sys v0.49.0` |

The gnark-crypto version is a **pseudo-version**: an untagged commit (`1b28c4e97311`, timestamp 2026-11-09 21:45:02 UTC), not a tagged release. This is not a choice of this project: the `go.mod` of gnark v0.16.5 itself requires exactly that version (checked in the module cache). It does mean the cryptographic core runs on a commit that has no release tag, which a production review should note.

`go.sum` pins the content hashes. The release qualification script runs `gofmt -l`, `go vet` and `go mod verify` on the module (`tooling/scripts/qualify.sh`). The committed parameter and vector files record the versions that produced them (`go1.26.8`, gnark `v0.16.5`, the gnark-crypto pseudo-version).

## 8. What a cryptographic issue would mean operationally

"Issue" covers a flaw in the circuit, in the setup (for the development key: simply that the party who ran it could forge), in a gadget, in the library, or in the underlying assumptions.

1. **Disable.** Three organisations approve `disable_circuit` for the affected id. New admissions under it stop at the block that carries the third approval.
2. **Label.** The registry shows `disabled` with the time. All epochs admitted under that key before that time remain verifiable in the technical sense and are, from then on, evidence under a withdrawn key. How much they are still worth depends on the flaw: a soundness flaw means a past proof may have been forged, and no later check on the ledger can exclude that.
3. **Re-prove only while the private evidence still exists.** A new proof needs the private openings. They are deleted at most 30 × 24 h after first persistence. Within that window the affected events could be proven again under a new circuit. Two limits apply in this prototype: the state machine advances each epoch exactly once (`wrong_epoch`), so a finalized epoch cannot be re-proven on the same stream; and the registrar keeps only the latest accumulator opening. Re-proving therefore means starting a new stream from the retained records, which is not implemented.
4. **After expiry, re-proving is impossible by design.** `Registrar.witness()` raises `witness_unavailable` once the openings are gone (`test_accepted_proofs_verify_after_expiry_while_details_and_new_proofs_are_unavailable`). The system does not keep evidence longer in order to be able to re-prove. For epochs older than the retention window, a discovered soundness flaw leaves statements that can be neither confirmed nor repaired.
5. **Signing a weak proof later does not repair it.** A signature, including a post-quantum one, over an old proof or over the chain says that the signer vouches for those bytes at signing time. It does not show that the statement was true when the proof was made. If the proof system or its setup was unsound then, the gap is in the proof, not in its authentication. The same holds for wrapping old proofs in a newer proof system without access to the original witnesses.

Related assumptions, stated once:

- Groth16 over BLS12-381 or BN254 has classical security only. It is not post-quantum.
- Transactions and validator votes are classical Ed25519. Only the registrar's source attestation and the native receipts are hybrid (Ed25519 plus ML-DSA-65).
- The record commitment is a Poseidon2-based hash with a fresh uniform blinding: binding under collision resistance, and hiding only computationally under a pseudorandomness assumption on Poseidon2 (`ca/fieldhash.py`, module docstring). It is not a perfectly hiding commitment.
- Consensus is four validator processes with a single sequencer and no view change (`onchain_market/chain.py`). A block that only some validators prepared can halt this simplified log: the prepared block must be finished first (`recover_prepared_block_first`), and validators that did not prepare it refuse once its timestamp is more than five seconds old. That weakness predates the audit profile. The audit profile adds one more way to reach it: admitting a `batch` makes every validator depend on a local helper process (`zkaudit serve`) for proof verification. A helper that cannot start is reported as `prover_unavailable`, a dead one is replaced once, and a validator that still cannot verify answers `verifier_unavailable` and does not vote (`ca/prover.py`, `ca/ledger.py`).

## 9. gnark security advisories and this circuit

Queried read-only on 2026-12-09: `gh api "repos/Consensys/gnark/security-advisories?per_page=30"` returned 12 published advisories. gnark-crypto advisories were not queried.

What the circuit uses, from reading `zk/circuit/circuit.go` and the pinned gadget source:

- imports: `math/big` from the standard library, `github.com/consensys/gnark/frontend` and `github.com/consensys/gnark/std/permutation/poseidon2`, nothing else;
- native field arithmetic: `Add`, `Sub`, `Mul`, `AssertIsEqual`, `AssertIsBoolean`, `IsZero`;
- bit decompositions with explicit widths through `ToBinary` and `FromBinary`. The widest is 90 bits (one tariff entry), then 80 (a running total) and 64 (a sequence number). All are far below the 254 or 255 bits of the scalar fields, so a decomposition is unique;
- the Poseidon2 permutation gadget, whose pinned source imports only the standard library, `frontend`, an internal utility package, and gnark-crypto's `ecc` and Poseidon2 parameter packages;
- **no custom hints**. The only hints involved are the ones gnark's own `ToBinary` and `IsZero` use internally in the R1CS builder (`frontend/cs/r1cs/api.go`, `std/math/bits/conversion_binary.go`);
- **no emulated arithmetic**, no in-circuit elliptic-curve or pairing gadget, no signature gadget, no `std/rangecheck`, no lookup tables;
- **no Groth16 commitment extension**: nothing calls `Commit`. Consistent with that, the serialized proof sizes asserted in `test_gateway_receipts_become_a_verified_proof_and_replay_independently` are 164 bytes on BN254 and 244 bytes on BLS12-381, which is two G1 points, one G2 point, an empty commitment list (4 bytes) and one proof-of-knowledge point in gnark's proof layout (`backend/groth16/bls12-381/marshal.go`). The verifier enforces this: a proof must have exactly that length for its curve and a commitment count of zero before it is decoded, otherwise it is refused as `malformed_proof` (`zk/cmd/zkaudit/main.go`, `proofLayout`). The compiled constraint system itself was not inspected for this document.

The pinned version v0.16.5 is at or above the patched version of every advisory below. "Exposed" asks whether the affected component is used at all.

| Advisory | Summary | Affected component | Affected / patched per advisory | This circuit |
|---|---|---|---|---|
| GHSA-4g5f-3gmm-9q87 (high, 2026-11-09) | Unsound emulated scalar multiplication on BLS12-381 and BW6-761 | `std/algebra/emulated/sw_emulated` `ScalarMul`, reachable through `std/evmprecompiles` | `< 0.16.5` / `>= 0.16.5` | Not exposed: no emulated arithmetic. "BLS12-381" in this advisory is in-circuit curve arithmetic, not the choice of BLS12-381 as proof curve. The pin is exactly the first patched version |
| GHSA-7fx8-hmgc-82jp (high, 2026-10-07) | Missing on-curve check in emulated fake-GLV scalar multiplication; ECDSA and P256Verify forgery | `sw_emulated` on P-256, P-384, STARK curve; `std/signature/ecdsa`; `std/evmprecompiles.P256Verify` | `< v0.16.4` / `v0.16.4` | Not exposed: no signature or emulated gadget |
| GHSA-3mvx-pp85-pm65 (critical, 2026-08-24) | Eleven soundness issues in `gnark/std`, mostly hint outputs used without a binding constraint | `std/math/emulated`, `std/algebra/native/sw_bls12377`, `sw_grumpkin`, `std/algebra/emulated/*`, `std/math/uints` (and the SHA-2, SHA-3, Keccak, RIPEMD gadgets built on it), pairing gadgets | `< v0.16.2` / `>= v0.16.2` | Not exposed: none of the listed components is imported. The circuit's only hints are gnark's built-in bit-decomposition and zero-test hints, which are not in this advisory |
| GHSA-fwf3-jmp7-gmrj (medium, 2026-08-24) | Unconstrained G2 subgroup check inside the Miller loop | In-circuit pairing gadgets | `<= v0.15.0` / `> v0.15.0` | Not exposed: no in-circuit pairing |
| GHSA-95v9-hv42-pwrj, CVE-2025-57801 (high) | Signature malleability in EdDSA and ECDSA gadgets | `std/signature/eddsa`, `std/signature/ecdsa` | `< 0.13.0` / `> v0.14.0` | Not exposed: no signature gadget. The circuit has no nullifier derived from a signature |
| GHSA-9fvj-xqr2-xwg8, CVE-2025-58157 (high) | Denial of service in the fake-GLV scalar-decomposition hint | Hint used by emulated scalar multiplication | `= v0.12.0` / `>= v0.13.0` | Not exposed |
| GHSA-cph5-3pgr-c82g, CVE-2024-50354 (medium) | Out-of-memory during deserialization of crafted inputs, reported for `VerifyingKey.ReadFrom` | Groth16 key deserialization | `<= v0.11.0` / `> v0.11.0` | **Component used, patched version.** The verifier does deserialize keys and proofs. In addition a proof must have the exact length for its curve and declare zero commitments before the decoder runs, so the decoder never allocates on a length chosen by the sender, and the code bounds sizes before parsing: 64 KiB for a key and 4 KiB for a proof in `main.go`, 4096 base64 characters for a registry key in `ca/ledger.py`, and a proof bound in `ca/prover.py` |
| GHSA-q3hw-3gm4-w5cr, CVE-2024-45039 (medium) | Groth16 commitment extension unsound for more than one commitment | Groth16 backend with `frontend.Committer` | `<= v0.10.0` / `>= v0.11.0` | Not exposed: the circuit uses no commitments |
| GHSA-9xcg-3q8v-7fq6, CVE-2024-45040 (medium) | Commitments to private witnesses in Groth16 break zero-knowledge | Groth16 backend with `frontend.Committer` | `<= v0.10.0` / `>= v0.11.0` | Not exposed: the circuit uses no commitments. This is the advisory that matters most for a privacy claim, so the absence of `Commit` should be re-checked whenever a gadget is added |
| GHSA-rjjm-x32p-m3f7 (low) | Range checker gadget accepts inputs up to 16 bits wider than checked | `std/rangecheck`, used by field emulation | `< 0.9.2` / `0.9.2` | Not exposed: range checks are explicit bit decompositions, not the range-check gadget |
| GHSA-498w-5j49-vqjg, CVE-2023-44378 (high) | Non-unique binary decomposition; unsound `Cmp` and `IsLess`; full-width `ToBinary` | `frontend.API.Cmp`, `IsLess`, and `ToBinary` when a full-width decomposition is requested | `< v0.9.0` / `v0.9.0` | **Component used, patched version, and not in the affected mode.** The circuit calls `ToBinary` only with explicit widths of at most 90 bits and never calls `Cmp` or `IsLess` |
| GHSA-7p92-x423-vwj6 (critical) | PlonK Solidity verifier, KZG multi-point verification | PlonK verifier smart contract | `<= v0.9.0` / `v0.9.1` | Not exposed: Groth16, no Solidity verifier |

How to keep this current: re-run the query at every dependency change, and re-read the list of imports in `circuit.go` whenever a gadget is added. An advisory that names `frontend`, `backend/groth16`, `std/permutation/poseidon2`, `std/math/bits` or the gnark-crypto Poseidon2, BLS12-381 or BN254 packages touches this circuit directly.

## 10. Open items

1. No ceremony has been run. Every key in use is a development key.
2. No coordinator tooling, participant procedure or transcript publication exists.
3. Reproducible compilation of the constraint system across machines is untested.
4. `cs_sha256` is a declared value that validators cannot check. A setup label is a name, not provenance.
5. The registry holds at most 8 keys for the lifetime of the chain, with no removal and no re-enable. There is no single-party emergency stop.
6. Governor, role and validator keys have no custody, rotation or revocation.
7. Registering a labelled key by three organisations, retiring the old one and continuing a stream under the new key is exercised by one test, with a second development setup standing in for a ceremony. No test covers a ceremony output.
8. Re-proving under a new circuit is not implemented and is bounded by the retention window.
9. The proving key is loaded without curve and subgroup checks, bound only to a local manifest digest.
10. The gnark-crypto dependency is an untagged commit, as required by gnark v0.16.5.
11. A partially prepared block can halt the simplified quorum log, and proof verification adds a dependency on a helper process per validator.
12. The public summary shows only the first circuit in sorted order.
13. The proof system has classical security only.
14. Nothing in this document has been externally reviewed.

## 11. References

Accessed 2026-12-09.

- gnark v0.16.5 source, read from the local Go module cache: `backend/groth16/groth16.go` (comment on `Setup`), `backend/groth16/bls12-381/setup.go`, `backend/groth16/{bn254,bls12-381}/mpcsetup/{phase1,phase2,setup,marshal}.go`, `backend/groth16/bls12-381/marshal.go` and `prove.go`, `backend/plonk/plonk.go`, `std/permutation/poseidon2/poseidon2.go`, `frontend/cs/r1cs/api.go`, `std/math/bits/conversion_binary.go`, `go.mod`.
- gnark security advisories: <https://github.com/Consensys/gnark/security/advisories>, retrieved through the GitHub API endpoint `repos/Consensys/gnark/security-advisories`.
- J. Groth, "On the Size of Pairing-based Non-interactive Arguments", IACR ePrint 2016/260, <https://eprint.iacr.org/2016/260>. Abstract page read only.
- S. Bowe, A. Gabizon, I. Miers, "Scalable Multi-party Computation for zk-SNARK Parameters in the Random Beacon Model", IACR ePrint 2017/1050, <https://eprint.iacr.org/2017/1050>. Abstract page read only. Cited by the gnark `mpcsetup` source for phase 1.
