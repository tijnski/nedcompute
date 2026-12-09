# Portal/backend alignment — 9 December 2026

The complete local qualification passed on executable revision **`711e3fe37bb38b4d4c399a20e139e2e652d7b1fe`**, with exit **0** in **333.7 seconds**. This evidence bundle and the integration-status updates add documentation and evidence after that run. The implementation and workflow trees listed in [manifest.json](manifest.json) identify the exact tested source.

## What changed

The gateway dashboard previously omitted the merged market and confidential-audit backends and misinterpreted several runtime values. The shared NetCompute portal now discovers configured capabilities through `/api/config`, links the available report pages and uses each source's own values and observation time. The frozen gateway snapshot schema remains 0.1.0. [Portal contract](../../../submissions/fairshare/contracts/portal.md)

- The overview, settlement and security pages consume the separately supplied market and audit summaries. Issued credits, balances, settled jobs, ledger height, verified proofs and permitted disclosures come from their backend fields.
- Active reserved work, its borrowed portion and completed work in the accounting window are separate measures. Chosen routes do not claim completed execution. Credits are kept apart from EUR costs.
- Runtime source labels do not imply mock execution. Completed producer-reported live responses are distinct from configured live attempts. Snapshot and provider ageing reach the overview and evidence ladder.
- Market and audit results retain their recorded timestamps. A failed module read clears its displayed totals without replacing them with zeros or fixture data. Other available sources remain usable.
- Main and server-rendered pages share navigation and identity. The audit page identifies the injected retention clock and limits deletion claims to managed vault/registrar records.

The actual market integration test caught a format mismatch during development: transaction Merkle roots use SHA-384 (96 hex characters), while state commitments use SHA-256 (64). The adapter and regression fixtures now enforce those distinct producer formats.

## Observed qualification

| Stage | Result |
|---|---|
| Python suite | **475 passed**, zero failures, errors or skips |
| Separate trust suite | **22 passed** |
| Scenarios | **18 scenario/mode reports**, repeated byte for byte |
| Actual market backend | Full mock demo, HTTP capability discovery, credit conservation and certified-ledger replay passed |
| Dashboard | Conditional profile navigation, backend values, independent timestamps, module failure/recovery and runtime/provider ageing passed |
| UI and access | Keyboard, focus, six viewport widths, enlarged text, reduced motion and automated axe checks passed |
| Actual runtime/browser | Chromium matched the secure gateway snapshot's status, request counts and configured profile |
| Audit | Standalone verifier accepted **7 certified blocks and 3 proofs** after managed-record expiry |
| Static, Go and dependency checks | Passed; no known dependency vulnerabilities reported at run time |
| Git history secret scan | No leaks found in **102 scanned commits** |

Environment: macOS arm64, Python 3.15.2, OpenSSL 3.5.10 1 Dec 2026, go1.26.8, Playwright 1.65.3 and Chromium 159.0.8154.6. The provider API key was removed from the test environment. All new inference execution was mock.

## Reviewable artifacts

- [Complete sanitised qualification log](qualification.log)
- [Environment, source trees, result counts and SHA-256 digests](manifest.json)
- [Scenario comparison](scenario-comparison.json)

The screenshots below use controlled synthetic inputs for presentation tests. They are not ledger/prover execution evidence or live-provider results; the actual market and audit execution checks are recorded separately in the qualification log.

| View | Desktop | Mobile |
|---|---|---|
| Overview and profile cards | [Desktop](screenshots/controlled-synthetic-profiles-desktop.png) | [Mobile](screenshots/controlled-synthetic-profiles-mobile.png) |
| Compute market | [Desktop](screenshots/controlled-synthetic-markt-desktop.png) | [Mobile](screenshots/controlled-synthetic-markt-mobile.png) |
| Audit and privacy | [Desktop](screenshots/controlled-synthetic-audit-desktop.png) | [Mobile](screenshots/controlled-synthetic-audit-mobile.png) |

A separate internal agent reviewed the six views without finding a material layout defect. Another internal agent reviewed the configuration contract, source semantics and failure states; its remaining mode-label finding was corrected. These are internal source and visual checks, not external assurance or a manual accessibility certification.

The complete public audit verification export remains with the raw run artifacts on the qualification host. Its digest and genesis hash are recorded in the manifest. Reproduce it using the [audit instructions](../../../submissions/fairshare/zk-audit/README.md#run-and-verify); an external verifier still needs an independently trusted genesis hash.

## Scope and release status

The portal is read-only. Federation, market and confidential audit remain separately launched backend profiles; supplying both reports does not join their ledgers or create confidential financial settlement. The temporary on-chain encrypted job-blob ledger remains unimplemented. Managed expiry does not erase every native receipt copy or export.

Current-head CI is tracked on [PR #1](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1). This local macOS result does not assert a Linux pass or close the remaining [release gates](../../../docs/integration/RELEASE_CHECKLIST.md). Historical [combined qualification](../20261209-combined/README.md) remains tied to its own revision.
