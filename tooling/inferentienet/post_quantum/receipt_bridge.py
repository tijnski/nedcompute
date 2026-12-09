"""Experimental atomic compatibility bridge for Agent 5's exact receipt API.

Both the independently signed legacy envelope and the full hybrid envelope
are mandatory. They cover identical receipt payloads. The original TrustStore
business validators, event and replay/sidecar insert share one local SQLite
transaction. No legacy signature is manufactured or extracted from the hybrid
envelope. A legacy-only entry cannot retrospectively become hybrid evidence.

The legacy Merkle root still covers the original legacy events only, not the
hybrid sidecar. Production deployment must enforce the bridge as the sole
authorized receipt write path for upgraded peers and commit hybrid evidence
into an explicitly versioned ledger format. No source changes to Agent 5.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager

from .agent5_adapter import Agent5Context
from .audit_quorum import _require
from .signing import (
    HybridPublicKey,
    HybridRegistry,
    Rejected,
    _decode,
    _integer,
    _token,
    _validate_header,
    canonical,
    verify_signature,
)

PROFILE = "onegov-hybrid-receipt-bridge-v1"


class _TransactionLedger:
    """Narrow compatibility seam over an already-open Agent 5 primary DB.

    It deliberately does not implement any independent transaction/commit.
    """

    role = "primary"

    def __init__(self, ledger, db):
        self._ledger = ledger
        self._db = db
        self.network_id = ledger.network_id
        self.ledger_id = ledger.ledger_id

    @contextmanager
    def transaction(self):
        if not self._db.in_transaction:
            raise RuntimeError("outer receipt transaction not active")
        yield self._db

    def _entries(self, db):
        if db is not self._db:
            raise RuntimeError("unexpected ledger transaction")
        return self._ledger._entries(db)

    def _append(self, db, entries, event):
        if db is not self._db:
            raise RuntimeError("unexpected ledger transaction")
        return self._ledger._append(db, entries, event)

    def entries(self):
        return self._entries(self._db)


def _legacy_decode(wire):
    from submissions.fairshare.trust.crypto import TrustError
    from submissions.fairshare.trust.crypto import canonical as legacy_canonical

    _require(type(wire) is bytes and 0 < len(wire) <= 65536, "invalid_legacy_receipt_wire")
    try:
        envelope = json.loads(wire)
        _require(
            type(envelope) is dict
            and set(envelope) == {"signer", "payload", "signature"}
            and type(envelope["payload"]) is dict
            and legacy_canonical(envelope) == wire,
            "invalid_legacy_receipt_wire",
        )
        return envelope
    except (ValueError, KeyError, TypeError, RecursionError, UnicodeError, TrustError):
        raise Rejected("invalid_legacy_receipt_wire") from None


class HybridReceiptBridge:
    """Explicit opt-in on a synthetic Agent 5 primary ledger, never a gateway hook."""

    def __init__(self, ledger, context: Agent5Context):
        _require(
            ledger.role == "primary"
            and (ledger.network_id, ledger.ledger_id) == (context.network_id, context.ledger_id),
            "receipt_bridge_requires_matching_primary",
        )
        self.ledger = ledger
        self.context = context
        self.registry = HybridRegistry(ledger.path)
        with self.registry._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS pq_receipt_bridge_meta "
                "(name TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.execute("""CREATE TABLE IF NOT EXISTS pq_receipt_evidence (
                attempt_id TEXT PRIMARY KEY,
                issuer TEXT NOT NULL,
                hybrid_wire BLOB NOT NULL,
                legacy_wire BLOB NOT NULL,
                legacy_receipt_hash TEXT NOT NULL,
                accepted_at INTEGER NOT NULL
            )""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS pq_receipt_evidence_no_update
                BEFORE UPDATE ON pq_receipt_evidence
                BEGIN SELECT RAISE(ABORT, 'immutable hybrid receipt'); END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS pq_receipt_evidence_no_delete
                BEFORE DELETE ON pq_receipt_evidence
                BEGIN SELECT RAISE(ABORT, 'immutable hybrid receipt'); END""")
            for name, value in (
                ("profile", PROFILE),
                ("network", context.network_id),
                ("ledger", context.ledger_id),
                ("audience", context.audience),
            ):
                db.execute("INSERT OR IGNORE INTO pq_receipt_bridge_meta VALUES (?,?)", (name, value))
                _require(
                    db.execute("SELECT value FROM pq_receipt_bridge_meta WHERE name=?", (name,)).fetchone()[0]
                    == value,
                    "receipt_bridge_policy_changed",
                )

    def _match(self, body, legacy, issuer):
        self.context.validate(body)
        _require(
            legacy["signer"] == issuer and canonical(legacy["payload"]) == canonical(body["payload"]),
            "hybrid_and_legacy_receipts_differ",
        )

    def submit(self, hybrid_wire, legacy_wire, *, expected_issuer, now):
        """One atomic commit; exact retry returns the prior receipt state, not a new acceptance."""
        from submissions.fairshare.trust.crypto import TrustError
        from submissions.fairshare.trust.store import TrustStore, envelope_hash

        _integer(now)
        _token(expected_issuer)
        header = _decode(hybrid_wire)
        _validate_header(header)
        _require(
            header["kind"] == "inference_receipt"
            and header["issuer"] == expected_issuer
            and header["audience"] == self.context.audience,
            "wrong_receipt_context",
        )
        attempt_id = _token(header["message_id"])
        legacy = _legacy_decode(legacy_wire)
        try:
            with self.registry._transaction() as db:
                store = TrustStore(_TransactionLedger(self.ledger, db))
                existing = db.execute(
                    "SELECT issuer,hybrid_wire,legacy_wire,legacy_receipt_hash,accepted_at "
                    "FROM pq_receipt_evidence WHERE attempt_id=?",
                    (attempt_id,),
                ).fetchone()
                if existing is not None:
                    issuer, old_hybrid, old_legacy, digest, accepted_at = existing
                    _require(
                        issuer == expected_issuer and old_hybrid == hybrid_wire and old_legacy == legacy_wire,
                        "conflicting_hybrid_attempt",
                    )
                    _require(now >= accepted_at, "receipt_bridge_clock_rollback")
                    # Historical signature check only. No new authorization after
                    # expiry or revocation; no mutation or repeat billing.
                    key = db.execute(
                        "SELECT ed,pq FROM key_records WHERE key_id=? AND org=?", (header["key_id"], issuer)
                    ).fetchone()
                    _require(key is not None, "missing_historical_hybrid_key")
                    body = verify_signature(
                        hybrid_wire,
                        HybridPublicKey(issuer, key[0], key[1]),
                        expected_kind="inference_receipt",
                        expected_issuer=issuer,
                        expected_audience=self.context.audience,
                    )
                    self._match(body, legacy, issuer)
                    status = store.receipt_status(attempt_id)
                    _require(
                        status is not None and status["receipt_hash"] == digest == envelope_hash(legacy),
                        "hybrid_receipt_evidence_mismatch",
                    )
                    return {
                        "receipt_hash": digest,
                        "state": status["state"],
                        "duplicate": True,
                        "hybrid_evidence_retained": True,
                        "new_live_acceptance": False,
                    }

                self.registry._accept_in_transaction(
                    db,
                    hybrid_wire,
                    expected_kind="inference_receipt",
                    expected_issuer=expected_issuer,
                    expected_audience=self.context.audience,
                    now=now,
                    validate_payload=lambda body: self._match(body, legacy, expected_issuer),
                )
                result = store.submit_receipt(legacy, now=now)
                _require(not result["duplicate"], "existing_legacy_receipt_has_no_hybrid_evidence")
                db.execute(
                    "INSERT INTO pq_receipt_evidence VALUES (?,?,?,?,?,?)",
                    (attempt_id, expected_issuer, hybrid_wire, legacy_wire, result["receipt_hash"], now),
                )
                return {**result, "hybrid_evidence_retained": True, "new_live_acceptance": True}
        except TrustError:
            raise Rejected("agent5_receipt_business_validation_failed") from None
        except sqlite3.IntegrityError:
            raise Rejected("hybrid_receipt_transaction_failed") from None
