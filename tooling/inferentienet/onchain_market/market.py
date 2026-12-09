"""Deterministic, integer-priced reservations around the existing OneGov router."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
from math import ceil

from ..router import Request, SiteSnapshot, hard_exclusions, planning_admission, resolve_model_class, route
from .protocol import MarketRejected, fields, hex32, ident, integer, require

HOLDING = {"RESERVED", "DISPATCHED", "DISPUTED"}
PRICE = 10
WORK_SCALE = 1000
PRICE_UNIT = 100
MAX_OFFER_CAPACITY = 100_000
WORKER_USAGE = "runtime_reported_v1"
WORKER_OFFER_MS = 15_000


def worker_profile(state, site):
    return state["actors"].get(f"provider-{site}", {}).get("execution_profile")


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
        (world.policy.version != "kr-chat-v1" or site_id in demand.get("provider_candidates", ()))
        and (worker_profile(state, site_id) != WORKER_USAGE or demand["class"] == "openbaar")
        and site_id not in state["disabled"]
        and not state["restrictions"].get(demand["org"], {}).get(demand["class"], {}).get(relation)
        and world.network.model_for(site, demand["model"]) is not None
        and not hard_exclusions(request, site, relation, world)
    )


def publish_offer(state, world, actor, data, now):
    timed = "service_rate" in data or "regular_capacity" in data
    fields(
        data,
        "site capacity price start expires regular_capacity service_rate"
        if timed
        else "site capacity price start expires",
    )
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
    if actor.get("execution_profile") == WORKER_USAGE:
        require(data["expires"] - start <= WORKER_OFFER_MS, "worker_offer_lifetime")
    capacity = integer(data["capacity"], 1, MAX_OFFER_CAPACITY)
    if timed:
        integer(data["regular_capacity"], 1, capacity)
        integer(data["service_rate"], 1, 100_000_000)
    integer(data["price"], 1, 100_000)
    state["offers"][site.id] = data


def prepare_bid(state, world, actor, data, now):
    base_fields = "job class tier task input output max_price expires policy"
    if world.policy.version == "kr-chat-v1":
        fields(data, base_fields + " prompt_commitment provider_candidates")
        hex32(data["prompt_commitment"])
        candidates = data["provider_candidates"]
        require(
            type(candidates) is list
            and 1 <= len(candidates) <= 2
            and all(type(site) is str and site in world.network.sites for site in candidates)
            and candidates == sorted(set(candidates)),
            "invalid_provider_candidates",
        )
        require(
            data["class"] == "openbaar"
            and data["tier"] == "interactief"
            and data["task"] == "chat"
            and data["input"] == 1600
            and type(data["output"]) is int
            and 1 <= data["output"] <= 128,
            "kr_chat_policy_denied",
        )
    else:
        fields(data, base_fields)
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


def offer_snapshot(state, world, site, capacity, now, *, regular=False):
    reserved = defaultdict(lambda: defaultdict(int))
    served = defaultdict(lambda: defaultdict(int))
    window = now // (world.policy.fair_share.window_seconds * 1000)
    snapshot = SiteSnapshot(capacity / WORK_SCALE, now=now / 1000)
    for job in state["jobs"].values():
        if job.get("site") != site.id or (regular and job["tier"] == "kritiek"):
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
    snapshot.reserved_by_org_tier = dict(reserved)
    snapshot.served_by_org_tier = dict(served)
    return snapshot


def critical_eta_ms(world, site, origin, service_rate, units):
    relation = world.network.relation(origin, site)
    rate = Decimal(service_rate)
    if relation != "eigen":
        rate *= Decimal(str(site.max_external_share))
    if rate == 0:
        return None
    transfer_ms = Decimal(str(world.network.transfer_overhead_s.get(relation, 0))) * 1000
    return ceil(transfer_ms + Decimal(units) * 1000 / rate)


def critical_budget_ms(world, demand, offer, now):
    objective = world.policy.tiers["kritiek"].max_delay_s * 1000
    return min(demand.get("expires", now + objective), offer["expires"], now + objective) - now


def protects_critical_holds(state, world, site, offer, backlog, now):
    for held in state["jobs"].values():
        if held.get("site") != site.id or held["state"] not in HOLDING or held["tier"] != "kritiek":
            continue
        eta = critical_eta_ms(world, site, held["org"], offer["service_rate"], backlog)
        if eta is None or eta > critical_budget_ms(world, held, offer, now):
            return False
    return True


def reservation(world, demand, candidates, site, model, work, tariff, check, eta):
    return {
        "state": "RESERVED",
        "site": site.id,
        "eligible": candidates,
        "work": work,
        "unit_price": tariff,
        "escrow": credits(work, tariff),
        "borrowed": check.borrowed,
        "model_id": model,
        "reason": world.network.relation(demand["org"], site),
        "estimated_delay_ms": eta,
    }


def pick_timed_critical(state, world, demand, request, candidates, snapshots, affordable, now):
    choices = []
    for site_id, snapshot in snapshots.items():
        offer = state["offers"][site_id]
        if "service_rate" not in offer:
            continue
        site = world.network.sites[site_id]
        model = world.network.model_for(site, demand["model"])
        work = accounting_units(model, demand["input"], demand["output"])
        check = planning_admission(request, snapshot, site, work / WORK_SCALE, world, demand["model"])
        if not check.allowed:
            continue
        # Treat every held unit as ahead of the bid. Finishing on time must
        # not depend on preempting an existing local or federated job.
        backlog = round(snapshot.total_load_s * WORK_SCALE)
        eta = critical_eta_ms(world, site, demand["org"], offer["service_rate"], backlog + work)
        if eta is None or eta > critical_budget_ms(world, demand, offer, now):
            continue
        if not protects_critical_holds(state, world, site, offer, backlog + work, now):
            continue
        tariff = affordable[site_id]
        order = (site.owner != demand["org"], eta, tariff, site_id)
        choices.append(
            (order, reservation(world, demand, candidates, site, model.id, work, tariff, check, eta))
        )
    if choices:
        return min(choices, key=lambda entry: entry[0])[1]
    return {"state": "DEFERRED", "reason": "no_timely_critical_offer", "eligible": candidates}


def pick(state, world, demand, now):
    candidates = sorted(site for site in state["offers"] if eligible(state, world, demand, site))
    if not candidates:
        return {"state": "REJECTED", "reason": "no_policy_eligible_offer", "eligible": []}
    request = Request(
        demand["org"],
        demand["tier"],
        demand["class"],
        demand["task"],
        demand["input"],
        demand["output"],
        id=demand["job"],
    )
    critical = demand["tier"] == "kritiek"
    snapshots = {}
    affordable = {}
    for site_id in candidates:
        offer = state["offers"][site_id]
        if worker_profile(state, site_id) == WORKER_USAGE and any(
            held.get("site") == site_id and held["state"] in HOLDING for held in state["jobs"].values()
        ):
            continue
        tariff = price(world, demand["tier"], offer["price"])
        if not offer["start"] <= now < offer["expires"] or tariff > demand["max_price"]:
            continue
        site = world.network.sites[site_id]
        snapshot = offer_snapshot(state, world, site, offer["capacity"], now)
        if not critical and "regular_capacity" in offer:
            model = world.network.model_for(site, demand["model"])
            work = accounting_units(model, demand["input"], demand["output"])
            overall = planning_admission(request, snapshot, site, work / WORK_SCALE, world, demand["model"])
            backlog = round(snapshot.total_load_s * WORK_SCALE)
            if not overall.allowed or not protects_critical_holds(
                state, world, site, offer, backlog + work, now
            ):
                continue
            snapshot = offer_snapshot(state, world, site, offer["regular_capacity"], now, regular=True)
        snapshots[site_id] = snapshot
        affordable[site_id] = tariff
    if critical and any("service_rate" in state["offers"][site_id] for site_id in candidates):
        return pick_timed_critical(state, world, demand, request, candidates, snapshots, affordable, now)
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
    return reservation(
        world,
        demand,
        candidates,
        site,
        decision.model,
        work,
        affordable[site.id],
        check,
        round(decision.est_delay_s * 1000),
    )


def check_dispatch(state, world, job, now):
    if (
        job["policy"] != state["policy"]
        or not eligible(state, world, job, job["site"])
        or not now < min(job["expires"], state["offers"][job["site"]]["expires"])
    ):
        raise MarketRejected("reservation_invalidated")
    offer = state["offers"][job["site"]]
    if job["tier"] == "kritiek" and "service_rate" in offer:
        site = world.network.sites[job["site"]]
        backlog = sum(
            held["work"]
            for held in state["jobs"].values()
            if held.get("site") == site.id and held["state"] in HOLDING
        )
        eta = critical_eta_ms(world, site, job["org"], offer["service_rate"], backlog)
        if eta is None or eta > critical_budget_ms(world, job, offer, now):
            raise MarketRejected("reservation_invalidated")
