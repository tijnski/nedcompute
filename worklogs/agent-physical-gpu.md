# Physical GPU workstream

Base `b413677dfaa3b2603b299a272a729a66f7b68adb`. Branch `hackathon/physical-gpu-runtime`. Primary evidence and reproduction live in the [physical evidence index](../evidence/physical-runtime/README.md) and [operating guide](../docs/integration/PHYSICAL_COMPUTE.md).

The worker changes add an opt-in genesis profile and physical settlement provenance. Existing genesis state and legacy transaction payloads remain replay compatible. Shared catalogue, policy, dependencies, snapshot schema and existing workflows were used without edits. The normal dashboard write boundary remains read only with a separate authorized synthetic demo handler. Review the worker profile and custody boundary before promoting the draft beyond synthetic use.

Owner/integrator decisions remain for independently provisioned worker identities and key custody, production receiver verification and reconciliation operations, CUDA qualification, provider budget and approvals, and the independently requested on-chain retention extension.

## Independent worker follow-up

Added the opt-in node ledger profile, local key enrollment, signed worker inventory and commands, node-side certified-state and workload admission, durable local replay protection and node-owned provider transactions. Existing market ledgers and the earlier benchmark remain versioned independently. The [live custody evidence](../evidence/physical-runtime/INDEPENDENT_WORKERS.md) identifies the replay export, physical workers and macOS confinement boundary.

## Distributed validator follow-up

Added the distributed market profile and authenticated validator RPC. Four configured hosts independently generate voting keys, own their SQLite ledgers and verify proposal roots before voting. The existing worker authorization path consumes 3-of-4 certificates. The physical exercise stopped one and then two validators, rejoined both, replayed the ledger and settled a streaming GPU workload with three validators. See the [four-host evidence](../evidence/physical-runtime/DISTRIBUTED_VALIDATORS.md).
