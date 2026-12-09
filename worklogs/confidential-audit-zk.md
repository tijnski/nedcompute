# Confidential audit integration handoff

Branch `hackathon/confidential-audit-zk`, started on 9 December 2026 in an isolated worktree from `hackathon/onchain-compute-market` at `70e846017910b18d33488190b657a7563985424b`. That head still carried the unmerged market work (five commits ahead of `hackathon/integration`) and includes the critical-placement fix. `hackathon/integration` had advanced to `fc9abe09762117c9235da304972201e68731e324`, three commits that the market branch does not contain (GLM-5.3 Flash pin and smoke, dashboard focus wait). They are not merged here; the integrator rebases the stack.

Read first: [implementation guide](../submissions/fairshare/zk-audit/README.md), [ADR](../submissions/fairshare/zk-audit/ADR.md), [circuit specification](../submissions/fairshare/zk-audit/SPEC.md), [review record](../submissions/fairshare/zk-audit/REVIEW.md), [measurements](../submissions/fairshare/zk-audit/BENCHMARK.md).

## Baseline reproduced before any change

On `70e8460` with Python 3.15.2 and the pinned qualification dependencies: 353 tooling, performance, red-team and secure-runtime tests passed with zero skips, and 22 trust tests passed. This matches the numbers reported in PR #3.

Environment deviation: the quickstart names Python 3.15.3. Neither uv 0.13.13 nor Homebrew offered it on this machine; 3.15.2 (OpenSSL 3.5.10, `X25519MLKEM768` available) was the newest build and was used for everything below.

## What changed

New, scoped paths:

- `submissions/fairshare/zk-audit/`: pinned Go module with the `UsageBatchV1` circuit, native reference, prover and verifier CLI, parameters, agreement vectors, raw measurements and documentation.
- `tooling/inferentienet/confidential_audit/`: field hashing, record schema, audit intake, registrar journal, encrypted vault, pipeline, ledger profile, prover interface, auditor API, deployment helper, demonstration, benchmark.
- `tooling/tests/test_confidential_audit*.py` and `confidential_audit_support.py`.
- `submissions/fairshare/dashboard/audit_view.py` and `test_audit_view.py`.

Edits to existing files. Each is additive and inert unless the audit profile is configured. **They touch paths owned by other workstreams and need the owners' and the integrator's review:**

| File | Change | Owner |
|---|---|---|
| `tooling/inferentienet/onchain_market/chain.py` | `rules()` selects the state machine by genesis version; the market stays the default | Market |
| `tooling/inferentienet/onchain_market/state.py`, `runtime.py`, `demo.py` | Optional `sealed_classes` in a v1 genesis; sealed classes are refused before a per-job transaction or dispatch | Market |
| `tooling/inferentienet/secure_runtime/registry.py`, `runtime.py` | Optional `audit_sink`; intent and terminal outbox events inside the existing transactions; `note_outcome` | Agent 9 |
| `submissions/fairshare/dashboard/server.py` | Optional read-only `/audit` and `/api/audit/v1` mount, like the market mount | Agents 3/7 |
| `tooling/scripts/qualify.sh` | Go static checks, the audit page browser test, the audit demonstration and its verifier | Integrator |
| `README.md` | One pointer paragraph | Agent 4 |

## Contract and dependency requests for the integrator

1. **Go toolchain.** Qualification now needs Go 1.26.8 or newer on `PATH` and network access for the first module download. The Google Cloud workflow and the hosted `validate` workflow do not install Go. Neither workflow file was changed here. Until they are, the audit tests fail there instead of being skipped, because the feature is unqualified without them.
2. **Signing kinds.** The hybrid envelope vocabulary in `post_quantum/signing.py` is closed. The registrar's source attestation and the purge receipt reuse kind `checkpoint` with their own audiences (`audit/<chain>` and `audit-purge/<chain>`). Dedicated kinds would be clearer and need Agent 6's decision.
3. **Native runtime ledger retention.** The secure runtime's append-only ledger and its audit replicas keep full receipt envelopes and forbid row deletion. The audit profile can only bound them by rotating the whole runtime generation. The health gate refuses new work when a generation is past its limit; an automated rotation and teardown procedure is an open request to Agents 5 and 9.
4. **Provider-side stream.** Only the origin organisation's consumption is audited. A stream for capacity supplied by the executor is not implemented.
5. **Go vulnerability scan.** `pip-audit` covers Python only. `govulncheck` is not part of the gate.
6. **Quorum-log liveness.** A partially prepared block halts the simplified quorum log (existing behaviour, no view change). The audit profile adds a verifier helper process to block validation. This needs the market owners' decision; see the review record, H6.

## Decisions taken without asking

- Starting point: the market branch, because it holds the required unmerged work.
- BLS12-381 as default curve and 64 rows as default capacity, from the measurements.
- ChaCha20-Poly1305 with a fresh key per object instead of XChaCha20-Poly1305: `cryptography` 50.0.2 has no XChaCha20 and adding PyNaCl would change shared dependencies. A key encrypts exactly one object with counter nonces, so the 96-bit nonce is safe.
- Cumulative-only disclosure with a cohort rule, and private per-batch openings, instead of per-batch public totals.
- Confidential financial settlement stays unavailable rather than routed through the v1 per-job path.
- A tariff change keeps already attested intervals provable under the tariff they name, with a governed grace window.

## Remaining mocks and unknowns

Mock inference with token estimates; no provider-reported or measured usage was exercised end to end. Development trusted setup. Single host for gateways, validators, registrar and prover. No real identities; the record's requester field is empty. An internal independent review was done; no external review. No legal assessment. PLONK/KZG not measured.

## Observed results

See the end of this file for the commands run on the final commit and what they returned.
