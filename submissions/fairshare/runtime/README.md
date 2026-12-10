# Agent 2: strict gateway runtime

**Status:** implemented; mock/transport-double tested; cross-agent scheduler and dashboard integration tested in an isolated source overlay (see agent-2 worklog for exact revisions). The runtime is now integrated in the cumulative source; see the [current architecture](../../../docs/integration/CURRENT_ARCHITECTURE.md). **Authenticated GreenPT EU discovery and one bounded live inference succeeded on `glm-5.3-flash`.** Do not treat a transport-double `live` result as a paid call or evidence. The old starter is retained as a mock baseline, not the strict bounded runtime. Accepted legacy peer calls also require a demo peer identity; critical priority requires strict credentials. The new strict runtime must be selected explicitly.

## Start

From the repository root, using Python 3.10+:

```sh
python -m venv .venv
source .venv/bin/activate
pip install -e 'tooling[dev]'
```

Generate local demo credentials in a private file, without printing them. Do this once (do not overwrite existing credentials):

```sh
umask 077
mkdir -p "$HOME/.config"
python - <<'PY'
from pathlib import Path
import secrets
path = Path.home() / '.config' / 'onegov-demo.env'
with path.open('x') as f:
    for org in ('MINISTERIE', 'UITVOERING', 'PROVINCIE', 'GEMEENTEN'):
        for role in ('CLIENT', 'PEER'):
            f.write(f'export ONEGOV_{role}_{org}={secrets.token_urlsafe(32)}\n')
PY
source "$HOME/.config/onegov-demo.env"
python -m inferentienet.gateway --all --runtime --routing-mode fair-share --execution-mode mock
```

In another terminal, source the same private file and call the loopback API:

```sh
source "$HOME/.config/onegov-demo.env"
curl -s http://127.0.0.1:8104/v1/chat/completions \
  -H "Authorization: Bearer $ONEGOV_CLIENT_GEMEENTEN" \
  -H 'Content-Type: application/json' -H 'X-Data-Class: vertrouwelijk' \
  -d '{"model":"auto","messages":[{"role":"user","content":"Fictieve demo: vat het document samen."}],"max_tokens":64}'
curl -s http://127.0.0.1:8104/demo/v1/snapshot
```

The snapshot is read-only and needs no browser credential. It aggregates all four gateways under `--all`; single-gateway mode honestly marks other providers unknown. Never use real sensitive content in this hackathon demo. The strict HTTP service binds only to `127.0.0.1`; peer tokens are separate from client tokens. Optionally configure a distinct `ONEGOV_CRITICAL_<ORG>` credential for that organisation; normal client tokens cannot claim critical service. The receiving peer authenticates the originating gateway (trusted server), not the client's self-asserted origin. These are demo credentials, not production identity federation or mTLS.

For deterministic idempotency, send both `X-Request-Id` and `X-Attempt-Id` as canonical UUIDs. Repeat the same pair only with the same authorised identity. A prior active, completed, failed or unknown logical request cannot start a second attempt. An uncertain peer or provider outcome is not automatically retried. A client disconnect cannot cancel provider execution. Optional `X-Deadline` is UTC Unix seconds and controls unstarted work only; default is 30 seconds; maximum horizon is 300 seconds. Non-streaming text requests are bounded to 16 messages, 16,000 UTF-8 bytes and 256 maximum output tokens. The strict runtime omits fictitious research/commercial locations from available routing snapshots; GreenPT is reached only via its explicit demo profile, never by silently treating a synthetic cloud site as live.

## GreenPT EU (live is opt-in)

The default bounded live profile pins `glm-5.3-flash` at `https://api.eu.greenpt.ai/v1`. Startup checks authenticated model discovery and the EU quote for that exact model. The checked-in ceilings are EUR 0.11 per million input tokens and EUR 0.44 per million output tokens. The EU quote reports a 1,000,000-token context. The gateway applies its own output limit and sends `reasoning_effort: none` for the fixed fixture. [GreenPT EU regions](https://docs.greenpt.ai/regions) · [Pricing](https://docs.greenpt.ai/pricing) · [Reasoning options](https://docs.greenpt.ai/reasoning)

One request completed with HTTP 200 at `25d27e6a53bb08bf609b0121243d82f6179a2c68`. GreenPT reported 29 input tokens and 64 output tokens in 0.733 seconds of provider round-trip time. The estimated liability at the checked ceilings was EUR 0.00003135 against a local EUR 0.15 allocation. The smoke did not verify an invoice charge or the account balance. [Sanitised successful attempt](evidence/55d293f9-e311-4880-a052-34521d4a6efb.json)

The earlier `gemma4` smoke returned HTTP 402. A private config can explicitly select that legacy model with its own quote and ceilings. One running gateway uses one configured model. [Earlier HTTP 402 attempt](evidence/424edb91-d8b7-4479-895d-43590949159f.json)

Copy `data/providers.yaml` outside the repository. Set the fixed `account_budget_eur` and individual `org_budgets_eur` only from explicitly allocated existing credits. The checked-in budgets are zero. The sum must not exceed the account allocation. Use one consistent config and a shared durable private state directory for all gateways in this demo. Each gateway claims an allocation ID exactly once before it can dispatch; reusing the ID after a restart is blocked. A new ID is an explicit operator reconciliation decision, not a way to replenish a prior allocation. Never delete an allocation marker to bypass this protection. No purchase/credit top-up.

Keep `GREENPT_API_KEY` in server environment only, plus `ONEGOV_BUDGET_STATE_DIR` (absolute private 0700 directory outside repository), `ONEGOV_ALLOCATION_ID` (unique safe allocation ID). Keep client/peer tokens in the private file above. Do not put keys in command history, example YAML, dashboard, evidence or Git. After reconciling and allocating a sufficient amount, the **one-call** procedure is:

```sh
python submissions/fairshare/runtime/live_smoke.py \
  --org gemeenten --provider-config "$HOME/.config/onegov-providers.yaml" --confirm-one-call
```

The fixed public synthetic fixture is the only allowed GreenPT payload: `Noem twee fictieve voordelen van gedeelde rekencapaciteit.` with `model=glm-5.3-flash`, `X-Data-Class: openbaar`, `X-Demo-Profile: greenpt-public`, a chat task and bounded output. The smoke command starts a loopback gateway, sends one request, never retries, and writes sanitised evidence only after an actual provider result/attempt observation. Use a fresh allocation if later starting `--all --runtime --execution-mode live --provider-config ...`. Local backends remain mock and are explicitly labelled; an unconfigured GreenPT profile refuses instead of falling back. The successful evidence above covers this public synthetic gateway profile.

## Accounting and integration seams

- One `ReceiverRuntime` per local site (one site per organisation in the starter), plus a separate GreenPT outbound runtime per enabled gateway. Each receiving lock protects the pure admission snapshot, decision, attempt registration and reservation; the worker selects and marks running with the same lock, then releases it for I/O. Queue limits and separate workers bound execution. Unknown attempts retain both outstanding work and a logical execution slot. Queued expiry/cancellation releases reservation and pre-dispatch liability; running/unknown work is never auto-released. In-process attempt ledgers fail closed at 10,000 entries instead of evicting idempotency history.
- The runtime uses the configured fictional reference-work capacity and Agent 1's `world.policy.fair_share.admission_policy(capacity, version, site)`, exactly as its planner does: policy 0.2 currently sets 256 queued, a 1,200 reference-work per-attempt limit, protected local headroom, 10% critical reserve inside the hard cap, equal weights and 900 s fairness windows. Two local execution slots are separate from that work budget. GreenPT is separately bounded to 100 reference-work units, 8 queued, one slot and its own fixed monetary allocation; it inherits configured weights, borrowing and window duration. These are gateway-side orchestration limits, not provider hardware measurements. The fallback 32-queue starter policy is for isolated test doubles only. `enable_runtime(..., admission_policy=...)` remains the injection seam for tests. The production fair-share runtime requires Agent 1's actual module.
- Money uses Decimal; worst-case pre-call reservation uses the full conservative model context ceiling (262144 tokens) plus requested output limit at configured EUR price ceilings. Known successful provider-reported usage reconciles the conservative liability against those ceilings; actual invoice cost stays null. Missing usage or confirmed failure conservatively retains monetary liability, ambiguous execution retains both work and money. Inconsistent reported usage blocks new live dispatch. Price discovery verifies configured ceilings at startup; assume provider tariff is unchanged during the short demo. Operator must reconcile with actual provider charges, including unknown outcomes.
- Snapshot uses contract 0.1.0, includes origin-only rejections/unknown results where receiver observations are absent, authoritative receiver observations otherwise. Provider and shares expose reference work, not physical GPU usage. No prompt, response body or credential included. Provider budgets shown as combined known allocation only when all four local gateways observed. Snapshot and peer status report the configured policy version (`0.2` in the tested integration); peer planning carries exact reserved, pending and served work by organisation/tier, queue counts and fairness-window times. Strict peers authenticate status reads with the same bearer and origin headers as federated inference. Upgrade strict gateways together. Peers with a different policy version or missing required attribution are excluded. Separate-process peer snapshots show unknown peers rather than pretending zero; combined snapshot is recommended.
- Legacy `--all` remains runnable without agent 1 for baseline tests, and is intentionally not an outstanding-work benchmark. The strict runtime fails closed if agent 1's module is absent. No public deploy, merge or shared-contract edits.

## Tests

```sh
.venv/bin/python -m pytest tooling/tests -q
ruff check tooling/inferentienet/gateway.py tooling/inferentienet/runtime_admission.py \
  tooling/inferentienet/providers tooling/tests/test_runtime_admission.py \
  tooling/tests/test_greenpt_backend.py submissions/fairshare/runtime/live_smoke.py
```

The real-scheduler parameterisations and actual fair-share gateway tests are skipped when `inferentienet.admission` is absent. The cross-agent dashboard check also requires the Agent 3 dashboard files. All provider tests use test transports and HTTP gateway tests use local listeners, not paid APIs.

## Cross-agent dashboard smoke test

In the integrator's combined checkout (or an isolated source overlay of the three exact revisions), run:

```sh
python -m pytest tooling/tests/test_runtime_dashboard.py -q -s
```

This test starts four real strict mock gateways on ephemeral loopback ports, completes a local and a federated request, refuses an unconfigured GreenPT profile, starts Agent 3's actual proxy, validates its actual non-fixture snapshot against the frozen schema and checks the read-only API. To include Chromium, set `ONEGOV_DASHBOARD_BROWSER_PYTHON` to the Python executable in an isolated Playwright environment (see the dashboard README). No additional application dependency is introduced. The test stops all listeners when done and neither changes other agents' source nor requires a paid call.

To use the actual dashboard after starting the four gateways on their default ports:

```sh
python submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 \
  --source runtime --runtime-url http://127.0.0.1:8101
```

Open `http://127.0.0.1:8033/`. GreenPT stays explicitly unconfigured until live prerequisites are met.

## GreenPT assurance and reconciliation

The live gateway checks the public workload's commercial-provider requirements in `data/policy.yaml` before it constructs the adapter. For the synthetic smoke, check GreenPT’s EU processing and API payload policy. Record the resulting provider assurances in the private configuration, under `verified_commercial_properties` and an opaque `commercial_assurance_reference`. The checked-in configuration contains no attestations. The GreenPT route remains limited to the fixed public/synthetic fixture. The recorded assertions for this smoke come from GreenPT’s published API terms. [EU processing locations](https://docs.greenpt.ai/privacy/locations) · [API payload retention](https://docs.greenpt.ai/privacy/privacy-policy)

Reuse the same owner-only budget-state directory across allocation IDs. The live gateway records each outbound job and its maximum exposure before contacting GreenPT. Ambiguous results and completed work with unreconciled usage prevent replacement allocations. Use `python -m inferentienet.secure_runtime live-pending --budget-state DIR ORG` to inspect holds. After checking independent provider or account evidence, use `live-reconcile --budget-state DIR ORG ATTEMPT VERIFIED_EUR EVIDENCE_REFERENCE` through the same module. This records the liability, invalidates the active allocation and retains the logical-job fence. Reconcile any pre-journal liabilities against the existing allocation records before issuing the first new allocation.
