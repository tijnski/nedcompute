"""Single-writer sequencer for the existing quorum network and signed outbox."""

import sqlite3
import time
from collections import deque
from contextlib import contextmanager, suppress
from copy import deepcopy
from threading import Condition, Event, RLock, Thread

from ..onchain_market.chain import BLOCK_LIMIT, QUORUM, Network, clock_ms, rules
from ..onchain_market.protocol import (
    MarketRejected,
    canonical,
    digest,
    integer,
    read_json,
    require,
    transaction,
)


class CadenceNetwork(Network):
    """Retire a failed pipe before any later call can misread its old response."""

    failed = frozenset()

    def call(self, name, method, *args):
        require(name not in self.failed, "validator_unavailable")
        try:
            return super().call(name, method, *args)
        except MarketRejected as error:
            if str(error) in {"validator_timeout", "validator_unavailable"}:
                self.failed = self.failed | {name}
                raise MarketRejected("validator_unavailable") from None
            raise


# Certified blocks with a transaction that stay in memory for a read-only view of the ledger.
RECENT_BLOCKS = 48


class Sequencer:
    def __init__(self, path, network, keys, *, interval_ms=500):
        self.network, self.keys = network, keys
        self.interval_ms = integer(interval_ms, 50, 60_000)
        self.machine = rules(network.genesis)
        self.chain = digest(network.genesis)
        self.lock = RLock()
        self.changed = Condition(self.lock)
        self.stop = Event()
        self.state = self.machine.initial_state(network.genesis)
        self.view = {"height": 0, "target_ms": interval_ms, "status": "starting"}
        self.recent = deque(maxlen=RECENT_BLOCKS)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS outbox (
                id TEXT PRIMARY KEY, actor TEXT, nonce INTEGER, tx BLOB, status TEXT, height INTEGER
            );
            CREATE UNIQUE INDEX IF NOT EXISTS queued_nonce ON outbox (actor, nonce) WHERE status = 'queued';
            CREATE TABLE IF NOT EXISTS cursor (id INTEGER PRIMARY KEY, height INTEGER NOT NULL);
            INSERT OR IGNORE INTO cursor VALUES (1, 0);
        """)

    def __enter__(self):
        # Do not advertise a recovered chain until all reachable replicas have
        # verified the certified tip against their own replay.
        with self.lock:
            self.refresh()
        self.thread = Thread(target=self.run, name="market-sequencer")
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
        self.db.close()

    def queued(self):
        return list(
            self.db.execute("SELECT id, tx FROM outbox WHERE status='queued' ORDER BY actor, nonce, id")
        )

    def enqueue(self, actor, kind, payload):
        """Caller holds the lock and commits this together with its private metadata."""
        require(len(self.queued()) < 2 * 256, "sequencer_queue_full")
        nonce = self.db.execute(
            "SELECT max(nonce) FROM outbox WHERE actor=? AND status='queued'", (actor,)
        ).fetchone()[0]
        nonce = max(nonce or 0, self.state["nonces"].get(actor, 0)) + 1
        tx = transaction(self.keys[actor], self.network.genesis, actor, nonce, kind, payload)
        tag = digest(tx)
        self.db.execute(
            """
            INSERT INTO outbox VALUES (?, ?, ?, ?, 'queued', NULL)
            ON CONFLICT(id) DO UPDATE SET status='queued', height=NULL WHERE status!='certified'
        """,
            (tag, actor, nonce, canonical(tx)),
        )
        return tag

    def submit(self, actor, kind, payload):
        with self.lock, self.db:
            return self.enqueue(actor, kind, payload)

    def refresh(self):
        node = self.network.synchronize()
        tip = self.network.call(node, "head")[0]
        cursor = self.db.execute("SELECT height FROM cursor WHERE id=1").fetchone()[0]
        require(tip >= cursor, "certified_history_missing")
        records = self.network.call(node, "history", cursor) if tip > cursor else []
        certified_state = self.network.state() if tip else self.state
        view = dict(self.view)
        with self.db:
            for record in records:
                block = record["block"]
                height = block["header"]["height"]
                for tx in block["transactions"]:
                    self.db.execute(
                        "UPDATE outbox SET status='certified', height=? WHERE id=?",
                        (height, digest(tx)),
                    )
                if block["transactions"]:
                    self.recent.append(record)
                self.record_tip(view, record)
            if tip and not records and view["height"] != tip:
                recent = self.network.call(node, "history", max(0, tip - 2))
                for record in recent:
                    self.record_tip(view, record)
            self.db.execute("UPDATE cursor SET height=? WHERE id=1", (tip,))
        self.state = certified_state
        self.view = {**view, "status": "ready"}
        self.changed.notify_all()

    @staticmethod
    def record_tip(view, record):
        header = record["block"]["header"]
        previous = view.get("as_of_ms")
        view.update(
            height=header["height"],
            as_of_ms=header["time_ms"],
            interval_ms=header["time_ms"] - previous if previous is not None else None,
            tx_count=header["tx_count"],
            votes=len(record["votes"]),
            block_hash=digest(header),
        )

    def select(self, now):
        shadow = deepcopy(self.state)
        self.machine.expire(shadow, now)
        selected = []
        rejected = []
        for tag, raw in self.queued():
            tx = read_json(raw)
            trial = deepcopy(shadow)
            try:
                self.machine.apply(trial, self.network.world, self.chain, tx, now)
            except (MarketRejected, KeyError, TypeError, ValueError) as error:
                reason = str(error) if isinstance(error, MarketRejected) else "invalid_protocol_input"
                rejected.append((reason, tag))
            else:
                shadow = trial
                selected.append(tx)
                if len(selected) == BLOCK_LIMIT:
                    break
        # Invalid intents never advance a nonce or enter consensus.
        with self.db:
            self.db.executemany("UPDATE outbox SET status=? WHERE id=?", rejected)
        return selected

    def produce(self):
        for name, (_, process) in list(self.network.nodes.items()):
            if name in self.network.failed or not process.is_alive():
                self.network.stop(name, crash=True)
                self.network.failed = self.network.failed - {name}
        require(len(self.network.nodes) >= QUORUM, "quorum_unavailable")
        node = self.network.synchronize()
        if self.network.call(node, "head")[0] != self.state["height"]:
            self.refresh()
        prepared = [self.network.call(name, "pending") for name in self.network.nodes]
        pending = [block for block in prepared if block is not None]
        timestamp = max(clock_ms(), self.state["time_ms"] + 1)
        selected = pending[0]["transactions"] if pending else self.select(timestamp)
        start = time.monotonic_ns()
        self.network.finalize(selected, timestamp)
        finality = (time.monotonic_ns() - start) / 1_000_000
        self.refresh()
        self.view["finality_ms"] = finality

    def run(self):
        interval = self.interval_ms * 1_000_000
        due = time.monotonic_ns() + interval
        while not self.stop.wait(max(0, due - time.monotonic_ns()) / 1_000_000_000):
            with self.lock:
                try:
                    self.produce()
                except MarketRejected as error:
                    self.view["status"] = str(error)
                    self.changed.notify_all()
                except (OSError, sqlite3.Error):
                    self.view["status"] = "sequencer_storage_unavailable"
                    self.changed.notify_all()
                    return
            due += interval
            now = time.monotonic_ns()
            if now >= due:
                # Skip missed opportunities. Never open overlapping proposals.
                due += ((now - due) // interval + 1) * interval

    def status(self, tag):
        row = self.db.execute("SELECT status, height FROM outbox WHERE id=?", (tag,)).fetchone()
        return row if row else (None, None)

    def wait(self, tag, timeout=5):
        with self.changed:
            self.changed.wait_for(lambda: self.status(tag)[0] != "queued", timeout)
            return self.status(tag)


@contextmanager
def worker_availability(sequencer, name):
    """Small qualification seam for a temporary outage, using the same validators."""
    with sequencer.lock:
        sequencer.network.stop(name, crash=True)
    try:
        yield
    finally:
        with sequencer.lock:
            with suppress(MarketRejected):
                sequencer.network.start(name)
