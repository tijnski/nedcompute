"""Controlled runtime contracts and canonical worker-market failure fences."""

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from inferentienet.compute_worker.adapters import Frame, LocalHTTP, OpenAIEngine
from inferentienet.compute_worker.gateway import MESSAGES
from inferentienet.compute_worker.profile import profile
from inferentienet.compute_worker.worker import Worker
from inferentienet.httpjson import request_json
from inferentienet.onchain_market.protocol import MarketRejected
from inferentienet.post_quantum.signing import Rejected


class FixtureRuntime:
    name = "fixture"
    capabilities = ("health", "discover_models", "stream", "execute", "usage")
    interrupted = False
    online = True
    calls = 0

    def health(self):
        if not self.online:
            raise OSError("offline")
        return "fixture-version"

    def discover_models(self):
        return {
            "fixture-model": {"digest": "fixture-digest", "max_context_tokens": 2048, "quantization": None}
        }

    def get_telemetry(self, model):
        return {"source": "fixture"}

    def stream(self, model, messages, max_tokens, timeout, context):
        assert messages == MESSAGES and model == "fixture-model"
        self.calls += 1
        yield Frame("fixture output")
        if not self.interrupted:
            yield Frame(terminal=True, usage=(70, 5), finish_reason="stop")


def worker(site):
    return Worker(site, FixtureRuntime(), "fixture-model", "fixture-digest")


def identifier():
    return str(uuid.uuid4())


def test_worker_market_capacity_authorization_stream_and_restart(tmp_path):
    workers = {site: worker(site) for site in ("min-rc1", "uvo-rc1")}
    with profile(tmp_path, workers) as session:
        with pytest.raises(MarketRejected, match="duplicate_job|unknown_job|job_forbidden"):
            session.operator.send(session.actor, "dispatch", {"job": identifier()})
        status, _, _ = request_json(
            session.urls["ministerie"] + "/v1/chat/completions",
            {"model": "auto", "messages": MESSAGES, "max_tokens": 64},
        )
        assert status == 403
        assert session.workers_status()[0]["hybrid_verified"]
        assert workers["min-rc1"].adapter.calls == 0

        session.refresh_offers()
        held = identifier()
        session.reserve(held)
        first = session.net.state()["jobs"][held]["site"]
        events = []
        job = identifier()
        row = session.run(job, lambda event, data: events.append((event, data)))
        assert row["site"] != first and row["state"] == "SETTLED"
        assert row["receipt_verified"] and row["refund"] > 0
        assert [event for event, _ in events] == ["job", "job", "delta", "job", "job"]
        assert row["usage"]["prompt_tokens"] == 70
        assert row["usage"]["completion_tokens"] == 5
        with pytest.raises(MarketRejected, match="duplicate_job"):
            session.run(job, lambda *_: None)
        session.operator.send(session.actor, "cancel", {"job": held})
        result = session.evidence()
        assert sum(result["balances"].values()) == result["issued"]
        settled = session.net.state()["jobs"][job]
        with pytest.raises(MarketRejected, match="invalid_settlement_state"):
            session.settlement(settled, settled["receipt"])

    with profile(tmp_path, workers) as session:
        assert session.net.state()["jobs"][job]["state"] == "SETTLED"
        with pytest.raises(MarketRejected, match="duplicate_job"):
            session.run(job, lambda *_: None)


def test_partial_runtime_keeps_dispatch_and_fences_worker_restart(tmp_path):
    workers = {"min-rc1": worker("min-rc1")}
    workers["min-rc1"].adapter.interrupted = True
    job = identifier()
    events = []
    with profile(tmp_path, workers) as session:
        row = session.run(job, lambda event, data: events.append((event, data)))
        assert row["state"] == "RECONCILIATION_REQUIRED"
        assert ("delta", {"text": "fixture output"}) in events
        assert session.net.state()["jobs"][job]["state"] == "DISPATCHED"
        assert session.workers_status()[0]["available_slots"] == 0
        assert workers["min-rc1"].adapter.calls == 1
        assert session.run(identifier(), lambda *_: None)["state"] == "DEFERRED"
        assert workers["min-rc1"].adapter.calls == 1
    with pytest.raises(Rejected, match="unresolved_execution_requires_operator_reconciliation"):
        with profile(tmp_path, {"min-rc1": worker("min-rc1")}):
            pytest.fail("unresolved worker restarted")


def test_offline_worker_and_wrong_artifact():
    node = worker("min-rc1")
    assert node.inventory()["available_slots"] == 1
    node.digest = "wrong"
    assert not node.inventory()["online"]
    node.adapter.online = False
    assert not node.inventory()["online"]


def test_vllm_http_and_usage():
    class Runtime(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            data = {
                "/health": b"",
                "/version": b'{"version":"fixture"}',
                "/v1/models": b'{"data":[{"id":"test","max_model_len":2048}]}',
                "/metrics": (
                    b'vllm:num_requests_running{engine="0"} 2\n'
                    b"vllm:num_requests_waiting 3\n"
                    b"vllm:gpu_cache_usage_perc 0.6\n"
                ),
            }
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data[self.path])

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions"
            assert body["stream_options"] == {"include_usage": True} and body["max_tokens"] == 10
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                b'data: {"model":"test","choices":[{"index":0,"delta":{"content":"hi"}}]}\n\n'
                b'data: {"model":"test","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
                b'data: {"model":"test","choices":[],"usage":{"prompt_tokens":12,"completion_tokens":1}}\n\n'
                b"data: [DONE]\n\n"
            )

    with ThreadingHTTPServer(("127.0.0.1", 0), Runtime) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            adapter = OpenAIEngine(LocalHTTP(f"http://127.0.0.1:{server.server_port}"))
            assert adapter.health() == "fixture"
            assert adapter.discover_models()["test"]["max_context_tokens"] == 2048
            observed = adapter.get_telemetry("test")
            assert (observed["active_requests"], observed["queue_depth"], observed["kv_cache_fraction"]) == (
                2,
                3,
                0.6,
            )
            first, final = adapter.stream("test", MESSAGES, 10, 4, 2048)
            assert first.text == "hi" and final.usage == (12, 1)
        finally:
            server.shutdown()
            thread.join()
    with pytest.raises(ValueError):
        LocalHTTP("http://runtime.invalid:8000")


def test_offline_offer_expires_before_refreshing_other_worker(monkeypatch):
    from types import SimpleNamespace

    from inferentienet.compute_worker import profile as module

    published = []
    state = {"jobs": {}, "offers": {"min-rc1": {"expires": 5000}}, "disabled": {}}
    network = SimpleNamespace(state=lambda: state)
    operator = SimpleNamespace(network=network, send=lambda *args: published.append(args))
    market = module.Market.__new__(module.Market)
    market.net, market.operator = network, operator
    times = iter((1000, 5000, 5000))
    monkeypatch.setattr(module, "clock_ms", lambda: next(times))
    pauses = []
    monkeypatch.setattr(module.time, "sleep", pauses.append)
    observations = iter(
        (
            [
                {"worker_id": "min-rc1", "available_slots": 0},
                {"worker_id": "uvo-rc1", "available_slots": 1, "expires_ms": 4000},
            ],
            [
                {"worker_id": "min-rc1", "available_slots": 0},
                {"worker_id": "uvo-rc1", "available_slots": 1, "expires_ms": 20000},
            ],
        )
    )
    monkeypatch.setattr(market, "workers_status", lambda: next(observations))
    market.refresh_offers()
    assert pauses == [4.0]
    assert published == [
        (
            "provider-uvo-rc1",
            "offer",
            {"site": "uvo-rc1", "capacity": 400, "price": 15, "start": 5000, "expires": 20000},
        )
    ]
