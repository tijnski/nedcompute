"""Synthetic fixtures only, not a simulator or live-provider benchmark."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[2] / "submissions/fairshare/evaluation/evaluator.py"
SPEC = importlib.util.spec_from_file_location("fairshare_evaluator", MODULE)
assert SPEC is not None and SPEC.loader is not None
evaluator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evaluator)
evaluate = evaluator.evaluate


def original(wid="a", work=10.0, org="ministerie", tier="interactief", deadline=None):
    return {
        "workload_id": wid,
        "origin_org": org,
        "tier": tier,
        "data_class": "openbaar",
        "offered_ref_work": work,
        "arrival_slot": 0,
        "deadline": deadline,
    }


def event(
    wid="a",
    aid="a1",
    seq=0,
    state="completed",
    work=10.0,
    on_time=True,
    provider="site",
    completed_at=None,
    request=None,
):
    reason = {
        "completed": "completed",
        "unknown": "outcome_unknown",
        "rejected": "policy_denied",
        "failed": "provider_error",
        "cancelled": "cancelled",
    }.get(state, "accepted")
    return {
        "workload_id": wid,
        "request_id": request or wid,
        "attempt_id": aid,
        "provider_id": provider,
        "state": state,
        "completed_ref_work": work,
        "completed_at": completed_at,
        "on_time": on_time,
        "execution_mode": "mock",
        "measurement_source": "simulator",
        "reason_code": reason,
        "event_sequence": seq,
    }


def bucket(report, name):
    return report["metrics"]["buckets"][name]["original_ref_work"]


def test_all_original_work_reconciles_including_rejected_deferred_failed_cancelled_unknown():
    offered = [original(x) for x in "abcdefgh"]
    observations = [
        event("a"),
        event("b", "b1", state="rejected", work=0, on_time=None, provider=None),
        event("d", "d1", on_time=False),
        event("e", "e1", state="failed", work=0, on_time=None),
        event("f", "f1", state="cancelled", work=0, on_time=None),
        event("g", "g1", state="unknown", work=None, on_time=None),
    ]
    report = evaluate(
        offered, observations, remaining_without_attempt={"c"}, request_counts={x: 2 for x in "abcdefgh"}
    )
    assert report["status"] == "evaluated"
    assert report["metrics"]["offered_chunks"] == 8
    assert report["metrics"]["offered_requests"] == 16
    assert report["metrics"]["buckets"]["on_time"]["requests"] == 2
    assert report["metrics"]["buckets"]["unknown"]["requests"] == 4
    assert report["metrics"]["offered_ref_work"] == 80
    assert report["metrics"]["on_time_share"] == 0.125
    for name in ("on_time", "late", "rejected", "failed", "cancelled", "remaining"):
        assert bucket(report, name) == 10
    assert bucket(report, "unknown") == 20
    assert report["by_org_tier"]["ministerie/interactief"]["on_time_share"] == 0.125


def test_cumulative_observations_and_duplicate_whole_chunk_attempts():
    a1 = event(state="running", work=4, on_time=None)
    a2 = event(seq=1)
    b = event(aid="a2", provider="other")
    report = evaluate(
        [original()],
        [a1, a2, a2.copy(), b],
        provider_owners={"site": "provincie", "other": "gemeenten"},
        attempt_costs={"a1": 1.2, "a2": 1.3},
    )
    assert report["status"] == "evaluated"
    assert report["metrics"]["on_time_completed_original_ref_work"] == 10
    assert report["metrics"]["offered_ref_work"] == 10
    assert report["metrics"]["attempt_cost_eur"] == 2.5
    assert report["metrics"]["received_completed_attempt_ref_work"] == 20
    assert report["by_org_tier"]["provincie/interactief"]["supplied_completed_attempt_ref_work"] == 10
    assert report["by_org_tier"]["gemeenten/interactief"]["supplied_completed_attempt_ref_work"] == 10
    assert len(report["attempts"]) == 2


def test_retry_does_not_increase_denominator_and_known_success_overrides_refusal():
    report = evaluate(
        [original()],
        [
            event(aid="first", state="rejected", work=0, on_time=None, provider=None),
            event(aid="retry"),
        ],
    )
    assert report["metrics"]["on_time_share"] == 1
    assert report["metrics"]["offered_chunks"] == 1
    assert report["metrics"]["observed_attempts"] == 2
    assert report["metrics"]["attempt_cost_eur"] is None


def test_partial_equal_amounts_do_not_prove_unique_nonoverlapping_completion():
    report = evaluate([original()], [event(work=5), event(aid="a2", work=5)])
    assert bucket(report, "unknown") == 10
    assert report["metrics"]["on_time_share"] == 0


def test_unknown_timing_or_ambiguous_retry_cannot_prove_late_original():
    unknown_time = evaluate([original()], [event(on_time=None)])
    assert bucket(unknown_time, "unknown") == 10
    assert unknown_time["metrics"]["confirmed_completed_original_ref_work"] == 10
    ambiguous = evaluate(
        [original()],
        [
            event(on_time=False),
            event(aid="a2", state="unknown", work=None, on_time=None),
        ],
    )
    assert bucket(ambiguous, "unknown") == 10
    proven = evaluate(
        [original()],
        [
            event(),
            event(aid="a2", state="unknown", work=None, on_time=None),
        ],
    )
    assert bucket(proven, "on_time") == 10


def test_explicit_utc_deadline_and_timing_conflict():
    offered = [original(deadline="2026-12-09T10:00:00Z")]
    report = evaluate(offered, [event(completed_at="2026-12-09T10:00:01Z", on_time=None)])
    assert bucket(report, "late") == 10
    wrong = evaluate(offered, [event(completed_at="2026-12-09T10:00:01Z", on_time=True)])
    assert wrong["status"] == "inconsistent"
    assert wrong["metrics"]["on_time_share"] is None
    assert bucket(wrong, "unknown") == 10


@pytest.mark.parametrize(
    "observations",
    [
        [event("orphan")],
        [event(work=11)],
        [event(), event(on_time=False)],
        [event(state="running", work=8, on_time=None), event(seq=1, work=5)],
        [event(seq=1), event(seq=0)],
        [event(), event(seq=1, state="running", work=10, on_time=None)],
    ],
)
def test_inconsistent_events_fail_closed(observations):
    report = evaluate([original()], observations)
    assert report["status"] == "inconsistent"
    assert report["inconsistencies"]
    assert report["metrics"]["offered_ref_work"] == 10
    assert report["metrics"]["on_time_share"] is None
    assert bucket(report, "unknown") == 10


def test_attempt_identity_collision_and_request_link_collision():
    offered = [original(), original("b")]
    for observations in (
        [event(), event("b", "a1")],
        [event(), event("b", "b1", request="a")],
    ):
        report = evaluate(offered, observations)
        assert report["status"] == "inconsistent"
        assert bucket(report, "unknown") == 20


def test_empty_manifest_and_duplicate_or_invalid_manifest():
    result = evaluate([], [])
    assert result["metrics"]["on_time_share"] is None
    assert result["metrics"]["offered_ref_work"] == 0
    with pytest.raises(ValueError, match="duplicate"):
        evaluate([original(), original()], [])
    with pytest.raises(ValueError, match="reference"):
        evaluate([original(work=-1)], [])


def test_reservations_placement_completion_distinct():
    report = evaluate([original()], [event(state="reserved", work=0, on_time=None)])
    assert report["metrics"]["observed_reserved_original_ref_work"] == 10
    assert report["metrics"]["observed_placed_original_ref_work"] == 0
    assert report["metrics"]["confirmed_completed_original_ref_work"] == 0
    assert bucket(report, "remaining") == 10
    assert report["metrics"]["offered_requests"] is None


def test_invalid_sidecar_and_cost_missing_do_not_become_zero_actual_cost():
    report = evaluate([original()], [event()], attempt_costs={"a1": None})
    assert report["metrics"]["attempt_cost_eur"] is None
    assert report["metrics"]["attempts_missing_cost"] == 1
    assert evaluate([original()], [event()], remaining_without_attempt={"a"})["status"] == "inconsistent"


def test_completion_conflict_across_missing_timing_observation():
    report = evaluate([original()], [event(), event(seq=1, on_time=None), event(seq=2, on_time=False)])
    assert report["status"] == "inconsistent"
    assert bucket(report, "unknown") == 10


def test_native_rejected_attempt_can_remain_eligible_for_retry_at_cutoff():
    rejected = event(state="rejected", work=0, on_time=None, provider=None)
    report = evaluate([original()], [rejected], awaiting_retry={"a"})
    assert report["status"] == "evaluated"
    assert bucket(report, "remaining") == 10
    assert report["metrics"]["observed_attempts"] == 1
    assert bucket(evaluate([original()], [rejected]), "rejected") == 10

    completed = event(aid="a2")
    assert evaluate([original()], [rejected, completed], awaiting_retry={"a"})["status"] == "inconsistent"
