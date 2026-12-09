"""Independent validation of the existing trust log, synthetic records only."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from submissions.fairshare.trust.crypto import TrustError, canonical, generate_key
from submissions.fairshare.trust.demo import LEDGER, NETWORK, NOW, action, auditors, capacity, receipt, setup
from submissions.fairshare.trust.ledger import AuditLedger
from submissions.fairshare.trust.semantic_audit import (
    OPERATOR_EVENTS,
    SemanticAuditNode,
    approve_operator_event,
    validate_replay,
    verify_semantic_quorum,
)


class SemanticAuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.store, self.keys = setup(self.directory)
        self.source = self.store.ledger
        self.registrar = self.directory / "synthetic-registrar.pem"
        self.pub = generate_key(self.registrar)

    def approvals(self, entries):
        return {
            i: approve_operator_event(self.registrar, NETWORK, LEDGER, i, raw)
            for i, raw in enumerate(entries)
            if json.loads(raw)["kind"] in OPERATOR_EVENTS
        }

    def complete(self):
        self.store.publish_capacity(capacity(self.store, self.keys), now=NOW + 1)
        self.store.submit_receipt(receipt(self.store, self.keys), now=NOW + 3)
        self.store.confirm(
            action(self.store, self.keys, "attempt-001", "uitvoering", "confirm", "accepted_claim")
        )
        self.store.dispute(
            action(self.store, self.keys, "attempt-001", "provincie", "dispute", "cost_mismatch")
        )
        self.store.resolve(
            [
                action(self.store, self.keys, "attempt-001", org, "resolve", "resolved_claim")
                for org in ("provincie", "uitvoering")
            ]
        )
        self.store.settle(["attempt-001"], execution_mode="mock")
        self.store.revoke("ministerie", "membership_ended", now=NOW + 4)

    def test_exact_replay_and_operator_approval(self):
        self.complete()
        entries = self.source.entries()
        approvals = self.approvals(entries)
        result = validate_replay(entries, NETWORK, LEDGER, self.pub, approvals)
        self.assertEqual(result["checkpoint"], self.source.checkpoint())
        for idx in approvals:
            missing = dict(approvals)
            del missing[idx]
            with self.assertRaises(TrustError):
                validate_replay(entries, NETWORK, LEDGER, self.pub, missing)
        other = self.directory / "different-registrar.pem"
        other_pub = generate_key(other)
        with self.assertRaises(TrustError):
            validate_replay(entries, NETWORK, LEDGER, other_pub, approvals)

    def test_forged_receipt_has_root_but_fails_replay(self):
        self.store.submit_receipt(receipt(self.store, self.keys), now=NOW + 3)
        entries = self.source.entries()
        forged = json.loads(entries[-1])
        forged["envelope"]["payload"]["cost_eur_micros"] = 9999
        entries[-1] = canonical(forged)
        evil = AuditLedger(self.directory / "forged.sqlite", NETWORK, LEDGER)
        with evil.transaction() as db:
            existing = []
            for raw in entries:
                evil._append(db, existing, json.loads(raw))
        quorum, nodes = auditors(self.directory, evil)
        cp = evil.checkpoint()
        nodes[0].replica.replicate_from(evil)
        strict = SemanticAuditNode(nodes[0], self.pub)
        with self.assertRaises(TrustError):
            strict.attest(cp, [], self.approvals(entries))
        self.assertEqual(nodes[0].replica.checkpoint(), cp)
        with nodes[0].replica.transaction() as db:
            self.assertIsNone(db.execute("SELECT size FROM audit_last_vote").fetchone())

    def test_forged_calculation_rejected_even_with_operator_approval(self):
        self.complete()
        entries = self.source.entries()
        index = next(i for i, raw in enumerate(entries) if json.loads(raw)["kind"] == "settlement")
        event = json.loads(entries[index])
        event["batch"]["net_eur_micros"]["provincie"] += 1
        entries[index] = canonical(event)
        with self.assertRaises(TrustError):
            validate_replay(entries, NETWORK, LEDGER, self.pub, self.approvals(entries))

    def test_replay_duplicate_capacity_and_noncanonical_event(self):
        self.store.publish_capacity(capacity(self.store, self.keys), now=NOW + 1)
        entries = self.source.entries()
        for invalid in (entries + [entries[-1]], entries[:-1] + [entries[-1] + b" "]):
            with self.assertRaises(TrustError):
                validate_replay(invalid, NETWORK, LEDGER, self.pub, self.approvals(entries))

    def test_strict_quorum_three_nodes_and_distinct_profile(self):
        self.complete()
        approvals = self.approvals(self.source.entries())
        quorum, nodes = auditors(self.directory, self.source)
        cp = self.source.checkpoint()
        votes = []
        for node in nodes[:3]:
            node.replica.replicate_from(self.source)
            votes.append(SemanticAuditNode(node, self.pub).attest(cp, [], approvals))
        self.assertTrue(quorum.verify(cp, [v["checkpoint_vote"] for v in votes]))
        self.assertTrue(verify_semantic_quorum(quorum, cp, votes, self.pub, approvals))
        self.assertFalse(verify_semantic_quorum(quorum, cp, votes[:2], self.pub, approvals))
        self.assertFalse(verify_semantic_quorum(quorum, cp, [votes[0]] * 3, self.pub, approvals))
        tampered = copy.deepcopy(votes)
        tampered[0]["semantic_vote"]["payload"]["profile"] = "other"
        self.assertFalse(verify_semantic_quorum(quorum, cp, tampered, self.pub, approvals))
        self.assertFalse(verify_semantic_quorum(quorum, cp, votes, self.pub, {}))


if __name__ == "__main__":
    unittest.main()
