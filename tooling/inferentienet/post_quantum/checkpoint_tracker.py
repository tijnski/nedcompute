"""Persistent client-side non-regression for a pinned audit certificate policy.

A live certificate must extend both the configured migration anchor and the
last accepted checkpoint. The local DB is trusted state, not hardware-backed
anti-rollback storage. Historical verification rechecks the retained bundle
at its original acceptance time; it does not prove that time externally.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from . import merkle
from .audit_quorum import AuditRoster, _require
from .semantic_quorum import SemanticPolicy
from .signing import MAX_WIRE, Rejected, _integer, canonical

MAX_STORED = 1024 * 1024
TRACKER_PROFILE = "onegov-checkpoint-tracker-v1"


def _encode_wire(wire):
    _require(type(wire) is bytes and 0 < len(wire) <= MAX_WIRE, "invalid_certificate_wire")
    return base64.b64encode(wire).decode("ascii")


def _decode_wire(value):
    _require(type(value) is str and len(value) <= 4 * ((MAX_WIRE + 2) // 3), "invalid_certificate_wire")
    try:
        wire = base64.b64decode(value, validate=True)
    except ValueError:
        raise Rejected("invalid_certificate_wire") from None
    _require(_encode_wire(wire) == value, "invalid_certificate_wire")
    return wire


class CheckpointTracker:
    """One explicitly provisioned consumer, one roster and required certificate profile."""

    def __init__(self, path, roster: AuditRoster, *, semantic_policy: SemanticPolicy | None = None):
        self.path = Path(path)
        self.roster = roster
        self.semantic_policy = semantic_policy
        if semantic_policy is not None:
            _require(semantic_policy.roster.roster_id == roster.roster_id, "tracker_policy_roster_mismatch")
        self.policy_id = (
            "semantic:" + semantic_policy.policy_id if semantic_policy else "root:" + roster.roster_id
        )
        _require(not self.path.is_symlink(), "invalid_tracker_path")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        _require(
            self.path.is_file() and (os.name != "posix" or not self.path.stat().st_mode & 0o077),
            "tracker_must_be_owner_only",
        )
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute(
                """CREATE TABLE IF NOT EXISTS accepted_checkpoint (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), bundle BLOB NOT NULL)"""
            )
            for name, value in (("tracker_profile", TRACKER_PROFILE), ("certificate_policy", self.policy_id)):
                db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (name, value))
                _require(
                    db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()[0] == value,
                    "tracker_policy_changed",
                )

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _encode_bundle(self, checkpoint, votes, authorization, anchor_proof, now):
        _integer(now)
        self.roster.validate_checkpoint(checkpoint)
        _require(type(votes) is list and 3 <= len(votes) <= 4, "invalid_certificate_votes")
        _require(type(anchor_proof) is list and len(anchor_proof) <= 64, "invalid_anchor_proof")
        if self.semantic_policy is None:
            _require(authorization is None, "unexpected_semantic_authorization")
            encoded_votes = [_encode_wire(wire) for wire in votes]
            auth = None
        else:
            auth = _encode_wire(authorization)
            encoded_votes = []
            for pair in votes:
                _require(type(pair) is dict and set(pair) == {"base", "semantic"}, "invalid_semantic_pair")
                encoded_votes.append({name: _encode_wire(wire) for name, wire in pair.items()})
        # Nested objects are copied into bytes; no mutable caller-owned state retained.
        bundle = {
            "checkpoint": json.loads(canonical(checkpoint)),
            "votes": encoded_votes,
            "authorization": auth,
            "anchor_proof": json.loads(canonical(anchor_proof)),
            "accepted_at": now,
        }
        raw = json.dumps(bundle, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        _require(len(raw) <= MAX_STORED, "certificate_bundle_too_large")
        return raw

    def _validate_bundle(self, raw):
        _require(type(raw) is bytes and len(raw) <= MAX_STORED, "invalid_stored_certificate")
        try:
            bundle = json.loads(raw)
            _require(
                type(bundle) is dict
                and set(bundle) == {"checkpoint", "votes", "authorization", "anchor_proof", "accepted_at"},
                "invalid_stored_certificate",
            )
            cp = bundle["checkpoint"]
            self.roster.validate_checkpoint(cp)
            now = _integer(bundle["accepted_at"])
            proof = bundle["anchor_proof"]
            votes = bundle["votes"]
            _require(type(votes) is list and 3 <= len(votes) <= 4, "invalid_certificate_votes")
            if self.semantic_policy is None:
                _require(bundle["authorization"] is None, "unexpected_semantic_authorization")
                verified = self.roster.verify_certificate(
                    cp, [_decode_wire(v) for v in votes], anchor_proof=proof, now=now
                )
            else:
                decoded = []
                for pair in votes:
                    _require(
                        type(pair) is dict and set(pair) == {"base", "semantic"}, "invalid_semantic_pair"
                    )
                    decoded.append({k: _decode_wire(v) for k, v in pair.items()})
                verified = self.semantic_policy.verify_certificate(
                    cp,
                    decoded,
                    authorization=_decode_wire(bundle["authorization"]),
                    anchor_proof=proof,
                    now=now,
                )
            _require(verified, "certificate_does_not_meet_pinned_policy")
            return cp, now
        except (ValueError, KeyError, TypeError, RecursionError, UnicodeError) as exc:
            if isinstance(exc, Rejected):
                raise
            raise Rejected("invalid_stored_certificate") from None

    def _previous(self, db):
        row = db.execute("SELECT bundle FROM accepted_checkpoint WHERE singleton=1").fetchone()
        if row is None:
            return self.roster.anchor, None
        return self._validate_bundle(row[0])

    def last_checkpoint(self):
        """Return a verified retained checkpoint (or configured initial anchor)."""
        with self._transaction() as db:
            return self._previous(db)[0]

    def accept(self, checkpoint, votes, *, anchor_proof, extension_proof, now, authorization=None):
        """Atomically verify and advance. Reject stale, forked or downgraded certificates."""
        raw = self._encode_bundle(checkpoint, votes, authorization, anchor_proof, now)
        _require(type(extension_proof) is list and len(extension_proof) <= 64, "invalid_extension_proof")
        extension = json.loads(canonical(extension_proof))
        with self._transaction() as db:
            previous, accepted_at = self._previous(db)
            _require(accepted_at is None or now >= accepted_at, "tracker_clock_rollback")
            target, _ = self._validate_bundle(raw)
            _require(target["size"] >= previous["size"], "checkpoint_regression")
            if target["size"] == previous["size"]:
                _require(canonical(target) == canonical(previous), "same_size_checkpoint_conflict")
            _require(
                merkle.verify_consistency(
                    previous["size"],
                    target["size"],
                    previous["root"],
                    target["root"],
                    extension,
                    root_profile=merkle.ROOT_PROFILE,
                ),
                "checkpoint_does_not_extend_retained_history",
            )
            db.execute(
                """INSERT INTO accepted_checkpoint VALUES (1,?)
                ON CONFLICT(singleton) DO UPDATE SET bundle=excluded.bundle""",
                (raw,),
            )
            return target
