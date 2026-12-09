"""Four fixed audit identities; three signatures attest one identical log root.

This is checkpoint attestation, NOT BFT consensus, a distributed lock, or
independent verification of inference. The demo has no network protocol.
"""
import json
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from . import merkle
from .crypto import canonical, fields, hex_bytes, identifier, public_key, require, sign, verify
from .ledger import validate_checkpoint


class CheckpointQuorum:
    def __init__(self, network_id, ledger_id, public_keys):
        self.network_id = identifier(network_id)
        self.ledger_id = identifier(ledger_id)
        require(type(public_keys) is dict and len(public_keys) == 4, "exactly four audit nodes")
        for node_id, key in public_keys.items():
            identifier(node_id)
            hex_bytes(key, 32)
        require(len(set(public_keys.values())) == 4, "audit keys must be distinct")
        self._keys = dict(public_keys)
        self.config_hash = sha256(canonical({
            "network_id": self.network_id, "ledger_id": self.ledger_id,
            "audit_public_keys": self._keys})).hexdigest()

    def verify(self, checkpoint, attestations):
        """Strict 3-of-4, distinct configured IDs/keys, exact checkpoint bytes."""
        from .crypto import TrustError
        try:
            validate_checkpoint(checkpoint, self.network_id, self.ledger_id)
            require(type(attestations) is list and 3 <= len(attestations) <= 4, "not a quorum")
            seen = set()
            for env in attestations:
                fields(env, "signer payload signature")
                signer = identifier(env["signer"])
                require(signer in self._keys and signer not in seen, "unknown or duplicate audit node")
                require(canonical(env["payload"]) == canonical(checkpoint), "checkpoint mismatch")
                require(verify(env, self._keys[signer]), "invalid audit signature")
                seen.add(signer)
            return True
        except (TrustError, KeyError, TypeError):
            return False


class AuditNode:
    def __init__(self, node_id, private_path, replica, quorum):
        self.node_id = identifier(node_id)
        self.private_path = Path(private_path)
        self.replica = replica
        self.quorum = quorum
        require(replica.role == "replica", "audit node requires its own replica")
        require((replica.network_id, replica.ledger_id) ==
                (quorum.network_id, quorum.ledger_id), "wrong replica context")
        require(node_id in quorum._keys and public_key(private_path) == quorum._keys[node_id],
                "audit key mismatch")
        with replica.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS audit_last_vote (
                         singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                         size INTEGER NOT NULL, root TEXT NOT NULL, envelope BLOB NOT NULL)""")
            for name, value in (("audit_node_id", node_id), ("audit_config_hash", quorum.config_hash)):
                db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (name, value))
                require(db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()[0]
                        == value, "replica already assigned or audit roster changed")

    def attest(self, checkpoint, consistency_proof):
        """Sign only a locally held root extending the last persisted vote.

        The caller supplies the CT-style consistency proof from the last
        vote (empty for the initial/unchanged root). The node checks its
        independently held replica and durable last vote in one transaction.
        """
        validate_checkpoint(checkpoint, self.quorum.network_id, self.quorum.ledger_id)
        with self.replica.transaction() as db:
            entries = self.replica._entries(db)
            local = self.replica.checkpoint_for(entries)
            require(canonical(checkpoint) == canonical(local), "checkpoint differs from local replica")
            last = db.execute("SELECT size, root, envelope FROM audit_last_vote WHERE singleton=1").fetchone()
            if last:
                old_size, old_root, old_envelope = last
                env = json.loads(old_envelope)
                old_checkpoint = {"kind": "checkpoint", "network_id": self.quorum.network_id,
                                  "ledger_id": self.quorum.ledger_id, "size": old_size,
                                  "root": old_root}
                require(env["signer"] == self.node_id and
                        verify(env, self.quorum._keys[self.node_id]) and
                        canonical(env["payload"]) == canonical(old_checkpoint),
                        "invalid persisted vote")
                require(merkle.verify_consistency(old_size, local["size"], old_root,
                                                  local["root"], consistency_proof),
                        "checkpoint does not extend prior vote")
                if old_size == local["size"]:
                    return env
            else:
                require(type(consistency_proof) is list and not consistency_proof,
                        "first vote must use empty proof")
            env = sign(self.private_path, self.node_id, local)
            db.execute("""INSERT INTO audit_last_vote VALUES (1,?,?,?)
                          ON CONFLICT(singleton) DO UPDATE SET
                          size=excluded.size, root=excluded.root, envelope=excluded.envelope""",
                       (local["size"], local["root"], canonical(env)))
            return env


class HELDAdapter(Protocol):
    """Future optional asynchronous checkpoint anchor; deliberately unimplemented.

    Only a checkpoint and its attestation bundle may cross this seam, not
    the underlying entries. Do not invoke from inference or settlement.
    An anchor reference is not proof of inference or of finality.
    """
    def publish_checkpoint(self, checkpoint: dict, attestations: list[dict]) -> str:
        ...
