# Release checklist

**Recommendation:** keep PR #1 in draft and promotion to `main` pending. All twelve implementation workstreams are integrated and the local combined qualification passed; current-candidate Linux execution and the release/production gates below remain open. [Combined evidence](../../evidence/integration/20261209-combined/README.md)

- [x] Latest scheduler, runtime, dashboard, evaluation, canonical trust, hybrid security, government UI, performance, secure runtime and independent review tips, plus compute market and confidential audit, are integrated.
- [x] Complete local qualification at `33d2d891cf0ae5994b37c1b480a5bfe36418e090`: exit 0 in 335.4 seconds, 460 Python tests without failures/skips, 22 trust tests, 18 byte-identical scenario/mode replays, Go checks, dependency/secret scans, Chromium and mock-runtime checks, and independent verification of 7 audit blocks with 3 proofs.
- [x] `56fb96109e3cf1d308ece825c5015a1b75926cba` retains identical `tooling`, `submissions`, `data`, `gateways` and `.github` trees; its changes from that executed source are documentation only.
- [x] Three separate launch profiles and their boundaries are documented. Hybrid receipts/registrar attestations and TLS are distinguished from classical outer transactions, validator votes and Groth16 proofs.
- [x] Four strict mock gateways exercise local and cross-organisation requests, local-only refusal, authenticated planning status, gateway listener outage/restart and valid dashboard metadata.
- [x] Native simulator attempt history preserves refusal, retry, timing and original-work denominator. Stored native reports link to exact execution manifests.
- [x] Legacy and hybrid synthetic receipt tests cover duplicate submission, rollback, dispute and settlement, and quorum checks cover replay/downgrade. The secure mock profile also commits native signed receipts and verifies three-of-four checkpoint coverage. Production settlement remains open.
- [x] Historical offline-demo evidence includes a run with non-loopback networking denied after dependencies were installed; this is separate from the current local combined result.
- [ ] Expanded qualification passed on the current PR head in Google Cloud, including Chromium, deterministic replay, static checks and dependency/secret scans. [Run 48334139474](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48334139474) was queued at the latest observation.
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
