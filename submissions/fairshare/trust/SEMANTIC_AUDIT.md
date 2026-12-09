# Optional semantic audit profile

The existing trust module remains the primary implementation on
hackathon/distributed-trust. This is an additive hardening of its audit boundary,
not a replacement for its gateway adapter, store, ordinary checkpoint API,
Merkle format, settlement or dashboard summary.

An ordinary checkpoint proves that the signers attested one root. It does not
by itself prove that the copied event stream was validated by the signers.
The optional semantic_replay-v1 implementation in semantic_audit.py (wire
profile identifier: semantic-replay-v1) separates these properties.

## Independent validation

1. A registrar public key is provisioned out of band, separately from the four
   audit keys. The registrar signs an approval for every registration,
   revocation and settlement event after reviewing its exact contents.
   Each approval binds network ID, ledger ID, event index, event kind and
   SHA-256 of the canonical event. Enrollment still needs the organization's
   Ed25519 proof of possession. An arbitrary primary cannot replace the
   registrar key or issue a valid approval on behalf of the registrar.
2. Each semantic audit node copies the candidate log to its own replica and
   reconstructs the event history in a fresh temporary, owner-only SQLite
   database by calling the existing TrustStore business validators.
   This checks organization and action signatures, lifecycle, replay,
   receipt immutability, duplicate accounting, registry state and the
   recomputed settlement. Every emitted event must exactly match the
   candidate canonical bytes and index. No operator event may lack approval.
3. Only after successful replay does the wrapper ask the ordinary AuditNode
   to attest the same locally verified checkpoint and persisted consistency
   proof. It also signs a separate semantic attestation binding the checkpoint,
   audit-roster configuration hash, registrar public-key hash, profile ID and
   the digest of the complete approval map.
4. verify_semantic_quorum requires three or four distinct paired checkpoint
   and semantic votes from the configured audit roster. Two votes fail;
   duplicated signers, mixed profiles, different approvals or mismatched
   roots fail. The generic checkpoint verifier remains unchanged.

## Usage (synthetic only)

From the repository root:

    python3 -m unittest discover -s submissions/fairshare/trust/tests -p test_semantic_audit.py -v
    python3 -m unittest discover -s submissions/fairshare/trust/tests -v
    python3 -m submissions.fairshare.trust.demo

No additional dependency; the canonical branch uses the existing OpenSSL CLI.
The optional wrapper is not enabled by default in the main demo or runtime.

For the synthetic example, see
tests/test_semantic_audit.py::SemanticAuditTests.test_strict_quorum_three_nodes_and_distinct_profile.
The test deliberately uses a temporary registrar and audit keys and a synthetic
approval set; do not generate production approvals by blindly signing all
events from an untrusted source.

The tests cover:

- Rebuilding a complete signed lifecycle including settlement and revocation.
- Missing and incorrect registrar approval.
- A forged receipt with a valid Merkle root which must not receive a vote.
- An incorrect settlement calculation, even when the registrar signed it.
- Replayed capacity and noncanonical event bytes.
- Valid three-node semantic quorum, failed two-node quorum, duplicate signers,
  altered semantic profile and altered approval set.

## Limits and integration handoff

The profile validates the *recorded* event semantics under the existing
business rules. It does not prove that inference occurred, that a metering
claim is true, that an event's recorded timestamp corresponds to trusted
external time, or that a purportedly lawful policy was applied by real
hardware. The primary can still censor or delay events. The registrar can
authorize an incorrect organization, and colluding parties can still lie about
work. The verifier is an independent replay of the same business rules, not
an independently developed consensus implementation.

This is a small-demo profile with a full replay and temporary database per
attestation, not a production-scalable service. Approval distribution and
independent operator review, persistent approval retention, secure key
custody, authenticated transport, recovery and legal governance remain open.
The semantic attestation does not enforce a settlement gate in the existing
store. Neither ordinary nor semantic checkpoints are BFT consensus, a
threshold-signature scheme, proof of computation, or actual financial payment.

Agent 2: no new synchronous dependency; register and approve in the trust
control plane, never inside inference or admission. The existing outbox
proposal is unchanged.

Agent 3: do not label an ordinary checkpoint as semantically verified.
A separate opt-in status may display semantic quorum only after validating the
paired signatures. Do not change the frozen snapshot schema or expose raw logs.

Agent 4: report the optional profile separately from the base prototype, and
record its test evidence as synthetic, branch-local security checks, not
live/integrated runtime, production or physical GPU evidence.

A second self-contained prototype with pinned registrar/audit keys, validating
replication and quorum-gated settlement is preserved on
hackathon/distributed-trust-pinned-review for design comparison only. Its
wire format and dependency differ; it is not part of the canonical branch
and must not be automatically merged or presented as combined evidence.
