"""One local security DB for identity, execution fencing and receipt acceptance."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid

from submissions.fairshare.trust.crypto import canonical as ledger_canonical
from submissions.fairshare.trust.ledger import AuditLedger

from ..post_quantum.signing import HYBRID_V1, HybridRegistry, Rejected, _decode, verify_signature

LEDGER_ID = "secure-runtime-v1"


def require(condition, code):
    if not condition:
        raise Rejected(code)


def nonce():
    return str(uuid.uuid4())


def uuid_id(value):
    try:
        require(type(value) is str and str(uuid.UUID(value)) == value, "invalid_id")
    except (ValueError, AttributeError):
        raise Rejected("invalid_id") from None
    return value


def digest(value, salt=""):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha384(
        b"OneGov/runtime/binding/v1\0" + salt.encode("ascii") + b"\0" + data.encode()
    ).hexdigest()


class OrganizationIdentityRegistry(HybridRegistry):
    # Optional confidential-audit intake (confidential_audit.outbox.AuditSink). When set, every
    # execution intent and terminal state writes an audit-outbox event in the same transaction.
    audit_sink = None

    def __init__(self, path, network, orgs):
        super().__init__(path)
        self.network, self.orgs = network, frozenset(orgs)
        self.ledger = AuditLedger(path, network, LEDGER_ID)
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO meta VALUES ('runtime_profile', ?)", (HYBRID_V1,))
            require(
                db.execute("SELECT value FROM meta WHERE name='runtime_profile'").fetchone()[0] == HYBRID_V1,
                "registry_profile_mismatch",
            )
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_certs (
                fingerprint TEXT PRIMARY KEY, key_id TEXT NOT NULL UNIQUE)""")
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_outgoing (
                origin TEXT, job TEXT NOT NULL, attempt TEXT, state TEXT NOT NULL,
                PRIMARY KEY (origin, attempt))""")
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_workload_authorizations (
                origin TEXT NOT NULL, attempt TEXT NOT NULL, classification TEXT NOT NULL,
                tier TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY (origin, attempt))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS runtime_outgoing_job
                ON runtime_outgoing(origin, job) WHERE state != 'rejected'""")
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_executions (
                origin TEXT, job TEXT NOT NULL, attempt TEXT, executor TEXT NOT NULL,
                binding TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY (origin, attempt))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS runtime_execution_job
                ON runtime_executions(origin, job) WHERE state != 'rejected'""")
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_reconciliations (
                origin TEXT NOT NULL, attempt TEXT NOT NULL, executor TEXT NOT NULL,
                reference TEXT NOT NULL, recorded_at INTEGER NOT NULL, PRIMARY KEY (origin, attempt))""")
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_checkpoints (
                tree_size INTEGER PRIMARY KEY, bundle BLOB NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_receipts (
                origin TEXT, job TEXT NOT NULL, attempt TEXT, leaf INTEGER NOT NULL UNIQUE,
                PRIMARY KEY (origin, attempt), UNIQUE (origin, job))""")

    def audience(self, org, exchange):
        require(org in self.orgs, "unknown_organization")
        return f"{self.network}/{org}/{uuid_id(exchange)}"

    def install_identity(self, public, fingerprint, proof, *, previous=None):
        """Operator-only CAS, binding proof of possession to the exact TLS leaf."""
        org = public.organisation
        require(org in self.orgs, "unknown_organization")
        claim = verify_signature(
            proof,
            public,
            expected_kind="organisation_identity",
            expected_issuer=org,
            expected_audience=self.network,
        )
        now = int(time.time())
        require(
            claim["payload"] == {"tls_fingerprint": fingerprint, "previous_key": previous}
            and claim["issued_at"] <= now < claim["expires_at"],
            "invalid_identity_proof",
        )
        with self._transaction() as db:
            current = db.execute(
                "SELECT key_id, status, active_from FROM key_records WHERE org=? ORDER BY rowid DESC LIMIT 1",
                (org,),
            ).fetchone()
            if current is None:
                require(previous is None, "rotation_requires_current_key")
            else:
                require(previous == current[0] and now >= current[2], "rotation_requires_current_key")
                if current[1] == "active":
                    db.execute(
                        "UPDATE key_records SET status='retired', retired_at=? WHERE key_id=?",
                        (now, previous),
                    )
            self._insert(db, public, now)
            db.execute("INSERT INTO runtime_certs VALUES (?,?)", (fingerprint, public.key_id))

    @staticmethod
    def _active(db, org, fingerprint=None, key_id=None):
        row = db.execute(
            """SELECT k.key_id, c.fingerprint FROM key_records k JOIN runtime_certs c USING(key_id)
            WHERE k.org=? AND k.status='active' AND k.active_from<=?""",
            (org, int(time.time())),
        ).fetchone()
        require(row is not None, "inactive_organization")
        require(fingerprint is None or row[1] == fingerprint, "transport_identity_mismatch")
        require(key_id is None or row[0] == key_id, "stale_gateway_identity")
        return row[0]

    def current(self, org, fingerprint=None, key_id=None):
        with self._transaction() as db:
            return self._active(db, org, fingerprint, key_id)

    def identity_status(self):
        with self._transaction() as db:
            return [
                {"organization": org, "key_id": key, "status": status}
                for org, key, status in db.execute(
                    "SELECT org, key_id, status FROM key_records JOIN runtime_certs USING(key_id) "
                    "ORDER BY org, key_records.rowid"
                )
            ]

    def organization(self, fingerprint):
        with self._transaction() as db:
            row = db.execute(
                "SELECT org FROM key_records JOIN runtime_certs USING(key_id) WHERE fingerprint=?",
                (fingerprint,),
            ).fetchone()
            require(row is not None, "unregistered_certificate")
            self._active(db, row[0], fingerprint)
            return row[0]

    def accept_message(self, db, wire, kind, issuer, recipient, exchange, fingerprint, payload, *, now=None):
        """Every exchange has an independent nonce scope, allowing parallel arrivals."""
        key_id = self._active(db, issuer, fingerprint)
        self._active(db, recipient)

        def validate(header):
            require(
                header["key_id"] == key_id
                and header["message_id"] == exchange
                and header["sequence"] == 0
                and header["payload"] == payload,
                "message_binding_mismatch",
            )

        self._accept_in_transaction(
            db,
            wire,
            expected_kind=kind,
            expected_issuer=issuer,
            expected_audience=self.audience(recipient, exchange),
            now=now,
            validate_payload=validate,
        )

    def start_outgoing(self, org, job, attempt, key_id, *, workload=None, audit=None):
        with self._transaction() as db:
            self._active(db, org, key_id=key_id)
            try:
                db.execute("INSERT INTO runtime_outgoing VALUES (?,?,?,'unknown')", (org, job, attempt))
                if workload is not None:
                    db.execute("INSERT INTO runtime_workload_authorizations VALUES (?,?,?,?,?)",
                               (org, attempt, *workload))
            except sqlite3.IntegrityError:
                raise Rejected("duplicate_job_or_attempt") from None
            if self.audit_sink is not None:
                # Intent is durable before dispatch, or the work is refused.
                self.audit_sink.intent(db, org, job, attempt, workload, audit)

    def reject_outgoing(self, org, attempt):
        with self._transaction() as db:
            changed = db.execute(
                "UPDATE runtime_outgoing SET state='rejected' "
                "WHERE origin=? AND attempt=? AND state='unknown'",
                (org, attempt),
            ).rowcount
            if changed and self.audit_sink is not None:
                self.audit_sink.outcome(db, org, attempt, "rejected")

    def note_outcome(self, org, attempt, state, routing=None):
        """Record an observed non-completed outcome for the audit intake. No effect without a sink."""
        if self.audit_sink is not None:
            with self._transaction() as db:
                self.audit_sink.outcome(db, org, attempt, state, routing)

    @staticmethod
    def require_workload_authorization(db, binding):
        workload = binding["workload"]
        row = db.execute(
            "SELECT classification, tier, task FROM runtime_workload_authorizations "
            "WHERE origin=? AND attempt=?",
            (binding["origin"], binding["attempt"]),
        ).fetchone()
        require(row == (workload["classification"], workload["tier"], workload["task"]),
                "workload_authorization_mismatch")

    def reserve_execution(self, db, binding):
        origin, executor = binding["origin"], binding["executor"]
        self._active(db, origin)
        self._active(db, executor)
        if "workload" in binding:
            self.require_workload_authorization(db, binding)
        try:
            db.execute(
                "INSERT INTO runtime_executions VALUES (?,?,?,?,?,'unknown')",
                (origin, binding["job"], binding["attempt"], executor, digest(binding)),
            )
        except sqlite3.IntegrityError:
            raise Rejected("duplicate_job_or_attempt") from None

    def finish_execution(self, binding, state):
        require(state in ("rejected", "completed", "failed", "cancelled"), "invalid_execution_transition")
        with self._transaction() as db:
            changed = db.execute(
                """UPDATE runtime_executions SET state=? WHERE origin=? AND attempt=? AND binding=?
                AND state='unknown'""",
                (state, binding["origin"], binding["attempt"], digest(binding)),
            ).rowcount
            require(changed == 1, "execution_transition_conflict")

    def unresolved_executions(self, executor):
        with self._transaction() as db:
            return [
                {"origin": origin, "job": job, "attempt": attempt}
                for origin, job, attempt in db.execute(
                    "SELECT origin, job, attempt FROM runtime_executions "
                    "WHERE executor=? AND state='unknown'",
                    (executor,),
                )
            ]

    def reconcile_execution(self, executor, origin, attempt, reference):
        """Close a checked execution hold, retaining the non-replayable job and attempt."""
        with self._transaction() as db:
            changed = db.execute(
                """UPDATE runtime_executions SET state='reconciled'
                WHERE executor=? AND origin=? AND attempt=? AND state='unknown'""",
                (executor, origin, attempt),
            ).rowcount
            require(changed == 1, "execution_transition_conflict")
            db.execute("INSERT INTO runtime_reconciliations VALUES (?,?,?,?,?)",
                       (origin, attempt, executor, reference, int(time.time())))

    def accept_receipt(self, wire, payload, fingerprint, recipient_key, *, audit=None):
        origin, executor = payload["origin"], payload["executor"]
        job, attempt = payload["job"], payload["attempt"]
        with self._transaction() as db:
            self._active(db, origin, key_id=recipient_key)
            accepted_at = int(time.time())
            self.accept_message(
                db,
                wire,
                "inference_receipt",
                executor,
                origin,
                attempt,
                fingerprint,
                payload,
                now=accepted_at,
            )
            execution = db.execute(
                "SELECT job, executor, binding, state FROM runtime_executions WHERE origin=? AND attempt=?",
                (origin, attempt),
            ).fetchone()
            binding = {key: value for key, value in payload.items() if key != "result_digest"}
            require(execution == (job, executor, digest(binding), "completed"), "receipt_execution_mismatch")
            updated = db.execute(
                """UPDATE runtime_outgoing SET state='completed'
                WHERE origin=? AND job=? AND attempt=? AND state='unknown'""",
                (origin, job, attempt),
            ).rowcount
            require(updated == 1, "receipt_requires_pending_job")
            leaf = db.execute("SELECT COALESCE(MAX(idx), -1) + 1 FROM events").fetchone()[0]
            event = {
                "kind": "runtime_receipt",
                "accepted_at": accepted_at,
                "envelope": _decode(wire),
            }
            # The leaf, replay marker, outgoing state and receipt uniqueness share one COMMIT.
            db.execute("INSERT INTO events VALUES (?,?)", (leaf, ledger_canonical(event)))
            db.execute("INSERT INTO runtime_receipts VALUES (?,?,?,?)", (origin, job, attempt, leaf))
            if self.audit_sink is not None:
                self.audit_sink.receipt(db, payload, leaf, accepted_at, audit)
            return leaf
