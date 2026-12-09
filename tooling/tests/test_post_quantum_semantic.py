"""Hybrid semantic replay and persistent consumer non-regression qualification."""

import json
import sqlite3

import pytest

pytest.importorskip(
    "cryptography.hazmat.primitives.asymmetric.mldsa", reason="optional PQ demo dependencies not installed"
)

from test_post_quantum_audit import CTX, IDS, NOW, ReplicaDouble  # noqa: E402

from inferentienet.post_quantum import HybridSigner, Rejected  # noqa: E402
from inferentienet.post_quantum.agent5_adapter import Agent5Context  # noqa: E402
from inferentienet.post_quantum.audit_quorum import AuditNode, AuditRoster  # noqa: E402
from inferentienet.post_quantum.checkpoint_tracker import CheckpointTracker  # noqa: E402
from inferentienet.post_quantum.merkle import consistency  # noqa: E402
from inferentienet.post_quantum.semantic_quorum import SemanticAuditNode, SemanticPolicy  # noqa: E402
from inferentienet.post_quantum.signing import canonical  # noqa: E402


@pytest.fixture
def root_env(tmp_path):
    signers = {name: HybridSigner.generate(name) for name in IDS}
    anchor_replica = ReplicaDouble(tmp_path / "anchor", [b"historical"])
    anchor = CTX.bridge_from_ledger(anchor_replica)
    roster = AuditRoster.configure(
        CTX.network_id, CTX.ledger_id, "test-epoch", {k: v.public_key for k, v in signers.items()}, anchor
    )
    replicas = {name: ReplicaDouble(tmp_path / name, [b"historical"]) for name in IDS}
    nodes = {
        name: AuditNode(tmp_path / (name + "-votes.sqlite"), signer, roster, replicas[name])
        for name, signer in signers.items()
    }
    return roster, signers, replicas, nodes


def test_tracker_rejects_still_current_older_certificate_and_clock_rollback(root_env, tmp_path):
    roster, _, replicas, nodes = root_env
    consumer = CheckpointTracker(tmp_path / "consumer.sqlite", roster)
    assert consumer.last_checkpoint() == roster.anchor
    old_votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    consumer.accept(roster.anchor, old_votes, anchor_proof=[], extension_proof=[], now=NOW)
    for replica in replicas.values():
        replica.leaves.append(b"extension")
    target = CTX.bridge_from_ledger(replicas[IDS[0]])
    proof = consistency(replicas[IDS[0]].entries(), 1)
    votes = [nodes[name].attest(now=NOW + 1) for name in IDS[:3]]
    assert consumer.accept(target, votes, anchor_proof=proof, extension_proof=proof, now=NOW + 1) == target
    reopened = CheckpointTracker(consumer.path, roster)
    assert reopened.last_checkpoint() == target
    assert roster.verify_certificate(roster.anchor, old_votes, anchor_proof=[], now=NOW + 2)
    with pytest.raises(Rejected, match="regression"):
        reopened.accept(roster.anchor, old_votes, anchor_proof=[], extension_proof=[], now=NOW + 2)
    with pytest.raises(Rejected, match="clock_rollback"):
        reopened.accept(target, votes, anchor_proof=proof, extension_proof=[], now=NOW)
    assert reopened.last_checkpoint() == target


def test_tracker_rejects_fresh_conflicting_quorum(root_env, tmp_path):
    roster, signers, replicas, nodes = root_env
    consumer = CheckpointTracker(tmp_path / "consumer.sqlite", roster)
    for replica in replicas.values():
        replica.leaves.append(b"first-extension")
    first = CTX.bridge_from_ledger(replicas[IDS[0]])
    proof = consistency(replicas[IDS[0]].entries(), 1)
    votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    consumer.accept(first, votes, anchor_proof=proof, extension_proof=proof, now=NOW)
    # Model three compromised keys: signatures alone still validate, but the
    # consumer's retained history must independently reject the fork.
    for leaves in ([b"historical", b"fork"], [b"historical", b"fork", b"third"]):
        fork = ReplicaDouble(tmp_path / "fork", leaves)
        cp = CTX.bridge_from_ledger(fork)
        fake = [
            signers[name].sign(
                kind="checkpoint",
                audience=roster.audience,
                message_id=roster.message_id(cp),
                sequence=cp["size"],
                payload=roster.payload(cp),
                issued_at=NOW + 1,
                expires_at=NOW + 61,
            )
            for name in IDS[:3]
        ]
        anchor_proof = consistency(leaves, 1)
        assert roster.verify_certificate(cp, fake, anchor_proof=anchor_proof, now=NOW + 1)
        with pytest.raises(Rejected, match="same_size_checkpoint_conflict|does_not_extend"):
            consumer.accept(
                cp, fake, anchor_proof=anchor_proof, extension_proof=consistency(leaves, 2), now=NOW + 1
            )
    assert consumer.last_checkpoint() == first


def test_tracker_corrupt_certificate_fails_closed(root_env, tmp_path):
    roster, _, _, nodes = root_env
    consumer = CheckpointTracker(tmp_path / "consumer.sqlite", roster)
    votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    consumer.accept(roster.anchor, votes, anchor_proof=[], extension_proof=[], now=NOW)
    with sqlite3.connect(consumer.path) as db:
        raw = db.execute("SELECT bundle FROM accepted_checkpoint").fetchone()[0]
        body = json.loads(raw)
        body["checkpoint"]["root"] = "00" * 48
        db.execute("UPDATE accepted_checkpoint SET bundle=?", (json.dumps(body).encode(),))
    with pytest.raises(Rejected):
        consumer.last_checkpoint()


@pytest.fixture
def semantic_env(tmp_path):
    pytest.importorskip("submissions.fairshare.trust.semantic_audit", reason="Agent 5 checkout unavailable")
    from submissions.fairshare.trust import crypto
    from submissions.fairshare.trust.ledger import AuditLedger
    from submissions.fairshare.trust.semantic_audit import approve_operator_event
    from submissions.fairshare.trust.store import TrustStore

    context = Agent5Context("semantic-test", "ledger-1", "audit")
    primary = AuditLedger(tmp_path / "primary.sqlite", context.network_id, context.ledger_id)
    store = TrustStore(primary)
    org_key = tmp_path / "org-key.pem"
    pub = crypto.generate_key(org_key)
    old_registrar = tmp_path / "legacy-registrar.pem"
    old_pub = crypto.generate_key(old_registrar)
    store.register(
        crypto.sign(
            org_key,
            "uitvoering",
            {
                **store.context("register"),
                "organization": "uitvoering",
                "public_key": pub,
            },
        ),
        now=NOW,
    )
    approvals = {
        0: approve_operator_event(
            old_registrar, context.network_id, context.ledger_id, 0, primary.entries()[0]
        )
    }
    anchor = context.bridge_from_ledger(primary)
    signers = {name: HybridSigner.generate(name) for name in IDS}
    registrar = HybridSigner.generate("hybrid-registrar")
    roster = AuditRoster.configure(
        context.network_id,
        context.ledger_id,
        "epoch-1",
        {k: v.public_key for k, v in signers.items()},
        anchor,
    )
    policy = SemanticPolicy(roster, bytes.fromhex(old_pub), registrar.public_key)
    replicas = {
        name: AuditLedger(
            tmp_path / (name + "-replica.sqlite"), context.network_id, context.ledger_id, role="replica"
        )
        for name in IDS
    }
    for replica in replicas.values():
        replica.replicate_from(primary)
    base_nodes = {
        name: AuditNode(tmp_path / (name + "-votes.sqlite"), signers[name], roster, replicas[name])
        for name in IDS
    }
    nodes = {name: SemanticAuditNode(node, policy) for name, node in base_nodes.items()}
    return context, primary, store, org_key, approvals, registrar, roster, policy, replicas, nodes


def _extend(env):
    from submissions.fairshare.trust import crypto

    context, primary, store, org_key, _, _, _, _, replicas, _ = env
    store.publish_capacity(
        crypto.sign(
            org_key,
            "uitvoering",
            {
                **store.context("capacity"),
                "organization": "uitvoering",
                "sequence": 1,
                "issued_at": NOW + 1,
                "expires_at": NOW + 61,
                "available_ref_work": 5,
                "total_ref_work": 10,
                "model_ids": ["synthetic-model"],
                "policy_version": "demo-policy",
            },
        ),
        now=NOW + 1,
    )
    for name in IDS[:3]:
        replicas[name].replicate_from(primary)
    return context.bridge_from_ledger(primary)


def _votes(env, cp, now):
    _, _, _, _, approvals, registrar, _, policy, _, nodes = env
    auth = policy.authorize(registrar, cp, approvals, now=now)
    votes = [nodes[name].attest(cp, approvals, auth, now=now) for name in IDS[:3]]
    return auth, votes


def test_actual_semantic_quorum_and_pinned_tracker(semantic_env, tmp_path):
    env = semantic_env
    _, primary, _, _, _, _, roster, policy, replicas, _ = env
    consumer = CheckpointTracker(tmp_path / "semantic-consumer.sqlite", roster, semantic_policy=policy)
    auth_old, votes_old = _votes(env, roster.anchor, NOW)
    assert policy.verify_certificate(
        roster.anchor, votes_old, authorization=auth_old, anchor_proof=[], now=NOW
    )
    consumer.accept(
        roster.anchor, votes_old, authorization=auth_old, anchor_proof=[], extension_proof=[], now=NOW
    )
    cp = _extend(env)
    proof = consistency(primary.entries(), 1)
    auth, votes = _votes(env, cp, NOW + 2)
    assert policy.verify_certificate(cp, votes, authorization=auth, anchor_proof=proof, now=NOW + 2)
    consumer.accept(cp, votes, authorization=auth, anchor_proof=proof, extension_proof=proof, now=NOW + 2)
    reopened = CheckpointTracker(consumer.path, roster, semantic_policy=policy)
    assert reopened.last_checkpoint() == cp
    assert replicas[IDS[3]].checkpoint()["size"] == 1
    assert policy.verify_certificate(
        roster.anchor, votes_old, authorization=auth_old, anchor_proof=[], now=NOW + 3
    )
    with pytest.raises(Rejected, match="regression"):
        reopened.accept(
            roster.anchor, votes_old, authorization=auth_old, anchor_proof=[], extension_proof=[], now=NOW + 3
        )
    with pytest.raises(Rejected):
        reopened.accept(cp, [v["base"] for v in votes], anchor_proof=proof, extension_proof=[], now=NOW + 3)
    with pytest.raises(Rejected, match="policy_changed"):
        CheckpointTracker(consumer.path, roster)
    assert reopened.last_checkpoint() == cp


@pytest.mark.parametrize(
    "attack",
    [
        "no_pq",
        "swap_pair",
        "swap_base",
        "wrong_manifest",
        "new_manifest",
        "expired",
        "duplicate",
        "two",
        "root_only",
    ],
)
def test_semantic_profile_downgrade_and_substitution(semantic_env, attack):
    env = semantic_env
    _, primary, _, _, approvals, registrar, roster, policy, _, _ = env
    cp = _extend(env)
    proof = consistency(primary.entries(), 1)
    auth, votes = _votes(env, cp, NOW + 2)
    now = NOW + 2
    if attack == "no_pq":
        altered = json.loads(votes[-1]["semantic"])
        del altered["signatures"]["mldsa65"]
        votes[-1]["semantic"] = canonical(altered)
    elif attack == "swap_pair":
        votes[-1]["semantic"] = votes[0]["semantic"]
    elif attack == "swap_base":
        votes[-1]["base"] = votes[0]["base"]
    elif attack == "wrong_manifest":
        auth = policy.authorize(registrar, cp, {}, now=NOW + 2)
    elif attack == "new_manifest":
        auth = policy.authorize(registrar, cp, approvals, now=NOW + 2)
    elif attack == "expired":
        now += 120
    elif attack == "duplicate":
        votes = [votes[0]] * 3
    elif attack == "two":
        votes = votes[:2]
    else:
        votes = [v["base"] for v in votes]
    assert not policy.verify_certificate(cp, votes, authorization=auth, anchor_proof=proof, now=now)
    assert roster.roster_id == policy.roster.roster_id


def test_registrar_manifest_does_not_replace_business_validation(semantic_env):
    _, _, _, _, approvals, registrar, roster, policy, _, nodes = semantic_env
    node = nodes[IDS[0]]
    forged_auth = policy.authorize(registrar, roster.anchor, {}, now=NOW)
    with pytest.raises(Rejected, match="legacy_semantic_replay_failed"):
        node.attest(roster.anchor, {}, forged_auth, now=NOW)
    correct = policy.authorize(registrar, roster.anchor, approvals, now=NOW)
    with pytest.raises(Rejected, match="approval_bundle_mismatch"):
        node.attest(roster.anchor, {}, correct, now=NOW)
    with pytest.raises(Rejected, match="wrong_registrar_signer"):
        policy.authorize(HybridSigner.generate("wrong"), roster.anchor, approvals, now=NOW)
    assert node.attest(roster.anchor, approvals, correct, now=NOW)


def test_invalid_legacy_event_even_with_hybrid_approval(semantic_env):
    context, _, _, _, approvals, registrar, _, policy, replicas, nodes = semantic_env
    replica = replicas[IDS[0]]
    # Simulate compromised replication input, without any real system/data.
    with replica.transaction() as db:
        replica._append(db, replica._entries(db), {"kind": "unknown-event"})
    cp = context.bridge_from_ledger(replica)
    auth = policy.authorize(registrar, cp, approvals, now=NOW)
    with pytest.raises(Rejected, match="legacy_semantic_replay_failed"):
        nodes[IDS[0]].attest(cp, approvals, auth, now=NOW)


def test_snapshot_race_does_not_get_semantic_vote(semantic_env, monkeypatch):
    context, _, _, _, approvals, registrar, roster, policy, replicas, nodes = semantic_env
    replica = replicas[IDS[0]]
    original = replica.entries
    calls = 0

    def append_between_replay_and_vote():
        nonlocal calls
        calls += 1
        if calls == 2:
            with replica.transaction() as db:
                replica._append(db, replica._entries(db), {"kind": "unvalidated-event"})
        return original()

    monkeypatch.setattr(replica, "entries", append_between_replay_and_vote)
    auth = policy.authorize(registrar, roster.anchor, approvals, now=NOW)
    with pytest.raises(Rejected, match="replica_changed_before_vote"):
        nodes[IDS[0]].attest(roster.anchor, approvals, auth, now=NOW)
    assert context.bridge_from_ledger(replica)["size"] == 2


def test_registrar_and_audit_key_independence(semantic_env):
    _, _, _, _, _, _, roster, policy, _, nodes = semantic_env
    with pytest.raises(Rejected, match="registrar_is_audit_node"):
        SemanticPolicy(roster, policy.legacy_registrar_key, roster.keys[IDS[0]])
    with pytest.raises(Rejected, match="independent"):
        SemanticPolicy(roster, roster.keys[IDS[0]].ed25519, policy.registrar)
    different = SemanticPolicy(
        roster, policy.legacy_registrar_key, HybridSigner.generate("replacement-registrar").public_key
    )
    with pytest.raises(Rejected, match="semantic_policy_changed"):
        SemanticAuditNode(nodes[IDS[0]].node, different)
