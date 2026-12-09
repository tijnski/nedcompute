# Agent 6 handoff: hybrid post-quantum security

- Branch: hackathon/post-quantum-security
- Source qualification commit: cd5c09b08cc7c61b6ca2d9447d7b2aa2424b36b8
- Base: a8696101ffeba74c7d691ece448dc39360c573f3
- Agent 5 source reviewed and exercised: c09a243038777c97bc7afbf9d6c8f5d36fe99477, independently extracted for read-only compatibility testing. No merge or cherry-pick.
- Local RDC environment: arm64 macOS, Python 3.14.7, cryptography 50.0.2 (OpenSSL 4.0.3 backend); TLS CLI OpenSSL 4.1.0.

## Observed qualification

54/54 focused tests passed (0 skipped) in 0.79 s, including actual Agent 5 source compatibility and loopback TLS. Full tooling suite: 110 passed (0 skipped) in 16.43 s. Ruff passed. See evidence/post_quantum/manifest.json and referenced outputs.

- Ed25519 + ML-DSA-65 dual signatures generated and verified, both required. Altered receipt, missing PQ signature, unknown profile, algorithm substitution, wrong key, malformed input, stale/replayed/revoked key and cross-context claims rejected.
- Owner-only SQLite registry with durable replay state, proof-of-possession enrollment adapter, trusted operator rotation/revocation. Concurrent replay test accepted exactly one.
- Adapter preserves Agent 5 receipt fields and reads actual legacy SHA-256 root for same immutable prefix; it never strips signatures to get legacy acceptance. SHA-384 v2 root and dual-root bridge verified against local entries.
- Actual loopback TLS 1.3 X25519MLKEM768 negotiated; verified synthetic localhost certificate; both directions of no-common-group rejected. Successful classical control separately measured. Classical ECDSA server certificate; no PQ endpoint authentication claim.
- Benchmark 500 repetitions per operation, warm-up 10. Median hybrid envelope signing 820.854 microseconds and verification 313.188 microseconds; p95 3068.167 and 884.958 microseconds respectively. Raw key pair public bytes 1,984; raw signatures 3,373. Example envelope 5,398 bytes. Extra JSON bytes from PQ signature field 4,425 vs an intentionally invalid counterfactual stripped envelope. Measured TLS hybrid handshake 3,349 bytes vs 1,079 bytes in classical control (+2,270). These are local synthetic measurements, not deployed throughput.

## Agent 4 techscan evidence index

| Claim | Implementation | Evidence |
|---|---|---|
| Hybrid signing and rejection of tampering/replay | tooling/inferentienet/post_quantum/signing.py and demo.py | evidence/post_quantum/focused-tests.txt, tampered-receipt.json |
| Agent 5-compatible payloads, legacy root unchanged | agent5_adapter.py and merkle.py | tooling/tests/test_post_quantum_agent5.py, focused-tests.txt |
| Hybrid TLS KEX verified; classical-only rejected | tls_demo.py | evidence/post_quantum/tls.json |
| Measured key/signature/time/wire sizes | benchmark.py | evidence/post_quantum/benchmark.json |
| Risk inventory, migration gates | submissions/fairshare/post_quantum/THREAT_MODEL.md | documentation, not a deployment claim |
| Reproduction, limits and interfaces | submissions/fairshare/post_quantum/README.md | evidence/post_quantum/manifest.json |

All file links above are relative to the repository root except short implementation/evidence filenames, which are in the named post_quantum directory. Full test and lint output in evidence/post_quantum/. Only synthetic demo data; no provider credentials, private keys or actual prompts.

## Integrator decisions and remaining work

1. Approve optional cryptography dependency and dedicated PQ CI qualification. The starter manifest and workflows are not changed; optional test modules explicitly skip absent dependencies; do not count skips as qualification.
2. Integrate with Agent 5's TrustStore as an asynchronous worker: both signatures + semantic validation + globally unique attempt IDs + event/replay commit atomically (or crash-safe equivalent). The branch tests demonstrate payload compatibility, not this combined state machine. No legacy fallback on required peers. Existing payer confirmation, dispute, settlement and global duplicate protections must be preserved; hybrid receipt actions not implemented.
3. Approve hybrid enrollment/rotation governance and independently managed keys; live certificates and production PKI not implemented. Bind a required profile to each peer out of band. Use one registry per network/ledger/receiver.
4. Implement SHA-384 compact proofs, persistent hybrid last-vote checks and 3-of-4 hybrid quorum. Retain v1 certificates. The current branch verifies individual hybrid checkpoint attestations, not a hybrid quorum.
5. The TLS demo is a local server/client with classical certificate authentication, not an integrated government gateway link. GreenPT is not verified for post-quantum transport or identity.
6. No changes to shared contracts, Agent 5 code, README or gateway. No public release, no deployment, no merge. Independent review, production performance and compliance remain pending.

Suggested jury language: "We independently demonstrated a crypto-agile hybrid signing profile and strict hybrid TLS key establishment on synthetic local peers, with receipt tamper/replay rejection and an explicitly versioned audit-root bridge. Integration into the runtime and production trust/PKI governance remains future work." Not "quantum-secure government network" or "proof of inference."

## Continuation: hybrid audit quorum and SHA-384 proofs

Source qualification commit: 2bcb2f0218339e5b8821198cc0f99f95571ce39f.
Agent 5 read-only source revision: 5a05ee5f571ea25aee6c952432419fc8cf1a5388.
This supersedes the earlier pending status for SHA-384 compact proofs and fixed-roster hybrid quorum/last-vote persistence.

- Implemented versioned compact inclusion and consistency proofs without changing existing v1 or v2 root bytes. Exercised 2,080 inclusion and 2,145 prefix-consistency cases over trees of 0–64 leaves, including malformed/tampered proof rejection.
- Added immutable, epoch/anchor-bound public audit roster of four distinct Ed25519 + ML-DSA-65 key pairs; three or four unique current dual-signature votes required. No legacy fallback.
- Each replica verifies its local dual-root prefix, migration anchor and signed durable prior vote; SQLite serializes vote creation and reuses an identical current vote. Rejects conflicting/truncated history, corrupted persisted vote, backwards signing time and cross-epoch substitution.
- Actual Agent 5 legacy certificate and separately executed registrar-bound semantic replay verified in the synthetic migration demo; legacy roots remain unchanged. Three hybrid replicas produced the next checkpoint with the fourth offline.
- Local demo: 16/16 checks true; 3-vote bundle 16,866 bytes; sequential vote generation 4.736 ms; quorum verification 1.147 ms. Single illustrative timing sample, not a production benchmark.
- Qualification: 81 focused tests passed in 1.31 s; 137 full tooling tests passed in 15.80 s; no skips; Ruff passed. See evidence/post_quantum/audit_v2/manifest.json and associated outputs.
- Remaining: atomic hybrid business acceptance with Agent 5, semantic replay bound to the hybrid vote profile, client-side retained checkpoint/non-regression, production epoch/revocation governance, rollback-resistant storage, live gateway transport and independent review. The certificate authenticates a log root, not model execution or consensus. Agent 5 and shared files remain untouched.

## Continuation: semantic audit, stateful consumer, atomic receipt bridge

Source qualification commit: dc86271af0d40a196da96469d2755f078a72b059.
Agent 5 read-only source revision: 5a05ee5f571ea25aee6c952432419fc8cf1a5388.

- Added a separate pinned hybrid semantic policy with an independent hybrid registrar authorizing the exact indexed legacy approval bundle and checkpoint. Each node independently runs Agent 5's real legacy business-rule replay and obtains a durable base vote for that exact snapshot, then signs a semantic vote binding the base vote, registrar manifest, policy and checkpoint. Paired 3-of-4 verification rejects missing PQ signatures, mismatched manifests/pairs, expired votes, duplicate nodes, root-only fallback and snapshot changes.
- Added a persistent consumer checkpoint tracker. It pins the certificate policy, retains and revalidates the last accepted bundle, and requires SHA-384 consistency from both configured anchor and retained checkpoint. Validly signed conflicting forks, historical regression, clock rollback and policy downgrade are rejected after restart. No hardware-backed rollback protection is claimed.
- Added opt-in atomic Agent 5 receipt bridge, using the original TrustStore business validators and independently signed legacy envelope with the same payload as the mandatory hybrid envelope. Hybrid replay state, legacy event and full hybrid sidecar evidence commit in one transaction on a synthetic primary database. Injected post-append failure rolls back every write; exact retries are idempotent and legacy-only claims cannot be retroactively upgraded. Concurrent submission produces exactly one acceptance.
- This is a compatibility bridge, not a native hybrid ledger. The original Merkle event root excludes the separate hybrid evidence. Semantic votes attest legacy replay, not independent replay or replication of the hybrid sidecar. Production gateway enforcement, hybrid payer-action/settlement format, key lifecycle governance, independently retained evidence, rollback-resistant storage and independent review remain pending. No changes to Agent 5 or shared gateway files.
- Qualification: 112 focused tests passed in 5.10 s; 168 full tooling tests passed in 19.57 s; zero skips; Ruff passed. Integration demo 11/11 checks true, including atomic rollback, retry, three-of-four semantic certification with fourth replica offline, missing PQ signature, policy downgrade and old-but-current certificate regression. Local illustrative sample: 195.502 ms for three sequential semantic votes, 8.509 ms for persistent consumer acceptance, 40,731 bytes for manifest plus six paired vote envelopes.
- Evidence: evidence/post_quantum/integration_v3/manifest.json, integration-demo.json, focused-tests.txt, full-tooling-tests.txt, lint.txt. Prior evidence is retained. No actual provider call, government peer deployment, BFT consensus, independent model-execution proof or production certification.
