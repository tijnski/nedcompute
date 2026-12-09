"""Persistent small-demo append-only log and local replica transport.

SQLite transactions serialize writers; roots do not imply execution validity.
A database administrator can still replace the file: compare externally
retained signed checkpoints to detect a changed or truncated history.
"""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import merkle
from .crypto import canonical, fields, identifier, integer, hex_bytes, require


class AuditLedger:
    def __init__(self, path, network_id, ledger_id, *, role="primary"):
        self.path = Path(path)
        require(role in ("primary", "replica"), "invalid ledger role")
        self.role = role
        require(not self.path.is_symlink(), "ledger cannot be a symlink")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        require(self.path.is_file(), "ledger must be a regular file")
        if os.name == "posix":
            require(self.path.stat().st_mode & 0o077 == 0, "ledger must be owner-only (0600)")
        self.network_id = identifier(network_id)
        self.ledger_id = identifier(ledger_id)
        with self.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS events (idx INTEGER PRIMARY KEY, body BLOB NOT NULL)")
            db.execute("""CREATE TRIGGER IF NOT EXISTS no_update_events BEFORE UPDATE ON events
                       BEGIN SELECT RAISE(ABORT, 'append only'); END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS no_delete_events BEFORE DELETE ON events
                       BEGIN SELECT RAISE(ABORT, 'append only'); END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS sequential_events BEFORE INSERT ON events
                       WHEN NEW.idx != (SELECT COALESCE(MAX(idx), -1) + 1 FROM events)
                       BEGIN SELECT RAISE(ABORT, 'non-sequential append'); END""")
            for name, value in (("network_id", self.network_id), ("ledger_id", self.ledger_id),
                                ("role", self.role)):
                db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (name, value))
                require(db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()[0]
                        == value, "ledger identity mismatch")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _entries(db):
        rows = db.execute("SELECT idx, body FROM events ORDER BY idx").fetchall()
        entries = []
        for i, (idx, body) in enumerate(rows):
            require(idx == i and type(body) is bytes, "invalid log index/body")
            require(canonical(json.loads(body)) == body, "non-canonical log event")
            entries.append(body)
        return entries

    @staticmethod
    def _append(db, entries, event):
        body = canonical(event)
        db.execute("INSERT INTO events VALUES (?,?)", (len(entries), body))
        entries.append(body)
        return len(entries)-1

    def entries(self):
        with self.transaction() as db:
            return self._entries(db)

    def checkpoint_for(self, entries):
        return {"kind": "checkpoint", "network_id": self.network_id,
                "ledger_id": self.ledger_id, "size": len(entries),
                "root": merkle.root(entries)}

    def checkpoint(self):
        return self.checkpoint_for(self.entries())

    def inclusion_proof(self, index):
        entries = self.entries()
        integer(index, maximum=len(entries)-1)
        return {"checkpoint": self.checkpoint_for(entries), "index": index,
                "entry": json.loads(entries[index]), "proof": merkle.inclusion(entries, index)}

    def consistency_proof(self, old_size):
        entries = self.entries()
        integer(old_size, maximum=len(entries))
        return {"old": self.checkpoint_for(entries[:old_size]),
                "new": self.checkpoint_for(entries),
                "proof": merkle.consistency(entries, old_size)}

    def replicate_from(self, source):
        """Synthetic sync only: copy immutable canonical events, reject a fork.

        The source must have the same configured log identity. There is no
        network transport here. Replication does not validate business claims.
        """
        require(self.role == "replica", "only replicas accept synchronization")
        require((source.network_id, source.ledger_id) ==
                (self.network_id, self.ledger_id), "different ledger")
        incoming = source.entries()
        with self.transaction() as db:
            local = self._entries(db)
            require(len(incoming) >= len(local) and incoming[:len(local)] == local,
                    "replica divergence or rollback")
            for body in incoming[len(local):]:
                self._append(db, local, json.loads(body))
            return self.checkpoint_for(local)


def validate_checkpoint(checkpoint, network_id, ledger_id):
    fields(checkpoint, "kind network_id ledger_id size root")
    require(checkpoint["kind"] == "checkpoint" and
            checkpoint["network_id"] == network_id and
            checkpoint["ledger_id"] == ledger_id, "wrong checkpoint context")
    integer(checkpoint["size"])
    hex_bytes(checkpoint["root"], 32)
    if checkpoint["size"] == 0:
        require(checkpoint["root"] == merkle.EMPTY.hex(), "incorrect empty root")
