"""Repeatable, bounded comparison of placement decisions on six OneGov scenarios."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from math import ceil
from pathlib import Path

from .. import catalog
from ..model import load_world
from ..router import Request, SiteSnapshot, hard_exclusions, resolve_model_class, route
from ..simulate import apply_overlays
from .demo import DEFAULT_ALLOCATIONS
from .market import WORK_SCALE, pick
from .protocol import MarketRejected, world_commitment
from .state import authorize_amount, initial_state

SLOTS = {38, 42, 70}
MODES = ("local_only", "naive", "coordinated_fair_share", "credit_market")
PRICE_SCALE = 10
DEMAND_DIVISOR = 120
MAX_PROBES_PER_ROW = 6
SAMPLE_CAPACITY_SECONDS = 0.25


def probes(world, rows, slot):
    selected = sorted(
        (row for row in rows if row["slot"] == slot),
        key=lambda row: (world.policy.tiers[row["tier"]].priority, row["workload_id"]),
    )
    for row in selected:
        jobs = min(MAX_PROBES_PER_ROW, ceil(row["requests"] / DEMAND_DIVISOR))
        for index in range(jobs):
            yield Request(
                org=row["org"],
                tier=row["tier"],
                data_class=row["data_class"],
                task=row["task"],
                tokens_in=min(4000, max(1, ceil(row["tokens_in"] / row["requests"]))),
                tokens_out=min(256, max(1, ceil(row["tokens_out"] / row["requests"]))),
                id=f"{row['workload_id']}-{index}",
            )


def new_book(world, capacities, now):
    state = initial_state(
        {"allocations": DEFAULT_ALLOCATIONS, "actors": {}, "policy": "fixed-scenario-policy"}
    )
    for site_id, units in capacities.items():
        if units:
            site = world.network.sites[site_id]
            state["offers"][site_id] = {
                "site": site_id,
                "capacity": units,
                "price": round(site.tariff_eur_per_gpu_hour * PRICE_SCALE),
                "start": now,
                "expires": now + 900_000,
            }
    return state


def market_probe(world, book, req, now):
    model, _ = resolve_model_class(req, world)
    demand = {
        "org": req.org,
        "tier": req.tier,
        "class": req.data_class,
        "task": req.task,
        "model": model,
        "input": req.tokens_in,
        "output": req.tokens_out,
        "job": req.id,
        "max_price": 150,
    }
    selected = pick(book, world, demand, now)
    if selected["state"] != "RESERVED":
        return selected["state"].lower(), None, None, 0, 0
    try:
        authorize_amount(book, req.org, selected["escrow"], now)
    except MarketRejected:
        return "deferred", None, None, 0, 0
    book["balances"][req.org] -= selected["escrow"]
    book["jobs"][req.id] = {**demand, **selected, "account": req.org, "window_ms": now}
    return (
        "assigned",
        selected["site"],
        selected["estimated_delay_ms"],
        selected["work"],
        selected["escrow"],
    )


def starter_probe(world, mode, snapshots, req):
    excluded = (
        [site.id for site in world.network.sites.values() if site.owner != req.org]
        if mode == "local_only"
        else []
    )
    decision = route(req, snapshots, world, "naive" if mode == "naive" else "fair-share", exclude=excluded)
    if not decision.placed:
        return ("deferred" if decision.outcome == "uitgesteld" else "rejected"), None, None, 0, 0
    site = world.network.sites[decision.site]
    external = world.network.relation(req.org, site) != "eigen"
    origin = req.org if mode != "naive" else None
    snapshots[site.id].add(world.policy.tiers[req.tier].priority, decision.work_s, external, req.tier, origin)
    return "assigned", site.id, round(decision.est_delay_s * 1000), ceil(decision.work_s * WORK_SCALE), 0


def percentile(values, ratio):
    if not values:
        return None
    return sorted(values)[ceil(len(values) * ratio) - 1]


def examine(world, mode, rows, windows):
    counts, by_org, delays = Counter(), Counter(), []
    work = supply = escrow = 0
    for slot in sorted(SLOTS):
        now = slot * world.policy.slot_seconds * 1000
        capacity = {
            site.id: round(
                site.rate(slot / 4, windows.get(site.id, ())) * SAMPLE_CAPACITY_SECONDS * WORK_SCALE
            )
            for site in world.network.sites.values()
        }
        supply += sum(capacity.values())
        snapshots = {
            site: SiteSnapshot(
                units / WORK_SCALE,
                now=now / 1000,
                window_started_at=now / 1000,
                reserved_by_org_tier={} if mode != "naive" else None,
            )
            for site, units in capacity.items()
        }
        book = new_book(world, capacity, now)
        for req in probes(world, rows, slot):
            counts["offered"] += 1
            by_org[(req.org, "offered")] += 1
            if req.tier == "kritiek":
                counts["critical_offered"] += 1
            outcome, site_id, delay, units, reserved = (
                market_probe(world, book, req, now)
                if mode == "credit_market"
                else starter_probe(world, mode, snapshots, req)
            )
            counts[outcome] += 1
            by_org[(req.org, outcome)] += 1
            if site_id is None:
                continue
            site = world.network.sites[site_id]
            relation = world.network.relation(req.org, site)
            counts["policy_violations"] += bool(hard_exclusions(req, site, relation, world))
            if req.tier == "kritiek" and delay <= world.policy.tiers["kritiek"].max_delay_s * 1000:
                counts["critical_assigned_within_objective"] += 1
            delays.append(delay)
            work += units
            escrow += reserved
        assert (
            sum(book["balances"].values()) + sum(job["escrow"] for job in book["jobs"].values())
            == book["issued"]
        )
    return {
        "counts": {
            name: counts[name]
            for name in (
                "offered",
                "assigned",
                "deferred",
                "rejected",
                "critical_offered",
                "critical_assigned_within_objective",
                "policy_violations",
            )
        },
        "by_org": {
            org: {key: by_org[(org, key)] for key in ("offered", "assigned", "deferred", "rejected")}
            for org in world.network.organisations
        },
        "estimated_delay_ms": {
            name: percentile(delays, ratio) for name, ratio in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99))
        },
        "reserved_milli_rwu": work,
        "available_milli_rwu": supply,
        "synthetic_escrow_total": escrow if mode == "credit_market" else None,
    }


def compare():
    world = load_world()
    results = {}
    for scenario in catalog.load("scenarios")["scenarios"]:
        path = catalog.DATA_DIR / scenario["demand"]
        rows, windows = apply_overlays(catalog.read_demand(path), scenario["overlays"])
        results[scenario["id"]] = {
            "demand_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "modes": {mode: examine(world, mode, rows, windows) for mode in MODES},
        }
    return {
        "scope": "simulated_sampled_placement_and_escrow_no_execution",
        "world_commitment": world_commitment(world),
        "scenario_catalogue_sha256": hashlib.sha256(
            (catalog.DATA_DIR / "scenarios.yaml").read_bytes()
        ).hexdigest(),
        "capacity_scale_seconds": SAMPLE_CAPACITY_SECONDS,
        "selected_slots": sorted(SLOTS),
        "source_requests_per_probe": DEMAND_DIVISOR,
        "probe_cap_per_row": MAX_PROBES_PER_ROW,
        "results": results,
    }


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    output = json.dumps(compare(), sort_keys=True, indent=2) + "\n"
    if args.out:
        args.out.write_text(output)
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
