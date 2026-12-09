"""Fixed-roster 3-of-4 hybrid checkpoint attestations, not consensus.

The trusted migration anchor and roster are configured out of band. Each
independent node votes only for a locally held prefix extending its durable
last vote. Live certificate verification also checks freshness and an anchor
consistency proof. This does not establish inference correctness.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from . import merkle
from .agent5_adapter import Agent5Context
from .signing import (
    HYBRID_V1,
    MAX_TTL,
    HybridPublicKey,
    HybridSigner,
    Rejected,
    _decode,
    _integer,
    _token,
    canonical,
    verify_signature,
)

VOTE_PROFILE = "onegov-hybrid-checkpoint-v1"
ROSTER_DOMAIN = b"OneGov/audit/roster/v1\x00"
VOTE_DOMAIN = b"OneGov/audit/vote-id/v1\x00"


def _require(condition, code):
    if not condition:
        raise Rejected(code)


@dataclass(frozen=True)
class AuditRoster:
    """Immutable out-of-band public roster and migration anchor."""

    network_id: str
    ledger_id: str
    epoch: str
    keys: Mapping[str, HybridPublicKey]
    anchor_wire: bytes = field(repr=False)

    def __post_init__(self):
        for value in (self.network_id, self.ledger_id, self.epoch):
            _token(value)
        _require(isinstance(self.keys, Mapping) and len(self.keys) == 4, "require_four_audit_nodes")
        keys = dict(self.keys)
        for node, key in keys.items():
            _token(node)
            _require(
                isinstance(key, HybridPublicKey) and key.organisation == node, "audit_key_identity_mismatch"
            )
        _require(
            len({key.ed25519 for key in keys.values()}) == 4
            and len({key.mldsa65 for key in keys.values()}) == 4,
            "audit_component_keys_must_be_distinct",
        )
        object.__setattr__(self, "keys", MappingProxyType(keys))
        _require(
            type(self.anchor_wire) is bytes and len(self.anchor_wire) <= 65536, "invalid_anchor_encoding"
        )
        try:
            anchor = json.loads(self.anchor_wire)
            _require(canonical(anchor) == self.anchor_wire, "invalid_anchor_encoding")
        except (ValueError, RecursionError, UnicodeError):
            raise Rejected("invalid_anchor_encoding") from None
        self.validate_checkpoint(anchor)

    @classmethod
    def configure(cls, network_id, ledger_id, epoch, keys, trusted_anchor):
        """Operator authorization of the anchor is mandatory; not self-enrollment."""
        return cls(network_id, ledger_id, epoch, keys, canonical(trusted_anchor))

    @property
    def anchor(self):
        return json.loads(self.anchor_wire)

    @property
    def roster_id(self):
        return hashlib.sha384(
            ROSTER_DOMAIN
            + canonical(
                {
                    "profile": VOTE_PROFILE,
                    "signature_profile": HYBRID_V1,
                    "network_id": self.network_id,
                    "ledger_id": self.ledger_id,
                    "epoch": self.epoch,
                    "anchor": self.anchor,
                    "keys": {node: key.key_id for node, key in self.keys.items()},
                }
            )
        ).hexdigest()

    @property
    def audience(self):
        return "audit:" + self.roster_id

    @property
    def context(self):
        return Agent5Context(self.network_id, self.ledger_id, self.audience)

    def validate_checkpoint(self, checkpoint):
        _require(type(checkpoint) is dict, "invalid_checkpoint")
        self.context_for_validation.validate(
            {"kind": "checkpoint", "payload": checkpoint, "audience": "audit", "issuer": "audit"}
        )
        if checkpoint["size"] == 0:
            _require(
                checkpoint["root"] == merkle.EMPTY.hex()
                and checkpoint["legacy"]["root"] == hashlib.sha256(b"").hexdigest(),
                "invalid_empty_checkpoint",
            )

    @property
    def context_for_validation(self):
        # Does not depend on roster_id, so anchor validation is not recursive.
        return Agent5Context(self.network_id, self.ledger_id, "audit")

    def payload(self, checkpoint):
        self.validate_checkpoint(checkpoint)
        return {"vote_profile": VOTE_PROFILE, "roster_id": self.roster_id, "checkpoint": checkpoint}

    def message_id(self, checkpoint):
        return "vote:" + hashlib.sha384(VOTE_DOMAIN + canonical(self.payload(checkpoint))).hexdigest()

    def verify_vote(self, wire, checkpoint, *, node, now):
        """Validate one live vote. Passing now=None is historical crypto verification only."""
        self.validate_checkpoint(checkpoint)
        _require(type(node) is str and node in self.keys, "unknown_audit_node")
        body = verify_signature(
            wire,
            self.keys[node],
            expected_kind="checkpoint",
            expected_issuer=node,
            expected_audience=self.audience,
        )
        _require(
            canonical(body["payload"]) == canonical(self.payload(checkpoint))
            and body["sequence"] == checkpoint["size"]
            and body["message_id"] == self.message_id(checkpoint),
            "audit_vote_context_mismatch",
        )
        if now is not None:
            _integer(now)
            _require(body["issued_at"] <= now < body["expires_at"], "audit_vote_not_current")
        return body

    def verify_certificate(self, checkpoint, votes, *, anchor_proof, now):
        """Verify a live 3-of-4 certificate plus v2 extension from pinned anchor.

        Does not prove truth of log events, and is not a consensus protocol.
        Legacy prefix consistency is checked independently by voting replicas.
        """
        try:
            _integer(now)
            self.validate_checkpoint(checkpoint)
            anchor = self.anchor
            if checkpoint["size"] == anchor["size"] and checkpoint != anchor:
                return False
            if not merkle.verify_consistency(
                anchor["size"],
                checkpoint["size"],
                anchor["root"],
                checkpoint["root"],
                anchor_proof,
                root_profile=merkle.ROOT_PROFILE,
            ):
                return False
            if type(votes) is not list or not 3 <= len(votes) <= 4:
                return False
            seen = set()
            for wire in votes:
                node = _decode(wire)["issuer"]
                _require(type(node) is str and node not in seen, "duplicate_audit_node")
                self.verify_vote(wire, checkpoint, node=node, now=now)
                seen.add(node)
            return True
        except (Rejected, KeyError, TypeError, RecursionError):
            return False


class AuditNode:
    """Separate durable vote state for a fixed roster and independent replica."""

    def __init__(self, path: str | Path, signer: HybridSigner, roster: AuditRoster, ledger):
        _require(
            signer.organisation in roster.keys and signer.public_key == roster.keys[signer.organisation],
            "audit_signer_not_in_roster",
        )
        _require(
            getattr(ledger, "role", None) == "replica"
            and (ledger.network_id, ledger.ledger_id) == (roster.network_id, roster.ledger_id),
            "audit_requires_matching_replica",
        )
        self.path = Path(path)
        self.signer = signer
        self.roster = roster
        self.ledger = ledger
        _require(
            not self.path.is_symlink() and self.path.resolve() != Path(ledger.path).resolve(),
            "invalid_vote_state_path",
        )
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        _require(
            self.path.is_file() and (os.name != "posix" or not self.path.stat().st_mode & 0o077),
            "vote_state_must_be_owner_only",
        )
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute(
                """CREATE TABLE IF NOT EXISTS last_vote (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), wire BLOB NOT NULL)"""
            )
            for name, value in (
                ("profile", VOTE_PROFILE),
                ("roster", roster.roster_id),
                ("node", signer.organisation),
                ("key", signer.public_key.key_id),
                ("replica", str(Path(ledger.path).resolve())),
            ):
                db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (name, value))
                _require(
                    db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()[0] == value,
                    "vote_state_configuration_mismatch",
                )

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _checkpoint(self, entries):
        return self.roster.context.bridge_from_entries(self.ledger, entries)

    def attest(self, *, now: int, ttl: int = 120, expected_checkpoint: dict | None = None) -> bytes:
        """Vote for a local immutable snapshot, after checking anchor and last vote.

        Repeated current votes return the original wire; an expired vote may
        be refreshed only for the identical or a strictly extending prefix.
        """
        _integer(now)
        _require(1 <= _integer(ttl) <= MAX_TTL, "invalid_vote_ttl")
        with self._transaction() as db:
            entries = tuple(self.ledger.entries())
            target = self._checkpoint(entries)
            if expected_checkpoint is not None:
                _require(canonical(target) == canonical(expected_checkpoint), "replica_changed_before_vote")
            anchor = self.roster.anchor
            _require(
                anchor["size"] <= len(entries) and self._checkpoint(entries[: anchor["size"]]) == anchor,
                "replica_does_not_extend_migration_anchor",
            )
            row = db.execute("SELECT wire FROM last_vote WHERE singleton=1").fetchone()
            if row is not None:
                stored = _decode(row[0])["payload"]
                _require(type(stored) is dict, "invalid_persisted_vote")
                previous = stored.get("checkpoint")
                body = self.roster.verify_vote(row[0], previous, node=self.signer.organisation, now=None)
                _require(now >= body["issued_at"], "audit_clock_rollback")
                _require(
                    previous["size"] <= len(entries)
                    and self._checkpoint(entries[: previous["size"]]) == previous,
                    "replica_conflicts_with_durable_vote",
                )
                _require(
                    merkle.verify_consistency(
                        previous["size"],
                        target["size"],
                        previous["root"],
                        target["root"],
                        merkle.consistency(entries, previous["size"]),
                        root_profile=merkle.ROOT_PROFILE,
                    ),
                    "invalid_v2_prefix_extension",
                )
                if previous == target and now < body["expires_at"]:
                    return row[0]
            wire = self.signer.sign(
                kind="checkpoint",
                audience=self.roster.audience,
                message_id=self.roster.message_id(target),
                sequence=target["size"],
                payload=self.roster.payload(target),
                issued_at=now,
                expires_at=now + ttl,
            )
            db.execute(
                """INSERT INTO last_vote VALUES (1,?)
                ON CONFLICT(singleton) DO UPDATE SET wire=excluded.wire""",
                (wire,),
            )
            return wire
