# Seven-agent combined integration qualification

Executed clean source revision: `8afb969420f90b85da1758773d6401cbebb35e75`, 9 December 2026, macOS ARM64. This is a local qualification record, not a hosted CI run.

## Observed results

- `ruff check .` from `tooling`: all checks passed.
- `PYTHONPATH=$PWD/tooling:$PWD ONEGOV_DASHBOARD_BROWSER_PYTHON=/tmp/onegov-agent3-browser-24Ni5s/bin/python python -m pytest tooling/tests -q --tb=short -p no:cacheprovider`: **233 passed in 46.38s; no skips**. Includes the real scheduler/runtime/dashboard browser integration test. The initial combined run found a test import-path error for the dashboard's sibling evaluation module; commit `90ffb8b` fixed the test loader, followed by a successful complete rerun.
- `python3 -m unittest discover -s submissions/fairshare/trust/tests -q`: **22 tests passed in 6.691s**.
- `python -m inferentienet.demand --check`: 3466 rows up to date; `python -m inferentienet.litellm_config --check`: configs up to date.
- `python submissions/fairshare/evaluation/run_scenarios.py --scenario all --mode all --out /tmp/onegov-integration-8afb969-scenarios`, followed by `python submissions/fairshare/evaluation/verify_reports.py /tmp/onegov-integration-8afb969-scenarios`: nine evaluated reports verified, exit 0. [Comparison](scenarios/comparison.json). Evaluator still reconstructs final observations rather than the entire native attempt history.
- Four separate Chromium suites passed on revision `fde8b85fc69e4dc631f7283499a4440ba8124432`: `test_government_ui.py`, `test_dashboard.py`, `test_evaluation_view.py` (loaded the nine verified reports from `ae835c1`), `test_runtime_preflight.py` (actual four-gateway strict mock runtime with source revision `fde8b85`, 3 completions and 1 denied sensitive peer request). Screenshots in [browser-fde8b85](browser-fde8b85) were copied from that isolated run, not represented as a later source revision. The subsequent test import fix and evidence-only GreenPT merge do not modify UI source. These checks do not constitute a full accessibility conformance audit.

## Merge resolutions

Retained the runtime agent's stricter peer-attribution and policy-version validation, reconciled government UI presentation with the validated dynamic evaluation feed, removed static numeric fallback, and preserved earlier evidence. Agent 7 UI evidence at its own branch remains historical. This checkout includes the seven workstreams; later agent commits require separate review.

## Live provider and trust limitations

Agent 2 recorded authenticated EU model discovery and a bounded real inference attempt at `0efdea1945a688e505b1151e8f624078c19fd634`: HTTP 402, no successful generation, no automatic retry or fallback. See [sanitised evidence](../../../submissions/fairshare/runtime/evidence/424edb91-d8b7-4479-895d-43590949159f.json). Provider usage/cost remain unknown; no extra inference or credit purchase by the integrator. Trust, semantic audit, and hybrid PQ modules are tested but not enforced end-to-end by the gateways. No physical GPU savings, production readiness, or official government endorsement claimed.

## Google Cloud CI

Mac mini SSH restored by reconnecting the MacBook's existing Tailscale client. Existing autoscaler and Google Compute API reachable. Both regional pools had zero instances; global max_runners remains 1. A read-only scope preflight for OneGov failed (GitHub App installation access-token request HTTP 422); the current GitHub CLI user credential could not list app installations (HTTP 403). Existing controller, repo allowlist, VM limits, billing and HELD runners left unchanged. OneGov must be added to the existing GitHub App installation before enabling a dedicated trusted-branch CI workflow. No cloud runner started or additional cloud spending incurred.
