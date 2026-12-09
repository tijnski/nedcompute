# HELD provider adapter

A client seam that lets a NetCompute gateway send its fixed synthetic demonstration request to the inference command of a **HELD realtime service** on the same host. It is an adapter class with tests. It is not wired into any gateway, route or demonstration, and it has never been run against a HELD service.

Synthetic prototype. No production, security or legal claim, about NetCompute or about HELD.

## Status

| | |
|---|---|
| Implemented | `tooling/inferentienet/providers/held.py`: `HeldRealtimeBackend` with the same `generate(request, timeout_s)` seam as the other backends |
| Tested | 30 tests against a local fixture that speaks the wire contract: `tooling/tests/test_held_backend.py` |
| Not done | A run against a real HELD realtime service; registration as a site or provider in `data/`; use by the gateway runtime; any cost or settlement |
| Needs the owner | A HELD capability and context for NetCompute as a HELD application, an approved provider and model, and the decision that this may be used at all |

## What it was written against

HELD Labs `services/held-realtime`, service transport v1, as read in a local checkout on 9 December 2026:

- `POST /v1/command` with `Authorization: Bearer <capability>`, an allowed `Origin`, and a JSON body with exactly `version`, `requestId`, `context`, `action`, `target`, `revision`, `keyEpoch`, `payload`.
- For `action: "gpt:infer"` the payload is `providerId`, `model`, `maxTokens`, `messages` and `consent` (`approved`, `providerId`, `model`, `disclosureId`).
- The answer is a stream of JSON lines: `delta` events with text, one `completed` event with the usage the provider reported, blank heartbeat lines, or an `error` event.

HELD's own documents say that this service is not production approved, that it listens on loopback only, and that external inference access, billing and the eligible hardware classes are open decisions. The HELD protocol gateway has no route through which an outside client can submit a compute job. An adapter can therefore only reach a HELD realtime service that the same operator runs on the same host.

## Behaviour

| Rule | Why |
|---|---|
| The address must be `http://127.0.0.1:<port>` or `http://[::1]:<port>` | The service is not exposed beyond its host; neither is the capability |
| `consent_approved=True` must be given explicitly | The adapter forwards a consent the operator recorded. It never creates one |
| The fourteen context fields are validated with the service's own shape rules | A wrong configuration fails at start, not on the wire |
| Only the fixed synthetic demonstration messages, at most 256 output tokens, for the configured provider and model | The same bound as the existing external backend |
| One request per attempt, never repeated. The request identifier is the attempt identifier | HELD refuses a repeated identifier; the first outcome stands |
| 400, 401, 403, 404, 413 give `failed` | The service refused before any provider was contacted |
| 409, 5xx, a timeout, a redirect, an error event, a stream without `completed`, an empty answer or a stream over the size bounds give `unknown` | The provider may have run. Unknown is not failure and not success |
| Usage is taken only from a `provider-reported` usage object; otherwise it is unknown, never zero | The repository's metering rule |
| No cost, no tariff | HELD has no billing record for inference |
| No redirect, no ambient proxy, no error body read, nothing logged | The capability and the answer stay in the process |

## What is missing for a real integration

1. **Authority.** The context names a HELD owner, chain, registries, application and grantee key. NetCompute has none of these. The owner has to issue them and decide which organisation's gateway may hold the capability.
2. **Accounting.** The gateway runtime reserves and reconciles a EUR budget for an external provider. HELD inference has no price. Either a zero-cost class of provider is added to the runtime, or HELD's settlement is finished first.
3. **Classification.** A HELD provider would be an external site. Which data classes may go there is a policy decision; the adapter only ever sends the synthetic fixture.
4. **A real run.** Against the HELD development service with a local model, recorded as evidence like the GreenPT smoke test.
