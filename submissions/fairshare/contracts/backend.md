# Provider execution and evidence

Agent 2 owns `tooling/inferentienet/providers/`, the gateway lifecycle and runtime admission adapter. Required implementations: `MockBackend` and `GreenPTBackend`.

```python
backend.generate(request: BackendRequest, timeout_s: float) -> BackendResult
```

Use dataclasses or a documented equivalent with these named fields:

| Type | Fields |
|---|---|
| `BackendRequest` | `request_id`, `attempt_id`, `origin_org`, `provider_id`, `model_id`, `messages`, `max_output_tokens` |
| `BackendResult` | `request_id`, `attempt_id`, `provider_id`, `model_id`, `execution_mode`, `state`, `reason_code`, `content`, `input_tokens_actual`, `output_tokens_actual`, `usage_source`, `provider_request_id`, `elapsed_s`, `cost_eur`, `tariff_version` |

`messages` and `content` are private request/response transport only. They are not exported through the dashboard or evidence. `model_id` is the actual pinned backend model, not a model-class alias. Optional unavailable fields are `None`/JSON `null`. GreenPT may return provider usage while actual price is still unknown.

## Runtime requirements

- Mock is explicit and default. Live mode requires a configured EU host, exact available model, server-side API key, allowed public demo profile, max token budget, timeout and remaining money sub-budget.
- Base URL is `https://api.eu.greenpt.ai/v1`; select the model from `GET /models` relative to that base. Do not duplicate `/v1` in constructed paths or use US fallback.
- Bound input and output tokens. Missing pricing needed for pre-call budget protection blocks live dispatch; never invent a free price. A fixed per-gateway EUR sub-budget is configured by the operator. Reserve worst-case estimated cost before I/O, then reconcile only trustworthy usage/pricing. Mark the price source/version.
- Existing admission is extended under one receiving lock. Hold no lock across HTTP I/O. Keep configured in-flight concurrency separate from reference-work bounds. Bounded accepted queues use the pure `select_next` seam.
- Preserve local/federation policy checks. `bijzonder` cannot reach GreenPT; the initial GreenPT profile permits only explicit public synthetic demo work. A client cannot self-assign organisation or `kritiek` tier.
- The runtime must provide honest state transitions and attempts. A successful body and definitive status may complete work. A known pre-execution refusal can be rerouted. A transport timeout, reset or ambiguous server response after dispatch becomes `unknown`, with liability retained. A 503 alone is not proof that execution never started. Do not retry blindly on another provider.
- Reserved → queued → running → completed/failed/cancelled; a direct reserved → running path is allowed. Rejected requests never reserve. Expiring an unstarted reservation is cancellation. Unknown is unresolved, not a successful/free retry. A restart of the gateway must not silently replenish previously consumed external budget: persist/reconcile it or block live use until the operator explicitly supplies a new safe remaining allocation.
- Idempotency is keyed by attempt ID and authorised identity. Repeating an accepted attempt returns existing state; it does not dispatch or charge again.

## Read-only snapshot

Expose `GET /demo/v1/snapshot` using the frozen JSON schema. The preferred demo process aggregates its four local gateway states. If running separately, query public metadata with timeouts and show unavailable/stale peers honestly; do not treat absent peers as zero load. The endpoint must not require keys in browser code. Binding to loopback is sufficient for the hackathon.

The schema includes a synthetic fixture for frontend development. Return `fixture=false` from an actual runtime, even when execution mode is `mock`. Real GreenPT records use `live` and `provider_response`; simulated local capacity stays labelled `simulator`. Unknown physical GPU counts remain null.

## Sanitised live evidence

Save only after an actual bounded live call. Agent 2 owns the raw sanitised record under `submissions/fairshare/runtime/evidence/`; agent 4 references it.

Required metadata: schema version, run ID, executing code commit, UTC time, provider ID, EU base URL, configured and returned model ID, request/attempt ID, execution mode, final state/reason, provider request ID if available, HTTP status, elapsed seconds and clock source, reported input/output usage and its source, estimated or actual cost with tariff version, applied policy version. Do not store API keys, auth headers, input messages or full model answers.

Tests use a fake HTTP server or transport stub by default and cover missing credentials/model, invalid region/configuration, policy denial, bounded budget, reported/absent usage, provider refusal, ambiguous timeout, idempotency, concurrent admission and lifecycle cleanup. Mock tests do not count as live verification.
