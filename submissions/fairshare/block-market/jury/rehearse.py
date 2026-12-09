"""Produce a jury receipt from actual loopback mock execution and certified blocks."""

import argparse
import json
import subprocess
import tempfile
import time
from pathlib import Path

from inferentienet.block_market.__main__ import SITES, demo, offer_payload
from inferentienet.block_market.policy import TARIFF
from inferentienet.httpjson import request_json
from inferentienet.onchain_market.chain import audit_chain, clock_ms, proof, verify_proof
from inferentienet.onchain_market.demo import SYNTHETIC_MESSAGES
from inferentienet.onchain_market.protocol import digest

BODY = {"model": "auto", "messages": SYNTHETIC_MESSAGES, "max_tokens": 80}
PORTAL = "/v1/market/jobs"


def wait_for(read, accept):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        observation = read()
        if accept(observation):
            return observation
        time.sleep(0.06)
    raise RuntimeError("expected certified jury observation not reached")


def account(service, actor):
    token, profile = next((token, p) for token, p in service.profiles.items() if p.actor == "worker-" + actor)
    return {"Authorization": "Bearer " + token}, profile


def submit(origin, auth, key, **extra):
    status, job, _ = request_json(
        origin + PORTAL, BODY, {**auth, "Idempotency-Key": key, **extra}
    )
    if status != 202:
        raise RuntimeError("synthetic submission was refused")
    return job["id"]


def observe(origin, auth, job, *states):
    def read():
        status, view, _ = request_json(origin + PORTAL + "/" + job, headers=auth)
        if status != 200:
            raise RuntimeError("authenticated jury observation failed")
        return view

    return wait_for(read, lambda row: row["state"] in states)


def offer(service, site, enabled, concurrency=4):
    seq = service.seq
    with seq.lock:
        current = seq.state["offers"][site]
        data = offer_payload(
            service.world, site, clock_ms(), current["version"] + 1,
            status="available" if enabled else "unavailable", concurrency=concurrency,
        )
        tag = seq.submit("provider-" + site, "offer", data)
    if seq.wait(tag)[0] != "certified":
        raise RuntimeError("jury capacity scenario could not be certified")


def settlement(service, view):
    seq = service.seq
    with seq.lock:
        node = seq.network.synchronize()
        (record,) = seq.network.call(node, "history", view["receipt_height"] - 1, 1)
        block = record["block"]
        index = next(
            i for i, tx in enumerate(block["transactions"])
            if tx["kind"] == "settle" and tx["payload"]["job"] == view["job_id"]
        )
        if not verify_proof(seq.network.genesis, block["header"], record["votes"], proof(block, index)):
            raise RuntimeError("settlement has no valid inclusion proof")
        receipt = block["transactions"][index]["payload"]
        unit_price = json.loads(receipt["wire"])["payload"]["unit_price"]
    assert (receipt["units"] * unit_price + 9_999) // 10_000 == view["cost"]
    return {
        "classification": view["classification"], "tier": view["tier"], "provider_site": view["site"],
        "allocation_height": view["allocation_height"], "settlement_height": view["receipt_height"],
        "native_receipt_commitment": view["receipt"], "receipt_inclusion_verified": True,
        "input_tokens": receipt["input_tokens"], "output_tokens": receipt["output_tokens"],
        "usage_source": receipt["source"], "work_milli_rwu": receipt["units"], "tariff": TARIFF,
        "price_credit_hundredths_per_100_milli_rwu": unit_price,
        "reserved": view["escrow"], "settled": view["cost"], "refunded": view["refund"],
    }


def exercise(directory):
    with demo(directory) as (origin, service):
        seq = service.seq
        wait_for(lambda: seq.state, lambda state: state["offers"].keys() == SITES.keys())
        public, _ = account(service, "gemeenten-public")
        local, _ = account(service, "gemeenten-local")

        before = dict(seq.state["balances"])
        public_job = submit(origin, public, "jury-public", **{"X-Priority": "laag"})
        cross = settlement(service, observe(origin, public, public_job, "SETTLED"))
        provider = service.world.network.sites[cross["provider_site"]].owner
        cost = cross["settled"]
        after = dict(seq.state["balances"])
        assert provider not in (None, "gemeenten")
        assert after["gemeenten"] - before["gemeenten"] == -cost
        assert after[provider] - before[provider] == cost
        assert cross["reserved"] == cost + cross["refunded"]
        cross.update(origin="gemeenten", provider_org=provider, consumer_delta=-cost, supplier_delta=cost)

        local_job = submit(origin, local, "jury-owner-only", **{"X-Priority": "automatic"})
        special = settlement(service, observe(origin, local, local_job, "SETTLED"))
        assert service.world.network.sites[special["provider_site"]].owner == "gemeenten"
        special.update(origin="gemeenten", provider_org="gemeenten")

        refused = {}
        for label, headers in (
            ("lower_classification", {**local, "X-Data-Class": "openbaar"}),
            ("unauthorised_urgent", {**public, "X-Priority": "spoed"}),
        ):
            status, _, _ = request_json(origin + PORTAL, BODY, headers)
            assert status == 403
            refused[label] = status

        offer(service, "gem-shared", False)
        expiry = str(clock_ms() + 2_500)
        pending = submit(origin, local, "jury-no-own-capacity", **{"X-Deadline-Ms": expiry})
        wait = observe(origin, local, pending, "PENDING")
        assert wait.get("site") is None
        expired = observe(origin, local, pending, "EXPIRED")
        assert expired.get("site") is None and not expired.get("dispatched_ms")

        for site in ("min-rc1", "prov-dc1"):
            offer(service, site, False)
        offer(service, "uvo-rc1", True, concurrency=1)
        _, low = account(service, "provincie-public")
        _, high = account(service, "ministerie-public")
        with seq.lock:
            low_id = service.submit(low, BODY, {"X-Max-Unit-Bid": "3000"})
            high_id = service.submit(high, BODY, {"X-Max-Unit-Bid": "8500"})
        low_wait = wait_for(lambda: service.status(low, low_id), lambda row: row["state"] == "PENDING")
        assert low_wait.get("pending_hold", 0) > 0 and low_wait.get("site") is None
        first = wait_for(lambda: service.status(high, high_id), lambda row: row["state"] == "SETTLED")
        second = wait_for(lambda: service.status(low, low_id), lambda row: row["state"] == "SETTLED")
        assert first["submitted_ms"] == second["submitted_ms"]
        assert first["allocation_height"] < second["allocation_height"]

        checkpoint = service.audit.checkpoint()
        for index in range(checkpoint["checkpoint"]["size"]):
            assert service.audit.proof(index, checkpoint)
        with seq.lock:
            node = seq.network.synchronize()
            records = seq.network.call(node, "history", 0)
            genesis = seq.network.genesis
            head, replay = audit_chain(seq.network.world, genesis, records, digest(genesis))
            assert replay == seq.state
            assert all(seq.network.call(node, "state") == replay for node in seq.network.nodes)
        return {
            "profile": "block-market-v2-single-host-secure-mock",
            "source": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            "public_federated": cross, "special_at_origin": special,
            "refused": refused,
            "special_without_local_capacity": {"observed_states": ["PENDING", "EXPIRED"], "dispatched": False},
            "competing_bids": {
                "provider_site": first["site"], "same_submission_block": True,
                "higher_bid_first_allocation": first["allocation_height"],
                "lower_bid_later_allocation": second["allocation_height"],
                "lower_bid_retained_pending": True, "tier": first["tier"],
            },
            "audit": {
                "native_checkpoint": "verified_hybrid_signatures",
                "verified_inclusions": checkpoint["checkpoint"]["size"],
                "independently_replayed_certified_height": head[0], "matching_validators": 4,
            },
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="onegov-jury-market-") as directory:
        evidence = exercise(Path(directory))
    args.out.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
