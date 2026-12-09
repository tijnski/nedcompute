"""Independent lifecycle checks using synthetic data and in-process faults."""

import json
from itertools import product
from uuid import UUID

import pytest
from inferentienet import admission
from inferentienet.gateway import Gateway
from inferentienet.model import load_world
from inferentienet.providers import BackendRequest, gateway_runtime
from inferentienet.providers.backends import MockBackend

BODY_MARKER = "onegov synthetic message for the red-team fixture"
ORIGIN = "uitvoering"


@pytest.fixture
def cluster():
    world = load_world()
    peer_tokens = {org: f"synthetic-token-for-agent10-tests-{org}" for org in world.network.organisations}
    adapters = {
        org: gateway_runtime.StrictGateway(Gateway(world, org), admission, ({}, peer_tokens, {}))
        for org in (ORIGIN, "provincie")
    }
    try:
        yield adapters
    finally:
        for adapter in adapters.values():
            adapter.close()
            for receiver in adapter.local.values():
                for worker in receiver.workers:
                    worker.join(timeout=3)
                    assert not worker.is_alive()


class UncertainMock(MockBackend):
    def generate(self, request, timeout_s):
        raise TimeoutError("synthetic backend response lost")


def submit(receiver, site, number, *, backend, deadline=None):
    request_id = str(UUID(int=2 * number))
    attempt_id = str(UUID(int=2 * number + 1))
    request = admission.AdmissionRequest(
        request_id=request_id,
        attempt_id=attempt_id,
        origin_org=ORIGIN,
        receiver_org=ORIGIN,
        tier="interactief",
        data_class="openbaar",
        model_profile="chat",
        reserved_work_units=1,
        deadline=deadline,
        authorized=True,
        policy_eligible=True,
    )
    payload = BackendRequest(
        request_id=request_id,
        attempt_id=attempt_id,
        origin_org=ORIGIN,
        provider_id=site,
        model_id="test-model",
        messages=[{"role": "user", "content": BODY_MARKER}],
        max_output_tokens=1,
    )
    attempt = receiver.submit(request, payload, backend, estimate=10)
    assert attempt is not None
    return attempt


def occupy_workers(adapter):
    site, receiver = next(iter(adapter.local.items()))
    for number in range(receiver.concurrency):
        attempt = submit(receiver, site, number, backend=UncertainMock())
        with receiver.cv:
            assert receiver.cv.wait_for(lambda attempt=attempt: attempt.state == "unknown", timeout=3)
    return site, receiver


def test_peer_partition_and_recovery_discard_old_planning_state(cluster, monkeypatch):
    local, peer = cluster[ORIGIN], cluster["provincie"]
    local.gw.peers["provincie"] = "http://127.0.0.1:1"
    peer_sites = set(peer.local)
    assert peer_sites
    connected = True

    def status_transport(url, *, timeout, headers=None):
        assert url == "http://127.0.0.1:1/federation/v1/status"
        assert 0 < timeout <= 5
        if hasattr(peer, "peer_authorized"):
            assert headers is not None
            assert peer.peer_authorized(headers)
        if not connected:
            raise TimeoutError("synthetic peer partition")
        return 200, peer.status(), {}

    monkeypatch.setattr(gateway_runtime, "request_json", status_transport)
    assert peer_sites <= local.snapshots().keys()
    connected = False
    assert local.snapshots().keys() == local.local.keys()
    connected = True
    assert peer_sites <= local.snapshots().keys()


@pytest.mark.parametrize("rollover_windows", [1, 2, 5])
def test_unknown_reservations_survive_rollover_and_queued_work_expires(cluster, rollover_windows):
    site, receiver = occupy_workers(cluster[ORIGIN])
    with receiver.cv:
        now = receiver.clock()
        receiver.clock = lambda: now
        queued = submit(receiver, site, 100, backend=MockBackend(), deadline=now + 5)
        assert queued.state == "queued"
        assert receiver._snapshot().outstanding_work_units == receiver.concurrency + 1

        now += receiver.policy.window_seconds * rollover_windows
        after = receiver._snapshot()
        assert queued.state == "cancelled"
        assert queued.reason == "deadline_expired"
        assert after.queued_requests == 0
        assert after.outstanding_work_units == receiver.concurrency
        assert after.served_by_org_tier == {}


@pytest.mark.xfail(
    strict=True, raises=pytest.fail.Exception, reason="RT-06: exhausted mock site reported ready"
)
def test_snapshot_degrades_site_when_all_slots_have_unknown_outcomes(cluster):
    adapter = cluster[ORIGIN]
    site, receiver = occupy_workers(adapter)
    snapshot = adapter.snapshot()
    row = next(p for p in snapshot["providers"] if p["id"] == site)
    assert row["in_flight_requests"] == receiver.concurrency
    if row["status"] not in {"degraded", "unavailable"}:
        pytest.fail(f"{site}: {row['status']} with {receiver.concurrency} unresolved execution slots")


def test_completed_mock_snapshot_omits_workload_content(cluster):
    adapter = cluster[ORIGIN]
    site, receiver = next(iter(adapter.local.items()))
    attempt = submit(receiver, site, 101, backend=MockBackend())
    with receiver.cv:
        assert receiver.cv.wait_for(lambda: attempt.state == "completed", timeout=3)
    snapshot = adapter.snapshot()
    assert snapshot["requests"][0]["state"] == "completed"
    assert snapshot["requests"][0]["usage"]["input_tokens_actual"] is None
    assert snapshot["requests"][0]["usage"]["cost_eur"] is None
    serialized = json.dumps(snapshot)
    assert BODY_MARKER not in serialized
    assert attempt.result.content not in serialized


def test_reference_work_admission_conserves_capacity_and_reserves_across_workloads():
    cases = product((80, 120), (10, 20), (10, 20), (ORIGIN, "provincie"), admission.TIERS)
    for capacity, local_reserve, critical_reserve, requesting, tier in cases:
        policy = admission.AdmissionPolicy(
            version="independent-fixture",
            max_queue_requests=32,
            max_request_work_units=capacity,
            local_reserved_work_units=local_reserve,
            critical_reserved_work_units=critical_reserve,
            org_weights={ORIGIN: 1.0, "provincie": 1.0},
            tier_order=admission.TIERS,
            borrow_idle=True,
            window_seconds=30,
        )
        reserved = {ORIGIN: {"interactief": 45}, "provincie": {"kritiek": 15}}
        snapshot = admission.AdmissionSnapshot(
            now=1,
            window_started_at=0,
            capacity_work_units=capacity,
            outstanding_work_units=60,
            queued_requests=0,
            reserved_by_org_tier=reserved,
            served_by_org_tier={},
            pending_by_org_tier={},
            seen_attempt_ids=frozenset(),
        )
        for work in range(1, capacity + 1):
            request = admission.AdmissionRequest(
                request_id="request",
                attempt_id="attempt",
                origin_org=requesting,
                receiver_org=ORIGIN,
                tier=tier,
                data_class="openbaar",
                model_profile="chat",
                reserved_work_units=work,
                deadline=20,
                authorized=True,
                policy_eligible=True,
            )
            decision = admission.check_admission(request, snapshot, policy)
            fits = (
                60 + work <= capacity
                and (requesting == ORIGIN or 15 + work <= capacity - local_reserve)
                and (tier == "kritiek" or 45 + work <= capacity - critical_reserve)
            )
            assert decision.allowed == fits, (capacity, local_reserve, critical_reserve, request)
            assert decision.reserved_work_units == (work if fits else 0)
