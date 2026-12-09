"""Run four validators and four secure gateways on a single machine."""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import statistics
import sys
import tempfile
import time
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from ..catalog import DATA_DIR
from ..httpjson import request_json
from ..model import load_world
from ..secure_runtime.cluster import ClusterState, cluster
from .api import gateway_endpoint
from .chain import Network, audit_chain, clock_ms, proof, verify_proof
from .protocol import VERSION, digest, pq_fingerprint, require, transaction, world_commitment
from .runtime import execute, seal_settlement
from .state import DAY, DEFAULT_PERIOD

DEFAULT_ALLOCATIONS = {"ministerie": 40_000, "uitvoering": 25_000, "provincie": 20_000, "gemeenten": 15_000}
MESSAGE = "OneGov openbare oefenvraag over openbare dienstverlening."
OUTPUT = 256
SYNTHETIC_MESSAGES = [{"role": "user", "content": MESSAGE}]


def provision(
    world,
    allocations=None,
    receipt_keys=None,
    period_ms=DEFAULT_PERIOD,
    sealed_classes=None,
    *,
    workers=None,
    validator_roster=None,
):
    if allocations is None:
        allocations = DEFAULT_ALLOCATIONS
    require(
        allocations.keys() == world.network.organisations.keys()
        and all(type(value) is int and 0 < value <= 1_000_000 for value in allocations.values()),
        "invalid_initial_allocations",
    )
    if validator_roster is not None:
        require(
            validator_roster.keys() == allocations.keys() and len(set(validator_roster.values())) == 4,
            "invalid_validator_roster",
        )
    validators = (
        {org: Ed25519PrivateKey.generate() for org in allocations} if validator_roster is None else {}
    )
    keys = {}
    actors = {}
    tiers = sorted(world.policy.tiers)
    for org in allocations:
        name = f"admin-{org}"
        keys[name] = Ed25519PrivateKey.generate()
        actors[name] = {
            "role": "org_admin",
            "org": org,
            "account": org,
            "tiers": tiers,
            "key": keys[name].public_key().public_bytes_raw().hex(),
        }
    for site_id, site in world.network.sites.items():
        name = f"provider-{site_id}"
        if workers is not None:
            if site_id in workers:
                actors[name] = {**workers[site_id], "role": "provider", "org": site.owner}
            continue
        keys[name] = Ed25519PrivateKey.generate()
        actors[name] = {
            "role": "provider",
            "org": site.owner or site.id,
            "site": site_id,
            "key": keys[name].public_key().public_bytes_raw().hex(),
        }
        public = (receipt_keys or {}).get(site.owner)
        if public:
            actors[name]["receipt_key"] = {"ed25519": public.ed25519.hex(), "mldsa65": public.mldsa65.hex()}
    genesis = {
        "version": VERSION,
        "time_ms": clock_ms(),
        "policy": hashlib.sha256((DATA_DIR / "policy.yaml").read_bytes()).hexdigest(),
        "world": world_commitment(world),
        "allocations": allocations,
        "period_ms": period_ms,
        "validators": validator_roster
        or {name: key.public_key().public_bytes_raw().hex() for name, key in validators.items()},
        "actors": actors,
    }
    if sealed_classes is not None:
        genesis["sealed_classes"] = sorted(sealed_classes)
    return genesis, keys, validators


class Operator:
    def __init__(self, network, keys):
        self.network, self.keys = network, keys

    def sign(self, actor, kind, payload):
        nonce = self.network.state()["nonces"].get(actor, 0) + 1
        return transaction(self.keys[actor], self.network.genesis, actor, nonce, kind, payload)

    def send(self, actor, kind, payload):
        return self.network.finalize([self.sign(actor, kind, payload)])

    def enroll(self, admin, name, cap, tiers, *, key=None):
        key = self.keys[name] = key or Ed25519PrivateKey.generate()
        extra = {}
        if type(self.keys[admin]) is tuple:
            # An actor that signs with both keys enrols actors that do so too.
            pq_key = MLDSA65PrivateKey.generate()
            self.keys[name], extra = (key, pq_key), {"pq": pq_fingerprint(pq_key)}
        return self.send(
            admin,
            "delegate",
            {
                **extra,
                "id": name,
                "key": key.public_key().public_bytes_raw().hex(),
                "limit": cap,
                "daily": cap,
                "per_request": cap,
                "tiers": tiers,
            },
        )

    def offer(self, site, capacity, price):
        start = clock_ms()
        return self.send(
            f"provider-{site}",
            "offer",
            {
                "site": site,
                "capacity": capacity,
                "price": price,
                "start": start,
                "expires": start + 300_000,
            },
        )

    def bid(
        self,
        actor,
        classification,
        task="chat",
        tier="interactief",
        max_price=100,
        output=OUTPUT,
        *,
        reference=None,
    ):
        reference = reference or str(uuid.uuid4())
        self.send(
            actor,
            "bid",
            {
                "job": reference,
                "class": classification,
                "tier": tier,
                "task": task,
                "input": len(MESSAGE.encode()) // 4,
                "output": output,
                "max_price": max_price,
                "policy": self.network.state()["policy"],
                "expires": clock_ms() + (4_800 if tier == "kritiek" else 45_000),
            },
        )
        return self.network.state()["jobs"][reference]


def provision_employee(operator, org, tag, tiers):
    operator.enroll(f"admin-{org}", f"dept-{tag}", 2000, tiers)
    operator.enroll(f"dept-{tag}", f"team-{tag}", 1000, tiers)
    operator.enroll(f"team-{tag}", f"worker-{tag}", 500, tiers)
    return f"worker-{tag}"


def settle(operator, runtime, audit, state, actor, job, body=None):
    require(job["state"] == "RESERVED", "demo_reservation_failed")
    operator.send(actor, "dispatch", {"job": job["job"]})
    token = state.workload_token(job["org"], job["class"], critical=job["tier"] == "kritiek")
    receipt, response = execute(
        operator.network,
        runtime[job["org"]],
        audit,
        token,
        job["job"],
        body or {"model": "auto", "messages": SYNTHETIC_MESSAGES, "max_tokens": job["output"]},
    )
    site = runtime[job["org"]].gw.world.network.sites[job["site"]]
    settlement = seal_settlement(operator.network.genesis, runtime[site.owner], job, receipt)
    final = operator.send(f"provider-{site.id}", "settle", settlement)
    item = proof(final["block"], 0)
    require(
        verify_proof(operator.network.genesis, final["block"]["header"], final["votes"], item),
        "demo_inclusion_failed",
    )
    return operator.network.state()["jobs"][job["job"]], response


def exercise_ingress(operator, runtime, audit, runtime_state, actor):
    """Submit a synthetic OpenAI-compatible request through authenticated HTTP."""
    ref = str(uuid.uuid4())
    token = secrets.token_urlsafe(32)
    body = {"model": "auto", "messages": SYNTHETIC_MESSAGES, "max_tokens": OUTPUT}

    def submit(request, headers):
        classification = headers.get("X-Data-Class")
        tier = headers.get("X-Tier", "interactief")
        task = headers.get("X-Task", "chat")
        request_id = str(uuid.UUID(headers.get("X-Request-Id", "")))
        require(request == body, "only_approved_synthetic_body")
        job = operator.bid(actor, classification, task, tier, reference=request_id)
        if job["state"] != "RESERVED":
            return 429, {"error": {"code": job["reason"]}, "request_id": request_id}
        _, response = settle(operator, runtime, audit, runtime_state, actor, job, request)
        return 200, response

    with gateway_endpoint(submit, token) as endpoint:
        headers = {
            "Authorization": "Bearer " + token,
            "X-Tier": "interactief",
            "X-Task": "chat",
            "X-Request-Id": ref,
        }
        require(request_json(endpoint, body, headers)[0] == 403, "missing_classification_accepted")
        headers["X-Data-Class"] = "openbaar"
        require(
            request_json(endpoint, body, {**headers, "Authorization": "Bearer invalid"})[0] == 403,
            "invalid_client_accepted",
        )
        status, response, _ = request_json(endpoint, body, headers, timeout=20)
        require(
            status == 200 and response["object"] == "chat.completion" and response["simulated"],
            "market_http_inference_failed",
        )
        require(request_json(endpoint, body, headers)[0] == 409, "market_http_replay_accepted")
    return operator.network.state()["jobs"][ref]


def demonstrate(
    directory, allocations=None, *, benchmark_count=10, interval_s=0.5, observe=None, period_ms=DEFAULT_PERIOD
):
    world = load_world()
    runtime_state = ClusterState.provision(directory / "runtime")
    receipt_keys = {org: runtime_state.identity(org)[0].public_key for org in world.network.organisations}
    genesis, keys, validators = provision(world, allocations, receipt_keys, period_ms)
    with (
        Network(directory, world, genesis, validators) as chain,
        cluster(world, runtime_state) as (urls, runtime),
    ):
        operator = Operator(chain, keys)
        municipal = provision_employee(operator, "gemeenten", "gemeenten", ["interactief", "kritiek"])
        ministry = provision_employee(operator, "ministerie", "ministerie", ["interactief", "kritiek"])
        audit = runtime_state.audit()
        operator.offer("min-rc1", 10_000, 30)
        operator.offer("uvo-rc1", 12_000, 15)
        operator.offer("prov-dc1", 8_000, 50)
        operator.offer("gem-shared", 4_000, 15)
        operator.offer("eu-cloud", 15_000, 48)
        public = exercise_ingress(operator, runtime, audit, runtime_state, municipal)
        require(public["site"] == "uvo-rc1" and "eu-cloud" in public["eligible"], "unexpected_public_route")
        require(public["cost"] < public["escrow"], "expected_refund")
        operator.offer("eu-cloud", 15_000, 1)
        confidential = operator.bid(municipal, "vertrouwelijk")
        require("eu-cloud" not in confidential["eligible"], "unexpected_confidential_route")
        confidential, _ = settle(operator, runtime, audit, runtime_state, municipal, confidential)
        special = operator.bid(municipal, "bijzonder", task="classificeren")
        require(special["eligible"] == ["gem-shared"], "unexpected_special_route")
        special, _ = settle(operator, runtime, audit, runtime_state, municipal, special)

        # Crash one validator, finalize with three, then catch it up.
        missing = "provincie"
        chain.stop(missing, crash=True)
        three = chain.finalize([])
        require(len(three["votes"]) == 3, "expected_three_validator_finality")
        chain.start(missing)
        chain.synchronize()
        bundle = audit.checkpoint(list(audit.nodes)[:3])
        for index in range(3):
            audit.proof(index, bundle)
        pressure = demonstrate_pressure(operator, municipal, ministry)
        stats = measure(operator, benchmark_count, interval_s)
        latest = chain.state()
        require(sum(latest["balances"].values()) == latest["issued"], "demo_credit_conservation")
        result = {
            "profile": VERSION,
            "genesis_hash": digest(genesis),
            "validator_processes": 4,
            "execution": "secure_loopback_mock",
            "pressure": pressure,
            "issued": latest["issued"],
            "balances": latest["balances"],
            "jobs": [public, confidential, special],
            "hybrid_runtime_receipts_verified": 3,
            "employee_limit": latest["accounts"][ministry]["limit"],
            "validator_catch_up": True,
            "benchmark": stats,
            "height": chain.call("ministerie", "head")[0],
            "offers": list(latest["offers"].values()),
            "genesis": genesis,
            "chain": chain.call("ministerie", "history", 0),
        }
        if observe:
            observe(urls["ministerie"], result)
        return result


def demonstrate_pressure(operator, municipal, ministry):
    # The first offer has 160 milli-RWU of external headroom and 64 of it
    # sits within the 10% critical reserve. A larger ordinary job can
    # still borrow another idle share without using the critical reserve.
    operator.offer("uvo-rc1", 640, 15)
    operator.offer("prov-dc1", 10, 50)
    operator.offer("min-rc1", 170, 30)
    borrower = operator.bid(municipal, "vertrouwelijk", output=220)
    require(borrower.get("borrowed") and borrower["site"] == "uvo-rc1", "expected_borrowed_capacity")
    concurrent = operator.bid(municipal, "vertrouwelijk", output=220)
    local = operator.bid(ministry, "bijzonder", output=250)
    require(local["state"] == "RESERVED" and local["site"] == "min-rc1", "expected_local_pressure")
    overflow = operator.bid(ministry, "bijzonder", output=50)
    require(overflow["state"] == "DEFERRED", "expected_local_deferral")
    critical = operator.bid(ministry, "bijzonder", tier="kritiek", output=20)
    require(critical["state"] == "RESERVED" and critical["site"] == "min-rc1", "expected_critical_capacity")
    for actor, job in (
        (municipal, borrower),
        (municipal, concurrent),
        (ministry, local),
        (ministry, critical),
    ):
        if job["state"] == "RESERVED":
            operator.send(actor, "cancel", {"job": job["job"]})
    return {
        "borrowing_observed": borrower["borrowed"],
        "borrowed_from": borrower["site"],
        "concurrent_ordinary_market_result": concurrent["state"],
        "overloaded_local_job": overflow["state"],
        "critical_local_job": critical["state"],
        "source": "synthetic_capacity_reservation",
    }


def measure(operator, count, interval_s):
    """Measure loaded block production and finality on the local validators."""
    chain = operator.network
    times, observed = [], []
    txn_count = 0
    before_storage = sum(path.stat().st_size for path in chain.path.glob("*.db*"))
    started = time.monotonic()
    for index in range(count):
        delay = started + index * interval_s - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        before = time.perf_counter()
        offer_start = clock_ms()
        txs = [
            operator.sign(
                f"provider-{site}",
                "offer",
                {
                    "site": site,
                    "capacity": 10_000,
                    "price": 15,
                    "start": offer_start,
                    "expires": offer_start + 30_000,
                },
            )
            for site in ("min-rc1", "uvo-rc1", "prov-dc1", "gem-shared")
        ]
        block = chain.finalize(txs)
        observed.append((time.perf_counter() - before) * 1000)
        times.append(block["block"]["header"]["time_ms"])
        txn_count += block["block"]["header"]["tx_count"]
    elapsed = time.monotonic() - started
    storage = sum(path.stat().st_size for path in chain.path.glob("*.db*"))
    return {
        "mode": "four_signed_offers_per_block_fixed_target_cadence",
        "blocks": count,
        "target_interval_ms": interval_s * 1000,
        "mean_interval_ms": statistics.mean(b - a for a, b in zip(times, times[1:], strict=False)),
        "median_finality_ms": round(statistics.median(observed), 3),
        "max_finality_ms": round(max(observed), 3),
        "transactions_in_sample": txn_count,
        "observed_transactions_per_second": round(txn_count / elapsed, 3),
        "replica_sqlite_bytes_including_wal": storage,
        "replica_storage_growth_bytes": storage - before_storage,
        "validator_resources": {node: chain.call(node, "resource_usage") for node in chain.nodes},
    }


def portal_handler(runtime_url, result):
    dashboard = DATA_DIR.parent / "submissions" / "fairshare" / "dashboard"
    sys.path.insert(0, str(dashboard))
    from market_view import summary  # noqa: I001
    from server import make_handler, runtime_endpoint

    return make_handler("runtime", runtime_endpoint(runtime_url), market=summary(result))


def show_portal(runtime_url, result):
    with ThreadingHTTPServer(("127.0.0.1", 0), portal_handler(runtime_url, result)) as server:
        print(f"Computemarkt · http://127.0.0.1:{server.server_port}/markt", file=sys.stderr, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="write the sanitized result JSON")
    parser.add_argument("--allocations", type=Path, help="JSON object of the four initial allocations")
    parser.add_argument("--dashboard", action="store_true", help="keep the local portal open after the demo")
    parser.add_argument(
        "--verify", type=Path, help="replay an exported report using the trusted genesis hash"
    )
    parser.add_argument("--genesis", help="independently trusted genesis hash for --verify")
    parser.add_argument("--budget-period-days", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.budget_period_days <= 366:
        parser.error("--budget-period-days must be in 1..366")
    if args.verify:
        if not args.genesis:
            parser.error("--verify requires --genesis")
        record = json.loads(args.verify.read_text())
        head, state = audit_chain(load_world(), record["genesis"], record["chain"], args.genesis)
        require(
            state["issued"] == record["issued"]
            and state["balances"] == record["balances"]
            and head[0] == record["height"],
            "report_mismatch",
        )
        print(f"Verified {head[0]} certified blocks; {state['issued']} credits issued.")
        return
    allocations = json.loads(args.allocations.read_text()) if args.allocations else None
    with tempfile.TemporaryDirectory(prefix="onegov-market-") as directory:
        result = demonstrate(
            Path(directory),
            allocations,
            period_ms=args.budget_period_days * DAY,
            observe=show_portal if args.dashboard else None,
        )
    raw = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(raw)
    print(raw, end="")


if __name__ == "__main__":
    main()
