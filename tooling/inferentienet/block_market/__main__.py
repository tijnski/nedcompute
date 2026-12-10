"""Supervised private demo with durable validator and application stores."""

import argparse
import fcntl
import json
import os
import secrets
from contextlib import ExitStack, contextmanager
from fractions import Fraction
from pathlib import Path
from threading import Event

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from ..confidential_audit.vault import EvidenceVault
from ..model import load_world
from ..onchain_market.chain import clock_ms, hybrid_transactions, hybrid_votes
from ..onchain_market.demo import provision
from ..onchain_market.protocol import pq_fingerprint, require
from ..secure_runtime.cluster import ClusterState, cluster, read_private, write_private
from .allocation import ceil_ratio
from .policy import POLICY, SERVICES, VERSION
from .sequencer import CadenceNetwork, Sequencer
from .server import endpoint
from .service import MarketService, Profile

ROOT = Path(__file__).resolve().parents[3]
SITES = {"min-rc1": 40, "uvo-rc1": 25, "prov-dc1": 45, "gem-shared": 30}
# How many jobs a site of this demo offers to run at once.
OFFER_CONCURRENCY = 4


def configure(root, world, runtime, period_ms=None, budgets=None, meters=None):
    config = root / "enrollment.json"
    if not config.exists():
        native_keys = {org: runtime.identity(org)[0].public_key for org in world.network.organisations}
        # The budget period of a new enrollment: 30 days unless the operator names another.
        period = {} if period_ms is None else {"period_ms": period_ms}
        genesis, keys, validators = provision(world, receipt_keys=native_keys, **period)
        genesis.update(version=VERSION, policy=POLICY)
        if meters:
            # Public records of the meters that may sign measured usage; see state.meter_roster.
            genesis["meters"] = meters
        genesis, validators = hybrid_votes(genesis, validators)
        genesis, keys = hybrid_transactions(genesis, keys)
        for actor in genesis["actors"].values():
            if actor["role"] == "org_admin":
                actor["tiers"] = sorted(SERVICES)
        people, delegations = {}, []
        for org in sorted(world.network.organisations):
            for classification, side in (("openbaar", "public"), ("bijzonder", "local")):
                parent = "admin-" + org
                tiers = sorted(SERVICES) if org == "ministerie" else sorted(SERVICES.keys() - {"kritiek"})
                # Department, team and employee limits; an operator may name other ones per
                # organisation for a new enrollment. Each stays within its parent's.
                dept, team, worker = (budgets or {}).get(org, (10_000, 4_000, 2_000))
                require(worker <= team <= dept, "invalid_budget_lineage")
                for level, amount in (("dept", dept), ("team", team), ("worker", worker)):
                    name = f"{level}-{org}-{side}"
                    key = Ed25519PrivateKey.generate()
                    pq_key = MLDSA65PrivateKey.generate()
                    keys[name] = (key, pq_key)
                    delegations.append(
                        [
                            parent,
                            {
                                "id": name,
                                "key": key.public_key().public_bytes_raw().hex(),
                                "pq": pq_fingerprint(pq_key),
                                "limit": amount,
                                "daily": amount,
                                "per_request": min(amount, 400),
                                "tiers": tiers,
                            },
                        ]
                    )
                    parent = name
                people[secrets.token_urlsafe(32)] = {
                    "actor": parent,
                    "classification": classification,
                    "task": "classificeren" if classification == "bijzonder" else "chat",
                    "priorities": [*tiers, "automatic"],
                    "max_spend": 100,
                    "max_bid": 9000,
                }

        def private_keys(roster):
            return {name: [part.private_bytes_raw().hex() for part in key] for name, key in roster.items()}

        temporary = config.with_suffix(".pending")
        require(not temporary.exists(), "incomplete_enrollment_requires_operator_review")
        write_private(
            temporary,
            json.dumps(
                {
                    "genesis": genesis,
                    "keys": private_keys(keys),
                    "validators": private_keys(validators),
                    "profiles": people,
                    "delegations": delegations,
                }
            ).encode("ascii"),
        )
        temporary.rename(config)
    enrollment = json.loads(read_private(config))
    # The meters are part of the genesis. An existing enrollment keeps its own; other ones
    # would be ignored without a word, so they are refused.
    require(
        not meters or enrollment["genesis"].get("meters") == meters,
        "meters_differ_from_the_existing_enrollment",
    )
    return enrollment


def offer_payload(
    world, site_id, now, version=1, *, status="available", capacity=4_000, concurrency=OFFER_CONCURRENCY
):
    site = world.network.sites[site_id]
    fair = world.policy.fair_share
    local = Fraction(str(fair.local_reserve_share)) * capacity
    critical = Fraction(str(fair.critical_reserve_share)) * capacity
    external = Fraction(str(site.max_external_share)) * capacity
    return {
        "site": site_id,
        "version": version,
        "models": sorted(site.models),
        "classes": sorted(world.policy.data_classes),
        "capacity": capacity,
        "concurrency": concurrency,
        "service_rate": 2500,
        "base_price": SITES[site_id],
        "start": now,
        "expires": now + 3_600_000,
        "local": ceil_ratio(local.numerator, local.denominator),
        "critical": ceil_ratio(critical.numerator, critical.denominator),
        "external": min(int(external), capacity - ceil_ratio(local.numerator, local.denominator)),
        "status": status,
        "measurement_source": "configured_mock",
    }


@contextmanager
def demo(root, *, interval_ms=500, port=0, serve=True, period_ms=None, budgets=None, meters=None):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not root.is_symlink() and not root.stat().st_mode & 0o077, "owner_only_state_required")
    world = load_world()
    with ExitStack() as stack:
        lock = stack.enter_context(
            os.fdopen(os.open(root / "market.lock", os.O_CREAT | os.O_RDWR, 0o600), "rb")
        )
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = root / "runtime"
        runtime = ClusterState(path) if path.exists() else ClusterState.provision(path)
        config = configure(root, world, runtime, period_ms, budgets, meters)

        def keys(group):
            result = {}
            for name, value in config[group].items():
                if isinstance(value, str):
                    result[name] = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(value))
                else:
                    ed, pq = value
                    result[name] = (
                        Ed25519PrivateKey.from_private_bytes(bytes.fromhex(ed)),
                        MLDSA65PrivateKey.from_seed_bytes(bytes.fromhex(pq)),
                    )
            return result

        validators = stack.enter_context(CadenceNetwork(root, world, config["genesis"], keys("validators")))
        seq = stack.enter_context(
            Sequencer(root / "coordinator.db", validators, keys("keys"), interval_ms=interval_ms)
        )
        for parent, args in config["delegations"]:
            with seq.lock:
                if args["id"] in seq.state["actors"]:
                    continue
                tag = seq.submit(parent, "delegate", args)
            require(seq.wait(tag)[0] == "certified", "delegation_not_certified")
        for site in SITES:
            with seq.lock:
                current = seq.state["offers"].get(site)
                now = clock_ms()
                if current is None or current["expires"] < now + 60_000 and current["status"] == "available":
                    version = 1 if current is None else current["version"] + 1
                    payload = offer_payload(world, site, now, version)
                    seq.submit("provider-" + site, "offer", payload)
        _, gateways = stack.enter_context(cluster(world, runtime))
        vaults = {org: EvidenceVault(root / ("vault-" + org)) for org in gateways}
        for vault in vaults.values():
            stack.callback(vault.close)
        profiles = {token: Profile(**profile) for token, profile in config["profiles"].items()}
        service = stack.enter_context(MarketService(seq, gateways, runtime, vaults, profiles))
        address = stack.enter_context(endpoint(service, portal_assets(), port=port)) if serve else None
        yield address, service


def portal_assets():
    directory = ROOT / "submissions" / "fairshare"
    return {
        "/": ("text/html; charset=utf-8", (directory / "block-market" / "index.html").read_bytes()),
        "/markt": ("text/html; charset=utf-8", (directory / "block-market" / "index.html").read_bytes()),
        "/style.css": ("text/css; charset=utf-8", (directory / "dashboard" / "style.css").read_bytes()),
        "/market.css": ("text/css; charset=utf-8", (directory / "block-market" / "market.css").read_bytes()),
        "/market.js": (
            "application/javascript; charset=utf-8",
            (directory / "block-market" / "market.js").read_bytes(),
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--interval-ms", type=int, default=500)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    with demo(args.state_dir, interval_ms=args.interval_ms, port=args.port) as (address, _):
        print(f"Portal {address}/markt", flush=True)
        print(f"Private bearer tokens in {args.state_dir / 'enrollment.json'}", flush=True)
        try:
            Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
