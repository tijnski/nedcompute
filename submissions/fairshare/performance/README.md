# Fair-share performance planner

The planner is selectable for the 15-minute replay. It uses the same workload
builder, execution loop, receiver admission, dispatch, settlement and completion
accounting as the integrated fair-share scheduler. The running gateway has its
own admission lock, accepted-attempt lifecycle and provider budgets. The planner
is integrated in the cumulative source and does not change gateway behavior.

## Run locally

From the repository root, install the existing tooling and its test extras. Python
3.10 or later is supported by the tooling.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e 'tooling[dev]'
python -m pytest -q tooling/tests submissions/fairshare/performance
ruff check --config tooling/pyproject.toml submissions/fairshare/performance

python -m submissions.fairshare.performance.benchmark --scenario drukke-dag --out /tmp/onegov-busy.json
python -m submissions.fairshare.performance.benchmark --split tuning --workers 4 --out /tmp/onegov-tuning.json
python -m submissions.fairshare.performance.benchmark --split holdout --workers 4 --out /tmp/onegov-holdout.json
```

Use a clean tracked worktree to record benchmark evidence. `--policy` selects
a configuration for `--scenario` or the holdout. Add `--seed` to a single
scenario to reproduce a particular perturbation. For programmatic use, call
`replay(world, scenario, "fair-share", policy=CONFIGS[name], seed=seed)` and
read the native `SimResult` plus request counts and planner counters.
To time local replay processing, use `time.process_time()` around each
`replay` call after loading the world. Alternate `policy=None` and
`policy=CONFIGS["deadline-spread"]` five times per scenario, then compare the
medians. Keep the evaluator outside this measurement.

## Scheduling and protections

- **Critical service.** Critical offers use the native order and route. The
  native receiver still enforces the critical and local reserves, per-site
  external limits, hard outstanding-work and queue limits, and per-request
  bounds. Native dispatch still runs critical work first after any already
  running non-preemptible job. The benchmark checks the site and realized
  delay of every critical chunk against the corresponding fair-share run.
- **Deadline-aware weighted planning.** Within each remaining tier, weighted
  least charged offered work selects the next organisation. Charge increments
  by immutable default-model reference work. Offers with a full slot of
  deadline headroom lead near-deadline and overdue retries. A missed chunk remains eligible
  for eventual completion and counts in the denominator. The replay has a
  slot-relative norm. The band is a scheduling heuristic, and destination
  scoring also models time within the next slot where an older chunk may
  still be viable.
- **Dynamic holds and borrowing.** In configurations with holds, single-site
  demand in the current planning pass reduces the advertised choice set for
  flexible remote offers. A hold is released as the sole-site offer is
  considered, or a flexible request can use the held candidate if all
  unheld routes would defer it. This is a soft, work-conserving preference
  above the hard admission checks. Agent 1's weighted idle-share borrowing
  governs acceptance and accounts for earlier borrowers. A returning member
  can reclaim capacity at subsequent admissions or dispatches.
- **Congestion and backpressure.** Local placement wins when a local site can
  meet the tier norm. Among other eligible on-time sites, spreading chooses
  the receiver with the lowest projected utilization, while packing fills the
  busiest fitting receiver. Destination-model work, transfer latency and
  tariff are used for placement. A refusal due to capacity leaves the work
  at the origin for the next slot. The planner caches model eligibility and
  observed admission results by request shape and site queue revision within
  an append-only slot. Capacity, site, model, data class and tier are checked
  before placement. No policy changes the requested model class.
- **Demand forecasting and aging.** Forecast variants use a one-slot-ahead
  EWMA of fresh single-site demand, weight 0.5, and a configurable fraction of
  that forecast in the soft hold. A forecast only alters routing of flexible
  work and is computed without future demand or outage information. Aging
  variants offer an organisation's oldest waiting work after its configured
  age threshold, before fresh work in the same tier. Each organisation's age
  pass can use its weighted budget plus at most one indivisible chunk. The
  age pass supplies bounded service opportunities under finite feasible
  demand. Saturated higher tiers, exclusive routing and outages can still
  prevent service. Requests are never promoted to critical.

The implementation compares weighted service accounting, strict arrival-order
within deadline bands, and weighted deficit round robin with two quanta. DRR
accumulates work credit during a planning pass and clears it in the next band.
The weighted planner uses the few active organisation heads directly. With four
organisations this keeps selection simple. The replay still uses native weighted
dispatch at the receiver. The deadline bands and forecasts provide heuristics
for indivisible chunks on restricted parallel sites. The classical EDF
optimality assumptions do not hold for this network.
[Demers, Keshav and Shenker, fair queueing](https://doi.org/10.1145/75247.75248),
[Shreedhar and Varghese, deficit round robin](https://doi.org/10.1145/217382.217453),
[Liu and Layland, real-time scheduling](https://doi.org/10.1145/321738.321743)

## Measurement and dashboard integration

Tuning uses the three original, unperturbed comparison scenarios. Holdout uses
the previously withheld `piek-uitvoering`, `handhaving` and `netcongestie`
overlays and perturbed busy-day and ministry-outage traces. Seeds 101, 202 and
303 deterministically scale each organisation-hour's demand by 75–125% using
SHA-256 before chunking. All policies within a case see the same post-overlay
rows, chunk IDs, request counts and offered reference work. The holdout shares
the fixture generator and topology with tuning. Its evidence establishes
robustness under synthetic demand and outage variations.

The report's primary metric is Agent 4's unchanged on-time completed original
reference work divided by **all** originally offered work. The benchmark also
checks agreement with Agent 1's native primary metric. Throughput uses completed
original reference work per simulated hour, with separate day and replay rates.
Capacity utilization uses serviced destination-model work divided by available
capacity over the first 96 slots. Tail latency is nearest-rank p95 of completed
chunks' realized slot-relative delays, one vote per chunk. Jain fairness uses
the four organisations' on-time-to-offered ratios (or only offered
organisations when a case has fewer). Worst-organisation share exposes failures
that an aggregate index can mask. Critical protection includes per-origin
results and an exact critical trace check.

The JSON files use report kind `onegov-performance-comparison` and schema
version `0.1.0`. Identify a row by `(split, scenario, seed, policy)`.
`metrics`, `by_org`, and `by_org_tier` contain Agent 4's offered counts and
outcome buckets, plus explicitly named performance metrics. `pareto` contains
the equal-case-weighted on-time/fairness coordinates and nondominated policy
names. Use `offered_manifest_sha256`, `request_counts_sha256`, and
`input_hashes` to verify pairing. `end_pending_after_backpressure_*` is
the origin backlog still pending at the cutoff. The evaluator's attempt
buckets retain their existing interpretation of refused attempts. Dashboard
readers can ingest these JSON files as a simulator report source. The runtime
snapshot schema and Agent 4's existing report format remain unchanged.

All workload, capacity and delay figures are fictional replay measurements.
Delay is relative to the end of the arrival slot plus transfer overhead. The
results contain no TTFT, physical GPU telemetry, energy measurement, provider
call or spend. The simulator's fictional cloud site is independent of GreenPT.

## Integration seam

`replay.py` binds two planner callbacks in a private copy of the native
simulator function namespace. The native engine has no injection hooks at the
base revision. This adapter shares the original loop and leaves module
globals alone. A regression test compares an unhooked replay directly with
the baseline, and a call-sequence guard rejects incompatible changes. If
Agent 1 exposes explicit hooks later, wire the two callbacks through that seam
and repeat the regression, pairing, critical-trace and benchmark checks.
