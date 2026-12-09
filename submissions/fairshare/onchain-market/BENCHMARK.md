# Compute-market benchmark

## Measured local validator execution

One run at implementation revision `8cd83f13a2a0968676ef49630db17dc4c2959d10` used four local macOS validator processes, four secure loopback mock gateways and SQLite per validator. Ten timed blocks finalized four signed offers each at a target cadence of 500 ms. The interval averaged **500.89 ms**. End-to-end finality from constructing transactions to recording the certificate on all available replicas was **19.50 ms** at the median and **25.04 ms** at the maximum. The observed throughput was **8.84 transactions/s** at this offered load. Replica database and WAL files grew **1,433,760 bytes** over the sample. Across the four processes, OS-reported peak RSS was 49.4–50.1 MiB. Cumulative CPU time since the respective validator process started was 218–380 ms. The restarted replica's counters start at its restart. This is a fixed-rate sample on one host with simultaneous local qualification activity.

The verifier replayed all **43 certified blocks** and independently confirmed the 100,000-credit issuance and closing balances. The public and confidential municipal jobs used the executive agency and cost two credits each. The special-category job remained at the municipal site, with a one-credit intra-organisation charge. Unused escrow was released. The final municipal balance was 14,996 credits and the executive agency balance was 25,004 credits. The ministry and province closed at their initial 40,000 and 20,000 credits. The synthetic overload exercise observed a borrowed share, deferred ordinary work and retained a place for a critical local reservation.

Reproduce with the [demo and audit commands](README.md#start-and-verify). The reported interval is a measured result for these blocks, rather than a throughput ceiling. The inference workload is synthetic.

## Simulated placement and escrow on scenario samples

```bash
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m inferentienet.onchain_market.evaluate --out /tmp/onegov-sample-a.json
.venv-secure/bin/python -m inferentienet.onchain_market.evaluate --out /tmp/onegov-sample-b.json
cmp /tmp/onegov-sample-a.json /tmp/onegov-sample-b.json
```

All four modes see the same three isolated slots per scenario, at 09:30, 10:30 and 17:30. This spans the enforcement, ministry outage and grid-congestion overlays. Each source row supplies one probe per started 120 requests, capped at six. Token estimates are bounded to the prototype's input and output limits. Each slot has a reduced reference-work budget proportional to the site's catalogue rate and scenario availability. Bids use identical caps within the market mode, with credits priced from the fictional catalogue. Slots are independent and reserve work without simulating its completion. Mode totals below are placements out of offered probes.

| Scenario | Local only | Naive federation | Coordinated fair-share | Credit market |
|---|---:|---:|---:|---:|
| Werkdag | 189/615 | 615/615 | 311/615 | 308/615 |
| Piek uitvoering | 189/615 | 615/615 | 311/615 | 308/615 |
| Handhaving | 189/617 | 617/617 | 311/617 | 308/617 |
| Netcongestie | 178/615 | 615/615 | 308/615 | 303/615 |
| Storing ministerie | 167/615 | 615/615 | 291/615 | 288/615 |
| Drukke dag | 178/617 | 617/617 | 308/617 | 303/617 |

No sampled placements violated classification. In the combined sample three critical probes were offered. The naive planner estimated all three within the delay objective. The other modes placed none within the objective under this reduced-slot capacity model. The isolated pressure demo above exercises the critical reserve under a separate curated load. Probe counts are capped, which can suppress the demand multiplier's effect in the peak-day sample.

The [machine-readable comparison](scenario-samples.json) includes counts by organisation, deferral and refusal, modeled reserved and offered work, p50/p95/p99 of planned delay for placed jobs, and market escrow. The naive baseline can place work beyond the available reference-work capacity. Percentiles have different admitted sets across modes. Neither inference completion nor physical GPU usage, energy or latency is measured by this comparison.
