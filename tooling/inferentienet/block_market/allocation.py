"""Deterministic clearing and integer capacity checks for the v2 profile."""

from collections import Counter
from fractions import Fraction

from ..onchain_market.market import accounting_units
from ..router import Request, hard_exclusions
from .policy import SERVICES, charge, unit_price

HOLDING = {"RESERVED", "DISPATCHED", "UNKNOWN", "DISPUTED"}
LIVE = HOLDING | {"PENDING"}


def ceil_ratio(numerator, denominator):
    return -(-numerator // denominator)


def eligible(state, world, job, offer, tier, now):
    site = world.network.sites[offer["site"]]
    if (
        site.id in state["disabled"]
        or offer["status"] != "available"
        or not offer["start"] <= now < offer["expires"]
        or job["class"] not in offer["classes"]
        or (job["class"] == "bijzonder" and site.owner != job["org"])
        or (site.owner is None and job["class"] != "openbaar")
    ):
        return False
    relation = world.network.relation(job["org"], site)
    request = Request(
        job["org"], SERVICES[tier].runtime_tier, job["class"], job["task"], job["input"], job["output"]
    )
    return not state["restrictions"].get(job["org"], {}).get(job["class"], {}).get(
        relation
    ) and not hard_exclusions(request, site, relation, world)


def service_time(world, job, offer, work):
    site = world.network.sites[offer["site"]]
    relation = world.network.relation(job["org"], site)
    transfer_ms = Fraction(str(world.network.transfer_overhead_s.get(relation, 0))) * 1000
    return (
        ceil_ratio(transfer_ms.numerator, transfer_ms.denominator)
        + 1_000
        + ceil_ratio(work * 1000, offer["service_rate"])
    )


def choices(state, world, job, held_by_site, now, *, future=False):
    automatic = job["requested"] == "automatic"
    remaining = job["expires"] - now
    tiers = (
        [
            tier
            for tier, service in SERVICES.items()
            if tier in job["allowed_tiers"] and (tier == "kritiek" or service.objective_ms // 2 <= remaining)
        ]
        if automatic
        else [job["requested"]]
    )
    weights = {org: Fraction(str(weight)) for org, weight in world.policy.fair_share.org_weights.items()}
    for tier in tiers:
        for site_id, offer in state["offers"].items():
            start = max(now, offer["start"]) if future else now
            if future and start == now:
                continue
            if not eligible(state, world, job, offer, tier, start):
                continue
            site = world.network.sites[site_id]
            models = (
                world.network.models[model]
                for model in offer["models"]
                if world.network.models[model].model_class == job["model"]
                and (job["model_pin"] == "auto" or model == job["model_pin"])
            )
            held = held_by_site.get(site_id, ())
            if len(held) >= offer["concurrency"]:
                continue
            backlog = sum(item["work"] for item in held)
            own = site.owner == job["org"]
            external = sum(item["work"] for item in held if item["org"] != site.owner)
            regular = sum(item["work"] for item in held if item["tier"] != "kritiek")
            for model in models:
                work = accounting_units(model, job["input"], job["output"])
                if work > offer["capacity"] - backlog:
                    continue
                if not own and work > min(offer["capacity"] - offer["local"], offer["external"]) - external:
                    continue
                if tier != "kritiek" and work > offer["capacity"] - offer["critical"] - regular:
                    continue
                eta = service_time(world, job, offer, backlog + work)
                if eta > min(job["expires"] - start, offer["expires"] - start, SERVICES[tier].objective_ms):
                    continue
                # A new allocation may not invalidate the completion estimate of an existing
                # reserved urgent job. Dispatched jobs remain fenced by the receiver.
                if any(
                    item["state"] == "RESERVED"
                    and item["tier"] == "kritiek"
                    and service_time(world, item, offer, backlog + work) > item["expires"] - now
                    for item in held
                ):
                    continue
                price = unit_price(tier, offer["base_price"])
                cost = charge(work, price)
                if price > job["max_bid"] or cost > job["max_spend"]:
                    continue
                local_used = sum(item["work"] for item in held if item["org"] == site.owner)
                org_work = sum(item["work"] for item in held if item["org"] == job["org"])
                served = state["served"].get(site_id, {}).get(job["org"], 0)
                shared = offer["capacity"] - offer["local"]
                entitlement = shared * weights[job["org"]] / sum(weights.values())
                if own:
                    entitlement += offer["local"]
                protected_local = own and work <= offer["local"] - local_used
                borrowed = org_work + served + work > entitlement and not protected_local
                if borrowed and not world.policy.fair_share.borrow_idle:
                    continue
                # A near-deadline job may compete inside its protected/entitled lane.
                # It keeps its original grant, price cap and classification.
                aged = now - job["submitted_ms"] >= 500 and remaining <= 2 * eta + 500
                band = 0 if protected_local else 1 if not borrowed else 2
                yield (
                    (cost, not own, eta, site_id, model.id, tier),
                    (band, not aged),
                    {
                        "site": site_id,
                        "model_id": model.id,
                        "tier": tier,
                        "work": work,
                        "unit_price": price,
                        "escrow": cost,
                        "estimated_completion_ms": start + eta,
                        "borrowed": borrowed,
                        "effective_reason": (
                            "lowest_feasible_estimated_cost" if automatic else "requested_service"
                        ),
                    },
                )


def allocate(state, world, height, now):
    pending = sorted(job["job"] for job in state["jobs"].values() if job["state"] == "PENDING")
    held = {}
    counts = Counter()
    for job in state["jobs"].values():
        if job["state"] in HOLDING:
            held.setdefault(job["site"], []).append(job)
    while pending:
        ranked = []
        for name in pending:
            job = state["jobs"][name]
            # Resolve automatic to the cheapest feasible service before competition.
            # For that service, compare eligible pairs so a returning member can take
            # its entitlement at a contested site.
            options = list(choices(state, world, job, held, now))
            if job["requested"] == "automatic":
                later = list(choices(state, world, job, held, now, future=True))
                if later and (not options or min(later)[0][0] < min(options)[0][0]):
                    job["reason"] = "waiting_for_lower_cost_signed_offer"
                    continue
            if not options:
                job["reason"] = "no_feasible_affordable_offer"
                continue
            if job["requested"] == "automatic":
                selected_tier = min(options)[2]["tier"]
                options = [option for option in options if option[2]["tier"] == selected_tier]
            for preference, fairness, award in options:
                rank = (*fairness, -job["max_bid"], job["submitted_height"], name, preference)
                ranked.append((rank, award))
        if not ranked:
            break
        rank, award = min(ranked, key=lambda row: row[0])
        name = rank[4]
        pending.remove(name)
        job = state["jobs"][name]
        state["balances"][job["org"]] += job.pop("pending_hold") - award["escrow"]
        job.update(
            award,
            state="RESERVED",
            allocation_height=height,
            allocated_ms=now,
            reason="certified_allocation",
        )
        held.setdefault(award["site"], []).append(job)
        counts["allocated"] += 1
    counts["deferred"] = len(pending)
    return dict(counts)
