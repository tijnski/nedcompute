# Block-driven market evidence

## Sustained local qualification

[Machine-readable benchmark](benchmark.json), executed at `b38fbc8be1a1e2e177bb3cb7a81fbef76715c50a`. One Mac15,6 with arm64 macOS 26.6.2, CPython 3.15.2 and OpenSSL 3.5.10 hosted the four validator process slots and secure mock gateways. A separate local qualification run shared the machine during measurement. The measured workload phases totaled 100.134 seconds, excluding bootstrap and transition boundaries.

- 200 certified blocks. Across 196 within-phase interval observations, 177 were within 475–525 ms (90.3%). Median block intervals ranged from 499 to 501 ms. The longest observed interval was 606 ms.
- The initial 20.057-second no-inference phase recorded 40 certified blocks. The four startup offer transactions ran during that phase, so at least 36 blocks were empty.
- Under a 6 requests/s burst with one validator and one provider unavailable, 40 blocks certified with three votes. Median/p95/p99 block intervals were 501/518/528 ms and finality was 65.76/197.51/432.89 ms. The phase recorded 16.06 transactions/s, approximately 5.24 allocations/s and a peak of 15 pending jobs.
- All 200 original mock requests settled for 355 credits, with 5,400 of 5,400 original milli-RWU completed on time under the submitted deadlines. Allocation wait p50/p95/p99 after bid certification was 0/9,498/17,501 ms. Completion from bid certification was 597/10,178/18,474 ms. TTFT and physical GPU utilisation were unavailable.
- The largest sampled canonical active state was 243,473 bytes. At least 116 terminal jobs had been compacted by the drain phase. The measured directory grew from 6,502,056 to 35,603,859 bytes, including independent validators, SQLite WAL, audit/runtime and encrypted vault storage. Outstanding obligations are retained separately in active state.
- Peak reported validator RSS spanned 51.6–55.8 MB. CPU observations were 977–3,579 ms in the surviving process generations. The restarted validator's CPU counter begins at its new process start. Replay and all four independent states matched.

Stage allocation counts use sampled certified state and can omit allocations at stage boundaries. Settlement totals use the certified ledger after the drain.

## Paired virtual-time evaluation

[Machine-readable comparison](comparison.json), executed twice and compared byte for byte at `5ec30b5eeffc16683e46d4ce32b759eb477d1ff0`. The six modes in each of 13 scenarios use one stratified offered manifest, the same physical capacity bounds and receiver completion model. The inherited evaluator attributes completed original work once and keeps refusals, outstanding work and unknown outcomes in the denominator.

On the normal-day sample, the block market delivered 56.01% of original work on time, matching fair-share federation in this model. In the mixed-priority scenario, the block market delivered 68.15% and Automatic delivered 46.88%. In the special-category shortage, all modes delivered 0% and no remote capacity served the owner-only work. The budget-exhaustion case retained the 12 blocked ministry requests in the denominator. Modelled outcomes reflect the short relative horizon and the sampled workload, with no universal performance ordering implied.

## Evidence matrix

- **Implemented and unit-tested** — Exact tariffs and one-step rounding, funding across the full hierarchy, multiple same-block allocations, deterministic price and tie ranking, carryover and expiry, grants and revocation, provider compatibility, local protection, reclaim, future offers, unresolved liabilities, persistent vote locks and state beyond the original 64 KiB limit.
- **Integration-tested with mock inference** — Authenticated chat submission, server-side classification, owner-only dispatch, native hybrid receipt verification and checkpoint inclusion, certified settlement and refund, browser display, same-root replay, one-validator catch-up, two-validator quorum loss and restart without duplicate execution.
- **Simulated** — The 13 paired scenarios, configured capacity and service-rate inputs, and the original-work evaluation of virtual completions.
- **Live-verified** — Continuous certification, durable recovery and mock execution were observed on one local host. The benchmark includes startup, transaction load, an outage and sustained certified clearing.
- **Not available in this profile** — Physical and paid external adapters, cross-host validator operation and independent key custody, hybrid validator votes, first-token metrics, and confidential Groth16 settlement. Existing v1 and confidential-audit entry points remain separately qualified.
- **Blocked** — Hosted validation on PR #14 reached no workflow steps. GitHub reported that payment or spending-limit configuration prevented the runner from starting. The clean local gate is a separate check. [GitHub runner](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48398264709/job/148640590496)

## Clean repository qualification

`bash tooling/scripts/qualify.sh` exited 0 from a clean detached worktree at
`5ec30b5eeffc16683e46d4ce32b759eb477d1ff0`. It passed 488 pytest tests with no
skips, 22 trust tests, both 18-report scenario passes with byte-identical
artifacts, Chromium checks, the offline secure runtime demonstration and
independent verification of seven audit blocks and three Groth16 proofs in the
separate confidential-audit profile. Ruff, Go verification, the Git secret scan
and the locked-dependency audit also passed. The local log SHA-256 is
`c5afc586c5797cda66a02694baaf78d43efdd36866c45293611833c0f33f60ad`.
The later evidence commit contains documentation and results only.
