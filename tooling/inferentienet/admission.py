"""Pure receiving-side reference-work admission and weighted dispatch.

The caller owns atomic registration, reservations, lifecycle and provider I/O.
No running work is preempted by this module.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

ORGS = frozenset({"ministerie", "uitvoering", "provincie", "gemeenten"})
TIERS = ("kritiek", "interactief", "batch")
DATA_CLASSES = frozenset({"openbaar", "intern", "vertrouwelijk", "bijzonder"})


@dataclass(frozen=True)
class AdmissionRequest:
    request_id: str
    attempt_id: str
    origin_org: str
    receiver_org: str
    tier: str
    data_class: str
    model_profile: str
    reserved_work_units: float
    deadline: float | None
    authorized: bool
    policy_eligible: bool


@dataclass(frozen=True)
class AdmissionSnapshot:
    now: float
    window_started_at: float
    capacity_work_units: float
    outstanding_work_units: float
    queued_requests: int
    reserved_by_org_tier: dict[str, dict[str, float]]
    served_by_org_tier: dict[str, dict[str, float]]
    pending_by_org_tier: dict[str, dict[str, float]]
    seen_attempt_ids: frozenset[str]


@dataclass(frozen=True)
class AdmissionPolicy:
    version: str
    max_queue_requests: int
    max_request_work_units: float
    local_reserved_work_units: float
    critical_reserved_work_units: float
    org_weights: dict[str, float]
    tier_order: tuple[str, ...]
    borrow_idle: bool
    window_seconds: float


@dataclass(frozen=True)
class AdmissionDecision:
    allowed: bool
    reason_code: str
    reserved_work_units: float
    borrowed: bool


def _number(value: object, *, positive: bool = False) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and (value > 0 if positive else value >= 0)
    except OverflowError:
        return False


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _request_valid(req: AdmissionRequest, policy: AdmissionPolicy) -> bool:
    return (
        all(_text(v) for v in (req.request_id, req.attempt_id, req.model_profile,
                               req.origin_org, req.receiver_org, req.tier, req.data_class))
        and req.origin_org in policy.org_weights and req.receiver_org in policy.org_weights
        and req.tier in TIERS and req.data_class in DATA_CLASSES
        and _number(req.reserved_work_units, positive=True)
        and (req.deadline is None or _number(req.deadline))
        and type(req.authorized) is bool and type(req.policy_eligible) is bool
    )


def _policy_valid(p: AdmissionPolicy) -> bool:
    return (
        _text(p.version) and type(p.max_queue_requests) is int and p.max_queue_requests >= 0
        and _number(p.max_request_work_units, positive=True)
        and _number(p.local_reserved_work_units) and _number(p.critical_reserved_work_units)
        and _number(p.window_seconds, positive=True)
        and isinstance(p.org_weights, Mapping) and bool(p.org_weights)
        and all(org in ORGS and _number(w, positive=True) for org, w in p.org_weights.items())
        and _number(sum(p.org_weights.values()), positive=True)
        and isinstance(p.tier_order, tuple) and p.tier_order == TIERS
        and type(p.borrow_idle) is bool
    )


def _mapping_valid(values: object, p: AdmissionPolicy) -> bool:
    return isinstance(values, Mapping) and all(
        org in p.org_weights and isinstance(tiers, Mapping)
        and all(tier in TIERS and _number(work) for tier, work in tiers.items())
        for org, tiers in values.items()
    )


def _total(values: Mapping, org: str | None = None) -> float:
    return sum(values.get(org, {}).values()) if org is not None else sum(
        sum(tiers.values()) for tiers in values.values()
    )


def _snapshot_valid(s: AdmissionSnapshot, p: AdmissionPolicy) -> bool:
    return (
        all(_number(v) for v in (s.now, s.window_started_at, s.capacity_work_units,
                                 s.outstanding_work_units))
        and s.window_started_at <= s.now
        and type(s.queued_requests) is int and s.queued_requests >= 0
        and p.local_reserved_work_units <= s.capacity_work_units
        and p.critical_reserved_work_units <= s.capacity_work_units
        and all(_mapping_valid(m, p) for m in (s.reserved_by_org_tier, s.served_by_org_tier,
                                              s.pending_by_org_tier))
        and math.isclose(_total(s.reserved_by_org_tier), s.outstanding_work_units,
                         rel_tol=1e-12, abs_tol=1e-9)
        and _number(_total(s.served_by_org_tier))
        and _number(_total(s.pending_by_org_tier))
        and isinstance(s.seen_attempt_ids, frozenset)
        and all(_text(a) for a in s.seen_attempt_ids)
    )


def _served(s: AdmissionSnapshot, p: AdmissionPolicy, org: str) -> float:
    # Window rollover clears only historical service; outstanding survives.
    return _total(s.served_by_org_tier, org) if s.now - s.window_started_at < p.window_seconds else 0.0


def _entitlement(s: AdmissionSnapshot, p: AdmissionPolicy, org: str, receiver: str) -> float:
    shared = s.capacity_work_units - p.local_reserved_work_units
    weight_share = p.org_weights[org] / sum(p.org_weights.values())
    return shared * weight_share + (p.local_reserved_work_units if org == receiver else 0.0)


def _deny(reason: str) -> AdmissionDecision:
    return AdmissionDecision(False, reason, 0.0, False)


def check_admission(
    request: AdmissionRequest, snapshot: AdmissionSnapshot, policy: AdmissionPolicy
) -> AdmissionDecision:
    """Check a new attempt; the adapter must reserve under the same lock."""
    r, s, p = request, snapshot, policy
    if not _policy_valid(p) or not _request_valid(r, p):
        return _deny("invalid_request")
    if not r.authorized:
        return _deny("unauthorized")
    if not r.policy_eligible or (r.data_class == "bijzonder" and r.origin_org != r.receiver_org):
        return _deny("policy_denied")
    if not _snapshot_valid(s, p):
        return _deny("invalid_request")
    if r.attempt_id in s.seen_attempt_ids:
        return _deny("duplicate_attempt")
    if r.deadline is not None and r.deadline <= s.now:
        return _deny("deadline_expired")
    work = r.reserved_work_units
    if work > p.max_request_work_units:
        return _deny("invalid_request")
    if s.queued_requests >= p.max_queue_requests:
        return _deny("queue_full")
    reserved = s.reserved_by_org_tier
    # Compare against remaining headroom, not rounded used + requested.
    # A positive sub-ULP request must never fit into a completely full bound.
    if work > s.capacity_work_units - max(s.outstanding_work_units, _total(reserved)):
        return _deny("capacity_exhausted")
    if r.origin_org != r.receiver_org:
        external = sum(_total(reserved, org) for org in p.org_weights if org != r.receiver_org)
        if work > (s.capacity_work_units - p.local_reserved_work_units) - external:
            return _deny("local_protection")
    if r.tier != "kritiek":
        noncritical = sum(v for tiers in reserved.values() for tier, v in tiers.items()
                          if tier != "kritiek")
        if work > (s.capacity_work_units - p.critical_reserved_work_units) - noncritical:
            return _deny("critical_reserve")

    charge = _served(s, p, r.origin_org) + _total(reserved, r.origin_org)
    entitlement = _entitlement(s, p, r.origin_org, r.receiver_org)
    # The receiver's protected headroom remains usable even after its fairness charge
    # exceeds its window entitlement. Other limits still apply.
    protected_local = (r.origin_org == r.receiver_org
                       and work <= p.local_reserved_work_units - _total(reserved, r.origin_org))
    borrowed = work > entitlement - charge and not protected_local
    if borrowed:
        if not p.borrow_idle:
            return _deny("fair_share_wait")
        # An active, under-entitled member's unused share cannot be loaned.
        # Other idle shares may still be borrowed. If no competing member is
        # under-entitled, spare outstanding capacity remains work-conserving:
        # cumulative served work is a fairness charge, not a second hard cap.
        idle_pool = 0.0
        # The pool is shared across all borrowers, not a separate allowance
        # for every member. Include existing excess charges before allocating
        # more of the pool; do not revoke anything already reserved.
        total_overage = max(0.0, work - (entitlement - charge))
        under_entitled_demand = False
        for org in sorted(p.org_weights):
            if org == r.origin_org:
                continue
            other_charge = _served(s, p, org) + _total(reserved, org)
            other_entitlement = _entitlement(s, p, org, r.receiver_org)
            total_overage += max(0.0, other_charge - other_entitlement)
            demand = sum(s.pending_by_org_tier.get(org, {}).get(tier, 0.0)
                         for tier in p.tier_order[:p.tier_order.index(r.tier) + 1])
            if demand > 0:
                under_entitled_demand |= other_charge < other_entitlement
            else:
                # The receiver's protected local reserve is never lendable.
                floor = p.local_reserved_work_units if org == r.receiver_org else 0.0
                idle_pool += max(0.0, other_entitlement - max(other_charge, floor))
        if under_entitled_demand and total_overage > idle_pool:
            return _deny("fair_share_wait")
    return AdmissionDecision(True, "accepted", work, borrowed)


def select_next(
    candidates: list[AdmissionRequest], snapshot: AdmissionSnapshot, policy: AdmissionPolicy
) -> str | None:
    """Select a registered queued attempt; do not check or reserve capacity twice.

    Service + running/ambiguous reservations count toward charge. The queued portion
    is subtracted. Unlike an admission snapshot, a dispatch snapshot must contain
    only accepted queued demand in pending_by_org_tier, not speculative offers.
    """
    s, p = snapshot, policy
    if not candidates or not _policy_valid(p) or not _snapshot_valid(s, p) or s.queued_requests == 0:
        return None
    if any(
        work > s.reserved_by_org_tier.get(org, {}).get(tier, 0)
        and not math.isclose(work, s.reserved_by_org_tier.get(org, {}).get(tier, 0),
                             rel_tol=1e-12, abs_tol=1e-9)
        for org, tiers in s.pending_by_org_tier.items() for tier, work in tiers.items()
    ):
        return None
    eligible = [
        r for r in candidates
        if _request_valid(r, p) and r.authorized and r.policy_eligible
        and (r.data_class != "bijzonder" or r.origin_org == r.receiver_org)
        and r.attempt_id in s.seen_attempt_ids
        and (r.deadline is None or r.deadline > s.now)
        and r.reserved_work_units <= s.reserved_by_org_tier.get(r.origin_org, {}).get(r.tier, 0)
        and r.reserved_work_units <= s.pending_by_org_tier.get(r.origin_org, {}).get(r.tier, 0)
    ]
    if not eligible:
        return None

    def key(r: AdmissionRequest) -> tuple:
        running = sum(
            max(0.0, amount - s.pending_by_org_tier.get(r.origin_org, {}).get(tier, 0.0))
            for tier, amount in s.reserved_by_org_tier.get(r.origin_org, {}).items()
        )
        charge = _served(s, p, r.origin_org) + running
        return (p.tier_order.index(r.tier), charge / p.org_weights[r.origin_org],
                r.deadline if r.deadline is not None else math.inf,
                r.origin_org, r.request_id, r.attempt_id)

    return min(eligible, key=key).attempt_id
