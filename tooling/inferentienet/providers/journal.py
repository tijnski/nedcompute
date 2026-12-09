"""Durable GreenPT dispatch and liability records in the operator's budget directory."""

import os
import re
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path


class LiveJournal:
    def __init__(self, directory):
        self.path = Path(directory) / "greenpt-dispatch.sqlite"
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            if os.fstat(fd).st_mode & 0o077:
                raise ValueError("live journal must be owner-only")
        finally:
            os.close(fd)
        with self.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS active (org TEXT PRIMARY KEY, allocation TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS dispatch (
                org TEXT NOT NULL, job TEXT NOT NULL, attempt TEXT NOT NULL, allocation TEXT NOT NULL,
                reserved_eur TEXT NOT NULL, state TEXT NOT NULL,
                opened TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                provider_id TEXT, http_status INTEGER, liability_eur TEXT,
                resolution_reference TEXT, resolved TEXT,
                PRIMARY KEY (org, attempt), UNIQUE (org, job))""")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, isolation_level=None)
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
    def require_reconciled(db, org):
        if db.execute("SELECT 1 FROM dispatch WHERE org=? AND state='pending' LIMIT 1", (org,)).fetchone():
            raise ValueError("unresolved GreenPT dispatch requires operator reconciliation")

    def activate(self, org, allocation, claim):
        with self.transaction() as db:
            self.require_reconciled(db, org)
            claim()
            db.execute(
                "INSERT INTO active VALUES (?,?) "
                "ON CONFLICT(org) DO UPDATE SET allocation=excluded.allocation",
                (org, allocation),
            )

    def start(self, org, allocation, request, reserved):
        with self.transaction() as db:
            self.require_reconciled(db, org)
            if db.execute("SELECT allocation FROM active WHERE org=?", (org,)).fetchone() != (allocation,):
                raise ValueError("GreenPT allocation is no longer active")
            db.execute(
                """INSERT INTO dispatch (org, job, attempt, allocation, reserved_eur, state)
                VALUES (?,?,?,?,?,'pending')""",
                (org, request.request_id, request.attempt_id, allocation, str(reserved)),
            )

    def record(self, org, allocation, request, result, charge):
        with self.transaction() as db:
            changed = db.execute(
                """UPDATE dispatch SET provider_id=?, http_status=?,
                    state=CASE WHEN ? IS NULL THEN state ELSE 'provider_reported' END,
                    liability_eur=?, resolved=CASE WHEN ? IS NULL THEN NULL ELSE CURRENT_TIMESTAMP END
                WHERE org=? AND attempt=? AND allocation=? AND state='pending'""",
                (result.provider_request_id, result.http_status, charge, charge, charge,
                 org, request.attempt_id, allocation),
            ).rowcount
            if changed != 1:
                raise ValueError("GreenPT dispatch journal transition conflict")

    def pending(self, org):
        with self.transaction() as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                """SELECT org, job, attempt, allocation, reserved_eur, opened, provider_id, http_status
                FROM dispatch WHERE org=? AND state='pending' ORDER BY opened, attempt""",
                (org,),
            )]

    def reconcile(self, org, attempt, charge, reference):
        """Close a hold using an independently checked operator record. Never release the job fence."""
        charge = Decimal(str(charge))
        if not charge.is_finite() or charge < 0 or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", reference):
            raise ValueError("finite charge and an opaque evidence reference required")
        with self.transaction() as db:
            row = db.execute(
                "SELECT reserved_eur FROM dispatch WHERE org=? AND attempt=? AND state='pending'",
                (org, attempt),
            ).fetchone()
            if row is None:
                raise ValueError("pending GreenPT dispatch not found")
            db.execute(
                """UPDATE dispatch SET state='operator_reconciled', liability_eur=?,
                    resolution_reference=?, resolved=CURRENT_TIMESTAMP WHERE org=? AND attempt=?""",
                (str(charge), reference, org, attempt),
            )
            db.execute("DELETE FROM active WHERE org=?", (org,))
