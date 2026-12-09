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

All four modes see the same three isolated slots per scenario, at 09:30, 10:30 and 17:30. This spans the enforcement, ministry outage and grid-congestion overlays. Each source row supplies one probe per started 120 requests, capped at six. Token estimates are bounded to the prototype's input and output limits. Ordinary work retains the same 250 ms reference-work budget proportional to the site's catalogue rate and scenario availability. Each site also quotes aggregate outstanding capacity derived from its available rate over five seconds, capped by the market's offer limit. The regular budget is part of that aggregate, and the same configured external share still applies. The four modes use these same inputs. The market checks that the applicable share of the quoted rate can clear held and requested work by the deadline, including transfer time. The comparison scores critical latency using that estimate for all four modes. Bids use identical caps within the market mode, with credits priced from the fictional catalogue. Slots are independent and reserve work without simulating its completion. Mode totals below are placements out of offered probes.

| Scenario | Local only | Naive federation | Coordinated fair-share | Credit market |
|---|---:|---:|---:|---:|
| Werkdag | 189/615 | 615/615 | 312/615 | 309/615 |
| Piek uitvoering | 189/615 | 615/615 | 312/615 | 309/615 |
| Handhaving | 189/617 | 617/617 | 314/617 | 311/617 |
| Netcongestie | 178/615 | 615/615 | 309/615 | 304/615 |
| Storing ministerie | 167/615 | 615/615 | 292/615 | 289/615 |
| Drukke dag | 178/617 | 617/617 | 311/617 | 306/617 |

The combined sample places **3 of 3** critical market probes inside the five-second objective, with the highest estimated delay at **1,788 ms**. All three are modelled on the only eligible large-model government site, and no sampled placement violated classification. In the [earlier capacity-only profile](https://github.com/tijnski/onegov3-inferentie-netwerk/blob/3e8b7ea413594f193d6edf06242b34f59360ae6a/submissions/fairshare/onchain-market/scenario-samples.json), the site's 937.5 milli-RWU external budget was below even the first probe's 984 milli-RWU requirement. The regression test keeps that deferral. The updated result depends on the explicit capacity quote and represents a placement estimate for synthetic work. Probe caps can suppress the peak-day multiplier's effect in this sample.

The [machine-readable comparison](scenario-samples.json) includes counts by organisation, deferral and refusal, modeled reserved and offered work, p50/p95/p99 of planned delay for placed jobs, and market escrow. The naive baseline can place work beyond the available reference-work capacity. Percentiles have different admitted sets across modes. Neither inference completion nor physical GPU usage, energy or latency is measured by this comparison.
