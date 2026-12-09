"""A local demo sequencer using canonical credit reservation and receipt verification."""

from __future__ import annotations

import fcntl
import json
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from threading import Lock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from ..model import load_world
from ..onchain_market.chain import (
    DISTRIBUTED_VERSION,
    NODE_VERSION,
    WORKER_VERSION,
    Network,
    audit_chain,
    clock_ms,
)
from ..onchain_market.demo import Operator, provision
from ..onchain_market.market import HOLDING, WORKER_OFFER_MS, WORKER_USAGE
from ..onchain_market.protocol import digest, require
from ..onchain_market.remote_network import RemoteNetwork
from ..onchain_market.runtime import execute, seal_settlement
from ..secure_runtime.cluster import ClusterState, cluster, read_private, sync_directory, write_private
from ..secure_runtime.registry import uuid_id
from .gateway import BODY, INPUT_BUDGET, OUTPUT, MarketGateway
from .node_client import NodeClient
from .node_protocol import ORIGIN, binding, key_record, public_key


def key_data(keys):
    return {name: key.private_bytes_raw().hex() for name, key in keys.items()}


def load_keys(rows):
    return {name: Ed25519PrivateKey.from_private_bytes(bytes.fromhex(value)) for name, value in rows.items()}


def atomic_json(path, value):
    temp = path.with_suffix(".tmp")
    # Keep one private staging file. Only the single sequencer can write here.
    temp.unlink(missing_ok=True)
    write_private(temp, json.dumps(value, allow_nan=False).encode())
    temp.replace(path)
    sync_directory(path.parent)


@contextmanager
def profile(directory, workers, *, validator_configuration=None, prepare=False):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not directory.is_symlink() and not directory.stat().st_mode & 0o077, "private_profile_required")
    lock_path = directory / "sequencer.lock"
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        world = load_world()
        require(bool(workers), "no_workers_configured")
        for site, worker in workers.items():
            require(site == worker.site and world.network.sites[site].owner, "invalid_worker_site")
        config_file = directory / "market.json"
        runtime_dir = directory / "runtime"
        runtime = ClusterState(runtime_dir) if runtime_dir.exists() else ClusterState.provision(runtime_dir)
        remote = all(isinstance(worker, NodeClient) for worker in workers.values())
        require(
            remote or not any(isinstance(worker, NodeClient) for worker in workers.values()),
            "mixed_worker_modes",
        )
        distributed = validator_configuration is not None
        require(not distributed or remote, "distributed_validators_require_independent_workers")
        version = DISTRIBUTED_VERSION if distributed else NODE_VERSION if remote else WORKER_VERSION
        roster, endpoints = validator_configuration if distributed else (None, None)
        authority = runtime.identity(ORIGIN)[0] if remote else None
        sequencer = None
        if distributed:
            key_path = directory / "validator-rpc.key"
            if not key_path.exists() and not config_file.exists():
                write_private(key_path, Ed25519PrivateKey.generate().private_bytes_raw())
                sync_directory(directory)
            sequencer = Ed25519PrivateKey.from_private_bytes(read_private(key_path))
        worker_bindings = {
            site: worker.enrollment if remote else binding(worker) for site, worker in workers.items()
        }
        if config_file.exists():
            config = json.loads(read_private(config_file))
            require(config["workers"] == worker_bindings, "worker_registration_changed")
            genesis, keys, validators = (
                config["genesis"],
                load_keys(config["keys"]),
                load_keys(config["validators"]),
            )
        else:
            require(not any(directory.glob("*.db")), "market_key_material_missing")
            if remote:
                provider_records = {}
                ed_keys, pq_keys = {authority.public_key.ed25519}, {authority.public_key.mldsa65}
                for site, row in worker_bindings.items():
                    provider_key = bytes.fromhex(row["key"])
                    Ed25519PublicKey.from_public_bytes(provider_key)
                    public = public_key(world.network.sites[site].owner, row["receipt_key"])
                    require(
                        provider_key != public.ed25519
                        and provider_key not in ed_keys
                        and public.ed25519 not in ed_keys
                        and public.mldsa65 not in pq_keys,
                        "shared_worker_keys",
                    )
                    ed_keys.update((public.ed25519, provider_key))
                    pq_keys.add(public.mldsa65)
                    provider_records[site] = {**row, "execution_profile": WORKER_USAGE}
                if distributed:
                    require(
                        not ({bytes.fromhex(value) for value in roster.values()} & ed_keys),
                        "shared_worker_validator_keys",
                    )
                genesis, keys, validators = provision(
                    world, workers=provider_records, validator_roster=roster
                )
                genesis["version"] = version
                if distributed:
                    genesis["validator_sequencer"] = sequencer.public_key().public_bytes_raw().hex()
                genesis["worker_authority"] = key_record(authority.public_key)
            else:
                publics = {org: runtime.identity(org)[0].public_key for org in world.network.organisations}
                genesis, keys, validators = provision(world, receipt_keys=publics)
                genesis["version"] = WORKER_VERSION
                for site, registration in worker_bindings.items():
                    actor = genesis["actors"][f"provider-{site}"]
                    actor["execution_profile"] = WORKER_USAGE
                    actor["worker_registration"] = registration
            config = {
                "genesis": genesis,
                "keys": key_data(keys),
                "validators": key_data(validators),
                "workers": worker_bindings,
            }
            atomic_json(config_file, config)
        require(genesis["version"] == version, "worker_mode_changed")
        if remote:
            require(
                genesis["worker_authority"] == key_record(authority.public_key), "worker_authority_changed"
            )
            require(all(f"provider-{site}" not in keys for site in workers), "central_worker_key_present")
        if distributed:
            require(genesis["validators"] == roster and not validators, "validator_registration_mismatch")
            network = RemoteNetwork(world, genesis, endpoints, sequencer)
        else:
            network = Network(directory, world, genesis, validators)
        if prepare:
            yield genesis
            return
        streams = {}
        with (
            network as net,
            cluster(
                world,
                runtime,
                gateway_factory=partial(MarketGateway, workers=workers, network=net, streams=streams),
            ) as (urls, gateways),
        ):
            if remote:
                for worker in workers.values():
                    worker.bind(net, authority)
            operator = Operator(net, keys)
            enrollment = directory / "employee.json"
            actors = ("dept-physical-demo", "team-physical-demo", "worker-physical-demo")
            if not enrollment.exists():
                atomic_json(enrollment, key_data({name: Ed25519PrivateKey.generate() for name in actors}))
            operator.keys.update(load_keys(json.loads(read_private(enrollment))))
            parent = f"admin-{ORIGIN}"
            for actor, cap in zip(actors, (2000, 1000, 500), strict=True):
                key = operator.keys[actor]
                registered = net.state()["actors"].get(actor)
                if registered is None:
                    operator.enroll(parent, actor, cap, ["interactief"], key=key)
                else:
                    require(
                        registered["key"] == key.public_key().public_bytes_raw().hex(), "actor_key_changed"
                    )
                parent = actor
            session = Market(directory, workers, operator, runtime, gateways, streams, actor, urls)
            session.resume_settlements()
            yield session


def current_observation(row, site, now):
    observed, expires = row["observed_ms"], row["expires_ms"]
    # Allow bounded peer clock skew while keeping the advertised lease short.
    return (
        row["worker_id"] == site
        and type(observed) is int
        and type(expires) is int
        and now < expires
        and observed <= now + 2000
        and 0 < expires - observed <= WORKER_OFFER_MS
    )


class Market:
    def __init__(self, path, workers, operator, runtime, gateways, streams, actor, urls):
        self.path, self.workers, self.operator, self.runtime = path, workers, operator, runtime
        self.gateways, self.streams, self.actor, self.urls = gateways, streams, actor, urls
        self.net = operator.network
        self.genesis = self.net.genesis
        self.intake = Lock()
        self.latest = None
        self.audit = runtime.audit()
        self.counts = {"accepted": 0, "settled": 0, "rejected": 0, "reconciliation_required": 0}
        self.holding = set()

    def workers_status(self):
        origin = self.gateways[ORIGIN]
        owners = self.net.world.network.sites
        result = []
        for site, worker in self.workers.items():
            owner = owners[site].owner
            verifier = self.gateways["ministerie"] if owner == ORIGIN else origin
            try:
                _, status, _ = verifier.peer_status(owner, verifier.gw.peers[owner])
                row = status["compute_workers"][site]
                require(
                    current_observation(row, site, clock_ms()),
                    "stale_worker_status",
                )
                held = site in self.holding
                result.append(
                    {
                        **row,
                        "organisation": owner,
                        "hybrid_verified": True,
                        "outstanding_reservations": int(held),
                        "available_slots": 0 if held else row["available_slots"],
                    }
                )
            except (OSError, ValueError, KeyError, TypeError):
                result.append(
                    {
                        "worker_id": site,
                        "organisation": owner,
                        "runtime": worker.runtime_name
                        if isinstance(worker, NodeClient)
                        else worker.adapter.name,
                        "model": worker.model,
                        "online": False,
                        "available_slots": 0,
                        "hybrid_verified": False,
                        "observed_ms": None,
                    }
                )
        return result

    def snapshot(self):
        return {"workers": self.workers_status(), "latest": self.latest, "counts": dict(self.counts)}

    def refresh_offers(self):
        state = self.net.state()
        self.holding = {j["site"] for j in state["jobs"].values() if j["state"] in HOLDING}
        observations = self.workers_status()
        # A previous offer may remain active after an outage is observed.
        # Let that bounded authorization expire before refreshing and bidding.
        stale_expiry = max(
            (
                state["offers"][row["worker_id"]]["expires"]
                for row in observations
                if not row["available_slots"]
                and row["worker_id"] not in self.holding
                and row["worker_id"] in state["offers"]
            ),
            default=0,
        )
        remaining = (stale_expiry - clock_ms()) / 1000
        if remaining > 0:
            time.sleep(remaining)
            observations = self.workers_status()
        for row in observations:
            site = row["worker_id"]
            now = clock_ms()
            if row["available_slots"] and site not in state["disabled"] and row["expires_ms"] > now + 250:
                worker = getattr(self, "workers", {}).get(site)
                if isinstance(worker, NodeClient):
                    self.net.finalize([worker.sign_transaction("offer")])
                    continue
                self.operator.send(
                    f"provider-{site}",
                    "offer",
                    {
                        "site": site,
                        "capacity": 400,
                        "price": 15,
                        "start": now,
                        "expires": min(row["expires_ms"], now + WORKER_OFFER_MS),
                    },
                )

    def reserve(self, job):
        return self.operator.send(
            self.actor,
            "bid",
            {
                "job": job,
                "class": "openbaar",
                "tier": "interactief",
                "task": "chat",
                "input": INPUT_BUDGET,
                "output": OUTPUT,
                "max_price": 100,
                "policy": self.net.state()["policy"],
                "expires": clock_ms() + 40_000,
            },
        )

    def settlement(self, job, usage):
        site = job["site"]
        worker = self.workers[site]
        if isinstance(worker, NodeClient):
            tx = worker.sign_transaction("settle", job["job"])
            require(
                {k: v for k, v in tx["payload"].items() if k != "wire"} == usage,
                "worker_settlement_usage_mismatch",
            )
            return self.net.finalize([tx])
        owner = self.net.world.network.sites[site].owner
        sealed = seal_settlement(self.net.genesis, self.gateways[owner], job, usage)
        return self.operator.send(f"provider-{site}", "settle", sealed)

    def resume_settlements(self):
        state = self.net.state()
        for path in self.path.glob("pending-*.json"):
            usage = json.loads(read_private(path))
            job = state["jobs"][usage["job"]]
            if job["state"] == "DISPATCHED":
                self.settlement(job, usage)
            else:
                require(
                    job["state"] == "SETTLED" and job["receipt"] == usage,
                    "settlement_reconciliation_required",
                )
            path.unlink()
        self.holding = {j["site"] for j in self.net.state()["jobs"].values() if j["state"] in HOLDING}

    def run(self, identifier, emit):
        uuid_id(identifier)
        started = time.monotonic()
        require(self.intake.acquire(blocking=False), "demo_busy")
        try:
            require(identifier not in self.net.state()["jobs"], "duplicate_job")
            self.refresh_offers()
            mark = time.monotonic()
            reserved = self.reserve(identifier)
            job = self.net.state()["jobs"][identifier]
            self.latest = {
                "request_id": identifier,
                "organisation": ORIGIN,
                "classification": "openbaar",
                "priority": "interactief",
                "site": job.get("site"),
                "state": job["state"],
                "escrow": job.get("escrow"),
                "receipt_verified": None,
                "audit": "separate_profile",
            }
            emit("job", self.latest)
            if job["state"] != "RESERVED":
                self.counts["rejected"] += 1
                return self.latest
            self.counts["accepted"] += 1
            self.holding.add(job["site"])
            dispatched = self.operator.send(self.actor, "dispatch", {"job": identifier})
            self.latest = {
                **self.latest,
                "state": "DISPATCHED",
                "dispatch_height": dispatched["block"]["header"]["height"],
            }
            emit("job", self.latest)
            receipt_path = self.path / f"pending-{identifier}.json"
            try:
                self.streams[identifier] = lambda fragment: emit("delta", {"text": fragment})
                mark_exec = time.monotonic()
                usage, response = execute(
                    self.net,
                    self.gateways[ORIGIN],
                    self.audit,
                    self.runtime.workload_token(ORIGIN, "openbaar"),
                    identifier,
                    BODY,
                    worker=True,
                )
                atomic_json(receipt_path, usage)
            except Exception:
                # The durable ledger and receiver attempt fence remain in place.
                self.latest = {**self.latest, "state": "RECONCILIATION_REQUIRED"}
                self.counts["reconciliation_required"] += 1
                emit("job", self.latest)
                return self.latest
            finally:
                self.streams.pop(identifier, None)
            mark_settle = time.monotonic()
            self.latest = {
                **self.latest,
                "state": "SETTLEMENT_PENDING",
                "receipt_verified": True,
                "receipt_digest": usage["native_receipt"],
                "measurements": response["measurements"],
                "usage": response["usage"],
            }
            emit("job", self.latest)
            final = self.settlement(job, usage)
            receipt_path.unlink()
            record = self.net.state()["jobs"][identifier]
            self.holding.remove(job["site"])
            self.counts["settled"] += 1
            self.latest = {
                **self.latest,
                "state": record["state"],
                "charge": record["cost"],
                "refund": record["escrow"] - record["cost"],
                "settlement_height": final["block"]["header"]["height"],
                "reservation_height": reserved["block"]["header"]["height"],
                "tariff": record["unit_price"],
                "tariff_profile": self.genesis["version"],
                "timings_ms": {
                    "offer_refresh": round((mark - started) * 1000, 3),
                    "reservation_and_dispatch": round((mark_exec - mark) * 1000, 3),
                    "secure_execution_and_receipt": round((mark_settle - mark_exec) * 1000, 3),
                    "settlement": round((time.monotonic() - mark_settle) * 1000, 3),
                },
            }
            emit("job", self.latest)
            return self.latest
        finally:
            self.intake.release()

    def evidence(self):
        genesis = self.net.genesis
        history = self.net.call(self.net.synchronize(), "history", 0)
        head, state = audit_chain(self.net.world, genesis, history, digest(genesis))
        require(state == self.net.state(), "market_replay_mismatch")
        self.audit.verify_entries(self.runtime.registry.ledger.entries())
        return {
            "genesis": genesis,
            "genesis_hash": digest(genesis),
            "history": history,
            "head": head,
            "issued": state["issued"],
            "balances": state["balances"],
            "snapshot": self.snapshot(),
        }
