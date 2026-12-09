# Three-minute demo plan

**Rehearsed components:** inherited federation mock demo and six scenario results; the complete timed pitch and new combined system have not been rehearsed. Use the already saved outputs or rerun locally. No new live or UI capability is claimed on this branch.

| Time | Show | Status |
|---|---|---|
| 0:00–0:25 | Problem: isolated peaks vs idle capacity; four independent gateways, owner decides policy | Architecture proposal |
| 0:25–1:05 | Run inherited federation mock demo: uitvoering bijzonder stays uvo-rc1, gemeenten vertrouwelijk routes to uitvoering, overload shifts route to ministry, forbidden bijzonder from gemeenten is HTTP 403 | Mock-tested; [actual log](../../evidence/evaluation/baseline/federation-demo.log) |
| 1:05–1:45 | Open busy-day comparison and per-origin interactive shares; explain denominator includes all original work. Naive 53.28%, coordinated 51.71%; other members protected but uitvoering suffers | Simulated, evaluated; [reports](../../evidence/evaluation/scenarios/comparison.json) |
| 1:45–2:10 | Show proposed weights/borrowing and future dispatch reclaim; compare fair-share only after a combined successful run | Not available here; label design explicitly |
| 2:10–2:35 | GreenPT EU real public demo only if agent 2 has verified the pinned EU model and bounded live run; otherwise show a clearly marked offline mock and EU adapter design | Live not verified here; no simulated response presented as real |
| 2:35–3:00 | Covenant + SLA, receiver control, priority and two-sided settlement, local-sensitive boundary, no physical GPU savings claim | Governance proposal |

From repository root:

~~~bash
cd tooling
.venv/bin/python examples/federation_demo.py
cd ..
tooling/.venv/bin/python submissions/fairshare/evaluation/verify_reports.py evidence/evaluation/scenarios
~~~

Both commands were executed (verification on evaluator revision, demo on baseline). Running the simulation instead of loading the saved report is optional. Offline fallback: open the saved [mock route log](../../evidence/evaluation/baseline/federation-demo.log), [naive busy-day report](../../evidence/evaluation/scenarios/drukke-dag/naive/report.json), [coordinated busy-day report](../../evidence/evaluation/scenarios/drukke-dag/coordinated/report.json) and [governance proposal](GOVERNANCE.md). If agent 3 later demonstrates the fixture UI, label fixture=true; do not treat it as an actual snapshot. Never show secrets, prompt/answer bodies or private government data. No separate pitch deck or submission is created by this branch.
