"""A four-member, durable 3-of-4 notarized log. No leader election or BFT liveness."""

from __future__ import annotations

import multiprocessing as mp
import resource
import sqlite3
import sys
import time
from contextlib import contextmanager, suppress
from typing import NamedTuple

from ..post_quantum import merkle
from .protocol import (
    VERSION,
    MarketRejected,
    canonical,
    digest,
    fields,
    integer,
    read_json,
    require,
    sign,
    verify,
    world_commitment,
)
from .sidecars import Sidecars
from .state import apply, expire, initial_state

QUORUM = 3
BLOCK_LIMIT = 12
AUDIT_VERSION = "onegov-audit/v1"


class Rules(NamedTuple):
    """One ledger profile: its header version and deterministic state machine."""

    version: str
    initial_state: object
    apply: object
    expire: object
    sidecars: object = None


MARKET = Rules(VERSION, initial_state, apply, expire)


def rules(genesis):
    """Select only an explicitly supported genesis profile.

    The confidential-audit profile has its own genesis, so its chain identifier,
    transactions and votes can never be replayed on a market chain or vice versa.
    """
    version = genesis.get("version")
    require(version in (VERSION, AUDIT_VERSION), "unsupported_ledger_profile")
    if version == AUDIT_VERSION:
        from ..confidential_audit import ledger

        return Rules(ledger.VERSION, ledger.initial_state, ledger.apply, ledger.expire,
                     ledger.sidecars if "blob_ledger" in genesis else None)
    return MARKET


def clock_ms():
    return time.time_ns() // 1_000_000


def verify_certificate(genesis, block, votes):
    verify_header(genesis["validators"], digest(genesis), rules(genesis).version, block["header"], votes)


def verify_header(roster, chain, version, header, votes):
    require(type(votes) is dict, "invalid_certificate")
    require(QUORUM <= len(votes) <= len(roster) and votes.keys() <= roster.keys(), "invalid_quorum")
    require(header["chain"] == chain and header["version"] == version, "wrong_chain")
    for node, signature in votes.items():
        verify(roster[node], "block-vote", chain, header, signature)


def make_block(world, chain, state, transactions, head, now, machine=MARKET):
    height, parent, prior = head
    integer(now, prior + 1)
    require(type(transactions) is list and len(transactions) <= BLOCK_LIMIT, "block_limit")
    machine.expire(state, now)
    for tx in transactions:
        machine.apply(state, world, chain, tx, now)
    return {
        "header": {
            "version": machine.version,
            "chain": chain,
            "height": height + 1,
            "parent": parent,
            "time_ms": now,
            "tx_root": merkle.root([canonical(tx) for tx in transactions]).hex(),
            "tx_count": len(transactions),
            "state_root": digest(state),
        },
        "transactions": transactions,
    }


def audit_chain(world, genesis, records, trusted_genesis):
    chain = digest(genesis)
    require(chain == trusted_genesis and genesis["world"] == world_commitment(world), "untrusted_genesis")
    machine = rules(genesis)
    state = machine.initial_state(genesis)
    head = (0, chain, genesis["time_ms"])
    seen_sidecars = set()
    for record in records:
        block = record["block"]
        require(
            block
            == make_block(
                world, chain, state, block["transactions"], head, block["header"]["time_ms"], machine
            ),
            "invalid_block_commitments",
        )
        verify_certificate(genesis, block, record["votes"])
        for blob in machine.sidecars(block) if machine.sidecars else ():
            require(blob["digest"] not in seen_sidecars, "duplicate_sidecar")
            seen_sidecars.add(blob["digest"])
        header = block["header"]
        head = (header["height"], digest(header), header["time_ms"])
    return head, state


class Validator:
    def __init__(self, path, world, genesis, identity, key):
        self.world, self.genesis, self.identity, self.key = world, genesis, identity, key
        self.chain = digest(genesis)
        self.machine = rules(genesis)
        require(genesis.get("world") == world_commitment(world), "world_commitment_mismatch")
        require(
            len(genesis["validators"]) == 4 and len(set(genesis["validators"].values())) == 4,
            "invalid_roster",
        )
        require(
            genesis["validators"].get(identity) == key.public_key().public_bytes_raw().hex(),
            "invalid_validator_identity",
        )
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        with self.transaction():
            self.db.execute("CREATE TABLE IF NOT EXISTS metadata (id INTEGER PRIMARY KEY, genesis TEXT)")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS blocks (height INTEGER PRIMARY KEY, block BLOB, votes BLOB)"
            )
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS locks (height INTEGER PRIMARY KEY, block BLOB, vote TEXT)"
            )
            self.db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, data BLOB)")
            self.db.execute("INSERT OR IGNORE INTO metadata VALUES (1, ?)", (self.chain,))
            self.db.execute(
                "INSERT OR IGNORE INTO state VALUES (1, ?)", (canonical(self.machine.initial_state(genesis)),)
            )
            require(
                self.db.execute("SELECT genesis FROM metadata WHERE id=1").fetchone()[0] == self.chain,
                "genesis_mismatch",
            )
        self.sidecars = Sidecars(self.db, self.transaction) if self.machine.sidecars else None
        self.last_prune = 0.0

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def resource_usage(self):
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return {
            "cpu_ms": round((usage.ru_utime + usage.ru_stime) * 1000),
            "peak_rss_bytes": usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
        }

    def close(self):
        self.db.close()

    def history(self, height):
        return [
            {"block": read_json(block), "votes": read_json(votes)}
            for block, votes in self.db.execute(
                "SELECT block, votes FROM blocks WHERE height>? ORDER BY height", (height,)
            )
        ]

    def head(self):
        tip = self.db.execute("SELECT height, block FROM blocks ORDER BY height DESC LIMIT 1").fetchone()
        if tip:
            height, block = tip
            header = read_json(block)["header"]
            return height, digest(header), header["time_ms"]
        return 0, self.chain, self.genesis["time_ms"]

    def state(self):
        return read_json(self.db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])

    def pending(self):
        row = self.db.execute("SELECT block FROM locks ORDER BY height LIMIT 1").fetchone()
        return read_json(row[0]) if row else None

    def propose(self, transactions, now):
        return make_block(self.world, self.chain, self.state(), transactions, self.head(), now, self.machine)

    def validate(self, block):
        fields(block, "header transactions")
        state = self.state()
        expected = make_block(
            self.world,
            self.chain,
            state,
            block["transactions"],
            self.head(),
            block["header"]["time_ms"],
            self.machine,
        )
        require(block == expected, "invalid_block_commitments")
        if self.sidecars is not None:
            self.sidecars.check_new(self.machine.sidecars(block))
        return state

    def prune_sidecars(self):
        if self.sidecars is not None and time.monotonic() - self.last_prune >= 0.5:
            self.sidecars.prune(clock_ms())
            self.last_prune = time.monotonic()

    def sidecar(self, digest):
        require(self.sidecars is not None, "sidecars_disabled")
        return self.sidecars.get(digest, clock_ms())

    def sidecar_held(self, digest):
        require(self.sidecars is not None, "sidecars_disabled")
        return self.sidecars.held(digest, clock_ms())

    def sidecar_status(self):
        require(self.sidecars is not None, "sidecars_disabled")
        return self.sidecars.status(clock_ms())

    def store_sidecar(self, digest, data):
        require(self.sidecars is not None, "sidecars_disabled")
        return self.sidecars.store(digest, data, clock_ms())

    def prepare(self, block, staged=None):
        with self.transaction():
            header = block["header"]
            old = self.db.execute(
                "SELECT block, vote FROM locks WHERE height=?", (header["height"],)
            ).fetchone()
            if old:
                require(read_json(old[0]) == block, "already_voted_for_different_block")
                if self.sidecars is not None:
                    self.sidecars.prepare(self.machine.sidecars(block), staged, header["height"], clock_ms())
                return old[1]
            require(abs(clock_ms() - header["time_ms"]) <= 5_000, "vote_clock_outside_bound")
            self.validate(block)
            if self.sidecars is not None:
                self.sidecars.prepare(self.machine.sidecars(block), staged, header["height"], clock_ms())
            vote = sign(self.key, "block-vote", self.chain, header)
            self.db.execute("INSERT INTO locks VALUES (?, ?, ?)", (header["height"], canonical(block), vote))
            return vote

    def commit(self, block, votes):
        with self.transaction():
            verify_certificate(self.genesis, block, votes)
            height = block["header"]["height"]
            previous = self.db.execute("SELECT block FROM blocks WHERE height=?", (height,)).fetchone()
            if previous:
                require(read_json(previous[0]) == block, "conflicting_final_block")
                return False
            state = self.validate(block)
            self.db.execute(
                "INSERT INTO blocks VALUES (?, ?, ?)", (height, canonical(block), canonical(votes))
            )
            if self.sidecars is not None:
                self.sidecars.commit(self.machine.sidecars(block), height, clock_ms())
            self.db.execute("UPDATE state SET data=? WHERE id=1", (canonical(state),))
            self.db.execute("DELETE FROM locks WHERE height=?", (height,))
            return True


def proof(block, index):
    items = block["transactions"]
    integer(index, 0, len(items) - 1)
    return {
        "index": index,
        "transaction": items[index],
        "siblings": merkle.inclusion([canonical(tx) for tx in items], index),
    }


def verify_proof(genesis, header, votes, inclusion):
    verify_certificate(genesis, {"header": header}, votes)
    return includes_transaction(header, inclusion)


def includes_transaction(header, inclusion):
    return merkle.verify_inclusion(
        canonical(inclusion["transaction"]),
        inclusion["index"],
        header["tx_count"],
        inclusion["siblings"],
        header["tx_root"],
        root_profile=merkle.ROOT_PROFILE,
    )


def worker(connection, db_path, world, genesis, name, private_key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    try:
        validator = Validator(
            db_path, world, genesis, name, Ed25519PrivateKey.from_private_bytes(private_key)
        )
        operations = (
            "head", "history", "pending", "propose", "prepare", "commit", "state", "resource_usage",
            "sidecar", "sidecar_held", "sidecar_status", "store_sidecar",
        )
        with connection:
            while True:
                with suppress(sqlite3.OperationalError):
                    validator.prune_sidecars()
                if validator.sidecars is not None and not connection.poll(0.5):
                    continue
                method, args = connection.recv()
                if method == "stop":
                    break
                try:
                    if method not in operations:
                        raise MarketRejected("unsupported_operation")
                    connection.send((True, getattr(validator, method)(*args)))
                except sqlite3.Error:
                    connection.send((False, "validator_storage_unavailable"))
                except (ValueError, KeyError, TypeError) as error:
                    code = str(error) if isinstance(error, MarketRejected) else "invalid_protocol_input"
                    connection.send((False, code))
        validator.close()
    except EOFError:
        return


class Network:
    """Demo sequencer speaking to four separate, local validator processes."""

    def __init__(self, path, world, genesis, keys):
        self.path, self.world, self.genesis, self.keys = path, world, genesis, keys
        self.context = mp.get_context("spawn")
        self.nodes = {}

    def __enter__(self):
        try:
            for name in self.keys:
                self.start(name)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        for name in list(self.nodes):
            self.stop(name)

    def start(self, name):
        require(name not in self.nodes, "validator_already_running")
        parent, child = self.context.Pipe()
        task = self.context.Process(
            target=worker,
            args=(
                child,
                self.path / f"{name}.db",
                self.world,
                self.genesis,
                name,
                self.keys[name].private_bytes_raw(),
            ),
        )
        task.start()
        child.close()
        self.nodes[name] = (parent, task)

    def stop(self, name, *, crash=False):
        pipe, task = self.nodes.pop(name)
        if not crash:
            with suppress(OSError):
                pipe.send(("stop", ()))
        pipe.close()
        if crash:
            task.terminate()
        task.join(2)
        if task.is_alive():
            task.terminate()
            task.join()

    def call(self, name, method, *args):
        pipe, _ = self.nodes[name]
        try:
            pipe.send((method, args))
            require(pipe.poll(3), "validator_timeout")
            ok, result = pipe.recv()
        except (OSError, EOFError):
            raise MarketRejected("validator_unavailable") from None
        require(ok, result)
        return result

    def synchronize(self):
        require(len(self.nodes) >= QUORUM, "quorum_unavailable")
        tips = {name: self.call(name, "head") for name in self.nodes}
        latest = max(tips, key=lambda node: tips[node][0])
        for name, tip in tips.items():
            for record in self.call(latest, "history", tip[0]):
                self.call(name, "commit", record["block"], record["votes"])
            require(self.call(name, "head") == tips[latest], "replica_tip_mismatch")
        return latest

    def finalize(self, transactions, now=None, *, sidecars=None):
        coordinator = self.synchronize()
        pending = [self.call(name, "pending") for name in self.nodes]
        pending = [block for block in pending if block is not None]
        if pending:
            require(all(block == pending[0] for block in pending), "conflicting_prepared_proposals")
            block = pending[0]
            require(block["transactions"] == transactions, "recover_prepared_block_first")
        else:
            last = self.call(coordinator, "head")[2]
            timestamp = max(clock_ms() if now is None else now, last + 1)
            block = self.call(coordinator, "propose", transactions, timestamp)
        votes = {}
        for name in self.nodes:
            try:
                args = (block, sidecars) if sidecars else (block,)
                votes[name] = self.call(name, "prepare", *args)
            except MarketRejected:
                continue
        verify_certificate(self.genesis, block, votes)
        # One durable commit makes the rest recoverable by certified history.
        for name in self.nodes:
            self.call(name, "commit", block, votes)
        return {"block": block, "votes": votes}

    def repair_sidecars(self):
        """Copy only unexpired blobs named by certified history to validators that missed them."""
        self.synchronize()
        repaired = 0
        for node in self.nodes:
            for digest_ in self.call(node, "sidecar_status")["missing"]:
                for holder in self.nodes:
                    if holder == node:
                        continue
                    try:
                        data = self.call(holder, "sidecar", digest_)
                        self.call(node, "store_sidecar", digest_, data)
                    except MarketRejected:
                        continue
                    repaired += 1
                    break
        return repaired

    def state(self):
        node = self.synchronize()
        height, block_hash, _ = self.call(node, "head")
        state = self.call(node, "state")
        if height == 0:
            require(state == rules(self.genesis).initial_state(self.genesis), "genesis_state_mismatch")
        else:
            (record,) = self.call(node, "history", height - 1)
            block = record["block"]
            header = block["header"]
            verify_certificate(self.genesis, block, record["votes"])
            require(
                header["height"] == height
                and digest(header) == block_hash
                and header["state_root"] == digest(state),
                "uncertified_state",
            )
        return state
