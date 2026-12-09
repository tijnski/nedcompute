"""Paired, virtual-time evaluation using native OneGov demand and outcome accounting."""

import argparse
import hashlib
import json
import subprocess
from collections import Counter, defaultdict, deque
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from inferentienet import catalog
from inferentienet.block_market.__main__ import SITES, offer_payload
from inferentienet.block_market.allocation import allocate, service_time
from inferentienet.block_market.policy import POLICY, SERVICES
from inferentienet.model import load_world
from inferentienet.onchain_market.evaluate import percentile, probes
from inferentienet.onchain_market.market import accounting_units
from inferentienet.onchain_market.protocol import digest, world_commitment
from inferentienet.router import (
    SiteSnapshot,
    hard_exclusions,
    resolve_model_class,
    route,
)
from inferentienet.simulate import apply_overlays

from submissions.fairshare.evaluation.evaluator import evaluate

MODES = (
    "local_only",
    "naive",
    "coordinated",
    "fair-share",
    "block-market",
    "block-market-auto",
)
EXTRAS = (
    "sustained-urgent",
    "mixed-priorities",
    "returning-owner",
    "special-local-insufficient",
    "employee-budget-exhausted",
    "provider-outage",
    "validator-outage",
)
BLOCK_MS = 500
HORIZON_MS = 24_000
REQUEST_LIMIT = 48


def stamp(ms):
    return (
        datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def demand(world, rows, scenario):
    by_group = defaultdict(deque)
    for probe in probes(world, rows, 42):
        by_group[(probe.org, probe.tier)].append(probe)
    source = []
    while len(source) < REQUEST_LIMIT and any(by_group.values()):
        for group in sorted(by_group):
            if by_group[group] and len(source) < REQUEST_LIMIT:
                source.append(by_group[group].popleft())
    sample = []
    for index, request in enumerate(source):
        arrival = (index // 5) * 500
        tier = request.tier
        if scenario == "sustained-urgent":
            tier = "batch" if index % 5 == 0 else "kritiek"
        elif scenario == "mixed-priorities":
            tier = ("batch", "laag", "interactief", "kritiek")[index % 4]
        elif scenario == "returning-owner":
            if index < 12:
                request = replace(
                    request, org="uitvoering", data_class="openbaar", task="chat"
                )
            else:
                request = replace(
                    request, org="ministerie", data_class="openbaar", task="chat"
                )
                arrival += 1_000
        elif scenario == "special-local-insufficient":
            request = replace(
                request, org="gemeenten", data_class="bijzonder", task="classificeren"
            )
        runtime = replace(request, tier=SERVICES[tier].runtime_tier)
        model, _ = resolve_model_class(runtime, world)
        reference = world.network.default_model(model)
        work = max(
            1, accounting_units(reference, runtime.tokens_in, runtime.tokens_out)
        )
        deadline = arrival + SERVICES[tier].objective_ms
        if scenario == "mixed-priorities":
            deadline = min(
                deadline,
                arrival + (20_000 if index % 4 == 2 else SERVICES[tier].objective_ms),
            )
        sample.append(
            (
                runtime,
                {
                    "workload_id": request.id,
                    "origin_org": request.org,
                    "tier": runtime.tier,
                    "requested_service": tier,
                    "data_class": request.data_class,
                    "arrival_slot": arrival // BLOCK_MS,
                    "deadline": stamp(deadline),
                    "offered_ref_work": work / 1000,
                },
                deadline,
                model,
            )
        )
    return sample


def compare_mode(world, offered, offers, mode, scenario):
    state = {
        "jobs": {},
        "actors": {
            org: {"tiers": sorted(SERVICES)} for org in world.network.organisations
        },
        "offers": {},
        "disabled": {},
        "restrictions": {},
        "served": {},
        "balances": {org: 100_000 for org in world.network.organisations},
    }
    originals = {
        req.id: (req, row, deadline, model) for req, row, deadline, model in offered
    }
    successful = {}
    active = {}
    finished = set()
    events = []
    reserved_at = {}
    admissions = Counter()
    service_counts = Counter()
    credit_distribution = Counter()
    expirations = 0
    peak = 0
    work_ms = Counter()
    available_ms = Counter()
    market = mode.startswith("block-market")

    def emit(req, row, state_name, site=None, *, at=None, reason="completed"):
        events.append(
            {
                "workload_id": req.id,
                "request_id": req.id,
                "attempt_id": req.id,
                "provider_id": site,
                "state": state_name,
                "completed_ref_work": row["offered_ref_work"]
                if at is not None
                else None,
                "completed_at": stamp(at) if at is not None else None,
                "on_time": None,
                "execution_mode": "mock",
                "measurement_source": "simulator",
                "reason_code": reason,
                "event_sequence": len(events),
            }
        )
        finished.add(req.id)

    for now in range(0, HORIZON_MS + BLOCK_MS, BLOCK_MS):
        current = {
            site: offer
            for site, offer in offers.items()
            if not (
                scenario == "provider-outage"
                and site == "uvo-rc1"
                and 1_000 <= now < 9_000
            )
        }
        state["offers"] = current
        for site in current:
            available_ms[site] += current[site]["concurrency"] * BLOCK_MS
        # A completion is emitted only after its virtual receiver timer elapses.
        for name, (req, row, site, completion, work) in list(active.items()):
            if completion > now:
                continue
            emit(req, row, "completed", site, at=completion)
            successful[name] = completion
            del active[name]
            work_ms[site] += completion - reserved_at[name]
            if market:
                job = state["jobs"].pop(name)
                served = state["served"].setdefault(site, {})
                served[job["org"]] = served.get(job["org"], 0) + work
                credit_distribution[site] += job["escrow"]

        for req, row, deadline, model in offered:
            if row["arrival_slot"] * BLOCK_MS != now:
                continue
            if scenario == "employee-budget-exhausted" and req.org == "ministerie":
                emit(req, row, "rejected", reason="budget_exhausted")
                continue
            if market:
                tier = row["requested_service"]
                state["jobs"][req.id] = {
                    "job": req.id,
                    "org": req.org,
                    "account": req.org,
                    "task": req.task,
                    "model": model,
                    "model_pin": "auto",
                    "class": req.data_class,
                    "input": req.tokens_in,
                    "output": req.tokens_out,
                    "requested": "automatic"
                    if mode == "block-market-auto" and tier != "kritiek"
                    else tier,
                    "allowed_tiers": sorted(SERVICES)
                    if tier == "kritiek"
                    else sorted(SERVICES.keys() - {"kritiek"}),
                    "expires": deadline,
                    "max_bid": 7500 if tier == "kritiek" else 6000,
                    "max_spend": 1_000,
                    "pending_hold": 1_000,
                    "submitted_ms": now,
                    "submitted_height": now // BLOCK_MS,
                    "state": "PENDING",
                }
                state["balances"][req.org] -= 1_000
        if market and scenario == "validator-outage" and 1_000 <= now < 7_000:
            peak = max(
                peak, sum(job["state"] == "PENDING" for job in state["jobs"].values())
            )
            continue
        if market:
            for name, job in list(state["jobs"].items()):
                if job["state"] == "PENDING" and job["expires"] <= now:
                    req, row, *_ = originals[name]
                    emit(req, row, "rejected", reason="deadline_expired")
                    state["balances"][job["org"]] += job["pending_hold"]
                    del state["jobs"][name]
                    expirations += 1
            clearing = allocate(state, world, now // BLOCK_MS, now)
            peak = max(peak, clearing["deferred"])
            for name, job in state["jobs"].items():
                if job["state"] != "RESERVED" or name in active:
                    continue
                req, row, _, _ = originals[name]
                site, estimate, work = (
                    job["site"],
                    job["estimated_completion_ms"],
                    job["work"],
                )
                active[name] = (req, row, site, estimate, work)
                reserved_at[name] = now
                service_counts[job["tier"]] += 1
                admissions[site] += 1
        else:
            for req, row, deadline, _ in offered:
                if (
                    req.id in active
                    or req.id in finished
                    or row["arrival_slot"] * BLOCK_MS > now
                ):
                    continue
                if deadline <= now:
                    emit(req, row, "rejected", reason="deadline_expired")
                    expirations += 1
                    continue
                snapshots = {}
                for site, offer in current.items():
                    held = [item for item in active.values() if item[2] == site]
                    if len(held) >= offer["concurrency"]:
                        continue
                    if (
                        mode == "local_only"
                        and world.network.sites[site].owner != req.org
                    ):
                        continue
                    snapshots[site] = SiteSnapshot(
                        offer["capacity"] / 1000,
                        now=now / 1000,
                        window_started_at=0,
                        reserved_by_org_tier={} if mode == "fair-share" else None,
                    )
                    for other, _, _, _, units in held:
                        foreign = world.network.sites[site].owner != other.org
                        snapshots[site].add(
                            world.policy.tiers[other.tier].priority,
                            units / 1000,
                            foreign,
                            other.tier,
                            other.org,
                        )
                selected = route(
                    req,
                    snapshots,
                    world,
                    "coordinated" if mode == "local_only" else mode,
                    exclude=world.network.sites.keys() - snapshots.keys(),
                )
                if selected.site is None:
                    continue
                site = selected.site
                destination = world.network.sites[site]
                assert not hard_exclusions(
                    req,
                    destination,
                    world.network.relation(req.org, destination),
                    world,
                )
                work = accounting_units(
                    world.network.models[selected.model], req.tokens_in, req.tokens_out
                )
                backlog = sum(item[4] for item in active.values() if item[2] == site)
                delay = service_time(
                    world, {"org": req.org}, current[site], backlog + work
                )
                if now + delay > deadline:
                    continue
                active[req.id] = (req, row, site, now + delay, work)
                reserved_at[req.id] = now
                service_counts[row["requested_service"]] += 1
                admissions[site] += 1
            remaining = sum(
                row["arrival_slot"] * BLOCK_MS <= now
                and req.id not in active
                and req.id not in finished
                for req, row, _, _ in offered
            )
            peak = max(peak, remaining)

    manifest = [row for _, row, _, _ in offered]
    payload = evaluate(
        manifest,
        events,
        remaining_without_attempt={
            req.id for req, _, _, _ in offered if req.id not in finished
        },
        provider_owners={
            site: data.owner for site, data in world.network.sites.items()
        },
        request_counts={req.id: 1 for req, _, _, _ in offered},
    )
    by_service = {}
    started = {req.id: row["arrival_slot"] * BLOCK_MS for req, row, _, _ in offered}
    for _, row, deadline, _ in offered:
        name = row["workload_id"]
        group = by_service.setdefault(
            row["requested_service"], {"offered_ref_work": 0.0, "on_time_ref_work": 0.0}
        )
        group["offered_ref_work"] += row["offered_ref_work"]
        if name in successful and successful[name] <= deadline:
            group["on_time_ref_work"] += row["offered_ref_work"]
    waiting = [time - started[name] for name, time in reserved_at.items()]
    if payload["status"] != "evaluated":
        raise RuntimeError(payload["inconsistencies"])

    def score(row):
        return {
            key: row[key]
            for key in (
                "offered_ref_work",
                "on_time_completed_original_ref_work",
                "on_time_share",
                "buckets",
            )
        }

    return {
        "outcomes": score(payload["metrics"]),
        "by_org": {org: score(row) for org, row in payload["by_org"].items()},
        "by_requested_service": by_service,
        "allocations_by_effective_service": service_counts,
        "peak_pending": peak,
        "expired": expirations,
        "admissions_by_provider": admissions,
        "simulated_credit_distribution": dict(credit_distribution) if market else None,
        "allocation_wait_ms": {
            name: percentile(waiting, fraction)
            for name, fraction in (("p50", 0.50), ("p95", 0.95), ("p99", 0.99))
        },
        "simulated_receiver_occupancy": {
            site: work_ms[site] / total for site, total in available_ms.items()
        },
    }


def run():
    world = load_world()
    scenarios = catalog.load("scenarios")["scenarios"]
    primary = next(row for row in scenarios if row["id"] == "werkdag")
    scenarios = [*scenarios, *({**primary, "id": name} for name in EXTRAS)]
    result = {}
    for scenario in scenarios:
        name = scenario["id"]
        path = catalog.DATA_DIR / scenario["demand"]
        rows, outages = apply_overlays(catalog.read_demand(path), scenario["overlays"])
        offered = demand(world, rows, name)
        if name == "employee-budget-exhausted" and not any(
            row["origin_org"] == "ministerie" for _, row, _, _ in offered
        ):
            raise RuntimeError("exhausted-budget profile absent from sample")
        offers = {}
        for site_id in SITES:
            rate = world.network.sites[site_id].rate(42 / 4, outages.get(site_id, ()))
            if (
                not rate
                or name == "special-local-insufficient"
                and site_id == "gem-shared"
            ):
                continue
            offers[site_id] = offer_payload(
                world,
                site_id,
                0,
                capacity=max(50, min(500, round(rate * 100))),
                concurrency=4,
            )
            offers[site_id]["service_rate"] = max(1, round(2_000 * rate))
        result[name] = {
            "demand_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "paired_manifest_commitment": digest(
                [
                    [
                        row["workload_id"],
                        row["origin_org"],
                        row["requested_service"],
                        row["data_class"],
                        row["arrival_slot"],
                        deadline,
                        req.tokens_in,
                        req.tokens_out,
                    ]
                    for req, row, deadline, _ in offered
                ]
            ),
            "modes": {
                mode: compare_mode(world, offered, offers, mode, name) for mode in MODES
            },
        }
    return {
        "source": "sampled_onegov_demand_and_simulated_receiver_completions",
        "world_commitment": world_commitment(world),
        "policy": POLICY,
        "revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "virtual_horizon_ms": HORIZON_MS,
        "interval_ms": BLOCK_MS,
        "results": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    opts = parser.parse_args()
    opts.out.write_text(json.dumps(run(), sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
