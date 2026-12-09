"""Exhaustive small-tree and adversarial hybrid audit tests."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256, sha384
from pathlib import Path

import pytest

pytest.importorskip(
    "cryptography.hazmat.primitives.asymmetric.mldsa", reason="optional PQ demo dependencies not installed"
)

from inferentienet.post_quantum import HybridPublicKey, HybridSigner, Rejected  # noqa: E402
from inferentienet.post_quantum.agent5_adapter import Agent5Context  # noqa: E402
from inferentienet.post_quantum.audit_quorum import AuditNode, AuditRoster  # noqa: E402
from inferentienet.post_quantum.merkle import (  # noqa: E402
    ROOT_PROFILE,
    consistency,
    inclusion,
    root,
    verify_consistency,
    verify_inclusion,
)
from inferentienet.post_quantum.signing import canonical  # noqa: E402

NOW = 1_800_000_000
CTX = Agent5Context("test-network", "test-ledger", "audit")
IDS = ("audit-a", "audit-b", "audit-c", "audit-d")


def reference_root(leaves, *, pq):
    """Independent small-tree reference, preserving the previous v2 root bytes."""
    h = sha384 if pq else sha256
    prefix = b"OneGov/audit/merkle-sha384-v2\x00" if pq else b""
    if not leaves:
        return h(prefix + (b"\x02" if pq else b"")).digest()
    if len(leaves) == 1:
        return h(prefix + b"\x00" + leaves[0]).digest()
    split = max(2**i for i in range(len(leaves).bit_length()) if 2**i < len(leaves))
    return h(
        prefix + b"\x01" + reference_root(leaves[:split], pq=pq) + reference_root(leaves[split:], pq=pq)
    ).digest()


def test_exhaustive_small_trees_and_old_root_vectors():
    inclusions = extensions = 0
    for n in range(65):
        leaves = [f"leaf-{i}".encode() for i in range(n)]
        target = root(leaves).hex()
        assert target == reference_root(leaves, pq=True).hex()
        for i, leaf in enumerate(leaves):
            proof = inclusion(leaves, i)
            assert len(proof) <= n.bit_length()
            assert verify_inclusion(leaf, i, n, proof, target, root_profile=ROOT_PROFILE)
            assert not verify_inclusion(b"tampered", i, n, proof, target, root_profile=ROOT_PROFILE)
            if proof:
                assert not verify_inclusion(leaf, i, n, proof[:-1], target, root_profile=ROOT_PROFILE)
            assert not verify_inclusion(leaf, i, n, proof + ["00" * 48], target, root_profile=ROOT_PROFILE)
            inclusions += 1
        for m in range(n + 1):
            old = root(leaves[:m]).hex()
            proof = consistency(leaves, m)
            assert len(proof) <= n.bit_length() + 1
            assert verify_consistency(m, n, old, target, proof, root_profile=ROOT_PROFILE)
            if proof:
                assert not verify_consistency(m, n, old, target, proof[:-1], root_profile=ROOT_PROFILE)
                assert not verify_consistency(m, n, old, "00" * 48, proof, root_profile=ROOT_PROFILE)
            assert not verify_consistency(m, n, old, target, proof + ["00" * 48], root_profile=ROOT_PROFILE)
            extensions += 1
    assert inclusions == 2080
    assert extensions == 2145


@pytest.mark.parametrize(
    "bad_proof", [None, [], ["00" * 32], ["GG" * 48], ["00" * 48] * 65, [True], {"a": "b"}]
)
def test_malformed_proofs(bad_proof):
    leaves = [b"a", b"b", b"c"]
    target = root(leaves).hex()
    assert not verify_inclusion(b"a", 0, 3, bad_proof, target, root_profile=ROOT_PROFILE)
    assert not verify_consistency(1, 3, root(leaves[:1]).hex(), target, bad_proof, root_profile=ROOT_PROFILE)


def test_wrong_profile_and_tree_size():
    leaves = [b"a", b"b", b"c"]
    target = root(leaves).hex()
    proof = inclusion(leaves, 0)
    for size, index in [(0, 0), (3, True), (True, 0), (3, 3), (3, -1), (2**53, 0), ("3", 0)]:
        assert not verify_inclusion(b"a", index, size, proof, target, root_profile=ROOT_PROFILE)
    assert not verify_inclusion(b"a", 0, 3, proof, target, root_profile="legacy")
    assert not verify_consistency(
        1, 3, root(leaves[:1]).hex(), target, consistency(leaves, 1), root_profile="legacy"
    )
    assert not verify_consistency(4, 3, target, target, [], root_profile=ROOT_PROFILE)
    assert not verify_consistency(0, 0, root([]).hex(), target, [], root_profile=ROOT_PROFILE)


class ReplicaDouble:
    """Explicit local test double, uses reference v1 roots; no actual Agent 5 dependency."""

    role = "replica"
    network_id = CTX.network_id
    ledger_id = CTX.ledger_id

    def __init__(self, path, leaves):
        self.path = Path(path)
        self.leaves = list(leaves)

    def entries(self):
        return list(self.leaves)

    def checkpoint_for(self, entries):
        return {
            **CTX.metadata("checkpoint"),
            "size": len(entries),
            "root": reference_root(entries, pq=False).hex(),
        }


@pytest.fixture
def audit_env(tmp_path):
    signers = {name: HybridSigner.generate(name) for name in IDS}
    anchor_replica = ReplicaDouble(tmp_path / "anchor", [b"historical"])
    anchor = CTX.bridge_from_ledger(anchor_replica)
    roster = AuditRoster.configure(
        CTX.network_id, CTX.ledger_id, "epoch-1", {k: v.public_key for k, v in signers.items()}, anchor
    )
    leaves = [b"historical", b"second", b"third"]
    replicas = {name: ReplicaDouble(tmp_path / (name + "-ledger"), leaves) for name in IDS}
    nodes = {
        name: AuditNode(tmp_path / (name + "-vote.sqlite"), signer, roster, replicas[name])
        for name, signer in signers.items()
    }
    return roster, signers, replicas, nodes


def test_three_of_four_and_anchor_proof(audit_env):
    roster, _, replicas, nodes = audit_env
    replica = replicas[IDS[0]]
    cp = CTX.bridge_from_ledger(replica)
    proof = consistency(replica.entries(), roster.anchor["size"])
    votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    assert roster.verify_certificate(cp, votes, anchor_proof=proof, now=NOW)
    assert not roster.verify_certificate(cp, votes[:2], anchor_proof=proof, now=NOW)
    assert not roster.verify_certificate(cp, [votes[0]] * 3, anchor_proof=proof, now=NOW)
    assert not roster.verify_certificate(cp, votes, anchor_proof=[], now=NOW)
    assert not roster.verify_certificate(cp, votes, anchor_proof=proof, now=NOW + 120)
    assert not roster.verify_certificate(cp, votes, anchor_proof=proof, now=NOW - 1)
    assert not roster.verify_certificate(dict(cp, root="00" * 48), votes, anchor_proof=proof, now=NOW)
    fourth = nodes[IDS[3]].attest(now=NOW)
    assert roster.verify_certificate(cp, votes + [fourth], anchor_proof=proof, now=NOW)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_pq",
        "missing_ed",
        "profile",
        "issuer",
        "payload",
        "wrong_roster",
        "legacy_only",
        "bad_signature",
        "bool_size",
    ],
)
def test_quorum_rejects_tampering(audit_env, mutation):
    roster, signers, replicas, nodes = audit_env
    cp = CTX.bridge_from_ledger(replicas[IDS[0]])
    proof = consistency(replicas[IDS[0]].entries(), 1)
    votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    vote = json.loads(votes[-1])
    if mutation == "missing_pq":
        del vote["signatures"]["mldsa65"]
    elif mutation == "missing_ed":
        del vote["signatures"]["ed25519"]
    elif mutation == "profile":
        vote["profile"] = "legacy-ed25519"
    elif mutation == "issuer":
        vote["issuer"] = IDS[3]
    elif mutation == "payload":
        vote["payload"]["checkpoint"]["root"] = "ab" * 48
    elif mutation == "wrong_roster":
        vote["payload"]["roster_id"] = "00" * 48
    elif mutation == "legacy_only":
        vote = {"signer": IDS[2], "payload": cp, "signature": "00" * 64}
    elif mutation == "bad_signature":
        vote["signatures"]["mldsa65"] = "A" * 4412
    else:
        # Valid dual signature over a semantically invalid payload.
        wrong = roster.payload(cp)
        wrong["checkpoint"] = dict(cp, size=True)
        votes[-1] = signers[IDS[2]].sign(
            kind="checkpoint",
            audience=roster.audience,
            message_id=roster.message_id(cp),
            sequence=cp["size"],
            payload=wrong,
            issued_at=NOW,
            expires_at=NOW + 60,
        )
        assert not roster.verify_certificate(cp, votes, anchor_proof=proof, now=NOW)
        return
    votes[-1] = canonical(vote)
    assert not roster.verify_certificate(cp, votes, anchor_proof=proof, now=NOW)


def test_durable_last_vote_refresh_and_rollback(audit_env):
    roster, signers, replicas, nodes = audit_env
    name = IDS[0]
    replica = replicas[name]
    node = nodes[name]
    first = node.attest(now=NOW)
    reopened = AuditNode(node.path, signers[name], roster, replica)
    assert reopened.attest(now=NOW + 1) == first
    with pytest.raises(Rejected, match="clock_rollback"):
        reopened.attest(now=NOW - 1)
    refreshed = reopened.attest(now=NOW + 120)
    assert refreshed != first
    original_leaves = replica.entries()
    replica.leaves = original_leaves[:2]
    with pytest.raises(Rejected, match="conflicts_with_durable"):
        reopened.attest(now=NOW + 121)
    replica.leaves = original_leaves[:2] + [b"fork"]
    with pytest.raises(Rejected, match="conflicts_with_durable"):
        reopened.attest(now=NOW + 121)
    replica.leaves = original_leaves + [b"valid-extension"]
    extension = reopened.attest(now=NOW + 121)
    assert roster.verify_vote(extension, CTX.bridge_from_ledger(replica), node=name, now=NOW + 121)
    replica.leaves = original_leaves
    with pytest.raises(Rejected, match="conflicts_with_durable"):
        reopened.attest(now=NOW + 122)


def test_wrong_anchor_roster_or_replica(audit_env, tmp_path):
    roster, signers, replicas, nodes = audit_env
    name = IDS[0]
    replica = replicas[name]
    replica.leaves[0] = b"different-history"
    with pytest.raises(Rejected, match="migration_anchor"):
        nodes[name].attest(now=NOW)
    new_roster = AuditRoster.configure(
        roster.network_id, roster.ledger_id, "epoch-2", roster.keys, roster.anchor
    )
    with pytest.raises(Rejected, match="configuration_mismatch"):
        AuditNode(nodes[name].path, signers[name], new_roster, replica)
    with pytest.raises(Rejected, match="not_in_roster"):
        AuditNode(tmp_path / "wrong-key", HybridSigner.generate(name), roster, replica)
    replica.role = "primary"
    with pytest.raises(Rejected, match="matching_replica"):
        AuditNode(tmp_path / "wrong-replica", signers[name], roster, replica)


def test_duplicate_component_and_roster_immutability(audit_env):
    roster, _, _, _ = audit_env
    keys = dict(roster.keys)
    keys[IDS[1]] = HybridPublicKey(IDS[1], keys[IDS[0]].ed25519, keys[IDS[1]].mldsa65)
    with pytest.raises(Rejected, match="distinct"):
        AuditRoster.configure(roster.network_id, roster.ledger_id, "epoch-1", keys, roster.anchor)
    with pytest.raises(TypeError):
        roster.keys[IDS[1]] = keys[IDS[1]]
    anchor = roster.anchor
    anchor["size"] = 0
    assert roster.anchor["size"] == 1


def test_actual_agent5_migration_and_three_hybrid_replicas(tmp_path):
    """Actual old quorum verifies the anchor; real independent DB replicas attest v2."""
    pytest.importorskip("submissions.fairshare.trust.store", reason="Agent 5 checkout unavailable")
    from submissions.fairshare.trust import crypto
    from submissions.fairshare.trust.audit import AuditNode as LegacyNode
    from submissions.fairshare.trust.audit import CheckpointQuorum
    from submissions.fairshare.trust.ledger import AuditLedger
    from submissions.fairshare.trust.store import TrustStore

    primary = AuditLedger(tmp_path / "primary.sqlite", CTX.network_id, CTX.ledger_id)
    store = TrustStore(primary)
    org_key = tmp_path / "org-key.pem"
    pub = crypto.generate_key(org_key)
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
    legacy_anchor = primary.checkpoint()
    legacy_keys = {name: tmp_path / (name + "-legacy.pem") for name in IDS}
    legacy_quorum = CheckpointQuorum(
        CTX.network_id, CTX.ledger_id, {name: crypto.generate_key(path) for name, path in legacy_keys.items()}
    )
    replicas = {
        name: AuditLedger(
            tmp_path / (name + "-replica.sqlite"), CTX.network_id, CTX.ledger_id, role="replica"
        )
        for name in IDS
    }
    for replica in replicas.values():
        replica.replicate_from(primary)
    legacy_votes = [
        LegacyNode(name, legacy_keys[name], replicas[name], legacy_quorum).attest(legacy_anchor, [])
        for name in IDS[:3]
    ]
    assert legacy_quorum.verify(legacy_anchor, legacy_votes)
    anchor = CTX.bridge_from_ledger(primary)
    assert anchor["legacy"]["root"] == legacy_anchor["root"]
    assert primary.checkpoint() == legacy_anchor

    signers = {name: HybridSigner.generate(name) for name in IDS}
    roster = AuditRoster.configure(
        CTX.network_id,
        CTX.ledger_id,
        "migration-epoch",
        {k: v.public_key for k, v in signers.items()},
        anchor,
    )
    nodes = {
        name: AuditNode(tmp_path / (name + "-hybrid-votes.sqlite"), signers[name], roster, replicas[name])
        for name in IDS
    }
    votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    assert roster.verify_certificate(anchor, votes, anchor_proof=[], now=NOW)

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
    for name in IDS[:3]:  # fourth logical replica offline
        replicas[name].replicate_from(primary)
    new = CTX.bridge_from_ledger(primary)
    proof = consistency(primary.entries(), anchor["size"])
    new_votes = [nodes[name].attest(now=NOW + 2) for name in IDS[:3]]
    assert roster.verify_certificate(new, new_votes, anchor_proof=proof, now=NOW + 2)
    assert not roster.verify_certificate(new, new_votes[:2], anchor_proof=proof, now=NOW + 2)
    assert not roster.verify_certificate(new, new_votes[:2] + [votes[2]], anchor_proof=proof, now=NOW + 2)
    assert legacy_quorum.verify(legacy_anchor, legacy_votes)
    assert replicas[IDS[3]].checkpoint() == legacy_anchor
    assert primary.checkpoint()["root"] == new["legacy"]["root"]


def test_concurrent_vote_is_idempotent(audit_env):
    _, _, _, nodes = audit_env
    node = nodes[IDS[0]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        votes = list(pool.map(lambda _: node.attest(now=NOW), range(8)))
    assert len(set(votes)) == 1


def test_persisted_vote_signature_checked(audit_env):
    _, _, _, nodes = audit_env
    node = nodes[IDS[0]]
    node.attest(now=NOW)
    with sqlite3.connect(node.path) as db:
        wire = db.execute("SELECT wire FROM last_vote").fetchone()[0]
        body = json.loads(wire)
        body["payload"]["checkpoint"]["root"] = "00" * 48
        db.execute("UPDATE last_vote SET wire=?", (canonical(body),))
    with pytest.raises(Rejected):
        node.attest(now=NOW + 1)


def test_same_numeric_value_wrong_json_type_rejected(audit_env):
    roster, signers, replicas, nodes = audit_env
    for replica in replicas.values():
        replica.leaves = replica.leaves[:1]
    cp = roster.anchor
    votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    assert roster.verify_certificate(cp, votes, anchor_proof=[], now=NOW)
    payload = roster.payload(cp)
    payload["checkpoint"] = dict(cp, size=True)
    invalid = signers[IDS[2]].sign(
        kind="checkpoint",
        audience=roster.audience,
        message_id=roster.message_id(cp),
        sequence=1,
        payload=payload,
        issued_at=NOW,
        expires_at=NOW + 60,
    )
    assert not roster.verify_certificate(cp, votes[:2] + [invalid], anchor_proof=[], now=NOW)


def test_cross_epoch_votes_rejected(audit_env):
    roster, _, replicas, nodes = audit_env
    cp = CTX.bridge_from_ledger(replicas[IDS[0]])
    proof = consistency(replicas[IDS[0]].entries(), 1)
    votes = [nodes[name].attest(now=NOW) for name in IDS[:3]]
    other = AuditRoster.configure(roster.network_id, roster.ledger_id, "epoch-2", roster.keys, roster.anchor)
    assert not other.verify_certificate(cp, votes, anchor_proof=proof, now=NOW)
