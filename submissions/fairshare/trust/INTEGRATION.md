# Agent 5 integration proposal (non-breaking)

This is the optional trust module's own contract, not an edit to the frozen shared contracts or a claim that the combined runtime has already adopted it. All exchanges below use synthetic data only. Integrator owns any gateway/dashboard/schema changes.

## Agent 2: runtime / GreenPT

Existing stable backend contract: `BackendResult` fields in `../contracts/backend.md`. The bridge in `adapter.py` intentionally accesses only the named technical fields. It never reads `messages`, `content`, `provider_request_id`, or provider credentials. Use the actual pinned model ID from trusted configuration.

Example in a post-completion worker:

```python
from submissions.fairshare.trust.adapter import signed_completed_claim, exact_eur_micros

# Inputs come from trusted gateway context / exact tariff calculation.
envelope = signed_completed_claim(
    store, backend_result,
    private_path=executor_key_path,
    origin_org=authorized_origin_org,
    executor_org=receiving_gateway_org,
    policy_version=applied_policy_version,
    completed_at=completed_utc_unix_seconds,
    cost_eur_micros=exact_eur_micros(exact_decimal_eur_or_none),
    cost_source=cost_source,
)
if envelope is not None:
    store.submit_receipt(envelope, now=trusted_utc_unix_seconds)
```

- `request_id` stays the original logical job ID. `attempt_id` is globally unique within a trust ledger. Retries must not generate a new logical request ID. Same exact receipt can be submitted again without a new event.
- Only completed claims map to receipts; rejected, failed, cancelled, reserved, running and unknown attempts do not. Unknown provider outcome stays unresolved in runtime, not a free retry. An identical attempt must retain the original signed receipt rather than rebuilding with a later completion timestamp.
- `provider_id` is receiving organisation or `greenpt-eu`. For GreenPT the receiving gateway signs its own claim; no independent provider signature is implied. Local work can be recorded but is not payable in inter-org settlement.
- Integer micro-EUR is an **additive internal trust seam**. Existing snapshot/backend `cost_eur` is unchanged. Supply exact decimal text or integer micro-EUR from trusted pricing logic; do not cast an arbitrary float or infer zero from missing data. If unavailable, use null and `cost_source="unavailable"`. This module does not set or reserve provider budget.
- Complete and release inference independently. Queue only sanitised metadata after completion in an isolated durable outbox/worker; no OpenSSL, SQLite lock or checkpoint collection inside the admission/reservation lock or HTTP response path. This worker and transport are a future integration task. Sidecar outage is a visible accounting backlog, not an inference availability failure.
- Capacity claims use `sequence` and UTC Unix seconds; integer `available_ref_work` and `total_ref_work` are explicitly logical reference work (not GPU counts), model IDs and policy version. Do not replace receiver re-check/admission with a signed announcement.
- The primary accepts the signed claim, then the origin may explicitly countersign the exact hash/receipt version. No automatic self-confirmation for cross-organisation work. The trust store is separate from the gateway's existing attempt and budget state.

## Agent 3: dashboard

Do not add unapproved fields to `snapshot.schema.json`, which has additionalProperties restrictions. Optional future sidecar endpoint (proposal only, e.g. GET /demo/v1/trust) can expose `TrustStore.summary()` with an integrator-approved schema. It contains:

- `schema_version: "0.1.0"`, `synthetic: true`, `execution_independently_verified: false`.
- `checkpoint`: kind, network/ledger ID, tree size and root. This is **unattested** until a separately verified certificate is available. If UI displays certificates, show 3/4 only after `CheckpointQuorum.verify` succeeds on that exact checkpoint. Missing votes = unknown/not attested, not failed inference.
- `by_mode.mock` and `by_mode.live`, each with receipt counts pending/confirmed/disputed/settled and net_eur_micros by organisation. Zero is the sum of no settled amounts, not a replacement for unknown receipt cost.
- Display labels: signed usage claim, payer accepted, disputed, settled calculation; no “verified inference” or “BFT consensus” claim. Don't export raw receipts, signatures, precise request timestamps or IDs to the browser. Label all demo rows synthetic.

If no trust endpoint is integrated in the combined demo, use the separate module demo/evidence, not a fixture misrepresented as live.

## Agent 4: evaluation / governance

- Trust evidence: `python3 -m unittest discover -s submissions/fairshare/trust/tests -v`; `python3 -m submissions.fairshare.trust.demo`. The demo verifies signatures, replicated checkpoint quorum (one logical node offline), compact inclusion/consistency proofs and a balanced synthetic settlement.
- These are branch-local synthetic security tests. Do not include receipt counts in completed-original-work numerator; runtime terminal outcomes remain authoritative for the frozen evaluation contract. Distinct attempts and conflicting claims may have real incurred costs, but a synthetic settlement cannot prove actual billing, useful work or GPU savings.
- No GreenPT call in this module. A record with `execution_mode="live"` in a unit test is synthetic test metadata, not live verification. Audit replicas are distinct local databases/keys, not independent government infrastructure. No HELD deployment, blockchain or BFT claim.
- Production requirements: independently governed audit keys and roster, authenticated transport/admin APIs, clock trust, legal governance, metadata minimisation, retention and dispute/adjustment policy, secure key lifecycle, durable outbox and independently validated metering. Privacy review before any real-world records.

## Integrator decisions needed

1. Decide whether to integrate the optional trust worker/endpoint within hackathon scope. It must remain outside P0 inference path.
2. Approve an exact decimal/micro-EUR conversion contract and stable opaque request/attempt IDs; preserve existing shared public interfaces.
3. Approve a separate aggregate trust summary/certificate schema if agent 3 will display trust status.
4. Decide governance for enrollment/revocation, disputes and actual accounting, and how checkpoint certificates are retained independently.
5. The module uses existing OpenSSL CLI rather than changing shared dependency manifests. A production library/HSM integration requires separate review.

No other agent-owned file, shared schema, dependency manifest or CI is modified by this contribution.
