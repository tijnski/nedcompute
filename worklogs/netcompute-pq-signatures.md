# Worklog: hybrid signatures on the ledger

Branch `hackathon/netcompute-pq-votes`, stacked on `hackathon/netcompute-demo`. Draft PR against that branch. Not merged, not deployed.

## Assignment

Owner's priority list of 9 December 2026, P1: post-quantum validator signatures; the list also asked to sign ledger transactions and validator votes hybrid.

## What was added

Opt-in Ed25519 + ML-DSA-65 signatures on validator block votes (`validators_pq` in the genesis) and on actor transactions (`pq` fingerprint on the actor record), for the market and the audit ledger profile. The live profile turns both on for its two ledgers. Description, sizes and limits: `submissions/fairshare/onchain-market/README.md`, section "Hybrid signatures on the ledger (opt-in)". Tests: `tooling/tests/test_ledger_hybrid_signatures.py`.

A genesis without the new keys is unchanged. An independent reviewer confirmed this with a differential run: chain identifier, state roots, transaction bytes, block digests and votes are byte-identical before and after.

## Shared files changed: for the integrator and owners

`tooling/inferentienet/onchain_market/protocol.py`, `chain.py`, `state.py`, `demo.py` (market workstream); `tooling/inferentienet/confidential_audit/ledger.py`; `tooling/tests/confidential_audit_support.py`; `docs/integration/CURRENT_ARCHITECTURE.md` (one table row); `submissions/fairshare/zk-audit/DATA_INVENTORY.md` (one row). Pull request #6 changes `chain.py`, `demo.py` and `state.py` too and will conflict.

One change affects classical chains in principle and not in effect: the sequencer completes a prepared block when the resubmitted transactions are equal apart from their signature bytes. Ed25519 signatures repeat, so for a classical chain this is the comparison it already made.

## Open points

1. No key rotation and no custody; validator and actor keys are generated in process memory.
2. A block holds six hybrid transactions at most; a larger one is refused at proposal as `block_too_large`.
3. The Groth16 proofs are not post-quantum.
4. A partially prepared block that nobody completes still halts a ledger.

## Observed results

`tooling/scripts/qualify.sh` from a clean detached worktree of `ce3b168`, exit status 0, on 9 December 2026 on an Apple M3 Pro with Python 3.15.2 and Go 1.26.8: static checks passed, Gitleaks found no leaks in 112 commits, `pip-audit` found no known vulnerabilities, 494 Python tests passed with 0 skipped (483 on the branch below plus 11 in `test_ledger_hybrid_signatures.py`), 22 trust tests passed, the scenario replay reproduced byte for byte, every browser check passed including the live pages, the confidential-audit demonstration verified, and the live profile selftest finished both job paths on hybrid ledgers. That commit holds all code and documents; the commit after it only adds this record.

Also observed: all 128 combinations of organisation, class, tier and task in one live session with hybrid ledgers finished without a failed job; 45 open-class jobs completed before the market ledger reached its state budget. Measured sizes: a hybrid transaction is 10,559 bytes larger than the classical one; a certificate of four hybrid votes is 27,147 bytes; the state grows by 72 bytes per actor.

Not run: the hosted workflows.
