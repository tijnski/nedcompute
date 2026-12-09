"""Durable audit intake inside the secure runtime's own transactions.

The sink is installed on the runtime registry. Execution intent is written to
the audit outbox in the same SQLite transaction that fences the attempt, before
any dispatch. Every terminal state the gateway observes writes its outbox event
in the same transaction as the runtime's own state change. Delivery to the
registrar is at-least-once; registration is idempotent, so accounting is
exactly-once.

If durable intake cannot be guaranteed the intent transaction is refused, and
the gateway rejects the request. Confidential work is never executed silently
without an audit trail.

Optional content (prompt and output) is disabled by default. When an explicit
audit purpose enables it, content is encrypted into the vault before and
outside the registry transaction; the outbox row carries only an item
reference. Outbox rows are retry payloads and are deleted once applied.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field

from ..post_quantum.signing import Rejected
from .profile import MAX_RETENTION_S, SEALED_CLASSES

MAX_OUTBOX = 1024
SALT = 32
MAX_TOKENS = 1 << 32


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def content_manifest(purpose, input_hash, output_hash):
    return hashlib.sha256(compact({
        "schema": "onegov-audit-content/v1",
        "purpose": purpose,
        "request_sha256": input_hash,
        "result_sha256": output_hash,
    }).encode()).digest()


def metering(data):
    """Usage counters of an accepted result, labelled with their measurement source.

    A mock completion yields a token *estimate*, a live provider yields
    *provider-reported* counters, and anything else is unknown. Unknown is not zero.
    """
    try:
        usage = data["usage"]
        source = usage["usage_source"]
        if source == "estimated" and data["execution_mode"] == "mock":
            content = data["choices"][0]["message"]["content"].encode("utf-8")
            tokens = (
                int(usage["input_tokens_estimate"]),
                min(len(content) // 4, int(usage["max_output_tokens"])),
            )
            if all(0 <= value < MAX_TOKENS for value in tokens):
                return {"source": "mock_token_estimate", "in": tokens[0], "out": tokens[1]}
        if source == "provider_reported":
            tokens = usage["prompt_tokens"], usage["completion_tokens"]
            # A counter outside the committed range is not accounted as a number at all.
            if all(type(value) is int and 0 <= value < MAX_TOKENS for value in tokens):
                return {"source": "provider_reported", "in": tokens[0], "out": tokens[1]}
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        pass
    return {"source": "unknown"}


@dataclass
class Intake:
    """One organisation's audit intake: its vault, clock, content rule and health gate."""

    org: str
    vault: object
    clock: object = lambda: int(time.time())
    # (classification, tier, task) -> None, or {"purpose": token, "retention_s": int}
    content: object = None
    # Returns a stable reason while durable audit intake cannot be guaranteed, else None.
    unavailable: object = None
    max_outbox: int = MAX_OUTBOX
    refused: dict = field(default_factory=dict)

    def refuse(self, reason):
        self.refused[reason] = self.refused.get(reason, 0) + 1
        raise Rejected("audit_intake_unavailable")


class AuditSink:
    def __init__(self, registry, intakes, *, sealed_classes=SEALED_CLASSES):
        self.registry = registry
        # Classes this deployment keeps out of the legacy per-job market path.
        self.sealed_classes = frozenset(sealed_classes)
        self.intakes = {intake.org: intake for intake in intakes}
        with registry._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS audit_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT, origin TEXT NOT NULL, attempt TEXT NOT NULL,
                kind TEXT NOT NULL, body BLOB NOT NULL, created_at INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS audit_open (
                origin TEXT NOT NULL, attempt TEXT NOT NULL, grp TEXT NOT NULL, content TEXT,
                created_at INTEGER NOT NULL, PRIMARY KEY (origin, attempt))""")
            # Write-ahead marker of a content upload, so an upload whose request never
            # reached the intent transaction is found and erased.
            db.execute("""CREATE TABLE IF NOT EXISTS audit_staged (
                grp TEXT PRIMARY KEY, origin TEXT NOT NULL, created_at INTEGER NOT NULL)""")
        registry.audit_sink = self

    # --- staging: outside any registry transaction -------------------------------
    def stage_request(self, origin, parsed):
        intake = self.intakes.get(origin)
        if intake is None:
            return None
        classification, tier, task, messages = parsed[:4]
        staged = {"group": secrets.token_hex(16), "content": None}
        rule = intake.content((classification, tier, task)) if intake.content else None
        if rule:
            # The digest is salted, and the salt exists only inside the encrypted item. When the
            # content expires, the digest that outlives it can no longer confirm a guessed prompt.
            raw = secrets.token_bytes(SALT) + compact({"messages": messages}).encode()
            with self.registry._transaction() as db:
                db.execute(
                    "INSERT INTO audit_staged VALUES (?,?,?)", (staged["group"], origin, intake.clock())
                )
            item = intake.vault.put(
                "content",
                raw,
                group=staged["group"],
                aad={"part": "request"},
                retention_s=min(int(rule["retention_s"]), MAX_RETENTION_S),
            )
            # Zero retention persists nothing, so there is nothing to reference.
            if item.state != "not_retained":
                staged["content"] = {
                    "purpose": rule["purpose"],
                    "request": item.item_id,
                    "request_sha256": hashlib.sha256(raw).hexdigest(),
                    "first_persisted_at": item.first_persisted_at,
                    "deadline": item.deadline,
                }
        return staged

    def stage_result(self, binding, data):
        intake = self.intakes.get(binding["origin"])
        if intake is None:
            return None
        staged = {"metering": metering(data), "content": None}
        with self.registry._transaction() as db:
            row = db.execute(
                "SELECT grp, content FROM audit_open WHERE origin=? AND attempt=?",
                (binding["origin"], binding["attempt"]),
            ).fetchone()
        if row and row[1]:
            content = json.loads(row[1])
            try:
                raw = secrets.token_bytes(SALT) + data["choices"][0]["message"]["content"].encode("utf-8")
            except (KeyError, TypeError, IndexError, AttributeError):
                return staged
            # A derived item inherits the first persistence and deadline of its source.
            item = intake.vault.put(
                "content",
                raw,
                group=row[0],
                aad={"part": "result"},
                first_persisted_at=content["first_persisted_at"],
                source_deadline=content["deadline"],
            )
            if item.state != "not_retained":
                staged["content"] = {"result": item.item_id, "result_sha256": hashlib.sha256(raw).hexdigest()}
        return staged

    # --- inside the registry transaction ----------------------------------------
    def _emit(self, db, intake, origin, attempt, kind, body):
        db.execute(
            "INSERT INTO audit_outbox (origin, attempt, kind, body, created_at) VALUES (?,?,?,?,?)",
            (origin, attempt, kind, compact(body), intake.clock()),
        )

    def intent(self, db, origin, job, attempt, workload, staged):
        intake = self.intakes.get(origin)
        if intake is None:
            return
        backlog = db.execute("SELECT COUNT(*) FROM audit_outbox WHERE origin=?", (origin,)).fetchone()[0]
        if backlog >= intake.max_outbox:
            intake.refuse("audit_outbox_full")
        reason = intake.unavailable() if intake.unavailable else None
        if reason:
            intake.refuse(reason)
        if workload is None:
            intake.refuse("workload_authorization_required")
        staged = staged or {"group": secrets.token_hex(16), "content": None}
        now = intake.clock()
        content = staged["content"]
        db.execute(
            "INSERT INTO audit_open VALUES (?,?,?,?,?)",
            (origin, attempt, staged["group"], compact(content) if content else None, now),
        )
        db.execute("PRAGMA secure_delete=ON")  # audit rows are overwritten when they are deleted
        db.execute("DELETE FROM audit_staged WHERE grp=?", (staged["group"],))
        self._emit(
            db, intake, origin, attempt, "intent",
            {"job": job, "attempt": attempt, "workload": list(workload), "group": staged["group"],
             "content": content, "at": now},
        )  # fmt: skip

    def outcome(self, db, origin, attempt, state, routing=None, *, content=None):
        intake = self.intakes.get(origin)
        if intake is None:
            return
        body = {"attempt": attempt, "state": state, "at": intake.clock(), "site": None, "model": None}
        if type(routing) is dict:
            body["site"], body["model"] = routing.get("site"), routing.get("model")
        if content:
            body["content"] = content
        self._emit(db, intake, origin, attempt, "outcome", body)
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM audit_open WHERE origin=? AND attempt=?", (origin, attempt))

    def receipt(self, db, payload, leaf, accepted_at, staged):
        origin, attempt = payload["origin"], payload["attempt"]
        intake = self.intakes.get(origin)
        if intake is None:
            return
        staged = staged or {"metering": {"source": "unknown"}, "content": None}
        self._emit(
            db, intake, origin, attempt, "receipt",
            {"attempt": attempt, "leaf": leaf, "accepted_at": accepted_at, "metering": staged["metering"],
             "content": staged["content"], "at": intake.clock()},
        )  # fmt: skip
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM audit_open WHERE origin=? AND attempt=?", (origin, attempt))

    # --- delivery ----------------------------------------------------------------
    def drain(self, origin, limit=256):
        with self.registry._transaction() as db:
            rows = db.execute(
                "SELECT id, kind, body FROM audit_outbox WHERE origin=? ORDER BY id LIMIT ?", (origin, limit)
            ).fetchall()
        return [(row[0], row[1], json.loads(row[2])) for row in rows]

    def acknowledge(self, identifiers):
        """Remove applied retry payloads. They hold job references and must not linger."""
        with self.registry._transaction() as db:
            db.execute("PRAGMA secure_delete=ON")
            db.executemany("DELETE FROM audit_outbox WHERE id=?", [(value,) for value in identifiers])

    def backlog(self, origin):
        with self.registry._transaction() as db:
            pending = db.execute("SELECT COUNT(*) FROM audit_outbox WHERE origin=?", (origin,)).fetchone()[0]
            running = db.execute("SELECT COUNT(*) FROM audit_open WHERE origin=?", (origin,)).fetchone()[0]
        return {"outbox": pending, "in_flight": running}

    def reap_staged(self, origin, vault, now, grace_s):
        """Erase orphaned content uploads: staged, but never bound to a durable intent."""
        with self.registry._transaction() as db:
            groups = [
                row[0]
                for row in db.execute(
                    "SELECT grp FROM audit_staged WHERE origin=? AND created_at + ? <= ?",
                    (origin, grace_s, now),
                )
            ]
        for group in groups:
            vault.request_erasure(group=group, reason="orphaned_upload")
        if groups:
            with self.registry._transaction() as db:
                db.execute("PRAGMA secure_delete=ON")
                db.executemany("DELETE FROM audit_staged WHERE grp=?", [(group,) for group in groups])
        return len(groups)

    def reap_open(self, origin, now, older_than_s):
        """Drop in-flight markers of attempts that never reported a terminal state.

        The registrar registers such an attempt as unknown after the same delay, so the
        marker, which holds an attempt identifier, has no further use.
        """
        with self.registry._transaction() as db:
            db.execute("PRAGMA secure_delete=ON")
            return db.execute(
                "DELETE FROM audit_open WHERE origin=? AND created_at + ? <= ?", (origin, older_than_s, now)
            ).rowcount
