"""Allocate certified audit charges to providers and release covered private holds."""

from __future__ import annotations

import threading
import time
from collections import Counter

from ..confidential_audit import fieldhash as fh
from ..confidential_audit import records
from ..onchain_market.demo import Operator
from ..onchain_market.protocol import digest, require
from .clearing import certified_invoice, recover_prepared
from .escrow import Escrow

UNPAID = {"epoch": -1, "cumulative": 0}


class ProviderClearing:
    def __init__(self, gateway, market, keys, *, funding):
        self.org, self.market = gateway.org, market
        self.pipeline = gateway.audit.pipeline
        self.registrar = self.pipeline.registrar
        config = market.genesis["audit_clearing"]
        require(
            config.get("provider_escrow") is True and config["chain"] == self.pipeline.ledger.chain,
            "wrong_clearing_chain",
        )
        self.operator = Operator(market, keys)
        self.lock = market.__dict__.setdefault("provider_clearing_lock", threading.RLock())
        self.actor = f"admin-{self.org}"
        self.auditor = f"auditor-{self.org}"
        with self.lock:
            recover_prepared(market, self.actor, {"audit_fund", "audit_settle"})
            state = market.state()
            allocator = digest({"org": self.org, "runtime": self.registrar.registry.network})
            pool = state["audit_escrow"].get(self.org)
            if pool:
                require(
                    pool["funded"] == funding and pool["allocator"] == allocator, "escrow_funding_mismatch"
                )
            # Persist the private allocator before a funding transaction can become durable.
            self.escrow = Escrow(self.registrar, digest(market.genesis), funding, initializing=pool is None)
            if pool is None:
                self.operator.send(self.actor, "audit_fund", {"amount": funding, "allocator": allocator})
                state = market.state()
            settled = state["audit_invoices"].get(self.org, UNPAID)
            self.escrow.confirm(settled)
            self.status = (
                {"state": "settled", "payouts": settled["payouts"]}
                if settled["epoch"] >= 0 else {"state": "awaiting_cohort"}
            )
        gateway.sink.credit_escrow[self.org] = self.escrow
        gateway.clearing = self

    def view(self):
        account = self.escrow.snapshot()
        return {
            "mode": "provider_escrow",
            **self.status,
            **{
                key: account[key]
                for key in ("funded", "balance", "cumulative", "epoch", "reserved", "stranded", "available")
            },
        }

    def sync(self):
        with self.lock, self.pipeline.ledger.lock:
            return self.advance()

    def advance(self):
        recover_prepared(self.market, self.actor, {"audit_settle"})
        market = self.market.state()
        settled = market["audit_invoices"].get(self.org, UNPAID)
        self.escrow.confirm(settled)
        self.escrow.prune(self.registrar.clock())
        account = self.escrow.snapshot()
        audit = self.pipeline.ledger
        recover_prepared(audit.network, self.auditor, {"disclose", "provider_invoice"}, required=False)
        plan = account["plan"] or self.prepare_plan(audit, account)
        if plan is None:
            if "payouts" in settled:
                self.status["payouts"] = settled["payouts"]
            return None

        invoice = plan["invoice"]
        last = audit.state()["streams"][self.org]["invoice"]
        if last != {key: invoice[key] for key in ("epoch", "cumulative")}:
            now = int(time.time())
            wire = self.pipeline.signer.sign(
                kind="checkpoint",
                audience="audit-payout/" + audit.chain,
                message_id=f"{self.org}.{invoice['epoch']}",
                sequence=0,
                issued_at=now,
                expires_at=now + 90,
                payload=invoice,
            )
            audit.send(self.auditor, "provider_invoice", {**invoice, "attestation": wire.decode("ascii")})
        evidence = certified_invoice(audit, "provider_invoice", invoice)
        result = self.operator.send(self.actor, "audit_settle", evidence)
        self.escrow.confirm(self.market.state()["audit_invoices"][self.org])
        self.status = {"state": "settled", "payouts": invoice["payouts"]}
        return {
            "credits": sum(invoice["payouts"].values()),
            "payouts": invoice["payouts"],
            "height": result["block"]["header"]["height"],
        }

    def prepare_plan(self, audit, account):
        state = audit.state()
        stream = state["streams"][self.org]
        opening = self.registrar.opening()
        if stream["incomplete"] or opening["totals"][fh.T["adjustments"]]:
            self.status = {"state": "audit_hold"}
            return None
        disclosure = stream["disclosure"]
        undistributed = disclosure and disclosure["epoch"] > account["epoch"]
        if undistributed:
            epoch = disclosure["epoch"]
            end = int(disclosure["events"])
            amount = int(disclosure["totals"][fh.T["charge"]])
        else:
            if opening["batches"] != stream["epoch"] or stream["source"] is not None:
                return None
            epoch = stream["epoch"] - 1
            end, amount = opening["next_seq"], opening["totals"][fh.T["charge"]]
        self.status = {"state": "settled" if account["epoch"] >= 0 else "awaiting_cohort"}
        if amount <= account["cumulative"]:
            return None
        payouts, charges, counts = self.provider_charges(account["seq"], end)
        require(sum(payouts.values()) == amount - account["cumulative"], "payout_total_mismatch")
        if min(counts.values()) < state["min_cohort"]:
            self.status = {"state": "awaiting_provider_cohort"}
            return None
        if not undistributed and self.pipeline.disclose() != epoch:
            return None
        invoice = {
            "stream": self.org,
            "epoch": epoch,
            "cumulative": amount,
            "previous": account["cumulative"],
            "payouts": dict(payouts),
        }
        return self.escrow.stage(invoice, end, charges)

    def provider_charges(self, start, end):
        with self.registrar.tx() as db:
            rows = db.execute(
                "SELECT seq,leaf,item FROM journal WHERE seq>=? AND seq<? ORDER BY seq", (start, end)
            ).fetchall()
        require(
            len(rows) == end - start and all(row[1] and row[2] for row in rows), "payout_evidence_expired"
        )
        payouts, counts, charges = Counter(), Counter(), []
        for sequence, leaf, item in rows:
            data, blinding = records.unseal(self.registrar.vault.get(item, purpose="provider_clearing"))
            projection = records.circuit_record(
                data, self.registrar.codes, self.registrar.curve, self.registrar.domain, blinding
            )
            require(
                str(self.registrar.field.leaf(self.registrar.domain, projection, sequence)) == leaf,
                "payout_leaf_mismatch",
            )
            amount = data["charge"]
            if not amount:
                continue
            provider = self.registrar.world.network.sites[data["site"]].owner
            require(
                provider and provider == data["executor"] and data["origin"] == self.org and data["receipt"],
                "payout_provider_mismatch",
            )
            payouts[provider] += amount
            counts[provider] += 1
            charges.append((data["attempt"], amount))
        return payouts, charges, counts
