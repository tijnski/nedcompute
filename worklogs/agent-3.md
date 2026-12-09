# Agent 3 worklog

Status: implemented and locally contract-/browser-tested. Ready for integrator review; agent 2 integration remains pending. No merges or publication performed.

## Scope and implementation

- Isolated clone from origin/hackathon/dashboard, starting at a869610; remote branches inspected and clean worktree confirmed. Only submissions/fairshare/dashboard/** and this worklog are edited.
- Read AGENTS.md, prompts/03_dashboard.md, ARCHITECTURE.md, CHALLENGE.md, OWNERSHIP.md, INTEGRATION.md, contract README, snapshot schema and fixture; data/network.yaml supplies gateway ports.
- server.py: standard-library loopback read-only static server and fixed snapshot GET proxy. Direct fixture load, shared v0.1.0 validation, bounded response size and timeout, no redirects, no fallback; strict fields; runtime must specify origin.
- index.html, style.css, app.js: responsive Dutch jury view with organisation boundaries, GreenPT EU, per-decision local/federated/cloud routes and reasons, reference work capacity/load, lifecycle attempts and separate unique visible requests, shares/borrowed work, tokens/cost/tariff provenance, error and freshness labels. Keyboard skip link, focus styles, scrollable tables, textContent for untrusted strings.
- README.md: exact commands, interpretation, evidence and known limitations.
- test_dashboard.py and evidence/: real Chromium screenshots and observed test log. Browser test dependencies are isolated outside the repository; production server uses stdlib only.

## Observed verification

Test command from submissions/fairshare/dashboard:
PYTHONDONTWRITEBYTECODE=1 /tmp/onegov-agent3-browser-24Ni5s/bin/python -u test_dashboard.py

Chromium 158.0.8127.108 on MacBook, 1440x1100 desktop and 390x844 mobile. All checks passed on final test run (see evidence/test-results.txt). Independently validated fixture with Draft202012Validator + FormatChecker. Exact required fixture command launched on 8033 and config/snapshot GET verified; stopped after smoke. Actual screenshots saved; inspected desktop, mobile organisation cards and route decisions visually.

Tested: fixture label and historical freshness; mock runtime and live-shaped synthetic contract response, no real provider call; keyboard skip/refresh/navigation; mobile width and table overflow; null, empty, missing required field; stale data; markup rendered as text; unexpected prompt key refused; runtime fixture refused; 503 retaining marked stale data; unreachable runtime with no prior data; no uncaught browser errors; missing/invalid runtime origin rejected; only fixed snapshot GET forwarded and POST/other file access denied.

## Contract boundaries and handoff

The contract does not include comparable scenario results, interval, complete offered/remaining workload, lender counterparties, own-service impact, settlement or a separate cost-source field. The dashboard labels these unavailable; no schema edits or invented numbers. For future extension the integrator should coordinate any comparable evaluation feed, including workload/policy/tariff/capacity identity and denominator. Do not equate reference work to measured GPU utilisation or TTFT.

Agent 2: provide schema 0.1.0 GET /demo/v1/snapshot at a documented gateway origin. Example from network.yaml: http://127.0.0.1:8101 (not verified as actual runtime endpoint). For fixture-free runtime set fixture=false and supply real UTC generated_at, stale_after_s, provider timestamps, per-attempt mock/live and measurement/usage sources. Ensure all free-text strings are sanitised metadata only. The dashboard performs no actual routing, budget settlement or provider calls. Combined runtime and scheduler validation, and any actual GreenPT EU smoke test, are pending.

Start commands and evidence links are in submissions/fairshare/dashboard/README.md. Branch: hackathon/dashboard. Review the resulting commit and evidence on that branch; no cross-branch merge or publication authorised.

## Follow-up hardening and jury usability

- Starting revision 8a121b1: clean isolated dashboard checkout; remote agent 2 still at bootstrap a869610 and ports 8101–8104 unreachable at the start of this follow-up. Agent 4 had pushed evaluator code at 80ee24b, but no persisted comparison reports on that revision. No other branch was merged or edited.
- Added decision matrix (per-origin, grouped by explicit provider owner, deduplicated exclusions within each decision/destination group), persistent snapshot source/freshness label and snapshot age, and read-only origin/mode filters for request, route and usage details. Unreported destinations are not assumed forbidden; global record counts remain unchanged. Live-shaped producer claims are labelled as reported, not independently verified. Tiny nonzero costs are not rounded to zero.
- Hardened loopback Host validation, duplicate JSON key handling, UTC syntax, invalid Unicode, browser-safe numeric range, redirect and malformed upstream response handling. Valid integral JSON floats are accepted for integer schema fields. The upstream socket timeout is an inactivity timeout, not a hard wall-clock budget for a trickle response.
- Added real Chromium checks for matrix, filters, persistent provenance at 320px, duplicate-key/NaN/malformed JSON, invalid time/Unicode/unsafe integer, foreign Host and redirects, automatic recovery and stale transitions, and upstream inactivity timeout. Final full suite passed; see evidence/test-results.txt. Refreshed screenshots and added fixture-route-matrix.png; inspected matrix and 390px mobile screenshots.
- No changes to the shared contract. Evaluation comparison and actual gateway/GreenPT integration still require confirmed producer evidence; no simulated contract response is claimed as a real provider call.
