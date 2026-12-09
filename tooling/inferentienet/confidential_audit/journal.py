"""Receipt-registration bridge: the registrar's durable, ordered source journal.

The registrar is the trusted bridge between hidden native evidence and the
public proof statement. For every audit-outbox event it:

1. verifies the native receipt with the existing hybrid verifier and the
   issuer key that was authorized *when the receipt was accepted* (Ed25519 and
   ML-DSA-65 are both required), and checks domain, audience, policy version,
   key epoch, job/attempt linkage, workload authorization and freshness against
   the recorded acceptance context, never against a later clock;
2. normalizes the accepted fields into the versioned private record;
3. registers it idempotently under the next sequence number, with a fresh
   blinding, and stores the opening encrypted in the expiring vault.

Who sees what: this registrar (the gateway owner) sees full receipts and private
records. Validators see only the attested interval commitment and trust this
receipt validation and normalization. Running the registrar on the same host as
the gateway separates roles, not institutional custody.

Completeness is relative to this journal: the proof covers every registered
event in a closed interval exactly once and in order. It cannot discover compute
that never reached the journal. To narrow that gap, execution intents are
reconciled against terminal outcomes, and an intent without a terminal state is
registered as an attempt with unknown outcome and unknown usage.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

from ..post_quantum.signing import HybridPublicKey, canonical, verify_signature
from . import fieldhash as fh
from . import records
from .outbox import compact, content_manifest
from .profile import (
    MAX_RETENTION_S,
    PROFILE,
    RECORD_SCHEMA,
    TARIFF_VERSION,
    circuit_policy,
    codes,
    stream_domain,
)
from .vault import Unavailable

OUTCOME = {name: index for index, name in enumerate(fh.OUTCOMES)}
SOURCE = {name: index for index, name in enumerate(fh.SOURCES)}
FINAL = "finalized"
INTERVAL_FIELDS = frozenset(
    "state attestation proof new_opening batch_item error tries revision finalized_at".split()
)


class AuditError(ValueError):
    """Stable rejection code. Never contains record content."""


class WitnessUnavailable(AuditError):
    """A private opening needed for a proof is gone. The interval must be re-closed with a gap."""


def require(condition, code):
    if not condition:
        raise AuditError(code)


def idempotency(*parts):
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:32]


class Registrar:
    def __init__(
        self,
        directory,
        *,
        org,
        registry,
        world,
        vault,
        chain,
        curve,
        rows,
        policy,
        clock=None,
        retention_s=MAX_RETENTION_S,
        abandon_after_s=600,
        max_batch_delay_s=30,
        proof_margin_s=60,
        authorize_adjustment=None,
    ):
        self.org, self.registry, self.world, self.vault = org, registry, world, vault
        self.replica_lock = threading.RLock()
        self.revoke_replica = None
        self.chain, self.curve, self.rows = chain, curve, rows
        self.field = fh.field(curve)
        self.domain = stream_domain(chain, org, curve)
        self.document, self.policy = policy, circuit_policy(policy)
        self.codes = codes(world)
        self.tariff = {(row["site"], row["model"], row["tier"]): row for row in self.policy["rows"]}
        self.clock = clock or (lambda: int(time.time()))
        require(0 < retention_s <= MAX_RETENTION_S, "invalid_retention")
        self.retention_s, self.abandon_after_s = retention_s, abandon_after_s
        self.max_batch_delay_s, self.proof_margin_s = max_batch_delay_s, proof_margin_s
        # No adjustment path is available unless an authorization verifier is configured.
        self.authorize_adjustment = authorize_adjustment
        # Set by a pipeline whose chain has the blob ledger: intervals then wait for their replica.
        self.replicating = False
        directory = Path(directory)
        directory.mkdir(mode=0o700, exist_ok=True)
        self.path = directory / "audit.db"
        try:
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
        require(
            not self.path.is_symlink() and not self.path.stat().st_mode & 0o077, "owner_only_journal_required"
        )
        with self.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                attempt TEXT PRIMARY KEY, job TEXT NOT NULL, grp TEXT NOT NULL, workload TEXT NOT NULL,
                content TEXT, intent_at INTEGER NOT NULL, deadline INTEGER NOT NULL, state TEXT NOT NULL,
                seq INTEGER)""")
            db.execute("CREATE TABLE IF NOT EXISTS jobs (job TEXT PRIMARY KEY, deadline INTEGER NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS journal (
                seq INTEGER PRIMARY KEY, attempt TEXT NOT NULL, leaf TEXT, item TEXT, grp TEXT NOT NULL,
                deadline INTEGER NOT NULL, registered_at INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS intervals (
                epoch INTEGER PRIMARY KEY, revision INTEGER NOT NULL, first_seq INTEGER NOT NULL,
                gap INTEGER NOT NULL, count INTEGER NOT NULL, root TEXT NOT NULL, blinding_item TEXT,
                state TEXT NOT NULL, closed_at INTEGER NOT NULL, deadline INTEGER, verification TEXT NOT NULL,
                attestation TEXT, proof TEXT, new_opening TEXT, batch_item TEXT, error TEXT,
                tries INTEGER NOT NULL DEFAULT 0, finalized_at INTEGER)""")
            db.execute(
                "CREATE TABLE IF NOT EXISTS opening (id INTEGER PRIMARY KEY CHECK (id = 1), value TEXT)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL)")
            # Encrypted replicas held by the validators: which interval, which blob, which key item.
            db.execute("""CREATE TABLE IF NOT EXISTS replicas (
                epoch INTEGER PRIMARY KEY, first_seq INTEGER NOT NULL, last_seq INTEGER NOT NULL,
                digest TEXT, key_item TEXT, expires_ms INTEGER NOT NULL, state TEXT NOT NULL,
                blob_item TEXT)""")
            # Sequence positions whose replicas must lose their key. Written in the transaction
            # that erases the attempt, so a revocation that fails is found again and finished.
            db.execute("CREATE TABLE IF NOT EXISTS replica_revocations (seq INTEGER PRIMARY KEY)")
            db.execute("INSERT OR IGNORE INTO meta VALUES ('replica_cursor', '-1')")
            db.execute("""CREATE TABLE IF NOT EXISTS access_log (
                at INTEGER NOT NULL, role TEXT NOT NULL, action TEXT NOT NULL, status INTEGER NOT NULL)""")
            identity = compact({"org": org, "chain": chain, "curve": curve, "schema": RECORD_SCHEMA})
            db.execute("INSERT OR IGNORE INTO meta VALUES ('identity', ?)", (identity,))
            db.execute("INSERT OR IGNORE INTO meta VALUES ('next_seq', '0')")
            # Job linkage is kept as a keyed tag, never as the job identifier itself.
            db.execute("INSERT OR IGNORE INTO meta VALUES ('job_key', ?)", (secrets.token_hex(32),))
            key = db.execute("SELECT value FROM meta WHERE name='job_key'").fetchone()[0]
            self.job_key = bytes.fromhex(key)
            db.execute("INSERT OR IGNORE INTO opening VALUES (1, ?)", (compact(fh.zero_opening()),))
            require(
                db.execute("SELECT value FROM meta WHERE name='identity'").fetchone()[0] == identity,
                "journal_identity_mismatch",
            )

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            # Deleted rows are overwritten in the file, not only unlinked from the index.
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def job_tag(self, job):
        return hmac.new(self.job_key, job.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def count(db, name, by=1):
        db.execute(
            "INSERT INTO counters VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value=value+excluded.value",
            (name, by),
        )

    # --- native evidence ---------------------------------------------------------
    def verify_receipt(self, attempt, body):
        """Check a committed native receipt with the key and context of its acceptance."""
        with self.registry._transaction() as db:
            row = db.execute("SELECT body FROM events WHERE idx=?", (body["leaf"],)).fetchone()
            require(row is not None, "unknown_receipt")
            event = json.loads(row[0])
            envelope = event["envelope"]
            claim = envelope["payload"]
            require(
                event["kind"] == "runtime_receipt"
                and event["accepted_at"] == body["accepted_at"]
                and claim["origin"] == self.org
                and claim["attempt"] == attempt,
                "receipt_linkage_mismatch",
            )
            executor = claim["executor"]
            key = db.execute(
                "SELECT ed, pq, active_from, revoked_at, retired_at FROM key_records "
                "WHERE org=? AND key_id=?",
                (executor, envelope["key_id"]),
            ).fetchone()
            require(key is not None, "unknown_receipt_key")
            wire = canonical(envelope)
            try:
                signed = verify_signature(
                    wire,
                    HybridPublicKey(executor, key[0], key[1]),
                    expected_kind="inference_receipt",
                    expected_issuer=executor,
                    expected_audience=self.registry.audience(self.org, attempt),
                )
            except ValueError:
                raise AuditError("invalid_receipt_signature") from None
            accepted = event["accepted_at"]
            # Freshness and key epoch are judged at the authenticated acceptance time.
            require(signed["issued_at"] <= accepted + 5 and accepted < signed["expires_at"], "stale_receipt")
            require(
                key[2] <= accepted
                and (key[3] is None or accepted < key[3])
                and (key[4] is None or accepted <= key[4]),
                "receipt_key_epoch_mismatch",
            )
            require(claim["policy"] == self.world.policy.version, "policy_version_mismatch")
            indexed = db.execute(
                "SELECT leaf FROM runtime_receipts WHERE origin=? AND job=? AND attempt=?",
                (self.org, claim["job"], attempt),
            ).fetchone()
            require(indexed == (body["leaf"],), "receipt_not_indexed")
            try:
                self.registry.require_workload_authorization(db, claim)
            except ValueError:
                raise AuditError("workload_authorization_mismatch") from None
        return wire, envelope["key_id"], claim

    def verification_context(self):
        """Digest of the verification policy this registrar applies when closing an interval."""
        with self.registry._transaction() as db:
            keys = db.execute("SELECT org, key_id, active_from FROM key_records ORDER BY key_id").fetchall()
        context = {
            "profile": PROFILE,
            "schema": RECORD_SCHEMA,
            "network": self.registry.network,
            "policy_version": self.world.policy.version,
            "tariff_version": TARIFF_VERSION,
            "issuer_keys": [list(row) for row in keys],
            "receipt_profile": "onegov-ed25519-mldsa65-v1",
        }
        return hashlib.sha256(compact(context).encode()).hexdigest()

    # --- normalization -----------------------------------------------------------
    def normalize(self, row, outcome, *, first, receipt=None, metering=None, site=None, model=None):
        attempt, job, _, workload, content, intent_at, deadline = row[:7]
        classification, tier, task = json.loads(workload)
        executor = wire = key_id = accepted = None
        if receipt is not None:
            wire, key_id, claim = receipt["wire"], receipt["key_id"], receipt["claim"]
            require(
                claim["job"] == job
                and claim["workload"] == {"classification": classification, "tier": tier, "task": task},
                "receipt_linkage_mismatch",
            )  # fmt: skip
            executor, site, model, accepted = (
                claim["executor"],
                claim["site"],
                claim["model"],
                receipt["accepted_at"],
            )
        if site not in self.world.network.sites or model not in self.world.network.models:
            site = model = None
        relation = 0
        if site is not None:
            relation = fh.RELATIONS.index(
                self.world.network.relation(self.org, self.world.network.sites[site])
            )
        usage = dict.fromkeys(("in_tokens", "out_tokens", "units", "charge"))
        source = SOURCE.get((metering or {}).get("source", "unknown"), 0) if site is not None else 0
        tokens = (metering or {}).get("in"), (metering or {}).get("out")
        if source and not all(type(v) is int and 0 <= v < 1 << fh.BITS_TOKENS for v in tokens):
            # Counters outside the committed range cannot be accounted. The attempt keeps its
            # outcome and its receipt; its usage is unknown, which is not zero.
            source = 0
        if source:
            entry = self.tariff.get(
                (self.codes["sites"][site], self.codes["models"][model], fh.TIERS.index(tier))
            )
            require(entry is not None, "tariff_entry_missing")
            units = fh.accounting_units(entry, *tokens)
            usage = {"in_tokens": tokens[0], "out_tokens": tokens[1], "units": units, "charge": None}
            if outcome in (OUTCOME["completed"], OUTCOME["partial"]):
                usage["charge"] = fh.charge(entry, units)
        manifest = purpose = None
        content = json.loads(content) if content else None
        if content:
            purpose = content["purpose"]
            manifest = content_manifest(purpose, content["request_sha256"], content.get("result_sha256"))
        return {
            "network": self.registry.network,
            "origin": self.org,
            "requester": None,
            "job": job,
            "attempt": attempt,
            "kind": 0,
            "first_attempt": int(first),
            "executor": executor,
            "site": site,
            "model": model,
            "classification": fh.CLASSES.index(classification),
            "tier": fh.TIERS.index(tier),
            "task": task,
            "relation": relation,
            "policy_version": self.world.policy.version,
            "tariff_version": TARIFF_VERSION,
            "outcome": outcome,
            "source": source,
            **usage,
            "adj_credit": 0,
            "adj_debit": 0,
            "ref_seq": None,
            "evidence_kind": 0 if receipt is not None else 1,
            "receipt": wire,
            "receipt_key": key_id,
            "accepted_at": accepted,
            "first_persisted_at": intent_at,
            "deadline": deadline,
            "content_manifest": manifest,
            "content_purpose": purpose,
            "content_blinding": self.field.random().to_bytes(32, "big") if manifest else None,
        }

    # --- registration ------------------------------------------------------------
    def apply(self, kind, body):
        """Apply one outbox event idempotently. Returns a stable disposition."""
        now = self.clock()
        if kind == "intent":
            deadline = body["at"] + self.retention_s
            if body["content"] and "derived_record_deadline" in body["content"]:
                deadline = min(deadline, body["content"]["derived_record_deadline"])
            with self.tx() as db:
                if deadline <= now:
                    # The retention clock started at intent and has already run out. Nothing is
                    # stored, but the work keeps a sequence position and is later declared as an
                    # unproven event. The short-lived row only absorbs a repeated delivery.
                    # The row is keyed by a tag of the attempt, not by its identifier: nothing
                    # that names the attempt is written once its deadline has passed.
                    fresh = db.execute(
                        "INSERT OR IGNORE INTO attempts VALUES (?,'','','[]',NULL,?,?,'registered',NULL)",
                        ("late:" + self.job_tag(body["attempt"]), body["at"], deadline),
                    ).rowcount
                    if fresh:
                        seq = int(db.execute("SELECT value FROM meta WHERE name='next_seq'").fetchone()[0])
                        db.execute("UPDATE meta SET value=? WHERE name='next_seq'", (str(seq + 1),))
                        self.count(db, "expired_before_registration")
                    return "expired"
                content = compact(body["content"]) if body["content"] else None
                changed = db.execute(
                    "INSERT OR IGNORE INTO attempts VALUES (?,?,?,?,?,?,?,'open',NULL)",
                    (body["attempt"], body["job"], body["group"], compact(body["workload"]), content,
                     body["at"], deadline),
                ).rowcount  # fmt: skip
                self.count(db, "intents" if changed else "duplicate_deliveries")
            return "noted" if changed else "duplicate"
        require(kind in ("receipt", "outcome"), "unsupported_event")
        attempt = body["attempt"]
        with self.tx() as db:
            row = db.execute(
                "SELECT attempt, job, grp, workload, content, intent_at, deadline, state, seq "
                "FROM attempts WHERE attempt=?",
                (attempt,),
            ).fetchone()
            if row is None:
                # No open intent: unknown, erased, or already expired and purged. Stale evidence
                # cannot be registered again once its deduplication mapping is gone.
                self.count(db, "stale_rejected")
            elif row[7] == "registered":
                self.count(db, "duplicate_deliveries")
                return "duplicate"
        if row is None:
            # Content staged for an attempt that no longer exists must not linger.
            staged = [
                value for key, value in (body.get("content") or {}).items() if key in ("request", "result")
            ]
            if staged:
                self.vault.request_erasure(item_ids=staged, reason="stale_attempt")
            return "stale"
        try:
            if kind == "receipt":
                wire, key_id, claim = self.verify_receipt(attempt, body)
                receipt = {"wire": wire, "key_id": key_id, "claim": claim, "accepted_at": body["accepted_at"]}
                outcome, extra = OUTCOME["completed"], {"receipt": receipt, "metering": body["metering"]}
            else:
                require(
                    body["state"] in ("rejected", "failed", "cancelled", "unknown"), "unsupported_outcome"
                )
                outcome, extra = (
                    OUTCOME[body["state"]],
                    {"site": body.get("site"), "model": body.get("model")},
                )
            if body.get("content"):
                merged = compact({**json.loads(row[4] or "{}"), **body["content"]})
                row = (*row[:4], merged, *row[5:])
                with self.tx() as db:
                    db.execute("UPDATE attempts SET content=? WHERE attempt=?", (merged, attempt))
            # Everything that can refuse the event is checked before a sequence number exists,
            # so a refused event never pins the stream.
            records.validate(self.normalize(row, outcome, first=False, **extra))
            return self._register(row, outcome, extra)
        except (AuditError, records.RecordError, fh.FieldError) as error:
            with self.tx() as db:
                self.count(db, "rejected_" + str(error))
            return "rejected:" + str(error)

    def _register(self, row, outcome, extra):
        attempt, job, group, deadline, intent_at = row[0], row[1], row[2], row[6], row[5]
        now = self.clock()
        # Step 1 (write-ahead): fix the sequence number and the logical-job linkage.
        with self.tx() as db:
            current = db.execute("SELECT state, seq FROM attempts WHERE attempt=?", (attempt,)).fetchone()
            if current is None or current[0] == "registered":
                return "duplicate"
            if current[0] == "registering":
                seq = current[1]
                first = bool(db.execute("SELECT 1 FROM meta WHERE name=?", (f"first:{seq}",)).fetchone())
            else:
                seq = int(db.execute("SELECT value FROM meta WHERE name='next_seq'").fetchone()[0])
                tagged = db.execute("INSERT OR IGNORE INTO jobs VALUES (?,?)", (self.job_tag(job), deadline))
                first = tagged.rowcount == 1
                db.execute("UPDATE meta SET value=? WHERE name='next_seq'", (str(seq + 1),))
                db.execute("UPDATE attempts SET state='registering', seq=? WHERE attempt=?", (seq, attempt))
                if first:
                    db.execute("INSERT INTO meta VALUES (?, '1')", (f"first:{seq}",))
        # Step 2: store the private opening. A repeated put returns the original item, so the
        # blinding that is committed is always the one that is stored.
        record = self.normalize(row, outcome, first=first, **extra)
        blinding = self.field.random()
        item = self.vault.put(
            "record",
            records.seal(record, blinding),
            group=group,
            aad={"stream": self.org},
            first_persisted_at=intent_at,
            source_deadline=deadline,
            idempotency_key=idempotency("record", attempt),
        )
        leaf = identifier = None
        if item.state == "retained":
            record, blinding = records.unseal(self.vault.get(item.item_id, purpose="registration"))
            projection = records.circuit_record(record, self.codes, self.curve, self.domain, blinding)
            fh.check_record(self.policy, projection)
            leaf, identifier = str(self.field.leaf(self.domain, projection, seq)), item.item_id
        # Step 3: publish the journal row. Without a retained opening the event stays a
        # registered sequence number that a later interval must declare as a gap.
        with self.tx() as db:
            alive = db.execute("SELECT 1 FROM attempts WHERE attempt=?", (attempt,)).fetchone()
            if alive:
                db.execute(
                    "INSERT OR REPLACE INTO journal VALUES (?,?,?,?,?,?,?)",
                    (seq, attempt, leaf, identifier, group,
                     min(deadline, item.deadline) if leaf else deadline, now),
                )  # fmt: skip
                db.execute("UPDATE attempts SET state='registered' WHERE attempt=?", (attempt,))
                db.execute("DELETE FROM meta WHERE name=?", (f"first:{seq}",))
                self.count(db, "registered" if leaf else "registered_without_opening")
        if not alive:
            # An erasure was acknowledged while this registration was in progress. Erasure wins:
            # the opening that was just stored is revoked and the blanked journal row stays.
            self.vault.request_erasure(group=group)
            return "erased"
        return "registered"

    def sweep_abandoned(self):
        """Reconcile intents with terminal outcomes: an abandoned attempt is unknown, not absent."""
        now = self.clock()
        with self.tx() as db:
            rows = db.execute(
                "SELECT attempt, job, grp, workload, content, intent_at, deadline, state, seq FROM attempts "
                "WHERE state IN ('open','registering') AND intent_at + ? <= ? ORDER BY intent_at, attempt",
                (self.abandon_after_s, now),
            ).fetchall()
        # A row still "registering" here lost its event to a crash after its sequence
        # number was fixed; outbox redelivery runs before this sweep and would have finished it.
        for row in rows:
            self._register(row, OUTCOME["unknown"], {})
        return len(rows)

    def adjust(self, *, ref_seq, credit=0, debit=0, authorization):
        """Append an explicit accounting adjustment. History is never rewritten."""
        require(self.authorize_adjustment is not None, "adjustment_authorization_unavailable")
        require(
            self.authorize_adjustment(ref_seq, credit, debit, authorization) is True,
            "adjustment_not_authorized",
        )
        limit = 1 << fh.BITS_AMOUNT
        require(
            type(credit) is int and type(debit) is int and 0 <= credit < limit and 0 <= debit < limit,
            "invalid_adjustment",
        )
        require((credit == 0) != (debit == 0), "invalid_adjustment")
        now = self.clock()
        with self.tx() as db:
            target = db.execute(
                "SELECT j.attempt, a.job, j.grp, a.workload, a.intent_at, a.deadline "
                "FROM journal j JOIN attempts a USING(attempt) WHERE j.seq=?",
                (ref_seq,),
            ).fetchone()
        require(target is not None and target[5] > now, "adjustment_target_unavailable")
        classification, tier, task = json.loads(target[3])
        # An adjustment copies identifiers of the attempt it corrects, so it inherits that
        # attempt's first persistence and deadline. It never starts a clock of its own.
        first_persisted, deadline = target[4], target[5]
        record = {
            "network": self.registry.network, "origin": self.org, "requester": None, "job": target[1],
            "attempt": target[0], "kind": 1, "first_attempt": 0, "executor": None, "site": None,
            "model": None,
            "classification": fh.CLASSES.index(classification), "tier": fh.TIERS.index(tier), "task": task,
            "relation": 0, "policy_version": self.world.policy.version, "tariff_version": TARIFF_VERSION,
            "outcome": 0, "source": 0, "in_tokens": None, "out_tokens": None, "units": None, "charge": None,
            "adj_credit": credit, "adj_debit": debit, "ref_seq": ref_seq, "evidence_kind": 2, "receipt": None,
            "receipt_key": None, "accepted_at": None, "first_persisted_at": first_persisted,
            "deadline": deadline,
            "content_manifest": None, "content_purpose": None, "content_blinding": None,
        }  # fmt: skip
        blinding = self.field.random()
        projection = records.circuit_record(record, self.codes, self.curve, self.domain, blinding)
        fh.check_record(self.policy, projection)
        # The opening is stored first. The sequence number and the journal row then appear in
        # one transaction, so no interval can ever see the number without its record.
        item = self.vault.put(
            "record", records.seal(record, blinding), group=target[2], aad={"stream": self.org},
            first_persisted_at=first_persisted, source_deadline=deadline,
            idempotency_key=idempotency("adjust", secrets.token_hex(16)),
        )  # fmt: skip
        require(item.state == "retained", "adjustment_target_unavailable")
        try:
            with self.tx() as db:
                still = db.execute("SELECT 1 FROM attempts WHERE attempt=?", (target[0],)).fetchone()
                require(still is not None, "adjustment_target_unavailable")
                seq = int(db.execute("SELECT value FROM meta WHERE name='next_seq'").fetchone()[0])
                db.execute("UPDATE meta SET value=? WHERE name='next_seq'", (str(seq + 1),))
                db.execute(
                    "INSERT INTO journal VALUES (?,?,?,?,?,?,?)",
                    (seq, target[0], str(self.field.leaf(self.domain, projection, seq)), item.item_id,
                     target[2], item.deadline, now),
                )  # fmt: skip
                self.count(db, "adjustments")
        except BaseException:
            self.vault.request_erasure(item_ids=[item.item_id], reason="adjustment_not_recorded")
            raise
        return seq

    # --- intervals ---------------------------------------------------------------
    def usable(self, item, now):
        """True while an opening exists and outlives the proving margin.

        Only a definite "gone" counts as unusable. A storage error is not evidence that a
        record expired, so it stops the step instead of writing the record off as a gap.
        """
        if item is None:
            return False
        try:
            info = self.vault.info(item)
        except Unavailable:
            return False
        except ValueError:
            raise AuditError("evidence_vault_unavailable") from None
        return info.state == "retained" and info.deadline > now + self.proof_margin_s

    def current(self):
        with self.tx() as db:
            row = db.execute("SELECT * FROM intervals ORDER BY epoch DESC LIMIT 1").fetchone()
            names = [column[1] for column in db.execute("PRAGMA table_info(intervals)")]
        return dict(zip(names, row, strict=True)) if row else None

    def cursor(self, db):
        row = db.execute(
            "SELECT first_seq + gap + count, epoch FROM intervals ORDER BY epoch DESC LIMIT 1"
        ).fetchone()
        return (row[0], row[1] + 1) if row else (0, 0)

    def _compose(self, db, first_seq, now):
        """Select the next ordered interval: a declared gap prefix, then usable records.

        The gap covers exactly the leading run of events whose opening is gone. A usable
        record is never written off because a later one became unavailable.
        """
        upper = int(db.execute("SELECT value FROM meta WHERE name='next_seq'").fetchone()[0])
        # A sequence number that is still being registered ends the interval before it.
        pending = db.execute("SELECT MIN(seq) FROM attempts WHERE state='registering'").fetchone()[0]
        if pending is not None:
            upper = min(upper, pending)
        found = {
            row[0]: row
            for row in db.execute(
                "SELECT seq, leaf, item, deadline, registered_at FROM journal "
                "WHERE seq>=? AND seq<? ORDER BY seq",
                (first_seq, upper),
            )
        }

        def usable(seq):
            return seq in found and found[seq][1] is not None and self.usable(found[seq][2], now)

        gap, chosen = 0, []
        for seq in range(first_seq, upper):
            if usable(seq):
                if len(chosen) == self.rows:
                    break
                chosen.append(found[seq])
            elif chosen:
                break
            else:
                gap += 1
        return gap, chosen

    def close(self, *, force=False, auto=True):
        """Close the next source interval when it is full, old enough, or forced.

        With ``auto`` off, only ``force`` closes an interval. A fixed cadence uses that, so
        the time of a source attestation says nothing about when, or whether, work arrived.
        """
        now = self.clock()
        last = self.current()
        if last is not None and last["state"] != FINAL:
            return None
        with self.tx() as db:
            first_seq, epoch = self.cursor(db)
            gap, chosen = self._compose(db, first_seq, now)
        oldest = min((row[4] for row in chosen), default=None)
        due = oldest is not None and now - oldest >= self.max_batch_delay_s
        if not (force or (auto and (gap or len(chosen) == self.rows or due))):
            return None
        return self._write_interval(epoch, 0, first_seq, gap, chosen, now)

    def reclose(self, epoch):
        """Re-attest a pending interval after a witness became unavailable. The gap is declared."""
        interval = self.current()
        require(
            interval is not None and interval["epoch"] == epoch and interval["state"] != FINAL, "wrong_epoch"
        )
        now = self.clock()
        with self.tx() as db:
            gap, chosen = self._compose(db, interval["first_seq"], now)
            self.count(db, "intervals_reclosed")
        # Openings of the superseded interval are revoked: its blinding and any batch totals.
        superseded = [item for item in (interval["blinding_item"], interval["batch_item"]) if item]
        if superseded:
            self.vault.request_erasure(item_ids=superseded, reason="superseded")
        return self._write_interval(epoch, interval["revision"] + 1, interval["first_seq"], gap, chosen, now)

    def _write_interval(self, epoch, revision, first_seq, gap, chosen, now):
        blinding = self.field.random()
        leaves = [int(row[1]) for row in chosen]
        root = self.field.source_root(self.domain, first_seq, gap, leaves, blinding, self.rows)
        deadline = min((row[3] for row in chosen), default=None)
        item = self.vault.put(
            "opening",
            blinding.to_bytes(32, "big"),
            group=idempotency("interval", self.org, str(epoch), str(revision)),
            aad={"stream": self.org, "epoch": epoch},
            source_deadline=deadline,
        )
        with self.tx() as db:
            db.execute(
                "INSERT OR REPLACE INTO intervals (epoch, revision, first_seq, gap, count, root, "
                "blinding_item, state, closed_at, deadline, verification) "
                "VALUES (?,?,?,?,?,?,?,'closed',?,?,?)",
                (epoch, revision, first_seq, gap, len(chosen), str(root), item.item_id, now, deadline,
                 self.verification_context()),
            )  # fmt: skip
        return epoch

    def update(self, epoch, **changes):
        with self.tx() as db:
            for name, value in changes.items():
                require(name in INTERVAL_FIELDS, "invalid_interval_field")
                db.execute(f"UPDATE intervals SET {name}=? WHERE epoch=?", (value, epoch))

    def rows_of(self, interval):
        start = interval["first_seq"] + interval["gap"]
        with self.tx() as db:
            return db.execute(
                "SELECT seq, leaf, item, attempt FROM journal WHERE seq>=? AND seq<? ORDER BY seq",
                (start, start + interval["count"]),
            ).fetchall()

    def opening(self):
        with self.tx() as db:
            return json.loads(db.execute("SELECT value FROM opening WHERE id=1").fetchone()[0])

    def witness(self, interval, circuit, blindings):
        """Assemble the private witness in memory. Raises when an opening is gone."""
        rows = self.rows_of(interval)
        if len(rows) != interval["count"]:
            raise WitnessUnavailable("witness_unavailable")
        try:
            raw = self.vault.get(interval["blinding_item"], purpose="proving")
            entries = [self.vault.get(row[2], purpose="proving") for row in rows]
        except (Unavailable, TypeError):
            raise WitnessUnavailable("witness_unavailable") from None
        except ValueError:
            raise AuditError("evidence_vault_unavailable") from None
        projected = []
        for row, blob in zip(rows, entries, strict=True):
            record, blinding = records.unseal(blob)
            projection = records.circuit_record(record, self.codes, self.curve, self.domain, blinding)
            require(
                str(self.field.leaf(self.domain, projection, row[0])) == row[1], "journal_commitment_mismatch"
            )
            projected.append(projection)
        previous = self.opening()
        require(previous["next_seq"] == interval["first_seq"], "cursor_mismatch")
        return {
            "circuit": circuit,
            "domain": str(self.domain),
            "policy": self.policy,
            "prev": {
                "next_seq": previous["next_seq"],
                "batches": previous["batches"],
                "totals": [str(value) for value in previous["totals"]],
                "blinding": str(previous["blinding"]),
            },
            "gap_count": interval["gap"],
            "interval_blinding": str(int.from_bytes(raw, "big")),
            "new_blinding": str(blindings["new"]),
            "batch_blinding": str(blindings["batch"]),
            "records": projected,
        }, projected

    def available(self, interval):
        """True while every private opening of a pending interval is still usable."""
        now = self.clock()
        rows = self.rows_of(interval)
        return (
            len(rows) == interval["count"]
            and self.usable(interval["blinding_item"], now)
            and all(self.usable(row[2], now) for row in rows)
        )

    def finalize(self, epoch, opening, now):
        """Rotate the accumulator opening: the superseded one is deleted with the transition."""
        with self.tx() as db:
            gap = db.execute("SELECT gap FROM intervals WHERE epoch=?", (epoch,)).fetchone()[0]
            if gap:
                self.count(db, "gap_events", gap)
                self.count(db, "incomplete_intervals")
            db.execute("UPDATE opening SET value=? WHERE id=1", (compact(opening),))
            db.execute(
                "UPDATE intervals SET state=?, finalized_at=?, proof=NULL, new_opening=NULL, "
                "attestation=NULL WHERE epoch=?",
                (FINAL, now, epoch),
            )

    # --- retention ---------------------------------------------------------------
    def erase(self, attempt):
        # A concurrent publisher must finish before the replica key is revoked.
        with self.replica_lock:
            if self.revoke_replica:
                # Every sequence position of the attempt: its own and those of its adjustments,
                # which may sit in other intervals and so in other replicas.
                with self.tx() as db:
                    rows = db.execute("SELECT seq FROM journal WHERE attempt=?", (attempt,))
                    positions = {row[0] for row in rows}
                    row = db.execute("SELECT seq FROM attempts WHERE attempt=?", (attempt,)).fetchone()
                if row and row[0] is not None:
                    positions.add(row[0])
                for position in sorted(positions):
                    self.revoke_replica(position)
            return self._erase(attempt)

    def _erase(self, attempt):
        """Earlier erasure of one attempt: access is revoked at once, purge follows.

        The event keeps its place in the sequence. An attempt that was still in flight
        gets a sequence number without an opening, so it is declared as an unproven
        event later instead of vanishing from the accounting. Erasure is sticky: a
        registration or a result that arrives afterwards cannot bring anything back.
        """
        now = self.clock()
        # An earlier erasure whose replica keys could not be destroyed is finished first, so
        # that repeating a request that failed completes it.
        pending = self.revoke_pending()
        with self.tx() as db:
            row = db.execute(
                "SELECT grp, state, seq, deadline, content FROM attempts WHERE attempt=?", (attempt,)
            ).fetchone()
            if row is None:
                return pending
            group, state, seq, deadline, content = row
            if state != "registered":
                if seq is None:
                    seq = int(db.execute("SELECT value FROM meta WHERE name='next_seq'").fetchone()[0])
                    db.execute("UPDATE meta SET value=? WHERE name='next_seq'", (str(seq + 1),))
                db.execute(
                    "INSERT OR REPLACE INTO journal VALUES (?,?,NULL,NULL,?,?,?)",
                    (seq, attempt, group, deadline, now),
                )
                db.execute("DELETE FROM meta WHERE name=?", (f"first:{seq}",))
            # Every record of the attempt, its adjustments included, may sit in a replica at the
            # validators. Each of those replicas is marked here, in the same transaction.
            db.execute(
                "INSERT OR IGNORE INTO replica_revocations SELECT seq FROM journal WHERE attempt=?",
                (attempt,),
            )
            # Only the sequence position survives. Identifiers and locators are blanked now.
            db.execute(
                "UPDATE journal SET leaf=NULL, item=NULL, attempt='', grp='' WHERE attempt=?", (attempt,)
            )
            db.execute("DELETE FROM attempts WHERE attempt=?", (attempt,))
            self.count(db, "erasure_requests")
        # The in-flight marker of the runtime is removed too, so a result that arrives later
        # is not staged for this attempt.
        try:
            with self.registry._transaction() as db:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("DELETE FROM audit_open WHERE origin=? AND attempt=?", (self.org, attempt))
        except sqlite3.OperationalError:
            pass
        revoked = self.vault.request_erasure(group=group)
        # The copies of these records at the validators are ciphertext under the keys of their
        # intervals' replicas. Those keys go too; the validators' copies become unreadable now.
        revoked += self.revoke_pending()
        staged = [value for key, value in json.loads(content or "{}").items() if key in ("request", "result")]
        if staged:
            revoked += self.vault.request_erasure(item_ids=staged, reason="erasure_requested")
        return revoked

    def purge(self):
        """Remove every expired private mapping: deduplication, job linkage and journal rows."""
        now = self.clock()
        with self.tx() as db:
            removed = db.execute("DELETE FROM journal WHERE deadline<=?", (now,)).rowcount
            removed += db.execute("DELETE FROM attempts WHERE deadline<=?", (now,)).rowcount
            removed += db.execute("DELETE FROM jobs WHERE deadline<=?", (now,)).rowcount
            db.execute(
                "UPDATE intervals SET blinding_item=NULL, batch_item=NULL "
                "WHERE deadline IS NOT NULL AND deadline<=?",
                (now,),
            )
            # Per-interval counts and times of expired intervals are not kept either. Only the
            # latest interval stays, because the cursor continues from it.
            # On a chain that replicates, an interval also stays until its replica is decided.
            decided = int(db.execute("SELECT value FROM meta WHERE name='replica_cursor'").fetchone()[0])
            db.execute(
                "DELETE FROM intervals WHERE state=? AND epoch < (SELECT MAX(epoch) FROM intervals) "
                "AND (deadline IS NULL OR deadline<=?) AND (? OR epoch<=?)",
                (FINAL, now, not self.replicating, decided),
            )
            db.execute("DELETE FROM access_log WHERE at<=?", (now - MAX_RETENTION_S,))
            expired = db.execute(
                "SELECT epoch, key_item, blob_item FROM replicas WHERE expires_ms<=?", (now * 1000,)
            ).fetchall()
            if removed:
                self.count(db, "private_rows_purged", removed)
        # A replica row never outlives its key: the key is destroyed before the row is dropped,
        # so no later erasure can miss it.
        for epoch, _, _ in expired:
            self.replica_forget(epoch, reason="replica_expired")
            with self.tx() as db:
                db.execute("DELETE FROM replicas WHERE epoch=?", (epoch,))
        return removed

    # --- encrypted replicas at the validators --------------------------------------
    def replica_next(self):
        """A replica that still has to be placed, or else the oldest finalized interval without a decision.

        The cursor remembers the last interval that was decided, so an interval is never taken
        up again after its row has been purged.
        """
        with self.tx() as db:
            row = db.execute(
                "SELECT epoch, first_seq, last_seq FROM replicas WHERE state='sealed' ORDER BY epoch LIMIT 1"
            ).fetchone()
            if row is not None:
                return {"epoch": row[0], "first_seq": row[1], "gap": 0, "count": row[2] - row[1] + 1}
            cursor = int(db.execute("SELECT value FROM meta WHERE name='replica_cursor'").fetchone()[0])
            interval = db.execute(
                "SELECT epoch, first_seq, gap, count FROM intervals WHERE state=? AND epoch>? "
                "ORDER BY epoch LIMIT 1",
                (FINAL, cursor),
            ).fetchone()
        if interval is None:
            return None
        return dict(zip(("epoch", "first_seq", "gap", "count"), interval, strict=True))

    def replica_entries(self, interval):
        """The sealed records of an interval that still exist, and the earliest of their deadlines."""
        start = interval["first_seq"] + interval["gap"]
        with self.tx() as db:
            rows = db.execute(
                "SELECT seq, item, deadline FROM journal WHERE seq>=? AND seq<? AND item IS NOT NULL "
                "ORDER BY seq",
                (start, start + interval["count"]),
            ).fetchall()
        entries, deadline = [], None
        for seq, item, limit in rows:
            try:
                entries.append((seq, self.vault.get(item, purpose="replication")))
            except Unavailable:
                continue
            deadline = limit if deadline is None else min(deadline, limit)
        return entries, deadline

    def replica_put(self, interval, *, state, expires_ms, key_item=None):
        """Record the decision for an interval. With a key item, erasure can revoke it from here on."""
        first, epoch = interval["first_seq"], interval["epoch"]
        with self.tx() as db:
            db.execute(
                "INSERT OR REPLACE INTO replicas VALUES (?,?,?,NULL,?,?,?,NULL)",
                (epoch, first, first + interval["gap"] + interval["count"] - 1, key_item, expires_ms, state),
            )
            db.execute(
                "UPDATE meta SET value=? WHERE name='replica_cursor' AND CAST(value AS INTEGER)<?",
                (str(epoch), epoch),
            )
            self.count(db, "replicas_" + state)

    def replica_seal(self, epoch, digest, blob_item):
        """Remember the sealed blob of a replica, so that every later attempt places the same bytes."""
        with self.tx() as db:
            return bool(
                db.execute(
                    "UPDATE replicas SET digest=?, blob_item=? WHERE epoch=? AND state='sealed' "
                    "AND key_item IS NOT NULL AND digest IS NULL",
                    (digest, blob_item, epoch),
                ).rowcount
            )

    def replica_update(self, epoch, *, state):
        """Advance a sealed replica. A replica that erasure revoked in the meantime stays revoked."""
        with self.tx() as db:
            changed = db.execute(
                "UPDATE replicas SET state=?, blob_item=NULL WHERE epoch=? AND state='sealed'", (state, epoch)
            ).rowcount
            if changed:
                self.count(db, "replicas_" + state)
        return bool(changed)

    def replica(self, epoch):
        with self.tx() as db:
            row = db.execute(
                "SELECT epoch, first_seq, last_seq, digest, key_item, expires_ms, state, blob_item "
                "FROM replicas WHERE epoch=?",
                (epoch,),
            ).fetchone()
        keys = ("epoch", "first_seq", "last_seq", "digest", "key_item", "expires_ms", "state", "blob_item")
        return None if row is None else dict(zip(keys, row, strict=True))

    def replica_drop(self, epoch, *, state="skipped"):
        """Give up on one replica: destroy its key and any blob kept for placing, then mark it."""
        if self.replica(epoch) is None:
            return
        self.replica_forget(epoch, reason="replica_dropped")
        with self.tx() as db:
            db.execute(
                "UPDATE replicas SET state=?, key_item=NULL, blob_item=NULL WHERE epoch=?", (state, epoch)
            )
            self.count(db, "replicas_" + state)

    def replica_groups(self, epoch):
        """The vault groups of one replica: its key, and the sealed bytes kept for placing."""
        return (
            idempotency("replica", self.org, str(epoch)),
            idempotency("replica-blob", self.org, str(epoch)),
        )

    def replica_forget(self, epoch, *, reason="erasure_requested", key=True):
        """Destroy what the vault holds for a replica, by group, so that no unreferenced copy stays."""
        key_group, blob_group = self.replica_groups(epoch)
        erased = self.vault.request_erasure(group=blob_group, reason=reason)
        if key:
            erased += self.vault.request_erasure(group=key_group, reason=reason)
        return erased

    def revoke_pending(self):
        """Destroy the key of every replica that covers an erased sequence position.

        The positions were recorded in the transaction that erased the attempt. They are
        cleared only after the keys are gone, so a failure here is finished by the next call:
        the pipeline makes one on every pass and before it places or reads any replica.
        """
        with self.tx() as db:
            marked = [row[0] for row in db.execute("SELECT seq FROM replica_revocations")]
            rows = db.execute(
                "SELECT DISTINCT r.epoch, r.key_item, r.blob_item FROM replicas r "
                "JOIN replica_revocations m ON r.first_seq<=m.seq AND r.last_seq>=m.seq "
                "WHERE r.key_item IS NOT NULL OR r.blob_item IS NOT NULL"
            ).fetchall()
        if not marked:
            return 0
        revoked = sum(self.replica_forget(epoch) for epoch, _, _ in rows)
        with self.tx() as db:
            for epoch, _, _ in rows:
                db.execute(
                    "UPDATE replicas SET state='revoked', key_item=NULL, blob_item=NULL WHERE epoch=?",
                    (epoch,),
                )
                self.count(db, "replicas_revoked")
            # A replica of these positions that is created from now on reads its records after
            # the erasure and cannot contain them.
            db.executemany("DELETE FROM replica_revocations WHERE seq=?", [(seq,) for seq in marked])
        return revoked

    def log_access(self, role, action, status):
        """Security log of the audit API: time, role, action and outcome. No identifiers.

        Purpose: detect misuse of audit roles. Entries are pruned after the retention maximum.
        """
        with self.tx() as db:
            db.execute(
                "INSERT INTO access_log VALUES (?,?,?,?)", (self.clock(), role or "none", action, status)
            )

    def access_summary(self):
        with self.tx() as db:
            return [
                {"role": role, "action": action, "status": status, "count": count}
                for role, action, status, count in db.execute(
                    "SELECT role, action, status, COUNT(*) FROM access_log GROUP BY role, action, status "
                    "ORDER BY role, action, status"
                )
            ]

    def status(self):
        with self.tx() as db:
            counters = dict(db.execute("SELECT name, value FROM counters"))
            next_seq = int(db.execute("SELECT value FROM meta WHERE name='next_seq'").fetchone()[0])
            proven = db.execute(
                "SELECT COALESCE(MAX(first_seq + gap + count), 0) FROM intervals WHERE state=?", (FINAL,)
            ).fetchone()[0]
            states = dict(db.execute("SELECT state, COUNT(*) FROM intervals GROUP BY state"))
            open_attempts = db.execute("SELECT COUNT(*) FROM attempts WHERE state!='registered'").fetchone()[
                0
            ]
            retained = db.execute("SELECT COUNT(*) FROM journal WHERE item IS NOT NULL").fetchone()[0]
        return {
            "registered_events": next_seq,
            "proven_events": proven,
            "unproven_events": next_seq - proven,
            "open_attempts": open_attempts,
            "retained_records": retained,
            "intervals": states,
            "gap_events": counters.get("gap_events", 0),
            "incomplete_intervals": counters.get("incomplete_intervals", 0),
            "counters": counters,
        }
