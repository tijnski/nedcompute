# On-chain compute market integration handoff

The isolated `hackathon/onchain-compute-market` worktree starts at the qualified portal merge on `hackathon/integration`. Review the market change against that branch. Keep the existing cumulative PR and default offline launcher intact.

- Scheduler and runtime remain authoritative for admission. The new adapter binds actual execution to the certified reservation and keeps uncertain dispatches fenced.
- Trust and PQ components supply the existing secure gateways, audited native receipts, hybrid signatures and Merkle implementation. Validator votes use Ed25519 and a separate domain. Both hybrid signatures are required for settlement.
- Dashboard ownership remains with the portal team. The market mounts two optional read-only routes and uses the existing stylesheet, source markings and snapshot. An admin UI will require a separately agreed authorization contract.
- Release target is the synthetic vertical slice. The known fault, privacy, market and legal limits are recorded in the [implementation guide](../submissions/fairshare/onchain-market/README.md).
