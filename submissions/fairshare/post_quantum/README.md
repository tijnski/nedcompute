# Agent 6: opt-in hybrid post-quantum trust profile

**Scope:** standalone hackathon security prototype; synthetic data only. This is not a production security certification, not a change to the default gateways, and not a claim that GreenPT or the government network is quantum secure.

The independent implementation lives in tooling/inferentienet/post_quantum/. Agent 5's trust layer is not modified. The initial interface was aligned with Agent 5's distributed-trust revision c09a243038777c97bc7afbf9d6c8f5d36fe99477; the extended audit qualification uses 5a05ee5f571ea25aee6c952432419fc8cf1a5388.

## Reproduce

From the repository root, with Python and OpenSSL CLI available:

    python3 -m venv .venv-agent6
    .venv-agent6/bin/python -m pip install -e 'tooling[dev]' -r submissions/fairshare/post_quantum/requirements.txt
    .venv-agent6/bin/python -c 'from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey; MLDSA65PrivateKey.generate()'
    PYTHONPATH=tooling .venv-agent6/bin/python -m pytest -q -rs tooling/tests/test_post_quantum*.py
    .venv-agent6/bin/ruff check tooling/inferentienet/post_quantum tooling/tests/test_post_quantum*.py
    PYTHONPATH=tooling .venv-agent6/bin/python -m inferentienet.post_quantum.demo
    PYTHONPATH=tooling .venv-agent6/bin/python -m inferentienet.post_quantum.benchmark --iterations 500
    PYTHONPATH=tooling .venv-agent6/bin/python -m inferentienet.post_quantum.tls_demo

The TLS command fails, rather than switching to classical, if the required group is absent or not negotiated. On a host lacking a capable CLI, the TLS pytest case explicitly skips and is not TLS evidence. The base repository's dependency list deliberately remains unchanged; pytest explicitly skips the optional PQ modules without their dependency. For PQ qualification the import/key-generation precheck and zero relevant skips are mandatory. A backend unable to generate ML-DSA-65 cannot run the hybrid module.

To exercise the actual Agent 5 compatibility test before integration, use an isolated read-only extraction of that branch rather than merge it:

    git fetch origin hackathon/distributed-trust
    agent5=$(mktemp -d)
    git archive 5a05ee5f571ea25aee6c952432419fc8cf1a5388 submissions/fairshare/trust | tar -x -C "$agent5"
    PYTHONPATH="$agent5:$PWD/tooling:$PWD" .venv-agent6/bin/python -m pytest -q -rs tooling/tests/test_post_quantum*.py
    PYTHONPATH="$agent5:$PWD/tooling:$PWD" .venv-agent6/bin/python -m inferentienet.post_quantum.audit_demo

After the branches are integrated the extraction is unnecessary. The actual Agent 5 compatibility and migration cases skip if the real Agent 5 module is absent; the migration demo requires the latest semantic audit module and fails explicitly if absent; the remaining tests use explicit synthetic data and a ledger test double. No test sends data to GreenPT, uses actual government keys, or measures GPU usage.

## Architecture and wire contract

- OneGov application profile ID: onegov-ed25519-mldsa65-v1. Envelope schema: onegov-signing-envelope-v1. The profile is mandatory; the legacy signature format is not supported by this verifier. Future profiles need explicitly reviewed identifiers, algorithms, validation and policy, not wire-selected fallback.
- Both Ed25519 and ML-DSA-65 sign the **same** domain-prefixed canonical bytes. The authenticated body includes schema, profile, issuer, audience, kind, message ID, sequence, issuance, expiry, key ID and payload. The signatures dictionary must contain exactly ed25519 and mldsa65. Both must verify with the registered key pair. Reject extras, missing or swapped algorithms and unknown versions.
- Key ID: lowercase SHA-384 digest of the domain, profile, organisation ID and fixed-size raw public keys. Keys are independent. The operator registry binds the pair to an organisation; receiving a signed claim does not grant membership.
- Restricted canonical JSON: sorted ASCII identifier keys, compact JSON, ensure_ascii=true; valid Unicode strings, safe signed integers, booleans, null, lists and objects. Reject floats, NaN, duplicate keys, invalid Unicode, noncanonical wire bytes, excessive depth and >64 KiB envelopes. This is a versioned Python-compatible encoding, **not** a claim of RFC 8785 compatibility. Encode signatures in canonical padded base64.
- Live acceptance requires the expected issuer, audience and kind from trusted caller configuration. Adapter also binds network ID and ledger ID. A local per-network/ledger/receiver SQLite registry stores active/retired/revoked key metadata, monotonic sequences and message IDs. Registration, rotation, revocation and acceptance use immediate transactions; owner-only database file on POSIX. Retired and revoked keys cannot authenticate new live messages even if the old signature verifies cryptographically.
- Freshness: max validity 300 seconds, max future skew 5 seconds; Agent 5 capacity announcements retain the narrower 120-second limit. Per-issuer/kind/audience strict monotonic sequences and unique message IDs survive process restart and rotation. Out-of-order delivery fails closed. For receipts, message ID equals attempt ID in the adapter. Use one registry file per network, ledger and receiver; provision trusted clock and durable outbox. State rollback by a local privileged attacker and cross-replica uniqueness are outside this prototype.
- The generic verify_signature API checks only cryptographic authenticity and context, not freshness, revocation or replay. It is not a live authorization path. Use Agent5Context.accept for compatible live claims, and operator-controlled approve_identity for proof-of-possession enrollment. Generic HybridRegistry.register/rotate/revoke are trusted local administration, not unauthenticated network routes.
- Rotation is atomic: retire the current expected old key and insert a fresh pair. Sequence/message replay state is not reset. No cross-organisation component key reuse. A revoked organisation cannot silently re-enrol; incident recovery/re-authorisation needs a separately reviewed administrative protocol. Keep historical public key records; historical verification/trusted timestamp policy is not implemented.

## Agent 5 compatibility and responsibilities

| Agent 5 feature | Agent 6 seam | Status |
|---|---|---|
| register payload | Agent5Context.identity_payload + approve_identity | Adds ML-DSA public key and hybrid key ID; dual proof of possession plus trusted operator approval |
| capacity payload | Agent5Context.sign / accept | Same payload fields; binds envelope timestamps and sequence; enforces 120-second lifetime and sorted model list |
| completed receipt | Agent5Context.completed_claim / sign / accept | Exact Agent 5 named fields; integer cost_eur_micros, explicit source/null; attempt ID binding |
| checkpoint | Agent5Context.bridge_from_ledger / sign / accept | Uses actual legacy checkpoint and exact local entries; refuses mismatched local root |
| TrustStore receipt acceptance | Separate opt-in HybridReceiptBridge | Atomic receipt/replay/evidence commit verified against actual Agent 5; requires separately signed legacy envelope; hybrid payer actions and deployment pending |
| CheckpointQuorum / AuditNode | Separate AuditRoster / AuditNode in audit_quorum.py | Hybrid 3-of-4 quorum and persisted last-vote policy verified against Agent 5 replicas; production runtime integration pending |

The adapter rejects unknown receipt states, mismatched executor/provider, invalid source/amount metadata, and network/ledger context substitution. It never reads prompt/answer fields. Agent 5's existing business checks (active origin membership, global attempt uniqueness, payer countersignature, disputes and settlement) still must be applied by the combined trust worker. A duplicate exact receipt is rejected by the hybrid replay gate; the integrator should map it to an existing idempotent result rather than another settlement. A signature is a claim of the executor's identity and message integrity, **not** proof of correct model execution or correct metering.

The standalone registry remains independent. The optional HybridReceiptBridge now qualifies a same-database transaction with Agent 5's actual business validators, replay state, legacy event and full hybrid evidence. No automatic gateway integration or native hybrid ledger format is provided. Do not separately invoke the registry and TrustStore and assume cross-database atomicity. Run the trust worker asynchronously, outside admission/reservation locks and the inference response path. No new fields in the frozen dashboard schema; expose only approved aggregate evidence.

## Audit root migration

Agent 5 uses SHA-256 CT-style Merkle roots over exact canonical ledger event bytes. The new profile onegov-merkle-sha384-v2 has explicit versioned empty/leaf/node prefixes and the same largest-power-of-two tree split. Its digest is 48 bytes. Compute the old and new roots on the **same immutable prefix** and bind both root profiles, sizes, roots and ledger/network IDs in a signed migration checkpoint. The adapter takes Agent 5's actual checkpoint_for(entries) for the old root and independently computes the new one. On receipt of a checkpoint it compares the signed payload with a fresh local prefix snapshot. No existing root, event, inclusion or consistency proof changes.

The new profile supports compact v2 inclusion and consistency proofs, a fixed-roster hybrid 3-of-4 quorum and persistent last-vote protection. The new verifier requires an explicit root profile and rejects legacy-width hashes, malformed/truncated/surplus paths, wrong indices and inconsistent roots. The original v2 root bytes are unchanged. Retain all v1 checkpoint certificates and proof code. The local migration demo validates an actual Agent 5 3-of-4 legacy certificate and separately runs Agent 5's registrar-bound semantic replay before creating a trusted hybrid anchor. In production validate the independently retained v1 certificate and prefix before authorising the bridge, review the new proof and quorum code, and publish an explicit cutover policy. If the historical prefix is not locally held, do not claim independent validation.

## Hybrid audit quorum (extension)

Four independent configured audit IDs must have distinct Ed25519 and ML-DSA-65 public keys, including distinct component keys. AuditRoster binds both signature and vote profiles, network and ledger ID, epoch, key IDs and trusted dual-root anchor into a SHA-384 roster identifier. The pinned roster is immutable; membership/key changes require a separate governance-approved migration, not automatic fallback or state reset.

Each AuditNode requires a replica and a separate owner-only SQLite vote store. It computes the dual-root checkpoint over a single local snapshot. In one vote-state transaction it verifies the signed prior vote and its matching prefix, both legacy/v2 anchor and previous root, and the v2 consistency proof. Conflicting histories, truncated logs, corrupted votes and backwards signing clocks fail closed. Repeated identical still-current votes return the exact previously persisted bytes; refresh after expiry is permitted for the same or an extending prefix only. Concurrent calls serialize. One durable store per node/roster/key is an operational trust assumption; deleting, cloning or rolling back privileged storage can defeat the last-vote safeguard. Replication and vote persistence are not a distributed transaction.

Each vote authenticates the exact dual-root checkpoint, roster ID, distinct vote profile, deterministic checkpoint message ID and sequence equal to tree size, plus validity interval. A live certificate requires three or four unique configured current votes with both signatures and a valid SHA-384 prefix proof from the trusted anchor. The legacy root is independently recomputed by the voting replicas; the external prefix proof verifies v2 only. The verifier is stateless: consumers must retain a previously trusted checkpoint and separately verify forward progress if they require non-regression across certificates. Historical crypto verification alone does not establish trusted signing time. There is no automatic new epoch acceptance or quorum-key revocation distribution.

The demo exercises three local logical replicas with a fourth offline, not independent government infrastructure or BFT consensus. The base vote does not attest semantic replay. The separate pinned SemanticPolicy now binds replay of Agent 5 legacy events to paired hybrid votes and an independently authorized registrar manifest; it does not independently replay the hybrid receipt sidecar or hybrid settlement. No claim is made about model execution, legal compliance or real metering. See audit_demo.py and evidence/post_quantum/audit_v2/.

## TLS demo

tls_demo uses an actual loopback OpenSSL TLS 1.3 server and client. Both peers restrict supported groups to X25519MLKEM768; the client pins a freshly created synthetic localhost certificate and verifies hostname, certificate and negotiated group. An X25519-only client is rejected by the hybrid server; an X25519-only server is rejected by the hybrid client. A separate X25519-only successful handshake provides a byte-count baseline, not a fallback. The output records only sanitized metadata, group and byte counts; no raw TLS output or keys. Keys exist only in a private temporary directory and are removed after the process.

This demonstrates hybrid **key establishment** (X25519 plus FIPS 203 ML-KEM-768), not post-quantum TLS certificate/endpoint authentication. The test certificate is classical ECDSA P-256; server authentication is classical and there is no production mutual-TLS PKI. Application-layer dual signatures are separate. No measurement or claim is made about GreenPT's TLS stack.

See THREAT_MODEL.md for inventory, trust assumptions and production migration gates; evidence/post_quantum/ for actual run results and source revisions.


## Continuation: semantic replay, retained checkpoints and atomic receipts

These optional modules use the actual Agent 5 trust source at 5a05ee5f571ea25aee6c952432419fc8cf1a5388. They do not change Agent 5 files or the shared gateway interfaces.

| Module | Qualified behaviour | Boundary |
|---|---|---|
| semantic_quorum.py | Hybrid semantic profile, separately provisioned hybrid registrar, exact approval bundle authorization, actual legacy semantic replay on each voting replica, paired root + semantic signatures | Historical event signatures remain Ed25519; legacy approvals and the independently approved hybrid manifest are both required |
| checkpoint_tracker.py | Persistent policy pin, retained certificate, independent anchor and last-checkpoint prefix checks, rejection of older/forked certificates and downgrade after restart | Local SQLite is trusted storage, not hardware-backed rollback protection; consumer clock is trusted |
| receipt_bridge.py | Same-DB transaction for hybrid signature/freshness/replay, original TrustStore receipt business validation, legacy log append and retained full hybrid envelope | Opt-in compatibility bridge only; legacy receipt independently signed, no signature stripping; sidecar is outside the Merkle tree |
| integration_demo.py | Synthetic receipt acceptance, injected atomic rollback, retry, three of four semantic replicas, stateful consumer downgrade/regression denial | No deployed gateways, real provider calls, production PKI or independently validated model execution |

The semantic policy identifier binds the fixed audit roster, legacy replay profile, legacy registrar public key and separate hybrid registrar key pair. A trusted hybrid registrar signs the exact checkpoint and a domain-separated SHA-384 digest of the bounded, indexed legacy approvals after operator review. Each auditor validates this authorization, reruns Agent 5's original semantic replay on a fresh scratch database, and obtains a durable base vote for that exact local checkpoint. The semantic vote binds the full base-vote and registrar-authorization bytes by digest, the approval digest, policy identifier and checkpoint. Three distinct paired votes and a current manifest are required. No root-only fallback when the semantic policy is pinned. An intervening replica append between replay and signing is rejected.

The tracker pins either the root policy or the semantic policy when the owner-only database is provisioned. The semantic tracker requires the manifest and all paired votes. It revalidates the stored certificate at the original acceptance timestamp, checks the new live certificate against the anchor, and requires a separate proof extending its last retained checkpoint. Same-size conflicts, clock rollback and smaller checkpoints are rejected. This can reject even a correctly signed conflicting quorum extending the original anchor. The local acceptance timestamp and DB cannot establish externally trusted time or withstand privileged storage replacement.

The bridge provisions additional registry/replay/evidence tables on a synthetic Agent 5 primary DB. It requires separately issued legacy and hybrid envelopes over identical receipt payloads. Both signatures in the hybrid envelope are mandatory and the original legacy signature is verified by TrustStore. The trusted operator binds the two credential sets to the same organization. New acceptance is a single SQLite transaction; any business error or evidence insertion error rolls back all writes. An exact historical retry returns the prior receipt state without new acceptance; a legacy-only historical receipt cannot be retroactively upgraded. A different claim with the same attempt ID is rejected. Direct legacy write APIs still exist: before deployment, the integrator must enforce the bridge as the sole allowed write path for upgraded peers. Hybrid evidence lives outside the original event Merkle commitment and is not included in the replicas' semantic replay. A versioned native hybrid event format, hybrid payer confirmation/dispute/settlement, evidence replication, migration/retention policy and independently governed key lifecycle remain pending.

Reproduce with the latest Agent 5 read-only tree as above:

    PYTHONPATH="$agent5:$PWD/tooling:$PWD" .venv-agent6/bin/python -m pytest -q -rs tooling/tests/test_post_quantum*.py
    PYTHONPATH="$agent5:$PWD/tooling:$PWD" .venv-agent6/bin/python -m inferentienet.post_quantum.integration_demo

See evidence/post_quantum/integration_v3/ for run results and source revisions. Tests that need Agent 5 explicitly skip if its source is absent; qualification requires no relevant skips.
