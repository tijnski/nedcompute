# Evaluation: all originally offered reference work

**Scope:** executed on evaluator code revision `80ee24b789155c30e5b6216ab25bdc68afb38303`. Evidence is committed afterwards, separately. Simulator only; no real inference or hardware measurements. See the [frozen evaluation interface](../../submissions/fairshare/contracts/evaluation.md).

## Reproducible protocol

From repository root, after installing the starter with its dev extras, run:

~~~bash
tooling/.venv/bin/python submissions/fairshare/evaluation/run_scenarios.py --scenario all --mode all --out results/evaluation
tooling/.venv/bin/python submissions/fairshare/evaluation/verify_reports.py results/evaluation
~~~

The actual run used `--out evidence/evaluation/scenarios`. The output is a comparison JSON, per-mode report and manifest, plus gzip JSON original-work, request-count, attempt and outcome records. The verifier checks the stored hashes against current input files, recomputes results from the saved evidence, verifies outcome reconciliation and equality of offered manifest, request count and input hashes between modes. It checks consistency, not hardware authenticity. Re-run the evaluator on a clean combined revision; do not combine separate workstream evidence to claim integrated operation.

### Input and immutable denominator

The simulator's actual `make_chunks` call is wrapped by the external evaluator; it captures and writes the offered manifest **before control returns to the routing loop**. No source file owned by other agents is modified. Each original simulator chunk has one unique workload_id (the upstream chunk_id; upstream workload_id may denote an entire bundle). Fixed reference work per chunk:

    input_tokens / 1000 * baseline_model.gpu_s_per_1k_in
    + output_tokens / 1000 * baseline_model.gpu_s_per_1k_out

The baseline model is the first configured model of the task-resolved class, not the chosen destination. Rule version `starter-default-model-v1`; 300 ref-second target chunks; 96 daily slots plus up to 32 drain slots; no random draw in this run. Work is in fictional reference GPU-seconds. Request counts are captured from the chunk request separately (a chunk may contain many original requests), not inferred from attempt count. The offered-manifest and request-count SHA-256 values match across modes within each scenario. Hashes of the demand CSV, network, policy, scenarios and validation schemas are saved per run.

Policy 0.1 retained unmodified: `bijzonder` owner-only, `vertrouwelijk` government federation allowed, `intern`/ `openbaar` wider subject to provider conditions. All data is fictional; this is not legal permission to send actual sensitive data outside an owner. A stricter variant is a separate experiment, applied equally to every mode.

### Terminal observations, not placement

For the inherited simulator, a placed row with non-null realized_delay_s is a completed full chunk; delay is compared to the policy tier norm (kritiek 5 s; interactief 60 s; batch 28,800 s). A placed row without delay is remaining in the simulated queue. An unplaced deferred row is explicitly remaining without execution attempt. A refused row is rejected; the adapter's coarse provider_unavailable reason denotes no eligible destination (not an exact cause). Missing rows are unknown, not assumed rejected. No true reservation events, attempt histories or physical telemetry are present in the inherited source. A deterministic sim:<chunk-id> identifies the final observation; it is not a real HTTP attempt ID. Absolute calendar completion time and deadline are null because the slots have no meaningful calendar mapping. The slot norm is saved independently. A later source with native attempt records must be reviewed against the shared contract; this adapter fails on incompatible records rather than silently making up a result.

The pure evaluator validates original IDs and reference work, checks request/attempt linkage and per-attempt sequence/identity, rejects incompatible transitions and cumulative decreases, coalesces identical observation replays, and uses the latest cumulative work, not the sum of events. A full valid completion is deduplicated by original chunk identity and complete coverage, not equal amounts alone. Partials without explicit nonoverlapping coverage are unknown, not added together. A proven timely complete chunk counts once even if another attempt is ambiguous; confirmed late with another unknown attempt is unknown in timing. With no full completion: unknown/partial precedes remaining; remaining precedes confirmed failure; confirmed failure precedes cancellation; otherwise all refused becomes rejected. An absent observation is unknown unless explicit source evidence establishes remaining. Each original chunk lands in exactly one outcome bucket. A malformed manifest fails the run; inconsistent attempt data marks the affected chunks unknown and leaves the primary metric null for the invalid run. Diagnostic lower bound remains separately labelled.

**Main metric:** on_time_completed_original_ref_work / total_original_offered_ref_work. No double-counting, no retry inflation, zero denominator -> null. Reports include per-origin-organisation, per-origin-and-tier and total offered chunks, original request counts (null if unavailable), work and each outcome bucket. Provider-side completed-attempt work counts physical/model execution attempts including duplicates (not unique useful work); it is distinct from original-work success. These are still simulated units. Known separate per-attempt costs, if supplied, remain counted even when useful work is duplicated; no actual costs are inferred from absent data. Inherited source has no actual attempt cost observations.

### Placement, finance and latency

The inherited ledger is created when work is placed, not when settled. Reports preserve estimated placement payable/receivable, external placement cost, received and supplied placed and fully completed federation work per organisation/tier. Destination model work can differ from fixed original reference work. Actual settlement, actual external costs and runtime reservations are null on this revision. No GreenPT token count is converted to reference work without a declared conversion model.

Starter's within_norm_share uses **placed work** as denominator. Its mean delay is destination work weighted over completed placed chunks; p95 is unweighted nearest-rank across completed chunks. Site own-users metric covers completed local, time-sensitive work at that site; it is not organisation-wide service. Our origin grouping includes eligible work that ran elsewhere, and does not treat provider placement or reservations as completion.

## Measured simulation results

| Scenario | Mode | Original chunks | Original requests (synthetic) | On time ref-s share | Late ref-s | Placed norm share |
|---|---|---:|---:|---:|---:|---:|
| werkdag | naive | 5,868 | 19,610,031 | 100.00% | 0.00 | 100.00% |
| werkdag | coordinated | 5,868 | 19,610,031 | 100.00% | 0.00 | 100.00% |
| drukke-dag | naive | 7,936 | 26,283,682 | 53.28% | 761,035.21 | 53.28% |
| drukke-dag | coordinated | 7,936 | 26,283,682 | 51.71% | 786,631.51 | 51.71% |
| storing-ministerie | naive | 5,868 | 19,610,031 | 99.19% | 8,210.13 | 99.19% |
| storing-ministerie | coordinated | 5,868 | 19,610,031 | 98.99% | 10,249.95 | 98.99% |

All six runs finished all chunks (late work remains late); zero rejected/failed/cancelled/remaining/unknown in this particular dataset. That is why the old and new metrics agree after rounding. Fair-share was attempted and rejected as an unknown mode on this revision, so all three fair-share reports are **not available**, not 0% or pass. See [comparison](../../evidence/evaluation/scenarios/comparison.json), [run output](../../evidence/evaluation/scenario-run.log), and [verification](../../evidence/evaluation/verify-reports.log). Per-org/tier detail lives in every report, including groups with no offered work.

### Distribution on drukke-dag

| Origin organisation, interactive | Naive | Coordinated |
|---|---:|---:|
| ministerie | 89.63% | 100.00% |
| uitvoering | 30.78% | 26.04% |
| provincie | 91.28% | 100.00% |
| gemeenten | 96.90% | 100.00% |

For the busy day the inherited external placement estimate is EUR 258.40 naive / EUR 142.78 coordinated, not an actual cost saving or invoice. Source: [naive report](../../evidence/evaluation/scenarios/drukke-dag/naive/report.json) and [coordinated report](../../evidence/evaluation/scenarios/drukke-dag/coordinated/report.json). The peak origin loses service while other members are protected. Fair-share should be compared both network-wide and per origin/tier, including a returning borrower and local-only refusal under a policy-consistent synthetic test. No fair-share improvement is asserted until integrated replay.

## Checks and limitations

[Contract tests](../../tooling/tests/test_evaluation_contract.py) are deliberately synthetic: original demand conservation, refusal/deferral/unknown, duplicate whole chunks, cumulative attempts, late and uncertain timing, conflicting identities and event sequences, zero denominator and separate placement/reservation/completion. Seventeen new cases passed as part of [73 local tests](../../evidence/evaluation/final-pytest.log).

No actual TTFT, output token throughput, continuous batching, KV cache, hardware count, energy use, calibrated costs or physical GPU reduction is measured. Simulator energy/physical-GPU-hour fields are modeled, not measurements. GreenPT live proof requires a separate bounded run by agent 2. A scale experiment is a model outcome only. A complete production evaluation would pin model/tokenizer/version, task mix and quality, count all idle allocated physical GPU time and compare identical SLOs at different hardware counts using telemetry. No such experiment ran.
