"""Pure state transitions for budgets, authorization, reservations and settlement."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy

from ..post_quantum.signing import HybridPublicKey, verify_signature
from .market import (
    HOLDING,
    WORKER_USAGE,
    accounting_units,
    check_dispatch,
    credits,
    pick,
    prepare_bid,
    publish_offer,
)
from .protocol import MarketRejected, digest, fields, hex32, ident, integer, require, verify_transaction

DAY = 86_400_000
DEFAULT_PERIOD = 30 * DAY
CHILD = {"org_admin": "department_admin", "department_admin": "team_manager", "team_manager": "employee"}


def initial_state(genesis):
    allocations = genesis["allocations"]
    # Optional and absent in existing genesis documents, so their state roots are unchanged.
    sealed = {"sealed_classes": sorted(genesis["sealed_classes"])} if "sealed_classes" in genesis else {}
    clearing = {}
    if "audit_clearing" in genesis:
        config = genesis["audit_clearing"]
        providers = config.get("provider_escrow") is True
        fields(config, "chain validators provider_escrow" if providers else "chain validators recipient")
        hex32(config["chain"])
        require(
            type(config["validators"]) is dict and set(config["validators"]) == set(allocations)
            and (providers or ident(config["recipient"]) in allocations),
            "invalid_clearing_roster",
        )
        keys = [hex32(key) for key in config["validators"].values()]
        require(len(keys) == len(set(keys)), "invalid_clearing_roster")
        clearing = {"audit_clearing": deepcopy(config), "audit_invoices": {}}
        if providers:
            clearing["audit_escrow"] = {}
    return {
        **sealed,
        **clearing,
        "issued": sum(allocations.values()),
        "period": genesis.get("period_ms", DEFAULT_PERIOD),
        "balances": {
            **{
                row["site"]: 0
                for row in genesis["actors"].values()
                if row["role"] == "provider" and row["org"] not in allocations
            },
            **allocations,
        },
        "actors": deepcopy(genesis["actors"]),
        "accounts": {
            org: {"parent": "", "limit": amount, "daily": amount, "per_request": amount}
            for org, amount in allocations.items()
        },
        "nonces": {},
        "jobs": {},
        "offers": {},
        "disabled": {},
        "revoked": {},
        "approvals": {},
        "restrictions": {},
        "policy": genesis["policy"],
        "policy_changes": 0,
    }


def ancestors(state, account):
    while account:
        yield account
        account = state["accounts"][account]["parent"]


def authorize_amount(state, account, amount, now):
    root, *children = list(ancestors(state, account))[::-1]
    require(state["balances"][root] >= amount, "insufficient_balance")
    lineage = {root, *children}
    monthly = defaultdict(int)
    daily = defaultdict(int)
    period = state["period"]
    for job in state["jobs"].values():
        if job["state"] not in HOLDING and job["state"] != "SETTLED":
            continue
        held = job["state"] in HOLDING
        for ancestor in ancestors(state, job["account"]):
            if ancestor not in lineage:
                continue
            used = job["escrow"] if held else job["cost"]
            if held or now // period == job["window_ms"] // period:
                monthly[ancestor] += used
            if held or now // DAY == job["window_ms"] // DAY:
                daily[ancestor] += used
    for ancestor in lineage:
        params = state["accounts"][ancestor]
        require(amount <= params["per_request"], "request_limit")
        require(monthly[ancestor] + amount <= params["limit"], "period_limit")
        require(daily[ancestor] + amount <= params["daily"], "daily_limit")


def release(state, job, status):
    state["balances"][job["org"]] += job["escrow"]
    job["state"] = status


def expire(state, now):
    for job in state["jobs"].values():
        if job["state"] == "RESERVED" and now >= min(job["expires"], state["offers"][job["site"]]["expires"]):
            release(state, job, "EXPIRED")


def delegate(state, actor, args):
    # An actor that signs with both keys can only enrol actors that do so too.
    hybrid = "pq" in actor
    fields(
        args, "id key pq limit daily per_request tiers" if hybrid else "id key limit daily per_request tiers"
    )
    role = CHILD.get(actor["role"])
    require(role is not None, "delegation_forbidden")
    child = ident(args["id"])
    require(child not in state["actors"] and child not in state["accounts"], "identity_exists")
    key = hex32(args["key"])
    require(all(row["key"] != key for row in state["actors"].values()), "key_already_registered")
    tiers = args["tiers"]
    require(
        type(tiers) is list
        and all(type(t) is str and t in actor["tiers"] for t in tiers)
        and len(tiers) == len(set(tiers))
        and bool(tiers),
        "tier_delegation_forbidden",
    )
    parent = actor["account"]
    params = state["accounts"][parent]
    limit = integer(args["limit"], 1, params["limit"])
    daily = integer(args["daily"], 1, min(params["daily"], limit))
    per_request = integer(args["per_request"], 1, min(params["per_request"], daily))
    state["accounts"][child] = {
        "parent": parent,
        "limit": limit,
        "daily": daily,
        "per_request": per_request,
    }
    state["actors"][child] = {"role": role, "org": actor["org"], "key": key, "tiers": tiers, "account": child}
    if hybrid:
        state["actors"][child]["pq"] = hex32(args["pq"])


def restrict(state, world, actor, args):
    fields(args, "class relation")
    require(actor["role"] == "org_admin", "policy_admin_required")
    require(
        args["class"] in world.policy.data_classes
        and args["relation"] in {"eigen", "federatie", "onderzoek", "commercieel"},
        "invalid_restriction",
    )
    rules = state["restrictions"].setdefault(actor["org"], {}).setdefault(args["class"], {})
    require(args["relation"] not in rules, "restriction_exists")
    rules[args["relation"]] = True
    state["policy_changes"] += 1
    state["policy"] = digest({"previous": state["policy"], "restrictions": state["restrictions"]})
    for job in state["jobs"].values():
        if job["state"] == "RESERVED":
            release(state, job, "CANCELLED")


def revoke(state, actor, args):
    fields(args, "participant")
    target = ident(args["participant"])
    record = state["actors"].get(target)
    require(
        record
        and record["org"] == actor["org"]
        and target not in state["revoked"]
        and record["role"] != "org_admin",
        "revocation_forbidden",
    )
    own_account = actor.get("account")
    descendant = record.get("account") and own_account in ancestors(state, record["account"])
    provider = actor["role"] == "org_admin" and record["role"] == "provider"
    require(own_account and (descendant or provider), "revocation_forbidden")
    state["revoked"][target] = True
    if provider:
        state["disabled"][record["site"]] = True
    for job in state["jobs"].values():
        if job["state"] != "RESERVED":
            continue
        if target in ancestors(state, job["account"]) or provider and job["site"] == record["site"]:
            release(state, job, "CANCELLED")


def govern(state, actor, args):
    fields(args, "proposal org amount")
    require(actor["role"] == "org_admin", "governance_vote_forbidden")
    proposal = ident(args["proposal"])
    org = ident(args["org"])
    require(org in state["accounts"] and not state["accounts"][org]["parent"], "invalid_organization")
    amount = integer(args["amount"], 1, MAX_ISSUE)
    record = state["approvals"].setdefault(proposal, {"org": org, "amount": amount, "voters": []})
    require(record["org"] == org and record["amount"] == amount, "proposal_mismatch")
    require(len(record["voters"]) < 3 and actor["org"] not in record["voters"], "duplicate_approval")
    record["voters"].append(actor["org"])
    if len(record["voters"]) == 3:
        state["issued"] += amount
        state["balances"][org] += amount
        state["accounts"][org]["limit"] += amount


MAX_ISSUE = 100_000


def apply(state, world, chain, signed, now):
    """Apply to an unpublished working copy. A failed operation discards that copy."""
    fields(signed, "actor nonce kind payload signature")
    name = ident(signed["actor"])
    actor = state["actors"].get(name)
    account = actor.get("account") if actor else None
    require(
        actor
        and name not in state["revoked"]
        and not (account and any(a in state["revoked"] for a in ancestors(state, account))),
        "actor_revoked",
    )
    body = {key: value for key, value in signed.items() if key != "signature"}
    verify_transaction(actor, chain, body, signed["signature"])
    nonce = integer(body["nonce"], 1)
    require(nonce == state["nonces"].get(name, 0) + 1, "invalid_nonce")
    kind, args = body["kind"], body["payload"]
    require(type(kind) is str, "unsupported_transaction")
    if kind == "delegate":
        delegate(state, actor, args)
    elif kind == "offer":
        publish_offer(state, world, actor, args, now)
    elif kind == "restrict":
        restrict(state, world, actor, args)
    elif kind == "revoke":
        revoke(state, actor, args)
    elif kind == "issue_vote":
        govern(state, actor, args)
    elif kind == "bid":
        require("audit_clearing" not in state, "audit_clearing_requires_cohort")
        require(actor["role"] == "employee", "bid_forbidden")
        # A class sealed to the confidential-audit profile never becomes a per-job transaction.
        require(
            type(args) is not dict or args.get("class") not in state.get("sealed_classes", ()),
            "confidential_profile_requires_audit_path",
        )
        demand = prepare_bid(state, world, actor, args, now)
        selection = pick(state, world, demand, now)
        if selection["state"] == "RESERVED":
            authorize_amount(state, account, selection["escrow"], now)
            state["balances"][actor["org"]] -= selection["escrow"]
        state["jobs"][demand["job"]] = {
            **demand,
            **selection,
            "account": account,
            "window_ms": now,
            "window": now // (world.policy.fair_share.window_seconds * 1000),
        }
    elif kind == "audit_fund":
        fund_audit_escrow(state, actor, args)
    elif kind == "audit_settle":
        settle_audit_invoice(state, actor, args)
    elif kind in {"dispatch", "cancel", "settle", "dispute", "confirm_refund", "resolve"}:
        job_operation(state, world, chain, actor, kind, args, now)
    else:
        raise MarketRejected("unsupported_transaction")
    state["nonces"][name] = nonce
    held = sum(job["escrow"] for job in state["jobs"].values() if job["state"] in HOLDING)
    held += sum(pool["remaining"] for pool in state.get("audit_escrow", {}).values())
    require(
        all(value >= 0 for value in state["balances"].values())
        and sum(state["balances"].values()) + held == state["issued"],
        "credit_conservation",
    )


def fund_audit_escrow(state, actor, args):
    fields(args, "amount allocator")
    require("audit_escrow" in state and actor["role"] == "org_admin", "escrow_funding_forbidden")
    org, amount = actor["org"], integer(args["amount"], 1)
    require(org not in state["audit_escrow"], "escrow_already_funded")
    require(state["balances"][org] >= amount, "insufficient_balance")
    state["balances"][org] -= amount
    state["audit_escrow"][org] = {
        "funded": amount, "remaining": amount, "allocator": hex32(args["allocator"]),
    }


def settle_audit_invoice(state, actor, args):
    """Debit a certified cumulative audit invoice once against existing market balances."""
    from .chain import AUDIT_VERSION, includes_transaction, verify_header

    config = state.get("audit_clearing")
    require(config is not None, "unsupported_transaction")
    fields(args, "header votes inclusion")
    fields(args["inclusion"], "index transaction siblings")
    verify_header(config["validators"], config["chain"], AUDIT_VERSION, args["header"], args["votes"])
    require(includes_transaction(args["header"], args["inclusion"]), "invoice_inclusion_failed")
    invoice = args["inclusion"]["transaction"]
    providers = config.get("provider_escrow") is True
    expected_kind = "provider_invoice" if providers else "credit_invoice"
    require(invoice["kind"] == expected_kind, "wrong_invoice_transaction")
    data = invoice["payload"]
    invoice_fields = "stream epoch cumulative"
    if providers:
        invoice_fields += " previous payouts attestation"
    fields(data, invoice_fields)
    payer = ident(data["stream"])
    require(actor["role"] == "org_admin" and actor["org"] == payer, "invoice_settlement_forbidden")
    previous = state["audit_invoices"].get(payer, {"epoch": -1, "cumulative": 0})
    epoch, cumulative = integer(data["epoch"]), integer(data["cumulative"], 1)
    require(epoch > previous["epoch"] and cumulative > previous["cumulative"], "invoice_already_settled")
    credits_due = cumulative - previous["cumulative"]
    if providers:
        require(data["previous"] == previous["cumulative"], "invoice_predecessor_mismatch")
        payouts = data["payouts"]
        require(type(payouts) is dict and payouts and payouts.keys() <= config["validators"].keys(),
                "invalid_provider_payouts")
        require(sum(integer(value, 1) for value in payouts.values()) == credits_due, "payout_total_mismatch")
        pool = state["audit_escrow"].get(payer)
        require(pool and pool["remaining"] >= credits_due, "insufficient_escrow")
        pool["remaining"] -= credits_due
        for recipient, amount in payouts.items():
            state["balances"][recipient] += amount
    else:
        recipient = config["recipient"]
        require(payer != recipient, "invoice_settlement_forbidden")
        require(state["balances"][payer] >= credits_due, "insufficient_balance")
        state["balances"][payer] -= credits_due
        state["balances"][recipient] += credits_due
    state["audit_invoices"][payer] = {
        "epoch": epoch, "cumulative": cumulative,
        **({"payouts": data["payouts"]} if providers else {}),
    }


def settlement_claim(job, usage):
    return {
        "organization": job["org"],
        "provider": job["site"],
        "reservation": job["job"],
        "model": job["model_id"],
        "policy": job["policy"],
        "status": "completed",
        "unit_price": job["unit_price"],
        "cost": credits(usage["units"], job["unit_price"]),
        "usage": usage,
    }


def verify_settlement(actor, chain, job, usage, wire, now):
    org = actor["org"]
    key = actor.get("receipt_key")
    require(key and type(wire) is str and len(wire) <= 8192, "hybrid_receipt_required")
    public = HybridPublicKey(org, bytes.fromhex(key["ed25519"]), bytes.fromhex(key["mldsa65"]))
    try:
        envelope = verify_signature(
            wire.encode("ascii"),
            public,
            expected_kind="inference_receipt",
            expected_issuer=org,
            expected_audience="market/" + chain,
        )
    except ValueError:
        raise MarketRejected("invalid_hybrid_receipt") from None
    require(
        envelope["message_id"] == job["job"]
        and envelope["sequence"] == 0
        and envelope["issued_at"] <= now // 1000 < envelope["expires_at"]
        and envelope["payload"] == settlement_claim(job, usage),
        "invalid_receipt_binding",
    )


def job_operation(state, world, chain, actor, kind, data, now):
    required = {
        "settle": "job attempt units input_tokens output_tokens source native_receipt wire",
        "resolve": "job action reference",
        "confirm_refund": "job reference",
    }
    fields(data, required.get(kind, "job"))
    job = state["jobs"].get(ident(data["job"]))
    require(job, "unknown_job")
    if kind in {"confirm_refund", "resolve"}:
        reconcile(state, actor, kind, job, data)
        return
    if kind == "settle":
        require(actor["role"] == "provider" and actor["site"] == job.get("site"), "settlement_forbidden")
        require(job["state"] == "DISPATCHED", "invalid_settlement_state")
        ident(data["attempt"])
        require(data["attempt"] == job["job"], "wrong_attempt")
        hex32(data["native_receipt"])
        source = actor.get("execution_profile", "mock_token_estimate")
        require(source in {"mock_token_estimate", WORKER_USAGE} and data["source"] == source,
                "unsupported_usage_source")
        estimated_in = integer(data["input_tokens"], 1, job["input"])
        estimated_out = integer(data["output_tokens"], 0, job["output"])
        model = world.network.models[job["model_id"]]
        actual = accounting_units(model, estimated_in, estimated_out)
        require(integer(data["units"], 1, job["work"]) == actual, "incorrect_usage_charge")
        usage = {key: value for key, value in data.items() if key != "wire"}
        verify_settlement(actor, chain, job, usage, data["wire"], now)
        cost = credits(actual, job["unit_price"])
        recipient = actor["org"] if actor["org"] in state["balances"] else actor["site"]
        state["balances"][recipient] += cost
        state["balances"][job["org"]] += job["escrow"] - cost
        job.update(state="SETTLED", cost=cost, actual=actual, receipt=usage)
        return
    require(actor["role"] == "employee" and actor["account"] == job["account"], "job_forbidden")
    if kind == "dispatch":
        require(job["state"] == "RESERVED", "invalid_dispatch_state")
        check_dispatch(state, world, job, now)
        job["state"] = "DISPATCHED"
    elif kind == "cancel":
        require(job["state"] == "RESERVED", "invalid_cancel_state")
        release(state, job, "CANCELLED")
    else:
        require(job["state"] == "DISPATCHED", "invalid_dispute_state")
        job["state"] = "DISPUTED"


def reconcile(state, actor, kind, job, data):
    require(job["state"] == "DISPUTED", "invalid_dispute_state")
    reference = ident(data["reference"])
    if kind == "confirm_refund":
        require(actor["role"] == "provider" and actor["site"] == job["site"], "reconciliation_forbidden")
        require("refund_approval" not in job, "refund_already_approved")
        job["refund_approval"] = reference
        return
    require(actor["role"] == "org_admin" and actor["org"] == job["org"], "reconciliation_forbidden")
    require(data["action"] in ("settle", "refund"), "invalid_reconciliation")
    if data["action"] == "refund":
        require(job.get("refund_approval") == reference, "matching_provider_refund_confirmation_required")
        release(state, job, "REFUNDED")
    else:
        job["state"] = "DISPATCHED"
        job.pop("refund_approval", None)
    job["reconciliation"] = {"reference": reference, "action": data["action"]}
