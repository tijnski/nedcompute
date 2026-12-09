# Measurements and prover selection

All numbers below were observed on one machine on 9 December 2026 for the implemented `UsageBatchV1` relation, not for a toy circuit. Raw output is in [`bench/measured/`](bench/measured/). The inference workload is synthetic mock execution; nothing here measures GPU throughput or real inference latency.

## Environment

| | |
|---|---|
| Machine | MacBook Pro, Apple M3 Pro, 12 cores (`GOMAXPROCS=12`), 18 GiB, arm64 |
| OS | macOS 26.6.2 (25G83) |
| Prover | Go 1.26.8, gnark v0.16.5, gnark-crypto v0.22.1-0.20261109214502-1b28c4e97311, CPU only |
| Integration | Python 3.15.2, four validator processes and four mock gateways on the same host |
| Scheme | Groth16, single-party development setup (not a ceremony) |
| Conditions | Other local development activity ran during parts of the measurement, so p95 values include that noise |

Reproduce with:

```bash
go build -o /tmp/zkaudit ./cmd/zkaudit        # in submissions/fairshare/zk-audit
/tmp/zkaudit bench --curve bls12-381 --rows 64 --tariff 64 --samples 10 --active 1,32,64 --parallel 4
python -m inferentienet.confidential_audit.benchmark --rows 64 --curve bls12-381
```

## Circuit

The proof has 7 public inputs in every configuration. The constraint count depends only on the batch capacity and the tariff table capacity (64 entries here), not on the curve.

| Capacity | R1CS constraints | Constraint-system digest (SHA-256) |
|---:|---:|---|
| 64 rows | 172,653 | per curve, in `bench/measured/*-n64.json` as `cs_sha256` |
| 256 rows | 601,088 | `*-n256.json` |
| 1,024 rows | 2,314,486 | `*-n1024.json` |

Each additional row costs about 2,230 constraints (the difference between the 256-row and 64-row circuits divided by 192). By construction, one Poseidon2 compression is 62 S-boxes of three constraints each, and a row needs eight of them after the constant tag and length are folded: seven for the record commitment and one for its place in the source commitment. That is roughly 1,490 constraints. The remaining 740 or so are range checks, the tariff selection and the accounting equations.

## Proving and verification

Times in milliseconds. `first` is the first proof after setup in that process (cold); p50 and p95 cover all samples. Proving time includes its own constraint solving. "Solver only" is a separate extra solve of the same witness, shown to explain the overlap; it is not additive. Verification includes deserializing the proof with subgroup checks.

### 64 rows, 10 samples per row count

| Curve | Active rows | Prove p50 | Prove p95 | First | Solver only p50 | Verify p50 | Verify p95 | Witness prep p50 | CPU-s per proof |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BN254 | 1 | 548 | 613 | 540 | 54 | 0.90 | 0.93 | 2.7 | 4.74 |
| BN254 | 32 | 575 | 984 | 540 | 56 | 0.92 | 1.03 | 4.0 | 4.83 |
| BN254 | 64 | 739 | 914 | 586 | 55 | 0.91 | 1.07 | 5.3 | 4.99 |
| BLS12-381 | 1 | 894 | 987 | 828 | 54 | 1.20 | 1.28 | 2.7 | 7.61 |
| BLS12-381 | 32 | 853 | 1,147 | 842 | 54 | 1.19 | 1.31 | 4.0 | 7.62 |
| BLS12-381 | 64 | 821 | 1,347 | 969 | 54 | 1.20 | 1.53 | 5.2 | 7.45 |

### 256 rows, 6 samples per row count

| Curve | Active rows | Prove p50 | Prove p95 | First | Solver only p50 | Verify p50 | Verify p95 | Witness prep p50 | CPU-s per proof |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BN254 | 1 | 1,873 | 2,106 | 1,783 | 120 | 0.90 | 1.23 | 8.4 | 15.39 |
| BN254 | 128 | 1,748 | 2,132 | 1,748 | 118 | 0.92 | 1.71 | 13.4 | 15.32 |
| BN254 | 256 | 1,792 | 1,910 | 1,910 | 119 | 0.92 | 3.06 | 19.9 | 15.53 |
| BLS12-381 | 1 | 2,578 | 2,689 | 2,650 | 120 | 1.22 | 1.26 | 8.1 | 23.11 |
| BLS12-381 | 128 | 2,618 | 2,789 | 2,594 | 132 | 1.23 | 1.54 | 13.3 | 23.35 |
| BLS12-381 | 256 | 2,621 | 2,786 | 2,725 | 118 | 1.26 | 1.55 | 18.6 | 23.30 |

### 1,024 rows, 3 samples (exploration only)

| Curve | Prove p50 | Verify p50 | Solver only p50 | CPU-s per proof | Proving key | Peak RSS |
|---|---:|---:|---:|---:|---:|---:|
| BN254 | 8,708 | 1.14 | 616 | 59.0 | 951 MB | 4.3 GiB |
| BLS12-381 | 16,025 | 4.20 | 1,417 | 90.8 | 1,424 MB | 3.3 GiB |

Three samples do not support a p95. The 1,024-row circuit was not useful: per-record CPU cost is no better than at 256 rows, batch latency is 9 to 16 seconds, and the setup alone took 97 s (BN254) and 174 s (BLS12-381).

**Observations.** Proving time does not depend on how many rows are active: a single record costs as much as a full batch. Cold and warm proofs differ by less than the run-to-run noise once the proving key is in memory. Loading the 64-row BLS12-381 proving key into a worker took 176 ms.

## Sizes and memory

| Configuration | Proof | Verification key | Proving key (raw) | Constraint system | Peak RSS of the benchmark process |
|---|---:|---:|---:|---:|---:|
| BN254, 64 rows | 164 B | 556 B | 68 MB | 15 MB | 825 MiB |
| BLS12-381, 64 rows | 244 B | 828 B | 102 MB | 15 MB | 1,004 MiB |
| BN254, 256 rows | 164 B | 556 B | 245 MB | 53 MB | 1,947 MiB |
| BLS12-381, 256 rows | 244 B | 828 B | 366 MB | 53 MB | 2,538 MiB |

Peak RSS is for the benchmark process, which also ran the setup. It is an upper bound for a prover that only loads the key.

## Throughput and cost

Concurrent provers on the same 12 cores do not add throughput, because one Groth16 proof already uses every core.

| Configuration | One prover (records/s at full batches) | Concurrent provers | Records/s | CPU-s per 1,000 records, full batch |
|---|---:|---:|---:|---:|
| BN254, 64 rows | about 87 | 4 | 118.7 | 77.9 |
| BLS12-381, 64 rows | about 78 | 4 | 87.0 | 116.4 |
| BN254, 256 rows | about 143 | 2 | 144.9 | 60.7 |
| BLS12-381, 256 rows | about 98 | 2 | 110.5 | 91.0 |

"One prover" is capacity divided by the p50 proving time. CPU seconds are process user plus system time during proving, summed over all cores.

**Cost per 1,000 records, as an estimate.** Measured: 116 core-seconds per 1,000 records for full 64-row BLS12-381 batches, and 7.6 core-seconds for a batch that holds a single record. Assumption, not a measurement: a general-purpose cloud core at EUR 0.04 per core-hour with performance comparable to this laptop's. Then a full batch costs about EUR 0.0013 per 1,000 records and single-record batches about EUR 0.085 per 1,000 records. The real cost depends on how full batches are, which the batching delay controls. No paid service was used.

## End to end, 64-row BLS12-381 circuit

From [`end-to-end-bls12-381-n64.json`](bench/measured/end-to-end-bls12-381-n64.json). Fixed-load samples; not a saturation benchmark.

**Registration to finalized proof**, one full batch of 64 records, measured from the moment the last receipt was accepted by the gateway:

| Stage | ms |
|---|---:|
| Registration of 64 events: receipt verification with both signatures, normalization, commitments, encryption (4.8 ms per record) | 305 |
| Close interval and compute the source commitment | 9 |
| Hybrid attestation and ledger admission of the source | 47 |
| Prove: witness assembly from the vault, native recomputation of the statement, prover round trip | 968 |
| of which cryptographic: solve and prove | 871 |
| Ledger admission of the proof (four validators verify) and local finalization | 30 |
| **Total** | **1,359** |

End-to-end latency is therefore about 1.4 s plus the batching delay. The batching delay is bounded by `max_batch_delay_s` (default 30 s), so low traffic never waits indefinitely.

**Gateway request latency**, 40 sequential synthetic requests each:

| Condition | p50 | p95 | max |
|---|---:|---:|---:|
| Without audit intake | 23.2 | 27.5 | 47.4 |
| With audit intake | 24.4 | 27.4 | 91.1 |
| With audit intake while proofs are computed continuously on the same host | 48.2 | 61.2 | 146.2 |

The intake itself adds about 1 ms at the median. Proving on the gateway's own cores roughly doubles request latency, because the prover takes every core. A deployment should give the prover its own cores or host.

**Block cadence** of the audit ledger, ten empty blocks at a 500 ms target:

| Condition | Mean interval | Finality p50 | Finality max |
|---|---:|---:|---:|
| Idle | 500.8 ms | 23.6 ms | 29.7 ms |
| While proving continuously (7 proofs completed in the window) | 498.7 ms | 20.6 ms | 141.0 ms |

At this load the cadence is unaffected and the worst observed finality rose to 141 ms. Proof verification inside ledger admission costs about 1 ms per validator, plus the pipe round trip to the verifier process. Ten blocks at one offered load are a sample, not a throughput ceiling.

## Selection

**Default: Groth16 on BLS12-381, 64-row capacity.** BN254 stays a supported, measured baseline, and the 256-row circuit a governed alternative for high-volume streams.

*Scheme.* The relation is bounded and repeated, the proof is 164 to 244 bytes, and verification is about 1 ms, which keeps ledger admission cheap. PLONK with KZG was **not measured**. It would remove the circuit-specific setup at the cost of a universal SRS, which is still a setup with trust assumptions, larger proofs and slower verification. It should be measured if the circuit starts changing often. No "fastest" claim is made beyond the two configurations measured here.

*Curve.* The security requirement we document is a classical security margin clearly above 100 bits for proofs that are meant to stay verifiable for years. Published estimates after the tower-NFS improvements put BN254 at roughly 100 bits and BLS12-381 at roughly 117 to 126 bits, depending on the cost model. We did not assess these estimates ourselves, and we do not call BN254 a 128-bit curve. On this circuit the stronger curve costs about 50% more CPU per proof (7.5 versus 4.9 core-seconds at 64 rows), about 0.3 s more wall time per batch, 80 more proof bytes and 0.3 ms more verification time. That fits the budget: a full batch finalizes in about 1.4 s end to end. Neither curve is post-quantum, which is accepted for the proof system only.

*Capacity.* Proving cost is fixed per batch, so a smaller circuit wastes less when traffic is low and batches close on the delay bound. 64 rows gives sub-second proofs and a 102 MB key. 256 rows lowers CPU per record by about 22% at full batches, at three times the latency and 3.6 times the key size.

*What was not needed.* No zkVM, no recursion, no GPU, no lookup argument and no general-purpose solver. The circuit uses gnark's own witness solver and no custom hints.

## Limits of these measurements

- One machine, one run per configuration, with concurrent local activity during parts of it.
- A single-party development setup. Ceremony cost and logistics are not measured.
- Synthetic mock inference. Usage is a token estimate.
- Four validators and four gateways share the prover's host, so contention is overstated relative to a deployment with separate hosts, and network latency is absent.
- No saturation test of the gateway, the registrar or the ledger.
