"""Deterministic, integer-priced reservations around the existing OneGov router."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
from math import ceil

from ..router import Request, SiteSnapshot, hard_exclusions, planning_admission, resolve_model_class, route
from .protocol import MarketRejected, fields, ident, integer, require

HOLDING = {"RESERVED", "DISPATCHED", "DISPUTED"}
PRICE = 10
WORK_SCALE = 1000
PRICE_UNIT = 100


def accounting_units(model, inputs, outputs):
    # The catalogue gives reference seconds per 1,000 tokens. The thousand
    # cancels the scale from seconds to milli-reference-work units.
    return ceil(Decimal(str(model.gpu_s_per_1k_in)) * inputs + Decimal(str(model.gpu_s_per_1k_out)) * outputs)


def credits(units, tariff):
    return (units * tariff + PRICE_UNIT - 1) // PRICE_UNIT


def price(world, tier, base):
    multiplier = Decimal(str(world.policy.tiers[tier].price_multiplier)) * PRICE
    require(multiplier == int(multiplier), "unsupported_tier_multiplier")
    tenths = int(multiplier)
    return (base * tenths + PRICE - 1) // PRICE


def eligible(state, world, demand, site_id):
    site = world.network.sites[site_id]
    relation = world.network.relation(demand["org"], site)
    request = Request(
        demand["org"], demand["tier"], demand["class"], demand["task"], demand["input"], demand["output"]
    )
    return (
        site_id not in state["disabled"]
        and not state["restrictions"].get(demand["org"], {}).get(demand["class"], {}).get(relation)
        and world.network.model_for(site, demand["model"]) is not None
        and not hard_exclusions(request, site, relation, world)
    )


def publish_offer(state, world, actor, data, now):
    fields(data, "site capacity price start expires")
    site = world.network.sites.get(ident(data["site"]))
    require(site and actor["role"] == "provider" and actor["site"] == site.id, "offer_forbidden")
    require(site.id not in state["disabled"], "provider_revoked")
    # Start with one current offer per site so replacing an offer cannot double its capacity.
    require(
        not any(job.get("site") == site.id and job["state"] in HOLDING for job in state["jobs"].values()),
        "active_reservations",
    )
    start = integer(data["start"], max(0, now - 3_600_000), now + 300_000)
    integer(data["expires"], max(now, start) + 1, start + 3_600_000)
    integer(data["capacity"], 1, 100_000)
    integer(data["price"], 1, 100_000)
    state["offers"][site.id] = data


def prepare_bid(state, world, actor, data, now):
    fields(data, "job class tier task input output max_price expires policy")
    ident(data["job"])
    require(data["job"] not in state["jobs"], "duplicate_job")
    require(
        type(data["class"]) is str and data["class"] in world.policy.data_classes, "invalid_classification"
    )
    require(data["tier"] in actor["tiers"], "tier_forbidden")
    require(
        type(data["task"]) is str and any(rule.task == data["task"] for rule in world.policy.task_models),
        "invalid_task",
    )
    require(data["policy"] == state["policy"], "policy_changed")
    integer(data["input"], 1, 4000)
    integer(data["output"], 1, 256)
    integer(data["max_price"], 1, 100_000)
    integer(data["expires"], now + 1, now + world.policy.tiers[data["tier"]].max_delay_s * 1000)
    req = Request(actor["org"], data["tier"], data["class"], data["task"], data["input"], data["output"])
    model, _ = resolve_model_class(req, world)
    return {**data, "org": actor["org"], "model": model, "state": "AUTHORIZED"}


def pick(state, world, demand, now):
    candidates = sorted(site for site in state["offers"] if eligible(state, world, demand, site))
    if not candidates:
        return {"state": "REJECTED", "reason": "no_policy_eligible_offer", "eligible": []}
    snapshots = {}
    affordable = {}
    for site_id in candidates:
        offer = state["offers"][site_id]
        tariff = price(world, demand["tier"], offer["price"])
        if not offer["start"] <= now < offer["expires"] or tariff > demand["max_price"]:
            continue
        site = world.network.sites[site_id]
        reserved = defaultdict(lambda: defaultdict(int))
        served = defaultdict(lambda: defaultdict(int))
        window = now // (world.policy.fair_share.window_seconds * 1000)
        snapshot = SiteSnapshot(offer["capacity"] / WORK_SCALE, now=now / 1000)
        for job in state["jobs"].values():
            if job.get("site") != site_id:
                continue
            if job["state"] in HOLDING:
                snapshot.add(
                    world.policy.tiers[job["tier"]].priority,
                    job["work"] / WORK_SCALE,
                    job["org"] != site.owner and site.owner is not None,
                    job["tier"],
                    job["org"],
                )
                reserved[job["org"]][job["tier"]] += job["work"] / WORK_SCALE
            elif job["state"] == "SETTLED" and job["window"] == window:
                served[job["org"]][job["tier"]] += job["actual"] / WORK_SCALE
        # Ownerless capacity has no protected owner. The starter adapter treats
        # unattributed external load conservatively, so keep its work attributed.
        snapshot.reserved_by_org_tier = dict(reserved)
        snapshot.served_by_org_tier = dict(served)
        snapshots[site_id] = snapshot
        affordable[site_id] = tariff
    request = Request(
        demand["org"],
        demand["tier"],
        demand["class"],
        demand["task"],
        demand["input"],
        demand["output"],
        id=demand["job"],
    )
    priced_sites = {
        site_id: replace(site, tariff_eur_per_gpu_hour=affordable[site_id] * site.speed_factor)
        if site_id in affordable
        else site
        for site_id, site in world.network.sites.items()
    }
    priced_world = replace(world, network=replace(world.network, sites=priced_sites))
    decision = route(
        request, snapshots, priced_world, mode="fair-share", exclude=set(world.network.sites) - set(snapshots)
    )
    if decision.site is None:
        return {"state": "DEFERRED", "reason": "no_affordable_admitted_capacity", "eligible": candidates}
    work = accounting_units(world.network.models[decision.model], demand["input"], demand["output"])
    # The chain accounts in integral RWU. Verify rounded headroom with the
    # same receiver policy before writing the hold.
    site = world.network.sites[decision.site]
    snapshot = snapshots[site.id]
    check = planning_admission(request, snapshot, site, work / WORK_SCALE, world, demand["model"])
    if work / WORK_SCALE > snapshot.capacity_s - snapshot.total_load_s or not check.allowed:
        return {"state": "DEFERRED", "reason": check.reason_code, "eligible": candidates}
    return {
        "state": "RESERVED",
        "site": site.id,
        "eligible": candidates,
        "work": work,
        "unit_price": affordable[site.id],
        "escrow": credits(work, affordable[site.id]),
        "borrowed": check.borrowed,
        "model_id": decision.model,
        "reason": world.network.relation(demand["org"], site),
        "estimated_delay_ms": round(decision.est_delay_s * 1000),
    }


def check_dispatch(state, world, job, now):
    if (
        job["policy"] != state["policy"]
        or not eligible(state, world, job, job["site"])
        or not now < min(job["expires"], state["offers"][job["site"]]["expires"])
    ):
        raise MarketRejected("reservation_invalidated")
