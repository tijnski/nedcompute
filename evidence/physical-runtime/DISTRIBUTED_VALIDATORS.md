# Four-host validator qualification

The permissioned market used `onegov-market-distributed/v1` with the following four physical hosts.

- `ministerie` on an Apple M4 Mac mini.
- `uitvoering` on a Lenovo V14 running x86-64 Linux.
- `provincie` on a Raspberry Pi 4 Model B.
- `gemeenten` on a Raspberry Pi 5 Model B.

Each node generated its own Ed25519 voting key, served its own SQLite ledger over an authenticated loopback RPC reached through SSH, and persisted its vote lock. Only public enrollments were transferred. The MacBook controller held zero voting keys. All four services refused unsigned RPC.

The first block carried four votes. The second finalized after stopping the Pi 4, with three votes. Stopping the Pi 5 as well produced `quorum_unavailable` and left the committed head at height 2. Restarting the Pi 4 allowed three nodes to finalize height 3, and restarting the Pi 5 brought all four ledgers to the same certified head.

The independent GPU workers then streamed and settled live inference on both Macs. In a separate outage exercise, the M3 streamed and settled a job while the Pi 4 validator was stopped. Its settlement at height 55 carried signatures from `gemeenten`, `ministerie` and `uitvoering`. The Pi 4 replayed the certified range on restart. All four reported the same head and a fresh verifier replayed all 55 blocks, six settled GPU jobs and a conserved 100,000 credits. Genesis `16b3f00b7f139ee9493832402a61a35b2b93985a6c6b61761a7c4e136ec38ae3`.

The private local receipts directory `../netcompute-physical-receipts/distributed-validators/` contains the complete public-ledger replay and separate outage observations. The rehearsal used one sequencer on the MacBook and four separate machines for voting. This exercised machine outages and local key custody. [Setup and recovery procedure](../../docs/integration/DISTRIBUTED_VALIDATORS.md)
