"""Hybrid attestations of Agent 5 legacy semantic replay.

A separate, independently configured hybrid registrar authorizes the exact
approval bundle/checkpoint. Auditors replay the actual legacy business rules,
then bind that result to the same durable root vote. This does not upgrade
historical Ed25519 event signatures or prove correctness of inference.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .audit_quorum import AuditNode, AuditRoster, _require
from .signing import (
    HYBRID_V1,
    MAX_TTL,
    HybridPublicKey,
    Rejected,
    _decode,
    _integer,
    canonical,
    verify_signature,
)

PROFILE = "onegov-hybrid-legacy-semantic-v1"
LEGACY_PROFILE = "semantic-replay-v1"
MAX_APPROVALS = 10000
MAX_APPROVAL_BYTES = 16 * 1024 * 1024


def _hash(domain: bytes, data: bytes) -> str:
    return hashlib.sha384(domain + b"\x00" + data).hexdigest()


def freeze_approvals(approvals):
    """Bound and freeze the exact indexed legacy approval bundle before replay."""
    _require(type(approvals) is dict and len(approvals) <= MAX_APPROVALS, "invalid_approval_bundle")
    for idx in approvals:
        _integer(idx)
        _require(idx < MAX_APPROVALS, "approval_index_out_of_bounds")
    frozen = {}
    digest = hashlib.sha384(b"OneGov/audit/approval-bundle/v1\x00")
    total = 0
    for idx in sorted(approvals):
        raw = canonical({"index": idx, "envelope": approvals[idx]})
        total += len(raw)
        _require(total <= MAX_APPROVAL_BYTES, "approval_bundle_too_large")
        digest.update(len(raw).to_bytes(4, "big"))
        digest.update(raw)
        frozen[idx] = json.loads(raw)["envelope"]
    return frozen, digest.hexdigest()


@dataclass(frozen=True)
class SemanticPolicy:
    roster: AuditRoster
    legacy_registrar_key: bytes
    registrar: HybridPublicKey

    def __post_init__(self):
        _require(
            type(self.legacy_registrar_key) is bytes and len(self.legacy_registrar_key) == 32,
            "invalid_legacy_registrar_key",
        )
        _require(isinstance(self.registrar, HybridPublicKey), "invalid_hybrid_registrar")
        _require(self.registrar.organisation not in self.roster.keys, "registrar_is_audit_node")
        _require(
            self.registrar.ed25519 != self.legacy_registrar_key
            and all(
                key.ed25519 not in (self.registrar.ed25519, self.legacy_registrar_key)
                and key.mldsa65 != self.registrar.mldsa65
                for key in self.roster.keys.values()
            ),
            "registrar_keys_must_be_independent",
        )

    @property
    def policy_id(self):
        return _hash(
            b"OneGov/audit/semantic-policy/v1",
            canonical(
                {
                    "profile": PROFILE,
                    "signature_profile": HYBRID_V1,
                    "legacy_replay_profile": LEGACY_PROFILE,
                    "roster_id": self.roster.roster_id,
                    "legacy_registrar_key": self.legacy_registrar_key.hex(),
                    "hybrid_registrar_key_id": self.registrar.key_id,
                }
            ),
        )

    @property
    def audience(self):
        return "semantic:" + self.policy_id

    def authorization_payload(self, checkpoint, approval_digest):
        self.roster.validate_checkpoint(checkpoint)
        _require(
            type(approval_digest) is str
            and len(approval_digest) == 96
            and all(c in "0123456789abcdef" for c in approval_digest),
            "invalid_approval_digest",
        )
        return {
            "profile": PROFILE,
            "operation": "registrar_authorization",
            "policy_id": self.policy_id,
            "checkpoint": checkpoint,
            "approval_digest": approval_digest,
        }

    @staticmethod
    def _message_id(payload):
        return "semantic:" + _hash(b"OneGov/audit/semantic-message/v1", canonical(payload))

    def authorize(self, registrar_signer, checkpoint, approvals, *, now, ttl=120):
        """Trusted operator invocation after review; no automatic authorization."""
        _integer(now)
        _require(1 <= _integer(ttl) <= MAX_TTL, "invalid_semantic_ttl")
        _require(registrar_signer.public_key == self.registrar, "wrong_registrar_signer")
        _, digest = freeze_approvals(approvals)
        payload = self.authorization_payload(checkpoint, digest)
        return registrar_signer.sign(
            kind="checkpoint",
            audience=self.audience,
            message_id=self._message_id(payload),
            sequence=checkpoint["size"],
            payload=payload,
            issued_at=now,
            expires_at=now + ttl,
        )

    def verify_authorization(self, wire, checkpoint, *, now):
        _integer(now)
        body = verify_signature(
            wire,
            self.registrar,
            expected_kind="checkpoint",
            expected_issuer=self.registrar.organisation,
            expected_audience=self.audience,
        )
        digest = body["payload"].get("approval_digest")
        expected = self.authorization_payload(checkpoint, digest)
        _require(
            canonical(body["payload"]) == canonical(expected)
            and body["message_id"] == self._message_id(expected)
            and body["sequence"] == checkpoint["size"]
            and body["issued_at"] <= now < body["expires_at"],
            "invalid_or_expired_registrar_authorization",
        )
        return body

    def vote_payload(self, checkpoint, authorization, approval_digest, base_wire):
        return {
            "profile": PROFILE,
            "operation": "semantic_replay_attestation",
            "policy_id": self.policy_id,
            "checkpoint": checkpoint,
            "approval_digest": approval_digest,
            "authorization_hash": _hash(b"OneGov/audit/authorization-wire/v1", authorization),
            "base_vote_hash": _hash(b"OneGov/audit/base-vote-wire/v1", base_wire),
        }

    def verify_certificate(self, checkpoint, votes, *, authorization, anchor_proof, now):
        """Strict paired base + semantic dual votes, never a root-only fallback."""
        try:
            auth = self.verify_authorization(authorization, checkpoint, now=now)
            if type(votes) is not list or not 3 <= len(votes) <= 4:
                return False
            base_votes = []
            seen = set()
            for pair in votes:
                _require(type(pair) is dict and set(pair) == {"base", "semantic"}, "invalid_semantic_pair")
                node = _decode(pair["base"])["issuer"]
                _require(
                    type(node) is str and node in self.roster.keys and node not in seen,
                    "invalid_or_duplicate_semantic_node",
                )
                base = self.roster.verify_vote(pair["base"], checkpoint, node=node, now=now)
                body = verify_signature(
                    pair["semantic"],
                    self.roster.keys[node],
                    expected_kind="checkpoint",
                    expected_issuer=node,
                    expected_audience=self.audience,
                )
                expected = self.vote_payload(
                    checkpoint, authorization, auth["payload"]["approval_digest"], pair["base"]
                )
                _require(
                    canonical(body["payload"]) == canonical(expected)
                    and body["message_id"] == self._message_id(expected)
                    and body["sequence"] == checkpoint["size"]
                    and max(base["issued_at"], auth["issued_at"])
                    <= body["issued_at"]
                    <= now
                    < body["expires_at"]
                    <= min(base["expires_at"], auth["expires_at"]),
                    "invalid_semantic_vote_context_or_time",
                )
                base_votes.append(pair["base"])
                seen.add(node)
            return self.roster.verify_certificate(checkpoint, base_votes, anchor_proof=anchor_proof, now=now)
        except (Rejected, KeyError, TypeError, RecursionError):
            return False


class SemanticAuditNode:
    def __init__(self, node: AuditNode, policy: SemanticPolicy):
        _require(node.roster.roster_id == policy.roster.roster_id, "semantic_roster_mismatch")
        self.node = node
        self.policy = policy
        with node._transaction() as db:
            db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", ("semantic_policy", policy.policy_id))
            _require(
                db.execute("SELECT value FROM meta WHERE name='semantic_policy'").fetchone()[0]
                == policy.policy_id,
                "semantic_policy_changed",
            )

    def attest(self, checkpoint, approvals, authorization, *, now, ttl=120):
        """Replay the exact locally held prefix before obtaining the durable root vote."""
        from submissions.fairshare.trust.crypto import TrustError
        from submissions.fairshare.trust.semantic_audit import PROFILE as AGENT5_PROFILE
        from submissions.fairshare.trust.semantic_audit import validate_replay

        _integer(now)
        _require(1 <= _integer(ttl) <= MAX_TTL, "invalid_semantic_ttl")
        _require(AGENT5_PROFILE == LEGACY_PROFILE, "unrecognized_agent5_replay_profile")
        auth = self.policy.verify_authorization(authorization, checkpoint, now=now)
        frozen, digest = freeze_approvals(approvals)
        _require(digest == auth["payload"]["approval_digest"], "approval_bundle_mismatch")
        entries = self.node.ledger.entries()
        local = self.node._checkpoint(entries)
        _require(canonical(local) == canonical(checkpoint), "semantic_checkpoint_not_local")
        # Agent 5's exact, original business validators and registrar approvals.
        try:
            replay = validate_replay(
                entries,
                self.policy.roster.network_id,
                self.policy.roster.ledger_id,
                self.policy.legacy_registrar_key.hex(),
                frozen,
            )
        except (TrustError, KeyError, TypeError, RecursionError):
            raise Rejected("legacy_semantic_replay_failed") from None
        _require(
            replay["profile"] == LEGACY_PROFILE
            and canonical(replay["checkpoint"]) == canonical(self.node.ledger.checkpoint_for(entries)),
            "legacy_semantic_replay_checkpoint_mismatch",
        )
        # Recheck the exact same checkpoint under the base vote transaction:
        # an intervening append/fork cannot acquire a semantic vote on new bytes.
        base_wire = self.node.attest(now=now, ttl=ttl, expected_checkpoint=checkpoint)
        base = self.policy.roster.verify_vote(
            base_wire, checkpoint, node=self.node.signer.organisation, now=now
        )
        payload = self.policy.vote_payload(checkpoint, authorization, digest, base_wire)
        expiry = min(now + ttl, base["expires_at"], auth["expires_at"])
        semantic_wire = self.node.signer.sign(
            kind="checkpoint",
            audience=self.policy.audience,
            message_id=self.policy._message_id(payload),
            sequence=checkpoint["size"],
            payload=payload,
            issued_at=now,
            expires_at=expiry,
        )
        return {"base": base_wire, "semantic": semantic_wire}
