# Evaluation interface and denominator

Agent 1 exposes simulator accounting; agent 4 adapts/validates/reports it. Backend evidence remains a separate source. This document fixes semantics, not an assertion that the starter already emits these fields.

## Offered manifest

One immutable row per original workload item or chunk:

`workload_id`, `origin_org`, `tier`, `data_class`, `offered_ref_work`, `arrival_slot`, `deadline`.

`offered_ref_work` is positive reference work computed by one fixed baseline model/workload rule before routing. Record that rule and its version in the run manifest. It must not change when choosing a different destination, deferring or retrying. `deadline` is ISO time or null when no meaningful timestamp mapping exists; preserve the starter's slot-relative delay norm separately.

Use the same offered manifest, scenario, demand file, capacity, tariffs, policy variant and random seed (if any) for `naive`, `coordinated`, `fair-share`. The starter baseline can be reported immediately with its existing meanings; if true completion attribution is missing, mark that metric unavailable. Do not relabel placement as completion to fill this contract.

## Attempt records

One or more append-only observations per attempt with a monotonic `event_sequence`:

`workload_id`, `request_id`, `attempt_id`, `provider_id`, `state`, `completed_ref_work`, `completed_at`, `on_time`, `execution_mode`, `measurement_source`, `reason_code`.

`completed_ref_work` is cumulative for that attempt (not a delta); `completed_at` and `on_time` may be null if unknown. All offered work remains in the denominator even without any attempt. A live provider's reported tokens must not be silently translated into the simulator's reference GPU work without a declared conversion model.

A final outcome adapter must reconcile multiple observations/retries. Unambiguously duplicated completed work is useful only once and incurred costs still count. Ambiguous overlapping executions stay unknown; do not infer correct deduplication from matching amounts alone. If chunks can complete partially, identify nonoverlapping original portions explicitly before counting them; otherwise keep P0 all-or-nothing per offered chunk.

## Primary metric

`on_time_completed_original_ref_work / total_original_offered_ref_work`

The numerator counts delivered original work at most once and must never exceed the denominator. The denominator includes refused, failed, cancelled, pending and unknown work. If the denominator is zero, report null rather than a fabricated 100% success.

Report original work and request/chunk counts separately by origin organisation and tier: on-time complete, late complete, rejected, failed, cancelled, remaining and unknown. Each original work amount must reconcile across mutually exclusive final buckets. Preserve attempt-level cost/failure detail as a separate view. Outcomes for an organisation include its users' work completed elsewhere.

The inherited `within_norm_share` has a narrower placed-work denominator. Keep it with its original label if useful; do not present it as the new primary metric. The simulator's delay is relative to the end of the 15-minute arrival slot, not real TTFT. Label weighting for percentiles and means.

## Run manifest and report

Every saved run identifies `schema_version`, `run_id`, `commit_sha` of executed code, UTC time, input file hashes, scenario, mode, policy version, dependency/runtime versions, units, measurement sources and exact command. A commit cannot contain its own final hash: record the executed parent/code revision and link the later evidence commit; do not insert an impossible self-referential hash.

Suggested JSON report envelope: `schema_version`, `run_id`, `commit_sha`, `scenario`, `mode`, `input_hashes`, `metrics`, `by_org_tier`, `limitations`, `artifacts`. Agent 4 owns its evaluator/report schema under its own directory; changes must not break the fixed offered/attempt semantics above.

Missing fair-share code is `not available`, not a pass. A dashboard fixture is not an evaluation result. A live GreenPT call is proof of API execution, not of physical GPU savings. All evidence links must point to files that actually exist on the referenced revision.
