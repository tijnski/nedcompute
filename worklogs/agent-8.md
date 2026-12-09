# Agent 8 — fair-share performance optimization

Branch `hackathon/performance-optimization`. Started from
`origin/hackathon/integration@177c79c7e653806944f391a1c79ec878cc758b56` and refreshed the unpushed
work to integration `25d21918ed10f6e14c1af5c9f295081b64a55ee8` before
qualification. Agent 1 scheduler tip `cfce937cd35765523e17bd6acfe127924349b980`
and Agent 4 evaluation tip `ce12e018b65af00d8385934ef72288c251676358`
are ancestors of the base. Reviewed their worklogs, the admission and
evaluation contracts and the lifecycle-stress changes before editing.

Agent 8 writes only `submissions/fairshare/performance/` and this worklog.
The implementation stays selectable at the replay entry point and defaults
to existing behavior when no planner is supplied. No shared configuration,
routing mode, ownership file, workflow or baseline artifact was edited.

## Integration handoff

- **Agent 1** — performance planning wraps the native replay's offer-order
  and route callbacks. Native work generation, receiver admission, weighted
  dispatch and critical routing remain authoritative. The isolation adapter
  rebinds the unmodified replay loop in a private namespace; an explicit
  optional pair of planning hooks can replace the adapter if the integrator
  elects to adopt it. The default router and runtime require no wiring.
- **Agent 4** — the comparison uses your unmodified `evaluate()` on native
  attempts with original request counts. The report verifies both consumer
  and simulator primary metrics and exports a separate cutoff backlog field.
  No modifications to rejection, retry or remaining buckets. The known
  distinction between a rejected attempt and a still-pending original is
  visible in the report schema and none of these runs had cutoff backlog.
- **Dashboard and integrator** — ingest
  `submissions/fairshare/performance/report.json` as a separate simulated
  comparison. Read the joined pairs and Pareto coordinates documented
  in `README.md`. Runtime snapshots and existing reports stay compatible.
  The evidence is from the isolated MacBook replay. No RDC host, live
  inference, provider spend, deployment or submission was needed.

## Qualification

The suite executed clean revision `2833cacef55c41242805345e992f6db7894b7001`
with Python 3.14.7, PyYAML 6.0.4 and jsonschema 4.26.0. Its
[comparison](../submissions/fairshare/performance/report.json) records 66
tuning and 60 holdout runs, paired workload digests and critical traces.
The [results summary](../submissions/fairshare/performance/RESULTS.md) gives
the policy recommendation, bounds and measured latency trade-off.

- `PYTHONPATH=tooling:. python -m pytest -q tooling/tests submissions/fairshare/performance submissions/fairshare/trust/tests submissions/fairshare/dashboard/test_runtime_preflight.py`
  completed with **305 passed, 4,367 subtests passed**. The preflight module
  was imported by pytest. The standalone Chromium script was outside this
  qualification.
- `ruff check tooling` and
  `ruff check --config tooling/pyproject.toml submissions/fairshare/performance`
  both passed. The performance suite adds 13 tests.
- `report.json` SHA-256
  `7ae297d420835f5a76aa2c52e87aef7c1a55493c9d48fd62112f1c76998f0acb`.
- CPU timing was measured on the same executed source revision, with five
  alternating native and optimized replays per sampled scenario.
