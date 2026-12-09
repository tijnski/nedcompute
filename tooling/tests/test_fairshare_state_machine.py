"""Deterministic model-based stress checks of the pure scheduler.

The registry below is an independent test harness, not a second runtime.
No threads, wall-clock time, network, provider calls or external dependencies.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from random import Random

import pytest

from inferentienet.admission import (
    AdmissionPolicy,
    AdmissionRequest,
    AdmissionSnapshot,
    check_admission,
    select_next,
)

ORGS = ("ministerie", "uitvoering", "provincie", "gemeenten")
TIERS = ("kritiek", "interactief", "batch")
OWNER = ORGS[0]
ACTIVE = frozenset({"queued", "running", "unknown"})


def request(aid, org, tier, work, deadline=None, **changes):
    return replace(
        AdmissionRequest(
            request_id=f"request-{aid}",
            attempt_id=str(aid),
            origin_org=org,
            receiver_org=OWNER,
            tier=tier,
            data_class="vertrouwelijk",
            model_profile="middel",
            reserved_work_units=work,
            deadline=deadline,
            authorized=True,
            policy_eligible=True,
        ),
        **changes,
    )


def policy(capacity, weights, borrow_idle=True):
    return AdmissionPolicy(
        version="stress-v1",
        max_queue_requests=12,
        max_request_work_units=48,
        local_reserved_work_units=capacity // 4,
        critical_reserved_work_units=capacity // 8,
        org_weights=dict(zip(ORGS, weights, strict=True)),
        tier_order=TIERS,
        borrow_idle=borrow_idle,
        window_seconds=40,
    )


def credit(mapping, r):
    tiers = mapping.setdefault(r.origin_org, {})
    tiers[r.tier] = tiers.get(r.tier, 0) + r.reserved_work_units


def make_snapshot(registry, served, now, window, capacity):
    reserved, pending = {}, {}
    for r, state in registry.values():
        if state in ACTIVE:
            credit(reserved, r)
        if state == "queued":
            credit(pending, r)
    return AdmissionSnapshot(
        now=now,
        window_started_at=window,
        capacity_work_units=capacity,
        outstanding_work_units=sum(sum(t.values()) for t in reserved.values()),
        queued_requests=sum(state == "queued" for _, state in registry.values()),
        reserved_by_org_tier=reserved,
        served_by_org_tier=deepcopy(served),
        pending_by_org_tier=pending,
        seen_attempt_ids=frozenset(registry),
    )


def live_requests(registry, *states):
    return [r for r, state in registry.values() if state in states]


def expected_next(candidates, registry, served, p, now):
    """Independent exact rational oracle over individual attempts, not snapshot sums."""
    charged = {org: sum(served.get(org, {}).values()) for org in ORGS}
    for r in live_requests(registry, "running", "unknown"):
        charged[r.origin_org] += r.reserved_work_units
    eligible = [r for r in candidates if r.deadline is None or r.deadline > now]
    if not eligible:
        return None

    def rank(r):
        return (
            TIERS.index(r.tier),
            Fraction(charged[r.origin_org], p.org_weights[r.origin_org]),
            float("inf") if r.deadline is None else r.deadline,
            r.origin_org,
            r.request_id,
            r.attempt_id,
        )

    return min(eligible, key=rank).attempt_id


@pytest.mark.parametrize("seed", range(8))
def test_seeded_admission_lifecycle_and_capacity_changes(seed):
    rng = Random(20261209 + seed)
    weights = tuple(rng.randint(1, 4) for _ in ORGS)
    borrow_idle = seed % 2 == 0
    capacity = 128
    p = policy(capacity, weights, borrow_idle)
    registry = {}
    served = {}
    now = window = 100
    counts = Counter()

    for step in range(500):
        now += rng.randint(0, 3)
        if now >= window + p.window_seconds:
            before = make_snapshot(registry, served, now, window, capacity)
            served = {}
            window += ((now - window) // p.window_seconds) * p.window_seconds
            after = make_snapshot(registry, served, now, window, capacity)
            assert after.reserved_by_org_tier == before.reserved_by_org_tier
            assert after.outstanding_work_units == before.outstanding_work_units
            counts["rollover"] += 1

        # Only unstarted work expires. Running and ambiguous reservations
        # survive both expiration and fairness-window rollover.
        for aid, (r, state) in list(registry.items()):
            if state == "queued" and r.deadline is not None and r.deadline <= now:
                registry[aid] = (r, "cancelled")
                counts["expired"] += 1

        action = rng.randrange(100)
        snap = make_snapshot(registry, served, now, window, capacity)
        if action < 52:
            org = rng.choice(ORGS)
            tier = rng.choice(TIERS)
            work = rng.randint(1, 58)
            deadline = now + rng.randint(-1, 12) if rng.random() < 0.4 else None
            r = request(
                f"{seed}-{step}",
                org,
                tier,
                work,
                deadline,
                authorized=rng.random() >= 0.06,
                policy_eligible=rng.random() >= 0.06,
                data_class="bijzonder" if rng.random() < 0.15 else "vertrouwelijk",
            )
            if registry and rng.random() < 0.1:
                r, _ = rng.choice(list(registry.values()))
            before = deepcopy((r, snap, p))
            decision = check_admission(r, snap, p)
            assert check_admission(r, snap, p) == decision
            assert (r, snap, p) == before
            active = live_requests(registry, *ACTIVE)
            total = sum(a.reserved_work_units for a in active)
            external = sum(a.reserved_work_units for a in active if a.origin_org != OWNER)
            noncritical = sum(a.reserved_work_units for a in active if a.tier != "kritiek")
            duplicate = r.attempt_id in registry
            invalid = (
                duplicate
                or not r.authorized
                or not r.policy_eligible
                or (r.data_class == "bijzonder" and r.origin_org != OWNER)
                or (r.deadline is not None and r.deadline <= now)
                or r.reserved_work_units > p.max_request_work_units
                or snap.queued_requests >= p.max_queue_requests
                or total + r.reserved_work_units > capacity
                or (
                    r.origin_org != OWNER
                    and external + r.reserved_work_units > capacity - p.local_reserved_work_units
                )
                or (
                    r.tier != "kritiek"
                    and noncritical + r.reserved_work_units > capacity - p.critical_reserved_work_units
                )
            )
            if invalid:
                assert not decision.allowed
            if decision.allowed:
                assert decision.reason_code == "accepted"
                assert decision.reserved_work_units == r.reserved_work_units
                assert not duplicate
                assert borrow_idle or not decision.borrowed
                registry[r.attempt_id] = (r, "queued")
                assert make_snapshot(registry, served, now, window, capacity).outstanding_work_units == (
                    total + r.reserved_work_units
                )
                counts["accepted"] += 1
            else:
                assert decision.reason_code != "accepted"
                assert decision.reserved_work_units == 0
                assert not decision.borrowed
                if not duplicate:
                    registry[r.attempt_id] = (r, "rejected")
                assert make_snapshot(registry, served, now, window, capacity).outstanding_work_units == total
                counts["denied"] += 1
        elif action < 70:
            queued = live_requests(registry, "queued")
            rng.shuffle(queued)
            before = deepcopy((queued, snap, p))
            selected = select_next(queued, snap, p)
            assert selected == expected_next(queued, registry, served, p, now)
            assert selected == select_next(list(reversed(queued)), snap, p)
            assert (queued, snap, p) == before
            if selected is not None:
                r, state = registry[selected]
                assert state == "queued"
                registry[selected] = (r, "running")
                after = make_snapshot(registry, served, now, window, capacity)
                assert after.outstanding_work_units == snap.outstanding_work_units
                assert after.queued_requests == snap.queued_requests - 1
                counts["dispatched"] += 1
        elif action < 83:
            candidates = live_requests(registry, "running", "unknown")
            if candidates:
                r = rng.choice(candidates)
                registry[r.attempt_id] = (r, "completed")
                credit(served, r)
                after = make_snapshot(registry, served, now, window, capacity)
                assert after.outstanding_work_units == snap.outstanding_work_units - r.reserved_work_units
                counts["completed"] += 1
        elif action < 90:
            candidates = live_requests(registry, "running")
            if candidates:
                r = rng.choice(candidates)
                registry[r.attempt_id] = (r, "unknown")
                after = make_snapshot(registry, served, now, window, capacity)
                assert after.reserved_by_org_tier == snap.reserved_by_org_tier
                assert after.outstanding_work_units == snap.outstanding_work_units
                counts["unknown"] += 1
        elif action < 96:
            candidates = live_requests(registry, "queued")
            if candidates:
                r = rng.choice(candidates)
                registry[r.attempt_id] = (r, "cancelled")
                after = make_snapshot(registry, served, now, window, capacity)
                assert after.outstanding_work_units == snap.outstanding_work_units - r.reserved_work_units
                counts["cancelled"] += 1
        else:
            capacity = rng.choice((64, 96, 128, 160))
            p = policy(capacity, weights, borrow_idle)
            after = make_snapshot(registry, served, now, window, capacity)
            assert after.reserved_by_org_tier == snap.reserved_by_org_tier
            assert after.outstanding_work_units == snap.outstanding_work_units
            counts["capacity_change"] += 1

    assert all(counts[key] > 0 for key in ("accepted", "denied", "dispatched", "completed",
                                          "rollover", "capacity_change", "unknown"))


def test_capacity_drop_keeps_existing_reservations_dispatchable():
    p = policy(32, (1, 1, 1, 1))
    running = request("running", "uitvoering", "interactief", 18, deadline=110)
    unknown = request("unknown", "provincie", "batch", 18, deadline=111)
    queued = request("queued", OWNER, "kritiek", 12)
    registry = {
        r.attempt_id: (r, state)
        for r, state in ((running, "running"), (unknown, "unknown"), (queued, "queued"))
    }
    s = make_snapshot(registry, {}, 150, 140, 32)
    assert s.outstanding_work_units == 48
    new = request("new", OWNER, "kritiek", 1)
    decision = check_admission(new, s, p)
    assert not decision.allowed and decision.reason_code == "capacity_exhausted"
    assert select_next([queued], s, p) == queued.attempt_id
    assert s.outstanding_work_units == 48
    assert s.reserved_by_org_tier["uitvoering"]["interactief"] == 18
    assert s.reserved_by_org_tier["provincie"]["batch"] == 18


def test_continuously_backlogged_weighted_dispatch_bounds_normalized_lag():
    rng = Random(122026)
    weights = (1, 2, 3, 4)
    p = replace(policy(4096, weights), max_queue_requests=320, local_reserved_work_units=0,
                critical_reserved_work_units=0)
    registry = {}
    for org in ORGS:
        for i in range(80):
            r = request(f"{org}-{i:03d}", org, "interactief", rng.randint(1, 13))
            registry[r.attempt_id] = (r, "queued")
    served = {}
    largest_quantum = max(
        Fraction(r.reserved_work_units, p.org_weights[r.origin_org])
        for r in live_requests(registry, "queued")
    )
    for i in range(120):
        queued = live_requests(registry, "queued")
        assert {r.origin_org for r in queued} == set(ORGS)
        s = make_snapshot(registry, served, 100, 100, 4096)
        chosen = select_next(queued, s, p)
        assert chosen == expected_next(queued, registry, served, p, 100)
        r, _ = registry[chosen]
        registry[chosen] = (r, "running")

        # Up to three non-preemptible jobs are in flight. Moving their charge
        # from running to served must not change the normalized fairness rank.
        def charges():
            amounts = {org: sum(served.get(org, {}).values()) for org in ORGS}
            for active in live_requests(registry, "running"):
                amounts[active.origin_org] += active.reserved_work_units
            return [Fraction(amounts[org], p.org_weights[org]) for org in ORGS]

        before = charges()
        assert max(before) - min(before) <= largest_quantum
        if (i + 1) % 3 == 0:
            for active in live_requests(registry, "running"):
                credit(served, active)
                registry[active.attempt_id] = (active, "completed")
            assert charges() == before
    assert all(sum(served[org].values()) > 0 for org in ORGS)
