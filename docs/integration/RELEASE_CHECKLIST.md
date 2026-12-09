# Release checklist

**Recommendation:** keep PR #1 in draft and promotion to `main` pending. The release candidate is merged into the integration branch and passed the combined qualification locally and on the self-hosted Linux runner; its follow-up commits and the release/production gates below remain open. [Release candidate](RELEASE_CANDIDATE.md)

- [x] Latest scheduler, runtime, dashboard, evaluation, canonical trust, hybrid security, government UI, performance, secure runtime and independent review tips, plus compute market and confidential audit, are integrated.
- [x] Pull requests #5 to #12 are combined on `hackathon/release-candidate` with one blob ledger, one portal handler and one gate. [Decisions](RELEASE_CANDIDATE.md#decisions-taken-while-combining)
- [x] Complete local qualification of the release candidate at `38257951ed12d2d911f8dace09833c444d4e3970`: exit 0; 552 Python tests and 14 gateway tests without failures/skips, 22 trust tests, byte-identical scenario replay, Go checks, dependency/secret scans, all browser and actual mock-runtime checks, independent verification of 7 audit blocks with 3 proofs, and the live selftest. The integration head before it was qualified at `711e3fe3` with 475 Python tests.
- [x] Independent review of the hand-made merge resolutions: no high finding; one medium and five low findings repaired with tests, four known limits recorded. [Review](RELEASE_CANDIDATE.md#independent-review-of-the-merges)
- [x] Release candidate adopted: [pull request #13](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/13) was merged into `hackathon/integration` from the owner's account on 9 December at 21:34 CET, at candidate head `dbcf337` (merge commit `ea40bf0`).
- [x] Follow-up commits of the candidate branch (self-hosted gate on the branch, review repairs, corrected documents) qualified at `a33bf7ce209b1a8b5ac4954709b67657343cb550`: exit 0 locally with 563 Python tests and 15 gateway tests without failures/skips. The self-hosted Linux runner passed the same commit ([run 48405577346](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48405577346)).
- [x] Pull requests #14, #15 and #16 combined on the candidate branch, with the chat connected to the block-driven market; gate exit 0 at `70ad9c3` (579 Python, 15 gateway, 22 trust tests). [Record](RELEASE_CANDIDATE.md#second-follow-up-14-15-16-and-the-auction-behind-the-chat)
- [x] That combination deployed on the demo host and exercised end to end in a browser. Simulated inference only.
- [ ] Follow-up commits adopted on `hackathon/integration`. Owner decision.
- [x] Portal capability discovery and market/audit navigation match the backend. Source timestamps, units, lifecycle state, runtime provenance, unavailability and retention scope are regression-tested; no snapshot schema change.
- [x] Three separate launch profiles and their boundaries are documented. Hybrid receipts/registrar attestations and TLS are distinguished from classical outer transactions, validator votes and Groth16 proofs.
- [x] Four strict mock gateways exercise local and cross-organisation requests, local-only refusal, authenticated planning status, gateway listener outage/restart and valid dashboard metadata.
- [x] Native simulator attempt history preserves refusal, retry, timing and original-work denominator. Stored native reports link to exact execution manifests.
- [x] Legacy and hybrid synthetic receipt tests cover duplicate submission, rollback, dispute and settlement, and quorum checks cover replay/downgrade. The secure mock profile also commits native signed receipts and verifies three-of-four checkpoint coverage. Production settlement remains open.
- [x] Historical offline-demo evidence includes a run with non-loopback networking denied after dependencies were installed; this is separate from the current local combined result.
- [x] Expanded qualification passed on the adopted release candidate in Google Cloud, including Chromium, deterministic replay, static checks and dependency/secret scans: [run 48399192878](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48399192878) on `ea40bf0`. Later heads need their own run.
- [ ] Hosted GitHub validation account block resolved or equivalent exact-head release authority confirmed. [Run 48385948163](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48385948163), re-run on 9 December at 21:14 CET, never started because of the payment/spending restriction.
- [ ] Independent red-team review of the exact candidate completed and all critical/high findings resolved.
- [ ] Runtime trust and confidentiality obligations verified with approved identity, transport and receipt profiles.
- [ ] Production audit retention covers native runtime receipt stores, replicas and backups through tested generation rotation/teardown; current managed-vault expiry alone is insufficient.
- [ ] Production proof setup, independent validator custody and quorum-log recovery/liveness are qualified.
- [ ] Requested temporary on-chain encrypted blobledger accepted by the owner before it is advertised as available. An opt-in variant passes the gate: the commitment is on the audit ledger and the ciphertext is a prunable sidecar at the validators, not inside blocks. Whether that meets the request is an owner decision. Per-job settlement of sealed classes remains unavailable.
- [x] Bounded successful GreenPT EU inference recorded for the team's live-provider objective. [HTTP 200 on GLM-5.3 Flash](../../submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json)
- [ ] Final public-release review covers credential/artifact history, licensing, native model-policy claims, pitch and checked installation instructions. The credential scan of the candidate's history is clean; private material that needs an owner decision is listed under [Before publication](RELEASE_CANDIDATE.md#before-publication).
- [ ] Public OSI-licensed repository and appropriately licensed rules/docs, short explanation with legal vehicle, and original deck of at most 10 slides submitted on Alkemio by 10 December 2026 at 14:00 CET.
- [ ] Final merge explicitly authorised.

[Official submission instructions](../../CHALLENGE.md#deliverables) · [Event and jury procedure](../../EVENT.md#submission)
