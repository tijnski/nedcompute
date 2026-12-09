from collections import Counter
from dataclasses import replace

import pytest
from inferentienet import simulate
from inferentienet.model import load_world
from inferentienet.router import Request, SiteSnapshot, hard_exclusions

from submissions.fairshare.performance.benchmark import Case, compare_pairs, jain, pareto, run_case
from submissions.fairshare.performance.policy import CONFIGS, RECOMMENDED, Planner
from submissions.fairshare.performance.replay import perturb, replay


@pytest.fixture(scope="module")
def world():
    return load_world()


def chunk(org, tier="interactief", data="openbaar", *, arrive=0, seq=0, profile="middel"):
    identifier = f"{org}-{tier}-{seq}"
    req = Request(org, tier, data, "chat", 100, 100, model_class=profile, id=identifier)
    return simulate.Chunk(seq, identifier, identifier, arrive, req)


def manifest(world, chunks):
    return {item.workload_id: item for item in simulate._offered_manifest({0: chunks}, world)}


def test_deadline_order_keeps_critical_and_can_age_noncritical(world):
    critical = chunk("provincie", "kritiek", seq=1)
    old = chunk("uitvoering", seq=2)
    fresh = chunk("uitvoering", arrive=10, seq=3)
    batch = chunk("uitvoering", "batch", seq=4)
    chunks = [old, critical, fresh, batch]
    offered = manifest(world, chunks)
    planner = Planner(world, CONFIGS["deadline-pack"])
    planner.slot = 10
    assert list(planner.arrivals(chunks, world, offered)) == [critical, fresh, old, batch]

    aged = Planner(world, CONFIGS["deadline-aged"])
    aged.slot = 10
    assert list(aged.arrivals(chunks, world, offered)) == [critical, old, fresh, batch]


@pytest.mark.parametrize("policy", ["deadline-pack", "drr-protect", "drr-fine"])
def test_weighted_offer_order_cannot_monopolize_equally_weighted_orgs(world, policy):
    jobs = [chunk(org, seq=i) for org in ("gemeenten", "uitvoering") for i in range(10)]
    ordered = list(Planner(world, CONFIGS[policy]).arrivals(jobs, world, manifest(world, jobs)))
    assert Counter(c.request.org for c in ordered) == {"gemeenten": 10, "uitvoering": 10}
    if policy == "deadline-pack":
        assert Counter(c.request.org for c in ordered[:10]) == {"gemeenten": 5, "uitvoering": 5}


def test_hard_exclusions_outage_queue_and_reserve_are_authoritative(world):
    planner = Planner(world, CONFIGS["deadline-protect"])
    restricted = chunk("uitvoering", data="bijzonder")
    snapshots = {site: SiteSnapshot(10_000, reserved_by_org_tier={}) for site in world.network.sites}
    own = snapshots["uvo-rc1"]
    assert planner.pick(restricted, snapshots).site == "uvo-rc1"

    own.queued_requests = world.policy.fair_share.max_queue_requests
    assert not planner.pick(restricted, snapshots).placed
    own.queued_requests = 0
    own.add(2, 9000, False, "interactief", "uitvoering")
    decision = planner.pick(restricted, snapshots)
    assert not decision.placed
    assert decision.candidates[0].admission_reason == "critical_reserve"

    own.capacity_s = 0
    decision = planner.pick(restricted, snapshots)
    assert decision.outcome == "uitgesteld"
    assert {candidate.site for candidate in decision.candidates} == {"uvo-rc1"}
    invalid = chunk("uitvoering", data="unknown")
    assert planner.pick(invalid, snapshots).outcome == "geweigerd"


def test_soft_hold_redirects_and_releases_only_admitted_capacity(world):
    restricted = chunk("uitvoering", data="bijzonder")
    flexible = chunk("gemeenten", data="vertrouwelijk")
    pack = Planner(world, CONFIGS["deadline-protect"])
    snapshots = {site: SiteSnapshot(0, reserved_by_org_tier={}) for site in world.network.sites}
    uvo = snapshots["uvo-rc1"]
    uvo.capacity_s = 100
    uvo.add(2, 80, False, "interactief", "uitvoering")
    snapshots["min-rc1"].capacity_s = 100
    model = world.network.model_for(world.network.sites["uvo-rc1"], "middel")
    work = model.ref_gpu_seconds(flexible.request.tokens_in, flexible.request.tokens_out)
    assert 0 < work < 10
    pack.remaining = {"uvo-rc1": 10}
    assert pack.pick(flexible, snapshots).site == "min-rc1"
    snapshots["min-rc1"].capacity_s = 0
    assert pack.pick(flexible, snapshots).site == "uvo-rc1"
    assert pack.counters["soft_hold_releases"] == 1
    assert pack.pick(restricted, snapshots).site == "uvo-rc1"
    uvo.add(2, 10, False, "interactief", "uitvoering")
    assert not pack.pick(flexible, snapshots).placed


def test_forecast_uses_only_previous_fresh_offers(world):
    planner = Planner(world, CONFIGS["deadline-forecast"])
    job = chunk("uitvoering", data="bijzonder")
    offered = manifest(world, [job])
    items = planner.arrivals([job], world, offered)
    assert next(items) is job
    assert not planner.forecast
    assert not list(items)
    expected = planner.forecast["uvo-rc1"]
    assert expected > 0
    planner.slot = 1
    list(planner.arrivals([job], world, offered))
    assert planner.forecast["uvo-rc1"] == expected / 2


def test_perturbation_is_seeded_and_preserves_static_workload_fields():
    original = [{"org": "gemeenten", "slot": 4, "workload_id": "original", "requests": 1000,
                 "tokens_in": 500_000, "tokens_out": 0}]
    first = perturb(original, 101)
    assert first == perturb(original, 101)
    assert first != perturb(original, 202)
    assert first[0]["workload_id"] == original[0]["workload_id"]
    assert first[0]["tokens_out"] == 0
    assert original[0]["tokens_in"] == 500_000


@pytest.mark.parametrize("scenario", ["werkdag", "drukke-dag", "storing-ministerie"])
def test_original_manifest_critical_trace_policy_and_no_duplicate_completions(world, scenario):
    baseline, counts, _ = replay(world, scenario, "fair-share")
    optimized, new_counts, planner = replay(world, scenario, "fair-share", policy=CONFIGS[RECOMMENDED])
    assert counts == new_counts
    assert baseline.offered == optimized.offered
    assert planner["receiver_checks"] > 0
    target = optimized.summary["evaluation"]["totals"]["primary_on_time_share"]
    original = baseline.summary["evaluation"]["totals"]["primary_on_time_share"]
    assert target >= original - 1e-12
    if scenario == "drukke-dag":
        assert target > original + 0.1
        assert planner["receiver_cache_hits"] > 0 and planner["borrowed"] > 0

    def trace(result):
        return {r.chunk_id: (r.site, r.realized_delay_s) for r in result.records if r.tier == "kritiek"}

    assert trace(optimized) == trace(baseline)
    seen = Counter(e.workload_id for e in optimized.attempts if e.state == "completed")
    assert all(value == 1 for value in seen.values())
    for record in optimized.records:
        if record.site:
            site = world.network.sites[record.site]
            relation = world.network.relation(record.org, site)
            req = Request(record.org, record.tier, record.data_class, record.task, 0, 0)
            assert not hard_exclusions(req, site, relation, world)
    for slot in optimized.site_slots:
        assert slot["served_s"] <= slot["capacity_s"]
        assert slot["backlog_s"] <= 1e-9


def test_scoped_replay_matches_native_and_evaluator(world):
    direct = simulate.run(world, "werkdag", "fair-share")
    rebound, _, _ = replay(world, "werkdag", "fair-share")
    assert direct == rebound

    case = Case("holdout", "handhaving", 101, "fair-share")
    baseline = run_case(case)
    optimized = run_case(replace(case, policy=RECOMMENDED))
    compare_pairs([baseline, optimized])
    assert optimized["metrics"]["offered_requests"] == baseline["metrics"]["offered_requests"]
    assert optimized["metrics"]["critical_on_time_share"] == 1.0
    with pytest.raises(RuntimeError, match="unpaired workload"):
        compare_pairs([baseline, {**optimized, "offered_manifest_sha256": "wrong"}])
    with pytest.raises(RuntimeError, match="critical trace changed"):
        compare_pairs([baseline, {**optimized, "critical_trace_sha256": "wrong"}])


def test_pareto_frontier_and_equality():
    assert jain([0.3, 0.3]) == pytest.approx(1)
    assert jain([1, 0]) == pytest.approx(0.5)

    def row(name, efficiency, fairness):
        return {"split": "tuning", "policy": name,
                "metrics": {"on_time_share": efficiency, "jain_org_on_time_share": fairness}}

    result = pareto([row("lower", 0.7, 0.9), row("fast", 0.9, 0.9), row("equal", 0.8, 1)], "tuning")
    assert result["frontier"] == ["equal", "fast"]
