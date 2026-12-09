"""Private per-attempt holds against a certified organisation credit pool."""

from __future__ import annotations

import json

from ..confidential_audit import fieldhash as fh
from ..post_quantum.signing import Rejected
from .protocol import pack


class Escrow:
    def __init__(self, registrar, market_id, funded, *, initializing):
        self.registrar, self.registry, self.org = registrar, registrar.registry, registrar.org
        self.funded = funded
        with self.registry._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS credit_pool (
                org TEXT PRIMARY KEY, market TEXT NOT NULL, funded INTEGER NOT NULL,
                paid INTEGER NOT NULL, epoch INTEGER NOT NULL, seq INTEGER NOT NULL,
                stranded INTEGER NOT NULL, plan BLOB
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS credit_holds (
                org TEXT NOT NULL, attempt TEXT NOT NULL, maximum INTEGER NOT NULL,
                state TEXT NOT NULL, expires INTEGER NOT NULL, PRIMARY KEY (org, attempt)
            )""")
            previous = db.execute("SELECT market,funded FROM credit_pool WHERE org=?", (self.org,)).fetchone()
            if previous is None and initializing:
                db.execute(
                    "INSERT INTO credit_pool VALUES (?,?,?,0,-1,0,0,NULL)", (self.org, market_id, funded)
                )
            elif previous != (market_id, funded):
                raise Rejected("escrow_state_requires_reconciliation")

    def ceiling(self, parsed):
        _, tier, _, _, estimate, output, *_ = parsed
        # Reserve a conservative upper bound over the governed tariff for this tier.
        return max(
            fh.charge(row, fh.accounting_units(row, estimate, output))
            for row in self.registrar.tariff.values()
            if row["tier"] == fh.TIERS.index(tier)
        )

    def charge(self, tier, site, model, usage):
        if usage["source"] != "mock_token_estimate":
            return None
        codes = self.registrar.codes
        entry = self.registrar.tariff[(codes["sites"][site], codes["models"][model], fh.TIERS.index(tier))]
        return fh.charge(entry, fh.accounting_units(entry, usage["in"], usage["out"]))

    def account(self, db):
        paid, epoch, seq, stranded, raw = db.execute(
            "SELECT paid,epoch,seq,stranded,plan FROM credit_pool WHERE org=?", (self.org,)
        ).fetchone()
        return paid, epoch, seq, stranded, json.loads(raw) if raw else None

    def snapshot(self):
        with self.registry._transaction() as db:
            paid, epoch, seq, stranded, plan = self.account(db)
            held = self.held(db)
        reserved = held + (plan["reserved"] if plan else 0)
        return {
            "funded": self.funded,
            "balance": self.funded - paid,
            "cumulative": paid,
            "epoch": epoch,
            "seq": seq,
            "reserved": reserved,
            "stranded": stranded,
            "available": self.funded - paid - reserved - stranded,
            "plan": plan,
        }

    def held(self, db):
        return db.execute(
            "SELECT COALESCE(SUM(maximum),0) FROM credit_holds WHERE org=?", (self.org,)
        ).fetchone()[0]

    def reserve(self, db, attempt, maximum, expires):
        paid, _, _, stranded, plan = self.account(db)
        available = self.funded - paid - stranded - self.held(db) - (plan["reserved"] if plan else 0)
        if not 0 < maximum <= available:
            raise Rejected("insufficient_credits")
        db.execute(
            "INSERT INTO credit_holds VALUES (?,?,?,'running',?)",
            (self.org, attempt, maximum, expires),
        )

    def complete(self, db, payload, usage):
        attempt = payload["attempt"]
        row = db.execute(
            "SELECT maximum FROM credit_holds WHERE org=? AND attempt=? AND state='running'",
            (self.org, attempt),
        ).fetchone()
        amount = self.charge(payload["workload"]["tier"], payload["site"], payload["model"], usage)
        if row is None or (amount is not None and not 0 <= amount <= row[0]):
            raise Rejected("uncovered_provider_charge")
        # A known zero incurs no liability. Unknown usage keeps its full hold.
        if amount == 0:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("DELETE FROM credit_holds WHERE org=? AND attempt=?", (self.org, attempt))
        else:
            db.execute(
                "UPDATE credit_holds SET state=? WHERE org=? AND attempt=?",
                ("completed" if amount is not None else "unknown", self.org, attempt),
            )

    def outcome(self, db, attempt, state):
        if state in {"rejected", "cancelled"}:
            db.execute("PRAGMA secure_delete=ON")
            db.execute(
                "DELETE FROM credit_holds WHERE org=? AND attempt=? AND state='running'", (self.org, attempt)
            )
        else:
            db.execute(
                "UPDATE credit_holds SET state='unknown' WHERE org=? AND attempt=? AND state='running'",
                (self.org, attempt),
            )

    def prune(self, now):
        with self.registry._transaction() as db:
            db.execute("PRAGMA secure_delete=ON")
            expired = db.execute(
                "SELECT COALESCE(SUM(maximum),0) FROM credit_holds WHERE org=? AND expires<=?",
                (self.org, now),
            ).fetchone()[0]
            if expired:
                # Erase the individual association while keeping unresolved aggregate liability held.
                db.execute("UPDATE credit_pool SET stranded=stranded+? WHERE org=?", (expired, self.org))
                db.execute("DELETE FROM credit_holds WHERE org=? AND expires<=?", (self.org, now))

    def stage(self, invoice, seq, charges):
        with self.registry._transaction() as db:
            db.execute("PRAGMA secure_delete=ON")
            paid, _, _, _, existing = self.account(db)
            if existing is not None or paid != invoice["previous"]:
                raise Rejected("escrow_plan_conflict")
            maximum = 0
            now = self.registrar.clock()
            for attempt, amount in charges:
                row = db.execute(
                    "SELECT maximum FROM credit_holds "
                    "WHERE org=? AND attempt=? AND state='completed' AND expires>?",
                    (self.org, attempt, now),
                ).fetchone()
                if row is None or not 0 < amount <= row[0]:
                    raise Rejected("uncovered_provider_charge")
                maximum += row[0]
                db.execute("DELETE FROM credit_holds WHERE org=? AND attempt=?", (self.org, attempt))
            plan = {"invoice": invoice, "seq": seq, "reserved": maximum}
            db.execute("UPDATE credit_pool SET plan=? WHERE org=?", (pack(plan), self.org))
        return plan

    def confirm(self, settled):
        with self.registry._transaction() as db:
            paid, epoch, _, _, plan = self.account(db)
            if settled["epoch"] == epoch and settled["cumulative"] == paid:
                return
            if plan is None or any(
                settled.get(field) != plan["invoice"][field] for field in ("epoch", "cumulative", "payouts")
            ):
                raise Rejected("escrow_state_requires_reconciliation")
            db.execute(
                "UPDATE credit_pool SET paid=?,epoch=?,seq=?,plan=NULL WHERE org=?",
                (settled["cumulative"], settled["epoch"], plan["seq"], self.org),
            )
