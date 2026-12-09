# Combined NetCompute qualification — 9 December 2026

The full local qualification command completed successfully on executable revision `33d2d891cf0ae5994b37c1b480a5bfe36418e090`. The published candidate `56fb96109e3cf1d308ece825c5015a1b75926cba` adds only documentation. The `tooling`, `submissions`, `data`, `gateways` and `.github` Git trees match exactly; their identifiers are recorded in [manifest.json](manifest.json).

## Observed results

| Stage | Result |
|---|---|
| Python tests | 460 passed, zero failures/errors/skips |
| Trust tests | 22 passed |
| Go circuit soundness | Executed inside the Python suite; passed |
| Go formatting, vet and module verification | Passed |
| Scenario comparison | All 18 scenario/mode reports reproduced byte for byte |
| Browser qualification | Dashboard, government portal, security, evaluation, audit page and live mock-runtime browser checks passed |
| Market integration | Full market demo and certified-ledger replay passed in `test_entire_demo` |
| Confidential audit | Standalone verifier accepted 7 certified blocks and 3 proofs after managed-record expiry |
| Static, dependency and history checks | Passed; no known advisories or secret leaks found in this run |
| Total local gate | Exit 0 in 335.4 seconds |

Environment: macOS arm64, Python 3.15.2 with OpenSSL 3.5.10, OpenSSL CLI 3.6.4, Go 1.26.8, Playwright 1.65.3 and Chromium 159.0.8154.6. The environment used its own virtualenv and the bundled test browser; no live provider call was made.

## Artifacts and independent verification

- [Sanitised complete qualification log](qualification.log)
- [Environment, result counts and SHA-256 digests](manifest.json)
- [Scenario comparison](scenario-comparison.json)

The complete public audit export remains with the raw run artifacts on the qualification host. Its SHA-256 digest and genesis hash are recorded in the manifest; the export is not included in this Git evidence bundle. Reproduce the export and standalone check with the [audit verifier instructions](../../../submissions/fairshare/zk-audit/README.md#run-and-verify). External verification requires a genesis hash obtained through an independently trusted channel; this local development record is not a production trust anchor.

## CI state when recorded

The [Google Cloud run](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48334139474) was queued because the existing HELDprotocol Mythril job occupied the unchanged global one-runner cap. An older HELDprotocol job is also queued, so no start time is promised. Its Python 3.15.3/Linux qualification was not observed on this combined source. The [GitHub-hosted run](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48334152389) failed before starting any step because of the existing account payment/spending limit. These are execution constraints, not passing CI results.

## Integration review and remaining scope

A separate internal agent reviewed the preserved GreenPT/browser fixes, runtime audit hooks, market/audit profile boundaries and CI wiring, accepting the synthetic integration subject to this gate. Root reviewed the added unsupported-profile guard and CI changes. This is internal source review, not an external cryptographic audit.

All default inference and organisations remain synthetic. Validator votes and outer transactions use Ed25519; native receipts and registrar attestations use the hybrid profile. The single-sequencer log has no view-change protocol, the proof setup is development-only, native runtime copies still require managed generation teardown, on-chain encrypted job blobs are not implemented, and confidential financial settlement is unavailable. See the [current architecture](../../../docs/integration/CURRENT_ARCHITECTURE.md) and [release checklist](../../../docs/integration/RELEASE_CHECKLIST.md).
