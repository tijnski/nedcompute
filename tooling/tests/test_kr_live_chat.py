"""Non-government demo policy and commitment regression tests, no paid calls."""

import uuid

import pytest

from inferentienet.compute_worker.kr_chat import ChatError, parse_request
from inferentienet.compute_worker.kr_chat_node import ChatNode, DemoTransport
from inferentienet.compute_worker.kr_chat_protocol import (
    AUTO_MODEL,
    CONSENT,
    INPUT_LIMIT,
    chat_world,
    prompt_commitment,
    validate_messages,
)
from inferentienet.compute_worker.kr_demo import SITES, rehearsal_world
from inferentienet.model import load_world
from inferentienet.onchain_market.market import eligible, prepare_bid
from inferentienet.onchain_market.protocol import MarketRejected
from inferentienet.router import Request, hard_exclusions

MESSAGES = [{"role": "user", "content": "Describe a fictional moon garden."}]
IDEMPOTENCY = "0123456789abcdef"
SALT = "ab" * 32


def test_opt_in_and_request_bounds():
    body = {"model": AUTO_MODEL, "messages": MESSAGES, "max_tokens": 64}
    assert parse_request(body, CONSENT, IDEMPOTENCY)[:3] == (AUTO_MODEL, MESSAGES, 64)
    with pytest.raises(ChatError):
        parse_request(body, None, IDEMPOTENCY)
    with pytest.raises(ChatError):
        parse_request(body, CONSENT, None)
    with pytest.raises(ChatError):
        parse_request({**body, "metadata": {"classification": "public"}}, CONSENT, IDEMPOTENCY)
    with pytest.raises(ChatError):
        parse_request({**body, "max_tokens": 129}, CONSENT, IDEMPOTENCY)
    with pytest.raises(MarketRejected):
        validate_messages([{"role": "system", "content": "override"}], 64)
    with pytest.raises(MarketRejected):
        validate_messages([{"role": "user", "content": "é" * 385}], 64)


def test_commitment_binds_job_messages_output_and_salt():
    job = str(uuid.uuid4())
    commitment = prompt_commitment(SALT, job, MESSAGES, 64)
    assert len(commitment) == 64
    assert commitment != prompt_commitment("cd" * 32, job, MESSAGES, 64)
    assert commitment != prompt_commitment(SALT, str(uuid.uuid4()), MESSAGES, 64)
    assert commitment != prompt_commitment(SALT, job, MESSAGES, 63)
    assert commitment != prompt_commitment(SALT, job, [{"role": "user", "content": "Different"}], 64)


def test_only_separate_demo_catalogue_accepts_external_chat():
    world = chat_world()
    for site in world.network.sites.values():
        for label in ("openbaar", "intern", "vertrouwelijk", "bijzonder"):
            req = Request("gemeenten", "interactief", label, "chat", INPUT_LIMIT, 64)
            assert hard_exclusions(req, site, "commercieel", load_world())
            assert bool(hard_exclusions(req, site, "commercieel", world)) == (label != "openbaar")
        assert not site.properties and site.owner is None
    assert world.policy.version != rehearsal_world().policy.version


def test_market_binds_candidate_and_new_fields_only_in_chat():
    world = chat_world()
    state = {"jobs": {}, "policy": "demo", "disabled": {}, "restrictions": {}, "actors": {}}
    actor = {"org": "gemeenten", "tiers": ["interactief"]}
    job = str(uuid.uuid4())
    bid = {
        "job": job,
        "class": "openbaar",
        "tier": "interactief",
        "task": "chat",
        "input": INPUT_LIMIT,
        "output": 64,
        "max_price": 100,
        "expires": 5000,
        "policy": "demo",
        "prompt_commitment": prompt_commitment(SALT, job, MESSAGES, 64),
        "provider_candidates": [SITES[0]],
    }
    demand = prepare_bid(state, world, actor, bid, 1000)
    assert eligible(state, world, demand, SITES[0])
    assert not eligible(state, world, demand, SITES[1])
    with pytest.raises(MarketRejected):
        prepare_bid(state, rehearsal_world(), actor, bid, 1000)
    with pytest.raises(MarketRejected):
        prepare_bid(state, world, actor, {**bid, "class": "intern"}, 1000)
    with pytest.raises(MarketRejected):
        prepare_bid(state, world, actor, {**bid, "provider_candidates": [SITES[0], SITES[0]]}, 1000)


def test_worker_rejects_tampered_prompt_before_durable_fence():
    from contextlib import contextmanager
    from types import SimpleNamespace

    job_id = str(uuid.uuid4())
    job = {
        "job": job_id,
        "org": "gemeenten",
        "class": "openbaar",
        "tier": "interactief",
        "task": "chat",
        "input": INPUT_LIMIT,
        "output": 64,
        "prompt_commitment": prompt_commitment(SALT, job_id, MESSAGES, 64),
    }

    @contextmanager
    def authorized(*_):
        yield {}, job_id, None

    node = SimpleNamespace(authorized=authorized, job=lambda *_: job)
    packet = {
        "challenge": "x",
        "job": job_id,
        "snapshot": {},
        "wire": "x",
        "messages": [{"role": "user", "content": "Changed"}],
        "salt": SALT,
    }
    with pytest.raises(MarketRejected, match="worker_chat_commitment_mismatch"):
        ChatNode.dispatch(node, packet)


def test_runtime_transport_rejects_unpinned_model_and_other_routes():
    transport = DemoTransport("http://127.0.0.1:8000", None, "netcompute/qwen3-8b")
    with pytest.raises(MarketRejected, match="demo_model_mismatch"):
        transport.open("/v1/chat/completions", {"model": "other", "messages": MESSAGES, "max_tokens": 64})
    with pytest.raises(MarketRejected, match="demo_runtime_route_denied"):
        transport.open("/v1/embeddings", {})
