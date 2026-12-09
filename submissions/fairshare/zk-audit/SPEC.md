# UsageBatchV1: statement, encodings and constraints

This is the normative description of the relation implemented in [`circuit/circuit.go`](circuit/circuit.go), its native reference in [`circuit/native.go`](circuit/native.go) and its Python reference in [`fieldhash.py`](../../../tooling/inferentienet/confidential_audit/fieldhash.py). The layout constants live in [`circuit/layout.go`](circuit/layout.go). Changing any value below is a protocol change that needs a new circuit identifier, setup and verification key.

## 1. Field and hash

The relation is defined over the scalar field `Fr` of the selected curve (BLS12-381 by default, BN254 measured as baseline). Commitments made for one field are not valid for the other.

**Permutation.** Poseidon2 with width `t = 2`, `rF = 6` full rounds, `rP = 50` partial rounds and S-box `x^5`, with the round constants of gnark-crypto's default parameters for that field. The exact constants are exported by `zkaudit params` and checked in under [`params/`](params/). External layer `[[2,1],[1,2]]`, internal layer `[[2,1],[1,3]]`.

**Compression.** `compress(l, r) = r + P(l, r)[1]`, the feed-forward 2-to-1 function used by gnark's `std/permutation/poseidon2` gadget and gnark-crypto's `Compressor`.

**Tagged hash.** A permutation is not a hash specification, and the library's Merkle–Damgård mode has no padding or length encoding. Every hash in this protocol is therefore

```
TH(tag; x_1 … x_n) = MD(iv = 0; tag, n, x_1, …, x_n)      MD(s; y_1 … y_k) = compress(… compress(compress(s, y_1), y_2) …, y_k)
```

with a constant purpose tag and the explicit input length. Each tag is used with one fixed arity per circuit capacity.

| Tag | Value | Purpose |
|---|---:|---|
| `TagRecord` | 1 | hiding commitment to one record |
| `TagSource` | 2 | commitment to one ordered source interval |
| `TagPolicy` | 3 | commitment to the governed policy and tariff |
| `TagAcc` | 4 | hiding commitment to the running totals of a stream |
| `TagBatch` | 5 | hiding commitment to the totals of one batch |
| `TagContent` | 6 | commitment to a content manifest (native only) |

## 2. Byte-to-field encodings

Nothing is reduced modulo the field implicitly. A decimal field element is accepted only if it is canonical (no sign, no leading zero) and below the modulus.

- **Integers** with a declared bit width are range checked natively and in the circuit.
- **A 32-byte digest** becomes two 128-bit limbs, big-endian: `hi = bytes[0:16]`, `lo = bytes[16:32]`. This is lossless.
- **The domain separator** is the first 31 bytes (248 bits) of `SHA-256("OneGov/confidential-audit/domain/v1\0" ‖ canonical JSON context)`. The truncation is explicit and part of this specification. The context is `{protocol, chain (genesis digest), stream, schema, relation, curve, retention}` (`profile.stream_domain`). It separates protocol, network, record schema, purpose and retention domain.
- **Blindings** are uniform field elements drawn from the operating system CSPRNG (`secrets.randbelow(modulus)`).

## 3. Committed record

A record is the circuit-visible projection of one private audit record (`records.project`). Two words pack its integers injectively.

`packed1` (200 bits), from bit 0: `seq` 64 · `is_adj` 1 · `first_attempt` 1 · `has_receipt` 1 · `billable` 1 · `has_content` 1 · `outcome` 3 · `source` 2 · `class` 2 · `relation` 2 · `tier` 2 · `site` 8 · `model` 8 · `in_tokens` 32 · `out_tokens` 32 · `units` 40.

`packed2` (244 bits), from bit 0: `charge` 60 · `adj_credit` 60 · `adj_debit` 60 · `ref_plus1` 64.

```
leaf = TH(TagRecord; domain, packed1, packed2, evidence_hi, evidence_lo, content_c, blinding)
```

`evidence_hi/lo` are the limbs of the SHA-256 integrity hash of the full canonical private record (job, attempt, receipt bytes, verification context, retention clock). `content_c` is zero, or `TH(TagContent; domain, manifest_hi, manifest_lo, content_blinding)`.

Codes: `outcome` 0 none (adjustments only), 1 completed, 2 partial, 3 failed, 4 cancelled, 5 rejected, 6 unknown. `source` 0 unknown, 1 mock token estimate, 2 provider reported, 3 independently measured. `class` and `relation` follow the order in `data/policy.yaml`. `tier` 0 kritiek, 1 interactief, 2 batch. `site` and `model` are the public code tables in the governed policy document; 0 means none.

**Three different things.** The evidence digest is an integrity hash: it detects change and hides nothing. The leaf is a hiding commitment: binding under collision resistance of the tagged hash, and *computationally* hiding under the assumption that Poseidon2 with a secret uniform input behaves as a pseudorandom function. It is not perfectly hiding. The Groth16 proof has its own zero-knowledge property and its own randomness. They are not interchangeable.

## 4. Policy, source, accumulator and batch commitments

```
tariff_j    = site | model<<8 | tier<<16 | coef_in<<18 | coef_out<<42 | price<<66          (90 bits)
policy_root = TH(TagPolicy; version, relations, tariff_0 … tariff_{T-1})
source_root = TH(TagSource; domain, cursor, gap, count, leaf_0 … leaf_{N-1}, interval_blinding)
acc         = TH(TagAcc;    domain, next_seq, batches, total_0 … total_21, blinding)
batch       = TH(TagBatch;  domain, cursor, gap, count, batch_total_0 … batch_total_21, blinding)
```

`relations` is the 16-bit matrix `bit[class·4 + relation]` of allowed placements. A tariff table shorter than `T` is padded by repeating its last entry; keys are unique. Inactive leaves are zero. `cursor` is the stream's next sequence number before the batch. The genesis accumulator of a stream is the all-zero opening with blinding zero, so anyone can check it.

The interval blinding matters: without it an empty interval would be a deterministic function of the cursor, and an observer could test guesses of the hidden event count.

**Totals** (index, name): 0 attempts, 1 logical_jobs, 2 receipts, 3 completed, 4 partial, 5 failed, 6 cancelled, 7 rejected, 8 unknown_outcome, 9 billable, 10 unknown_usage_attempts, 11 units_mock_token_estimate, 12 units_provider_reported, 13 units_independently_measured, 14 input_tokens, 15 output_tokens, 16 charge, 17 adjustments, 18 adjustment_credit, 19 adjustment_debit, 20 policy_exceptions, 21 gap_records.

## 5. Public statement

Seven public inputs, in this order: `domain`, `policy_root`, `source_root`, `prev_acc`, `new_acc`, `batch_commitment`, `gap_flag`.

> Under the governed policy `policy_root` and the stream domain `domain`, the hidden ordered records committed by `source_root` start exactly at the cursor committed in `prev_acc`, satisfy the accounting rules, and advance the hidden totals from `prev_acc` to `new_acc` exactly once. `batch_commitment` hides this batch's own totals. `gap_flag` is 1 exactly when the interval declares registered events that are not proven.

The private witness is the policy document, the opening of `prev_acc`, the declared gap, three fresh blindings, and for each of `N` rows the record fields, a one-hot tariff selector and the two rounding remainders.

A serialized proof of this relation is exactly 164 bytes on BN254 and 244 bytes on BLS12-381 and declares zero Groth16 commitments. A verifier refuses any other length, a non-zero commitment count, a public input that is not a canonical field element, or any number of public inputs other than seven, before it decodes anything.

## 6. Constraints

All constraints hold for arbitrary witness values. The circuit uses native field arithmetic, the library Poseidon2 permutation, and binary decompositions at most 90 bits wide, far below the field size, so they are unique. It uses no custom hint, no emulated arithmetic, no lookup argument and no Groth16 commitment extension.

**Batch structure**

1. `active` is boolean and forms a prefix: `active_i · (1 − active_{i−1}) = 0`. `count = Σ active`.
2. An inactive row is the all-zero record: `(1 − active) · rest(packed1) = 0` and `(1 − active) · packed2 = 0`. Padding carries no usage, charge or count.
3. The sequence number is derived, not supplied: `seq_i = cursor + gap + i`.
4. `source_root`, `prev_acc`, `new_acc`, `batch_commitment` and `policy_root` equal the hashes of section 4 over the witness.
5. `gap < 2^32`, `gap_flag` is boolean and `gap_flag = 1 − isZero(gap)`.
6. `next_seq' = cursor + gap + count < 2^64`, `batches' = batches + 1 < 2^64`, and every `total'_k = total_k + batch_total_k < 2^80`.

**Per row**

7. Ranges: every field of section 3 is within its bit width; `outcome` and `source` are one-hot; `tier ≤ 2`.
8. Kind: for an active row, `is_adj = [outcome = none]`.
9. An adjustment is not compute: it has no `first_attempt`, `has_receipt`, `billable` or `has_content` flag, and `source = unknown`.
10. An attempt carries no adjustment amount or reference. `adj_credit · adj_debit = 0`.
11. Unknown usage stays unknown: `[source = unknown] · (in_tokens + out_tokens + units) = 0`.
12. `billable = ([outcome = completed] + [outcome = partial]) · [source ≠ unknown]`, and `(1 − billable) · charge = 0`. Billing is not a free witness choice.
13. `(1 − has_content) · content_c = 0`.
14. Tariff: the selector is one-hot over the table bound by `policy_root`; the selected entry is decomposed into key, `coef_in`, `coef_out`, `price`. For an active row with known usage the entry key equals `(site, model, tier)`.
15. Units, the integer form of `onchain_market.market.accounting_units`: `coef_in·in + coef_out·out + (10^6 − 1) = units·10^6 + rem_u` with `0 ≤ rem_u < 10^6`, for rows with known usage.
16. Charge, the rounding of `onchain_market.market.credits`: `units·price + 99 = charge·100 + rem_c` with `0 ≤ rem_c ≤ 99`, for billable rows.
17. Placement: `policy_exception = attempt · [outcome ≠ rejected] · (1 − relations[class, relation])`.

**No wraparound.** Row values are below `2^64`, sums over at most 4,096 rows are below `2^76`, cumulative totals are range checked below `2^80`. The previous totals are bound to `prev_acc`, which is either the public genesis opening or the output of an earlier accepted proof that enforced the same range. No sum can reach the field size.

## 7. What each layer enforces

| Invariant | Layer |
|---|---|
| A gateway issued the receipt; issuer authorized at acceptance time; domain, audience, policy version, workload authorization | Native receipt verification by the registrar (`journal.verify_receipt`) |
| One registration per attempt; logical job versus attempt identity; stale evidence refused once its mapping expired | Registration database (`journal.py`) |
| Padding, ordering, exact interval coverage, ranges, rounding, tariff binding, totals, single cursor advance | Circuit |
| The statement is checked against the governed key, governed policy root, attested source commitment, stream domain and current accumulator; one epoch, once | Ledger state machine (`ledger.py`) |

Sequence uniqueness alone does not stop two distinct receipts from representing one logical attempt. That identity is the registrar's responsibility, and validators trust it.

## 8. Agreement

The canonical private record has two implementations, [`records.py`](../../../tooling/inferentienet/confidential_audit/records.py) and [`record/record.go`](record/record.go). [`vectors/record-v1.json`](vectors/record-v1.json) holds valid records and invalid encodings; both must decode the valid ones identically and reject the invalid ones with the same code (`test_python_and_go_agree_on_the_canonical_record_serialization`, `TestSharedVectors`).

`zkaudit vectors` emits compression, tagged-hash and full-batch vectors for both fields. They are checked in under [`vectors/`](vectors/). `test_python_go_and_circuit_commitments_agree` regenerates them with the pinned prover, compares them byte for byte and recomputes every value in Python. The Go tests solve the same batches in the circuit and prove them with Groth16 on both curves.
