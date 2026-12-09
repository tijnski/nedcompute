# Agent 6: opt-in hybrid post-quantum trust profile

**Scope:** standalone hackathon security prototype; synthetic data only. This is not a production security certification, not a change to the default gateways, and not a claim that GreenPT or the government network is quantum secure.

The independent implementation lives in tooling/inferentienet/post_quantum/. Agent 5's trust layer is not modified. The interface was aligned with Agent 5's distributed-trust revision c09a243038777c97bc7afbf9d6c8f5d36fe99477.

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
    git archive c09a243038777c97bc7afbf9d6c8f5d36fe99477 submissions/fairshare/trust | tar -x -C "$agent5"
    PYTHONPATH="$agent5:$PWD/tooling:$PWD" .venv-agent6/bin/python -m pytest -q -rs tooling/tests/test_post_quantum*.py

After the branches are integrated the extraction is unnecessary. The compatibility case skips if the real Agent 5 module is absent; the remaining tests use explicit synthetic data and a ledger test double. No test sends data to GreenPT, uses actual government keys, or measures GPU usage.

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
| TrustStore, payer confirmation/dispute and settlement | Integrator-owned future hook | No dual envelope is converted into a legacy envelope; no combined transactional settlement claim |
| CheckpointQuorum / AuditNode | Integrator-owned future hook | Individual hybrid attestation is implemented; 3-of-4 hybrid quorum and persisted last-vote policy are not implemented |

The adapter rejects unknown receipt states, mismatched executor/provider, invalid source/amount metadata, and network/ledger context substitution. It never reads prompt/answer fields. Agent 5's existing business checks (active origin membership, global attempt uniqueness, payer countersignature, disputes and settlement) still must be applied by the combined trust worker. A duplicate exact receipt is rejected by the hybrid replay gate; the integrator should map it to an existing idempotent result rather than another settlement. A signature is a claim of the executor's identity and message integrity, **not** proof of correct model execution or correct metering.

The integration must validate both signatures and business rules and append the event + replay marker in a single transaction (or use a crash-safe equivalent). Currently replay state is committed in the separate hybrid registry only; do not wire it into a separate TrustStore append without a recovery protocol. Run the trust worker asynchronously, outside admission/reservation locks and the inference response path. No new fields in the frozen dashboard schema; expose only approved aggregate evidence.

## Audit root migration

Agent 5 uses SHA-256 CT-style Merkle roots over exact canonical ledger event bytes. The new profile onegov-merkle-sha384-v2 has explicit versioned empty/leaf/node prefixes and the same largest-power-of-two tree split. Its digest is 48 bytes. Compute the old and new roots on the **same immutable prefix** and bind both root profiles, sizes, roots and ledger/network IDs in a signed migration checkpoint. The adapter takes Agent 5's actual checkpoint_for(entries) for the old root and independently computes the new one. On receipt of a checkpoint it compares the signed payload with a fresh local prefix snapshot. No existing root, event, inclusion or consistency proof changes.

The new profile supports root computation and bridging; it does not yet provide compact v2 inclusion/consistency proofs, replicated vote persistence or a cross-organisation hybrid quorum. Retain all v1 checkpoint certificates and proof code. For production validate the v1 prefix and independently retained certificate before authorising a v2 bridge; implement and review v2 proofs/quorum and publish an explicit cutover policy. If the historical prefix is not locally held, do not claim independent validation.

## TLS demo

tls_demo uses an actual loopback OpenSSL TLS 1.3 server and client. Both peers restrict supported groups to X25519MLKEM768; the client pins a freshly created synthetic localhost certificate and verifies hostname, certificate and negotiated group. An X25519-only client is rejected by the hybrid server; an X25519-only server is rejected by the hybrid client. A separate X25519-only successful handshake provides a byte-count baseline, not a fallback. The output records only sanitized metadata, group and byte counts; no raw TLS output or keys. Keys exist only in a private temporary directory and are removed after the process.

This demonstrates hybrid **key establishment** (X25519 plus FIPS 203 ML-KEM-768), not post-quantum TLS certificate/endpoint authentication. The test certificate is classical ECDSA P-256; server authentication is classical and there is no production mutual-TLS PKI. Application-layer dual signatures are separate. No measurement or claim is made about GreenPT's TLS stack.

See THREAT_MODEL.md for inventory, trust assumptions and production migration gates; evidence/post_quantum/ for actual run results and source revisions.
