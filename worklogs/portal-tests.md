# Portal integration regression handoff

Base: `69ae63f90f9913ba39a94518ae408ff47bc1d5f4`.
Branch: `hackathon/portal-tests-20261209`.
Worktree: `/Users/tijnhoorneman/Developer/onegov3-portal-tests-20261209`.

## Changes

- `tooling/tests/test_portal_capabilities.py` independently checks discovery and HTTP availability for the ordinary, market, confidential-audit and combined profiles, including absent and invalid sources. Source JSON stays unchanged. Caller mutation cannot replace frozen source data or desynchronise discovery, API and detail pages. Separate recorded timestamps and the largest contract-safe integer timestamp are checked.
- `test_dashboard.py` exercises capability-dependent navigation and actual response values in the main profile, settlement and audit cards. Unequal timestamps/heights, a settled job and an outstanding reservation distinguish the two summaries and their meanings. Runtime ageing and refresh leave recorded timestamps unchanged. A controlled HTTP 503 clears market values, preserves the audit source and recovers on refresh. Live configuration without a completed provider response remains distinct from reported live completion. Provider observations can expire while the snapshot is still fresh; cards and the evidence ladder also age without user action.
- `test_government_ui.py` retains all seven ordinary route, keyboard, layout and accessibility checks. Fair-share checks now require separate active-reservation, active-borrowing and completed-work values; the former addition of completed and borrowed work is expressly rejected. The public product title is NetCompute.
- `test_audit_view.py` retains the existing disclosure, closed-schema, public-retention and negative checks. Its legitimate expectations now include shared internal navigation, discovery metadata, NetCompute branding and historical intake wording.
- The existing market demo test checks that discovery advertises its real market summary and does not advertise an audit source.
- The existing `secure_dashboard` browser callback checks the actual gateway snapshot's request/attempt counts and security status against rendered values, in addition to the original receipt assertion. It requires the ordinary federation profile with no optional links.

All additions run under existing `qualify.sh` invocations or normal `tooling/tests` collection. No new standalone runner, dependencies, provider calls or CI changes were added. Agent branches were not merged into this worktree.

## Review images

The existing browser script saves these in its normal `evidence/portal` directory, which the qualification command places in a disposable source export:

- `controlled-synthetic-profiles-desktop.png` and `controlled-synthetic-profiles-mobile.png`
- `controlled-synthetic-markt-desktop.png` and `controlled-synthetic-markt-mobile.png`
- `controlled-synthetic-audit-desktop.png` and `controlled-synthetic-audit-mobile.png`

These are controlled synthetic test inputs, **not** ledger/prover execution evidence. Their gateway source is explicitly fixture mode; the detail pages identify that source. No source-tree evidence images were generated or overwritten during this agent's checks.

## Validation and integration boundary

Static checks used the existing shared environment without modifying it:

```text
/Users/tijnhoorneman/Developer/onegov3-integration-all-20261209/.venv-secure/bin/ruff check tooling/tests/test_portal_capabilities.py tooling/tests/test_onchain_market.py
/Users/tijnhoorneman/Developer/onegov3-integration-all-20261209/.venv-secure/bin/ruff check --isolated --select E9,F submissions/fairshare/dashboard/test_dashboard.py submissions/fairshare/dashboard/test_government_ui.py submissions/fairshare/dashboard/test_audit_view.py submissions/fairshare/demo.py
git diff --check
```

Final Ruff checks and `git diff --check` passed. All six changed Python files passed AST syntax parsing. The first lint pass identified one long assertion and an import-spacing issue; both were corrected before the final static checks. Combined runtime/browser results are intentionally deferred to the integrator's merged source; this baseline-only test branch does not contain the new backend/UI implementations and has not run the full qualification gate.
