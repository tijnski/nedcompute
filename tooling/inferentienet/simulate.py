"""Replay a day of simulated demand on the federated network, one 15-minute slot at a time.

Model (deliberately simple, see docs/simulation.md):

* Capacity is counted in reference GPU-seconds per slot: gpus x speed_factor x available share x 900.
* Every workload in the demand file is split into chunks of at most ``chunk_s`` reference GPU-seconds.
  Each chunk is routed separately by the router, with the queue state of that moment.
* Each site serves its queue in priority order (kritiek, interactief, batch), first come first served
  within a tier. Work that does not fit in a slot carries over to the next slot.
* Delay of a chunk = finish time minus the end of the slot in which it arrived (work spread over its own
  slot counts as on time), plus a fixed transfer overhead when it ran elsewhere.
* Deferred chunks (no site may take them) are routed again in the next slot.

    python -m inferentienet.simulate --scenario drukke-dag --compare
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import platform
import shlex
import subprocess
import sys
from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from . import catalog
from .admission import AdmissionRequest, AdmissionSnapshot, select_next
from .model import Site, Window, World, load_world
from .router import Request, SiteSnapshot, resolve_model_class, route
from .settlement import LedgerEntry, entry, net_positions

DAY_SLOTS = 96


@dataclass
class Chunk:
    seq: int
    chunk_id: str
    workload_id: str
    arrival_slot: int
    request: Request
    description: str = ""
    attempts: int = 0


@dataclass
class Job:
    seq: int
    chunk_id: str
    org: str
    tier: str
    priority: int
    site: str
    relation: str
    arrival_slot: int
    work_s: float
    remaining_s: float
    external: bool
    delay_s: float | None = None
    attempt_id: str = ""
    data_class: str = ""
    model_profile: str = ""
    started: bool = False


@dataclass
class Record:
    chunk_id: str
    workload_id: str
    arrival_slot: int
    routed_slot: int
    org: str
    tier: str
    data_class: str
    task: str
    model_class: str
    outcome: str
    site: str
    model: str
    work_s: float
    est_delay_s: float
    realized_delay_s: float | None
    cost_eur: float
    deferrals: int
    reason: str


@dataclass(frozen=True)
class OfferedWork:
    workload_id: str
    origin_org: str
    tier: str
    data_class: str
    offered_ref_work: float
    arrival_slot: int
    deadline: str | None = None


@dataclass(frozen=True)
class AttemptObservation:
    event_sequence: int
    workload_id: str
    request_id: str
    attempt_id: str
    provider_id: str | None
    state: str
    completed_ref_work: float
    completed_at: str | None
    on_time: bool | None
    execution_mode: str
    measurement_source: str
    reason_code: str


@dataclass
class SimResult:
    scenario: str
    mode: str
    records: list[Record]
    site_slots: list[dict]
    ledger: list[LedgerEntry]
    summary: dict = field(default_factory=dict)
    offered: tuple[OfferedWork, ...] = ()
    attempts: list[AttemptObservation] = field(default_factory=list)
    completed_ledger: list[LedgerEntry] = field(default_factory=list)
    parameters: dict = field(default_factory=dict)
    input_hashes: dict[str, str] = field(default_factory=dict)
    execution_metadata: dict = field(default_factory=dict, compare=False)


def _hhmm(slot: int) -> str:
    return f"{slot // 4:02d}{(slot % 4) * 15:02d}"


def scenario_by_id(scenario_id: str) -> dict:
    scenarios = catalog.load("scenarios")["scenarios"]
    for scenario in scenarios:
        if scenario["id"] == scenario_id:
            return scenario
    known = ", ".join(s["id"] for s in scenarios)
    raise KeyError(f"unknown scenario {scenario_id!r} (known: {known})")


def apply_overlays(
    rows: list[dict], overlays: list[dict]
) -> tuple[list[dict], dict[str, tuple[Window, ...]]]:
    """Return the demand rows and extra availability windows for a scenario."""
    rows = [dict(r) for r in rows]
    windows: dict[str, list[Window]] = defaultdict(list)
    for overlay in overlays:
        start, end = overlay["start"] * 4, overlay["end"] * 4
        if overlay["type"] == "demand_multiplier":
            for row in rows:
                if row["org"] != overlay["org"] or not start <= row["slot"] < end:
                    continue
                if "tier" in overlay and row["tier"] != overlay["tier"]:
                    continue
                factor = overlay["factor"]
                row["requests"] = max(1, round(row["requests"] * factor))
                row["tokens_in"] = round(row["tokens_in"] * factor)
                row["tokens_out"] = round(row["tokens_out"] * factor)
                row["ref_gpu_seconds"] = round(row["ref_gpu_seconds"] * factor, 3)
        elif overlay["type"] == "extra_workload":
            for slot in range(start, end):
                n = overlay["requests_per_slot"]
                rows.append(
                    {
                        "slot": slot,
                        "time": f"{slot // 4:02d}:{(slot % 4) * 15:02d}",
                        "workload_id": f"{overlay['id']}-{_hhmm(slot)}",
                        "org": overlay["org"],
                        "tier": overlay["tier"],
                        "data_class": overlay["data_class"],
                        "task": overlay["task"],
                        "requests": n,
                        "tokens_in": n * overlay["tokens_in_per_request"],
                        "tokens_out": n * overlay["tokens_out_per_request"],
                        "ref_gpu_seconds": 0.0,
                        "description": overlay.get("description", ""),
                    }
                )
        elif overlay["type"] == "availability":
            windows[overlay["site"]].append(
                Window(overlay["start"], overlay["end"], overlay["share"], overlay.get("reason", ""))
            )
    return rows, {site: tuple(ws) for site, ws in windows.items()}


def make_chunks(rows: list[dict], world: World, chunk_s: float) -> dict[int, list[Chunk]]:
    """Split every workload into chunks of at most chunk_s reference GPU-seconds."""
    arrivals: dict[int, list[Chunk]] = defaultdict(list)
    seq = 0
    for row in sorted(rows, key=lambda r: (r["slot"], r["workload_id"])):
        base = Request(
            org=row["org"],
            tier=row["tier"],
            data_class=row["data_class"],
            task=row["task"],
            tokens_in=row["tokens_in"],
            tokens_out=row["tokens_out"],
            requests=row["requests"],
            id=row["workload_id"],
        )
        model_class, _ = resolve_model_class(base, world)
        work = world.network.default_model(model_class).ref_gpu_seconds(row["tokens_in"], row["tokens_out"])
        n = max(1, min(row["requests"], math.ceil(work / chunk_s)))
        for k in range(n):
            share_in = row["tokens_in"] // n + (1 if k < row["tokens_in"] % n else 0)
            share_out = row["tokens_out"] // n + (1 if k < row["tokens_out"] % n else 0)
            share_req = row["requests"] // n + (1 if k < row["requests"] % n else 0)
            chunk_id = row["workload_id"] if n == 1 else f"{row['workload_id']}#{k + 1}"
            request = Request(
                org=row["org"],
                tier=row["tier"],
                data_class=row["data_class"],
                task=row["task"],
                tokens_in=share_in,
                tokens_out=share_out,
                requests=max(1, share_req),
                model_class=model_class,
                id=chunk_id,
            )
            arrivals[row["slot"]].append(
                Chunk(seq, chunk_id, row["workload_id"], row["slot"], request, row["description"])
            )
            seq += 1
    return arrivals



def _offered_manifest(arrivals: dict[int, list[Chunk]], world: World) -> tuple[OfferedWork, ...]:
    """Freeze original work using the default model of the resolved class, before routing."""
    offered = []
    for slot in sorted(arrivals):
        for chunk in arrivals[slot]:
            req = chunk.request
            model_class, _ = resolve_model_class(req, world)
            work = world.network.default_model(model_class).ref_gpu_seconds(req.tokens_in, req.tokens_out)
            if not math.isfinite(work) or work <= 0:
                raise ValueError(f"non-positive original reference work for {chunk.chunk_id}")
            offered.append(OfferedWork(chunk.chunk_id, req.org, req.tier, req.data_class, work, slot))
    if len({row.workload_id for row in offered}) != len(offered):
        raise ValueError("duplicate offered workload ID")
    return tuple(offered)


def _fair_arrivals(todo: list[Chunk], world: World, offered: dict[str, OfferedWork]) -> Iterator[Chunk]:
    """Interleave same-tier offers by weighted reference work, rather than input row order.

    This is planning order only; the receiving admission and dispatch rules remain authoritative.
    """
    for tier in sorted(world.policy.tiers.values(), key=lambda tier: tier.priority):
        groups: dict[str, deque[Chunk]] = defaultdict(deque)
        for chunk in todo:
            if chunk.request.tier == tier.id:
                groups[chunk.request.org].append(chunk)
        charged = dict.fromkeys(groups, 0.0)
        weights = world.policy.fair_share.org_weights
        while groups:
            org = min(groups, key=lambda org: (charged[org] / weights[org], org))
            chunk = groups[org].popleft()
            charged[org] += offered[chunk.chunk_id].offered_ref_work
            if not groups[org]:
                del groups[org]
            yield chunk


def _add_work(mapping: dict[str, dict[str, float]], org: str, tier: str, work: float) -> None:
    tiers = mapping.setdefault(org, {})
    tiers[tier] = tiers.get(tier, 0.0) + work


def _fair_dispatch(
    queue: list[Job], site: Site, capacity: float, world: World, slot: int,
    served: dict[str, dict[str, float]], window_started: float,
) -> Iterator[Job]:
    """Simulated sequential dispatch using the same pure rules, never live GPU telemetry.

    A chunk that crossed a slot boundary continues first; we do not preempt it.
    Only queued chunks participate in subsequent dispatch decisions.
    """
    if capacity <= 0:
        return
    policy = world.policy.fair_share.admission_policy(capacity, world.policy.version, site)
    now = slot * world.policy.slot_seconds
    waiting = {j.attempt_id: j for j in queue if not j.started}
    running = [j for j in queue if j.started]
    for job in sorted(running, key=lambda j: j.seq):
        yield job
        if job.remaining_s > 0:
            return
        _add_work(served, job.org, job.tier, job.work_s)
    # At most max_queue_requests candidates under fair-share admission.
    while waiting:
        reserved: dict[str, dict[str, float]] = {}
        candidates = []
        for j in waiting.values():
            _add_work(reserved, j.org, j.tier, j.remaining_s)
            candidates.append(AdmissionRequest(
                request_id=j.chunk_id,
                attempt_id=j.attempt_id,
                origin_org=j.org,
                receiver_org=site.owner or j.org,
                tier=j.tier,
                data_class=j.data_class,
                model_profile=j.model_profile,
                reserved_work_units=j.remaining_s,
                deadline=None,
                authorized=True,
                policy_eligible=True,
            ))
        snapshot = AdmissionSnapshot(
            now=now,
            window_started_at=window_started,
            capacity_work_units=capacity,
            outstanding_work_units=sum(j.remaining_s for j in waiting.values()),
            queued_requests=len(waiting),
            reserved_by_org_tier=reserved,
            served_by_org_tier=served,
            pending_by_org_tier=reserved,
            seen_attempt_ids=frozenset(waiting),
        )
        chosen = select_next(candidates, snapshot, policy)
        if chosen is None:
            raise RuntimeError(f"fair-share dispatch received inconsistent queue at {site.id}")
        job = waiting.pop(chosen)
        yield job
        if job.remaining_s > 0:
            return
        _add_work(served, job.org, job.tier, job.work_s)


def _attempt_reason(decision) -> str:
    if decision.placed:
        return "accepted"
    eligible = [c for c in decision.candidates if c.eligible]
    if decision.outcome == "uitgesteld":
        reasons = {c.admission_reason for c in eligible}
        for reason in ("capacity_exhausted", "queue_full", "local_protection", "critical_reserve",
                       "fair_share_wait", "provider_unavailable", "invalid_request"):
            if reason in reasons:
                return reason
        return "local_protection"
    if not decision.candidates or any(
        c.excluded and all("no capacity" in reason for reason in c.excluded)
        for c in decision.candidates
    ):
        return "provider_unavailable"
    return "policy_denied"


def _observe(
    attempts: list[AttemptObservation], workload_id: str, attempt_id: str, provider_id: str | None,
    state: str, reason_code: str, completed_ref_work: float = 0.0, on_time: bool | None = None
) -> None:
    attempts.append(AttemptObservation(
        event_sequence=len(attempts) + 1,
        workload_id=workload_id,
        request_id=workload_id,
        attempt_id=attempt_id,
        provider_id=provider_id,
        state=state,
        completed_ref_work=completed_ref_work,
        completed_at=None,  # relative slots have no meaningful UTC timestamp
        on_time=on_time,
        execution_mode="mock",
        measurement_source="simulator",
        reason_code=reason_code,
    ))


def _hash_inputs(world: World, scenario: dict) -> dict[str, str]:
    inputs = [Path("network.yaml"), Path("policy.yaml"), Path("scenarios.yaml"), Path(scenario["demand"])]
    hashes = {str(p): hashlib.sha256((catalog.DATA_DIR / p).read_bytes()).hexdigest() for p in inputs}
    # A caller may supply a replaced/custom World instead of the default catalogues.
    # Fingerprint the actual effective inputs in addition to those source-file hashes.
    effective = json.dumps(asdict(world), sort_keys=True, default=sorted)
    hashes["effective_world"] = hashlib.sha256(effective.encode()).hexdigest()
    return hashes


def _execution_metadata(scenario: str, mode: str) -> dict:
    timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=catalog.REPO_ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
        dirty = bool(subprocess.check_output(
            ["git", "status", "--porcelain", "--", "tooling/inferentienet", "data", "tooling/tests"],
            cwd=catalog.REPO_ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip())
    except (OSError, subprocess.CalledProcessError):
        commit, dirty = None, None
    run_id = hashlib.sha256(f"{timestamp}:{commit}:{scenario}:{mode}".encode()).hexdigest()[:20]
    return {
        "run_id": run_id, "commit_sha": commit, "code_dirty": dirty, "generated_at": timestamp,
        "runtime": {"python": platform.python_version(), "PyYAML": version("PyYAML"),
                    "jsonschema": version("jsonschema")},
        "command": shlex.join(getattr(sys, "orig_argv", sys.argv)),
    }


def run(
    world: World,
    scenario_id: str,
    mode: str | None = None,
    chunk_s: float = 300.0,
    drain_slots: int = 32,
) -> SimResult:
    scenario = scenario_by_id(scenario_id)
    mode = mode or world.policy.coordination.mode
    execution_metadata = _execution_metadata(scenario_id, mode)
    input_hashes = _hash_inputs(world, scenario)
    if mode not in ("naive", "coordinated", "fair-share"):
        raise ValueError(f"unknown simulation mode {mode!r}")
    if not math.isfinite(chunk_s) or chunk_s <= 0 or drain_slots < 0:
        raise ValueError("chunk_s must be positive and drain_slots non-negative")
    demand = catalog.read_demand(catalog.DATA_DIR / scenario["demand"])
    rows, windows = apply_overlays(demand, scenario["overlays"])
    arrivals = make_chunks(rows, world, chunk_s)
    offered = _offered_manifest(arrivals, world)
    offered_by_id = {row.workload_id: row for row in offered}
    attempts: list[AttemptObservation] = []
    completed_ledger: list[LedgerEntry] = []
    net, pol = world.network, world.policy
    slot_s = pol.slot_seconds

    queues: dict[str, list[Job]] = {site_id: [] for site_id in net.sites}
    pending: list[Chunk] = []
    records: list[Record] = []
    jobs_by_record: dict[int, Job] = {}
    site_slots: list[dict] = []
    ledger: list[LedgerEntry] = []

    window_started = -1.0
    served_by_site: dict[str, dict[str, dict[str, float]]] = {}
    for t in range(DAY_SLOTS + drain_slots):
        # The slot model approximates any within-slot window boundary at the next slot.
        now = t * slot_s
        if mode == "fair-share":
            window = math.floor(now / pol.fair_share.window_seconds) * pol.fair_share.window_seconds
            if window != window_started:
                window_started = window
                served_by_site = {sid: {} for sid in net.sites}
        hour = (t % DAY_SLOTS) / 4
        snaps: dict[str, SiteSnapshot] = {}
        for site in net.sites.values():
            snap = SiteSnapshot(
                capacity_s=site.rate(hour, windows.get(site.id, ())) * slot_s,
                reserved_by_org_tier={} if mode == "fair-share" else None,
                now=now,
                window_started_at=window_started if mode == "fair-share" else now,
                served_by_org_tier=served_by_site.get(site.id, {}),
            )
            for job in queues[site.id]:
                snap.add(job.priority, job.remaining_s, job.external, job.tier,
                         job.org if mode == "fair-share" else None)
                if mode == "fair-share" and job.started:
                    snap.pending_by_org_tier[job.org][job.tier] -= job.remaining_s
                    snap.queued_requests -= 1
            snaps[site.id] = snap

        todo = pending + (arrivals.get(t, []) if t < DAY_SLOTS else [])
        pending = []
        todo.sort(key=lambda c: (pol.tiers[c.request.tier].priority, c.arrival_slot, c.seq))
        dispatch_arrivals = _fair_arrivals(todo, world, offered_by_id) if mode == "fair-share" else todo
        for chunk in dispatch_arrivals:
            decision = route(chunk.request, snaps, world, mode=mode)
            attempt_id = f"{chunk.chunk_id}:attempt-{chunk.attempts + 1}"
            _observe(attempts, chunk.chunk_id, attempt_id, decision.site,
                     "queued" if decision.placed else "rejected", _attempt_reason(decision))
            if decision.outcome == "uitgesteld":
                chunk.attempts += 1
                pending.append(chunk)
                continue
            record = Record(
                chunk_id=chunk.chunk_id,
                workload_id=chunk.workload_id,
                arrival_slot=chunk.arrival_slot,
                routed_slot=t,
                org=chunk.request.org,
                tier=chunk.request.tier,
                data_class=chunk.request.data_class,
                task=chunk.request.task,
                model_class=decision.model_class,
                outcome=decision.outcome,
                site=decision.site or "",
                model=decision.model or "",
                work_s=decision.work_s,
                est_delay_s=decision.est_delay_s,
                realized_delay_s=None,
                cost_eur=decision.cost_eur,
                deferrals=chunk.attempts,
                reason=decision.steps[-1],
            )
            records.append(record)
            if not decision.placed:
                continue
            tier = pol.tiers[chunk.request.tier]
            external = decision.relation != "eigen"
            job = Job(
                seq=chunk.seq,
                chunk_id=chunk.chunk_id,
                org=chunk.request.org,
                tier=tier.id,
                priority=tier.priority,
                site=decision.site,
                relation=decision.relation,
                arrival_slot=chunk.arrival_slot,
                work_s=decision.work_s,
                remaining_s=decision.work_s,
                external=external,
                attempt_id=attempt_id,
                data_class=chunk.request.data_class,
                model_profile=decision.model_class,
            )
            queues[decision.site].append(job)
            jobs_by_record[len(records) - 1] = job
            snaps[decision.site].add(tier.priority, decision.work_s, external, tier.id,
                                     chunk.request.org if mode == "fair-share" else None)
            if external:
                site = net.sites[decision.site]
                ledger.append(
                    entry(
                        t, chunk.chunk_id, chunk.request.org, site, decision.relation, tier, decision.work_s
                    )
                )

        for site in net.sites.values():
            capacity = snaps[site.id].capacity_s
            rate = capacity / slot_s if capacity else 0.0
            queue = sorted(queues[site.id], key=lambda j: (j.priority, j.arrival_slot, j.seq))
            used = external_used = 0.0
            dispatch_order = (
                _fair_dispatch(queue, site, capacity, world, t, served_by_site[site.id], window_started)
                if mode == "fair-share" else queue
            )
            for job in dispatch_order:
                if used >= capacity:
                    break
                if not job.started:
                    job.started = True
                    _observe(attempts, job.chunk_id, job.attempt_id, site.id, "running", "accepted")
                served = min(job.remaining_s, capacity - used)
                used += served
                job.remaining_s -= served
                if job.external:
                    external_used += served
                if job.remaining_s <= 1e-9:
                    job.remaining_s = 0.0
                    finish = t * slot_s + used / rate
                    overhead = net.transfer_overhead_s.get(job.relation, 0.0) if job.external else 0.0
                    job.delay_s = max(0.0, finish - (job.arrival_slot + 1) * slot_s) + overhead
                    on_time = job.delay_s <= pol.tiers[job.tier].max_delay_s
                    _observe(attempts, job.chunk_id, job.attempt_id, site.id, "completed", "completed",
                             offered_by_id[job.chunk_id].offered_ref_work, on_time)
                    if job.external:
                        completed_ledger.append(entry(t, job.chunk_id, job.org, site, job.relation,
                                                      pol.tiers[job.tier], job.work_s))
            queues[site.id] = [j for j in queue if j.remaining_s > 0]
            site_slots.append(
                {
                    "slot": t,
                    "site": site.id,
                    "capacity_s": round(capacity, 3),
                    "served_s": round(used, 3),
                    "external_served_s": round(external_used, 3),
                    "backlog_s": round(sum(j.remaining_s for j in queues[site.id]), 3),
                    "utilisation": round(used / capacity, 4) if capacity else None,
                }
            )
        if t >= DAY_SLOTS and not pending and not any(queues.values()):
            break

    for index, job in jobs_by_record.items():
        records[index].realized_delay_s = job.delay_s
    for chunk in pending:
        records.append(
            Record(
                chunk.chunk_id,
                chunk.workload_id,
                chunk.arrival_slot,
                -1,
                chunk.request.org,
                chunk.request.tier,
                chunk.request.data_class,
                chunk.request.task,
                chunk.request.model_class or "",
                "uitgesteld",
                "",
                "",
                0.0,
                0.0,
                None,
                0.0,
                chunk.attempts,
                "still deferred at the end of the simulation",
            )
        )
    result = SimResult(
        scenario_id, mode, records, site_slots, ledger, offered=offered, attempts=attempts,
        completed_ledger=completed_ledger,
        parameters={"chunk_s": chunk_s, "drain_slots": drain_slots, "slot_seconds": slot_s,
                    "policy_version": pol.version,
                    "delay_norm_s_by_tier": {tier.id: tier.max_delay_s for tier in pol.tiers.values()},
                    "offered_rule": "default-model-reference-work-v1", "seed": None},
        input_hashes=input_hashes,
        execution_metadata=execution_metadata,
    )
    result.summary = summarise(result, world)
    return result


def _weighted_mean(pairs: list[tuple[float, float]]) -> float | None:
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else None


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]



OUTCOME_BUCKETS = ("on_time_complete", "late_complete", "rejected", "failed", "cancelled",
                   "remaining", "unknown")


def _original_metrics(result: SimResult, world: World) -> dict:
    """All-or-nothing original chunks. Do not count placement or retries as delivery."""
    by_id = {r.chunk_id: r for r in result.records}
    groups: dict[str, dict[str, list[float]]] = {}
    total = {bucket: [] for bucket in OUTCOME_BUCKETS}
    for original in result.offered:
        rec = by_id.get(original.workload_id)
        if rec is not None and rec.realized_delay_s is not None:
            norm = world.policy.tiers[original.tier].max_delay_s
            bucket = "on_time_complete" if rec.realized_delay_s <= norm else "late_complete"
        elif rec is not None and rec.outcome == "geweigerd":
            bucket = "rejected"
        else:
            bucket = "remaining"
        key = f"{original.origin_org}/{original.tier}"
        group = groups.setdefault(key, {b: [] for b in OUTCOME_BUCKETS})
        group[bucket].append(original.offered_ref_work)
        total[bucket].append(original.offered_ref_work)

    def metrics(values: dict[str, list[float]]) -> dict:
        buckets = {k: {"chunks": len(v), "ref_work": math.fsum(v)} for k, v in values.items()}
        offered = math.fsum(work for group in values.values() for work in group)
        on_time = buckets["on_time_complete"]["ref_work"]
        return {
            "total_original_offered_ref_work": offered,
            "original_chunks": sum(x["chunks"] for x in buckets.values()),
            "on_time_completed_original_ref_work": on_time,
            "primary_on_time_share": on_time / offered if offered else None,
            "outcomes": buckets,
        }

    return {"totals": metrics(total), "by_org_tier": {k: metrics(v) for k, v in sorted(groups.items())}}


def summarise(result: SimResult, world: World) -> dict:
    pol, net = world.policy, world.network
    placed = [r for r in result.records if r.site]
    finished = [r for r in placed if r.realized_delay_s is not None]

    org_tier: dict[str, dict] = {}
    for org in net.organisations:
        for tier in pol.tiers.values():
            rs = [r for r in result.records if r.org == org and r.tier == tier.id]
            if not rs:
                continue
            done = [r for r in rs if r.site and r.realized_delay_s is not None]
            work = sum(r.work_s for r in rs if r.site)
            within = sum(r.work_s for r in done if r.realized_delay_s <= tier.max_delay_s)
            outcome_work = defaultdict(float)
            for r in rs:
                if r.site:
                    outcome_work[r.outcome] += r.work_s
            mean = _weighted_mean([(r.realized_delay_s, r.work_s) for r in done])
            p95 = _p95([r.realized_delay_s for r in done])
            org_tier[f"{org}/{tier.id}"] = {
                "chunks": len(rs),
                "gpu_hours_ref": round(work / 3600, 3),
                "mean_delay_s": round(mean, 1) if mean is not None else None,
                "p95_delay_s": round(p95, 1) if p95 is not None else None,
                "within_norm_share": round(within / work, 4) if work else None,
                "work_share": {k: round(v / work, 4) for k, v in sorted(outcome_work.items())}
                if work
                else {},
                "deferred_chunks": sum(1 for r in rs if r.deferrals > 0),
                "refused_chunks": sum(1 for r in rs if r.outcome == "geweigerd"),
                "unfinished_chunks": sum(
                    1 for r in rs if r.outcome == "uitgesteld" or (r.site and r.realized_delay_s is None)
                ),
            }

    sites: dict[str, dict] = {}
    for site in net.sites.values():
        slots = [s for s in result.site_slots if s["site"] == site.id]
        day = [s for s in slots if s["slot"] < DAY_SLOTS]
        capacity = sum(s["capacity_s"] for s in day)
        served_day = sum(s["served_s"] for s in day)
        served = sum(s["served_s"] for s in slots)
        external = sum(s["external_served_s"] for s in slots)
        # The site's own users in the time-sensitive tiers (kritiek, interactief): the people that
        # receiving protection is meant to protect.
        own = [
            r
            for r in finished
            if r.site == site.id and r.org == site.owner and pol.tiers[r.tier].objective == "time"
        ]
        own_mean = _weighted_mean([(r.realized_delay_s, r.work_s) for r in own])
        own_work = sum(r.work_s for r in own)
        own_within = sum(r.work_s for r in own if r.realized_delay_s <= pol.tiers[r.tier].max_delay_s)
        sites[site.id] = {
            "utilisation": round(served_day / capacity, 4) if capacity else None,
            "external_share": round(external / served, 4) if served else None,
            "own_users_mean_delay_s": round(own_mean, 1) if own_mean is not None else None,
            "own_users_within_norm_share": round(own_within / own_work, 4) if own_work else None,
            "peak_backlog_s": round(max((s["backlog_s"] for s in slots), default=0.0), 1),
        }

    total_work = sum(r.work_s for r in placed)
    migrated = [r for r in placed if r.outcome != "lokaal"]
    within_total = 0.0
    for r in finished:
        if r.realized_delay_s <= pol.tiers[r.tier].max_delay_s:
            within_total += r.work_s
    mean_all = _weighted_mean([(r.realized_delay_s, r.work_s) for r in finished])
    totals = {
        "chunks": len(result.records),
        "gpu_hours_ref": round(total_work / 3600, 3),
        "migrated_chunks": len(migrated),
        "migrated_work_share": round(sum(r.work_s for r in migrated) / total_work, 4) if total_work else 0.0,
        "mean_delay_s": round(mean_all, 1) if mean_all is not None else None,
        "within_norm_share": round(within_total / total_work, 4) if total_work else None,
        "deferred_chunks": sum(1 for r in result.records if r.deferrals > 0),
        "refused_chunks": sum(1 for r in result.records if r.outcome == "geweigerd"),
        "unfinished_chunks": sum(
            1 for r in result.records if r.outcome == "uitgesteld" or (r.site and r.realized_delay_s is None)
        ),
        "federation_eur": round(sum(e.amount_eur for e in result.ledger if e.relation == "federatie"), 2),
        "external_eur": round(sum(e.amount_eur for e in result.ledger if e.relation != "federatie"), 2),
    }
    return {
        "scenario": result.scenario,
        "mode": result.mode,
        "totals": totals,
        "org_tier": org_tier,
        "sites": sites,
        "settlement": net_positions(result.ledger, list(net.organisations)),
        "completed_settlement": net_positions(result.completed_ledger, list(net.organisations)),
        "evaluation": _original_metrics(result, world),
        "measurement_source": "simulator",
        "limitations": [
            "Fictional reference GPU-seconds, not measured GPU time or energy.",
            "Delay relative to end of arrival slot, not TTFT.",
            "Legacy ledger/settlement is placement-based; completed_settlement is completion-based.",
            "Fair-share slot admission limits scheduled work; not live outstanding capacity.",
        ],
    }


def write_outputs(result: SimResult, out_dir: Path, suffix: str = "") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / f"decisions{suffix}.csv").open("w", encoding="utf-8", newline="") as fh:
        fields = list(asdict(result.records[0]).keys()) if result.records else []
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for record in result.records:
            writer.writerow(asdict(record))
    with (out_dir / f"sites{suffix}.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(result.site_slots[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result.site_slots)
    with (out_dir / f"ledger{suffix}.csv").open("w", encoding="utf-8", newline="") as fh:
        fields = list(LedgerEntry.__dataclass_fields__)
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for e in result.ledger:
            writer.writerow(e.to_dict())
    for label, rows in (("offered", result.offered), ("attempts", result.attempts)):
        with (out_dir / f"{label}{suffix}.jsonl").open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(asdict(row), ensure_ascii=False) + "\n")
    with (out_dir / f"completed-ledger{suffix}.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(LedgerEntry.__dataclass_fields__), lineterminator="\n")
        writer.writeheader()
        writer.writerows(e.to_dict() for e in result.completed_ledger)
    (out_dir / f"summary{suffix}.json").write_text(
        json.dumps(result.summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    manifest = {
        "schema_version": "0.1.0",
        **(result.execution_metadata or _execution_metadata(result.scenario, result.mode)),
        "scenario": result.scenario, "mode": result.mode,
        "input_hashes": result.input_hashes, "policy_version": result.parameters.get("policy_version"),
        "parameters": result.parameters,
        "units": {"work": "reference_gpu_seconds", "delay": "seconds_after_arrival_slot_end",
                  "currency": "EUR_fictional"},
        "measurement_source": "simulator",
        "artifacts": [f"{name}{suffix}.{ext}" for name, ext in (
            ("offered", "jsonl"), ("attempts", "jsonl"), ("summary", "json"),
            ("decisions", "csv"), ("sites", "csv"), ("ledger", "csv"), ("completed-ledger", "csv")
        )],
    }
    (out_dir / f"manifest{suffix}.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _fmt(value, pattern: str = "{:.0f}") -> str:
    return "-" if value is None else pattern.format(value)


def print_summary(summary: dict) -> None:
    t = summary["totals"]
    print(f"Scenario '{summary['scenario']}', mode '{summary['mode']}'")
    print(
        f"  work {t['gpu_hours_ref']:.1f} ref GPU-h in {t['chunks']} chunks"
        f" | mean delay {_fmt(t['mean_delay_s'])} s"
        f" | within norm {_fmt(t['within_norm_share'], '{:.0%}')} | moved {t['migrated_work_share']:.0%}"
    )
    print(
        f"  deferred {t['deferred_chunks']} | refused {t['refused_chunks']}"
        f" | unfinished {t['unfinished_chunks']}"
        f" | federation EUR {t['federation_eur']:.2f} | external EUR {t['external_eur']:.2f}"
    )
    primary = summary["evaluation"]["totals"]
    print(f"  on-time original offered work: {_fmt(primary['primary_on_time_share'], '{:.2%}')}"
          f" ({primary['on_time_completed_original_ref_work']:.1f} / "
          f"{primary['total_original_offered_ref_work']:.1f} reference work)")
    print("\n  org/tier                  mean s   p95 s  in norm  lokaal  federatie  extern")
    for key, v in summary["org_tier"].items():
        share = v["work_share"]
        print(
            f"  {key:24} {_fmt(v['mean_delay_s']):>7} {_fmt(v['p95_delay_s']):>7} "
            f"{_fmt(v['within_norm_share'], '{:.0%}'):>8} {share.get('lokaal', 0):>7.0%} "
            f"{share.get('federatie', 0):>10.0%} {share.get('extern', 0):>7.0%}"
        )
    print("\n  site           utilisation  external share  own users: mean delay s  in norm  peak backlog s")
    for key, v in summary["sites"].items():
        print(
            f"  {key:14} {_fmt(v['utilisation'], '{:.0%}'):>11} {_fmt(v['external_share'], '{:.0%}'):>15} "
            f"{_fmt(v['own_users_mean_delay_s']):>24} {_fmt(v['own_users_within_norm_share'], '{:.0%}'):>8}"
            f" {_fmt(v['peak_backlog_s']):>15}"
        )
    print("\n  settlement      supplied GPU-h  used GPU-h  receivable  payable  external   net EUR")
    for org, v in summary["settlement"].items():
        print(
            f"  {org:14} {v['supplied_gpu_hours']:>15.2f} {v['used_gpu_hours']:>11.2f}"
            f" {v['receivable_eur']:>11.2f} {v['payable_eur']:>8.2f} {v['external_eur']:>9.2f}"
            f" {v['net_eur']:>9.2f}"
        )


def print_comparison(naive: dict, coordinated: dict) -> None:
    print(f"Scenario '{naive['scenario']}': naive versus coordinated routing\n")
    rows = [
        ("mean delay, all work (s)", "mean_delay_s", "{:.0f}"),
        ("work within its norm", "within_norm_share", "{:.0%}"),
        ("work run elsewhere", "migrated_work_share", "{:.0%}"),
        ("chunks moved", "migrated_chunks", "{:.0f}"),
        ("chunks deferred at least once", "deferred_chunks", "{:.0f}"),
        ("paid to research/commercial (EUR)", "external_eur", "{:.2f}"),
    ]
    print(f"  {'':40} {'naive':>12} {'coordinated':>12}")
    for label, key, pattern in rows:
        print(
            f"  {label:40} {_fmt(naive['totals'][key], pattern):>12}"
            f" {_fmt(coordinated['totals'][key], pattern):>12}"
        )
    print("\n  Per site: own users (kritiek + interactief) within norm, and share of work done for others")
    print(f"  {'site':14} {'own in norm':>12} {'coordinated':>12} {'for others':>11} {'coordinated':>12}")
    for site, v in naive["sites"].items():
        c = coordinated["sites"][site]
        print(
            f"  {site:14} {_fmt(v['own_users_within_norm_share'], '{:.0%}'):>12}"
            f" {_fmt(c['own_users_within_norm_share'], '{:.0%}'):>12}"
            f" {_fmt(v['external_share'], '{:.0%}'):>11} {_fmt(c['external_share'], '{:.0%}'):>12}"
        )
    print("\n  Per organisation and tier: mean delay (s) and work within norm")
    print(f"  {'org/tier':24} {'naive':>8} {'in norm':>8} {'coord.':>8} {'in norm':>8}")
    for key, v in naive["org_tier"].items():
        c = coordinated["org_tier"].get(key, {})
        print(
            f"  {key:24} {_fmt(v['mean_delay_s']):>8} {_fmt(v['within_norm_share'], '{:.0%}'):>8}"
            f" {_fmt(c.get('mean_delay_s')):>8} {_fmt(c.get('within_norm_share'), '{:.0%}'):>8}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Simulate a day of demand on the federated network.")
    parser.add_argument("--scenario", default="werkdag", help="scenario id from data/scenarios.yaml")
    parser.add_argument("--mode", choices=["naive", "coordinated", "fair-share"], default=None)
    parser.add_argument(
        "--compare", action="store_true", help="run naive, coordinated and fair-share on identical demand"
    )
    parser.add_argument("--chunk", type=float, default=300.0, help="chunk size in reference GPU-seconds")
    parser.add_argument("--out", type=Path, default=None, help="directory for decisions/sites/ledger CSVs")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = parser.parse_args(argv)

    world = load_world()
    if args.compare:
        naive = run(world, args.scenario, "naive", args.chunk)
        coordinated = run(world, args.scenario, "coordinated", args.chunk)
        fair_share = run(world, args.scenario, "fair-share", args.chunk)
        if args.out:
            write_outputs(naive, args.out, "-naive")
            write_outputs(coordinated, args.out, "-coordinated")
            write_outputs(fair_share, args.out, "-fair-share")
        if args.json:
            print(json.dumps({"naive": naive.summary, "coordinated": coordinated.summary,
                              "fair-share": fair_share.summary}, indent=2))
        else:
            print_comparison(naive.summary, coordinated.summary)
            print("\nAll original offered work (identical denominator):")
            for result in (naive, coordinated, fair_share):
                totals = result.summary["evaluation"]["totals"]
                print(f"  {result.mode:12} {_fmt(totals['primary_on_time_share'], '{:.2%}'):>8}"
                      f"  remaining chunks {totals['outcomes']['remaining']['chunks']}")
            print()
            print_summary(fair_share.summary)
        return 0
    result = run(world, args.scenario, args.mode, args.chunk)
    if args.out:
        write_outputs(result, args.out)
    if args.json:
        print(json.dumps(result.summary, indent=2, ensure_ascii=False))
    else:
        print_summary(result.summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
