"""Validator-local storage for committed, expiring ciphertext sidecars."""

from __future__ import annotations

import hashlib

from .protocol import require


class Sidecars:
    def __init__(self, db, transaction):
        self.db, self.transaction = db, transaction
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA busy_timeout=500")
        with transaction():
            db.execute(
                "CREATE TABLE IF NOT EXISTS sidecars (digest TEXT PRIMARY KEY, data BLOB, "
                "size INTEGER NOT NULL, expires_ms INTEGER NOT NULL, height INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS sidecar_checkpoint (id INTEGER PRIMARY KEY, pending INTEGER)"
            )
            db.execute("INSERT OR IGNORE INTO sidecar_checkpoint VALUES (1,0)")
            db.execute("CREATE TABLE IF NOT EXISTS sidecar_commitments (digest TEXT PRIMARY KEY)")

    @staticmethod
    def matches(data, digest, size):
        return type(data) is bytes and len(data) == size and hashlib.sha256(data).hexdigest() == digest

    def prepare(self, items, staged, height, now):
        # A committed digest is final. Without this, a second commitment could rewrite how
        # long the validators keep the bytes; the validator checks it too, before it calls.
        self.check_new(items)
        for item in items:
            digest, size = item["digest"], item["size"]
            require(item["expires_ms"] > now, "sidecar_expired")
            present = self.db.execute("SELECT data FROM sidecars WHERE digest=?", (digest,)).fetchone()
            data = staged.get(digest) if type(staged) is dict else None
            if data is None and present:
                data = present[0]
            # The bytes say which transaction they belong to. Bytes that were sealed for another
            # stream or interval fit no vote.
            require(
                self.matches(data, digest, size) and data.startswith(bytes.fromhex(item.get("prefix", ""))),
                "sidecar_unavailable",
            )
            self.db.execute(
                "INSERT OR REPLACE INTO sidecars VALUES (?,?,?,?,?)",
                (digest, data, size, item["expires_ms"], height),
            )

    def check_new(self, items):
        digests = {item["digest"] for item in items}
        require(len(digests) == len(items), "duplicate_sidecar")
        for digest in digests:
            require(
                self.db.execute("SELECT 1 FROM sidecar_commitments WHERE digest=?", (digest,)).fetchone()
                is None,
                "duplicate_sidecar",
            )

    def commit(self, items, height, now):
        self.db.executemany(
            "INSERT INTO sidecar_commitments VALUES (?)", [(item["digest"],) for item in items]
        )
        for item in items:
            # The certified block decides how long the bytes are kept. A row that an earlier
            # proposal of the same digest left behind, which was never certified, takes the
            # committed expiry and height; its bytes stay. Pruning removes what is due.
            kept = self.db.execute(
                "UPDATE sidecars SET expires_ms=?, height=? WHERE digest=?",
                (item["expires_ms"], height, item["digest"]),
            ).rowcount
            if not kept and item["expires_ms"] > now:
                self.db.execute(
                    "INSERT INTO sidecars VALUES (?,NULL,?,?,?)",
                    (item["digest"], item["size"], item["expires_ms"], height),
                )

    def prune(self, now):
        with self.transaction():
            removed = self.db.execute("DELETE FROM sidecars WHERE expires_ms<=?", (now,)).rowcount
            if removed:
                self.db.execute("UPDATE sidecar_checkpoint SET pending=1 WHERE id=1")
        if self.db.execute("SELECT pending FROM sidecar_checkpoint WHERE id=1").fetchone()[0]:
            busy, _, _ = self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if not busy:
                with self.transaction():
                    self.db.execute("UPDATE sidecar_checkpoint SET pending=0 WHERE id=1")
        return removed

    def held(self, digest, now):
        if type(digest) is not str:
            return False
        return (
            self.db.execute(
                "SELECT 1 FROM sidecars JOIN sidecar_commitments USING (digest) "
                "WHERE digest=? AND expires_ms>? AND data IS NOT NULL",
                (digest, now),
            ).fetchone()
            is not None
        )

    def get(self, digest, now):
        require(type(digest) is str, "sidecar_unavailable_or_expired")
        row = self.db.execute(
            "SELECT data FROM sidecars JOIN sidecar_commitments USING (digest) "
            "WHERE digest=? AND expires_ms>? AND data IS NOT NULL",
            (digest, now),
        ).fetchone()
        require(row is not None, "sidecar_unavailable_or_expired")
        return bytes(row[0])

    def status(self, now):
        held, size = self.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(size),0) FROM sidecars JOIN sidecar_commitments USING (digest) "
            "WHERE data IS NOT NULL AND expires_ms>?",
            (now,),
        ).fetchone()
        missing = [
            row[0]
            for row in self.db.execute(
                "SELECT digest FROM sidecars WHERE data IS NULL AND expires_ms>? ORDER BY height", (now,)
            )
        ]
        expired = self.db.execute("SELECT COUNT(*) FROM sidecars WHERE expires_ms<=?", (now,)).fetchone()[0]
        checkpoint = self.db.execute("SELECT pending FROM sidecar_checkpoint WHERE id=1").fetchone()[0]
        return {
            "held": held,
            "bytes": size,
            "missing": missing,
            "expired_pending": expired,
            "checkpoint_pending": bool(checkpoint),
        }

    def store(self, digest, data, now):
        require(type(digest) is str and type(data) is bytes, "sidecar_mismatch")
        with self.transaction():
            row = self.db.execute(
                "SELECT size FROM sidecars JOIN sidecar_commitments USING (digest) "
                "WHERE digest=? AND expires_ms>?",
                (digest, now),
            ).fetchone()
            require(row is not None, "sidecar_unknown_or_expired")
            require(self.matches(data, digest, row[0]), "sidecar_mismatch")
            self.db.execute("UPDATE sidecars SET data=? WHERE digest=?", (data, digest))
        return True
