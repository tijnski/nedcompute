# Implementation and qualification evidence

## Revision and environment

Implementation and benchmark source `5acb2426aefdd3c7f1b257b1d76a75f32b45d29f` on integration base `b413677dfaa3b2603b299a272a729a66f7b68adb`. Four local secure mock gateways, four separate validator processes on the same Mac, one consistently audited ingress, Python 3.15.2 and OpenSSL 3.5.10. No production service, external provider execution or paid credit purchase was involved.

## Client compatibility

- Python OpenAI 3.66.0 passed discovery, JSON and SSE. The focused suite exercised the real installed SDK against HTTP.
- JavaScript OpenAI 7.71.0 on Node 25.8.2 passed discovery, JSON and SSE.
- cURL 8.7.1 passed authenticated model discovery.
- LangChain `langchain-openai` 1.8.8 passed `ChatOpenAI.invoke` and `stream` using the gateway base URL.
- Open WebUI 0.14.0 on Python 3.12.13 passed local sign-in, model discovery, JSON and SSE through its running server. The isolated installation used `OPENAI_API_BASE_URLS`, `OPENAI_API_KEYS`, separate local data, offline mode and disabled Ollama. Additional UI features may send request parameters outside this profile.
- Mobile Chromium at 390 × 844 loaded authenticated organisation status and decrypted content under an exact receipt grant after SIGHUP. The same receipt failed full-content access under its initiating service credential. Offline verification checked both signatures against the operator-provisioned gateway public key.
- OpenAPI 3.1 validation passed. Compatibility runs used synthetic text. The focused test and benchmark use the exact executable revision above. The SDK and browser smoke runs started from the equivalent HTTP surface before the final receipt-provenance-only adjustment.

## Integration and failure tests

Seven automated MVIA cases passed on the implementation revision. They exercised signed token enrolment and rejection, malformed role and approval lists, agent pseudonyms, encrypted original and effective input, buffered SSE, idempotency, cross-organisation denial, real hybrid-mTLS routing, local-only rejection, native bypass denial, vault input and result failures, loss and restoration of two validators, and two process-death points around staging. In the proof and pruning test the same certified Groth16 chain independently replayed after the managed private objects were removed.

Independent replay of the gateway launcher's final public export also verified four certified blocks and two proofs after the browser and Open WebUI smoke runs.

The prototype keeps the native execution fence and avoids an automatic re-execution after ambiguous acceptance. Process-death tests verify the audit journal's recovery logic using the persisted registry, vault and worker environment. The demo launcher starts fresh generations. Restart with unresolved remote work still needs supervised runtime reconciliation and independent operational testing.

## Existing qualification

The repository qualification ran 475 Python regression tests and 22 separate trust tests successfully on executable revision `5acb2426aefdd3c7f1b257b1d76a75f32b45d29f`. Ruff, the Go module and static checks, repository secret scanning, and dependency auditing passed. A prior concurrent run hit a 300 ms governance-proposal timing assertion that passed in isolation and in the successful regression run. Scenario, browser and independent demo stages passed on clean evidence commit `1ebc2c729463af20dc560bf251fd4f10583823f9`, which carries identical executable code. All 18 reports reproduced byte for byte, the existing Chromium suites and actual mock runtime integration passed, and independent replay verified seven certified audit blocks and three proofs after pruning. The two successful phases together cover the local qualification script.

## Benchmark

[Raw observation](benchmark-macos-m3-pro.json) · [Reproducer](benchmark.py)

One MacBook Pro `Mac15,6`, Apple M3 Pro with 12 logical CPUs, macOS 26.6.2 arm64. The run issued 24 requests, each 137 JSON bytes, from four concurrent loopback clients. Each used buffered SSE, normal priority, the hybrid secure mock provider path and mandatory audit. Another regression workload was active on the host. Timings are descriptive, with a small sample. Model and token-generation throughput are unavailable.

- Throughput **32.21 requests/s**. Buffered time to first content was **113.07 / 201.84 / 233.12 ms** at P50/P95/P99. Completion was **113.10 / 201.86 / 233.14 ms** at those percentiles.
- Durable vault staging medians were **0.68 ms input**, **0.80 ms output** and **0.87 ms receipt**. The isolated 3,840-byte AES-256-GCM-SIV encryption median was **5.71 µs**. All gateway requests kept encryption and durable I/O enabled.
- Median block finalization was **28.16 ms**. Three 8-row BLS12-381 Groth16 proofs reached certified history in **1.64 s** after the HTTP run. Individual solve/prove times were **309–388 ms**. Worker self-verification was **1.03–1.09 ms**. Independent whole-chain and proof replay took **79.1 ms**.
- The vault contained **382,545 ciphertext bytes across 102 objects**. The injected-clock sweep removed all 102 objects at approximately **1,649 objects/s**. This measures the managed origin vault, including private accounting and proof-opening objects, with no validator blob copies.

## Review

**Repository standards.** The review found prompt decryption before the disclosure scope check, a race in receipt finalization, and effective-policy handling missing from replay. The follow-up checks a scope tag before opening content, serializes signing and rechecks the effective task and policy version. The branch adds its entry point to the root profile index. Shared runtime and portal seams need owner review.

**Specification.** The review found malformed grant collections, agent-ID conflation, an unlinked durable output window and missing error receipt IDs. The follow-up validates typed roles and approval references, isolates agent pseudonyms, restores durable output to the unknown attempt after process death, and returns a receipt reference on signed failure. Full distributed storage and confidential credits, live provider capabilities, expanded FinOps and independently run recovery remain open.

## Hosted CI

GitHub hosted validate on `5acb242` exited before execution. Its annotation reports an account payment or spending-limit blocker and the job has zero executed steps. [Hosted job](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48368266845/job/148533094947)

## Credit clearing and validator replicas

Executable revision `710319c2356b5d4baf52a5514b52f5068c54c382`. The 11-case gateway suite and the full `tooling/scripts/qualify.sh` run passed. The latter covered 475 existing regression tests, 22 trust tests, 18 byte-identical scenario replays, Chromium browser suites, and independent verification of seven blocks and three proofs after pruning in the existing audit demo. Ruff, OpenAPI validation, dashboard JavaScript syntax, dependency auditing and repository secret scanning also passed.

With both extensions enabled, eight synthetic Python SDK completions produced a certified audit invoice for 16 fictional credits. The existing market moved 16 credits from `gemeenten` to the configured clearing organisation `ministerie`. The payer balance was 14,984. Independent replay verified one market block, five audit blocks and one Groth16 proof, and conserved all 100,000 issued credits. Four validators held the 1 MiB encrypted sidecar. The authenticated Dutch portal showed both results in mobile Chromium at 390 × 844.

Focused tests rejected duplicated and modified invoices, wrong-organisation settlement, and a block without available ciphertext. A prepared market block resumed without a second debit, and a lost replication acknowledgement did not create a second blob. A validator returned from offline state and repaired its copy through certified history. A five-second lab expiry triggered idle pruning on all four validator processes. The test inspected the managed rows and database/WAL bytes, rejected reinsertion, and independently replayed the same certified history. A separate earlier-erasure case revoked the origin key while ciphertext still existed, denying recovery.

All validator processes ran on one Mac. This run exercised the single-recipient invoice. The launcher creates fresh generations. The tests exercised retry on retained state. Independent restart operations, cross-host validation and unmanaged backups remain unqualified. [Operator guide](SETTLEMENT-REPLICAS.md)

## Funded request escrow and provider payouts

Executable revision `407c93b745b1f81120bc09dfc375c8fc720803e1` passed the 14 gateway integration cases on macOS 26.6.2 arm64 with Python 3.15.2 and Go 1.26.1. The three escrow cases verified refusal before dispatch on an exhausted pool, idempotent SDK admission, invalid allocation attestation rejection, the five-billable-request minimum for each of two providers, recovery from lost market acknowledgement and expiry of the individual link for an unresolved hold. Ruff, OpenAPI validation and JavaScript syntax checks passed.

A separate CLI run enabled `--escrow-credits 2000 --replicate-blobs`. Eight official Python SDK requests produced a payout of 16 fictional credits to `uitvoering`, leaving 1,984 available and zero reserved. Replay verified two market blocks, five audit blocks and one Groth16 proof. Market balances and the remaining pool conserved all 100,000 issued credits. Four validators held the ciphertext. An authenticated 390 × 844 Chromium session displayed the Dutch escrow, payout and replica states.

`tooling/scripts/qualify.sh` completed at the same executable revision with 475 Python regressions, 22 trust tests, 18 byte-identical scenario replays, Chromium checks and independent replay of seven certified audit blocks and three proofs. The provider split and provider-level minimum rely on the registrar's dual-signature attestation. The proof covers the aggregate charge. Funding, metering and providers were synthetic. External payee enrolment, pool top-up and withdrawal, multi-origin allocation, and operator reconciliation of uncertain holds remain outside this qualification.
