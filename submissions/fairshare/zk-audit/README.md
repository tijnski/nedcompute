# Confidential compute auditing

A synthetic prototype that makes compute usage and accounting independently verifiable on the OneGov permissioned ledger without publishing individual jobs.

- **During retention** (at most 30 days), an authorized auditor of an organisation can inspect which jobs and execution attempts ran, their outcome, measurement source, usage and charge, and the native signed receipt behind them.
- **After expiry**, the managed encrypted evidence and its mappings to an individual job in the audit vault, the registrar journal and the validator sidecars are gone. Native runtime ledger rows and the per-job market transactions of open classes are outside this lifecycle. Approved aggregate totals and the zero-knowledge proofs already accepted on the ledger still verify.

This is a product objective that needs technical and organizational evidence. It is not a legal certification, not automatic anonymization, and not production ready. All inference is mock execution, all workloads are synthetic, and the trusted setup is a local development setup.

[Architecture and trust decisions](ADR.md) · [Circuit specification](SPEC.md) · [Review record](REVIEW.md) · [Measurements and prover choice](BENCHMARK.md) · [Key governance](KEY_GOVERNANCE.md) · [Data inventory](DATA_INVENTORY.md) · [Retention matrix](RETENTION.md) · [Deployment and DPIA inputs](DEPLOYMENT_DPIA_INPUTS.md)

## Run and verify

Requirements: the repository [quickstart](../../../README.md#quickstart) environment (`.venv-secure`, Python 3.15 with hybrid TLS) and Go 1.26.8 or newer on `PATH`. The first build downloads the pinned Go modules. From the repository root:

```bash
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m inferentienet.confidential_audit.demo --output /tmp/onegov-audit.json
.venv-secure/bin/python -m inferentienet.confidential_audit.demo \
  --verify /tmp/onegov-audit.json --genesis "$TRUSTED_AUDIT_GENESIS"
```

The first command builds the prover, runs the labelled development setup for the 64-row circuit (about 12 s), and executes the whole path. It prints the genesis hash; for a local self-check use that as `TRUSTED_AUDIT_GENESIS`. An external verifier needs the hash from an independently trusted channel. Add `--rows 8` for a faster run, `--artifacts DIR` to reuse setup artifacts, and `--dashboard` to keep the local **Audit & privacy** page open. The exported report holds public material only. What the auditor saw during the run is written to standard error, or to a file with `--transcript`.

The verify command needs only the exported report and the prover binary. It replays the certified chain, checks every validator certificate and state root, re-verifies every proof during ledger replay and again as a standalone envelope, and recomputes the public summary.

```bash
.venv-secure/bin/python -m pytest tooling/tests/test_confidential_audit.py \
  tooling/tests/test_confidential_audit_lifecycle.py tooling/tests/test_confidential_audit_vault.py
(cd submissions/fairshare/zk-audit && go test ./...)
```

### What the demonstration does

1. Starts four secure loopback mock gateways, four validator processes for the audit ledger, and one prover worker.
2. Sends synthetic requests through the real authenticated gateway ingress: a public request with content retention enabled for an explicit synthetic purpose, a confidential request served by another organisation, a special-category request served locally, a refused request, a retry of that logical job, and a durable intent that never gets a terminal state.
3. Registers every event from native hybrid receipts, stores the private records encrypted, closes and attests source intervals, proves them with Groth16, and has all validators verify the proofs in ledger admission.
4. Publishes cumulative totals for the organisation with enough attempts. The organisation with two attempts stays protected.
5. Looks up a job through the auditor API, re-verifies its receipt, recomputes its batch statement, and shows that another organisation's auditor, a workload client and a lower role are refused.
6. Erases one job early, then moves the injected retention clock forward by 30 days. Lookups answer `unavailable_or_expired`, the purge receipt is complete, and a new proof over the old records is impossible.
7. Verifies the previously accepted proofs again from the public export.

## What is where

| | Content |
|---|---|
| **On the ledger** (replicated, immutable) | Per organisation and epoch: a blinded commitment to the ordered source interval with the registrar's hybrid attestation, hiding commitments to the batch totals and running totals, one public gap bit, and the proof. Governance of verification keys and the public tariff. Cumulative totals only after an explicit disclosure that meets the cohort rule. |
| **Private, with the gateway owner** | The versioned audit record per event (job, attempt, destination, model, policy, outcome, usage, charge, native receipt), its blinding, optional content when explicitly enabled, the interval and batch openings, and the deduplication mappings. Encrypted per object in the local vault and in the registrar journal. |
| **Gone at expiry or erasure** | All of the private row above: records, receipts, content, openings, witness material, deduplication and job-linkage mappings. Access is refused at the deadline on every read; deletion follows at the next sweep; old backups cannot be decrypted once the hourly epoch key is destroyed. |
| **Still verifiable afterwards** | Every accepted proof and its public statement, the registrar attestations, the accumulator chain, disclosed cumulative totals, and the key and policy governance history. |

## Optional: encrypted replicas at the validators

A chain can enable a blob ledger at genesis. The ledger then commits to one encrypted, fixed-size bundle of each finalized interval's private records; the validators hold the ciphertext as a sidecar of the block and delete it at the stated expiry, at most 720 hours later. The key stays in the organisation's vault and is destroyed with the records or on erasure. Nothing that must expire is written into a block. [Design, rules and limits](BLOB_LEDGER.md)

## Layout

| Path | Role |
|---|---|
| [`circuit/`](circuit/) | The `UsageBatchV1` relation, its native Go reference, soundness tests |
| [`cmd/zkaudit/`](cmd/zkaudit/) | Setup, prove, verify, serve, vectors and benchmark commands |
| [`params/`](params/), [`vectors/`](vectors/) | Exported Poseidon2 parameters and Python/Go agreement vectors |
| [`bench/measured/`](bench/measured/) | Raw measurement output |
| [`tooling/inferentienet/confidential_audit/`](../../../tooling/inferentienet/confidential_audit/) | Python integration: intake, registrar, vault, pipeline, ledger profile, auditor API, demo |
| [`dashboard/audit_view.py`](../dashboard/audit_view.py) | Read-only Dutch **Audit & privacy** page, mounted at `/audit` |
| [`openapi.yaml`](openapi.yaml) | The organisation-scoped auditor API |

Integration hooks in existing code are small and explicit: the audit sink calls in `secure_runtime/registry.py` and `runtime.py`, the profile selector `rules()` in `onchain_market/chain.py`, and the sealed-class guard in `onchain_market/state.py` and `runtime.py`. Without an installed sink or a sealed-class genesis key, existing behaviour is unchanged.

## Status of claims

| Claim | Status |
|---|---|
| Gateway job → native receipt → encrypted record → registration → real proof → ledger verification → auditor lookup | Implemented and mock-tested end to end |
| Idempotent delivery and proof submission; retries stay accountable | Tested |
| Verification-key governance: three organisations register a new setup, retire the old key, historical evidence stays verifiable | Tested, with a second development setup standing in for a ceremony |
| Rejection of unauthorized source, altered totals, wrong policy, invalid signature, wrong network, ungoverned key, malformed proof and inputs | Tested |
| Padding, ranges, rounding, ordering, coverage, tariff binding in the circuit | Tested on both curves (Go) |
| Expiry, earlier erasure, zero content retention, abandoned work, proof backlog, crash recovery, partial purge failure, restore | Tested with an injected clock and fault injection |
| Proofs verify after managed details are deleted | Tested |
| Dutch Audit & privacy page | Tested in Chromium with axe-core |
| Inference, usage metering | Simulated: mock execution, `mock_token_estimate` |
| Trusted setup | Development only. A ceremony is planned, not executed |
| Independent review | Done internally by a separate reviewer, with proofs of concept. No Critical finding; the High and Medium findings are fixed or listed as open in the [review record](REVIEW.md) |
| External verification | None |
| Cross-host custody, real storage tiers, real identities, legal assessment, confidential financial settlement, native runtime ledger rotation, liveness of the quorum log | Unqualified. See the open gates in the [ADR](ADR.md), the [review record](REVIEW.md) and the [retention matrix](RETENTION.md) |
