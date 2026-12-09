"""Router integration and original-work accounting across the three modes."""

import json
import math
from collections import defaultdict
from copy import deepcopy
from dataclasses import replace

import pytest

from inferentienet.router import Request, RoutingError, route, snapshots_from_utilisation
from inferentienet.simulate import OUTCOME_BUCKETS, run, write_outputs

MODES = ("naive", "coordinated", "fair-share")
SCENARIOS = ("werkdag", "drukke-dag", "storing-ministerie")


def req(org="ministerie", tier="interactief", data_class="vertrouwelijk", task="chat"):
    return Request(org, tier, data_class, task, 4000, 400, id="demo")


def test_router_policy_filters_before_cost_or_speed(world):
    snaps = snapshots_from_utilisation(world, 10, {"min-rc1": 1})
    r = req(tier="kritiek", data_class="bijzonder")
    d = route(r, snaps, world, mode="fair-share")
    assert d.outcome == "uitgesteld"
    assert d.site is None
    for c in d.candidates:
        if c.relation != "eigen":
            assert c.excluded and c.admission_reason == "policy_denied"
            assert c.cost_eur == 0 and c.est_delay_s == 0
    with pytest.raises(RoutingError):
        route(replace(r, data_class=""), snaps, world, "fair-share")


def test_router_hardcap_and_no_force_override(world):
    coord = replace(world.policy.coordination, defer_when_no_capacity=False)
    strict_world = replace(world, policy=replace(world.policy, coordination=coord))
    snaps = snapshots_from_utilisation(
        strict_world, 10, {site_id: 1.0 for site_id in world.network.sites}
    )
    d = route(req(tier="kritiek"), snaps, strict_world, "fair-share")
    assert d.outcome == "uitgesteld"
    assert d.site is None
    assert any(c.admission_reason == "capacity_exhausted" for c in d.candidates)


def test_router_pure_and_preserves_confidential_federation(world):
    r = req(org="gemeenten")
    snaps = snapshots_from_utilisation(world, 10)
    before = deepcopy(snaps)
    first = route(r, snaps, world, "fair-share")
    second = route(r, snaps, world, "fair-share")
    assert first.relation == "federatie"
    assert first.to_dict() == second.to_dict()
    assert snaps == before


def test_router_fails_closed_on_unattributed_external_load(world):
    snaps = snapshots_from_utilisation(world, 10)
    s = snaps["uvo-rc1"]
    s.add(2, 20, True, "interactief")  # old aggregate interface, no origin attribution
    d = route(req(org="gemeenten"), snaps, world, "fair-share")
    uvo = next(c for c in d.candidates if c.site == "uvo-rc1")
    assert uvo.admission_reason == "invalid_request"
    assert d.site != "uvo-rc1"


@pytest.fixture(scope="module")
def all_results(world):
    return {(scenario, mode): run(world, scenario, mode) for scenario in SCENARIOS for mode in MODES}


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_modes_share_identical_offered_manifest_and_inputs(all_results, scenario):
    baseline = all_results[scenario, "naive"]
    for mode in MODES:
        result = all_results[scenario, mode]
        assert result.offered == baseline.offered
        assert result.input_hashes == baseline.input_hashes
        assert len({row.workload_id for row in result.offered}) == len(result.offered)
        assert all(row.offered_ref_work > 0 for row in result.offered)
        expected = math.fsum(row.offered_ref_work for row in baseline.offered)
        assert result.summary["evaluation"]["totals"]["total_original_offered_ref_work"] == expected


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_attempts_reconcile_all_original_work_without_retry_inflation(all_results, scenario):
    for mode in MODES:
        result = all_results[scenario, mode]
        original = {row.workload_id: row for row in result.offered}
        assert set(original) == {r.chunk_id for r in result.records}
        assert len(result.records) == len(original)
        assert [e.event_sequence for e in result.attempts] == list(range(1, len(result.attempts) + 1))
        by_attempt = defaultdict(list)
        completions = {}
        for e in result.attempts:
            assert e.workload_id in original and e.request_id == e.workload_id
            assert e.execution_mode == "mock" and e.measurement_source == "simulator"
            by_attempt[e.attempt_id].append(e)
            if e.state == "completed":
                assert e.workload_id not in completions
                assert e.completed_ref_work == original[e.workload_id].offered_ref_work
                assert type(e.on_time) is bool
                completions[e.workload_id] = e
            else:
                assert e.completed_ref_work == 0 and e.on_time is None
        for observations in by_attempt.values():
            assert [e.state for e in observations] in (
                ["rejected"], ["queued"], ["queued", "running"], ["queued", "running", "completed"],
            )
            assert len({e.workload_id for e in observations}) == 1
        eval_totals = result.summary["evaluation"]["totals"]
        assert set(eval_totals["outcomes"]) == set(OUTCOME_BUCKETS)
        assert sum(b["chunks"] for b in eval_totals["outcomes"].values()) == len(original)
        assert math.fsum(b["ref_work"] for b in eval_totals["outcomes"].values()) == pytest.approx(
            eval_totals["total_original_offered_ref_work"]
        )
        expected_on_time = math.fsum(e.completed_ref_work for e in completions.values() if e.on_time)
        assert eval_totals["on_time_completed_original_ref_work"] == expected_on_time
        assert 0 <= eval_totals["primary_on_time_share"] <= 1
        completed_count = sum(eval_totals["outcomes"][k]["chunks"]
                              for k in ("on_time_complete", "late_complete"))
        assert completed_count == len(completions)
        assert sum(b["original_chunks"] for b in result.summary["evaluation"]["by_org_tier"].values()) == len(
            original
        )
        # Settlement of completed work is a distinct view of the inherited placement ledger.
        assert all(e.request_id in completions for e in result.completed_ledger)
        assert len({e.request_id for e in result.completed_ledger}) == len(result.completed_ledger)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_fairshare_slot_caps_and_data_classes(all_results, world, scenario):
    result = all_results[scenario, "fair-share"]
    by_slot_site = defaultdict(list)
    for r in result.records:
        if r.site:
            by_slot_site[r.routed_slot, r.site].append(r)
            relation = world.network.relation(r.org, world.network.sites[r.site])
            if r.data_class == "bijzonder":
                assert relation == "eigen"
            if r.data_class == "vertrouwelijk":
                assert relation in ("eigen", "federatie")
    for slot in result.site_slots:
        key = slot["slot"], slot["site"]
        rs = by_slot_site[key]
        site = world.network.sites[slot["site"]]
        cap = slot["capacity_s"]
        p = world.policy.fair_share.admission_policy(cap, world.policy.version, site)
        assert slot["served_s"] <= cap + 0.001
        assert math.fsum(r.work_s for r in rs) <= cap + 0.001
        assert len(rs) <= p.max_queue_requests
        assert all(r.work_s <= p.max_request_work_units for r in rs)
        assert math.fsum(r.work_s for r in rs if r.tier != "kritiek") <= (
            cap - p.critical_reserved_work_units + 0.001
        )
        assert math.fsum(r.work_s for r in rs if r.org != site.owner) <= (
            cap - p.local_reserved_work_units + 0.001
        )


def test_remaining_work_not_lost_when_admission_is_disabled(world):
    blocked = replace(world, policy=replace(
        world.policy,
        fair_share=replace(world.policy.fair_share, max_queue_requests=0),
    ))
    result = run(blocked, "werkdag", "fair-share", drain_slots=0)
    totals = result.summary["evaluation"]["totals"]
    assert totals["primary_on_time_share"] == 0
    assert totals["total_original_offered_ref_work"] > 0
    assert totals["outcomes"]["remaining"]["chunks"] > 0
    assert not any(e.state == "completed" for e in result.attempts)
    assert len(result.attempts) > len(result.offered)  # deferral attempts, not new demand
    assert sum(v["chunks"] for v in totals["outcomes"].values()) == len(result.offered)


def test_fairshare_deterministic(all_results, world):
    first = all_results["werkdag", "fair-share"]
    second = run(world, "werkdag", "fair-share")
    assert first.summary == second.summary
    assert first.offered == second.offered
    assert first.attempts == second.attempts
    assert first.site_slots == second.site_slots


def test_outputs_include_contract_records_and_run_metadata(all_results, tmp_path):
    result = all_results["werkdag", "fair-share"]
    write_outputs(result, tmp_path)
    offered = [json.loads(line) for line in (tmp_path / "offered.jsonl").read_text().splitlines()]
    attempts = [json.loads(line) for line in (tmp_path / "attempts.jsonl").read_text().splitlines()]
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert len(offered) == len(result.offered)
    assert len(attempts) == len(result.attempts)
    assert set(offered[0]) == {
        "workload_id", "origin_org", "tier", "data_class", "offered_ref_work", "arrival_slot", "deadline",
    }
    assert manifest["schema_version"] == "0.1.0"
    assert manifest["measurement_source"] == "simulator"
    assert manifest["input_hashes"] == result.input_hashes
    assert manifest["mode"] == "fair-share"
    assert all((tmp_path / artifact).is_file() for artifact in manifest["artifacts"])
