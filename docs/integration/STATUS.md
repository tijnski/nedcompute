# Integration status

[Draft PR #1](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1) tracks `hackathon/integration`. Official upstream is `govtechnl/onegov3-inferentie-netwerk@c81608da3e368592b72e409346fea0f96d481634`. The prototype is suitable for a labelled mock demonstration. Final submission and production use remain gated by the [release checklist](RELEASE_CHECKLIST.md).

- Seven active contribution branches are integrated. The latest post-quantum batch adds a transactional receipt bridge and a three-of-four semantic checkpoint quorum on synthetic ledgers.
- Strict peer status now requires the existing peer identity. The policy still checks local-only `bijzonder` at the receiver. The demo exercised a real loopback gateway outage and restart, alongside automatic peer inference and the runtime-backed dashboard.
- The evaluator retains native attempts and the simulator's cutoff evidence. All nine initial native-history reports verified on `1a9ed440001edfc4db703678d60fd3ef77cb6250`. Full local qualification on `aef7b9a689f1e3a05a4d077a0f1c372442902a34` passed 302 tooling and 22 trust tests with zero skips, verified Chromium and reproduced eighteen reports byte for byte. [Exact local evidence](../../evidence/integration/aef7b9a/README.md)
- Google Cloud CI recovered on `25d21918ed10f6e14c1af5c9f295081b64a55ee8`. The scoped eight-vCPU Linux runner passed 270 tooling tests, 22 trust tests and nine verified scenario reports. The expanded qualification workflow has its own exact-head gate. [Recovery run](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48281378269)
- The GitHub-hosted `validate` job remains blocked at job startup by account billing/spending. The existing Google Cloud App, standard pool and one-runner cap are used through the one authorized integration workflow. The high-CPU pool and Mac mini workloads were outside the qualification run.
- GreenPT EU model discovery authenticated. The one live request returned HTTP 402. The offline demo explicitly selects mock execution. [Sanitised provider request evidence](../../submissions/fairshare/runtime/evidence/424edb91-d8b7-4479-895d-43590949159f.json)

## Benchmark interpretation

Same-input policy 0.2 simulations use the share of all originally offered reference work completed within its tier norm. On `drukke-dag`, naive reached **53.28%**, coordinated **51.71%** and fair-share **49.98%**. The execution agency's interactive results were **30.78%**, **26.04%** and **23.39%** respectively. Ministry, province and municipalities each reached 100% on interactive work in the two coordinated modes. The fair-share trace records 53,617 attempts for 7,936 original chunks. The scheduler still needs a throughput improvement that preserves receiving caps, classification and priority. The simulated workload units cannot establish physical accelerator or energy savings.

## Maintainer handoff

The [agent matrix](AGENT_MATRIX.md) records ownership and available tips. [Blockers](BLOCKERS.md) records exit evidence and owners. [Decisions](DECISIONS.md) documents the trust branch selection, strict capacity access and evaluator compatibility.
