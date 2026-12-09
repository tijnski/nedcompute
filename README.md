# OneGov Inference Network | Fair capacity sharing

**Private hackathon integration, 9 December 2026.** The combined development branch includes the fair-share scheduler, strict mock runtime with GreenPT EU adapter, dashboard, evaluation, and standalone distributed-trust and hybrid post-quantum modules. All organisations, demand, capacities, model coefficients and simulation tariffs are fictitious.

## Current combined qualification (read first for the techscan)

Executed code revision `ae835c1ea2da00fd853b18f494ed64e673b9b638`: **225 tooling tests and 17 trust tests passed locally, no skips; nine simulation reports verified; actual mock runtime connected to the dashboard in Chromium**. The planner and receiver use policy 0.2 and attributed capacity metadata. See [combined evidence, commands and limitations](evidence/integration/ae835c1/README.md), [comparison JSON](evidence/integration/ae835c1/scenarios/comparison.json) and [browser preflight](evidence/integration/ae835c1/browser/preflight.log).

| Scenario | Naive | Coordinated | Fair-share |
|---|---:|---:|---:|
| werkdag | 100.00% | 100.00% | 100.00% |
| drukke-dag | 53.28% | 51.71% | 49.98% |
| storing-ministerie | 99.19% | 98.99% | 97.10% |

All-offered on-time reference work, same-input policy 0.2 comparisons. These are simulation metrics, not physical GPU savings. Fair-share protects capacity at a cost under peak demand. The evaluator's full native attempt-history reconciliation remains pending.

- [Strict runtime and GreenPT EU adapter](submissions/fairshare/runtime/README.md): implemented, mock/transport-double tested; real provider inference not verified. Local policy defaults are now aligned with `data/policy.yaml` in the combined revision.
- [Dashboard](submissions/fairshare/dashboard/README.md): implemented and exercised against actual strict mock gateways.
- [Distributed trust](submissions/fairshare/trust/README.md) and [post-quantum module](submissions/fairshare/post_quantum/README.md): standalone synthetic tests passed on combined checkout, not yet enforced in gateway transport or live settlement.
- Hosted CI remains blocked; Google Cloud runner registration pending access to the existing controller. Main remains unchanged while [integration PR #1](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1) is under review.

The remaining sections below preserve the earlier agent-4 baseline and design rationale. Their branch-specific status and policy-0.1 results refer to the historical evaluator revision, not the current combined qualification above.

## Problem and solution

Independent public organisations provision for their own peaks, leaving some accelerators idle while other organisations queue. Our design retains a gateway and decision authority at each organisation, sharing only policy-permitted whole inference tasks. A receiver must protect its own service and authorised critical work before lending unused capacity. GreenPT EU is a required **team** provider (optional in the official challenge); HELD is a future adapter, not connected.

The team combines the federated gateway and allocation approaches from the [official Dutch brief](resources/OneGov3_Challenge_Brief_Overheid_Inferentie_Netwerk.pdf). The existing router selects a task-appropriate model class, filters destinations by data policy and compatibility, then compares delay and cost. Proposed fair-share adds per-organisation weights, borrowing, bounded admission and priority-aware dispatch. The receiving gateway, rather than a central prompt broker, is authoritative. The planned read-only dashboard shows operational metadata only.

See the [architecture and design decisions](docs/team/ARCHITECTURE.md), [ownership](submissions/fairshare/OWNERSHIP.md) and [integration sequence](submissions/fairshare/INTEGRATION.md).

## What is inherited and what is new?

| Component | Origin and status on this branch |
|---|---|
| Four gateways, local and federated routing, explanations | Inherited; mock HTTP demo and original tests passed |
| Task/model selection, policy, naive/coordinated modes | Inherited; simulated and tested |
| Fifteen-minute day simulator and placement ledger | Inherited; six baseline runs succeeded |
| Offered-work reconciliation, report and evidence verification | **Team addition implemented and locally tested**; six evaluated reports, all originally offered work included |
| Governance, technical-scan evidence map, demo script | **Team addition documented**; pilot proposal, not a signed agreement |
| Weighted fair-share, runtime admission and borrowing | Separate agent 1 work; unavailable on the executed evaluation revision |
| Replaceable backend, GreenPT EU | Separate agent 2 work; no live evidence on this branch |
| Read-only snapshot dashboard | Separate agent 3 work; not integrated or tested here |
| Real GPUs, vLLM optimisation, HELD | Not evaluated / future work |

Executed baseline: `a8696101ffeba74c7d691ece448dc39360c573f3`. Executed evaluator: `80ee24b789155c30e5b6216ab25bdc68afb38303`. Evidence files are added in a later commit; see their own run manifests, not the code commit, for the execution record. No combined revision is qualified.

## Architecture and data boundaries

~~~mermaid
flowchart LR
  A["Origin application"] --> G["Origin gateway / policy / router"]
  G --> L["Own backend (mock on this branch)"]
  G --> R["Peer gateway / own admission"]
  R --> P["Peer backend (mock)"]
  G -. "Proposed EU adapter" .-> E["GreenPT EU"]
  G -. "Metadata only" .-> D["Proposed read-only dashboard"]
  R -. "Metadata only" .-> D
  G -. "Original demand + outcomes" .-> V["Implemented evaluator"]
~~~

The inherited gateway exposes internal `POST /v1/chat/completions`, federated `POST /federation/v1/chat/completions`, peer `GET /federation/v1/status` and decision `GET /decisions/<id>`. The planned runtime must recheck policy, register attempts and reserve under one receiving lock, then perform backend I/O outside that lock. A timeout is not proof of nonexecution. The contract-shaped snapshot fixture is not a real endpoint result.

| Consumer input | Provider input |
|---|---|
| Origin, effective data class, task, authorised tier, model class, estimated tokens, request/attempt identity | Supported models and data classes, published capacity/status, accepted workload, tariff, region and trust conditions |

See [routing criteria](docs/routing-criteria.md), [policy](data/policy.yaml), [network](data/network.yaml) and [router source](tooling/inferentienet/router.py). Rules are deterministic; an LLM does not make allocation decisions.

**One policy variant for all reported comparisons:** inherited policy 0.1, with `bijzonder` local-only; `vertrouwelijk` own or federated; `intern` and `openbaar` may use research/commercial with configured conditions. All inputs are synthetic. The challenge requires sensitive data to stay in its own organisation. Therefore the starter's `vertrouwelijk` mapping is not asserted as a lawful production policy: actual sensitive/confidential data would remain local pending legal/security review and an explicitly versioned stricter policy. A tighter variant requires a fresh comparison of all modes. Client-supplied headers are not production authentication.

## Reproduce the baseline and evaluation

Python 3.10+ per starter; tested with Python 3.14.7 on macOS ARM64. Start from a clean checkout of this branch. Commands executed with the project development dependencies (run from repository root unless noted):

~~~bash
cd tooling
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
.venv/bin/python examples/federation_demo.py
.venv/bin/python -m inferentienet.simulate --scenario drukke-dag --mode naive --out results/drukke-dag-naive
cd ..
tooling/.venv/bin/python submissions/fairshare/evaluation/run_scenarios.py --scenario all --mode all --out results/evaluation
tooling/.venv/bin/python submissions/fairshare/evaluation/verify_reports.py results/evaluation
tooling/.venv/bin/python -m ruff check --config tooling/pyproject.toml submissions/fairshare/evaluation
~~~

The direct simulator command was executed with an equivalent output path under evidence, for all three scenarios and both modes. The evaluator writes a real pre-routing manifest, source/input hashes, final observations, reports and a comparison index. It refuses to attach a revision claim to dirty tracked code. Output directory `results/` is ignored. The exact recorded commands, output paths and dependency versions are in the [baseline record](evidence/evaluation/baseline/baseline.json) and each [scenario run manifest](evidence/evaluation/scenarios/werkdag/naive/run.json).

**Observed:** 56 inherited tests; on the evaluator revision 73 tests (17 new synthetic contract tests), both Ruff scopes clean, six reports reconciled; fair-share explicitly unavailable. [Full local test output](evidence/evaluation/final-pytest.log) · [Verification](evidence/evaluation/verify-reports.log). Hosted CI had an account billing/spending restriction at bootstrap; see [bootstrap baseline](evidence/bootstrap/BASELINE.md) and [run annotation](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48269245943). No hosted CI success is asserted.

## Results: all originally offered work

Numerator: on-time completed original reference GPU-seconds, each original chunk at most once. Denominator: every original offered reference GPU-second, including refusals, failures, cancellations, unfinished and unknown work. Retrying never increases it. Reference work is fixed before routing. This differs from the starter's placement-based `within_norm_share`.

| Scenario | Offered ref GPU-seconds | Naive | Coordinated | Fair-share |
|---|---:|---:|---:|---|
| werkdag | 1,011,731.338 | 100.00% | 100.00% | not available |
| drukke-dag | 1,628,977.642 | 53.28% | 51.71% | not available |
| storing-ministerie | 1,011,731.338 | 99.19% | 98.99% | not available |

Naive is the starter's delay/cost-driven routing without coordinated protection, **not round-robin**. The baseline uses the same demand, policy, model catalogue, scenario and tariffs in both modes. Every chunk finished in these six runs; therefore the percentages agree, to rounding, with the original placement-based metric. Refusal, remaining work, unknown results and duplicates are separately tested with explicit synthetic fixtures, not presented as benchmark results.

On drukke-dag, coordinated routing improves the interactive on-time shares for the ministry (89.63% to 100%), province (91.28% to 100%) and municipalities (96.90% to 100%) but reduces the executive organisation's interactive share (30.78% to 26.04%). These are original users' outcomes including remote executions. They expose the trade-off; no fairness improvement from a new scheduler is claimed.

[Comparison JSON](evidence/evaluation/scenarios/comparison.json) · [Naive busy-day report](evidence/evaluation/scenarios/drukke-dag/naive/report.json) · [Coordinated busy-day report](evidence/evaluation/scenarios/drukke-dag/coordinated/report.json) · [Evaluation method and limits](docs/team/EVALUATION.md).

## GreenPT EU: separate live evidence required

**Status on this branch: not live-verified, integration not available.** The simulated `eu-cloud` site is not GreenPT. The event lists GreenPT as optional; our team makes it a required provider.

| Configuration | Requirement (not a claim of existing runtime flags) |
|---|---|
| Provider ID / base URL | greenpt-eu / https://api.eu.greenpt.ai/v1 |
| Model | Exact ID returned by GET /models relative to this EU base; not selected/verified here |
| Secret | GREENPT_API_KEY in server environment only; never in frontend, repository or evidence |
| Input | Explicit public/synthetic profile only; no local-only work |
| Budget | Fixed EUR sub-budget per gateway; sum within allocated account budget; reserve worst-case cost before I/O |
| Failure | No automatic EU-to-US or mock fallback; ambiguous response remains unknown |
| Telemetry | Request/attempt, configured/returned model, provider-reported usage if available, elapsed time, cost source; unknown is null |

Agent 2 coordinates the single bounded real smoke test. No live call, credit purchase or key disclosure occurred in evaluation. Actual provider usage, tariffs, physical GPU inventory and energy remain unknown. See the [provider contract](submissions/fairshare/contracts/backend.md) and [starter GreenPT guidance](docs/integrations/greenpt-api.md). Runtime configuration/start commands will be linked after testing on the integrated revision.

## Governance, settlement and limits

The proposed legal vehicle is a pilot cooperation covenant with a service-level and accession agreement; see [governance](docs/team/GOVERNANCE.md). The origin classifies and authorises; each receiver controls local capacity and final admission; a joint governance board versions weights, tariffs and incident rules. The starter's fictional ledger records **placement estimates**, not actual incurred or settled costs. A proposed execution-based model retains each attempt's costs separately from unique useful completion. Actual settlement is unavailable here.

The simulator is a 15-minute fluid model. Its delay is relative to the end of the arrival slot, not time-to-first-token. It cannot prove real batching, utilisation, energy use or physical GPU savings. Four logical organisations on one laptop do not establish production isolation. See [evaluation](docs/team/EVALUATION.md) and [three-minute demo](docs/team/DEMO.md).

## Criteria and evidence

The [Dutch brief](resources/OneGov3_Challenge_Brief_Overheid_Inferentie_Netwerk.pdf) is authoritative; criterion IDs are the starter's navigation IDs from [judging-criteria.md](docs/judging-criteria.md). The [complete criterion → implementation → check → evidence matrix](docs/team/EVIDENCE.md) includes M1–M5, S1–S3, X1–X4 and C1–C3; it distinguishes inherited mock evidence, team implementation, proposals and absent integrations.

| Requirement | Current evidence |
|---|---|
| M1 local and cross-organisation routing | [Actual inherited mock demo](evidence/evaluation/baseline/federation-demo.log) |
| M2 transparent criteria and inputs | [Policy](data/policy.yaml), [router](tooling/inferentienet/router.py), [demo](evidence/evaluation/baseline/federation-demo.log) |
| M3 named legal vehicle | [Pilot proposal](docs/team/GOVERNANCE.md), not legal approval |
| M4 priority and two-sided settlement | [Placement ledger example](evidence/evaluation/baseline/drukke-dag/coordinated/ledger.csv), [evaluation](docs/team/EVALUATION.md), [proposed rules](docs/team/GOVERNANCE.md) |
| M5 open source/readable explanation | Licences and attribution present; **public accessibility blocked** by private-development instruction |

## Attribution, licensing and release

Based on [GovTechNL and contributors' OneGov starter](https://github.com/govtechnl/onegov3-inferentie-netwerk/tree/c81608da3e368592b72e409346fea0f96d481634), upstream commit `c81608da3e368592b72e409346fea0f96d481634`. Preserve its history and [original README](docs/upstream/README.md). Code Apache-2.0 ([LICENSE](LICENSE)); data/documentation CC BY 4.0 ([LICENSE-DATA](LICENSE-DATA)). Team changes are identified above; no endorsement by challenge owners is claimed.

Official deadline: **10 December 2026, 14:00 Europe/Amsterdam**, Alkemio, public repository and max. 3-minute pitch/10-slide deck. [EVENT.md](EVENT.md). This development repository remains private by user instruction; M5 and final submission are not complete. Public release, pitch deck and actual Alkemio submission require a later explicit team decision. [Agent 4 handoff](worklogs/agent-4.md).
