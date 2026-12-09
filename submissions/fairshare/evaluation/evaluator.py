"""Reconcile immutable original work and append-only attempt observations (P0 whole chunks)."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime
from typing import Any

ORGS = ("ministerie", "uitvoering", "provincie", "gemeenten")
TIERS = ("kritiek", "interactief", "batch")
CLASSES = ("openbaar", "intern", "vertrouwelijk", "bijzonder")
STATES = ("reserved", "queued", "running", "completed", "rejected", "failed", "cancelled", "unknown")
REASONS = (
    "accepted",
    "policy_denied",
    "unauthorized",
    "invalid_request",
    "deadline_expired",
    "duplicate_attempt",
    "capacity_exhausted",
    "queue_full",
    "local_protection",
    "critical_reserve",
    "fair_share_wait",
    "budget_exhausted",
    "provider_unavailable",
    "provider_error",
    "outcome_unknown",
    "completed",
    "cancelled",
)
SOURCES = ("simulator", "gateway_clock", "provider_response", "gpu_telemetry")
BUCKETS = ("on_time", "late", "rejected", "failed", "cancelled", "remaining", "unknown")
OFFERED_FIELDS = (
    "workload_id",
    "origin_org",
    "tier",
    "data_class",
    "offered_ref_work",
    "arrival_slot",
    "deadline",
)
ATTEMPT_FIELDS = (
    "workload_id",
    "request_id",
    "attempt_id",
    "provider_id",
    "state",
    "completed_ref_work",
    "completed_at",
    "on_time",
    "execution_mode",
    "measurement_source",
    "reason_code",
    "event_sequence",
)
TERMINAL = {"completed", "rejected", "failed", "cancelled"}
PLACED = {"queued", "running", "completed"}
ORDER = {"reserved": 0, "queued": 1, "running": 2}


def number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def identifier(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.endswith("Z") or "T" not in value:
        raise ValueError("expected UTC ISO timestamp ending in Z")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def equal(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-10)


def manifest_index(offered: list[dict]) -> dict[str, dict]:
    """Fail if denominator cannot be established; never silently discard malformed work."""
    result = {}
    for row in offered:
        if not isinstance(row, dict) or any(k not in row for k in OFFERED_FIELDS):
            raise ValueError("incomplete offered manifest row")
        wid = row["workload_id"]
        work = row["offered_ref_work"]
        if not identifier(wid) or wid in result:
            raise ValueError(f"invalid or duplicate workload_id: {wid!r}")
        if row["origin_org"] not in ORGS or row["tier"] not in TIERS or row["data_class"] not in CLASSES:
            raise ValueError(f"invalid offered org/tier/class: {wid}")
        if not number(work) or work <= 0:
            raise ValueError(f"invalid offered reference work: {wid}")
        if type(row["arrival_slot"]) is not int or row["arrival_slot"] < 0:
            raise ValueError(f"invalid arrival slot: {wid}")
        utc(row["deadline"])
        result[wid] = dict(row)
    return result


def _validate_event(event: dict, offered: dict) -> None:
    if any(k not in event for k in ATTEMPT_FIELDS):
        raise ValueError("missing attempt fields")
    if not all(identifier(event[k]) for k in ("workload_id", "request_id", "attempt_id")):
        raise ValueError("invalid identifiers")
    if event["provider_id"] is not None and not identifier(event["provider_id"]):
        raise ValueError("invalid provider identifier")
    if event["state"] not in STATES or event["reason_code"] not in REASONS:
        raise ValueError("invalid state/reason")
    if event["execution_mode"] not in ("mock", "live") or event["measurement_source"] not in SOURCES:
        raise ValueError("invalid execution mode/measurement source")
    if event["state"] in PLACED and event["provider_id"] is None:
        raise ValueError("placed attempt without provider")
    if type(event["event_sequence"]) is not int or event["event_sequence"] < 0:
        raise ValueError("invalid event sequence")
    work = event["completed_ref_work"]
    if work is not None and (
        not number(work)
        or (work > offered["offered_ref_work"] and not equal(work, offered["offered_ref_work"]))
    ):
        raise ValueError("invalid/excess completed reference work")
    if event["state"] == "rejected" and work not in (0, None):
        raise ValueError("rejected attempt has completed work")
    if event["on_time"] is not None and type(event["on_time"]) is not bool:
        raise ValueError("invalid on_time")
    completed_at, deadline = utc(event["completed_at"]), utc(offered["deadline"])
    if event["state"] != "completed" and (completed_at is not None or event["on_time"] is not None):
        raise ValueError("completion timing on noncompleted attempt")
    if completed_at is not None and deadline is not None and event["on_time"] is not None:
        if event["on_time"] != (completed_at <= deadline):
            raise ValueError("on_time contradicts deadline")


def _timeliness(event: dict, row: dict) -> bool | None:
    at, deadline = utc(event["completed_at"]), utc(row["deadline"])
    return at <= deadline if at is not None and deadline is not None else event["on_time"]


def _new_group() -> dict:
    return {
        "offered_chunks": 0,
        "offered_requests": 0,
        "offered_ref_work": 0.0,
        "buckets": {key: {"chunks": 0, "requests": 0, "original_ref_work": 0.0} for key in BUCKETS},
        "confirmed_completed_original_ref_work": 0.0,
        "observed_placed_original_ref_work": 0.0,
        "observed_reserved_original_ref_work": 0.0,
        "received_completed_attempt_ref_work": 0.0,
        "supplied_completed_attempt_ref_work": 0.0,
        "completed_attempt_ref_work_at_unknown_provider": 0.0,
        "known_attempt_cost_eur": 0.0,
        "attempts_with_known_cost": 0,
        "attempts_missing_cost": 0,
        "observed_attempts": 0,
    }


def _finish_group(group: dict, invalid: bool) -> None:
    total = group["offered_ref_work"]
    summed = sum(row["original_ref_work"] for row in group["buckets"].values())
    if not equal(total, summed):
        raise AssertionError("original work does not reconcile")
    if group["offered_requests"] is not None:
        assert sum(row["requests"] for row in group["buckets"].values()) == group["offered_requests"]
    if not group["attempts_with_known_cost"]:
        group["known_attempt_cost_eur"] = None
    numerator = group["buckets"]["on_time"]["original_ref_work"]
    group["on_time_completed_original_ref_work"] = numerator
    group["on_time_share"] = min(1.0, numerator / total) if total and not invalid else None
    group["confirmed_on_time_lower_bound"] = min(1.0, numerator / total) if total else None
    group["attempt_cost_eur"] = (
        group["known_attempt_cost_eur"]
        if group["observed_attempts"] and not group["attempts_missing_cost"]
        else None
    )


def evaluate(
    offered: list[dict],
    observations: list[dict],
    *,
    request_counts: dict[str, int] | None = None,
    remaining_without_attempt: set[str] | None = None,
    awaiting_retry: set[str] | None = None,
    provider_owners: dict[str, str | None] | None = None,
    attempt_costs: dict[str, float | None] | None = None,
) -> dict:
    """Conservative evaluation. Costs are separate observations, not reservation estimates.

    An invalid run still exposes reconciled diagnostic buckets, but its primary share is null.
    A full completion identifies the original chunk by ID and coverage, not by amount alone.
    No attempt / unobserved timing is unknown unless explicit source evidence says remaining.
    """
    originals = manifest_index(offered)
    remaining = remaining_without_attempt or set()
    awaiting_retry = awaiting_retry or set()
    owners = provider_owners or {}
    costs = attempt_costs or {}
    invalid: set[str] = set()
    issues: list[dict] = []

    def issue(message: str, *wids: str) -> None:
        known = sorted({w for w in wids if identifier(w) and w in originals})
        invalid.update(known)
        issues.append({"message": message, "workload_ids": known})

    if (remaining | awaiting_retry) - originals.keys():
        issue("remaining sidecar references unknown workload")
    if request_counts is not None:
        for wid, count in request_counts.items():
            if wid not in originals or type(count) is not int or count < 1:
                issue("invalid request count sidecar", wid)
    by_attempt: dict[str, list[dict]] = defaultdict(list)
    request_links: dict[str, set[str]] = defaultdict(set)
    for event in observations:
        if not isinstance(event, dict):
            issue("non-object attempt observation")
            continue
        wid = event.get("workload_id")
        if not identifier(wid) or wid not in originals:
            issue("attempt observation references unknown workload")
            continue
        try:
            _validate_event(event, originals[wid])
        except (ValueError, TypeError, OverflowError) as exc:
            issue(f"invalid event: {exc}", wid)
            continue
        by_attempt[event["attempt_id"]].append(event)
        request_links[event["request_id"]].add(wid)

    for request_id, wids in sorted(request_links.items()):
        if len(wids) > 1:
            issue(f"logical request {request_id} maps to multiple original chunks", *wids)

    finals: dict[str, list[dict]] = defaultdict(list)
    observed_reserved: set[str] = set()
    observed_placed: set[str] = set()
    attempt_detail = []
    for aid, events in sorted(by_attempt.items()):
        first = events[0]
        wid = first["workload_id"]
        identity = ("workload_id", "request_id", "provider_id", "execution_mode")
        if any(any(e[k] != first[k] for k in identity) for e in events):
            issue(f"conflicting identity for attempt {aid}", *(e["workload_id"] for e in events))
            continue
        seqs: dict[int, dict] = {}
        last_sequence = -1
        for event in events:
            seq = event["event_sequence"]
            if seq in seqs:
                if seqs[seq] != event:
                    issue(f"conflicting event sequence for attempt {aid}", wid)
                continue
            if seq < last_sequence:
                issue(f"out-of-order event sequence for attempt {aid}", wid)
            last_sequence = max(last_sequence, seq)
            seqs[seq] = event
        previous = None
        known_timing = {}
        high_water = 0.0
        for event in sorted(seqs.values(), key=lambda e: e["event_sequence"]):
            state, work = event["state"], event["completed_ref_work"]
            if work is not None:
                if work < high_water and not equal(work, high_water):
                    issue(f"cumulative completed work decreased for attempt {aid}", wid)
                high_water = max(high_water, work)
            if state == "completed":
                for field in ("completed_at", "on_time"):
                    if event[field] is not None:
                        if field in known_timing and known_timing[field] != event[field]:
                            issue(f"conflicting completion timing for attempt {aid}", wid)
                        known_timing[field] = event[field]
            if previous is not None:
                old = previous["state"]
                if old in TERMINAL and state != old:
                    issue(f"terminal state changed for attempt {aid}", wid)
                if old in ORDER and state in ORDER and ORDER[state] < ORDER[old]:
                    issue(f"lifecycle regressed for attempt {aid}", wid)
                if old == "unknown" and state in ORDER:
                    issue(f"unknown attempt silently returned to dispatch for {aid}", wid)
                if state == "rejected" and old != "rejected":
                    issue(f"rejection after reservation/dispatch for attempt {aid}", wid)
            previous = event
            if state == "reserved":
                observed_reserved.add(wid)
            if state in PLACED:
                observed_placed.add(wid)
        final = dict(previous)
        # Later null telemetry must not erase known cumulative work or completion timing.
        if final["completed_ref_work"] is None and high_water:
            final["completed_ref_work"] = high_water
        if final["state"] == "completed":
            for event in sorted(seqs.values(), key=lambda e: e["event_sequence"], reverse=True):
                if event["state"] == "completed":
                    for field in ("completed_at", "on_time"):
                        if final[field] is None:
                            final[field] = event[field]
        try:
            _validate_event(final, originals[wid])
        except (ValueError, TypeError, OverflowError) as exc:
            issue(f"invalid reconciled attempt {aid}: {exc}", wid)
        cost = costs.get(aid)
        if cost is not None and not number(cost):
            issue(f"invalid attempt cost {aid}", wid)
            cost = None
        finals[wid].append(final)
        attempt_detail.append({**final, "cost_eur": cost, "observation_count": len(seqs)})
    for aid in sorted(costs.keys() - by_attempt.keys()):
        issue(f"cost references unknown attempt {aid}")

    for wid in sorted(remaining & finals.keys()):
        issue("remaining-without-attempt conflicts with observed attempt", wid)
    for wid in sorted(awaiting_retry & originals.keys()):
        if not finals[wid] or any(event["state"] != "rejected" for event in finals[wid]):
            issue("awaiting retry requires exclusively rejected attempts", wid)

    totals = _new_group()
    by_org = {org: _new_group() for org in ORGS}
    by_org_tier = {f"{org}/{tier}": _new_group() for org in ORGS for tier in TIERS}
    details = []
    for wid, row in sorted(originals.items()):
        amount = row["offered_ref_work"]
        events = finals[wid]
        full = [
            e
            for e in events
            if e["state"] == "completed"
            and e["completed_ref_work"] is not None
            and equal(e["completed_ref_work"], amount)
        ]
        timing = [_timeliness(e, row) for e in full]
        partial_or_uncertain = any(
            e["state"] == "unknown"
            or (e["completed_ref_work"] or 0) > 0
            and (e["state"] != "completed" or not equal(e["completed_ref_work"], amount))
            or e["state"] == "completed"
            and e["completed_ref_work"] is None
            or e["state"] == "completed"
            and not equal(e["completed_ref_work"] or 0, amount)
            for e in events
        )
        if wid in invalid:
            bucket = "unknown"
        elif True in timing:
            bucket = "on_time"
        elif full:
            # Late completion only when every other attempt is known not to supply an earlier result.
            bucket = "late" if all(t is False for t in timing) and not partial_or_uncertain else "unknown"
        elif partial_or_uncertain or not events and wid not in remaining:
            bucket = "unknown"
        elif not events or wid in awaiting_retry or any(e["state"] in ORDER for e in events):
            bucket = "remaining"
        elif any(e["state"] == "failed" for e in events):
            bucket = "failed"
        elif any(e["state"] == "cancelled" for e in events):
            bucket = "cancelled"
        elif events and all(e["state"] == "rejected" for e in events):
            bucket = "rejected"
        else:
            bucket = "unknown"
        groups = [totals, by_org[row["origin_org"]], by_org_tier[f"{row['origin_org']}/{row['tier']}"]]
        for group in groups:
            group["offered_chunks"] += 1
            count = request_counts.get(wid) if request_counts is not None else None
            if group["offered_requests"] is not None:
                group["offered_requests"] = (
                    group["offered_requests"] + count if type(count) is int and count > 0 else None
                )
            group["offered_ref_work"] += amount
            outcome = group["buckets"][bucket]
            outcome["chunks"] += 1
            if outcome["requests"] is not None:
                outcome["requests"] = (
                    outcome["requests"] + count if type(count) is int and count > 0 else None
                )
            outcome["original_ref_work"] += amount
            if full and wid not in invalid:
                group["confirmed_completed_original_ref_work"] += amount
            if wid in observed_placed:
                group["observed_placed_original_ref_work"] += amount
            if wid in observed_reserved:
                group["observed_reserved_original_ref_work"] += amount
            for event in events:
                group["observed_attempts"] += 1
                cost = costs.get(event["attempt_id"])
                if cost is not None and number(cost):
                    group["known_attempt_cost_eur"] += cost
                    group["attempts_with_known_cost"] += 1
                else:
                    group["attempts_missing_cost"] += 1
        if wid not in invalid:
            for event in full:
                provider = event["provider_id"]
                owner = owners.get(provider)
                if provider not in owners:
                    for group in groups:
                        group["completed_attempt_ref_work_at_unknown_provider"] += amount
                elif owner != row["origin_org"]:
                    for group in groups:
                        group["received_completed_attempt_ref_work"] += amount
                    if owner in by_org:
                        by_org[owner]["supplied_completed_attempt_ref_work"] += amount
                        by_org_tier[f"{owner}/{row['tier']}"]["supplied_completed_attempt_ref_work"] += amount
                        totals["supplied_completed_attempt_ref_work"] += amount
        details.append(
            {
                "workload_id": wid,
                "bucket": bucket,
                "original_ref_work": amount,
                "full_completed_attempts": len(full) if wid not in invalid else None,
            }
        )
    for group in [totals, *by_org.values(), *by_org_tier.values()]:
        _finish_group(group, bool(issues))
    return {
        "status": "inconsistent" if issues else "evaluated",
        "metrics": totals,
        "by_org": by_org,
        "by_org_tier": by_org_tier,
        "outcomes": details,
        "attempts": attempt_detail,
        "inconsistencies": issues,
    }
