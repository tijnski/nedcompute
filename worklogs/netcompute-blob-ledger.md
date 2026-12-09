# Worklog: blob ledger

Branch `hackathon/netcompute-blob-ledger`, stacked on `hackathon/netcompute-pq-votes`, which is stacked on `hackathon/netcompute-demo`. Draft PR against the branch below it. Not merged, not deployed.

## Assignment

Owner's priority list of 9 December 2026, P1: "On-chain encrypted blob ledger: encrypted storage with 30 days of retention".

## The decision this needs from the owner

A ledger cannot delete, so the ciphertext is not written into blocks. The ledger commits to digest, fixed size and expiry; the validators hold the ciphertext as a sidecar of the block and delete it at the expiry, at most 720 hours later; the key stays in the organisation's vault. Design, rules and limits: `submissions/fairshare/zk-audit/BLOB_LEDGER.md`. If the owner wants the ciphertext inside the blocks themselves, that is another design with another retention statement.

## What was added

An optional `blob_ledger` rule in the audit-ledger genesis, the transaction kind `blob`, sidecar transport and expiry in the quorum log, replication and recovery in the audit pipeline, and the wiring in the live profile (replica facts on the last step of a job, the commitment in the explorer). Without the genesis option nothing changes. Tests: `tooling/tests/test_confidential_audit_replicas.py`.

## Shared files changed: for the integrator and owners

`tooling/inferentienet/onchain_market/chain.py` (market workstream: optional `Rules.sidecars`, validator storage, `Network.finalize(..., sidecars=)`); `tooling/inferentienet/confidential_audit/ledger.py`, `journal.py`, `pipeline.py`, `deploy.py`; `submissions/fairshare/zk-audit/RETENTION.md`, `DATA_INVENTORY.md`, `ADR.md`, `README.md`, `REVIEW.md`; the live profile files of the two branches below. Pull request #6 changes `chain.py` too and will conflict.

`Registrar.erase` gained one statement inside its transaction and one call after it. Every existing lifecycle test passes unchanged.

## Review

A second automated reviewer found two High and seven Medium issues in the first version: `submissions/fairshare/zk-audit/REVIEW.md`, section "Second review". All are fixed or narrowed with regression tests. Residuals are listed there and under "Limits" in the design document.

## Open points

1. Deletion at a validator cannot be verified by the organisation. Past its expiry a validator holds ciphertext without a key.
2. A prepared block that nobody completes still halts the ledger; a vote now includes receiving and storing up to a megabyte.
3. Without a cadence the ledger shows which intervals have no replica; the expiry dates the earliest event of an interval to the hour.
4. An erasure that arrives while a replica is being placed can find ciphertext already on its way, without a key.
5. About half a megabyte per validator per interval at 64 rows. The live profile makes one interval per job, so a long session uses disk accordingly; the scratch directory is removed when the launcher stops.
6. No external review.

## Observed results

`tooling/scripts/qualify.sh` from a clean detached worktree of `41d1cb5`, exit status 0, on 9 December 2026 on an Apple M3 Pro with Python 3.15.2 and Go 1.26.8: static checks passed, Gitleaks found no leaks in 119 commits, `pip-audit` found no known vulnerabilities, 508 Python tests passed with 0 skipped (494 on the branch below plus 14 in `test_confidential_audit_replicas.py`), 22 trust tests passed, the scenario replay reproduced byte for byte, every browser check passed including the live pages, the confidential-audit demonstration verified, and the live profile selftest finished both job paths with hybrid ledgers and replicas. That commit holds all code and documents; the commit after it only adds this record.

Also observed on the code of this branch:

- All 128 combinations of organisation, class, tier and task in one live session of the 8-row circuit, with hybrid ledgers and the blob ledger: finished in 11.2 s without a failed job; 45 open-class jobs completed before the market ledger reached its state budget.
- The 64-row circuit in a browser against the real session: each job finished 2.3 to 2.8 s after the click and its last step showed the replica at four validators, 528,384 bytes, expiring after 719 hours; the explorer showed the signature profile of both ledgers.
- The live tests were run three times in a row after a race in one test was removed (it compared the explorer with a history read a moment later).

Not run: the hosted workflows. The last round of fixes, after the reviewer's follow-up, was tested and not reviewed again.
