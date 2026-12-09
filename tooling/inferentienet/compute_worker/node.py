"""Node-owned signer, authorized runtime service and restart-safe admission."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..model import load_world
from ..onchain_market.chain import DISTRIBUTED_VERSION, NODE_VERSION, clock_ms, verify_certificate
from ..onchain_market.market import HOLDING, WORKER_OFFER_MS, WORKER_USAGE, check_dispatch
from ..onchain_market.protocol import (
    MarketRejected,
    digest,
    fields,
    integer,
    read_json,
    require,
    transaction,
    world_commitment,
)
from ..onchain_market.runtime import sign_settlement
from ..onchain_market.state import ancestors
from ..providers.backends import BackendRequest
from ..secure_runtime.cluster import load_signer, read_private, sync_directory, write_private, write_signer
from ..secure_runtime.registry import uuid_id
from .gateway import INPUT_BUDGET, MESSAGES, OUTPUT
from .node_protocol import (
    ORIGIN,
    STATE_TTL_MS,
    accept,
    binding,
    command_claim,
    key_record,
    metered_usage,
    node_audience,
    observation_digest,
    public_key,
    signed,
)

MAX_REQUEST = 256 * 1024


def worker_identity(world, worker, external=False):
    site = world.network.sites[worker.site]
    if external:
        # Only explicit, isolated Korean demo profiles permit ownerless commercial workers.
        require(
            world.policy.version == ("kr-chat-v1" if external == "chat" else "kr-synthetic-v1")
            and site.kind == "commercieel"
            and site.owner is None
            and site.accepts_data_classes == ("openbaar",)
            and site.accepts_tiers == ("interactief",)
            and not site.properties
            and worker.hardware.get("jurisdiction") == "KR"
            and set(world.network.sites) == {"vast-64968904-gpu0", "vast-64968904-gpu1"},
            "external_worker_profile_required",
        )
        return site.id
    require(site.owner, "worker_owner_required")
    return site.owner


def enroll(directory, worker, world, *, external=False):
    owner = worker_identity(world, worker, external)
    directory.mkdir(mode=0o700)
    signer = write_signer(directory, owner)
    provider = Ed25519PrivateKey.generate()
    write_private(directory / "provider.key", provider.private_bytes_raw())
    sync_directory(directory)
    return enrollment(worker, signer, provider)


def enrollment(worker, signer, provider):
    return {
        "site": worker.site,
        "key": provider.public_key().public_bytes_raw().hex(),
        "receipt_key": key_record(signer.public_key),
        "worker_registration": binding(worker),
    }


class Node:
    def __init__(self, directory, worker, world, genesis, trusted_digest, *, external=False):
        owner = worker_identity(world, worker, external)
        require(
            directory.is_dir()
            and not directory.is_symlink()
            and directory.stat().st_uid == os.geteuid()
            and not directory.stat().st_mode & 0o077,
            "private_node_required",
        )
        self.signer = load_signer(directory, owner)
        self.provider = Ed25519PrivateKey.from_private_bytes(read_private(directory / "provider.key"))
        self.worker, self.world, self.genesis = worker, world, genesis
        self.chain = digest(genesis)
        require(
            self.chain == trusted_digest
            and genesis["version"] in (NODE_VERSION, DISTRIBUTED_VERSION)
            and genesis["world"] == world_commitment(world),
            "untrusted_worker_genesis",
        )
        self.actor = "provider-" + worker.site
        self.audience = node_audience(self.chain, worker.site)
        self.authority = public_key(ORIGIN, genesis["worker_authority"])
        self.registration = genesis["actors"][self.actor]
        local = enrollment(worker, self.signer, self.provider)
        require(
            self.registration
            == {**local, "org": owner, "role": "provider", "execution_profile": WORKER_USAGE},
            "worker_enrollment_mismatch",
        )
        self.database = directory / "admission.db"
        require(not self.database.is_symlink(), "invalid_node_database")
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS cursor (id INTEGER PRIMARY KEY, chain, height, hash)")
            db.execute("CREATE TABLE IF NOT EXISTS attempts (job TEXT PRIMARY KEY, usage TEXT)")
            db.execute("INSERT OR IGNORE INTO cursor VALUES (1, ?, 0, ?)", (self.chain, self.chain))
            require(
                db.execute("SELECT chain FROM cursor WHERE id=1").fetchone() == (self.chain,),
                "node_database_genesis_mismatch",
            )

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def authenticate(self, action, packet, db):
        fields(packet, "challenge job snapshot wire")
        challenge, snapshot, job = uuid_id(packet["challenge"]), packet["snapshot"], packet["job"]
        fields(snapshot, "certificate state")
        certificate, state = snapshot["certificate"], snapshot["state"]
        fields(certificate, "header votes")
        header = certificate["header"]
        claim = accept(packet["wire"], self.authority, "inference_request", self.audience, challenge)
        require(claim == command_claim(action, job, snapshot), "worker_command_mismatch")
        verify_certificate(self.genesis, {"header": header}, certificate["votes"])
        now = clock_ms()
        integer(header["time_ms"], max(0, now - STATE_TTL_MS), now + 2000)
        height = integer(header["height"], 1)
        tip = digest(header)
        require(header["state_root"] == digest(state), "worker_state_root_mismatch")
        prior, prior_hash = db.execute("SELECT height, hash FROM cursor WHERE id=1").fetchone()
        require(height > prior or (height == prior and tip == prior_hash), "worker_stale_or_conflicting_tip")
        db.execute("UPDATE cursor SET height=?, hash=? WHERE id=1", (height, tip))
        return state, job

    @contextmanager
    def authorized(self, action, packet):
        # Commit a verified newer head even when it denies the action. In
        # particular, a revoked node must never roll back to an older grant.
        denied = None
        with self.db() as db:
            state, job = self.authenticate(action, packet, db)
            try:
                require(
                    self.actor not in state["revoked"]
                    and self.worker.site not in state["disabled"]
                    and state["actors"].get(self.actor) == self.registration,
                    "worker_revoked_or_changed",
                )
                yield state, job, db
            except MarketRejected as error:
                denied = error
        if denied:
            raise denied

    def status(self, packet):
        fields(packet, "challenge")
        challenge = uuid_id(packet["challenge"])
        inventory = self.worker.inventory()
        with self.db() as db:
            unresolved = db.execute("SELECT 1 FROM attempts WHERE usage IS NULL LIMIT 1").fetchone()
        if unresolved:
            inventory["available_slots"] = 0
        return {
            "inventory": inventory,
            "wire": signed(
                self.signer,
                "capacity_announcement",
                self.audience,
                challenge,
                {"inventory": observation_digest(inventory)},
            ),
        }

    def provider_tx(self, state, action, data):
        return transaction(
            self.provider,
            self.genesis,
            self.actor,
            state["nonces"].get(self.actor, 0) + 1,
            action,
            data,
        )

    def offer(self, packet):
        with self.authorized("offer", packet) as (state, job, db):
            require(job is None, "unexpected_worker_job")
            require(
                not any(
                    row.get("site") == self.worker.site and row["state"] in HOLDING
                    for row in state["jobs"].values()
                ),
                "worker_site_reserved",
            )
            require(
                db.execute("SELECT 1 FROM attempts WHERE usage IS NULL LIMIT 1").fetchone() is None,
                "worker_unresolved_attempt",
            )
        inventory = self.worker.inventory()
        require(inventory["available_slots"] == 1, "worker_unavailable")
        now = clock_ms()
        return self.provider_tx(
            state,
            "offer",
            {
                "site": self.worker.site,
                "capacity": 400,
                "price": 15,
                "start": now,
                "expires": min(inventory["expires_ms"], now + WORKER_OFFER_MS),
            },
        )

    def dispatch(self, packet):
        with self.authorized("execute", packet) as (state, identifier, db):
            job = self.job(state, identifier)
            require(
                job["org"] == ORIGIN
                and job["class"] == "openbaar"
                and job["tier"] == "interactief"
                and job["task"] == "chat"
                and job["input"] == INPUT_BUDGET
                and job["output"] == OUTPUT,
                "worker_local_policy_denied",
            )
            require(
                not any(account in state["revoked"] for account in ancestors(state, job["account"])),
                "worker_workload_account_revoked",
            )
            check_dispatch(state, self.world, job, clock_ms())
            require(
                db.execute("SELECT 1 FROM attempts WHERE job=?", (identifier,)).fetchone() is None,
                "worker_duplicate_dispatch",
            )
            require(
                db.execute("SELECT 1 FROM attempts WHERE usage IS NULL LIMIT 1").fetchone() is None,
                "worker_unresolved_attempt",
            )
            require(job["expires"] > clock_ms(), "worker_grant_expired")
            db.execute("INSERT INTO attempts VALUES (?, NULL)", (identifier,))
        return job

    def job(self, state, identifier):
        uuid_id(identifier)
        job = state["jobs"].get(identifier)
        require(
            job and job["site"] == self.worker.site and job["state"] == "DISPATCHED",
            "worker_dispatch_not_authorized",
        )
        return job

    def execute(self, job, emit):
        identifier = job["job"]
        request = BackendRequest(
            identifier,
            identifier,
            job["org"],
            self.worker.site,
            job["model_id"],
            MESSAGES,
            OUTPUT,
        )
        result = self.worker.execution({**job, "attempt": identifier, "messages": MESSAGES}, emit).generate(
            request, 30
        )
        require(result.state == "completed", "worker_execution_unresolved")
        report = {
            "input": result.input_tokens_actual,
            "output": result.output_tokens_actual,
            "finish_reason": result.finish_reason,
            "measurements": result.measurements,
        }
        usage = metered_usage(self.world, job, report, result.content)
        with self.db() as db:
            db.execute("UPDATE attempts SET usage=? WHERE job=?", (json.dumps(usage), identifier))
        return {"report": report, "receipt": sign_settlement(self.genesis, self.signer, job, usage)}

    def settle(self, packet):
        with self.authorized("settle", packet) as (state, identifier, db):
            job = self.job(state, identifier)
            receipt = db.execute("SELECT usage FROM attempts WHERE job=?", (identifier,)).fetchone()
            require(receipt and receipt[0], "worker_completion_missing")
        sealed = sign_settlement(self.genesis, self.signer, job, json.loads(receipt[0]))
        return self.provider_tx(state, "settle", sealed)


@contextmanager
def serve(node, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.connection.settimeout(8)
            try:
                hosts = self.headers.get_all("Host") or []
                # A forwarder may use a different local port.
                require(
                    len(hosts) == 1
                    and hosts[0].split(":")[0] == "127.0.0.1"
                    and self.headers.get("Origin") is None,
                    "invalid_worker_host",
                )
                length = integer(int(self.headers.get("Content-Length", "0")), 1, MAX_REQUEST)
                packet = read_json(self.rfile.read(length))
                match self.path:
                    case "/status":
                        data = node.status(packet)
                    case "/offer":
                        data = node.offer(packet)
                    case "/settle":
                        data = node.settle(packet)
                    case "/execute":
                        job = node.dispatch(packet)
                        data = None
                    case _:
                        raise ValueError("unknown_worker_action")
            except (OSError, AttributeError, KeyError, TypeError, ValueError, RecursionError, sqlite3.Error):
                self.send_error(403)
                return
            if self.path == "/execute":
                self.stream(job)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data, allow_nan=False).encode())

        def stream(self, job):
            connected = True
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
            except OSError:
                connected = False

            def emit(fragment):
                nonlocal connected
                if connected:
                    try:
                        self.wfile.write(json.dumps({"delta": fragment}, ensure_ascii=True).encode() + b"\n")
                        self.wfile.flush()
                    except OSError:
                        connected = False

            try:
                result = node.execute(job, emit)
                if connected:
                    self.wfile.write(json.dumps(result, allow_nan=False).encode() + b"\n")
            except (OSError, ValueError, sqlite3.Error):
                # The durable claim survives adapter and transport failure.
                return

    with (node.database.parent / "node.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
            yield server


def main():
    from .demo import load_workers

    os.umask(0o077)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enroll", "serve"))
    parser.add_argument("--workers", type=Path, required=True)
    parser.add_argument("--site", required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--genesis", type=Path)
    parser.add_argument("--genesis-hash")
    parser.add_argument("--port", type=int, default=21436)
    args = parser.parse_args()
    worker, world = load_workers(args.workers)[args.site], load_world()
    if args.action == "enroll":
        print(json.dumps(enroll(args.state, worker, world), indent=2))
        return
    require(args.genesis and args.genesis_hash, "pinned_worker_genesis_required")
    node = Node(args.state, worker, world, read_json(args.genesis.read_bytes()), args.genesis_hash)
    with serve(node, args.port) as server:
        print(f"Worker {args.site} listening on 127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
