# Agent 1 worklog

**Status:** implemented and locally mock/simulator-tested; combined runtime integration and review remain pending.

- Branch: `hackathon/scheduler`
- Starting revision: `a8696101ffeba74c7d691ece448dc39360c573f3`
- Executed code revision: `3141166ff4871338838253005315163ee4e43cf1`
- Isolated clone: `/tmp/onegov-agent1.nOZ1fj` on MacBook Pro, via existing Git authentication. No other branch was checked out or modified. Worklog is a subsequent documentation-only commit; its own hash is deliberately not embedded in this file.
- Repository privacy verified using `gh repo view tijnski/onegov3-inferentie-netwerk --json isPrivate --jq .isPrivate`: `true`.

## Implemented changes

Only Agent 1 paths changed:

- `tooling/inferentienet/admission.py`: frozen contract dataclasses, pure validation/admission/selection.
- `tooling/inferentienet/model.py`: additive `FairShareConfig` and policy version; absolute per-site policy adapter.
- `tooling/inferentienet/router.py`: additive attributed planning snapshot, admission reason/borrowed metadata, fair-share route and CLI mode. Hard data policy before fair-share scoring. No forced placement bypass in fair-share.
- `tooling/inferentienet/simulate.py`: weighted offer interleaving and pure selection, separate offered/attempt/complete-settlement accounting, identical-input three-mode comparison and saved run metadata.
- `data/policy.yaml`, `data/schemas/policy.schema.json`: policy 0.2 with explicit validated fair-share settings; default routing remains coordinated.
- `tooling/tests/test_fairshare_admission.py`, `tooling/tests/test_fairshare_simulation.py`: 65 added tests (49 pure contract, 16 router/simulator).
- This worklog.

No gateway, runtime state, GreenPT, dashboard, shared contract, dependency, generated config, or original test edits. No merge or deployment.

### Decision rules and assumptions

1. Validate finite, non-negative snapshot/work quantities, positive work/weights/request bound, known organisation/tier/class, and reconciled outstanding reservations. Trusted auth and destination eligibility are checked before capacity scoring. Unknown classifications fail closed; bijzonder is owner-only even if the caller incorrectly sets policy_eligible=true. The router retains the starter's own/federation vertrouwelijk relation rule.
2. Hard cap on outstanding work; queue cap and per-attempt work cap. External reservations cannot exceed capacity minus local reserve; noncritical reservations cannot exceed capacity minus critical reserve. Bounds overlap; critical work is not extra capacity and never bypasses the external cap.
3. Prototype defaults (not measured or agreed production settings): 256 queued attempts, 1,200 reference-work units per attempt, local reserve floor 15%, critical reserve 10%, equal organisation weights 1.0, idle borrowing enabled, 900 s fairness window. The site-specific max_external_share may raise the local reserve above 15%. Ownerless synthetic sites have no local tenant reserve. These are conservative illustrative policy choices. No money-budget borrowing.
4. Allocate local protected entitlement to the owner; allocate the remaining shared portion by relative organisation weights. Admission charges served plus outstanding by origin. Protected local headroom remains usable despite prior service. An under-entitled member with known same/higher-tier demand is not a source of idle share. Other idle shares may be borrowed; if no under-entitled competitor has demand, use spare outstanding capacity instead of treating historical service as an additional hard cap.
5. For already admitted queued candidates, choose first eligible priority tier (kritiek, interactief, batch), then lowest (served + running/ambiguous reserved work) / org weight across tiers, then deadline, origin, request ID, attempt ID. Subtract accepted queued work from outstanding for dispatch ranking; never reserve twice. Returning demand gets the next eligible dispatch according to this ranking. Running work is not preempted. Expired/unregistered/unauthorized candidates are not selected.
6. At window rollover, clear only historical served work; carry outstanding reservations into the next window. On confirmed completion transfer the charge from reserved to served once in the current window. A dispatch snapshot's pending map must represent accepted queued work, not running or speculative work; admission may use additional known pending demand hints, but do not feed those into the dispatch subtraction. For dispatch pending must not exceed the corresponding reserved amount.
7. Simulation applies outstanding-style admission to the available work budget for each 15-minute slot. It interleaves original offers by tier and reference-work-weighted org order, and uses the pure dispatcher within each site's queue. A simulated chunk already started continues across slots before subsequent selection. Non-slot-aligned windows are approximated at slot boundaries. Simulated remaining work is not a live reservation; live running/unknown work retains its full reservation until confirmed terminal state.
8. The legacy planning snapshot has no per-origin attribution. Fair-share can interpret purely local aggregate background load conservatively as noncritical; unattributed external/background work is not silently assigned to an arbitrary tenant. Ownerless sites use an origin receiver label only in the synthetic adapter with no local reserve, after relation policy. The authoritative runtime requires exact attributed state from Agent 2. Legacy naive/coordinated placement semantics are retained.

## Observed verification

Execution environment: Python 3.14.6, pytest 9.0.3, PyYAML 6.0.3, jsonschema 4.26.0, openapi-spec-validator 0.9.0, ruff 0.15.1. Initial base-environment test run had 55 pass / 1 fail because openapi_spec_validator was missing. Created a separate virtualenv `/tmp/onegov-agent1.nOZ1fj-venv` with system packages and installed the already-declared dev dependency there; did not change pyproject or base environment. Initial script invocation lacked package import path; corrected using PYTHONPATH=. as shown.

Final checks on clean code revision 3141166 (from tooling/ with that venv Python):

| Command | Observed result / exit |
|---|---|
| `ruff check .` | All checks passed / 0 |
| `python -m pytest -q` | 121 passed in 37.53s / 0 (56 inherited + 65 new) |
| `python -m inferentienet.demand --check` | 3,466 rows, up to date / 0 |
| `python -m inferentienet.litellm_config --check` | Configs up to date / 0 |
| `python -m inferentienet.router --org gemeenten --data-class vertrouwelijk --task chat --load uvo-rc1=0.95` | Federatie to min-rc1 / 0 |
| Same router command plus `--mode fair-share` | Federatie to min-rc1, uvo-rc1 skipped for critical_reserve / 0 |
| `PYTHONPATH=. python examples/federation_demo.py` | Existing coordinated mock demo, incl. bijzonder refusal HTTP 403 / 0 |
| `python -m inferentienet.simulate --scenario drukke-dag --compare` | Three-mode CLI comparison / 0 |
| For each of werkdag, drukke-dag, storing-ministerie, piek-uitvoering, netcongestie: `python -m inferentienet.simulate --scenario SCENARIO --compare --out /tmp/onegov-agent1-results/SCENARIO --json` | All 5 commands / 0; 15 clean-code run manifests, byte-identical offered JSONL hashes per scenario |
| `git diff --check` | No whitespace errors / 0 |

Regression: extracted starting commit with `git archive a8696101ffeba74c7d691ece448dc39360c573f3` into an isolated directory; ran both existing modes on werkdag, drukke-dag, storing-ministerie. On 3141166 all inherited summary fields for all six runs matched exactly. No generated-file regeneration needed.

### Scenario comparison (simulation only)

Primary metric = on-time completed original reference work / ALL original offered reference work. Same manifest across each row. Default 300-ref-work chunk target, drain 32 slots, no random seed.

| Scenario | Chunks | Offered ref-work | Naive | Coordinated | Fair-share |
|---|---:|---:|---:|---:|---:|
| werkdag | 5,868 | 1,011,731.338 | 100.000% | 100.000% | 100.000% |
| drukke-dag | 7,936 | 1,628,977.642 | 53.281% | 51.710% | 49.977% |
| storing-ministerie | 5,868 | 1,011,731.338 | 99.189% | 98.987% | 95.771% |
| piek-uitvoering | 7,912 | 1,623,457.642 | 59.713% | 51.585% | 49.847% |
| netcongestie | 5,868 | 1,011,731.338 | 100.000% | 99.048% | 94.616% |

All chunks finished by end of these 15 drained runs (zero rejected/remaining); the separate admission-disabled test verifies remaining demand stays in the denominator even with many attempts and no completion. Fair-share normal-day weighted mean slot-relative delay 98.7 s vs naive 145.6 s/coordinated 131.6 s. Fair-share drukke-dag 6,877.1 s vs naive 1,273.2 s/coordinated 6,576.4 s; 3,239 fair-share chunks deferred at least once, 5,016 on time, 2,920 late. Fair-share protects hard capacity and external headroom by construction but has a real scheduling/SLO trade-off. In drukke-dag inherited placed-own-work SLO at min/uvo/prov is 100%/6.16%/100% fair-share vs 90.02%/17.38%/91.19% naive; this is not an all-offered owner SLO. Do not claim universal improvement. The fictitious GPU counts, reference work, tariffs and estimated energy are not physical measurements.

## Handoff to Agent 2

Import `AdmissionRequest, AdmissionSnapshot, AdmissionPolicy, AdmissionDecision, check_admission, select_next` from `inferentienet.admission`. Use the exact frozen field names. `world.policy.fair_share.admission_policy(capacity, world.policy.version, site)` builds the configured absolute bounds for the receiver. Capacity is a configured outstanding-reference-work bound, not a physical GPU count; GreenPT money budget is separate.

Under the receiving lock, build exact org/tier maps, authoritative auth and policy flags, current UTC Unix seconds and window start; check and register/reserve atomically. Duplicate attempts must not reserve or execute again; runtime may return existing authorized state. For selection, supply only accepted queued candidates with registered attempt IDs in seen_attempt_ids; pending_by_org_tier is accepted queued work, reserved_by_org_tier includes queued/running/unknown. Remove expired unstarted reservations explicitly; select_next itself makes no changes. Mark selected attempt running under the same lock, release lock before I/O, keep unknown/running reserved until reconciliation. Do not reset outstanding on window rollover. See decision rules above.

Router's `SiteSnapshot` added fields are optional for backwards compatibility. For fair-share peer planning, publish honest capacity/attributed maps and keep aggregate external and total work consistent. The pure receiver seam is authoritative even when a planner selected a site. Do not change data classification, allow critical self-assignment, or treat synthetic external site as a verified GreenPT provider. No live call, locking, concurrency or provider budgets tested on this branch. Combined validation belongs to integrator.

## Handoff to Agent 4

- Reproduce at the code revision above from tooling/ with `python -m inferentienet.simulate --scenario SCENARIO --compare --out OUTPUT --json`. Files: `offered-MODE.jsonl`, `attempts-MODE.jsonl`, `summary-MODE.json`, `manifest-MODE.json`, `decisions-MODE.csv`, `sites-MODE.csv`, `ledger-MODE.csv`, `completed-ledger-MODE.csv`. Local actual run artifacts are under `/tmp/onegov-agent1-results/` on the MacBook (temporary, not committed; evaluator owns evidence paths).
- `SimResult.offered` is an immutable tuple of original chunk rows; workload_id is the stable original chunk ID (parent workload remains in legacy Record.workload_id). Positive offered work is fixed using default model of resolved model class and original tokens before routing, rule default-model-reference-work-v1. UTC deadline is null because the slots are relative, and tier-specific slot-delay norms are in the manifest.
- `SimResult.attempts` is append-only with globally monotonic event_sequence. Deferred route attempt is rejected with a stable reason and no selected provider (null); next retry has a new attempt_id but unchanged logical request/workload ID. Queued and running do not imply completion. Completed observations report cumulative original work, on_time from slot-relative delay, completed_at null because no absolute simulation date. No partial useful completion credit before whole chunk finishes.
- `summary["evaluation"]["totals"]` and `["by_org_tier"]` expose original offered ref-work, on-time numerator, primary_on_time_share and seven mutually exclusive buckets with ref_work + chunks. Legacy within_norm_share and ledger/settlement are placement-denominator and placement-settlement views. New completed-ledger / completed_settlement are completion-based simulated settlement. Keep them distinct. The exported summary preserves inherited fields.
- Run manifest captures execution revision, UTC start, dirty-source flag, hashes of input files and effective world, policy, seed, runtime, units, exact command and artifacts. No claim of real TTFT, measured GPU hours, real cost or physical GPU savings. Use this branch's observed evidence only until the combined commit is independently rerun. Do not report the prototype parameters as production governance decisions.

## Remaining dependencies / limitations

- Combined runtime lock/idempotency/timeout/budget/snapshot tests, GreenPT EU live smoke, dashboard and evidence integration remain unverified here. No hardware experiments.
- Simulator is a slot-based reference-work model, not continuous batching or a physical inference-engine scheduler. The hard fairness/priority bounds intentionally can increase deferrals and reduce on-time original work. Strict cross-tier fairness is not promised.
- Hosted CI account blocker documented at starting revision; Python 3.11 hosted job was not run or certified by Agent 1. Local tests on Python 3.14.6 passed. No changes requested to shared contracts or generated configs.

## Follow-up hardening and cross-agent seam review (9 Dec 2026)

**Executed scheduler code revision:** a192d4e5c99a1e9cad73329fd6356cf2989c7415. This supersedes 3141166 for code qualification; previous scenario numbers above belong to their original revision until a fresh scenario export is verified.

### Fixes

A second review reproduced five failing regression tests on the previous code. The revised pure implementation now:

- Accounts for the sum of all existing over-entitlement charges when lending from the remaining shared idle pool in the presence of under-entitled same/higher-tier demand. Multiple borrowers cannot independently claim the same available idle shares. Existing reservations are not revoked. When no under-entitled competitor has known demand, spare capacity remains usable within hard bounds.
- Checks requested work against remaining total, external and noncritical headroom rather than rounded used-plus-requested, so even positive sub-ULP work cannot pass an exactly exhausted bound.
- Checks that a dispatch candidate fits the accepted queued work for its origin/tier as well as its reservation. An erroneously supplied running attempt with no corresponding queued work is excluded. Aggregate maps alone cannot authenticate individual queued IDs when other attempts in the same org/tier exist; the runtime must still pass only its actual queued registry.
- Clarifies that dispatch pending maps contain accepted queued work, while admission may use trusted additional demand hints. No frozen contract or cross-owner files changed.

### Observed tests

- Before fixes: five added focused tests failed, reproducing the issues.
- After fixes: `python -m pytest -q tests/test_fairshare_admission.py`: **54 passed**, exit 0.
- `ruff check tooling`: all checks passed, exit 0.
- On clean code revision a192d4e, from tooling/ with the existing isolated Python 3.14.6 environment: `python -m pytest -q`: **126 passed in 45.53s**, exit 0 (56 inherited + 70 agent-specific).
- The separate five-scenario CLI export/recomparison was submitted for Desktop Commander user review after an app safety block; approval/results were not observed at documentation time. The three-scenario reconciliation/determinism checks in the 126-test suite did pass. Do not assign new run evidence to the old exported files.

### Disposable compatibility review (not a Git merge or combined release qualification)

Read-only fetched Agent 2 branch at c0464df and Agent 4 branch at ce12e01. Archived their owned source/tests into temporary non-Git copies of the scheduler tree; no edits to either agent's branch. No live provider calls.

1. With the earlier scheduler commit, Agent 2's original `test_real_agent1_seam_if_integrated` executed successfully: 1 passed.
2. With a192d4e, a separate disposable source overlay at `/tmp/onegov-agent1-real-seam.GSOTow` used the actual admission module in place of the explicit test double in Agent 2's runtime test module, and switched its cluster fixture from coordinated to fair-share. Then `python -m pytest -q tests/test_runtime_admission.py tests/test_greenpt_backend.py`: **27 passed in 4.45s**, exit 0. GreenPT tests still use a fake transport, not real live inference.
3. In that overlay, `python -m pytest -q tests/test_evaluation_contract.py`: **17 passed in 0.06s**, exit 0. This verifies evaluator contract tests, not a fresh native-attempt end-to-end evaluation report.

### Specific integration requests

**Agent 2 / integrator:** `StrictGateway.status()` currently exports only aggregate load and its `site_snapshot()` drops per-origin attribution. For fair-share, an aggregate snapshot with nonzero unattributed external load deliberately fails closed; this can suppress a viable busy peer even when its authoritative receiver has headroom. Add exact, validated reserved/served/pending org-tier maps, queued count and timing/window metadata to the planning snapshot, with appropriate access controls. Missing or stale attribution must not be invented. Wire the configured `world.policy.fair_share.admission_policy(capacity, world.policy.version, site)` into the existing per-site policy injection seam, and consistently label the selected policy version rather than mixing scheduler 0.2 with runtime-demo-0.1. Preserve separately configured cloud money/reference-work limits. These changes are outside Agent 1 ownership and are not made here.

**Agent 4 / integrator:** the current evaluator adapter reconstructs one final observation per legacy Record. The scheduler now exports native cumulative observations in `SimResult.attempts` and immutable offered rows in `SimResult.offered`; use those observations in the final evaluator instead of silently reconstructing a retry history. Keep its original request-count sidecar and compare original manifest IDs and quantities. A deferred attempt is rejected but the logical offered workload may remain pending; use the final remaining outcome to distinguish unresolved demand from final refusal. No evaluator source changes are made here.

Final combined validation, production configuration and real GreenPT remain integrator/Agent 2 tasks. No merges, provider spend, or visibility changes.

### Follow-up scenario export: completed after RDC approval

All five previously pending CLI comparison commands completed with exit 0. Evidence was generated on clean revision `129b5a584c5c123446b10728ef9568a85baccca0` (only the worklog differs from executed code revision a192d4e). The initial verification script expected a192d4e and therefore stopped on the changed documentation commit hash; it was corrected to check the actual manifest revision. Subsequent read-only verification passed: 15/15 clean-revision manifests, identical offered JSONL SHA-256 per scenario across modes, and exact equality of all 10 prior naive/coordinated summaries.

| Scenario | Naive | Coordinated | Fair-share (hardened) |
|---|---:|---:|---:|
| werkdag | 100.000% | 100.000% | 100.000% |
| drukke-dag | 53.281% | 51.710% | 49.977% |
| storing-ministerie | 99.189% | 98.987% | 97.095% |
| piek-uitvoering | 59.713% | 51.585% | 49.847% |
| netcongestie | 100.000% | 99.048% | 94.616% |

In storing-ministerie, fair-share improves from 95.771% at 3141166 to 97.095% after hardening (5,738 on-time chunks, 130 late, 386 deferred at least once, mean slot-relative delay 103.6 s). Other scenarios retain their earlier reported metrics. No remaining chunks at the end of these drained runs. All metrics are simulated, and fair-share still has lower on-time shares than the existing modes in stressed scenarios.

Actual local exports: `/tmp/onegov-agent1-review-results/<scenario>/` on MacBook, including manifests, offered/attempt JSONL, CSV and summary files; not committed because evaluation evidence is Agent 4 ownership. Reproduce from tooling/ with the previously documented `python -m inferentienet.simulate --scenario SCENARIO --compare --out OUTPUT --json`. No source code change in this evidence update, no merge or provider spend.

## Independent lifecycle stress qualification and native evaluation review (9 Dec 2026)

Executed test revision: `dd20013ce5e23187061d3c1f59111f4796323fd3`. This adds only `tooling/tests/test_fairshare_state_machine.py`; no scheduler production code, policy defaults or shared contract changes. The scheduler source and policy files were compared against integration branch `0efdea1` and were identical. The integrator's separate recorded combined qualification at `ae835c1ea2da00fd853b18f494ed64e673b9b638` reports 225 Python tests and 17 trust tests passing. Those combined results are the integrator's observations, not a rerun by Agent 1.

### Deterministic stress tests

- Eight fixed RNG seeds, 500 transitions each (4,000 state-machine steps), varying integer work, four organisation weights, priority, authorization, classification, deadlines, duplicate attempts, borrow_idle, cancellation, completion, ambiguity, capacity changes and fairness-window rollover. Check admissions against independent integer hard/local/critical bounds and dispatch against an exact rational weighted-charge oracle. Rejected requests and dispatch do not mutate inputs. Running/unknown reservations survive window rollover and ambiguous outcomes in the harness.
- Dedicated capacity-shrink test: existing 48 units reserved when capacity falls to 32; a new request is denied, the already-admitted critical job remains dispatchable, and running/unknown work is retained.
- Saturated same-tier dispatch test: four organisations with weights 1:2:3:4, 320 queued fixture attempts with unequal work sizes, 120 dispatches, up to three outstanding running jobs. Exact rational comparison verifies normalized service-charge spread remains at most the largest normalized job quantum while every organisation remains backlogged. Transferring running charge to served charge does not change it.
- This is a deterministic model-based harness, not a live runtime, concurrent locking or a proof for all possible floating-point inputs.

Observed commands on isolated MacBook clone (Python 3.14.6 environment):
- `python -m pytest -q tests/test_fairshare_state_machine.py`: **10 passed in 0.36s**.
- `ruff check .` from tooling/: all checks passed.
- `python -m pytest -q` from tooling/: **136 passed in 33.65s**, exit 0.
- `git diff --cached --check`: passed.

### Native attempt export compatibility and outstanding evaluation issue

Loaded the unmodified evaluator from integration `0efdea1` into a disposable temporary directory, read all 15 native JSONL exports from `/tmp/onegov-agent1-review-results/` (generated on clean `129b5a5`), and ran `evaluate(offered, attempts, provider_owners=owners)` with no request-count sidecar. All 15 runs evaluated successfully: original work, original chunk count, primary on-time share and all seven mutually exclusive outcome bucket counts and work amounts agree with the native simulator summary (floating-point comparison tolerance 1e-10 relative). No new benchmark executed and no request-count reconciliation claimed in this particular check. For drukke-dag fair-share: 7,936 original chunks, 69,489 cumulative event observations, 53,617 distinct attempts; retries are not new original demand.

Concrete follow-up for Agent 4/integrator: a real exported deferred route attempt for `uitvoering-0800-vertrouwelijk-chat#1` has reason `critical_reserve` and state `rejected`, then the same original chunk completes in a later attempt. Using that original and only its first observation as a deliberately truncated pre-retry cutoff fixture, the current evaluator returns bucket `rejected`. Supplying the current `remaining_without_attempt` sidecar instead returns `inconsistent` because an observed attempt already exists. This demonstrates that native attempt records alone cannot identify original work that is still awaiting a retry at the cutoff. The legacy final-Record adapter does not have this specific ambiguity; all 15 drained runs have no remaining chunks.

Recommended adaptation: retain the native offered rows and complete native event history, plus authoritative final original-work remaining IDs from the simulator records (outcome `uitgesteld` without site, or accepted work not yet complete as applicable). Agent 4's evaluator should distinguish an original explicitly remaining after rejected pre-dispatch attempts from a definitively refused original, validate sidecar IDs and reject contradictions with terminal completion. Do not remove prior rejected attempts or manufacture queued reservations to encode pending demand. Keep request counts separately and rerun the truncated/no-drain fixture. This requires evaluator ownership/integrator agreement; no Agent 4 file has been changed here.

Agent 2 subsequently implemented attributed peer status and configured policy alignment in `ccb9d6b`, with real-scheduler tests and dashboard proof recorded at its branch `6246eec`. The earlier request for those fields is addressed by Agent 2's implementation; final combined qualification belongs to the integrator. GreenPT live remains unverified. No merges or external calls.
