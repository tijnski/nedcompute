"""Settle a proof-backed audit cohort through the existing compute-credit market."""

from __future__ import annotations

from ..confidential_audit.fieldhash import T
from ..onchain_market.chain import proof
from ..onchain_market.demo import Operator, provision
from ..onchain_market.protocol import digest, require


def market_for_audit(world, audit_genesis, recipient=None, *, provider_escrow=False, **options):
    require(audit_genesis.get("credit_invoices") is True, "audit_invoices_disabled")
    require(bool(audit_genesis.get("provider_payouts")) == provider_escrow, "clearing_profile_mismatch")
    require(provider_escrow or recipient in world.network.organisations, "unknown_clearing_organisation")
    # The market ledger pins the audit chain's Ed25519 roster and checks its certificates with
    # it. An audit chain with hybrid votes needs its post-quantum roster pinned too, which this
    # clearing profile does not do yet; it is refused here instead of failing at settlement.
    require("validators_pq" not in audit_genesis, "clearing_requires_classical_audit_votes")
    genesis, keys, validators = provision(world, **options)
    genesis["audit_clearing"] = {
        "chain": digest(audit_genesis),
        "validators": audit_genesis["validators"],
        **({"provider_escrow": True} if provider_escrow else {"recipient": recipient}),
    }
    return genesis, keys, validators


def recover_prepared(network, actor, kinds, *, required=True):
    """Complete an unchanged proposal when interrupted between preparation and commit."""
    network.synchronize()
    for node in network.nodes:
        pending = network.call(node, "pending")
        if not pending:
            continue
        transactions = pending["transactions"]
        owned = (
            len(transactions) == 1 and transactions[0]["kind"] in kinds and transactions[0]["actor"] == actor
        )
        require(owned or not required, "clearing_pending_other_operation")
        if owned:
            network.finalize(transactions)
        return


def certified_invoice(client, kind, claim):
    network = client.network
    node = network.synchronize()
    for record in reversed(network.call(node, "history", 0)):
        block = record["block"]
        for index, tx in enumerate(block["transactions"]):
            if tx["kind"] == kind and all(tx["payload"].get(key) == value for key, value in claim.items()):
                return {"header": block["header"], "votes": record["votes"], "inclusion": proof(block, index)}
    require(False, "certified_invoice_missing")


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
        recover_prepared(self.market, actor, {"audit_settle"})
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
            evidence = certified_invoice(audit, "credit_invoice", {"stream": self.org, **last})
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

    def view(self):
        return self.status
