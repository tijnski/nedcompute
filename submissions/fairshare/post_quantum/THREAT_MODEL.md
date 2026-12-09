# Threat model and cryptographic inventory

## Trust boundaries

Assets: organisation key material, authenticated peer status, signed usage claims, attempt IDs, policy versions, audit roots and historical evidence, transport confidentiality. The permissioned federation has independent operators; each receiver retains policy/admission authority. The trust sidecar is optional and receives only synthetic metadata. All demo keys are generated locally for tests; no government or GreenPT credentials, prompts, model output or private keys in evidence.

Assume an active network adversary who can read, drop, replay, alter and reorder traffic and record traffic for future quantum attacks. Assume a malicious or compromised member may sign false capacity or metering claims. The current demo assumes trusted local operator, process, clock, registry and ledger storage. It cannot survive compromise of both signing keys, endpoint takeover or a privileged database rollback. No Byzantine consensus, secure multiparty compute, or proof of model execution is implemented.

| Threat | Implemented control | Residual risk / production gate |
|---|---|---|
| Altered receipt or capacity payload | Both signatures over same domain-prefixed bytes; strict schema/profile/key ID | Honest signer may sign an inaccurate claim; validate metering and payer review separately |
| Stripping PQ signature or algorithm substitution | Exact signature set and pinned hybrid profile; no auto negotiation or legacy verifier fallback | Integrator must pin required profiles per peer and route; prohibit legacy endpoints for upgraded peers |
| Cross-message or cross-network replay | Authenticated issuer, audience, kind, network and ledger; sequence/attempt binding; durable replay state | Independent replicas need atomic idempotent business writes; backup rollback/clock manipulation need controls |
| Compromised classical signing key in future | ML-DSA-65 must also verify | Dual-key compromise and malicious operator remain; plan incident response and key revocation |
| Key replacement or impersonation | Operator-approved enrollment + dual proof of possession; fingerprint binds pair and organisation; atomic rotation | Need independently authorised trust roster, signed key lifecycle, authenticated revocation distribution, PoP on rotations and HSM/KMS |
| Harvest now, decrypt later | Local hybrid ML-KEM-768/X25519 TLS negotiation and explicit downgrade denial | Real peers and every proxy/termination leg untested; endpoint certificates still classical; traffic metadata remains visible |
| Malformed/oversized input | Restricted JSON, strict canonical bytes, bounds, known key types and fixed signature lengths | CPU, storage and request floods still need quotas, backpressure, rate limits and data retention |
| Audit root substitution | Explicit root profiles and both roots bound to a locally held prefix | V2 proofs and fixed-roster 3-of-4 durable votes now verified locally; external retention is still needed against privileged storage rollback |
| Supply chain / library vulnerability | Established pyca/cryptography backend and OpenSSL CLI; pinned demo dependency | Pin reviewed transitive artifacts, SBOM, signed builds, update process, formal module validation when required |

## Cryptographic inventory

| Purpose | Primitive / implementation | Size or scope |
|---|---|---|
| Classical application signature | Ed25519 (pyca/cryptography) | 32-byte public key, 64-byte signature |
| PQ application signature | ML-DSA-65, NIST FIPS 204 (pyca/cryptography backend) | 1,952-byte public key, 3,309-byte signature; FIPS expanded private key 4,032 bytes; API seed 32 bytes |
| Profile-bound public-key fingerprint | SHA-384 via hashlib | 48-byte digest |
| Existing audit tree | Agent 5 SHA-256 | 32-byte digest, immutable v1 history |
| New audit tree | Versioned SHA-384 via hashlib | 48-byte digest, explicit empty/leaf/node domains |
| Hybrid TLS 1.3 KEX | OpenSSL X25519MLKEM768 (ML-KEM-768, NIST FIPS 203 + X25519) | Negotiated named group, no classical fallback in hybrid demo |
| TLS peer authentication | Temporary ECDSA P-256 certificate | Classical server auth, not post-quantum endpoint auth |
| Symmetric TLS protection | TLS 1.3 implementation-managed AEAD | Negotiation by OpenSSL; not separately evaluated or constrained by this demo |

The use of FIPS-specified algorithms is not evidence that the underlying cryptographic module is FIPS 140 validated. No custom signature, KEM, random-number generator or cipher implementation. The compound envelope and Merkle protocol are application designs, not independently standardised profiles. ML-DSA and hybrid TLS support must be verified on each approved platform.

Standards and library references:
- NIST FIPS 203: https://csrc.nist.gov/pubs/fips/203/final
- NIST FIPS 204: https://csrc.nist.gov/pubs/fips/204/final
- pyca ML-DSA API: https://cryptography.io/en/latest/hazmat/primitives/asymmetric/mldsa/
- OpenSSL group configuration: https://docs.openssl.org/3.5/man3/SSL_CTX_set1_curves/
- OpenSSL client verification: https://docs.openssl.org/3.5/man1/openssl-s_client/

## Production migration gates (proposed, not completed)

1. Inventory all gateways, PKI/CA chains, storage, proxies, TLS endpoints, signing and verification libraries; establish data-retention horizon and risk owners. Confirm applicable government crypto guidance and legal/privacy requirements. Identify every terminating TLS leg; inventory GreenPT separately and request provider evidence rather than assuming support.
2. Agree versioned federation policy and membership authority. Define wire canonicalisation across languages, profile negotiation with authenticated policy, maximum TTL, monotonic sequence reset/recovery rules, trusted time and database backup/restore. Design migration of existing identities without reusing stale keys. Issue independent dual keys with proof of possession and secured KMS/HSM, protected key generation, rotation approval and revocation distribution.
3. Deploy compatibility verification in a shadow trust worker with synthetic/canary traffic; no untrusted wire-selected fallback. Add an explicit per-peer required profile and reject classical-only traffic after cutover. Implement atomic hybrid acceptance + Agent 5 business validation/append/outbox; global attempt uniqueness, replay across replicas, and hybrid payer actions. Do not mix profile versions in an ambiguous receipt hash.
4. Attest a dual-root migration checkpoint against the retained v1 certificate and exact immutable log prefix. Review the implemented v2 compact inclusion/consistency proofs and fixed-roster hybrid 3-of-4 verifier; retain historical v1 verification and independently retained signed checkpoints. Establish durable anti-rollback storage, enforce client-side non-regression and govern epoch/key revocation and migration. Bind independent semantic replay if required by the production attestation policy. Keep legacy verification historical, not an automatic live fallback.
5. Roll out hybrid TLS on all government peer legs using reviewed stacks. Verify named group on each leg; exercise no-overlap negative tests, MTU/firewall issues, connection reuse and resource limits. Establish mutually authenticated, policy-compliant endpoint certificates. PQ/hybrid certificate authentication needs its own standards, interoperability and PKI review; do not infer it from hybrid KEX.
6. Measure p50/p95/p99 overhead and sustained throughput on actual gateways under concurrency, timeouts, certificate sizes and audit replication. Perform independent protocol/crypto review, fuzzing, dependency audit, penetration test, recovery drill, privacy impact assessment and formal compliance checks where needed. Define incident response and explicit rollback decision that never silently downgrades a required profile.

A viable pilot is a separately operated, opt-in hybrid peer link with public/synthetic requests and asynchronous usage claims. Keep the existing fair-share demo usable without this optional experimental sidecar.


### Extended quorum assumptions

Three out of four valid hybrid votes are a checkpoint certificate, not an ordering protocol. Two 3-of-4 sets intersect in at least two members; with at most one malicious member and honest nodes retaining their last-vote state, contradictory prefixes cannot both obtain fresh certificates in the same fixed roster. This conditional argument does not guarantee availability, consensus, or safety across rollback of trusted state, epoch changes, key compromise or misconfigured/duplicated voters. The external verifier checks v2 extension from its pinned anchor, not from its last accepted certificate; consumers requiring non-regression must retain their own last trusted checkpoint. Agent 5's registrar-bound semantic replay was exercised separately on the legacy demo log; it is not cryptographically bound into the new hybrid vote profile. The demo retains both legacy and v2 root history and never changes the legacy ledger.


### Continuation: semantic trust and atomic receipt boundary

The separate semantic profile verifies legacy registrar approvals and requires a hybrid registrar manifest binding the exact approval bundle and dual-root checkpoint. Auditors independently rerun the original legacy business validators, reject a changed snapshot before voting, and bind their hybrid semantic signature to the original durable base vote. The stateful consumer pins this policy and refuses root-only certificates, historical regression and conflicting prefixes. This is stronger evidence of internal legacy business-rule replay, not evidence of truthful metering, real compute, or PQ protection of historical Ed25519 events. Both registrar roles are trusted and independently provisioned; key compromise, collusion, trusted-time failure and privileged database rollback remain in scope for production controls.

The opt-in atomic receipt bridge accepts both the full hybrid envelope and an independently signed legacy envelope with identical payloads. The shared SQLite transaction rolls back replay state, legacy event and hybrid evidence together on rejection or injected write failure. Exact retries are idempotent and existing legacy-only claims cannot be retroactively called hybrid. This compatibility seam is not a production enforcement point. Direct legacy APIs must not be reachable for upgraded identities, and the hybrid evidence must be explicitly committed and replicated in a versioned native ledger format before the checkpoint can attest that evidence. Existing legacy business validation and settlement remain separate; hybrid payer actions, governed credential rotation/revocation, retention/backup controls and independent review remain required.
