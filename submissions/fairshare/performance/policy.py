"""Optional slot planner. Receiver admission and execution stay in the shared simulator."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass

from inferentienet import simulate
from inferentienet.admission import AdmissionDecision
from inferentienet.model import Model, Site, World
from inferentienet.router import (
    Candidate,
    Decision,
    Request,
    SiteSnapshot,
    _decision,
    hard_exclusions,
    planning_admission,
    route,
)


@dataclass(frozen=True)
class Policy:
    name: str
    order: str = "deadline"
    routing: str = "pack"
    hold: float = 1.0
    forecast: float = 0.0
    age_slots: int = 0
    age_work: float = 300.0
    quantum: float = 300.0


RECOMMENDED = "deadline-spread"
CONFIGS = {p.name: p for p in (
    Policy("weighted-fifo", order="fifo", routing="native", hold=0),
    Policy("deadline-local", routing="native", hold=0),
    Policy("deadline-spread", routing="spread", hold=0),
    Policy("spread-protect", routing="spread"),
    Policy("spread-forecast", routing="spread", hold=0, forecast=0.5),
    Policy("spread-aged", routing="spread", age_slots=8),
    Policy("spread-aged-wide", routing="spread", age_slots=8, age_work=900),
    Policy("spread-aged-max", routing="spread", age_slots=8, age_work=1800),
    Policy("deadline-pack", hold=0),
    Policy("deadline-protect"),
    Policy("deadline-half-hold", hold=0.5),
    Policy("deadline-forecast", forecast=0.5),
    Policy("deadline-aged", age_slots=8),
    Policy("deadline-aged-early", age_slots=4),
    Policy("deadline-aged-wide", age_slots=8, age_work=900),
    Policy("edf-protect", order="edf"),
    Policy("drr-protect", order="drr"),
    Policy("drr-fine", order="drr", quantum=100),
    Policy("fifo-protect", order="fifo"),
)}


@dataclass(frozen=True)
class Destination:
    site: Site
    model: Model
    relation: str


class Planner:
    def __init__(self, world: World, policy: Policy):
        self.world = world
        self.policy = policy
        self.catalog: dict[tuple, tuple[Destination, ...]] = {}
        self.remaining: dict[str, float] = {}
        self.forecast: dict[str, float] = {}
        self.admissions: dict[tuple, tuple[int, AdmissionDecision]] = {}
        self.slot = 0
        self.counters: dict[str, int] = defaultdict(int)

    def destinations(self, request: Request) -> tuple[Destination, ...]:
        """Cache static model and policy checks for this immutable replay catalogue."""
        key = (request.org, request.tier, request.data_class, request.model_class)
        if key not in self.catalog:
            net = self.world.network
            choices = []
            for site in net.sites.values():
                model = net.model_for(site, request.model_class)
                relation = net.relation(request.org, site)
                if model is not None and not hard_exclusions(request, site, relation, self.world):
                    choices.append(Destination(site, model, relation))
            self.catalog[key] = tuple(choices)
        return self.catalog[key]

    def _sole_site(self, chunk: simulate.Chunk) -> Destination | None:
        choices = self.destinations(chunk.request)
        return choices[0] if len(choices) == 1 else None

    def _order(
        self, chunks: list[simulate.Chunk], offered: dict[str, simulate.OfferedWork],
    ) -> Iterator[simulate.Chunk]:
        """Weighted reference-work service among organisation heads within each band."""
        weights = self.world.policy.fair_share.org_weights
        groups: dict[str, deque[simulate.Chunk]] = defaultdict(deque)
        for chunk in chunks:
            groups[chunk.request.org].append(chunk)
        if self.policy.order == "edf":
            yield from sorted(chunks, key=lambda c: (c.arrival_slot, c.seq))
            return
        if self.policy.order == "drr":
            deficit = dict.fromkeys(groups, 0.0)
            active = deque(sorted(groups))
            while active:
                org = active.popleft()
                deficit[org] += self.policy.quantum * weights[org]
                group = groups[org]
                while group and offered[group[0].chunk_id].offered_ref_work <= deficit[org]:
                    chunk = group.popleft()
                    deficit[org] -= offered[chunk.chunk_id].offered_ref_work
                    yield chunk
                if group:
                    active.append(org)
            return
        charge = dict.fromkeys(groups, 0.0)
        while groups:
            org = min(groups, key=lambda org: (charge[org] / weights[org], org))
            chunk = groups[org].popleft()
            charge[org] += offered[chunk.chunk_id].offered_ref_work
            if not groups[org]:
                del groups[org]
            yield chunk

    def arrivals(
        self, todo: list[simulate.Chunk], world: World, offered: dict[str, simulate.OfferedWork],
    ) -> Iterator[simulate.Chunk]:
        self.admissions.clear()
        tiers = sorted(world.policy.tiers.values(), key=lambda tier: tier.priority)
        critical = [c for c in todo if c.request.tier == "kritiek"]
        yield from simulate._fair_arrivals(critical, world, offered)

        constrained: dict[str, float] = defaultdict(float)
        fresh: dict[str, float] = defaultdict(float)
        for chunk in todo:
            req = chunk.request
            if req.tier != "kritiek" and (dest := self._sole_site(chunk)):
                work = dest.model.ref_gpu_seconds(req.tokens_in, req.tokens_out)
                constrained[dest.site.id] += work
                if chunk.arrival_slot == self.slot:
                    fresh[dest.site.id] += work
        self.remaining = constrained.copy()
        for tier in tiers:
            if tier.id == "kritiek":
                continue
            chunks = [c for c in todo if c.request.tier == tier.id]
            # Pay a bounded amount of old debt per active organisation before fresh work.
            aged = set()
            budget: dict[str, float] = defaultdict(float)
            if self.policy.age_slots:
                for chunk in self._order(chunks, offered):
                    org = chunk.request.org
                    if self.slot - chunk.arrival_slot >= self.policy.age_slots and budget[org] < (
                        self.policy.age_work * world.policy.fair_share.org_weights[org]
                    ):
                        aged.add(chunk.chunk_id)
                        budget[org] += offered[chunk.chunk_id].offered_ref_work
                        yield from self._offer(chunk)
            regular = [c for c in chunks if c.chunk_id not in aged]
            if self.policy.order == "fifo":
                bands = (regular,)
            else:
                viable, late = [], []
                for chunk in regular:
                    elapsed_slots = self.slot - chunk.arrival_slot
                    deadline_band = elapsed_slots * world.policy.slot_seconds <= tier.max_delay_s
                    (viable if deadline_band else late).append(chunk)
                bands = (viable, late)
            for band in bands:
                for chunk in self._order(band, offered):
                    yield from self._offer(chunk)
        self.forecast = {
            site: 0.5 * self.forecast.get(site, 0) + 0.5 * fresh.get(site, 0)
            for site in world.network.sites
        }

    def _offer(self, chunk: simulate.Chunk) -> Iterator[simulate.Chunk]:
        yield chunk
        if dest := self._sole_site(chunk):
            req = chunk.request
            site = dest.site.id
            work = dest.model.ref_gpu_seconds(req.tokens_in, req.tokens_out)
            self.remaining[site] = max(0, self.remaining[site] - work)

    def pick(self, chunk: simulate.Chunk, snapshots: dict[str, SiteSnapshot]) -> Decision:
        req = chunk.request
        self.counters["planning_calls"] += 1
        if req.tier == "kritiek" or self.policy.routing == "native":
            return route(req, snapshots, self.world, mode="fair-share")

        tier = self.world.policy.tiers[req.tier]
        slot_s = self.world.policy.slot_seconds
        candidates = []
        hold_blocked = []
        destinations = self.destinations(req)
        for dest in destinations:
            site, relation = dest.site, dest.relation
            snap = snapshots[site.id]
            cand = Candidate(site.id, relation, dest.model.id)
            candidates.append(cand)
            if not math.isfinite(snap.capacity_s) or snap.capacity_s <= 0:
                cand.protected = cand.admission_reason = "provider_unavailable"
                continue
            work = dest.model.ref_gpu_seconds(req.tokens_in, req.tokens_out)
            # Cheap monotone rejection filters. All prospective placements still run
            # through the original receiver-policy adapter.
            if work > snap.capacity_s - snap.total_load_s:
                cand.protected = cand.admission_reason = "capacity_exhausted"
                continue
            # Within a replay slot each site snapshot is append-only. A changed
            # queue count invalidates the last result for that request shape.
            key = (site.id, req.org, req.tier, req.data_class, req.model_class, work)
            cached = self.admissions.get(key)
            if cached is not None and cached[0] == snap.queued_requests:
                admission = cached[1]
                self.counters["receiver_cache_hits"] += 1
            else:
                self.counters["receiver_checks"] += 1
                admission = planning_admission(req, snap, site, work, self.world, req.model_class)
                self.admissions[key] = (snap.queued_requests, admission)
            cand.admission_reason = admission.reason_code
            if not admission.allowed:
                cand.protected = admission.reason_code
                continue
            cand.borrowed = admission.borrowed
            cand.work_s = work
            rate = snap.capacity_s / slot_s
            cand.est_delay_s = (
                max(0, (self.slot - chunk.arrival_slot - 1) * slot_s + (
                    snap.load_ahead(tier.priority) + work
                ) / rate)
                + self.world.network.transfer_overhead_s.get(relation, 0.0)
            )
            cand.cost_eur = site.gpu_hours(work) * site.tariff_eur_per_gpu_hour * tier.price_multiplier
            cand.utilisation_after = (snap.total_load_s + work) / snap.capacity_s
            # An extra soft hold above the receiver's hard limits, never a relaxation.
            # Ignore it when the only route is this site. Release it before the slot closes.
            hold = max(self.policy.hold * self.remaining.get(site.id, 0),
                       self.policy.forecast * self.forecast.get(site.id, 0))
            cap = snap.capacity_s * (1 - self.world.policy.fair_share.critical_reserve_share)
            critical_priority = self.world.policy.tiers["kritiek"].priority
            noncritical = snap.total_load_s - snap.load_by_priority.get(critical_priority, 0)
            spare = min(snap.capacity_s - snap.total_load_s, cap - noncritical)
            if relation != "eigen" and len(destinations) > 1 and hold and work > spare - hold:
                hold_blocked.append(cand)

        open_candidates = [
            c for c in candidates if c.admission_reason == "accepted" and c not in hold_blocked
        ]
        if hold_blocked:
            self.counters["soft_hold_candidates"] += len(hold_blocked)
            if not open_candidates:
                open_candidates = hold_blocked
                self.counters["soft_hold_releases"] += 1
        label = f"performance/{self.policy.name}"
        if not open_candidates:
            outcome = "uitgesteld" if candidates else "geweigerd"
            return _decision(req, req.model_class, label, outcome, None, tier,
                             ["No eligible receiver with available headroom."], candidates)
        in_time = [c for c in open_candidates if c.est_delay_s <= tier.max_delay_s]
        if in_time:
            chosen = min(in_time, key=lambda c: (
                c.relation != "eigen",
                -c.utilisation_after if self.policy.routing == "pack" else c.utilisation_after,
                c.cost_eur, c.site,
            ))
        else:
            chosen = min(
                open_candidates, key=lambda c: (c.est_delay_s, c.relation != "eigen", c.cost_eur, c.site),
            )
        self.counters["borrowed"] += int(chosen.borrowed)
        return _decision(req, req.model_class, label, None, chosen, tier,
                         ["Placed by deadline, local preference and receiver headroom."], candidates)
