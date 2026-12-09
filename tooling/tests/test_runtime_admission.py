"""Runtime lock/lifecycle and HTTP seam tests against an explicit contract-shaped double.

These are NOT independent tests of the scheduler implementation.
"""

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from test_greenpt_backend import Transport, backend, request

from inferentienet.gateway import start_all
from inferentienet.httpjson import request_json
from inferentienet.providers import BackendRequest, MockBackend
from inferentienet.runtime_admission import ReceiverRuntime

ORGS = ("ministerie", "uitvoering", "provincie", "gemeenten")
TIERS = ("kritiek", "interactief", "batch")


def check(q, s, p):
    def no(reason):
        return SimpleNamespace(allowed=False, reason_code=reason, reserved_work_units=0, borrowed=False)

    if not q.authorized:
        return no("unauthorized")
    if not q.policy_eligible:
        return no("policy_denied")
    if q.deadline is not None and q.deadline <= s.now:
        return no("deadline_expired")
    if q.attempt_id in s.seen_attempt_ids:
        return no("duplicate_attempt")
    if s.queued_requests >= p.max_queue_requests:
        return no("queue_full")
    w = q.reserved_work_units
    if not 0 < w <= p.max_request_work_units or s.outstanding_work_units + w > s.capacity_work_units:
        return no("capacity_exhausted")
    external = sum(sum(v.values()) for k, v in s.reserved_by_org_tier.items() if k != q.receiver_org)
    if q.origin_org != q.receiver_org and external + w > s.capacity_work_units - p.local_reserved_work_units:
        return no("local_protection")
    noncritical = sum(v.get("interactief", 0) + v.get("batch", 0) for v in s.reserved_by_org_tier.values())
    if q.tier != "kritiek" and noncritical + w > s.capacity_work_units - p.critical_reserved_work_units:
        return no("critical_reserve")
    return SimpleNamespace(allowed=True, reason_code="accepted", reserved_work_units=w, borrowed=False)


def select(candidates, s, p):
    if not candidates:
        return None
    return min(candidates, key=lambda q: (p.tier_order.index(q.tier), q.attempt_id)).attempt_id


API = SimpleNamespace(
    AdmissionRequest=SimpleNamespace,
    AdmissionPolicy=SimpleNamespace,
    AdmissionSnapshot=SimpleNamespace,
    check_admission=check,
    select_next=select,
)


def policy(**overrides):
    p = dict(
        version="test-only",
        max_queue_requests=10,
        max_request_work_units=100,
        local_reserved_work_units=30,
        critical_reserved_work_units=20,
        org_weights={o: 1.0 for o in ORGS},
        tier_order=TIERS,
        borrow_idle=True,
        window_seconds=10,
    )
    p.update(overrides)
    return SimpleNamespace(**p)


class BlockingMock(MockBackend):
    def __init__(self):
        self.started, self.release = threading.Event(), threading.Event()
        self.calls = 0

    def generate(self, q, timeout_s):
        self.calls += 1
        self.started.set()
        assert self.release.wait(5)
        return super().generate(q, timeout_s)


def req(aid, work=40, origin="gemeenten", tier="interactief", deadline=None, eligible=True):
    return SimpleNamespace(
        request_id="r" + aid,
        attempt_id=aid,
        origin_org=origin,
        receiver_org="uitvoering",
        tier=tier,
        data_class="openbaar",
        model_profile="chat",
        reserved_work_units=work,
        deadline=deadline,
        authorized=True,
        policy_eligible=eligible,
    )


@pytest.fixture(params=["double", "real"])
def admission_api(request):
    if request.param == "double":
        return API
    return pytest.importorskip("inferentienet.admission", reason="agent 1 not present in isolated branch")


def policy_for(api, **overrides):
    return api.AdmissionPolicy(**vars(policy(**overrides)))


def request_for(api, q):
    return api.AdmissionRequest(**vars(q)) if isinstance(q, SimpleNamespace) else q


def submit(rt, q, b):
    q = request_for(rt.api, q)
    return rt.submit(
        q, BackendRequest(q.request_id, q.attempt_id, q.origin_org, "uvo-rc1", "test", [], 1), b, 1
    )


def outstanding(rt):
    with rt.cv:
        return rt._snapshot().outstanding_work_units


def test_concurrent_hardcap_external_and_critical(admission_api):
    b = BlockingMock()
    rt = ReceiverRuntime(
        org="uitvoering",
        admission=admission_api,
        policy=policy_for(admission_api),
        capacity=100,
        concurrency=1,
    )
    try:
        gate = threading.Barrier(8)

        def worker(i):
            gate.wait()
            return submit(rt, req(str(i), work=40), b)

        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(worker, range(8)))
        assert sum(a.reserved_at is not None for a in attempts) == 1
        assert outstanding(rt) == 40 and b.started.wait(1)
        a = submit(rt, req("local", work=40, origin="uitvoering"), b)
        assert a.reserved_at is not None
        assert submit(rt, req("noncritical", work=1, origin="uitvoering"), b).reason == "critical_reserve"
        c = submit(rt, req("critical", work=20, origin="uitvoering", tier="kritiek"), b)
        assert c.reserved_at is not None and outstanding(rt) == 100
        assert (
            submit(rt, req("over", work=1, origin="uitvoering", tier="kritiek"), b).reason
            == "capacity_exhausted"
        )
        assert b.calls == 1
        b.release.set()
        for a in [*attempts, c]:
            rt.wait(a)
        assert outstanding(rt) == 0
    finally:
        b.release.set()
        rt.close()


def test_queue_bound_expiry_cancellation_and_window(admission_api):
    b = BlockingMock()
    clock = [100.0]
    rt = ReceiverRuntime(
        org="uitvoering",
        admission=admission_api,
        policy=policy_for(admission_api, max_queue_requests=1),
        capacity=100,
        concurrency=1,
        clock=lambda: clock[0],
    )
    try:
        running = submit(rt, req("running", work=10, deadline=101), b)
        assert b.started.wait(1)
        queued = submit(rt, req("queued", work=10, deadline=101), b)
        assert submit(rt, req("full", work=10), b).reason == "queue_full"
        clock[0] = 111
        assert outstanding(rt) == 10 and queued.state == "cancelled" and running.state == "running"
        assert not rt.cancel("running", "gemeenten")
        second = submit(rt, req("cancel", work=10), b)
        assert rt.cancel("cancel", "gemeenten") and second.state == "cancelled"
        b.release.set()
        rt.wait(running)
        assert outstanding(rt) == 0
    finally:
        b.release.set()
        rt.close()


def test_duplicate_foreign_attempt_and_io_outside_lock(admission_api):
    b = BlockingMock()
    rt = ReceiverRuntime(
        org="uitvoering",
        admission=admission_api,
        policy=policy_for(admission_api),
        capacity=100,
        concurrency=1,
    )
    try:
        q = req("a")
        a = submit(rt, q, b)
        assert b.started.wait(1)
        assert submit(rt, q, b) is a
        assert submit(rt, req("a", origin="ministerie"), b) is None
        assert submit(rt, req("other", eligible=False), b).reason == "policy_denied"
        assert outstanding(rt) == 40 and b.calls == 1
        b.release.set()
        rt.wait(a)
        assert submit(rt, q, b) is a and b.calls == 1
    finally:
        b.release.set()
        rt.close()


def test_budget_concurrent_timeout_retains_reservations(admission_api):
    entered = threading.Event()
    release = threading.Event()

    class SlowTransport(Transport):
        def __call__(self, url, key, payload, timeout):
            if payload is not None:
                entered.set()
                assert release.wait(5)
            return super().__call__(url, key, payload, timeout)

    t = SlowTransport(error=TimeoutError())
    live = backend(t)
    charge = live.reserve_cost(request())
    rt = ReceiverRuntime(
        org="uitvoering",
        admission=admission_api,
        policy=policy_for(admission_api),
        capacity=100,
        concurrency=1,
        budget=charge,
    )

    def call(i):
        aid = str(i)
        q = req(aid, work=10, origin="uitvoering")
        b = request(aid)
        b = BackendRequest(
            q.request_id, aid, q.origin_org, b.provider_id, b.model_id, b.messages, b.max_output_tokens
        )
        return rt.submit(request_for(admission_api, q), b, live, 1)

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            attempts = list(pool.map(call, range(6)))
        a = next(a for a in attempts if a.reserved_at)
        assert entered.wait(1)
        assert sum(a.reserved_at is not None for a in attempts) == 1
        assert all(a.reason == "budget_exhausted" for a in attempts if not a.reserved_at)
        assert rt.remaining() == 0
        release.set()
        rt.wait(a)
        assert a.state == "unknown" and outstanding(rt) == 10 and rt.remaining() == 0
        assert rt.submit(a.admission, a.backend_request, live, 1) is a
        assert not rt.cancel(a.admission.attempt_id, "uitvoering")
        assert sum(payload is not None for _, payload in t.calls) == 1
    finally:
        release.set()
        rt.close()


@pytest.fixture
def cluster(world):
    client = {o: "client-" + o + "-x" * 20 for o in ORGS}
    peer = {o: "peer-" + o + "-x" * 20 for o in ORGS}
    critical = {o: "" for o in ORGS}
    started = start_all(
        world,
        use_default_ports=False,
        runtime_options=dict(api=API, creds=(client, peer, critical), mode="coordinated"),
    )
    try:
        urls = {gw.org: f"http://127.0.0.1:{server.server_address[1]}" for gw, server, _ in started}
        yield urls, client, peer, started
    finally:
        for gw, server, _ in started:
            server.shutdown()
            server.server_close()
            gw.runtime.close()


def test_http_strict_snapshot_and_peer_identity(cluster):
    urls, client, peer, started = cluster
    url = urls["uitvoering"]
    body = {"model": "auto", "messages": [{"role": "user", "content": "PRIVATE-SENTINEL"}]}
    headers = {
        "Authorization": "Bearer " + client["uitvoering"],
        "X-Data-Class": "bijzonder",
        "X-Request-Id": str(uuid.uuid4()),
        "X-Attempt-Id": str(uuid.uuid4()),
    }
    status, resp, _ = request_json(url + "/v1/chat/completions", body, headers)
    assert status == 200 and resp["simulated"] is True and resp["state"] == "completed"
    assert request_json(url + "/v1/chat/completions", body, headers)[1] == resp
    assert request_json(url + "/v1/chat/completions", body, {"X-Data-Class": "openbaar"})[0] == 403
    assert request_json(url + "/v1/chat/completions", body, {**headers, "X-Tier": "kritiek"})[0] == 403
    fake = {"X-Origin-Org": "gemeenten", "X-Target-Site": "uvo-rc1", "X-Data-Class": "openbaar"}
    assert request_json(url + "/federation/v1/chat/completions", body, fake)[0] == 403
    valid = {
        **fake,
        "Authorization": "Bearer " + peer["gemeenten"],
        "X-Data-Class": "bijzonder",
        "X-Request-Id": str(uuid.uuid4()),
        "X-Attempt-Id": str(uuid.uuid4()),
    }
    assert (
        request_json(url + "/federation/v1/chat/completions", {**body, "model": "nl-middel-32b"}, valid)[0]
        == 403
    )
    status, snap, _ = request_json(url + "/demo/v1/snapshot")
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2] / "submissions/fairshare/contracts/snapshot.schema.json"
        ).read_text()
    )
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(snap)
    assert status == 200 and not snap["fixture"] and len(snap["organisations"]) == 4
    assert len(snap["requests"]) == 2 and len(snap["providers"]) == 5
    assert "PRIVATE-SENTINEL" not in json.dumps(snap) and client["uitvoering"] not in json.dumps(snap)


def test_http_greenpt_denied_or_unconfigured(cluster):
    urls, client, _, _ = cluster
    url = urls["gemeenten"] + "/v1/chat/completions"
    headers = {"Authorization": "Bearer " + client["gemeenten"], "X-Demo-Profile": "greenpt-public"}
    body = {"model": "gemma4", "messages": request().messages, "max_tokens": 64}
    assert request_json(url, body, headers)[0] == 400
    assert request_json(url, body, {**headers, "X-Data-Class": "vertrouwelijk"})[0] == 403
    assert request_json(url, body, {**headers, "X-Data-Class": "openbaar"})[0] == 503


def test_real_agent1_seam_if_integrated(world):
    admission = pytest.importorskip("inferentienet.admission", reason="agent 1 not integrated on this branch")
    rt = ReceiverRuntime(
        org="uitvoering",
        admission=admission,
        policy=admission.AdmissionPolicy(**vars(policy())),
        capacity=100,
    )
    try:
        q = admission.AdmissionRequest(**vars(req("real", work=5, origin="uitvoering")))
        a = submit(rt, q, MockBackend())
        assert rt.wait(a).state == "completed"
    finally:
        rt.close()


def test_peer_timeout_blocks_new_logical_attempt(cluster, monkeypatch):
    from inferentienet.providers import gateway_runtime

    urls, client, _, _ = cluster
    real_transport = gateway_runtime.request_json
    calls = []

    def timeout_after_dispatch(url, payload=None, headers=None, timeout=5):
        if payload is not None:
            calls.append(url)
            raise TimeoutError("ambiguous peer transport")
        return real_transport(url, payload, headers, timeout)

    monkeypatch.setattr(gateway_runtime, "request_json", timeout_after_dispatch)
    headers = {
        "Authorization": "Bearer " + client["gemeenten"],
        "X-Data-Class": "vertrouwelijk",
        "X-Request-Id": str(uuid.uuid4()),
        "X-Attempt-Id": str(uuid.uuid4()),
    }
    body = {"model": "auto", "messages": [{"role": "user", "content": "synthetic demo"}]}
    url = urls["gemeenten"] + "/v1/chat/completions"
    status, response, _ = request_json(url, body, headers)
    assert status == 503 and response["state"] == "unknown"
    assert request_json(url, body, headers)[1] == response
    assert request_json(url, body, {**headers, "X-Attempt-Id": str(uuid.uuid4())})[0] == 409
    assert len(calls) == 1
    _, snapshot, _ = request_json(urls["gemeenten"] + "/demo/v1/snapshot")
    row = next(r for r in snapshot["requests"] if r["attempt_id"] == headers["X-Attempt-Id"])
    assert row["state"] == "unknown" and row["reserved_work_units"] is None


@pytest.mark.parametrize(
    "model_id,input_price,output_price,cost",
    [("gemma4", 0.50, 1.50, "0.000014"), ("glm-5.3-flash", 0.11, 0.44, "0.00000352")],
)
def test_greenpt_gateway_end_to_end_with_transport_double(
    world, tmp_path, monkeypatch, model_id, input_price, output_price, cost
):
    import yaml

    from inferentienet import gateway

    transport = Transport(model=model_id, price=input_price)
    live = backend(
        transport, model_id=model_id, input_eur_per_million=input_price, output_eur_per_million=output_price
    )
    monkeypatch.setattr(gateway, "live_backend", lambda cfg, budget, org: live)
    root = Path(__file__).resolve().parents[2]
    cfg = yaml.safe_load((root / "data/providers.yaml").read_text())
    cfg.update(
        model_id=model_id, input_eur_per_million=str(input_price), output_eur_per_million=str(output_price)
    )
    cfg["account_budget_eur"] = "0.14"
    cfg["verified_commercial_properties"] = ["eu_jurisdiction", "zdr"]
    cfg["commercial_assurance_reference"] = "synthetic-policy-fixture"
    cfg["org_budgets_eur"]["gemeenten"] = "0.14"
    config = tmp_path / "providers.yaml"
    config.write_text(yaml.safe_dump(cfg))
    client = {o: "client-" + o + "-x" * 20 for o in ORGS}
    peer = {o: "peer-" + o + "-x" * 20 for o in ORGS}
    started = start_all(
        world,
        use_default_ports=False,
        runtime_options=dict(
            api=API,
            creds=(client, peer, {o: "" for o in ORGS}),
            mode="coordinated",
            execution_mode="live",
            provider_config=config,
        ),
    )
    try:
        gw, srv, _ = next(x for x in started if x[0].org == "gemeenten")
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        headers = {
            "Authorization": "Bearer " + client["gemeenten"],
            "X-Demo-Profile": "greenpt-public",
            "X-Data-Class": "vertrouwelijk",
        }
        body = {"model": model_id, "messages": request().messages, "max_tokens": 64}
        assert request_json(url + "/v1/chat/completions", body, headers)[0] == 403
        assert len(transport.calls) == 2  # discovery/pricing only
        headers.update(
            {"X-Data-Class": "openbaar", "X-Request-Id": str(uuid.uuid4()), "X-Attempt-Id": str(uuid.uuid4())}
        )
        other_model = "gemma4" if model_id != "gemma4" else "glm-5.3-flash"
        assert request_json(url + "/v1/chat/completions", {**body, "model": other_model}, headers)[0] == 400
        assert len(transport.calls) == 2
        headers.update({"X-Request-Id": str(uuid.uuid4()), "X-Attempt-Id": str(uuid.uuid4())})
        status, response, _ = request_json(url + "/v1/chat/completions", body, headers)
        assert status == 200 and response["simulated"] is False
        assert response["model"] == model_id
        assert response["usage"]["usage_source"] == "provider_reported"
        assert request_json(url + "/v1/chat/completions", body, headers)[1] == response
        assert sum(p is not None for _, p in transport.calls) == 1
        assert gw.runtime.cloud.remaining() == gw.runtime.cloud.budget - Decimal(cost)
        _, snapshot, _ = request_json(url + "/demo/v1/snapshot")
        schema = json.loads((root / "submissions/fairshare/contracts/snapshot.schema.json").read_text())
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(snapshot)
        assert next(p for p in snapshot["providers"] if p["id"] == "greenpt-eu")["model_id"] == model_id
        row = next(r for r in snapshot["requests"] if r["attempt_id"] == headers["X-Attempt-Id"])
        assert row["execution_mode"] == "live" and row["usage"]["cost_eur"] is None
        assert "synthetic answer" not in json.dumps(snapshot)
    finally:
        for g, server, _ in started:
            server.shutdown()
            server.server_close()
            g.runtime.close()


def test_real_fairshare_http_attribution_and_policy(world):
    pytest.importorskip("inferentienet.admission", reason="agent 1 not integrated on this branch")
    from inferentienet.router import Request, planning_admission

    client = {o: "client-" + o + "-x" * 20 for o in ORGS}
    peer = {o: "peer-" + o + "-x" * 20 for o in ORGS}
    started = start_all(
        world,
        use_default_ports=False,
        runtime_options=dict(creds=(client, peer, {o: "" for o in ORGS}), mode="fair-share"),
    )
    gws = {g.org: g for g, _, _ in started}
    urls = {g.org: f"http://127.0.0.1:{s.server_address[1]}" for g, s, _ in started}
    block = BlockingMock()
    for g in gws.values():
        g.runtime.mock = block
        for site_id, rt in g.runtime.local.items():
            site = world.network.sites[site_id]
            assert rt.policy == world.policy.fair_share.admission_policy(
                rt.capacity, world.policy.version, site
            )
    headers = {
        "Authorization": "Bearer " + client["gemeenten"],
        "X-Data-Class": "vertrouwelijk",
        "X-Request-Id": str(uuid.uuid4()),
        "X-Attempt-Id": str(uuid.uuid4()),
    }
    body = {"model": "auto", "messages": [{"role": "user", "content": "Fictieve taak"}], "max_tokens": 64}
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                request_json, urls["gemeenten"] + "/v1/chat/completions", body, headers, timeout=15
            )
            try:
                assert block.started.wait(3)
                snapshots = gws["gemeenten"].runtime.snapshots()
                active = [(sid, st) for sid, st in snapshots.items() if st.external_load_s > 0]
                assert len(active) == 1
                sid, st = active[0]
                site = world.network.sites[sid]
                assert site.owner != "gemeenten"
                assert st.reserved_by_org_tier["gemeenten"]["interactief"] == pytest.approx(
                    st.external_load_s
                )
                assert st.total_load_s == pytest.approx(st.external_load_s)
                assert st.queued_requests == 0 and st.pending_by_org_tier == {}
                assert st.now >= st.window_started_at > 0
                q = Request("gemeenten", "interactief", "vertrouwelijk", "chat", 8, 8, id="probe")
                d = planning_admission(q, st, site, 1.0, world, "middel")
                assert d.allowed, d.reason_code
                _, snap, _ = request_json(urls["ministerie"] + "/demo/v1/snapshot")
                assert snap["policy_version"] == world.policy.version
                assert any(
                    row["state"] == "running" and row["attempt_id"] == headers["X-Attempt-Id"]
                    for row in snap["requests"]
                )
            finally:
                block.release.set()
            status, response, _ = future.result(timeout=10)
        assert status == 200 and response["routing"]["outcome"] == "federatie"
        st = gws["gemeenten"].runtime.snapshots()[sid]
        assert st.external_load_s == 0
        assert st.served_by_org_tier["gemeenten"]["interactief"] > 0
        assert block.calls == 1
        assert request_json(urls["gemeenten"] + "/v1/chat/completions", body, headers)[1] == response
        assert block.calls == 1
    finally:
        block.release.set()
        for g, srv, _ in started:
            srv.shutdown()
            srv.server_close()
            g.runtime.close()


def test_runtime_remaining_headroom_rejects_sub_ulp_work(admission_api):
    """Independent hardcap guard must not rely on rounded used + requested."""
    block = BlockingMock()
    rt = ReceiverRuntime(
        org="uitvoering",
        admission=admission_api,
        policy=policy_for(admission_api, local_reserved_work_units=0, critical_reserved_work_units=0),
        capacity=100,
        concurrency=1,
    )
    try:
        full = submit(rt, req("full-capacity", work=100, origin="uitvoering", tier="kritiek"), block)
        assert block.started.wait(1) and outstanding(rt) == 100
        assert 100 + 1e-20 == 100
        extra = submit(rt, req("tiny", work=1e-20, origin="uitvoering", tier="kritiek"), block)
        assert extra.state == "rejected" and extra.reserved_at is None
        assert outstanding(rt) == 100 and block.calls == 1
        block.release.set()
        assert rt.wait(full).state == "completed"
    finally:
        block.release.set()
        rt.close()
