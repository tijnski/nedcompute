"""Synthetic adversarial regression suite; no live provider, network or real data."""
import copy
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from submissions.fairshare.trust import merkle
from submissions.fairshare.trust.adapter import exact_eur_micros, signed_completed_claim
from submissions.fairshare.trust.audit import AuditNode, CheckpointQuorum
from submissions.fairshare.trust.crypto import TrustError, canonical, generate_key, sign, verify
from submissions.fairshare.trust.demo import (
    LEDGER, NETWORK, NOW, action, auditors, capacity, receipt, run_demo, setup,
)
from submissions.fairshare.trust.ledger import AuditLedger
from submissions.fairshare.trust.store import TrustStore


class MerkleTests(unittest.TestCase):
    def test_all_prefixes_and_inclusions(self):
        for size in range(1, 66):
            entries = [str(i).encode() for i in range(size)]
            root = merkle.root(entries)
            for i, entry in enumerate(entries):
                with self.subTest(size=size, index=i):
                    proof = merkle.inclusion(entries, i)
                    self.assertTrue(merkle.verify_inclusion(entry, i, size, proof, root))
                    self.assertFalse(merkle.verify_inclusion(b"tampered", i, size, proof, root))
                    self.assertFalse(merkle.verify_inclusion(entry, i, size, proof+["00"*32], root))
            for old in range(size+1):
                with self.subTest(size=size, old=old):
                    old_root = merkle.root(entries[:old])
                    proof = merkle.consistency(entries, old)
                    self.assertTrue(merkle.verify_consistency(old, size, old_root, root, proof))
                    self.assertFalse(merkle.verify_consistency(old, size, old_root, root,
                                                               proof+["00"*32]))
                    if old:
                        self.assertFalse(merkle.verify_consistency(old, size, "00"*32, root, proof))
                    if proof:
                        self.assertFalse(merkle.verify_consistency(old, size, old_root, root,
                                                                   ["00"*32]+proof[1:]))
        self.assertTrue(merkle.verify_consistency(0, 0, merkle.EMPTY.hex(), merkle.EMPTY.hex(), []))
        self.assertFalse(merkle.verify_consistency(1, 0, "00"*32, "00"*32, []))


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.store, self.keys = setup(self.directory)
        self.ledger = self.store.ledger

    def reopened(self):
        return TrustStore(AuditLedger(self.ledger.path, NETWORK, LEDGER))

    def submit(self, attempt="attempt-001", job="job-001", **changes):
        env = receipt(self.store, self.keys, attempt, job, **changes)
        return self.store.submit_receipt(env, now=NOW+3)

    def act(self, attempt, org, name, reason, **changes):
        return action(self.store, self.keys, attempt, org, name, reason, **changes)

    def confirm(self, attempt="attempt-001"):
        self.store.confirm(self.act(attempt, "uitvoering", "confirm", "accepted_claim"))

    def test_ed25519_tamper_forgery_and_domain(self):
        env = capacity(self.store, self.keys)
        pub = generate_key(self.directory/"attacker.pem")
        fake = sign(self.directory/"attacker.pem", "provincie", env["payload"])
        self.assertTrue(verify(fake, pub))
        with self.assertRaises(TrustError):
            self.store.publish_capacity(fake, now=NOW+1)
        altered = copy.deepcopy(env)
        altered["payload"]["available_ref_work"] = 99
        with self.assertRaises(TrustError):
            self.store.publish_capacity(altered, now=NOW+1)
        other = capacity(self.store, self.keys, network_id="other-net")
        with self.assertRaises(TrustError):
            self.store.publish_capacity(other, now=NOW+1)
        other = capacity(self.store, self.keys, ledger_id="other-ledger")
        with self.assertRaises(TrustError):
            self.store.publish_capacity(other, now=NOW+1)
        self.assertEqual(self.ledger.checkpoint()["size"], 4)

    def test_canonical_serialization_is_deterministic(self):
        p = {"z": [1, None, "synthetic"], "a": {"b": 2, "a": 3}}
        q = {"a": {"a": 3, "b": 2}, "z": [1, None, "synthetic"]}
        self.assertEqual(canonical(p), canonical(q))
        self.assertEqual(sign(self.keys["provincie"], "provincie", p),
                         sign(self.keys["provincie"], "provincie", q))
        self.assertNotEqual(sign(self.keys["provincie"], "provincie", p)["signature"],
                            sign(self.keys["provincie"], "gemeenten", p)["signature"])
        for value in (1.0, float("nan"), 2**53):
            with self.assertRaises(TrustError):
                canonical({"value": value})

    def test_capacity_freshness_monotonic_and_restart(self):
        self.store.publish_capacity(capacity(self.store, self.keys), now=NOW+1)
        reopened = self.reopened()
        with self.assertRaises(TrustError):
            reopened.publish_capacity(capacity(reopened, self.keys), now=NOW+2)
        for changes in ({"expires_at": NOW}, {"issued_at": NOW+20, "expires_at": NOW+30},
                        {"expires_at": NOW+300}, {"available_ref_work": 101},
                        {"issued_at": NOW, "expires_at": NOW+30}):
            with self.subTest(changes=changes):
                with self.assertRaises(TrustError):
                    reopened.publish_capacity(capacity(reopened, self.keys, sequence=2, **changes), now=NOW+2)
        self.assertIsNotNone(reopened.current_capacity("provincie", now=NOW+2))
        self.assertIsNone(reopened.current_capacity("provincie", now=NOW+61))
        reopened.publish_capacity(capacity(reopened, self.keys, sequence=2), now=NOW+2)
        with self.assertRaises(TrustError):
            reopened.publish_capacity(capacity(reopened, self.keys), now=NOW+2)

    def test_enrollment_proof_and_revocation(self):
        p = {"kind": "register", "network_id": NETWORK, "ledger_id": LEDGER,
             "organization": "provincie", "public_key": generate_key(self.directory/"fake.pem")}
        with self.assertRaises(TrustError):
            self.store.register(sign(self.keys["provincie"], "provincie", p), now=NOW+1)
        self.store.publish_capacity(capacity(self.store, self.keys), now=NOW+1)
        self.store.revoke("provincie", "key_compromised", now=NOW+2)
        reopened = self.reopened()
        self.assertIsNone(reopened.current_capacity("provincie", now=NOW+2))
        with self.assertRaises(TrustError):
            reopened.publish_capacity(capacity(reopened, self.keys, sequence=2), now=NOW+2)
        with self.assertRaises(TrustError):
            reopened.register(sign(self.directory/"fake.pem", "provincie", p), now=NOW+2)
        with self.assertRaises(TrustError):
            self.submit()

    def test_receipt_mutation_duplicate_and_privacy(self):
        env = receipt(self.store, self.keys)
        altered = copy.deepcopy(env)
        altered["payload"]["cost_eur_micros"] = 5000
        with self.assertRaises(TrustError):
            self.store.submit_receipt(altered, now=NOW+3)
        forged = sign(self.keys["gemeenten"], "provincie", env["payload"])
        with self.assertRaises(TrustError):
            self.store.submit_receipt(forged, now=NOW+3)
        with self.assertRaises(TrustError):
            self.submit(prompt="synthetic text must not be logged")
        with self.assertRaises(TrustError):
            self.submit(cost_eur_micros=True)
        with self.assertRaises(TrustError):
            self.submit(cost_eur_micros=-1)
        with self.assertRaises(TrustError):
            self.submit(usage_source="unavailable")
        with self.assertRaises(TrustError):
            self.submit(state="unknown")
        self.assertEqual(self.ledger.checkpoint()["size"], 4)
        one = self.store.submit_receipt(env, now=NOW+3)
        two = self.reopened().submit_receipt(env, now=NOW+3)
        self.assertEqual(one["receipt_hash"], two["receipt_hash"])
        self.assertTrue(two["duplicate"])
        self.assertEqual(self.ledger.checkpoint()["size"], 5)
        with self.assertRaises(TrustError):
            self.submit(cost_eur_micros=1000)
        self.assertNotIn(b"synthetic text must not be logged", b"".join(self.ledger.entries()))

    def test_wrong_counterparty_and_action_replay(self):
        self.submit()
        with self.assertRaises(TrustError):
            self.store.confirm(self.act("attempt-001", "gemeenten", "confirm", "accepted_claim"))
        old_confirm = self.act("attempt-001", "uitvoering", "confirm", "accepted_claim")
        self.store.confirm(old_confirm)
        old_dispute = self.act("attempt-001", "provincie", "dispute", "cost_mismatch")
        self.store.dispute(old_dispute)
        self.assertEqual(self.reopened().receipt_status("attempt-001")["state"], "disputed")
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-001"], execution_mode="mock")
        resolutions = [self.act("attempt-001", o, "resolve", "resolved_claim")
                       for o in ("provincie", "uitvoering")]
        with self.assertRaises(TrustError):
            self.store.resolve([resolutions[0]])
        with self.assertRaises(TrustError):
            self.store.resolve([resolutions[0], resolutions[0]])
        self.store.resolve(resolutions)
        with self.assertRaises(TrustError):
            self.store.dispute(old_dispute)
        with self.assertRaises(TrustError):
            self.store.confirm(old_confirm)
        self.store.dispute(self.act("attempt-001", "uitvoering", "dispute", "usage_mismatch"))
        with self.assertRaises(TrustError):
            self.store.resolve(resolutions)  # version mismatch after second dispute

    def test_retry_job_and_no_double_settlement(self):
        self.submit()
        self.submit("attempt-002", "job-001")
        self.confirm()
        with self.assertRaises(TrustError):
            self.confirm("attempt-002")
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-001", "attempt-001"], execution_mode="mock")
        batch = self.store.settle(["attempt-001"], execution_mode="mock")
        self.assertEqual(batch["net_eur_micros"]["uitvoering"], -1250)
        self.assertEqual(batch["net_eur_micros"]["provincie"], 1250)
        self.assertEqual(sum(batch["net_eur_micros"].values()), 0)
        self.assertEqual(self.reopened().receipt_status("attempt-001")["state"], "settled")
        with self.assertRaises(TrustError):
            self.reopened().settle(["attempt-001"], execution_mode="mock")
        with self.assertRaises(TrustError):
            self.confirm("attempt-002")
        with self.assertRaises(TrustError):
            self.store.dispute(self.act("attempt-001", "uitvoering", "dispute", "cost_mismatch"))

    def test_unknown_estimated_and_atomic_settlement(self):
        self.submit()
        self.confirm()
        self.submit("attempt-002", "job-002", cost_eur_micros=None,
                    cost_source="unavailable", tariff_version=None)
        self.confirm("attempt-002")
        before = self.ledger.checkpoint()
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-001", "attempt-002"], execution_mode="mock")
        self.assertEqual(before, self.ledger.checkpoint())
        self.assertEqual(self.store.receipt_status("attempt-001")["state"], "confirmed")
        self.submit("attempt-003", "job-003", cost_source="estimated")
        self.confirm("attempt-003")
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-003"], execution_mode="mock")
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-001"], execution_mode="live")
        self.store.settle(["attempt-001"], execution_mode="mock")

    def test_live_requires_reported_usage_and_local_work_not_payable(self):
        self.submit(execution_mode="live")  # synthetic record, not a real live call
        self.confirm()
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-001"], execution_mode="live")
        self.submit("attempt-002", "job-002", origin_org="provincie")
        self.store.confirm(self.act("attempt-002", "provincie", "confirm", "accepted_claim"))
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-002"], execution_mode="mock")

    def test_balanced_multi_party_net_and_mode_separation(self):
        self.submit()
        self.confirm()
        self.submit("attempt-002", "job-002", origin_org="provincie",
                    executor_org="gemeenten", provider_id="gemeenten", cost_eur_micros=1000)
        self.store.confirm(self.act("attempt-002", "provincie", "confirm", "accepted_claim"))
        batch = self.store.settle(["attempt-002", "attempt-001"], execution_mode="mock")
        self.assertEqual(batch["net_eur_micros"], {
            "gemeenten": 1000, "ministerie": 0, "provincie": 250, "uitvoering": -1250})
        self.assertEqual(batch["attempt_ids"], ["attempt-001", "attempt-002"])
        self.assertEqual(batch["gross_eur_micros"], 2250)
        self.submit("attempt-003", "job-003", execution_mode="live",
                    usage_source="provider_reported", cost_source="provider_reported",
                    provider_id="greenpt-eu", cost_eur_micros=500)
        self.confirm("attempt-003")
        self.store.settle(["attempt-003"], execution_mode="live")
        summary = self.reopened().summary()
        self.assertEqual(summary["by_mode"]["mock"]["net_eur_micros"]["uitvoering"], -1250)
        self.assertEqual(summary["by_mode"]["live"]["net_eur_micros"]["uitvoering"], -500)
        self.assertFalse(summary["execution_independently_verified"])

    def test_revocation_freezes_unsettled_claim(self):
        self.submit()
        self.confirm()
        self.store.revoke("provincie", "operator_review", now=NOW+3)
        with self.assertRaises(TrustError):
            self.store.settle(["attempt-001"], execution_mode="mock")

    def test_concurrent_idempotency_and_job_confirmation(self):
        env = receipt(self.store, self.keys)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: self.store.submit_receipt(env, now=NOW+3), range(2)))
        self.assertEqual(sum(not x["duplicate"] for x in outcomes), 1)
        self.submit("attempt-002", "job-001")
        envs = [self.act(a, "uitvoering", "confirm", "accepted_claim")
                for a in ("attempt-001", "attempt-002")]
        def confirm(envelope):
            try:
                self.store.confirm(envelope)
                return True
            except TrustError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(confirm, envs)), 1)

    def test_append_only_sql_and_persistent_context(self):
        if os.name == "posix":
            self.assertEqual(self.ledger.path.stat().st_mode & 0o077, 0)
        original = self.ledger.checkpoint()
        with sqlite3.connect(self.ledger.path) as db:
            for query in ("UPDATE events SET body=x'00' WHERE idx=0",
                          "DELETE FROM events WHERE idx=0",
                          "INSERT OR REPLACE INTO events VALUES(0,x'00')",
                          "INSERT INTO events VALUES(99,x'00')"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(query)
        self.assertEqual(self.reopened().ledger.checkpoint(), original)
        with self.assertRaises(TrustError):
            AuditLedger(self.ledger.path, "wrong", LEDGER)
        with self.assertRaises(TrustError):
            AuditLedger(self.ledger.path, NETWORK, LEDGER, role="replica")

    def test_audit_quorum_offline_fork_and_restart(self):
        quorum, nodes = auditors(self.directory, self.ledger)
        first = self.ledger.checkpoint()
        first_votes = []
        for n in nodes[:3]:
            n.replica.replicate_from(self.ledger)
            first_votes.append(n.attest(first, []))
        self.assertTrue(quorum.verify(first, first_votes))
        self.assertFalse(quorum.verify(first, first_votes[:2]))
        self.assertFalse(quorum.verify(first, [first_votes[0]]*3))
        altered = copy.deepcopy(first_votes)
        altered[1]["signature"] = "00"*64
        self.assertFalse(quorum.verify(first, altered))
        bad_checkpoint = dict(first, root="00"*32)
        with self.assertRaises(TrustError):
            nodes[0].attest(bad_checkpoint, [])
        self.assertFalse(quorum.verify(bad_checkpoint, first_votes))
        # Two distinct legitimate extensions of the same prefix; no silent sync over a fork.
        fork = AuditLedger(self.directory/"fork.sqlite", NETWORK, LEDGER)
        with fork.transaction() as db:
            local = fork._entries(db)
            import json
            for body in self.ledger.entries():
                fork._append(db, local, json.loads(body))
        fork_store = TrustStore(fork)
        fork_store.publish_capacity(capacity(fork_store, self.keys, available_ref_work=1), now=NOW+1)
        self.store.publish_capacity(capacity(self.store, self.keys), now=NOW+1)
        nodes[3].replica.replicate_from(fork)
        with self.assertRaises(TrustError):
            nodes[3].replica.replicate_from(self.ledger)
        proof = self.ledger.consistency_proof(first["size"])
        last = proof["new"]
        latest_votes = []
        for n in nodes[:3]:
            n.replica.replicate_from(self.ledger)
            reopened = AuditNode(n.node_id, n.private_path,
                                 AuditLedger(n.replica.path, NETWORK, LEDGER, role="replica"), quorum)
            with self.assertRaises(TrustError):
                reopened.attest(first, [])
            with self.assertRaises(TrustError):
                reopened.attest(last, ["00"*32])
            latest_votes.append(reopened.attest(last, proof["proof"]))
        self.assertTrue(quorum.verify(last, latest_votes))
        self.assertFalse(quorum.verify(last, latest_votes[:2]+first_votes[:1]))
        self.assertFalse(quorum.verify(first, latest_votes))
        with self.assertRaises(TrustError):
            nodes[3].attest(last, [])
        with self.assertRaises(TrustError):
            CheckpointQuorum(NETWORK, LEDGER, {"a": "ab"*32, "b": "ab"*32,
                                             "c": "cd"*32, "d": "ef"*32})
        with self.assertRaises(TrustError):
            self.ledger.replicate_from(fork)

    def test_adapter_exact_money_and_no_content_access(self):
        self.assertEqual(exact_eur_micros("0.001250"), 1250)
        self.assertEqual(exact_eur_micros("1.2345670"), 1234567)
        self.assertEqual(exact_eur_micros("0"), 0)
        self.assertIsNone(exact_eur_micros(None))
        for bad in (0.00125, True, "-1", "NaN", "1e100000", "0.0000001", "1.00000001"):
            with self.subTest(bad=bad):
                with self.assertRaises(TrustError):
                    exact_eur_micros(bad)
        result = SimpleNamespace(state="unknown")
        params = dict(private_path=self.keys["provincie"], origin_org="uitvoering",
                      executor_org="provincie", policy_version="demo-v1", completed_at=NOW+2,
                      cost_eur_micros=None, cost_source="unavailable")
        self.assertIsNone(signed_completed_claim(self.store, result, **params))
        class Completed:
            state = "completed"
            request_id = "job-adapter"
            attempt_id = "attempt-adapter"
            provider_id = "provincie"
            model_id = "synthetic-model"
            execution_mode = "mock"
            input_tokens_actual = None
            output_tokens_actual = None
            usage_source = "unavailable"
            tariff_version = None
            @property
            def content(self):
                raise AssertionError("private content accessed")
            @property
            def cost_eur(self):
                raise AssertionError("unknown cost inferred")
        env = signed_completed_claim(self.store, Completed(), **params)
        self.assertNotIn("content", env["payload"])
        self.assertIsNone(env["payload"]["cost_eur_micros"])
        self.assertEqual(self.store.submit_receipt(env, now=NOW+3)["state"], "pending")


class DemoTests(unittest.TestCase):
    def test_full_demo(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_demo(directory)
        self.assertTrue(result["quorum_valid"])
        self.assertFalse(result["two_votes_valid"])
        self.assertFalse(result["bft_consensus"])
        self.assertFalse(result["summary"]["execution_independently_verified"])


if __name__ == "__main__":
    unittest.main()
