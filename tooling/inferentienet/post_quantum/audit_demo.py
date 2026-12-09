"""Reproduce a verified legacy anchor -> hybrid checkpoint quorum on local peers.

Requires Agent 5's actual trust module on PYTHONPATH. Synthetic data only.
No private key material, wire signatures, or raw ledger entries are printed.
"""

import json
import tempfile
import time
from pathlib import Path

from . import merkle
from .agent5_adapter import Agent5Context
from .audit_quorum import AuditNode, AuditRoster
from .signing import HybridSigner, Rejected, canonical

NODES = ("audit-a", "audit-b", "audit-c", "audit-d")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run_demo():
    from submissions.fairshare.trust import crypto
    from submissions.fairshare.trust.audit import AuditNode as LegacyNode
    from submissions.fairshare.trust.audit import CheckpointQuorum
    from submissions.fairshare.trust.ledger import AuditLedger
    from submissions.fairshare.trust.semantic_audit import approve_operator_event, validate_replay
    from submissions.fairshare.trust.store import TrustStore

    with tempfile.TemporaryDirectory(prefix="onegov-hybrid-quorum-") as directory:
        path = Path(directory)
        now = int(time.time())
        context = Agent5Context("synthetic-onegov", "demo-ledger", "audit")
        primary = AuditLedger(path / "primary.sqlite", context.network_id, context.ledger_id)
        store = TrustStore(primary)
        org_key = path / "org-key.pem"
        org_public = crypto.generate_key(org_key)
        registrar_key = path / "registrar.pem"
        registrar_public = crypto.generate_key(registrar_key)
        store.register(
            crypto.sign(
                org_key,
                "uitvoering",
                {
                    **store.context("register"),
                    "organization": "uitvoering",
                    "public_key": org_public,
                },
            ),
            now=now,
        )
        old_entries = primary.entries()
        approvals = {
            0: approve_operator_event(registrar_key, context.network_id, context.ledger_id, 0, old_entries[0])
        }
        old_checkpoint = primary.checkpoint()
        replay = validate_replay(
            old_entries, context.network_id, context.ledger_id, registrar_public, approvals
        )
        require(replay["checkpoint"] == old_checkpoint, "legacy semantic replay mismatch")
        replicas = {
            name: AuditLedger(
                path / (name + "-replica.sqlite"), context.network_id, context.ledger_id, role="replica"
            )
            for name in NODES
        }
        for replica in replicas.values():
            replica.replicate_from(primary)
        old_keys = {name: path / (name + "-legacy.pem") for name in NODES}
        legacy_quorum = CheckpointQuorum(
            context.network_id,
            context.ledger_id,
            {name: crypto.generate_key(key) for name, key in old_keys.items()},
        )
        legacy_votes = [
            LegacyNode(name, old_keys[name], replicas[name], legacy_quorum).attest(old_checkpoint, [])
            for name in NODES[:3]
        ]
        require(legacy_quorum.verify(old_checkpoint, legacy_votes), "legacy migration certificate invalid")
        anchor = context.bridge_from_ledger(primary)
        require(anchor["legacy"]["root"] == old_checkpoint["root"], "legacy root changed")
        signers = {name: HybridSigner.generate(name) for name in NODES}
        roster = AuditRoster.configure(
            context.network_id,
            context.ledger_id,
            "demo-epoch-1",
            {name: signer.public_key for name, signer in signers.items()},
            anchor,
        )
        nodes = {
            name: AuditNode(path / (name + "-hybrid.sqlite"), signer, roster, replicas[name])
            for name, signer in signers.items()
        }
        anchor_votes = [nodes[name].attest(now=now) for name in NODES[:3]]
        require(
            roster.verify_certificate(anchor, anchor_votes, anchor_proof=[], now=now),
            "hybrid anchor certificate invalid",
        )

        # Add one synthetic capacity observation; deliberately leave fourth replica offline.
        store.publish_capacity(
            crypto.sign(
                org_key,
                "uitvoering",
                {
                    **store.context("capacity"),
                    "organization": "uitvoering",
                    "sequence": 1,
                    "issued_at": now + 1,
                    "expires_at": now + 61,
                    "available_ref_work": 5,
                    "total_ref_work": 10,
                    "model_ids": ["synthetic-model"],
                    "policy_version": "demo-policy",
                },
            ),
            now=now + 1,
        )
        entries = primary.entries()
        new = context.bridge_from_ledger(primary)
        replay = validate_replay(entries, context.network_id, context.ledger_id, registrar_public, approvals)
        require(replay["checkpoint"] == primary.checkpoint(), "extended legacy semantic replay mismatch")
        for name in NODES[:3]:
            replicas[name].replicate_from(primary)
        started = time.perf_counter_ns()
        votes = [nodes[name].attest(now=now + 2) for name in NODES[:3]]
        signing_ms = (time.perf_counter_ns() - started) / 1e6
        proof = merkle.consistency(entries, anchor["size"])
        started = time.perf_counter_ns()
        accepted = roster.verify_certificate(new, votes, anchor_proof=proof, now=now + 2)
        verify_ms = (time.perf_counter_ns() - started) / 1e6
        require(accepted, "hybrid certificate invalid")
        no_pq = json.loads(votes[-1])
        del no_pq["signatures"]["mldsa65"]
        leaf_proof = merkle.inclusion(entries, 1)
        cases = {
            "legacy_certificate_still_valid": legacy_quorum.verify(old_checkpoint, legacy_votes),
            "legacy_anchor_preserved": anchor["legacy"]["root"] == old_checkpoint["root"],
            "legacy_semantic_replay_checked_separately": True,
            "hybrid_anchor_certificate_valid": True,
            "hybrid_three_of_four_valid": accepted,
            "fourth_replica_offline": replicas[NODES[3]].checkpoint() == old_checkpoint,
            "two_votes_rejected": not roster.verify_certificate(
                new, votes[:2], anchor_proof=proof, now=now + 2
            ),
            "duplicate_votes_rejected": not roster.verify_certificate(
                new, [votes[0]] * 3, anchor_proof=proof, now=now + 2
            ),
            "missing_pq_rejected": not roster.verify_certificate(
                new, votes[:2] + [canonical(no_pq)], anchor_proof=proof, now=now + 2
            ),
            "old_vote_rejected": not roster.verify_certificate(
                new, votes[:2] + [anchor_votes[2]], anchor_proof=proof, now=now + 2
            ),
            "expired_votes_rejected": not roster.verify_certificate(
                new, votes, anchor_proof=proof, now=now + 122
            ),
            "invalid_prefix_proof_rejected": not roster.verify_certificate(
                new, votes, anchor_proof=[], now=now + 2
            ),
            "v2_inclusion_verified": merkle.verify_inclusion(
                entries[1], 1, len(entries), leaf_proof, new["root"], root_profile=merkle.ROOT_PROFILE
            ),
            "tampered_leaf_rejected": not merkle.verify_inclusion(
                b"tampered", 1, len(entries), leaf_proof, new["root"], root_profile=merkle.ROOT_PROFILE
            ),
        }
        reopened = AuditNode(nodes[NODES[0]].path, signers[NODES[0]], roster, replicas[NODES[0]])
        cases["durable_vote_reused_after_restart"] = reopened.attest(now=now + 3) == votes[0]
        try:
            reopened.attest(now=now + 1)
        except Rejected:
            cases["clock_rollback_rejected"] = True
        else:
            cases["clock_rollback_rejected"] = False
        require(all(cases.values()), "audit demo case failed")
        return {
            "status": "verified_local_synthetic",
            "root_profile": merkle.ROOT_PROFILE,
            "vote_profile": "onegov-hybrid-checkpoint-v1",
            "legacy_anchor_size": anchor["size"],
            "new_checkpoint_size": new["size"],
            "configured_audit_nodes": 4,
            "participating_audit_nodes": 3,
            "cases": cases,
            "total_vote_wire_bytes": sum(len(vote) for vote in votes),
            "consistency_proof_hashes": len(proof),
            "inclusion_proof_hashes": len(leaf_proof),
            "three_sequential_vote_generation_ms": round(signing_ms, 3),
            "quorum_verification_ms": round(verify_ms, 3),
            "limitations": [
                "Four local logical replicas, not a distributed deployment or BFT consensus.",
                "Legacy semantic replay checked separately, not enforced by the hybrid vote profile.",
                "Certificates attest the root, not inference correctness or external metering.",
                "One illustrative local timing sample; not a throughput estimate.",
            ],
        }


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2, sort_keys=True))
