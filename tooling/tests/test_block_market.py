"""Regression cases for the block-driven profile and its normal entry points."""

import json
import time
from copy import deepcopy

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from inferentienet.block_market.__main__ import demo, offer_payload
from inferentienet.block_market.policy import MAX_BID, POLICY, SERVICES, VERSION, charge, unit_price
from inferentienet.block_market.sequencer import worker_availability
from inferentienet.block_market.state import budget, job_identity
from inferentienet.httpjson import request_json
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import audit_chain, clock_ms, make_block, rules
from inferentienet.onchain_market.demo import SYNTHETIC_MESSAGES, provision
from inferentienet.onchain_market.protocol import MarketRejected, digest, transaction

BODY = {"model": "auto", "messages": SYNTHETIC_MESSAGES, "max_tokens": 80}


class Market:
    def __init__(self):
        self.world = load_world()
        self.genesis, self.keys, _ = provision(self.world)
        self.genesis.update(version=VERSION, policy=POLICY)
        for name, row in self.genesis["actors"].items():
            if row["role"] == "org_admin":
                row["tiers"] = sorted(SERVICES)
            elif name.startswith("provider-") and row["org"] in self.genesis["allocations"]:
                row["receipt_key"] = {"configured": True}
        self.rules = rules(self.genesis)
        self.chain = digest(self.genesis)
        self.head = (0, self.chain, self.genesis["time_ms"])
        self.state = self.rules.initial_state(self.genesis)

    @property
    def now(self):
        return self.head[2] + 500

    def sign(self, name, kind, payload):
        return transaction(
            self.keys[name], self.genesis, name, self.state["nonces"].get(name, 0) + 1, kind, payload
        )

    def advance(self, *txs, time_ms=None):
        state = deepcopy(self.state)
        block = make_block(
            self.world,
            self.chain,
            state,
            sorted(txs, key=lambda row: (row["actor"], row["nonce"])),
            self.head,
            time_ms or self.now,
            self.rules,
        )
        header = block["header"]
        self.head = header["height"], digest(header), header["time_ms"]
        self.state = state
        return block

    def employee(self, org, tag, *, cap=1000, tiers=None):
        parent = "admin-" + org
        for role in ("dept", "team", "worker"):
            child = role + "-" + tag
            key = self.keys[child] = Ed25519PrivateKey.generate()
            self.advance(
                self.sign(
                    parent,
                    "delegate",
                    {
                        "id": child,
                        "key": key.public_key().public_bytes_raw().hex(),
                        "limit": cap,
                        "daily": cap,
                        "per_request": cap,
                        "tiers": tiers or sorted(SERVICES),
                    },
                )
            )
            parent = child
        return child

    def offer(self, site="min-rc1", *, capacity=200, concurrency=1, **overrides):
        version = self.state["offers"].get(site, {}).get("version", 0) + 1
        args = offer_payload(self.world, site, self.now, version, capacity=capacity, concurrency=concurrency)
        args.update(overrides)
        return self.sign("provider-" + site, "offer", args)

    def bid(self, actor, **overrides):
        num = self.state["logical_seq"].get(actor, 0) + 1
        name = job_identity(actor, num)
        payload = {
            "job": name,
            "sequence": num,
            "submission": digest([actor, num]),
            "class": "openbaar",
            "priority": "interactief",
            "allowed_tiers": self.state["actors"][actor]["tiers"],
            "task": "chat",
            "model": "auto",
            "input": 50,
            "output": 80,
            "max_bid": 5000,
            "max_spend": 100,
            "expires": self.now + 50_000,
            "policy": self.state["policy"],
        }
        payload.update(overrides)
        return name, self.sign(actor, "bid", payload)


def test_exact_tariffs_and_rounding():
    assert {tier: unit_price(tier, 1) for tier in SERVICES} == {
        "batch": 25,
        "laag": 60,
        "interactief": 100,
        "kritiek": 150,
    }
    assert charge(400, 25) == 1
    assert charge(401, 25) == 2
    assert charge(1, 25) == 1
    assert charge(100_000, MAX_BID) == 150_000_000


@pytest.mark.parametrize("tie", [True, False])
def test_bid_ranking_same_block_retry_and_cancel(tie):
    market = Market()
    first = market.employee("gemeenten", "a")
    second = market.employee("uitvoering", "b")
    market.advance(market.offer())
    a, left = market.bid(first, max_bid=5000)
    b, right = market.bid(second, max_bid=5000 if tie else 7000)
    prior = deepcopy(market.state)
    head = market.head
    block = market.advance(right, left)
    assert (
        make_block(
            market.world,
            market.chain,
            prior,
            sorted([left, right], key=lambda tx: tx["actor"]),
            head,
            block["header"]["time_ms"],
            market.rules,
        )
        == block
    )
    winner = min(a, b) if tie else b
    loser = b if winner == a else a
    assert market.state["jobs"][winner]["state"] == "RESERVED"
    assert market.state["jobs"][loser]["state"] == "PENDING"
    owner = market.state["jobs"][winner]["account"]
    market.advance(market.sign(owner, "cancel", {"job": winner}))
    assert market.state["jobs"][loser]["state"] == "RESERVED"
    assert market.state["jobs"][loser]["unit_price"] == 4000


def test_multiple_allocations_and_hierarchical_holds():
    market = Market()
    first = market.employee("ministerie", "a", cap=150)
    team = "team-a"
    key = market.keys["worker-b"] = Ed25519PrivateKey.generate()
    market.advance(
        market.sign(
            team,
            "delegate",
            {
                "id": "worker-b",
                "key": key.public_key().public_bytes_raw().hex(),
                "limit": 150,
                "daily": 150,
                "per_request": 150,
                "tiers": sorted(SERVICES),
            },
        )
    )
    a, first_bid = market.bid(first)
    _, second_bid = market.bid("worker-b")
    with pytest.raises(MarketRejected, match="budget_limit"):
        market.advance(first_bid, second_bid)
    assert market.state["jobs"] == {}
    market.advance(first_bid)
    assert budget(market.state, team, market.head[2])["pending"] == 100
    c, second_bid = market.bid("worker-b", max_spend=50)
    market.advance(second_bid, market.offer(concurrency=2, capacity=1000))
    assert {market.state["jobs"][tag]["state"] for tag in (a, c)} == {"RESERVED"}
    assert market.state["last_clearing"]["allocated"] == 2
    used = sum(job["escrow"] for job in market.state["jobs"].values())
    assert budget(market.state, team, market.head[2])["reserved"] == used
    assert sum(market.state["balances"].values()) + used == market.state["issued"]


def test_authorisation_revocation_and_archival_replay_fence():
    market = Market()
    worker = market.employee("gemeenten", "a", tiers=["batch"])
    name, elevated = market.bid(worker, priority="kritiek")
    with pytest.raises(MarketRejected, match="tier_forbidden"):
        market.advance(elevated)
    name, allowed = market.bid(worker, priority="automatic", expires=market.now + 2_000)
    market.advance(market.offer(), allowed)
    assert market.state["jobs"][name]["state"] == "PENDING"
    market.advance(time_ms=market.now + 3_000)
    assert market.state["jobs"][name]["state"] == "EXPIRED"
    for _ in range(65):
        market.advance()
    assert name not in market.state["jobs"] and market.state["archive"]["count"] == 1
    resent = market.sign(worker, "bid", allowed["payload"])
    with pytest.raises(MarketRejected, match="invalid_logical_sequence"):
        market.advance(resent)
    name, new_job = market.bid(worker, priority="batch", **{"class": "bijzonder"})
    market.advance(new_job)
    assert budget(market.state, worker, market.head[2])["pending"] == 100
    market.advance(market.sign("admin-gemeenten", "revoke", {"participant": "team-a"}))
    assert market.state["jobs"][name]["state"] == "CANCELLED"
    _, denied = market.bid(worker, priority="batch", **{"class": "bijzonder"})
    with pytest.raises(MarketRejected, match="actor_revoked"):
        market.advance(denied)


def test_special_category_model_compatibility_and_stale_offer():
    market = Market()
    worker = market.employee("gemeenten", "a")
    market.advance(market.offer(capacity=1000))
    name, bid = market.bid(worker, **{"class": "bijzonder", "task": "classificeren", "max_bid": MAX_BID})
    market.advance(bid)
    assert market.state["jobs"][name]["state"] == "PENDING"
    market.advance(market.offer("gem-shared", models=["embed-nl"], expires=market.now + 1))
    market.advance()
    assert market.state["jobs"][name]["state"] == "PENDING"
    market.advance(market.offer("gem-shared", models=["nl-klein-8b"]))
    assert market.state["jobs"][name]["site"] == "gem-shared"


def test_reclaiming_idle_share_and_protected_capacity():
    market = Market()
    city = market.employee("gemeenten", "a")
    agency = market.employee("uitvoering", "b")
    home = market.employee("ministerie", "c")
    market.advance(market.offer(capacity=220, concurrency=2, external=55))
    borrowed, initial = market.bid(city, output=83, max_bid=9000)
    market.advance(initial)
    assert market.state["jobs"][borrowed]["borrowed"]
    low, returning = market.bid(agency, output=68, max_bid=4500)
    high, repeat = market.bid(city, output=83, max_bid=9000)
    local, protected = market.bid(home, output=30, max_bid=4500)
    market.advance(returning, repeat, protected)
    assert market.state["jobs"][local]["state"] == "RESERVED"
    assert market.state["jobs"][low]["state"] == "PENDING"
    # The already-running borrower is never preempted; when its reservation
    # releases, an under-entitlement return competes before its next bid.
    market.advance(market.sign(city, "cancel", {"job": borrowed}))
    assert market.state["jobs"][low]["state"] == "RESERVED"
    assert market.state["jobs"][high]["state"] == "PENDING"


def test_ambiguous_dispatch_remains_financially_and_physically_reserved():
    market = Market()
    employee = market.employee("ministerie", "a")
    market.advance(market.offer())
    name, tx = market.bid(employee)
    market.advance(tx)
    market.advance(market.sign(employee, "dispatch", {"job": name}))
    job = market.state["jobs"][name]
    escrow = job["escrow"]
    market.advance(time_ms=job["expires"] + 1)
    assert market.state["jobs"][name]["state"] == "UNKNOWN"
    for _ in range(70):
        market.advance()
    assert budget(market.state, employee, market.head[2])["reserved"] == escrow
    with pytest.raises(MarketRejected, match="invalid_dispatch_state"):
        market.advance(market.sign(employee, "dispatch", {"job": name}))
    reference = "review-1"
    market.advance(market.sign("provider-min-rc1", "confirm_refund", {"job": name, "reference": reference}))
    market.advance(
        market.sign("admin-ministerie", "resolve", {"job": name, "reference": reference, "action": "refund"})
    )
    assert market.state["jobs"][name]["state"] == "REFUNDED"
    assert sum(market.state["balances"].values()) == market.state["issued"]


def profile(service, actor):
    return next(token for token, config in service.profiles.items() if config.actor == actor)


def wait_for(predicate, seconds=8):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = predicate()
        if result:
            return result
        time.sleep(0.06)
    raise AssertionError("condition not reached")


def test_http_runtime_receipt_quorum_and_restart(tmp_path):
    root = tmp_path / "market"
    with demo(root, interval_ms=100) as (origin, service):
        auth = {"Authorization": "Bearer " + profile(service, "worker-gemeenten-public")}
        other = {"Authorization": "Bearer " + profile(service, "worker-ministerie-public")}
        headers = {**auth, "X-Priority": "laag", "Idempotency-Key": "low-demo"}
        assert request_json(origin + "/v1/market/jobs", BODY, {**auth, "X-Priority": "spoed"})[0] == 403
        assert request_json(origin + "/v1/market/jobs", BODY, {**auth, "X-Data-Class": "bijzonder"})[0] == 403
        status, response, _ = request_json(origin + "/v1/chat/completions", BODY, headers)
        assert status == 200 and response["object"] == "chat.completion" and response["simulated"]
        suffix = origin + "/v1/market/jobs"
        status, request, _ = request_json(suffix, BODY, headers)
        assert status == 202 and request["state"] == "SETTLED"
        assert request["cost"] > 0 and request["refund"] > 0
        assert request["admitted_ms"] <= request["started_ms"] <= request["completed_ms"]
        handle = request["id"]
        assert request_json(suffix, {**BODY, "max_tokens": 90}, headers)[0] == 409
        assert request_json(suffix + "/" + handle, headers=other)[0] == 404
        assert service.audit.proof(0, service.audit.checkpoint())
        seq = service.seq
        with seq.lock:
            (raw,) = seq.db.execute(
                "SELECT tx FROM outbox WHERE id=(SELECT settlement FROM requests WHERE id=?)",
                (handle,),
            ).fetchone()
            original = json.loads(raw)
            assert "mldsa65" in original["signature"]
            assert "validators_pq" in seq.network.genesis
            before = dict(seq.state["totals"])
            duplicate = seq.submit(original["actor"], "settle", original["payload"])
        assert seq.wait(duplicate)[0] == "invalid_settlement_state"
        assert seq.state["totals"] == before
        name = sorted(seq.network.nodes)[0]
        with worker_availability(seq, name):
            wait_for(lambda: seq.view.get("votes") == 3)
            second = sorted(seq.network.nodes)[0]
            with worker_availability(seq, second):
                wait_for(lambda: seq.view["status"] == "quorum_unavailable")
                height = seq.view["height"]
                time.sleep(0.3)
                assert seq.view["height"] == height
            wait_for(lambda: seq.view["height"] > height)
        with seq.lock:
            node = seq.network.synchronize()
            records = seq.network.call(node, "history", 0)
            genesis = seq.network.genesis
            assert all("mldsa65" in vote for vote in records[-1]["votes"].values())
            _, replay = audit_chain(seq.network.world, genesis, records, digest(genesis))
            assert replay == seq.state
            assert all(seq.network.call(node, "state") == replay for node in seq.network.nodes)
            certified = seq.view["height"]
    with demo(root, interval_ms=100) as (origin, service):
        url = origin + "/v1/market/jobs/" + handle
        assert request_json(url, headers=auth)[1]["state"] == "SETTLED"
        assert service.seq.view["height"] >= certified
        assert service.seq.state["totals"]["settled"] == 1


def test_real_portal_shows_settled_receipt_and_private_account(tmp_path):
    from playwright.sync_api import expect, sync_playwright

    with demo(tmp_path / "market", interval_ms=100) as (origin, service), sync_playwright() as browser:
        chromium = browser.chromium.launch()
        page = chromium.new_page(viewport={"width": 390, "height": 844})
        page.goto(origin + "/markt")
        page.get_by_label("Toegangssleutel").fill(profile(service, "worker-gemeenten-local"))
        page.get_by_role("button", name="Verbind account").click()
        expect(page.get_by_text("Verbonden · bijzonder")).to_be_visible(timeout=5000)
        expect(page.locator("select option[value=kritiek]")).to_be_disabled()
        page.get_by_label("Prioriteit", exact=True).select_option("automatic")
        page.get_by_role("button", name="Bereken schatting").click()
        expect(page.get_by_text("Geschat", exact=False)).to_be_visible()
        page.get_by_role("button", name="Dien aanvraag in").click()
        expect(page.locator("#job-note")).to_have_text("Verrekend", timeout=10_000)
        expect(page.locator("#job")).to_contain_text("gem-shared")
        expect(page.locator("#job")).to_contain_text("Hybride ontvangstbewijs geregistreerd")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        chromium.close()


def test_validator_prepared_lock_survives_restart(tmp_path):
    from inferentienet.onchain_market.chain import Validator

    market = Market()
    keys = {org: Ed25519PrivateKey.generate() for org in market.genesis["allocations"]}
    market.genesis["validators"] = {
        name: key.public_key().public_bytes_raw().hex() for name, key in keys.items()
    }
    node = next(iter(keys))
    path = tmp_path / "validator.db"
    replica = Validator(path, market.world, market.genesis, node, keys[node])
    stamp = max(clock_ms(), replica.head()[2] + 1)
    first = replica.propose([], stamp)
    alternative = replica.propose([], stamp + 1)
    vote = replica.prepare(first)
    replica.close()
    replica = Validator(path, market.world, market.genesis, node, keys[node])
    try:
        assert replica.prepare(first) == vote
        with pytest.raises(MarketRejected, match="already_voted_for_different_block"):
            replica.prepare(alternative)
        with pytest.raises(MarketRejected, match="invalid_quorum"):
            replica.commit(first, {node: vote})
        assert replica.head()[0] == 0
    finally:
        replica.close()


def test_automatic_waits_for_a_cheaper_signed_offer():
    market = Market()
    worker = market.employee("gemeenten", "a")
    soon = market.now + 3_000
    market.advance(market.offer(capacity=1000), market.offer("uvo-rc1", start=soon, capacity=1000))
    name, intent = market.bid(worker, priority="automatic", expires=market.now + 600_000)
    market.advance(intent)
    assert market.state["jobs"][name]["reason"] == "waiting_for_lower_cost_signed_offer"
    market.advance(time_ms=soon)
    job = market.state["jobs"][name]
    assert job["tier"] == "laag" and job["site"] == "uvo-rc1"
    assert job["max_spend"] == 100


def test_v2_state_outgrows_the_signature_envelope_without_stalling():
    from inferentienet.post_quantum.signing import MAX_WIRE, Rejected, canonical

    market = Market()
    worker = market.employee("ministerie", "large", cap=2000)
    # No provider is needed to exercise state growth: every bid remains pending.
    for _ in range(110):
        _, bid = market.bid(worker, max_spend=1)
        market.advance(bid)
    assert len(market.state["jobs"]) == 110
    with pytest.raises(Rejected, match="wire_too_large"):
        canonical(market.state)
    encoded = market.rules.encode_storage(market.state)
    assert len(encoded) > MAX_WIRE
    block = market.advance()
    assert block["header"]["height"] == 114
