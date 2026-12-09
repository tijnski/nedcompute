# OneGov | Inferentienetwerk

**Independent Dutch-language hackathon prototype; not an official government service.**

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

The supplied origin must expose GET /demo/v1/snapshot. The local server forwards only this GET, without redirects, credentials or environment proxy. It validates against the frozen schema and rejects additional fields and runtime fixtures. The local origin is enforced by the Host header; redirects and duplicate JSON object keys are rejected. Numeric values outside the browser's safe-integer range, malformed UTC timestamps and invalid Unicode are rejected rather than displayed incorrectly. The upstream socket has a three-second inactivity timeout; runtime snapshots refresh every five seconds, with a manual refresh button and independent freshness updates. No silent fallback. A source/freshness indicator remains visible in the sticky desktop header; at narrow widths or high zoom the header scrolls normally to avoid obscuring keyboard focus. Runtime polling can be paused; manual refresh and freshness ageing still work. The route matrix groups explicit selected, excluded and refused decision records by destination owner; unreported cells imply no policy judgement. Origin/mode filters affect attempt details, routing and token/cost rows only, not global counts.

The server checks the subset of Draft 2020-12 keywords used by the frozen schema and fails closed on unknown schema keywords. The browser test independently validates the fixture and controlled valid responses using jsonschema. Contract extensions need explicit coordination, not extra undocumented fields.

## Government UI layer (Agent 7)

The separately reviewable UI stack builds on Agent 3 revision `dd63eaa15223626c89d33458b7f988b99a915f22`. The read-only HTTP server, frozen snapshot schema, validation, data filters and routing matrix remain inherited and intact. No frontend packages, protected fonts, official crest, official logo or credentials are introduced.

- Seven native anchor destinations: Overzicht, Organisaties, Capaciteit, Routering, Verrekening, Veiligheid and Over dit netwerk. The scenario and fair-share sections belong to Capaciteit.
- Original network mark, system typeface, navy/blue palette, reusable CSS colour/spacing/radius tokens; semantic landmarks and native controls; labelled data tables and meters; keyboard skip link and visible focus.
- Route illustrations are limited to the first three decision records. A user can trigger a single 620 ms movement of arrows for permitted destinations only. No autoplay, infinite animation, simulated live packets or motion-coded security state. The browser's reduced-motion preference disables animation and short colour transitions, including when the preference changes during use.
- Runtime polling may be paused via the labelled toggle, independently of manual refresh and freshness checks. The default polling interval remains five seconds.
- Scenario comparison now uses Agent 3’s validated offline evaluation feed. Without a configured verified report directory no numerical results are shown. Historical baseline and integrated evaluations remain separately attributable.
- Receipt, audit-root/checkpoint and hybrid/PQ proof sections explicitly remain unavailable until Agents 5/6 provide agreed sanitised evidence interfaces. No claim of certified security, verified PQ TLS, net settlement or independently verified provider connection.

Design reference points: [Rijksoverheid](https://www.rijksoverheid.nl/), [NL Design System](https://www.nldesignsystem.nl/) and [Rijkshuisstijl](https://www.rijkshuisstijl.nl/). The original OneGov identity intentionally does not reproduce the official style or imply affiliation. NL Design System accessibility patterns are applied with native HTML and CSS rather than claiming adoption of certified components.

## Before / after and UI evidence

| Area | Agent 3 baseline | Agent 7 presentation |
| --- | --- | --- |
| Desktop | [Before](evidence/fixture-wide.png) | [After](evidence/government-ui/desktop.png) |
| Mobile | [Before](evidence/fixture-narrow.png) | [After](evidence/government-ui/mobile.png), [320px](evidence/government-ui/mobile-320.png) |
| Routes | [Before](evidence/fixture-route-matrix.png) | [Route visualisation](evidence/government-ui/route-visualisation.png) |
| Evaluation | No comparable snapshot runs | [Separate earlier baseline](evidence/government-ui/scenario-comparison.png) |
| Security | Operational errors | [Explicit security evidence status](evidence/government-ui/security-evidence.png) |

All screenshots use a labelled synthetic fixture except files named runtime-*, which show a controlled loopback test. Original Agent 3 screenshots and test evidence remain unchanged. The Agent 7 directory additionally contains full-page, route-matrix and controlled runtime screenshots generated by the inherited regression suite.

[Regression results](evidence/government-ui/regression-results.txt) · [Government UI test results](evidence/government-ui/ui-test-results.txt)

From the dashboard directory, using the same isolated Playwright environment below:

~~~bash
PYTHONDONTWRITEBYTECODE=1 /tmp/onegov-dashboard-tests/bin/python -u test_government_ui.py
~~~

Observed on macOS and headless Chromium 158.0.8127.108, 9 December 2026: all 24 inherited checks and all targeted UI checks passed. Tested semantic/accessible names, keyboard skip/navigation, focus indicator, representative colour pairs, 320/390/720/1024/1440 CSS-pixel layouts, 200% text resizing, forced colours, single-cycle animation and dynamically changed reduced-motion preference, pause/manual/resume polling. Text token ratios tested range from 6.42:1 to 14.35:1; focus token ratios 5.23:1 to 5.94:1. Native macOS select popup keyboard selection was not reliably exercisable in headless Chromium; accessible label/focus and selection via Playwright were tested separately. 320px reflow and 200% text resizing are not a manual browser-zoom or screen-reader audit. No VoiceOver/NVDA, Firefox/Safari or full WCAG 2.2 AA conformance audit has been performed. Manual testing remains necessary.

### Three-minute jury flow

| Time | Demo |
| --- | --- |
| 0:00–0:25 | Start in fixture mode. Point out the independent OneGov mark and explicit synthetic-source label; explain local gateways retain admission control. |
| 0:25–1:05 | Open Organisaties. Show four organisation boundaries, capacity and GreenPT EU status. Explain that RWU is reference work, not physical GPU usage. Trigger the optional route animation once; show chosen/excluded/refused records in the matrix. |
| 1:05–1:45 | Open Capaciteit. Filter on origin and execution mode, compare attempts with unique requests and show fair-share weights/reserved/served/borrowed work. Explain temporary borrowing is not financial settlement. |
| 1:45–2:15 | Open scenario comparison. Load the verified combined report directory and compare the three modes. Explain the recorded policy and code revision, the fairness/throughput trade-off and the simulation limitation. Never imply live savings. |
| 2:15–2:45 | Open Routering and Verrekening. Explain one allowed and one denied route, and distinguish estimated/reported usage and missing settlement. |
| 2:45–3:00 | Open Veiligheid. Show receipt, audit and PQ proof availability, distinguish unverified from verified and explain remaining integration work. |

If a genuine sanitised runtime snapshot is available, restart the dashboard using the runtime command and demonstrate only producer-reported evidence. Do not silently substitute fixture data.

## Inherited regression evidence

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
- The snapshot does not contain a measurement interval, comparable runs, complete workload accounting or an independent cost source. Those remain explicitly unavailable in the runtime snapshot; the optional report-backed offline comparison is separate. Token usage source and tariff version are displayed separately.
- Agent 2 must supply sanitised explanations/errors/identifiers, fresh UTC timestamps, status, source markers and the actual runtime origin. No prompt, response body or key belongs in any contract string.
- HELD is a future adapter, not connected. No provider connection, end-to-end scheduler integration, real hardware or real user data was tested on this branch.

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
