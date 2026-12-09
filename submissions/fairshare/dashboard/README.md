# OneGov fair-share dashboard

A local, read-only viewer for the frozen snapshot contract 0.1.0. Four independent organisational gateways keep their own policy and capacity. The dashboard receives only sanitised operational metadata; it never schedules, submits requests or calls GreenPT directly.

## Start

From the repository root, no runtime dependencies beyond Python 3.10+:

~~~bash
python3 submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 --source fixture
~~~

Open http://127.0.0.1:8033/. The fixture is loaded directly from the shared contract directory, with its original timestamp and a permanent synthetic label. It is not a recorded mock run.

Runtime (Agent 2 documented the snapshot GET; the ministry gateway port is 8101 from data/network.yaml when starting all four gateways with default ports):

~~~bash
python3 submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 --source runtime --runtime-url http://127.0.0.1:8101
~~~

The supplied origin must expose GET /demo/v1/snapshot. The local server forwards only this GET, without redirects, credentials or environment proxy. It validates against the frozen schema and rejects additional fields and runtime fixtures. The local origin is enforced by the Host header; redirects and duplicate JSON object keys are rejected. Numeric values outside the browser's safe-integer range, malformed UTC timestamps and invalid Unicode are rejected rather than displayed incorrectly. The upstream socket has a three-second inactivity timeout; runtime snapshots refresh every five seconds, with a manual refresh button and independent freshness updates. No silent fallback. A persistent source/freshness indicator remains visible while scrolling. The route matrix groups explicit selected, excluded and refused decision records by destination owner; unreported cells imply no policy judgement. Origin/mode filters affect attempt details, routing and token/cost rows only, not global counts.

The server checks the subset of Draft 2020-12 keywords used by the frozen schema and fails closed on unknown schema keywords. The browser test independently validates the fixture and controlled valid responses using jsonschema. Contract extensions need explicit coordination, not extra undocumented fields.

## Evidence

Run the browser checks from the dashboard directory in an isolated environment:

~~~bash
python3 -m venv /tmp/onegov-dashboard-tests
/tmp/onegov-dashboard-tests/bin/python -m pip install playwright jsonschema
# Uses Google Chrome on macOS if installed. Otherwise install Playwright Chromium:
/tmp/onegov-dashboard-tests/bin/python -m playwright install chromium
PYTHONDONTWRITEBYTECODE=1 /tmp/onegov-dashboard-tests/bin/python -u test_dashboard.py
~~~

CHROME_EXECUTABLE can select an existing Chrome executable. The tests launch actual loopback dashboard servers, a controlled upstream HTTP server and Chromium. They exercise wide/mobile rendering (including 320px), keyboard use, null and empty data, invalid fields and encoding, stale snapshots, timeout and outage, automatic polling recovery, filters, route matrix, injected markup, read-only routes, and mock/live-shaped metadata. The live-shaped record is synthetic test data, **not an actual provider response**.

- [Test results](evidence/test-results.txt)
- [Desktop viewport](evidence/fixture-wide.png)
- [Full desktop screenshot](evidence/fixture-full.png)
- [Mobile viewport](evidence/fixture-narrow.png)
- [Mobile organisation cards](evidence/fixture-narrow-network.png)
- [Routing decisions](evidence/fixture-routing.png)
- [Route matrix and GreenPT EU](evidence/fixture-route-matrix.png)
- [Empty runtime response (contract test)](evidence/runtime-empty.png)
- [Stale runtime response (contract test)](evidence/runtime-stale.png)
- [503 with previous data retained (contract test)](evidence/runtime-outage-retained.png)
- [Unreachable runtime on first load](evidence/runtime-unreachable.png)

## Interpretation and limitations

- Records indicate mock/live independently of fixture status. Only a non-fixture completed live attempt with provider_response measurement is displayed as a producer-reported live provider response; the dashboard trusts the producer's sanitised metadata, not an independent provider verification.
- Capacity is reference work units, not measured GPU occupancy; physical GPU count stays unknown unless explicitly supplied. No TTFT or physical GPU savings inferred.
- Attempt-state counts are counts of visible records; unique request IDs are counted separately. Neither represents total offered workload. Shares expose only reported weights, reservation, served and borrowed RWU; no inference about lending counterparties, own-service impact, settlement or overall demand.
- The snapshot itself does not contain a measurement interval, comparable runs, complete workload accounting or an independent cost source. These remain explicitly unavailable in the runtime view. Optional saved simulator reports are a separate source, never merged into the snapshot. Token usage source and tariff version are displayed separately.
- Agent 2's actual strict mock snapshot was consumed successfully from an isolated source export with Agent 1's real scheduler. The producer's sanitised explanations/errors/identifiers and status markers remain a trust boundary. No prompt, response body or key belongs in any contract string.
- HELD is a future adapter, not connected. No real GreenPT connection, hardware or real user data was tested. The isolated cross-agent preflight is not a combined-release certification.

## Optional saved simulation comparison (Agent 4)

Pass an explicit local directory containing Agent 4's comparison.json and its per-scenario/mode run.json, report.json and evidence artifacts. The server imports the reports once at startup and serves selected aggregates through a separate read-only GET. Restart to select a new report set.

~~~bash
python3 submissions/fairshare/dashboard/server.py \
  --host 127.0.0.1 --port 8033 --source fixture \
  --evaluation-dir evidence/evaluation/scenarios
~~~

The example report directory exists after the evaluation evidence is integrated, or use the path to an isolated exported Agent 4 revision. This option also works with --source runtime and the documented runtime origin. It changes neither snapshot data nor the routing policy.

The consumer checks consistent code revision, scenario/mode, policy, input hashes, offered manifest and request-count digests, reference-work rules, execution/measurement sources, artifact hashes and denominator/outcome arithmetic. It rejects mismatches, refuses to score an unavailable mode, and hides scores if fewer than two comparable runs exist. The supplied files must be trusted local evidence. This adapter does not independently replay the simulator or authenticate the source. Run Agent 4's full verifier on the matching evidence/source revision first.

Observed report source: Agent 4 evidence ce12e018b65af00d8385934ef72288c251676358, executed revision 80ee24b789155c30e5b6216ab25bdc68afb38303 (policy 0.1). Re-ran Agent 4's verifier from an isolated source export: six reports verified; three fair-share runs unavailable. No results from later policy 0.2 are mixed into this baseline. When Agent 4 provides a comparable three-mode set, load that set instead. See [evaluation checks](evidence/evaluation-view-results.txt), [desktop](evidence/evaluation-baseline-wide.png) and [mobile](evidence/evaluation-baseline-mobile.png).

## Actual runtime consumer preflight

The following is a reproducible source-export preflight, not a merge or a combined Git revision. From this dashboard checkout, after fetching the assigned upstream branches:

~~~bash
git fetch origin hackathon/runtime-greenpt hackathon/scheduler
runtime=39ab2cc932ad3d3b0eb414c74b5be98167d97722
scheduler=3141166ff4871338838253005315163ee4e43cf1
tree=$(mktemp -d)
git archive "$runtime" | tar -xf - -C "$tree"
git archive "$scheduler" data/policy.yaml data/schemas/policy.schema.json \
  tooling/inferentienet/admission.py tooling/inferentienet/model.py \
  tooling/inferentienet/router.py tooling/inferentienet/simulate.py | tar -xf - -C "$tree"
/tmp/onegov-dashboard-tests/bin/python -m pip install pyyaml
PYTHONDONTWRITEBYTECODE=1 /tmp/onegov-dashboard-tests/bin/python -u \
  submissions/fairshare/dashboard/test_runtime_preflight.py \
  --source-tree "$tree" --scheduler-revision "$scheduler" --runtime-revision "$runtime"
~~~

The actual strict mock gateways start on isolated ephemeral loopback ports with fresh in-memory demo identities and no injected scheduler double. The test makes synthetic requests: local-only completion, direct permitted federation, denied sensitive federation, and automatic origin-to-peer routing for a model unavailable at the origin. It validates the actual producer snapshot independently with Draft 2020-12 + FormatChecker, then via the dashboard, and renders real Chromium screenshots. No live provider request is made. The script closes its own listeners and workers.

Observed: 3 completed and 1 rejected attempt, 4 organisations and 5 providers. GreenPT is unconfigured; physical GPU count and actual invoice cost remain unknown. Exported snapshot commit_sha is null (not a Git checkout). The actual runtime advertises runtime-demo-0.1 even though the catalogue is policy 0.2. The integrator must align the policy adapter/version and rerun combined tests. The UI accurately displays the producer's version and does not claim policy equivalence.

- [Preflight output](evidence/runtime-preflight.txt)
- [Actual mock runtime desktop](evidence/runtime-real-mock-wide.png)
- [Actual mock runtime routes](evidence/runtime-real-mock-routes.png)
- [Actual mock runtime mobile](evidence/runtime-real-mock-mobile.png)
