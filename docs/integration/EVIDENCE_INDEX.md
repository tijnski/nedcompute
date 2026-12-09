# Submission evidence index

**Modes:** the gateway demo uses deterministic inference responses served by actual loopback HTTP. Simulation uses fictional workload/capacity inputs. Trust and PQ demos use synthetic local ledgers and self-generated keys. Each evidence set records its executed revision. Run the version under review with the commands in the [quickstart](../../README.md#quickstart).

| Claim | Implementation and reproducibility |
|---|---|
| M1 · Local and external routes | [Canonical demo](../../submissions/fairshare/demo.py), [combined runtime test](../../tooling/tests/test_combined_runtime.py), [actual browser consumer test](../../tooling/tests/test_runtime_dashboard.py). |
| M2 / S1 · Explainable inputs and rules | [Policy catalogue](../../data/policy.yaml), [router](../../tooling/inferentienet/router.py), [schema](../../submissions/fairshare/contracts/snapshot.schema.json), [routing inputs](../routing-criteria.md). |
| M3 / S2 · Cooperation covenant with accession and SLA | [Governance design](../team/GOVERNANCE.md) identifies accountable origin and receiver roles, voting, dispute escalation and pilot limits. |
| M4 · Bound capacity, lend idle share and reserve critical work | [Admission rules](../../tooling/inferentienet/admission.py), [lifecycle stress suite](../../tooling/tests/test_fairshare_state_machine.py), [native evidence](../../evidence/integration/1a9ed44/scenarios/comparison.json). |
| M4 / C2 · Two-sided settlement | [Synthetic trust demo](../../submissions/fairshare/trust/demo.py), [store tests](../../submissions/fairshare/trust/tests/test_trust.py), [tariff example](../team/GOVERNANCE.md#settlement-m4-c2). Operational invoices and usage are unknown. |
| M5 · Open-source delivery | [Code licence](../../LICENSE) and [data licence](../../LICENSE-DATA) preserve upstream terms. Public repository and Alkemio entry are owner gates. |
| S3 · Failure recovery and reproducibility | Canonical demo stops and restarts a real listener. [Qualification](../../tooling/scripts/qualify.sh) runs with a clean checkout and repeats every scenario. [Google Cloud CI recovery](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48281378269) applies to `25d2191`. |
| C1 / C3 · Interoperability and scale | [Governance](../team/GOVERNANCE.md#interoperability-and-scale-c1-c3) covers the four EIF layers, joining and a future metadata distribution design. |
| Signed identities, announcements, receipts and audit | [Trust tests and reproduction](../../submissions/fairshare/trust/README.md), [semantic replay](../../submissions/fairshare/trust/SEMANTIC_AUDIT.md). Gateway transport and ledger enforcement are open. |
| Hybrid receipts, checkpoints and downgrade resistance | [Atomic receipt tests](../../tooling/tests/test_post_quantum_receipt_bridge.py), [semantic tests](../../tooling/tests/test_post_quantum_semantic.py), [Agent 6 evidence manifest](../../evidence/post_quantum/integration_v3/manifest.json), [TLS loopback proof](../../tooling/inferentienet/post_quantum/tls_demo.py). |
| Dashboard metrics and access | [Evaluation validation](../../submissions/fairshare/dashboard/evaluation_view.py), [browser test](../../submissions/fairshare/dashboard/test_evaluation_view.py), [historical screenshots](../../evidence/integration/8afb969/browser-fde8b85). |
| GreenPT EU | [Sanitised HTTP 402 receipt](../../submissions/fairshare/runtime/evidence/424edb91-d8b7-4479-895d-43590949159f.json), [bounded profile](../../submissions/fairshare/runtime/README.md). Live generation remains unverified. |

The jury's potential differentiators are explainable local control, hard receiver limits, reproducibility of trade-offs and a concrete administrative design. Lead with the actual mock routes and benchmark evidence. The synthetic audit and PQ work are supporting proofs. [Official criteria](../judging-criteria.md) · [Three-minute flow](../team/DEMO.md)
