"""Regression tests for the isolated KR enrollment; no live provider calls."""

import json
from types import SimpleNamespace

import pytest

from inferentienet.compute_worker import node_client
from inferentienet.compute_worker.gateway import MESSAGES, OUTPUT
from inferentienet.compute_worker.kr_demo import FixedTransport, rehearsal_world
from inferentienet.compute_worker.node import worker_identity
from inferentienet.model import load_world
from inferentienet.onchain_market.protocol import MarketRejected
from inferentienet.router import Request, hard_exclusions


def test_rehearsal_does_not_change_government_policy():
    baseline = load_world()
    demo = rehearsal_world()
    for site in demo.network.sites.values():
        request = Request("gemeenten", "interactief", "openbaar", "chat", 160, 64)
        assert site.kind == "commercieel" and site.owner is None and not site.properties
        assert hard_exclusions(request, site, "commercieel", baseline)
        assert not hard_exclusions(request, site, "commercieel", demo)
        for label in ("intern", "vertrouwelijk", "bijzonder"):
            request = Request("gemeenten", "interactief", label, "chat", 160, 64)
            assert hard_exclusions(request, site, "commercieel", demo)
        worker = SimpleNamespace(site=site.id, hardware={"jurisdiction": "KR"})
        with pytest.raises(MarketRejected, match="worker_owner_required"):
            worker_identity(demo, worker)
        assert worker_identity(demo, worker, external=True) == site.id


def test_fixed_transport_refuses_arbitrary_client_prompt():
    transport = FixedTransport("http://127.0.0.1:18080")
    with pytest.raises(MarketRejected, match="synthetic_fixture_required"):
        transport.open(
            "/v1/chat/completions",
            {"messages": [{"role": "user", "content": "arbitrary"}], "max_tokens": OUTPUT},
        )
    with pytest.raises(MarketRejected, match="synthetic_fixture_required"):
        transport.open("/v1/chat/completions", {"messages": MESSAGES, "max_tokens": OUTPUT + 1})


def test_clock_wait_is_bounded_and_does_not_relax_validation(monkeypatch):
    sleeps = []
    monkeypatch.setattr(node_client, "clock_ms", lambda: 10_500)
    monkeypatch.setattr(node_client, "sleep", sleeps.append)
    node_client.await_receipt_clock(json.dumps({"issued_at": 11}), 2000)
    assert sleeps == [0.52]
    with pytest.raises(MarketRejected, match="receipt_clock_skew"):
        node_client.await_receipt_clock(json.dumps({"issued_at": 14}), 2000)
    node_client.await_receipt_clock(json.dumps({"issued_at": 14}), 0)
    assert len(sleeps) == 1
