# Agent 4 worklog

**Branch:** hackathon/evaluation-docs. **Scope:** evaluation, governance, README, demo, evidence and this worklog only. Own isolated clone (not another agent's worktree); clean starting checkout of origin/hackathon/evaluation-docs at a8696101ffeba74c7d691ece448dc39360c573f3. Upstream c81608da3e368592b72e409346fea0f96d481634 preserved. No merges/cherry-picks, source changes outside ownership, public deployment or Alkemio submission.

## Implemented

- ae58a695d465efddd09571fedaf1ef4d737f17c0: pure whole-chunk evaluator, runner that writes immutable offered manifest inside actual make_chunks invocation before routing, initial contract tests.
- 80ee24b789155c30e5b6216ab25bdc68afb38303: request-count reconciliation in outcome buckets, additional conflicting-timing regression, persisted evidence verifier. This is the executed final evaluator code commit; successfully pushed to this branch.
- README, EVALUATION, GOVERNANCE, EVIDENCE and DEMO distinguish inherited, implemented, simulated, tested, proposed and blocked items. Authoritative Dutch PDF text read via pdftotext and checked against CHALLENGE.md and docs/judging-criteria.md. All M/S/X/C IDs represented.
- Original starter output, per-run metadata and hashes under evidence/evaluation/baseline/. Final evaluator runs and verification under evidence/evaluation/scenarios/ and evidence/evaluation/*.log. Evidence is committed after the executed revision; find containing commit with git log -1 --format=%H -- evidence/evaluation/scenarios/comparison.json.

## Observed commands and results

9 Dec 2026, macOS ARM64, Python 3.14.7. Exact commands from repository root unless cd tooling is indicated. All listed completed exit 0. No claim that remote CI ran.

~~~bash
git clone --single-branch --branch hackathon/evaluation-docs https://github.com/tijnski/onegov3-inferentie-netwerk.git <isolated-clone>
git status --short
git log -5 --oneline
git branch -avv
cd tooling
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
.venv/bin/python examples/federation_demo.py
# For each s = werkdag, drukke-dag, storing-ministerie, m = naive, coordinated:
.venv/bin/python -m inferentienet.simulate --scenario "$s" --mode "$m" --out "../evidence/evaluation/baseline/$s/$m"
cd ..
# After code commit 80ee24b:
tooling/.venv/bin/python submissions/fairshare/evaluation/run_scenarios.py --scenario all --mode all --out evidence/evaluation/scenarios
tooling/.venv/bin/python submissions/fairshare/evaluation/verify_reports.py evidence/evaluation/scenarios
cd tooling
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
cd ..
tooling/.venv/bin/python -m ruff check --config tooling/pyproject.toml submissions/fairshare/evaluation
git push origin HEAD:refs/heads/hackathon/evaluation-docs
gh repo view tijnski/onegov3-inferentie-netwerk --json visibility -q .visibility
~~~

Baseline at a869610: 56 passed (14.80s); Ruff passed; scripted mock federation demo passed; six simulator CLI runs exit 0. Output and hashes in [baseline record](../evidence/evaluation/baseline/baseline.json). Local checkout/cache paths redacted from install output, no prompt or response bodies retained.

Final evaluator code at 80ee24b: **73 passed (15.24s)**, including 17 synthetic evaluation tests. Ruff passed for tooling and evaluation directory. Six evaluated reports rechecked from stored original-work and attempt observations with matching manifest, request-count and input hashes. Fair-share attempt explicitly rejected by inherited router as unknown mode for all three scenarios, no score. Snapshot JSON Schema Draft 2020-12 + synthetic fixture validated locally using jsonschema with FormatChecker; fixture=true, not endpoint evidence. See [fixture-check log](../evidence/evaluation/snapshot-fixture-check.log), [final tests](../evidence/evaluation/final-pytest.log), [comparison](../evidence/evaluation/scenarios/comparison.json), [verification](../evidence/evaluation/verify-reports.log).

| Scenario | Naive all-offered on-time share | Coordinated | Fair-share |
|---|---:|---:|---|
| werkdag | 100.00% | 100.00% | not available |
| drukke-dag | 53.28% | 51.71% | not available |
| storing-ministerie | 99.19% | 98.99% | not available |

All chunks finished in these runs; failures/refusals/unknowns/duplicates covered by explicit synthetic tests, not actual benchmark events. Actual reservation, token usage, actual costs, settled costs, hardware GPU count, TTFT and energy unavailable. Placement ledger is fictional, not invoice. Hosted Actions initial account billing/spending restriction recorded in evidence/bootstrap/BASELINE.md; no billing change.

## Integration requests and handoff

1. **Agent 1 / integrator:** evaluator is intentionally independent of router edits. Current adapter captures actual pre-routing chunks using make_chunks and reads inherited final Record rows. It expects stable original chunk_id, origin, tier, data class and slot; default-model work fixed before routing. If new simulator produces native offered/attempt observations (or multiple final records per chunk), review its exact IDs and adapt to the frozen contract instead of duplicating/reconstructing events. The adapter fails closed on unrecognised records, missing pre-route capture or conflicting mode input. Preserve request count sidecar, slot norm, distinction between placement and full completion, and explicitly report pending/unknown. Provide native events, final reserved/queued/running/completed/failed/rejected/cancelled/unknown states and reason codes where actually available. Inherited refusal has only a coarse no-eligible-provider reason; no accurate per-attempt runtime history or reservation record exists. Do not equate simulator final-state IDs with HTTP attempts.
2. **Agent 2 / integrator:** supply the sanitised real GreenPT EU record per backend contract on a named executed commit (exact pinned model, base URL, execution mode, IDs, state, usage/source, pricing/tariff version, elapsed/clock, policy version). Preserve unknown usage and costs as null. No live call performed here, no spend, no secrets. Confirm local-only denial and no region fallback with focused tests. See [review checklist](../docs/team/EVIDENCE.md#greenpt-live-evidence-separate-not-available). Do not use the simulated eu-cloud as evidence of GreenPT.
3. **Agent 3 / integrator:** fixture schema validates; verify actual runtime snapshot on combined revision, distinguish fixture=true from real mock execution, unknown/stale data from zero.
4. **Integrator:** merge only under own authority. Install/run all tests including agent tests on one combined revision; run all modes with identical demand/model/policy/capacity/tariffs. Compare input hashes and execute verifier. Update evidence links with actual combined commit; no combined functionality asserted today. Resolve sensitive-data mapping with owner/jurist; any tighter variant is separately versioned and applied to every mode. Govern lawful data use before pilot.
5. **User/team:** repository visibility checked PRIVATE; M5 requires a public repository and Alkemio submission, which are deliberately not performed. No legal agreements, actual settlement, real GPU saving, combined demo or pitch-deck publication confirmed.

No shared contract or other agent source files modified. The new evaluation schema is owned by agent 4; no alternate shared enum introduced. Current measured result is a reproducible baseline, not a claim that fair-share beats coordinated routing.
