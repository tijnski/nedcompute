"""Contract tests for pure receiving-side admission and weighted dispatch."""

from copy import deepcopy
from dataclasses import replace
from itertools import permutations

import pytest

from inferentienet.admission import (
    AdmissionDecision,
    AdmissionPolicy,
    AdmissionRequest,
    AdmissionSnapshot,
    check_admission,
    select_next,
)

OWNER = "ministerie"
A = "uitvoering"
B = "provincie"
C = "gemeenten"
TIER = "interactief"


def policy(**changes):
    return replace(
        AdmissionPolicy(
            version="test",
            max_queue_requests=10,
            max_request_work_units=100,
            local_reserved_work_units=20,
            critical_reserved_work_units=10,
            org_weights={OWNER: 1, A: 1, B: 1, C: 1},
            tier_order=("kritiek", "interactief", "batch"),
            borrow_idle=True,
            window_seconds=900,
        ),
        **changes,
    )


def request(org=A, work=1, **changes):
    return replace(
        AdmissionRequest(
            request_id=f"request-{org}",
            attempt_id=f"attempt-{org}",
            origin_org=org,
            receiver_org=OWNER,
            tier=TIER,
            data_class="vertrouwelijk",
            model_profile="middel",
            reserved_work_units=work,
            deadline=None,
            authorized=True,
            policy_eligible=True,
        ),
        **changes,
    )


def snapshot(reserved=None, **changes):
    reserved = reserved or {}
    return replace(
        AdmissionSnapshot(
            now=100,
            window_started_at=0,
            capacity_work_units=100,
            outstanding_work_units=sum(sum(tiers.values()) for tiers in reserved.values()),
            queued_requests=0,
            reserved_by_org_tier=reserved,
            served_by_org_tier={},
            pending_by_org_tier={},
            seen_attempt_ids=frozenset(),
        ),
        **changes,
    )


def denied(r, s, p, reason):
    assert check_admission(r, s, p) == AdmissionDecision(False, reason, 0, False)


def test_pure_determinism_and_no_mutation():
    r, s, p = request(work=25), snapshot(), policy()
    before = deepcopy((r, s, p))
    assert check_admission(r, s, p) == AdmissionDecision(True, "accepted", 25, True)
    assert check_admission(r, s, p) == check_admission(r, s, p)
    assert (r, s, p) == before


def test_policy_and_auth_before_capacity_even_for_critical():
    full = snapshot({OWNER: {"kritiek": 100}})
    r = request(tier="kritiek", data_class="bijzonder")
    denied(r, full, policy(), "policy_denied")
    denied(replace(r, data_class="vertrouwelijk", policy_eligible=False), full, policy(), "policy_denied")
    denied(replace(r, authorized=False), full, policy(), "unauthorized")
    assert check_admission(request(OWNER, data_class="bijzonder"), snapshot(), policy()).allowed
    assert check_admission(request(data_class="vertrouwelijk"), snapshot(), policy()).allowed


def test_local_and_external_bounds_cannot_be_borrowed():
    s = snapshot({A: {TIER: 80}})
    denied(request(B, tier="kritiek"), s, policy(), "local_protection")
    assert check_admission(request(OWNER, 10), s, policy()).allowed
    assert check_admission(request(OWNER, 20, tier="kritiek"), s, policy()).allowed
    denied(request(OWNER, 21, tier="kritiek"), s, policy(), "capacity_exhausted")


def test_critical_reserve_is_inside_hard_cap_and_consumption_accumulates():
    p = policy(local_reserved_work_units=0)
    s = snapshot({OWNER: {TIER: 90}})
    denied(request(OWNER, 1), s, p, "critical_reserve")
    assert check_admission(request(A, 6, tier="kritiek"), s, p).allowed
    s = snapshot({OWNER: {TIER: 90}, A: {"kritiek": 6}})
    assert check_admission(request(B, 4, tier="kritiek"), s, p).allowed
    denied(request(B, 5, tier="kritiek"), s, p, "capacity_exhausted")
    full = snapshot({OWNER: {TIER: 90}, A: {"kritiek": 6}, B: {"kritiek": 4}})
    denied(request(C, 0.1, tier="kritiek"), full, p, "capacity_exhausted")


def test_critical_already_used_does_not_create_new_capacity():
    p = policy(local_reserved_work_units=0)
    s = snapshot({OWNER: {"kritiek": 30, TIER: 60}})
    assert check_admission(request(A, 10), s, p).allowed
    denied(request(A, 11), s, p, "capacity_exhausted")


def test_queue_request_deadline_and_duplicate_limits():
    p = policy(max_queue_requests=2, max_request_work_units=5)
    denied(request(work=6), snapshot(), p, "invalid_request")
    denied(request(), snapshot(queued_requests=2), p, "queue_full")
    denied(request(deadline=100), snapshot(), p, "deadline_expired")
    r = request()
    denied(r, snapshot(seen_attempt_ids=frozenset({r.attempt_id})), p, "duplicate_attempt")
    assert check_admission(request(deadline=101), snapshot(queued_requests=1), p).allowed


@pytest.mark.parametrize(
    "change",
    [
        {"reserved_work_units": 0},
        {"reserved_work_units": -1},
        {"reserved_work_units": float("nan")},
        {"reserved_work_units": float("inf")},
        {"reserved_work_units": True},
        {"reserved_work_units": None},
        {"origin_org": "unknown"},
        {"receiver_org": "unknown"},
        {"data_class": ""},
        {"data_class": "secret"},
        {"tier": "urgent"},
        {"model_profile": ""},
        {"attempt_id": ""},
        {"deadline": float("nan")},
        {"authorized": "true"},
    ],
)
def test_invalid_request_fails_closed(change):
    denied(replace(request(), **change), snapshot(), policy(), "invalid_request")


@pytest.mark.parametrize(
    "change",
    [
        {"outstanding_work_units": 1},
        {"capacity_work_units": -1},
        {"now": float("inf")},
        {"window_started_at": 101},
        {"queued_requests": -1},
        {"reserved_by_org_tier": {A: {TIER: -1}}},
        {"served_by_org_tier": {A: {"unknown": 1}}},
        {"pending_by_org_tier": {"unknown": {TIER: 1}}},
        {"served_by_org_tier": {A: {TIER: float("nan")}}},
    ],
)
def test_invalid_snapshot_fails_closed(change):
    denied(request(), replace(snapshot(), **change), policy(), "invalid_request")


@pytest.mark.parametrize(
    "change",
    [
        {"org_weights": {OWNER: 1, A: 0}},
        {"org_weights": {OWNER: 1, A: float("inf")}},
        {"org_weights": {OWNER: 1, A: -1}},
        {"org_weights": {OWNER: 1, A: 1, "unknown": 1}},
        {"tier_order": ("batch", "kritiek", "interactief")},
        {"window_seconds": 0},
        {"critical_reserved_work_units": 101},
        {"local_reserved_work_units": -1},
        {"max_queue_requests": -1},
    ],
)
def test_invalid_policy_fails_closed(change):
    denied(request(), snapshot(), replace(policy(), **change), "invalid_request")


def test_borrowing_is_optional_and_respects_weights():
    p = policy(local_reserved_work_units=0, critical_reserved_work_units=0, borrow_idle=False,
               org_weights={OWNER: 1, A: 2, B: 1, C: 1})
    assert check_admission(request(A, 40), snapshot(), p).allowed
    denied(request(A, 41), snapshot(), p, "fair_share_wait")
    assert check_admission(request(B, 20), snapshot(), p).allowed
    denied(request(B, 21), snapshot(), p, "fair_share_wait")
    result = check_admission(request(B, 21), snapshot(), replace(p, borrow_idle=True))
    assert result.allowed and result.borrowed


def test_active_members_reclaim_future_admission_without_revoking_running_work():
    p = policy(local_reserved_work_units=0, critical_reserved_work_units=0)
    idle = snapshot({A: {TIER: 40}})
    assert check_admission(request(A, 5), idle, p).borrowed
    returned = snapshot(
        {A: {TIER: 40}, B: {TIER: 5}, C: {TIER: 5}, OWNER: {TIER: 5}},
        pending_by_org_tier={B: {TIER: 5}, C: {TIER: 5}, OWNER: {TIER: 5}},
    )
    denied(request(A, 5), returned, p, "fair_share_wait")
    assert check_admission(request(B, 10), returned, p).allowed
    assert returned.reserved_by_org_tier[A][TIER] == 40


def test_idle_pool_can_still_be_borrowed_with_other_active_members():
    p = policy(local_reserved_work_units=0, critical_reserved_work_units=0)
    s = snapshot({A: {TIER: 25}, B: {TIER: 5}}, pending_by_org_tier={B: {TIER: 5}})
    decision = check_admission(request(A, 10), s, p)
    assert decision.allowed and decision.borrowed


def test_window_boundary_resets_served_not_outstanding():
    p = policy(local_reserved_work_units=0, critical_reserved_work_units=0, borrow_idle=False)
    s = snapshot({A: {TIER: 20}}, served_by_org_tier={A: {TIER: 10}})
    denied(request(A, 5), s, p, "fair_share_wait")
    rolled = replace(s, now=900)
    assert check_admission(request(A, 5), rolled, p).allowed
    denied(request(A, 6), rolled, p, "fair_share_wait")
    assert rolled.outstanding_work_units == 20


def queued_snapshot(candidates, *, running=None, served=None, **changes):
    pending = {}
    reserved = deepcopy(running or {})
    for r in candidates:
        for mapping in (pending, reserved):
            tiers = mapping.setdefault(r.origin_org, {})
            tiers[r.tier] = tiers.get(r.tier, 0) + r.reserved_work_units
    return snapshot(
        reserved,
        queued_requests=len(candidates),
        pending_by_org_tier=pending,
        served_by_org_tier=served or {},
        seen_attempt_ids=frozenset(r.attempt_id for r in candidates),
        **changes,
    )


def test_dispatch_first_eligible_tier_and_no_second_reservation():
    candidates = [request(A, 50), request(B, 50, tier="kritiek")]
    s = queued_snapshot(candidates)
    p = policy(max_queue_requests=1)
    # Already accepted: the snapshot is at its hard cap, and the queue is full.
    denied(request(C), s, p, "queue_full")
    for ordering in permutations(candidates):
        assert select_next(list(ordering), s, p) == candidates[1].attempt_id
    assert select_next([], s, p) is None
    assert select_next(candidates, s, p) == candidates[1].attempt_id
    assert s.outstanding_work_units == 100


def test_dispatch_counts_running_work_and_favors_returning_member():
    a, b = request(A, 2), request(B, 15)
    candidates = [a, b]
    s = queued_snapshot(candidates, running={A: {TIER: 40}})
    before = deepcopy(s)
    assert select_next(candidates, s, policy()) == b.attempt_id
    assert select_next([a], s, policy()) == a.attempt_id
    assert s == before  # Running work is not cancelled or modified.


def test_dispatch_weighted_by_work_not_request_count():
    p = policy(org_weights={OWNER: 1, A: 1, B: 2, C: 1})
    a, b = request(A, 1), request(B, 4)
    s = queued_snapshot([a, b], served={A: {TIER: 8}, B: {TIER: 12}})
    assert select_next([a, b], s, p) == b.attempt_id
    assert select_next([a, b], s, policy()) == a.attempt_id


def test_dispatch_repeated_unequal_sized_jobs_approximately_match_weights():
    p = policy(org_weights={OWNER: 1, A: 1, B: 3, C: 1})
    candidates = [
        request(org, work, request_id=f"{org}-{i}", attempt_id=f"{org}-{i}")
        for org, work in [(A, 2), (B, 3)] for i in range(40)
    ]
    served = {A: {TIER: 0}, B: {TIER: 0}}
    for _ in range(30):
        s = queued_snapshot(candidates, served=served, capacity_work_units=500)
        chosen = select_next(candidates, s, p)
        r = next(r for r in candidates if r.attempt_id == chosen)
        served[r.origin_org][TIER] += r.reserved_work_units
        candidates.remove(r)
    assert abs(served[A][TIER] - served[B][TIER] / 3) <= 2


def test_dispatch_ignores_expired_unauthorized_and_unregistered_candidates():
    a = request(A, tier="kritiek", deadline=100)
    b = request(B, policy_eligible=False)
    c = request(C, deadline=200)
    s = queued_snapshot([a, b, c])
    unregistered = request(OWNER, tier="kritiek")
    assert select_next([a, b, c, unregistered], s, policy()) == c.attempt_id
    assert select_next([a, b, unregistered], s, policy()) is None


def test_dispatch_ties_deterministic_by_deadline_and_stable_identity():
    a, b = request(A, deadline=200), request(B, deadline=150)
    s = queued_snapshot([a, b])
    for candidates in ([a, b], [b, a]):
        assert select_next(candidates, s, policy()) == b.attempt_id
    a, b = replace(a, deadline=None), replace(b, deadline=None)
    s = queued_snapshot([a, b])
    assert select_next([a, b], s, policy()) == b.attempt_id
    assert select_next([b, a], s, policy()) == b.attempt_id


def test_multiple_borrowers_cannot_double_count_the_same_idle_share():
    p = policy(local_reserved_work_units=0, critical_reserved_work_units=0)
    # Each organisation owns 25 units. A and B have already borrowed 12 + 13
    # from the idle owner. C has queued demand and has used just 5 of its 25.
    s = snapshot(
        {A: {TIER: 37}, B: {TIER: 38}, C: {TIER: 5}},
        pending_by_org_tier={C: {TIER: 5}},
        queued_requests=1,
    )
    before = deepcopy(s)
    denied(request(A, 1), s, p, "fair_share_wait")
    denied(request(B, 1), s, p, "fair_share_wait")
    assert check_admission(request(C, 20), s, p).allowed
    assert s == before


def test_multiple_borrowers_can_use_the_remaining_idle_share():
    p = policy(local_reserved_work_units=0, critical_reserved_work_units=0)
    s = snapshot(
        {A: {TIER: 35}, B: {TIER: 35}, C: {TIER: 5}},
        pending_by_org_tier={C: {TIER: 5}},
        queued_requests=1,
    )
    assert check_admission(request(A, 5), s, p).borrowed
    denied(request(A, 6), s, p, "fair_share_wait")


def test_dispatch_does_not_select_an_already_running_attempt():
    a, b = request(A, 10, tier="kritiek"), request(B, 5)
    s = queued_snapshot(
        [b], running={A: {"kritiek": 10}},
    )
    s = replace(s, seen_attempt_ids=frozenset({a.attempt_id, b.attempt_id}))
    assert select_next([a, b], s, policy()) == b.attempt_id
    assert select_next([a], s, policy()) is None


def test_positive_work_at_a_full_cap_cannot_round_down_to_zero():
    p = policy(local_reserved_work_units=0, critical_reserved_work_units=0)
    s = snapshot({A: {TIER: 100}})
    denied(request(B, 1e-20), s, p, "capacity_exhausted")


def test_positive_work_cannot_round_away_at_protection_boundaries():
    p = policy()
    denied(request(B, 1e-20, tier="kritiek"), snapshot({A: {TIER: 80}}), p, "local_protection")
    denied(request(OWNER, 1e-20), snapshot({OWNER: {TIER: 90}}), p, "critical_reserve")
