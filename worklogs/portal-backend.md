# Portal backend alignment

## Assignment and baseline

- Base: `69ae63f90f9913ba39a94518ae408ff47bc1d5f4`.
- Branch: `hackathon/portal-backend-20261209`.
- Worktree: `/Users/tijnhoorneman/Developer/onegov3-portal-backend-20261209`.
- Owned implementation: dashboard `server.py`, `market_view.py`, `audit_view.py`, new `portal_shell.py`; this worklog.
- Integrator instruction: commit locally, no push. Frontend, contracts, launchers and regression tests remain with their assigned owners.

## Implemented behaviour

`/api/config` now returns the agreed additive `{source, profile, capabilities: {market, audit}}` contract. The profile follows supplied inputs, including invalid supplied inputs. Every capability has the agreed availability/status, known internal paths, recorded-demo mode, recorded timestamp and execution fields. Audit additionally reports `retention_clock: injected_demo` only when available.

A report is validated, copied privately, validated again, then rendered and encoded once when `make_handler` is constructed. Config, JSON and HTML responses therefore describe the same fixed input even if a caller later mutates its original dictionary. Missing reports return 404. Invalid supplied reports remain visible as an error capability but return only a generic 502; their contents are neither rendered nor echoed. Snapshot 0.1.0 and both summary v1 payload formats are unchanged.

Market summaries now have closed-shape/type validation before HTML or JSON is served. Identifiers, roots, integer counters/credits, arrays and finite benchmark numbers are checked. Nullable unreported job cost/escrow/site remain visibly unknown. The market table includes the supplied tier, state and reason and is labelled “Opdrachten in dit demoverslag”; it does not assume every row settled.

Both detail pages use a script-free shared NetCompute/OneGov header, footer and navigation: seven baseline routes plus only actually available report routes. `page(data, portalconfig=None)` preserves direct-call compatibility by showing its own optional route by default. Server calls pass the actual shared configuration. The frontend owner provides the matching `.document-portal` and `.source-line` CSS.

Both views display the supplied block timestamp, not request time. Normal timestamps retain exact UTC milliseconds in a `time.recorded-at` element. The existing audit contract also permits safe integers outside the Python calendar range; these render as the exact Unix-millisecond number rather than an invented date.

The audit closed allowlists are unchanged. Copy now identifies the injected, accelerated retention clock, describes intake/deletion status at the recorded moment and scopes managed expiry to the audit vault and registrar journal. Native runtime receipts, replicas and unmanaged exports are explicitly outside automatic deletion. Classical outer ledger signatures and Groth16 are distinguished from hybrid receipts. A fixture gateway source receives a visible synthetic-source label; report timestamps remain separate from gateway freshness.

## Observed checks

Using the existing environment without modification:

```text
/Users/tijnhoorneman/Developer/onegov3-confidential-audit/.venv-secure/bin/python
```

- The same dashboard lint selection used by qualification passed:
  `python -m ruff check --isolated --select E9,F submissions/fairshare/dashboard/{server,market_view,audit_view,portal_shell}.py`.
- `git diff --check` passed.
- A focused, temporary standard-library loopback check passed for both valid synthetic summaries together: configuration profile/metadata, served JSON values, frozen timestamps/balances after caller mutation, capability-aware navigation and script-free HTML. It also checked the out-of-calendar-range timestamp fallback.
- No new test file was created. The regression owner is updating configuration/navigation expectations and adding absent/invalid/combined/frozen-input coverage.
- An initial unscoped Ruff invocation picked up broader host rules and reported style recommendations, including existing audit suppression comments and snapshot date parsing. The project’s explicit qualification lint selection above passes; unrelated legacy styling was not changed.

## Remaining scope

These are fixed mock demonstration reports on distinct ledgers. This slice does not introduce a combined execution ledger, live inference, mutable portal controls, report-file CLI inputs, or unified demonstration orchestration. Combined frontend/browser qualification belongs to the integrator after the other slices are merged.

## Producer-width repair

Combined qualification exposed a mismatch that the synthetic fixtures had missed: the actual market transaction root is a 96-character lowercase hexadecimal SHA-384 Merkle root, while the state root is a 64-character SHA-256 digest. The new validator had incorrectly required 64 characters for both. The repair validates the two exact widths separately; no fields are discarded and the closed shape is unchanged.

The producer paths are `onchain_market/chain.py::make_block` (Merkle root and state digest), `post_quantum/merkle.py` (SHA-384 profile), and `onchain_market/protocol.py::digest` (SHA-256). A bounded actual mock-market demonstration with three benchmark blocks and a 0.01-second target interval reproduced the fixed error path/type, then passed `market_view.validate(summary(report))` after the correction. The isolated E9/F lint and diff check passed. The regression owner is correcting both synthetic transaction-root fixtures and adding wrong-width rejection coverage; root owns the final HTTP and full-gate rerun.
