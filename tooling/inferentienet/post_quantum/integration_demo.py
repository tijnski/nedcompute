"""Synthetic local receipt bridge -> legacy replay -> hybrid semantic certificate.

Demonstrates two separate security properties: atomic retention of a hybrid
receipt and hybrid attestation of the legacy audit history. The legacy root
does not commit the hybrid sidecar, so the certificate is not evidence that
the sidecar has independently been replicated or semantically replayed.
"""

import json
import sqlite3
import tempfile
import time
from pathlib import Path

from . import merkle
from .agent5_adapter import Agent5Context
from .audit_quorum import AuditNode, AuditRoster
from .checkpoint_tracker import CheckpointTracker
from .receipt_bridge import HybridReceiptBridge
from .semantic_quorum import SemanticAuditNode, SemanticPolicy
from .signing import HybridSigner, Rejected, canonical

NODES = ("audit-a", "audit-b", "audit-c", "audit-d")


def _reject(operation):
    try:
        operation()
    except Rejected:
        return True
    return False


def run_demo():
    from submissions.fairshare.trust import crypto
    from submissions.fairshare.trust.ledger import AuditLedger
    from submissions.fairshare.trust.semantic_audit import approve_operator_event
    from submissions.fairshare.trust.store import TrustStore

    with tempfile.TemporaryDirectory(prefix="onegov-pq-integration-") as directory:
        path = Path(directory)
        now = int(time.time())
        context = Agent5Context("synthetic-onegov", "demo-ledger", "trust-primary")
        primary = AuditLedger(path / "primary.sqlite", context.network_id, context.ledger_id)
        store = TrustStore(primary)
        keys = {}
        for org in ("ministerie", "uitvoering"):
            key = path / (org + ".pem")
            keys[org] = key
            public = crypto.generate_key(key)
            store.register(
                crypto.sign(
                    key,
                    org,
                    {
                        **store.context("register"),
                        "organization": org,
                        "public_key": public,
                    },
                ),
                now=now,
            )
        registrar_key = path / "legacy-registrar.pem"
        registrar_public = crypto.generate_key(registrar_key)
        approvals = {
            i: approve_operator_event(registrar_key, context.network_id, context.ledger_id, i, raw)
            for i, raw in enumerate(primary.entries())
        }
        anchor = context.bridge_from_ledger(primary)
        signers = {name: HybridSigner.generate(name) for name in NODES}
        registrar = HybridSigner.generate("hybrid-registrar")
        roster = AuditRoster.configure(
            context.network_id,
            context.ledger_id,
            "demo-epoch",
            {name: signer.public_key for name, signer in signers.items()},
            anchor,
        )
        policy = SemanticPolicy(roster, bytes.fromhex(registrar_public), registrar.public_key)
        replicas = {
            name: AuditLedger(
                path / (name + "-replica.sqlite"), context.network_id, context.ledger_id, role="replica"
            )
            for name in NODES
        }
        for replica in replicas.values():
            replica.replicate_from(primary)
        nodes = {
            name: SemanticAuditNode(
                AuditNode(path / (name + "-votes.sqlite"), signer, roster, replicas[name]), policy
            )
            for name, signer in signers.items()
        }
        consumer = CheckpointTracker(path / "consumer.sqlite", roster, semantic_policy=policy)
        old_auth = policy.authorize(registrar, anchor, approvals, now=now)
        old_votes = [nodes[name].attest(anchor, approvals, old_auth, now=now) for name in NODES[:3]]
        consumer.accept(
            anchor, old_votes, authorization=old_auth, anchor_proof=[], extension_proof=[], now=now
        )

        bridge = HybridReceiptBridge(primary, context)
        executor = HybridSigner.generate("uitvoering")
        bridge.registry.register(executor.public_key, now=now)

        def pair(attempt, sequence):
            payload = {
                **context.metadata("receipt"),
                "request_id": "job-" + attempt,
                "attempt_id": attempt,
                "origin_org": "ministerie",
                "executor_org": "uitvoering",
                "provider_id": "uitvoering",
                "model_id": "synthetic-model",
                "execution_mode": "mock",
                "state": "completed",
                "input_tokens_actual": 20,
                "output_tokens_actual": 10,
                "usage_source": "estimated",
                "cost_eur_micros": 25,
                "cost_source": "estimated",
                "tariff_version": "demo-v1",
                "policy_version": "demo-policy",
                "completed_at": now + 1,
            }
            hybrid = context.sign(
                executor,
                payload,
                sequence=sequence,
                message_id=attempt,
                issued_at=now + 1,
                expires_at=now + 61,
            )
            legacy = crypto.canonical(crypto.sign(keys["uitvoering"], "uitvoering", payload))
            return hybrid, legacy

        def submit(p):
            return bridge.submit(*p, expected_issuer="uitvoering", now=now + 1)

        first = pair("attempt-1", 1)
        accepted = submit(first)
        duplicate = submit(first)
        second = pair("attempt-2", 2)
        with sqlite3.connect(primary.path) as db:
            db.execute("""CREATE TRIGGER test_fail_pq BEFORE INSERT ON pq_receipt_evidence
                BEGIN SELECT RAISE(ABORT, 'synthetic rollback injection'); END""")
        rollback_rejected = _reject(lambda: submit(second))
        with sqlite3.connect(primary.path) as db:
            evidence_count = db.execute("SELECT COUNT(*) FROM pq_receipt_evidence").fetchone()[0]
            replay_count = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            db.execute("DROP TRIGGER test_fail_pq")
        rollback_ok = (
            rollback_rejected
            and store.receipt_status("attempt-2") is None
            and evidence_count == 1
            and replay_count == 1
            and len(primary.entries()) == anchor["size"] + 1
        )
        recovered = submit(second)

        for name in NODES[:3]:
            replicas[name].replicate_from(primary)
        checkpoint = context.bridge_from_ledger(primary)
        proof = merkle.consistency(primary.entries(), anchor["size"])
        auth = policy.authorize(registrar, checkpoint, approvals, now=now + 2)
        started = time.perf_counter_ns()
        votes = [nodes[name].attest(checkpoint, approvals, auth, now=now + 2) for name in NODES[:3]]
        voting_ms = (time.perf_counter_ns() - started) / 1e6
        started = time.perf_counter_ns()
        consumer.accept(
            checkpoint, votes, authorization=auth, anchor_proof=proof, extension_proof=proof, now=now + 2
        )
        acceptance_ms = (time.perf_counter_ns() - started) / 1e6
        reopened = CheckpointTracker(consumer.path, roster, semantic_policy=policy)
        no_pq = json.loads(votes[-1]["semantic"])
        del no_pq["signatures"]["mldsa65"]
        corrupted_votes = [*votes[:2], {**votes[-1], "semantic": canonical(no_pq)}]
        cases = {
            "receipt_accepted_atomically": accepted["new_live_acceptance"],
            "exact_retry_idempotent": duplicate["duplicate"] and not duplicate["new_live_acceptance"],
            "failure_after_legacy_append_rolled_back": rollback_ok,
            "retry_after_rollback_accepted": recovered["new_live_acceptance"],
            "semantic_quorum_verified": policy.verify_certificate(
                checkpoint, votes, authorization=auth, anchor_proof=proof, now=now + 2
            ),
            "semantic_missing_pq_rejected": not policy.verify_certificate(
                checkpoint, corrupted_votes, authorization=auth, anchor_proof=proof, now=now + 2
            ),
            "root_only_downgrade_rejected": _reject(
                lambda: reopened.accept(
                    checkpoint,
                    [v["base"] for v in votes],
                    anchor_proof=proof,
                    extension_proof=[],
                    now=now + 3,
                )
            ),
            "old_certificate_still_cryptographically_current": policy.verify_certificate(
                anchor, old_votes, authorization=old_auth, anchor_proof=[], now=now + 3
            ),
            "old_certificate_rejected_as_regression": _reject(
                lambda: reopened.accept(
                    anchor,
                    old_votes,
                    authorization=old_auth,
                    anchor_proof=[],
                    extension_proof=[],
                    now=now + 3,
                )
            ),
            "retained_checkpoint_after_restart": reopened.last_checkpoint() == checkpoint,
            "one_replica_offline": replicas[NODES[3]].checkpoint()["size"] == anchor["size"],
        }
        if not all(cases.values()):
            raise RuntimeError("integration demo case failed")
        return {
            "status": "verified_local_synthetic",
            "cases": cases,
            "accepted_receipts": 2,
            "configured_audit_nodes": 4,
            "participating_audit_nodes": 3,
            "legacy_anchor_size": anchor["size"],
            "new_checkpoint_size": checkpoint["size"],
            "semantic_certificate_wire_bytes": len(auth)
            + sum(len(v["base"]) + len(v["semantic"]) for v in votes),
            "three_sequential_semantic_votes_ms": round(voting_ms, 3),
            "persistent_consumer_acceptance_ms": round(acceptance_ms, 3),
            "limitations": [
                "All peers, ledgers and identities are synthetic local processes.",
                "Hybrid receipt evidence is retained atomically in the primary DB, "
                "outside the legacy Merkle tree.",
                "Semantic certificate covers actual Agent 5 legacy replay and a hybrid registrar manifest, "
                "not independent replay of hybrid sidecar evidence.",
                "No gateway enforcement, hybrid payer-action/settlement format, "
                "provider or production deployment.",
                "Illustrative single local timings, not throughput or a security certification.",
            ],
        }


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2, sort_keys=True))
