"""Qualify the signed state machine, voting persistence and runtime integration."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from http.server import ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.request import urlopen

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from inferentienet import catalog
from inferentienet.httpjson import request_json
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import (
    Network,
    Validator,
    audit_chain,
    clock_ms,
    proof,
    verify_certificate,
    verify_proof,
)
from inferentienet.onchain_market.demo import (
    MESSAGE,
    Operator,
    demonstrate,
    portal_handler,
    provision,
    provision_employee,
)
from inferentienet.onchain_market.evaluate import examine, new_book
from inferentienet.onchain_market.market import accounting_units, eligible, pick
from inferentienet.onchain_market.protocol import MarketRejected, digest, transaction
from inferentienet.onchain_market.runtime import seal_settlement
from inferentienet.onchain_market.state import apply, initial_state
from inferentienet.post_quantum.signing import HybridSigner
from inferentienet.simulate import apply_overlays, scenario_by_id


@pytest.fixture
def market():
    world = load_world()
    genesis, keys, validators = provision(world)
    return world, genesis, keys, validators


def test_policy_matrix_and_assurances(market):
    world, genesis, *_ = market
    state = initial_state(genesis)
    demand = {
        "org": "ministerie",
        "tier": "batch",
        "task": "chat",
        "model": "middel",
        "input": 20,
        "output": 20,
    }
    sites = ("min-rc1", "uvo-rc1", "onderzoek-ai", "eu-cloud")
    expected = {
        "openbaar": (True, True, True, True),
        "intern": (True, True, True, True),
        "vertrouwelijk": (True, True, False, False),
        "bijzonder": (True, False, False, False),
        "": (False, False, False, False),
    }
    for classification, allowed in expected.items():
        assert (
            tuple(eligible(state, world, {**demand, "class": classification}, site) for site in sites)
            == allowed
        )

    cloud = world.network.sites["eu-cloud"]
    cloud = replace(cloud, properties=cloud.properties - {"no_training"})
    strict_world = replace(
        world, network=replace(world.network, sites={**world.network.sites, cloud.id: cloud})
    )
    assert eligible(state, strict_world, {**demand, "class": "openbaar"}, cloud.id)
    assert not eligible(state, strict_world, {**demand, "class": "intern"}, cloud.id)


def test_quorum_restart_inclusion_and_replay(market, tmp_path):
    world, genesis, keys, validators = market
    with Network(tmp_path, world, genesis, validators) as net:
        op = Operator(net, keys)
        tx = op.sign("admin-ministerie", "issue_vote", {"proposal": "p1", "org": "ministerie", "amount": 100})
        net.stop("provincie", crash=True)
        record = net.finalize([tx])
        assert len(record["votes"]) == 3
        block = record["block"]
        inclusion = proof(block, 0)
        assert verify_proof(genesis, block["header"], record["votes"], inclusion)
        assert not verify_proof(
            genesis,
            block["header"],
            record["votes"],
            {
                **inclusion,
                "transaction": {**tx, "nonce": 2},
            },
        )
        voters = dict(list(record["votes"].items())[:2])
        with pytest.raises(MarketRejected, match="invalid_quorum"):
            verify_certificate(genesis, block, voters)
        outsider = {**voters, "outsider": next(iter(voters.values()))}
        with pytest.raises(MarketRejected, match="invalid_quorum"):
            verify_certificate(genesis, block, outsider)
        with pytest.raises(MarketRejected, match="invalid_nonce"):
            net.finalize([tx])
        net.stop("gemeenten", crash=True)
        with pytest.raises(MarketRejected, match="quorum_unavailable"):
            net.finalize([])
        net.start("provincie")
        net.start("gemeenten")
        net.synchronize()
        assert len({net.call(name, "head") for name in validators}) == 1
        assert net.call("provincie", "history", 0) == [record]
    with Network(tmp_path, world, genesis, validators) as net:
        assert net.state()["issued"] == 100_000
        assert net.call("provincie", "history", 0) == [record]


def test_durable_single_vote_under_concurrent_proposals(market, tmp_path):
    world, genesis, keys, validators = market
    path = tmp_path / "min.db"
    tx = transaction(
        keys["admin-ministerie"],
        genesis,
        "admin-ministerie",
        1,
        "issue_vote",
        {
            "proposal": "p1",
            "org": "ministerie",
            "amount": 100,
        },
    )
    node = Validator(path, world, genesis, "ministerie", validators["ministerie"])
    time = max(clock_ms(), genesis["time_ms"] + 1)
    drafts = [node.propose([], time), node.propose([tx], time)]
    node.close()

    def vote(block):
        validator = Validator(path, world, genesis, "ministerie", validators["ministerie"])
        try:
            return validator.prepare(block)
        except MarketRejected as error:
            return str(error)
        finally:
            validator.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(vote, drafts))
    assert results.count("already_voted_for_different_block") == 1
    assert list(map(vote, drafts)) == results


def test_state_economy_and_scoped_authority(market, tmp_path):
    world, *_ = market
    signer = HybridSigner.generate("ministerie")
    genesis, keys, validators = provision(world, receipt_keys={"ministerie": signer.public_key})
    with Network(tmp_path, world, genesis, validators) as net:
        op = Operator(net, keys)
        user = provision_employee(op, "ministerie", "test", ["interactief"])
        with pytest.raises(MarketRejected, match="tier_forbidden"):
            op.bid(user, "openbaar", tier="kritiek")
        with pytest.raises(MarketRejected, match="invalid_classification"):
            op.bid(user, "")
        with pytest.raises(MarketRejected, match="governance_vote_forbidden"):
            op.send(user, "issue_vote", {"proposal": "p1", "org": "ministerie", "amount": 100})
        with pytest.raises(MarketRejected, match="revocation_forbidden"):
            op.send("admin-provincie", "revoke", {"participant": user})

        for org in ("ministerie", "provincie", "gemeenten"):
            op.send(f"admin-{org}", "issue_vote", {"proposal": "p1", "org": "ministerie", "amount": 100})
        assert net.state()["issued"] == 100_100
        assert net.state()["balances"]["ministerie"] == 40_100
        with pytest.raises(MarketRejected, match="duplicate_approval"):
            op.send("admin-uitvoering", "issue_vote", {"proposal": "p1", "org": "ministerie", "amount": 100})

        offer = {
            "site": "min-rc1",
            "capacity": 10_000,
            "price": 25,
            "start": clock_ms() + 200,
            "expires": clock_ms() + 5000,
        }
        tx = op.sign("provider-min-rc1", "offer", offer)
        with pytest.raises(MarketRejected, match="invalid_signature"):
            net.finalize([{**tx, "signature": "0" * 128}])
        net.finalize([tx])
        time = offer["start"] + 1
        job = "one"
        bid = {
            "job": job,
            "class": "openbaar",
            "tier": "interactief",
            "task": "chat",
            "input": 20,
            "output": 256,
            "max_price": 25,
            "expires": time + 3000,
            "policy": genesis["policy"],
        }
        net.finalize([op.sign(user, "bid", bid)], now=time)
        amount = net.state()["jobs"][job]["escrow"]
        assert amount > 0
        assert net.state()["balances"]["ministerie"] == 40_100 - amount
        net.finalize([op.sign(user, "dispatch", {"job": job})], now=time + 1)
        with pytest.raises(MarketRejected, match="invalid_cancel_state"):
            op.send(user, "cancel", {"job": job})
        model = world.network.models["nl-middel-32b"]
        receipt = {
            "job": job,
            "attempt": job,
            "input_tokens": 20,
            "output_tokens": 20,
            "units": accounting_units(model, 20, 20),
            "source": "mock_token_estimate",
            "native_receipt": hashlib.sha256(b"synthetic test claim").hexdigest(),
        }
        receipt = seal_settlement(genesis, SimpleNamespace(signer=signer), net.state()["jobs"][job], receipt)
        with pytest.raises(MarketRejected, match="invalid_hybrid_receipt"):
            op.send("provider-min-rc1", "settle", {**receipt, "wire": "{}"})
        with pytest.raises(MarketRejected, match="invalid_receipt_binding"):
            op.send("provider-min-rc1", "settle", {**receipt, "native_receipt": "0" * 64})
        with pytest.raises(MarketRejected, match="settlement_forbidden"):
            op.send("provider-uvo-rc1", "settle", receipt)
        op.send("provider-min-rc1", "settle", receipt)
        with pytest.raises(MarketRejected, match="invalid_settlement_state"):
            op.send("provider-min-rc1", "settle", receipt)
        assert net.state()["jobs"][job]["cost"] < amount
        assert sum(net.state()["balances"].values()) == 100_100


def test_policy_change_cancels_hold_and_role_revocation_denies(market):
    world, genesis, keys, _ = market
    state = deepcopy(initial_state(genesis))
    chain_id = digest(genesis)
    now = genesis["time_ms"] + 10

    def send(actor, kind, payload):
        signed = transaction(keys[actor], genesis, actor, state["nonces"].get(actor, 0) + 1, kind, payload)
        apply(state, world, chain_id, signed, now)

    admin = "admin-gemeenten"
    for parent, child in ((admin, "dep"), ("dep", "team"), ("team", "emp")):
        keys[child] = Ed25519PrivateKey.generate()
        send(
            parent,
            "delegate",
            {
                "id": child,
                "key": keys[child].public_key().public_bytes_raw().hex(),
                "limit": 500,
                "daily": 500,
                "per_request": 500,
                "tiers": ["interactief"],
            },
        )
    send(
        "provider-uvo-rc1",
        "offer",
        {"site": "uvo-rc1", "capacity": 10_000, "price": 10, "start": now, "expires": now + 2000},
    )
    bid = {
        "job": "one",
        "class": "openbaar",
        "tier": "interactief",
        "task": "chat",
        "input": len(MESSAGE) // 4,
        "output": 256,
        "max_price": 30,
        "expires": now + 1000,
        "policy": state["policy"],
    }
    send("emp", "bid", bid)
    assert state["jobs"]["one"]["state"] == "RESERVED"
    send(admin, "restrict", {"class": "openbaar", "relation": "federatie"})
    assert state["jobs"]["one"]["state"] == "CANCELLED"
    assert state["balances"]["gemeenten"] == 15_000
    with pytest.raises(MarketRejected, match="invalid_dispatch_state"):
        send("emp", "dispatch", {"job": "one"})
    send(admin, "revoke", {"participant": "dep"})
    with pytest.raises(MarketRejected, match="actor_revoked"):
        send("emp", "bid", {**bid, "job": "two", "policy": state["policy"]})


def test_entire_demo(tmp_path):
    def observe(url, report):
        with ThreadingHTTPServer(("127.0.0.1", 0), portal_handler(url, report)) as view:
            base = f"http://127.0.0.1:{view.server_port}"
            thread = Thread(target=view.serve_forever)
            thread.start()
            try:
                status, summary, _ = request_json(base + "/api/market/v1")
                assert status == 200 and summary["issued"] == 100_000
                assert len(summary["validators"]) == 4 and len(summary["jobs"]) == 3
                assert "account" not in repr(summary) and MESSAGE not in repr(summary)
                config_status, config, _ = request_json(base + "/api/config")
                assert config_status == 200
                assert config["source"] == "runtime" and config["profile"] == "market"
                assert config["capabilities"]["market"] == {
                    "available": True, "status": "available", "page": "/markt", "endpoint": "/api/market/v1",
                    "data_mode": "recorded_demo", "as_of_ms": summary["as_of_ms"],
                    "execution": summary["execution"],
                }
                assert not config["capabilities"]["audit"]["available"]
                assert config["capabilities"]["audit"]["status"] == "not_configured"
                assert request_json(base + "/api/audit/v1")[0] == 404
                with urlopen(base + "/markt", timeout=5) as response:
                    html = response.read().decode()
                    assert response.status == 200 and "Computemarkt" in html and "100000" in html
                    assert html.count('tabindex="0"') == 3
                    assert "Vastgelegd demomoment" in html and 'href="/verrekening"' in html
                assert request_json(base + "/api/snapshot")[0] == 200
            finally:
                view.shutdown()
                thread.join()

    result = demonstrate(tmp_path, benchmark_count=3, interval_s=0.01, observe=observe)
    head, audited = audit_chain(load_world(), result["genesis"], result["chain"], result["genesis_hash"])
    assert head[0] == result["height"] and audited["balances"] == result["balances"]
    with pytest.raises(MarketRejected, match="untrusted_genesis"):
        audit_chain(load_world(), result["genesis"], result["chain"], "f" * 64)
    assert MESSAGE not in repr(result["chain"])
    assert result["issued"] == sum(result["balances"].values()) == 100_000
    assert {job["class"] for job in result["jobs"]} == {"openbaar", "vertrouwelijk", "bijzonder"}
    assert {job["state"] for job in result["jobs"]} == {"SETTLED"}
    assert result["pressure"]["borrowing_observed"]
    assert result["pressure"]["overloaded_local_job"] == "DEFERRED"
    assert result["pressure"]["critical_local_job"] == "RESERVED"
    assert result["validator_catch_up"]


def test_expiry_spending_caps_and_reconciliation(market, tmp_path):
    world, genesis, keys, validators = market
    with Network(tmp_path, world, genesis, validators) as net:
        op = Operator(net, keys)
        user = provision_employee(op, "ministerie", "refund", ["interactief"])
        op.offer("min-rc1", 10_000, 1000)
        with pytest.raises(MarketRejected, match="request_limit"):
            op.bid(user, "openbaar", max_price=1000)
        defer = op.bid(user, "openbaar", max_price=999)
        assert defer["state"] == "DEFERRED"
        assert net.state()["balances"]["ministerie"] == 40_000

        op.offer("min-rc1", 10_000, 30)
        now = clock_ms()
        reservation = {
            "job": "expiry",
            "class": "openbaar",
            "tier": "interactief",
            "task": "chat",
            "input": 20,
            "output": 256,
            "max_price": 30,
            "expires": now + 1000,
            "policy": genesis["policy"],
        }
        net.finalize([op.sign(user, "bid", reservation)])
        assert net.state()["jobs"]["expiry"]["state"] == "RESERVED"
        net.finalize([], now=reservation["expires"])
        assert net.state()["jobs"]["expiry"]["state"] == "EXPIRED"
        assert net.state()["balances"]["ministerie"] == 40_000

        job = op.bid(user, "openbaar")
        ref = job["job"]
        op.send(user, "dispatch", {"job": ref})
        op.send(user, "dispute", {"job": ref})
        with pytest.raises(MarketRejected, match="matching_provider_refund_confirmation_required"):
            op.send("admin-ministerie", "resolve", {"job": ref, "action": "refund", "reference": "audit-01"})
        op.send("provider-min-rc1", "confirm_refund", {"job": ref, "reference": "audit-01"})
        op.send("admin-ministerie", "resolve", {"job": ref, "action": "refund", "reference": "audit-01"})
        assert net.state()["jobs"][ref]["state"] == "REFUNDED"
        assert net.state()["balances"]["ministerie"] == 40_000
        with pytest.raises(MarketRejected, match="invalid_dispute_state"):
            op.send("admin-ministerie", "resolve", {"job": ref, "action": "refund", "reference": "audit-01"})


def test_combined_stress_places_critical_market_probes_within_objective():
    world = load_world()
    scenario = scenario_by_id("drukke-dag")
    rows, windows = apply_overlays(
        catalog.read_demand(catalog.DATA_DIR / scenario["demand"]), scenario["overlays"]
    )
    result = examine(world, "credit_market", rows, windows)
    counts = result["counts"]
    assert counts["critical_offered"] == counts["critical_assigned_within_objective"] == 3
    assert result["critical_max_estimated_delay_ms"] == 1788
    assert counts["policy_violations"] == 0


def test_timed_critical_offer_requires_headroom_and_time_to_finish(market):
    world, *_ = market
    now = 1000
    demand = {
        "org": "provincie",
        "tier": "kritiek",
        "class": "vertrouwelijk",
        "task": "analyse",
        "model": "groot",
        "input": 4000,
        "output": 256,
        "job": "enforcement",
        "max_price": 150,
        "expires": now + 5000,
    }
    book = new_book(world, {"uvo-rc1": 3750, "eu-cloud": 100_000}, now)
    # The original 937.5 milli-RWU external cap cannot take 984 milli-RWU.
    assert pick(book, world, demand, now)["state"] == "DEFERRED"
    offer = book["offers"]["uvo-rc1"]
    offer.update(capacity=75_000, regular_capacity=3750, service_rate=15_000)
    selected = pick(book, world, demand, now)
    assert selected["site"] == "uvo-rc1"
    assert selected["estimated_delay_ms"] == 1263
    assert pick(book, world, {**demand, "expires": now + 1262}, now)["state"] == "DEFERRED"
    offer["expires"] = now + 1262
    assert pick(book, world, demand, now)["state"] == "DEFERRED"
    offer["expires"] = now + 5000
    offer["capacity"] = 3750
    assert pick(book, world, demand, now)["state"] == "DEFERRED"


def test_signed_timed_offer_preserves_critical_hold_and_rechecks_at_dispatch(market, tmp_path):
    world, genesis, keys, validators = market
    with Network(tmp_path, world, genesis, validators) as net:
        op = Operator(net, keys)
        user = provision_employee(op, "provincie", "timed", ["kritiek"])
        now = clock_ms()
        offer = {
            "site": "uvo-rc1",
            "capacity": 75_000,
            "regular_capacity": 3750,
            "service_rate": 15_000,
            "start": now,
            "expires": now + 30_000,
            "price": 21,
        }
        with pytest.raises(MarketRejected, match="invalid_integer"):
            op.send("provider-uvo-rc1", "offer", {**offer, "regular_capacity": 75_001})
        op.send("provider-uvo-rc1", "offer", offer)

        now = clock_ms() + 10
        bid = {
            "job": "critical-first",
            "class": "vertrouwelijk",
            "tier": "kritiek",
            "task": "analyse",
            "input": 4000,
            "output": 256,
            "max_price": 150,
            "expires": now + 1400,
            "policy": genesis["policy"],
        }
        net.finalize([op.sign(user, "bid", bid)], now=now)
        first = net.state()["jobs"][bid["job"]]
        assert first["state"] == "RESERVED" and first["estimated_delay_ms"] == 1263
        net.finalize(
            [op.sign(user, "bid", {**bid, "job": "critical-second", "expires": now + 5000})], now=now + 1
        )
        second = net.state()["jobs"]["critical-second"]
        assert second["state"] == "DEFERRED" and second["reason"] == "no_timely_critical_offer"

        with pytest.raises(MarketRejected, match="reservation_invalidated"):
            net.finalize([op.sign(user, "dispatch", {"job": first["job"]})], now=now + 138)
        assert net.state()["jobs"][first["job"]]["state"] == "RESERVED"
        net.finalize([op.sign(user, "dispatch", {"job": first["job"]})], now=now + 137)
        assert net.state()["jobs"][first["job"]]["state"] == "DISPATCHED"
