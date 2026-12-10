"""Pure, replayable transitions for hierarchical holds and provider settlement."""

import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from fractions import Fraction

from ..onchain_market import state as legacy
from ..onchain_market.market import accounting_units
from ..onchain_market.protocol import (
    MarketRejected,
    canonical,
    digest,
    fields,
    hex32,
    ident,
    integer,
    read_json,
    require,
    verify_transaction,
)
from ..post_quantum.signing import HybridPublicKey, verify_signature
from ..router import Request, resolve_model_class
from .allocation import HOLDING, LIVE, allocate, ceil_ratio, eligible, service_time
from .policy import (
    ARCHIVE_BLOCKS,
    MAX_BASE,
    MAX_BID,
    MAX_CREDITS,
    MAX_JOBS,
    MAX_WORK,
    POLICY,
    SERVICES,
    TARIFF,
    charge,
)

TERMINAL = {"SETTLED", "EXPIRED", "CANCELLED", "REFUNDED"}
OPERATIONS = {"dispatch", "cancel", "settle", "dispute", "confirm_refund", "resolve"}

MAX_ACTORS = 1024
MAX_LEDGER_BYTES = 4 * 1024 * 1024

# How the usage of a settlement was established. The estimate is the mock runtime's: a
# quarter of the request's bytes in, a quarter of the answer's bytes out. The measured
# count is the one an enrolled meter read from its engine and signed for.
ESTIMATED = "mock_token_estimate"
METERED = "worker_metered_v1"
METER_ISSUER = re.compile(r"meter-[a-z0-9][a-z0-9-]{0,31}\Z")
MAX_METERS = 4  # a public record is about 4 KiB and the genesis has to stay a signable 64 KiB
MAX_METERED_INPUT = 32_000  # an engine counts more tokens than the estimate; the work bound decides
PROMPT_DOMAIN = b"NEDcompute/meter/prompt/v1\0"
METER_SKEW_MS = 5_000
# Where an executing backend leaves the receipt of its meter, next to its other measurements.
METER_RECEIPT = "meter_receipt"


def encode_storage(value):
    # The 64 KiB signature-envelope limit protects wire frames. A certified
    # state or a block containing many such frames is not a signature envelope.
    return canonical(value, max_bytes=MAX_LEDGER_BYTES)


def prompt_commitment(messages):
    """What a request asks: the bid commits to it, and a meter signs for it.

    ``netcompute/meter.py`` computes the same digest on the engine's host, where this
    module is not available; a test holds the two together.
    """
    raw = json.dumps({"messages": messages}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(PROMPT_DOMAIN + raw.encode("ascii")).hexdigest()


def meter_key(issuer, row):
    try:
        return HybridPublicKey(issuer, bytes.fromhex(row["ed25519"]), bytes.fromhex(row["mldsa65"]))
    except (ValueError, TypeError):
        raise MarketRejected("invalid_meter_key") from None


def meter_roster(genesis):
    """The meters a genesis enrolls: who may sign measured usage, and for which sites.

    A meter is the signing service next to an inference engine. Its key is generated and
    kept on the engine's host; only this public record is enrolled.
    """
    roster = genesis["meters"]
    sites = {row["site"] for row in genesis["actors"].values() if row["role"] == "provider"}
    require(type(roster) is dict and 1 <= len(roster) <= MAX_METERS, "invalid_meter_roster")
    for issuer, row in roster.items():
        require(type(issuer) is str and METER_ISSUER.fullmatch(issuer) is not None, "invalid_meter_roster")
        fields(row, "ed25519 mldsa65 model gpu sites")
        meter_key(issuer, row)
        require(
            all(type(row[key]) is str and 1 <= len(row[key]) <= 64 for key in ("model", "gpu"))
            and type(row["sites"]) is list
            and bool(row["sites"])
            and all(type(site) is str for site in row["sites"])
            and row["sites"] == sorted(set(row["sites"]))
            and set(row["sites"]) <= sites,
            "invalid_meter_roster",
        )
    return deepcopy(roster)


def initial_state(genesis):
    require(genesis["policy"] == POLICY, "unsupported_policy")
    require(
        "blob_ledger" not in genesis
        and "audit_clearing" not in genesis
        and not any("execution_profile" in row for row in genesis["actors"].values()),
        "incompatible_market_profile",
    )
    require(
        set(genesis.get("sealed_classes", [])) <= {"bijzonder", "vertrouwelijk", "intern", "openbaar"},
        "invalid_sealed_classes",
    )
    require(len(genesis["actors"]) <= MAX_ACTORS, "actor_roster_full")
    integer(genesis["period_ms"], 60_000, 366 * legacy.DAY)
    for amount in genesis["allocations"].values():
        integer(amount, 1, MAX_CREDITS)
    integer(sum(genesis["allocations"].values()), 1, MAX_CREDITS)
    # Optional and absent in a genesis without meters, so that its state roots are unchanged.
    meters = {"meters": meter_roster(genesis)} if "meters" in genesis else {}
    return {
        **legacy.initial_state(genesis),
        **meters,
        "height": 0,
        "time_ms": genesis["time_ms"],
        "logical_seq": {},
        "spent": {},
        "served": {},
        "served_window": -1,
        "archive": {"count": 0, "root": digest([])},
        "last_clearing": {},
        "totals": {"settled": 0, "credits": 0, "expired": 0},
    }


def held(job):
    return job["pending_hold"] if job["state"] == "PENDING" else job["escrow"]


def budget(state, account, now):
    lineage = list(legacy.ancestors(state, account))
    pending, reserved = Counter(), Counter()
    for item in state["jobs"].values():
        if item["state"] in LIVE:
            ledger = pending if item["state"] == "PENDING" else reserved
            for ancestor in legacy.ancestors(state, item["account"]):
                ledger[ancestor] += held(item)
    limits = []
    for ancestor in lineage:
        cap = state["accounts"][ancestor]
        spent = state["spent"].get(ancestor, {})
        month = spent.get("period_used", 0) if spent.get("period") == now // state["period"] else 0
        day = spent.get("day_used", 0) if spent.get("day") == now // legacy.DAY else 0
        commitments = pending[ancestor] + reserved[ancestor]
        limits.append(min(cap["limit"] - month - commitments, cap["daily"] - day - commitments))
    own = state["spent"].get(account, {})
    remaining = max(0, min(state["balances"][lineage[-1]], *limits))
    per_request = min(state["accounts"][ancestor]["per_request"] for ancestor in lineage)
    return {
        "allocation": state["accounts"][account]["limit"],
        "per_request": per_request,
        "pending": pending[account],
        "reserved": reserved[account],
        "used": own.get("period_used", 0) if own.get("period") == now // state["period"] else 0,
        "spendable": min(per_request, remaining),
        "remaining_spendable": remaining,
        "period_ms": state["period"],
        "period_end_ms": (now // state["period"] + 1) * state["period"],
    }


def record_spend(state, job, actual, cost, now):
    for ancestor in legacy.ancestors(state, job["account"]):
        usage = state["spent"].setdefault(ancestor, {})
        for window, size in (("day", legacy.DAY), ("period", state["period"])):
            index = now // size
            key = window + "_used"
            usage[key] = (usage.get(key, 0) if usage.get(window) == index else 0) + cost
            usage[window] = index
    recipients = state["served"].setdefault(job["site"], {})
    recipients[job["org"]] = recipients.get(job["org"], 0) + actual
    state["totals"]["settled"] += 1
    state["totals"]["credits"] += cost


def conserve(state):
    require(all(v >= 0 for v in state["balances"].values()), "negative_balance")
    committed = sum(held(job) for job in state["jobs"].values() if job["state"] in LIVE)
    require(sum(state["balances"].values()) + committed == state["issued"], "credit_conservation")
    for v in state["totals"].values():
        integer(v)


def release(state, job, reason, now):
    state["balances"][job["org"]] += held(job)
    job.update(state=reason, terminal_height=state["height"] + 1, terminal_ms=now)
    if reason == "EXPIRED":
        state["totals"]["expired"] += 1


def expire(state, now):
    for job in state["jobs"].values():
        status = job["state"]
        if status == "PENDING" and now >= job["expires"]:
            release(state, job, "EXPIRED", now)
        elif status == "RESERVED" and now >= min(job["expires"], state["offers"][job["site"]]["expires"]):
            release(state, job, "EXPIRED", now)
        elif status == "DISPATCHED" and now >= job["expires"]:
            job.update(state="UNKNOWN", uncertainty_ms=now)
    for name in sorted(state["jobs"]):
        job = state["jobs"][name]
        if job["state"] in TERMINAL and state["height"] + 1 - job["terminal_height"] > ARCHIVE_BLOCKS:
            archive = state["archive"]
            archive.update(root=digest([archive["root"], job]), count=archive["count"] + 1)
            del state["jobs"][name]


def offer(state, world, actor, args, now):
    fields(
        args,
        "site version models classes capacity concurrency service_rate base_price start expires"
        " local critical external status measurement_source",
    )
    site = world.network.sites.get(ident(args["site"]))
    require(site and actor["role"] == "provider" and actor["site"] == site.id, "offer_forbidden")
    require(site.id not in state["disabled"], "provider_revoked")
    current = state["offers"].get(site.id, {})
    require(integer(args["version"], 1) == current.get("version", 0) + 1, "offer_version")
    require(args["status"] in ("available", "unavailable"), "offer_status")
    # Only the qualified secure government mock execution adapter is enrolled in P0.
    require(site.owner is not None and actor.get("receipt_key"), "provider_adapter_unqualified")
    require(args["measurement_source"] == "configured_mock", "unqualified_measurement_source")
    for key, allowed in (("models", site.models), ("classes", world.policy.data_classes)):
        values = args[key]
        require(
            type(values) is list
            and bool(values)
            and all(type(value) is str and value in allowed for value in values)
            and values == sorted(set(values)),
            "invalid_offer_scope",
        )
    capacity = integer(args["capacity"], 1, MAX_WORK)
    integer(args["concurrency"], 1, MAX_JOBS)
    integer(args["base_price"], 1, MAX_BASE)
    integer(args["service_rate"], 1, 100_000_000)
    start = integer(args["start"], max(0, now - 60_000), now + 60_000)
    integer(args["expires"], max(start, now) + 1, start + 3_600_000)
    for value, floor in (
        ("local", world.policy.fair_share.local_reserve_share),
        ("critical", world.policy.fair_share.critical_reserve_share),
    ):
        minimum = Fraction(str(floor)) * capacity
        integer(args[value], ceil_ratio(minimum.numerator, minimum.denominator), capacity)
    external = Fraction(str(site.max_external_share)) * capacity
    integer(args["external"], 0, min(capacity - args["local"], int(external)))
    active = [job for job in state["jobs"].values() if job.get("site") == site.id and job["state"] in HOLDING]
    # Renew or pause a provider without erasing any execution liability. An
    # unavailable offer cancels only pre-dispatch reservations.
    require(
        not active
        or not any(
            args[key] != current[key] for key in args if key not in {"version", "start", "expires", "status"}
        ),
        "offer_change_requires_draining",
    )
    require(not active or start <= now, "active_offer_cannot_be_future")
    if args["status"] == "unavailable":
        for job in active:
            if job["state"] == "RESERVED":
                release(state, job, "CANCELLED", now)
    state["offers"][site.id] = dict(args)


def job_identity(account, sequence):
    return digest([account, sequence])


def bid(state, world, actor, args, now):
    # A bid may commit to its request, so that a meter's receipt can be held against it.
    committed = type(args) is dict and "prompt" in args
    fields(
        args,
        "job sequence submission class priority allowed_tiers task model input output"
        " max_bid max_spend expires policy" + (" prompt" if committed else ""),
    )
    if committed:
        hex32(args["prompt"])
    require(actor["role"] == "employee", "bid_forbidden")
    account = actor["account"]
    sequence = integer(args["sequence"], 1)
    require(sequence == state["logical_seq"].get(account, 0) + 1, "invalid_logical_sequence")
    require(args["job"] == job_identity(account, sequence), "invalid_job_identity")
    require(sum(job["state"] in LIVE for job in state["jobs"].values()) < MAX_JOBS, "market_queue_full")
    hex32(args["submission"])
    permitted = args["allowed_tiers"]
    require(
        type(permitted) is list
        and bool(permitted)
        and all(type(tier) is str and tier in SERVICES and tier in actor["tiers"] for tier in permitted)
        and permitted == sorted(set(permitted)),
        "tier_forbidden",
    )
    tier = args["priority"]
    require(type(tier) is str and (tier == "automatic" or tier in permitted), "tier_forbidden")
    require(args["class"] in world.policy.data_classes, "invalid_classification")
    require(args["class"] not in state.get("sealed_classes", ()), "confidential_profile_requires_audit_path")
    require(any(rule.task == args["task"] for rule in world.policy.task_models), "invalid_task")
    require(args["policy"] == state["policy"], "policy_changed")
    inputs = integer(args["input"], 1, 4000)
    outputs = integer(args["output"], 1, 256)
    integer(args["max_bid"], 1, MAX_BID)
    maximum = integer(args["max_spend"], 1, MAX_CREDITS)
    integer(args["expires"], now + 1, now + SERVICES["batch" if tier == "automatic" else tier].objective_ms)
    request = Request(actor["org"], "interactief", args["class"], args["task"], inputs, outputs)
    profile, _ = resolve_model_class(request, world)
    model = args["model"]
    reference = world.network.default_model(profile)
    require(
        model == "auto"
        or (model in world.network.models and world.network.models[model].model_class == profile),
        "incompatible_model",
    )
    require(maximum <= budget(state, account, now)["spendable"], "budget_limit")
    state["balances"][actor["org"]] -= maximum
    state["jobs"][args["job"]] = {
        **args,
        "model": profile,
        "model_pin": model,
        "org": actor["org"],
        "account": account,
        "requested": tier,
        "tier": tier if tier != "automatic" else None,
        "reference_work": accounting_units(reference, inputs, outputs),
        "submitted_height": state["height"] + 1,
        "submitted_ms": now,
        "state": "PENDING",
        "pending_hold": maximum,
        "reason": "waiting_for_clearing",
    }
    state["logical_seq"][account] = sequence


def receipt_claim(job, usage):
    return {
        "organization": job["org"],
        "provider": job["site"],
        "reservation": job["job"],
        "model": job["model_id"],
        "policy": job["policy"],
        "tariff": TARIFF,
        "status": "completed",
        "unit_price": job["unit_price"],
        "cost": charge(usage["units"], job["unit_price"]),
        "usage": usage,
    }


def metered(state, chain, job, wire, now):
    """The measured tokens of a dispatched job, from the receipt of a meter enrolled for its site.

    The receipt is bound to this ledger (its audience), to this job (the first 128 bits of
    the job identity, which is the reference the executing runtime sees), to the request the
    employee's signed bid committed to, and to the meter's model. A job whose bid committed
    to nothing cannot be settled on a measured count. Every check here only gets easier as
    ``now`` advances, so a receipt that passes when the provider prepares its settlement also
    passes in the block that carries it.
    """
    require(type(wire) is str and wire.isascii() and len(wire) <= 8192, "meter_receipt_required")
    try:
        issuer = read_json(wire)["issuer"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise MarketRejected("invalid_meter_receipt") from None
    row = state.get("meters", {}).get(issuer) if type(issuer) is str else None
    require(row is not None and job["site"] in row["sites"], "meter_not_enrolled")
    try:
        sealed = verify_signature(
            wire.encode("ascii"),
            meter_key(issuer, row),
            expected_kind="inference_receipt",
            expected_issuer=issuer,
            expected_audience="meter/" + chain,
        )
    except ValueError:
        raise MarketRejected("invalid_meter_receipt") from None
    claim = sealed["payload"]
    fields(claim, "job model input_tokens output_tokens prompt result started_ms finished_ms")
    require(
        sealed["message_id"] == claim["job"] == job["job"][:32]
        and sealed["sequence"] == 0
        and claim["model"] == row["model"]
        and sealed["issued_at"] * 1000 <= now + METER_SKEW_MS,
        "invalid_meter_binding",
    )
    hex32(claim["prompt"])
    hex32(claim["result"])
    # The meter ran the request this job was bid for, not another one under its name.
    require(claim["prompt"] == job.get("prompt"), "invalid_meter_binding")
    # Measured after the dispatch was certified, and not in the future.
    started = integer(claim["started_ms"], max(0, job["dispatched_ms"] - METER_SKEW_MS), now + METER_SKEW_MS)
    integer(claim["finished_ms"], started, now + METER_SKEW_MS)
    inputs = integer(claim["input_tokens"], 1, MAX_METERED_INPUT)
    outputs = integer(claim["output_tokens"], 0, job["output"])
    return inputs, outputs


def meter_digest(wire):
    return hashlib.sha256(wire.encode("ascii")).hexdigest()


def settle(state, world, chain, actor, job, data, now):
    require(actor["role"] == "provider" and actor["site"] == job.get("site"), "settlement_forbidden")
    require(job["state"] in {"DISPATCHED", "UNKNOWN", "DISPUTED"}, "invalid_settlement_state")
    require(data["attempt"] == job["job"], "wrong_attempt")
    hex32(data["native_receipt"])
    require(data["source"] in (ESTIMATED, METERED), "unsupported_usage_source")
    if data["source"] == METERED:
        # The meter's count, not the estimate. It may exceed the estimated input of the
        # reservation; the reserved work below still bounds what can be charged.
        inputs, outputs = metered(state, chain, job, data["meter_wire"], now)
        require(data["meter"] == meter_digest(data["meter_wire"]), "invalid_meter_binding")
        # Exactly the meter's integers: nothing that merely compares equal to them.
        integer(data["input_tokens"], inputs, inputs)
        integer(data["output_tokens"], outputs, outputs)
    else:
        inputs = integer(data["input_tokens"], 1, job["input"])
        outputs = integer(data["output_tokens"], 0, job["output"])
    admitted = integer(data["admitted_ms"], job["dispatched_ms"], now)
    started = integer(data["started_ms"], admitted, now)
    completed = integer(data["completed_ms"], started, now)
    integer(data["receipt_observed_ms"], completed, now)
    actual = accounting_units(world.network.models[job["model_id"]], inputs, outputs)
    require(integer(data["units"], 1, job["work"]) == actual, "incorrect_usage_charge")
    key = actor.get("receipt_key")
    wire = data["wire"]
    require(key and type(wire) is str and len(wire) <= 8192, "hybrid_receipt_required")
    org = actor["org"]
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
    # The meter's receipt travels with the transaction; the job keeps its digest, which the
    # provider's own receipt signs for as part of the usage.
    usage = {key: value for key, value in data.items() if key not in ("wire", "meter_wire")}
    require(
        envelope["message_id"] == job["job"]
        and envelope["sequence"] == 0
        and envelope["issued_at"] <= now // 1000 < envelope["expires_at"]
        and envelope["payload"] == receipt_claim(job, usage),
        "invalid_receipt_binding",
    )
    cost = charge(actual, job["unit_price"])
    state["balances"][org] += cost
    state["balances"][job["org"]] += job["escrow"] - cost
    record_spend(state, job, actual, cost, now)
    job.update(
        state="SETTLED",
        cost=cost,
        refund=job["escrow"] - cost,
        receipt=usage,
        terminal_height=state["height"] + 1,
        terminal_ms=now,
    )


def dispatch_allowed(state, world, job, now):
    offer = state["offers"][job["site"]]
    require(
        job["policy"] == state["policy"] and eligible(state, world, job, offer, job["tier"], now),
        "reservation_invalidated",
    )
    backlog = sum(
        item["work"]
        for item in state["jobs"].values()
        if item.get("site") == job["site"] and item["state"] in HOLDING
    )
    eta = service_time(world, job, offer, backlog)
    require(now + eta <= min(job["expires"], offer["expires"]), "reservation_invalidated")


def job_operation(state, world, chain, actor, kind, args, now):
    extra = {
        "settle": "attempt units input_tokens output_tokens source native_receipt"
        " admitted_ms started_ms completed_ms receipt_observed_ms wire",
        "resolve": "action reference",
        "confirm_refund": "reference",
    }
    if kind == "settle" and type(args) is dict and args.get("source") == METERED:
        extra["settle"] += " meter meter_wire"
    fields(args, "job " + extra.get(kind, ""))
    job = state["jobs"].get(hex32(args["job"]))
    require(job, "unknown_job")
    if kind == "settle":
        settle(state, world, chain, actor, job, args, now)
    elif kind in {"resolve", "confirm_refund"}:
        require(job["state"] in {"UNKNOWN", "DISPUTED"}, "invalid_dispute_state")
        # No return from unresolved to DISPATCHED: it would make the job
        # executable again. A verified late receipt can settle directly.
        if kind == "resolve":
            require(args["action"] == "refund", "invalid_reconciliation")
        job["state"] = "DISPUTED"
        legacy.reconcile(state, actor, kind, job, args)
        if job["state"] == "REFUNDED":
            job.update(terminal_height=state["height"] + 1, terminal_ms=now)
    else:
        require(actor["role"] == "employee" and actor["account"] == job["account"], "job_forbidden")
        if kind == "dispatch":
            require(job["state"] == "RESERVED", "invalid_dispatch_state")
            dispatch_allowed(state, world, job, now)
            job.update(state="DISPATCHED", dispatched_ms=now, dispatch_height=state["height"] + 1)
        elif kind == "cancel":
            require(job["state"] in {"PENDING", "RESERVED"}, "invalid_cancel_state")
            release(state, job, "CANCELLED", now)
        else:
            require(job["state"] in {"DISPATCHED", "UNKNOWN"}, "invalid_dispute_state")
            job.update(state="DISPUTED", uncertainty_ms=now)


def apply(state, world, chain, signed, now):
    fields(signed, "actor nonce kind payload signature")
    name = ident(signed["actor"])
    actor = state["actors"].get(name)
    account = actor.get("account") if actor else None
    require(
        actor
        and name not in state["revoked"]
        and not (account and any(a in state["revoked"] for a in legacy.ancestors(state, account))),
        "actor_revoked",
    )
    body = {key: value for key, value in signed.items() if key != "signature"}
    verify_transaction(actor, chain, body, signed["signature"])
    nonce = integer(body["nonce"], 1)
    require(nonce == state["nonces"].get(name, 0) + 1, "invalid_nonce")
    kind, args = body["kind"], body["payload"]
    require(type(kind) is str, "unsupported_transaction")
    window = now // (world.policy.fair_share.window_seconds * 1000)
    if window != state["served_window"]:
        state.update(served_window=window, served={})
    if kind == "delegate":
        require(len(state["actors"]) < MAX_ACTORS, "actor_roster_full")
        legacy.delegate(state, actor, args)
    elif kind == "offer":
        offer(state, world, actor, args, now)
    elif kind == "bid":
        bid(state, world, actor, args, now)
    elif kind in OPERATIONS:
        job_operation(state, world, chain, actor, kind, args, now)
    elif kind in {"restrict", "revoke"}:
        # Legacy governance immediately releases RESERVED rows. On v2 it must
        # also close pending holds and mark every released row for archival.
        reserved = [job for job in state["jobs"].values() if job["state"] == "RESERVED"]
        if kind == "restrict":
            legacy.restrict(state, world, actor, args)
        else:
            legacy.revoke(state, actor, args)
        for job in reserved:
            if job["state"] == "CANCELLED":
                job.update(terminal_height=state["height"] + 1, terminal_ms=now)
        for job in state["jobs"].values():
            if job["state"] == "PENDING" and (
                job["policy"] != state["policy"]
                or any(a in state["revoked"] for a in legacy.ancestors(state, job["account"]))
            ):
                release(state, job, "CANCELLED", now)
    else:
        raise MarketRejected("unsupported_transaction")
    state["nonces"][name] = nonce
    conserve(state)


def clear(state, world, height, now):
    window = now // (world.policy.fair_share.window_seconds * 1000)
    if window != state["served_window"]:
        state.update(served_window=window, served={})
    state["last_clearing"] = allocate(state, world, height, now)
    state.update(height=height, time_ms=now)
    conserve(state)
