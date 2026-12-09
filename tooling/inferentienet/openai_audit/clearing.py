"""Settle a proof-backed audit cohort through the existing compute-credit market."""

from __future__ import annotations

from ..confidential_audit.fieldhash import T
from ..onchain_market.chain import proof
from ..onchain_market.demo import Operator, provision
from ..onchain_market.protocol import digest, require


def market_for_audit(world, audit_genesis, recipient, **options):
    require(audit_genesis.get("credit_invoices") is True, "audit_invoices_disabled")
    require(recipient in world.network.organisations, "unknown_clearing_organisation")
    genesis, keys, validators = provision(world, **options)
    genesis["audit_clearing"] = {
        "chain": digest(audit_genesis),
        "validators": audit_genesis["validators"],
        "recipient": recipient,
    }
    return genesis, keys, validators


class CreditClearing:
    def __init__(self, pipeline, market, keys):
        require(market.genesis["audit_clearing"]["chain"] == pipeline.ledger.chain, "wrong_clearing_chain")
        self.org = pipeline.org
        self.recipient = market.genesis["audit_clearing"]["recipient"]
        require(self.org != self.recipient, "clearing_recipient_is_payer")
        self.pipeline, self.market, self.operator = pipeline, market, Operator(market, keys)
        self.status = {"recipient": self.recipient, "state": "awaiting_cohort"}

    def sync(self):
        """One operator-authorized disclosure and transfer pass. Commit state controls retries."""
        actor = f"admin-{self.org}"
        self.market.synchronize()
        for node in self.market.nodes:
            pending = self.market.call(node, "pending")
            if pending:
                transactions = pending["transactions"]
                require(
                    len(transactions) == 1
                    and transactions[0]["kind"] == "audit_settle"
                    and transactions[0]["actor"] == actor,
                    "clearing_pending_other_operation",
                )
                self.market.finalize(transactions)
                break
        audit = self.pipeline.ledger
        with audit.lock:
            stream = audit.state()["streams"][self.org]
            adjusted = self.pipeline.registrar.opening()["totals"][T["adjustments"]] > 0
            hold = "audit_gap" if stream["incomplete"] else "audit_adjustment" if adjusted else None
            if hold is None:
                self.pipeline.disclose()
                stream = audit.state()["streams"][self.org]
            last = stream["invoice"]
            disclosure = stream["disclosure"]
            if (
                disclosure
                and disclosure["epoch"] == stream["epoch"] - 1
                and hold is None
                and int(disclosure["totals"][T["adjustments"]]) == 0
            ):
                amount = int(disclosure["totals"][T["charge"]])
                if amount > (last["cumulative"] if last else 0):
                    invoice = {"stream": self.org, "epoch": disclosure["epoch"], "cumulative": amount}
                    audit.send(f"auditor-{self.org}", "credit_invoice", invoice)
                    last = audit.state()["streams"][self.org]["invoice"]
            market = self.market.state()
            settled = market["audit_invoices"].get(self.org, {"epoch": -1, "cumulative": 0})
            self.status = {
                "recipient": self.recipient,
                "balance": market["balances"][self.org],
                "cumulative": settled["cumulative"],
                "epoch": settled["epoch"],
                "state": "settled" if settled["epoch"] >= 0 else "awaiting_cohort",
                **({"audit_hold": hold} if hold else {}),
            }
            if last is None or last["epoch"] <= settled["epoch"]:
                return None
            evidence = self.certified_invoice(last)
        record = self.operator.send(actor, "audit_settle", evidence)
        updated = self.market.state()
        self.status = {
            "recipient": self.recipient,
            "balance": updated["balances"][self.org],
            "cumulative": last["cumulative"],
            "epoch": last["epoch"],
            "state": "settled",
            **({"audit_hold": hold} if hold else {}),
        }
        return {
            "credits": last["cumulative"] - settled["cumulative"],
            "height": record["block"]["header"]["height"],
        }

    def certified_invoice(self, invoice):
        network = self.pipeline.ledger.network
        node = network.synchronize()
        for record in reversed(network.call(node, "history", 0)):
            block = record["block"]
            for index, tx in enumerate(block["transactions"]):
                if tx["kind"] == "credit_invoice" and tx["payload"] == {"stream": self.org, **invoice}:
                    return {
                        "header": block["header"],
                        "votes": record["votes"],
                        "inclusion": proof(block, index),
                    }
        require(False, "certified_invoice_missing")
