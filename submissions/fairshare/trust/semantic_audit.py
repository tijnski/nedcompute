"""Optional independent semantic replay and registrar-bound audit profile.

Compatible with the existing trust store and Merkle wire format. A normal
checkpoint certificate does not imply this profile was exercised.
"""

import json
import tempfile
from hashlib import sha256
from pathlib import Path

from .crypto import TrustError, canonical, fields, hex_bytes, identifier, integer, require, sign, verify
from .ledger import AuditLedger
from .store import TrustStore

PROFILE = "semantic-replay-v1"
OPERATOR_EVENTS = frozenset({"registration", "revocation", "settlement"})
MAX_ENTRIES = 10_000
MAX_EVENT_BYTES = 65_536


def _event(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_EVENT_BYTES, "invalid event bytes")
    try:
        event = json.loads(raw)
        require(type(event) is dict and canonical(event) == raw, "noncanonical event")
        require(type(event.get("kind")) is str, "missing event kind")
        return event
    except (ValueError, TypeError, RecursionError) as exc:
        raise TrustError("invalid canonical event") from exc


def approval_payload(network_id, ledger_id, index, raw):
    event = _event(raw)
    require(event["kind"] in OPERATOR_EVENTS, "not an operator event")
    return {
        "kind": "operator_approval",
        "network_id": identifier(network_id),
        "ledger_id": identifier(ledger_id),
        "event_index": integer(index),
        "event_sha256": sha256(raw).hexdigest(),
        "event_kind": event["kind"],
        "profile": PROFILE,
    }


def approve_operator_event(private_path, network_id, ledger_id, index, raw):
    """Call only after an authorised registrar actually reviews the exact event."""
    return sign(private_path, "registrar", approval_payload(network_id, ledger_id, index, raw))


def _approval_digest(approvals):
    require(type(approvals) is dict, "approval map required")
    for idx in approvals:
        integer(idx)
    return sha256(
        canonical([{"index": idx, "envelope": approvals[idx]} for idx in sorted(approvals)])
    ).hexdigest()


def validate_replay(entries, network_id, ledger_id, registrar_public_key, approvals):
    """Reconstruct every event through public business validators on a fresh DB.

    Registrar approvals are independently provisioned, signed, and bound to the
    exact canonical bytes and index of every operator-controlled event. This
    validates claims and internal accounting, not real execution or true time.
    """
    hex_bytes(registrar_public_key, 32)
    require(type(entries) is list and len(entries) <= MAX_ENTRIES, "invalid replay size")
    digest = _approval_digest(approvals)
    expected_approvals = set()
    with tempfile.TemporaryDirectory(prefix="onegov-semantic-replay-") as directory:
        scratch = AuditLedger(Path(directory) / "scratch.sqlite", network_id, ledger_id)
        store = TrustStore(scratch)
        for index, raw in enumerate(entries):
            event = _event(raw)
            kind = event["kind"]
            if kind in OPERATOR_EVENTS:
                expected_approvals.add(index)
                envelope = approvals.get(index)
                fields(envelope, "signer payload signature")
                require(envelope["signer"] == "registrar", "wrong operator approval signer")
                require(
                    canonical(envelope["payload"])
                    == canonical(approval_payload(network_id, ledger_id, index, raw))
                    and verify(envelope, registrar_public_key),
                    "invalid operator approval",
                )
            if kind == "registration":
                fields(event, "kind envelope recorded_at")
                require(
                    event["envelope"]["payload"]["public_key"] != registrar_public_key,
                    "registrar and organisation key must differ",
                )
                store.register(event["envelope"], now=event["recorded_at"])
            elif kind == "revocation":
                fields(event, "kind organization reason_code recorded_at")
                store.revoke(event["organization"], event["reason_code"], now=event["recorded_at"])
            elif kind == "capacity":
                fields(event, "kind envelope recorded_at")
                store.publish_capacity(event["envelope"], now=event["recorded_at"])
            elif kind == "receipt":
                fields(event, "kind envelope recorded_at")
                store.submit_receipt(event["envelope"], now=event["recorded_at"])
            elif kind in ("confirm", "dispute"):
                fields(event, "kind envelopes")
                envs = event["envelopes"]
                require(type(envs) is list and len(envs) == 1, "one action envelope required")
                (store.confirm if kind == "confirm" else store.dispute)(envs[0])
            elif kind == "resolve":
                fields(event, "kind envelopes")
                store.resolve(event["envelopes"])
            elif kind == "settlement":
                fields(event, "kind batch")
                batch = event["batch"]
                store.settle(batch["attempt_ids"], execution_mode=batch["execution_mode"])
            else:
                raise TrustError("unknown event kind")
            replayed = scratch.entries()
            require(len(replayed) == index + 1 and replayed[-1] == raw, "event differs from validated replay")
        require(set(approvals) == expected_approvals, "missing or extra operator approval")
        return {"checkpoint": scratch.checkpoint(), "approval_digest": digest, "profile": PROFILE}


def _validation_payload(quorum, checkpoint, registrar_public_key, approval_digest):
    hex_bytes(registrar_public_key, 32)
    hex_bytes(approval_digest, 32)
    return {
        "kind": "semantic_checkpoint",
        "profile": PROFILE,
        "checkpoint": checkpoint,
        "audit_config_hash": quorum.config_hash,
        "registrar_public_key_sha256": sha256(bytes.fromhex(registrar_public_key)).hexdigest(),
        "approval_digest": approval_digest,
    }


class SemanticAuditNode:
    """Optional wrapper; preserves the existing AuditNode wire-format vote."""

    def __init__(self, node, registrar_public_key):
        hex_bytes(registrar_public_key, 32)
        require(
            registrar_public_key not in node.quorum._keys.values(),
            "registrar must be independent of audit keys",
        )
        self.node = node
        self.registrar_public_key = registrar_public_key
        with node.replica.transaction() as db:
            for name, value in (
                ("semantic_profile", PROFILE),
                ("semantic_registrar_key", registrar_public_key),
            ):
                db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (name, value))
                require(
                    db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()[0] == value,
                    "semantic trust configuration changed",
                )

    def attest(self, checkpoint, consistency_proof, approvals):
        entries = self.node.replica.entries()
        result = validate_replay(
            entries,
            self.node.quorum.network_id,
            self.node.quorum.ledger_id,
            self.registrar_public_key,
            approvals,
        )
        require(canonical(result["checkpoint"]) == canonical(checkpoint), "semantic checkpoint mismatch")
        # Existing AuditNode checks the exact same root again under its signing
        # transaction, so an intervening append cannot obtain a vote for a new root.
        vote = self.node.attest(checkpoint, consistency_proof)
        semantic = sign(
            self.node.private_path,
            self.node.node_id,
            _validation_payload(
                self.node.quorum, checkpoint, self.registrar_public_key, result["approval_digest"]
            ),
        )
        return {"checkpoint_vote": vote, "semantic_vote": semantic}


def verify_semantic_quorum(quorum, checkpoint, votes, registrar_public_key, approvals):
    """Three distinct paired votes for one checkpoint, profile and approval set."""
    try:
        require(type(votes) is list and 3 <= len(votes) <= 4, "not a semantic quorum")
        require(registrar_public_key not in quorum._keys.values(), "registrar/audit key collision")
        expected = _validation_payload(quorum, checkpoint, registrar_public_key, _approval_digest(approvals))
        normal = []
        seen = set()
        for pair in votes:
            fields(pair, "checkpoint_vote semantic_vote")
            base, semantic = pair["checkpoint_vote"], pair["semantic_vote"]
            fields(base, "signer payload signature")
            fields(semantic, "signer payload signature")
            signer = identifier(base["signer"])
            require(
                signer in quorum._keys and signer not in seen and semantic["signer"] == signer,
                "invalid or duplicate semantic signer",
            )
            require(
                canonical(semantic["payload"]) == canonical(expected)
                and verify(semantic, quorum._keys[signer]),
                "invalid semantic vote",
            )
            normal.append(base)
            seen.add(signer)
        return quorum.verify(checkpoint, normal)
    except (TrustError, KeyError, TypeError, RecursionError):
        return False
