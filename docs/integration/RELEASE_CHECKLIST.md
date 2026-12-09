# Release checklist

**Recommendation:** keep PR #1 in draft and promotion to `main` pending. All twelve implementation workstreams are integrated and the local combined qualification passed; current-candidate Linux execution and the release/production gates below remain open. [Current portal evidence](../../evidence/integration/20261209-portal/README.md)

- [x] Latest scheduler, runtime, dashboard, evaluation, canonical trust, hybrid security, government UI, performance, secure runtime and independent review tips, plus compute market and confidential audit, are integrated.
- [x] Complete local qualification at `711e3fe37bb38b4d4c399a20e139e2e652d7b1fe`: exit 0 in 333.7 seconds; 475 Python tests without failures/skips, 22 trust tests, 18 byte-identical scenario/mode replays, Go checks, dependency/secret scans, all browser and actual mock-runtime checks, and independent verification of 7 audit blocks with 3 proofs.
- [x] Portal capability discovery and market/audit navigation match the backend. Source timestamps, units, lifecycle state, runtime provenance, unavailability and retention scope are regression-tested; no snapshot schema change.
- [x] Three separate launch profiles and their boundaries are documented. Hybrid receipts/registrar attestations and TLS are distinguished from classical outer transactions, validator votes and Groth16 proofs.
- [x] Four strict mock gateways exercise local and cross-organisation requests, local-only refusal, authenticated planning status, gateway listener outage/restart and valid dashboard metadata.
- [x] Native simulator attempt history preserves refusal, retry, timing and original-work denominator. Stored native reports link to exact execution manifests.
- [x] Legacy and hybrid synthetic receipt tests cover duplicate submission, rollback, dispute and settlement, and quorum checks cover replay/downgrade. The secure mock profile also commits native signed receipts and verifies three-of-four checkpoint coverage. Production settlement remains open.
- [x] Historical offline-demo evidence includes a run with non-loopback networking denied after dependencies were installed; this is separate from the current local combined result.
- [ ] Expanded qualification passed on the current PR head in Google Cloud, including Chromium, deterministic replay, static checks and dependency/secret scans. Current runs are tracked on [PR #1](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1).
- [ ] Hosted GitHub validation account block resolved or equivalent exact-head release authority confirmed. [Run 48334152389](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48334152389) never started because of the payment/spending restriction.
- [ ] Independent red-team review of the exact candidate completed and all critical/high findings resolved.
- [ ] Runtime trust and confidentiality obligations verified with approved identity, transport and receipt profiles.
- [ ] Production audit retention covers native runtime receipt stores, replicas and backups through tested generation rotation/teardown; current managed-vault expiry alone is insufficient.
- [ ] Production proof setup, independent validator custody and quorum-log recovery/liveness are qualified.
- [ ] Requested temporary on-chain encrypted blobledger is implemented and qualified before it is advertised as available. Current audit job records are encrypted in the local vault; confidential financial settlement is also unavailable.
- [x] Bounded successful GreenPT EU inference recorded for the team's live-provider objective. [HTTP 200 on GLM-5.3 Flash](../../submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json)
- [ ] Final public-release review covers credential/artifact history, licensing, native model-policy claims, pitch and checked installation instructions.
- [ ] Public OSI-licensed repository and appropriately licensed rules/docs, short explanation with legal vehicle, and original deck of at most 10 slides submitted on Alkemio by 10 December 2026 at 14:00 CET.
- [ ] Final merge explicitly authorised.

[Official submission instructions](../../CHALLENGE.md#deliverables) · [Event and jury procedure](../../EVENT.md#submission)
