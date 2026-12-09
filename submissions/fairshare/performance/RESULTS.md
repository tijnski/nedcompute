# Fair-share performance results

Use **`deadline-spread`** for the next simulator demonstration. It favors fresh
deadline-eligible work within each noncritical tier and spreads flexible
placements across admissible receivers by projected utilization. It led both
tuning objectives before the holdout was run.

## Original scenarios

- **Normal day** — 100.00% on-time for `deadline-spread`, fair-share,
  coordinated and naive.
- **Busy day** — 83.32% on-time with `deadline-spread`, up from 49.98% with
  fair-share (+33.34 percentage points). Coordinated delivered 51.71% and
  naive 53.28%. The worst organisation went from 29.18% to 76.38% and Jain
  fairness increased from 0.8781 to 0.9883.
- **Ministry outage** — 100.00% on-time with `deadline-spread`, up from
  97.10% with fair-share (+2.90 percentage points). Coordinated delivered
  98.99% and naive 99.19%.

In the busy day, useful completions during the first 24 simulated hours rose
from 59,972.80 to 60,794.14 original reference work per simulated hour (+1.37%).
Naive reached 67,811.57 on this metric. All three eventually completed 100%
within their replay horizon. Available day capacity utilization rose from
21.51% to 21.81% with `deadline-spread`, versus 24.33% for naive.
Planning attempts fell from 53,617 to 48,840 (−8.9%), including 78,530 cache
hits for otherwise repeated receiver checks. Completed external chunks fell
from 2,357 to 2,230.
Median local replay CPU time across five alternating runs fell from 2.904 s
to 1.697 s on the busy day (−41.6%) and from 0.914 s to 0.795 s on the normal
day. This measures Python replay processing on one Apple Silicon Mac, including
dispatch and accounting, before the separate evaluator processes the results.

The busy-day tail trade-off is material. Completed-chunk p95 slot-relative
delay increased from **5.88 to 9.29 simulated hours**. Giving more of the
interactive backlog priority after eight slots lowered p95 to 8.28 hours for
`spread-aged-wide` and 7.58 hours for `spread-aged-max`, with on-time rates of
80.41% and 78.57% respectively. `spread-forecast` delivered 83.26% and
`spread-protect` delivered 82.62%. The forecast and additional soft holds
provided no aggregate advantage on this fixture. The recommendation retains
native idle-share borrowing and the hard protections.

## Efficiency versus organisational fairness

Each point is the mean over the paired cases in its split. The two
objectives are the on-time original-work share and Jain's index across
organisation on-time shares. `deadline-spread` is the sole nondominated
configuration in both comparisons.

- **Tuning, 19 options and 3 baselines** — `deadline-spread` (94.44%, 0.9961),
  `fair-share` (82.36%, 0.9592), `naive` (84.16%, 0.9692).
- **Holdout, frozen option and 3 baselines** — `deadline-spread`
  (93.28%, 0.9954), `fair-share` (77.92%, 0.9508), `naive`
  (81.76%, 0.9690).

## Seeded holdout

On-time work improved versus fair-share in **12 of 15** independently scored
scenario/seed pairs and tied in the other three. All optimized critical chunks
had the same destinations and realized delays as the standard fair-share
runs. Critical work achieved 100% on-time on this dataset.

- **Execution spike, three seeds** — 85.06–85.41% versus 48.61–49.83%.
- **Enforcement, three seeds** — all six fair-share and optimized runs at 100%.
- **Grid congestion, three seeds** — 99.70–99.79% versus 93.34–94.81%.
  Naive achieved 100% on all three.
- **Perturbed busy day, three seeds** — 81.28–81.91% versus 48.77–50.01%.
- **Perturbed ministry outage, three seeds** — 99.80–100% versus 94.77–98.16%.

All 126 runs reconciled with the unmodified evaluator. All policies within
each pairing shared input, manifest and request-count fingerprints. No
origin backlog remained at the replay cutoff. Results describe the
simulator. Completed-chunk p95 has no TTFT interpretation, and the 100%
critical completion applies to the tested workloads and capacity.

[Machine-readable comparison and full Pareto coordinates](report.json).
[Reproduction commands and metric definitions](README.md).
