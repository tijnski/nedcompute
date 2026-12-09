# Agent 2 worklog

Status: implemented and mock/transport-double tested; real scheduler integration pending; **live connectivity not verified**.

## Revision and ownership

- Branch `hackathon/runtime-greenpt`, independent clone from `a8696101ffeba74c7d691ece448dc39360c573f3`.
- Executable code and tests commit `39ab2cc932ad3d3b0eb414c74b5be98167d97722`. Tests executed on its identical working tree before commit; this handoff is a separate documentation commit.
- Changed only assigned gateway, runtime, provider, configuration, test and runtime documentation paths. No router/simulator/model/policy/contracts/dashboard edits, dependency changes, merges or public release.

## Implemented

- Explicit MockBackend and GreenPTBackend. Strict authenticated loopback gateway, provider model/price discovery, one fixed synthetic GreenPT fixture, no live/mock or region fallback, no retry after ambiguous dispatch.
- Atomically register attempts, check and reserve under each receiver condition lock; select and mark running under that lock; run provider I/O outside it. Bounded accepted queues, worker concurrency, outstanding reference work, critical reserve and per-tier accounting. Unknown retains work, slot and possible monetary liability. Queued work alone can expire/cancel. Idempotency for attempt and logical request; no second dispatch after ambiguous outcome.
- Fixed per-gateway Decimal EUR allocation and checked account sum, pre-call conservative price ceilings, reconciliation from reported usage, null invoice cost, one-use durable allocation markers. Missing/inconsistent usage conservatively retains liability or blocks dispatch. Default budgets zero.
- Read-only `GET /demo/v1/snapshot`: actual runtime metadata, no content or credentials; JSON Schema validation; unknown unobserved providers, explicit execution and measurement sources.
- Legacy mock starter preserved for baseline; accepted peer work requires demo identity and critical priority requires strict credentials. Strict runtime explicitly selected; no production test double. Single smoke command and private setup instructions in runtime README.

## Observed verification (2026-12-09)

- `.venv/bin/python -m pytest tooling/tests -q` : **82 passed, 1 skipped in 19.22s**, 56 original plus 26 new. Skip: real agent 1 seam (`inferentienet.admission` not yet present). New tests use contract-shaped pure test double and GreenPT transport double; local HTTP tests exercise mock and fake live paths, policy refusal, identity, concurrent hard/local/critical limits, queue expiry/cancel, budgets, usage, timeout, logical idempotency and exact snapshot schema. Test-double live mode is not actual inference evidence.
- `ruff check tooling/inferentienet/gateway.py tooling/inferentienet/runtime_admission.py tooling/inferentienet/providers tooling/tests/test_runtime_admission.py tooling/tests/test_greenpt_backend.py submissions/fairshare/runtime/live_smoke.py` : **All checks passed**.
- `git diff --cached --check` : passed before code commit.
- `.venv/bin/python submissions/fairshare/runtime/live_smoke.py --help` : successful; no live call.
- Public regional metadata probe (no credentials, no inference): `GET https://api.eu.greenpt.ai/v1/pricing/gemma4` returned HTTP 200: `id=gemma4`, `type=LLM`, `contextWindowTokens=256000`, `maxOutputTokens=32000`, input EUR 0.50 and output EUR 1.50 per million tokens. EU `GET /models` returned 401 unauthenticated. `GREENPT_API_KEY` absent from accessible server environment; configured budgets are zero. No paid inference, credits purchased or live evidence generated. Authenticated model list and live inference remain unverified.

## Integrator handoff and limitations

1. Integrate Agent 1 first. Run the conditional real scheduler seam and full suite on combined commit; align actual policy configuration/version and fairness window with Agent 1. Current runtime defaults are documented as `runtime-demo-0.1`; `admission_policy` injection seam enables per-site policy mapping. Strict runtime fails closed without real module.
2. Start the four gateways with `--all --runtime --routing-mode fair-share --execution-mode mock` using private demo credentials. See `submissions/fairshare/runtime/README.md`. Validate combined snapshot with Agent 3; no dashboard modifications here. Strict runtime deliberately excludes fictitious research/cloud routes; live GreenPT is explicit only.
3. For live only after credentials and expressly allocated existing demo credits: authenticated regional model discovery and price check, one bounded smoke invocation in README, record sanitised evidence in owned runtime evidence directory. Never rerun unknown attempts or reissue allocation ID without reconciliation. Cost at tariff ceilings is a conservative liability, not a verified invoice; tariffs assumed unchanged within a short demo.
4. Demo limitations: loopback shared-secret identities rather than production PKI; in-memory bounded attempt ledger (restart is explicit); one-use persistent allocation markers prevent silent budget refill, not a full durable settlement ledger; no unknown reconciliation API or automatic reroute; separate-process snapshots mark other sites unobserved. Provider capacity remains unknown; reference work is a modelled unit, not measured GPU telemetry. No hosted CI or live proof claimed.
