# OneGov fair-share dashboard

A local, read-only viewer for the frozen snapshot contract 0.1.0. Four independent organisational gateways keep their own policy and capacity. The dashboard receives only sanitised operational metadata; it never schedules, submits requests or calls GreenPT directly.

## Start

From the repository root, no runtime dependencies beyond Python 3.10+:

~~~bash
python3 submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 --source fixture
~~~

Open http://127.0.0.1:8033/. The fixture is loaded directly from the shared contract directory, with its original timestamp and a permanent synthetic label. It is not a recorded mock run.

Runtime (once agent 2 exposes the endpoint; ministry gateway port 8101 from data/network.yaml is an example, not a confirmed endpoint on this branch):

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
- The snapshot does not contain a measurement interval, comparable runs, complete workload accounting or an independent cost source. Those remain explicitly unavailable. Token usage source and tariff version are displayed separately.
- Agent 2 must supply sanitised explanations/errors/identifiers, fresh UTC timestamps, status, source markers and the actual runtime origin. No prompt, response body or key belongs in any contract string.
- HELD is a future adapter, not connected. No provider connection, end-to-end scheduler integration, real hardware or real user data was tested on this branch.
