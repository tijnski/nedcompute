"""Single sequencer and four independently operated validators."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit
from uuid import uuid4

from .chain import DISTRIBUTED_VERSION, QUORUM, Network, clock_ms, verify_certificate
from .protocol import MarketRejected, digest, fields, hex32, read_json, require, sign, verify
from .validator_node import HISTORY_PAGE, RPC_BYTES, payload_digest


class ValidatorUnavailable(MarketRejected):
    """No authenticated response from the enrolled endpoint."""


class RemoteNetwork(Network):
    def __init__(self, world, genesis, endpoints, sequencer):
        self.world, self.genesis, self.sequencer = world, genesis, sequencer
        self.chain = digest(genesis)
        require(
            genesis["version"] == DISTRIBUTED_VERSION
            and endpoints.keys() == genesis["validators"].keys()
            and sequencer.public_key().public_bytes_raw().hex() == genesis["validator_sequencer"],
            "validator_network_mismatch",
        )
        self.ports, self.nodes = {}, {}
        for name, endpoint in endpoints.items():
            url = urlsplit(endpoint)
            require(
                url.scheme == "http"
                and url.hostname == "127.0.0.1"
                and url.port
                and not (url.username or url.password or url.path or url.query or url.fragment),
                "private_validator_endpoint_required",
            )
            self.ports[name] = url.port
        require(len(set(self.ports.values())) == len(self.ports), "distinct_validator_endpoints_required")

    def __enter__(self):
        # The controller attaches to existing endpoints; node operators own
        # validator processes, keys and databases.
        for name in self.ports:
            self.start(name)
        return self

    def start(self, name):
        require(name not in self.nodes, "validator_already_connected")
        self.nodes[name] = self.ports[name]

    def stop(self, name, *, crash=False):
        require(not crash, "stop_validator_on_its_host")
        self.nodes.pop(name)

    def call(self, name, method, *args):
        if method == "history" and len(args) == 1:
            height, records = args[0], []
            while True:
                page = self.call(name, "history", height, HISTORY_PAGE)
                require(type(page) is list and len(page) <= HISTORY_PAGE, "invalid_validator_page")
                records.extend(page)
                if len(page) < HISTORY_PAGE:
                    return records
                latest = page[-1]["block"]["header"]["height"]
                require(latest == height + HISTORY_PAGE, "invalid_validator_page")
                height = latest

        claim = {
            "validator": name,
            "method": method,
            "challenge": str(uuid4()),
            "issued_ms": clock_ms(),
            "args_digest": payload_digest(args),
        }
        packet = {
            "claim": claim,
            "args": args,
            "signature": sign(self.sequencer, "validator-rpc/request", self.chain, claim),
        }
        conn = HTTPConnection("127.0.0.1", self.nodes[name], timeout=2.5)
        try:
            conn.request(
                "POST",
                "/validator",
                json.dumps(packet, allow_nan=False),
                {"Content-Type": "application/json"},
            )
            with conn.getresponse() as response:
                require(response.status == 200, "validator_rpc_refused")
                raw = response.read(RPC_BYTES + 1)
            require(len(raw) <= RPC_BYTES, "validator_reply_too_large")
            reply = read_json(raw)
            fields(reply, "claim value signature")
            binding, value = reply["claim"], reply["value"]
            verify(
                self.genesis["validators"][name],
                "validator-rpc/reply",
                self.chain,
                binding,
                reply["signature"],
            )
            fields(binding, "request ok value_digest")
            require(
                type(binding["ok"]) is bool
                and binding["request"] == digest(claim)
                and binding["value_digest"] == payload_digest(value),
                "validator_reply_mismatch",
            )
        except (OSError, HTTPException, KeyError, ValueError, TypeError, RecursionError):
            raise ValidatorUnavailable("validator_unavailable") from None
        finally:
            conn.close()
        require(binding["ok"], value)
        return value

    def collect(self, names, operation):
        values = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {name: pool.submit(operation, name) for name in names}
            for name, future in jobs.items():
                try:
                    values[name] = future.result()
                except ValidatorUnavailable:
                    continue
        return values

    def checked_tip(self, name):
        tip = self.call(name, "head")
        height, block_hash, when = tip
        if height:
            (record,) = self.call(name, "history", height - 1, 1)
            header = record["block"]["header"]
            verify_certificate(self.genesis, record["block"], record["votes"])
            require([header["height"], digest(header), header["time_ms"]] == tip, "invalid_certified_tip")
        else:
            require([0, self.chain, self.genesis["time_ms"]] == tip, "invalid_genesis_tip")
        return tip

    def ready(self):
        tips = self.collect(self.nodes, self.checked_tip)
        require(len(tips) >= QUORUM, "quorum_unavailable")
        latest = max(tips, key=lambda node: tips[node][0])
        target = tips[latest]

        # Fetch the missing range once; all replicas replay and check the same
        # certificates against their own local state.
        first = min(tip[0] for tip in tips.values())
        records = self.call(latest, "history", first) if first < target[0] else []

        def catch_up(name):
            for record in records[tips[name][0] - first :]:
                self.call(name, "commit", record["block"], record["votes"])
            head = self.call(name, "head") if tips[name][0] < target[0] else tips[name]
            require(head == target, "replica_tip_mismatch")
            return head

        current = self.collect(tips, catch_up)
        require(len(current) >= QUORUM, "quorum_unavailable")
        return current

    def synchronize(self):
        return next(iter(self.ready()))

    def finalize(self, transactions, now=None):
        current = self.ready()
        pending = self.collect(current, lambda name: self.call(name, "pending"))
        require(len(pending) >= QUORUM, "quorum_unavailable")
        locks = [block for block in pending.values() if block is not None]
        if locks:
            block = locks[0]
            require(all(other == block for other in locks), "conflicting_prepared_proposals")
            require(block["transactions"] == transactions, "recover_prepared_block_first")
        else:
            coordinator = next(iter(pending))
            timestamp = max(clock_ms() if now is None else now, current[coordinator][2] + 1)
            block = self.call(coordinator, "propose", transactions, timestamp)

        def prepare(name):
            try:
                return self.call(name, "prepare", block)
            except MarketRejected:
                return None

        votes = {name: vote for name, vote in self.collect(pending, prepare).items() if vote is not None}
        require(len(votes) >= QUORUM, "quorum_unavailable")
        verify_certificate(self.genesis, block, votes)
        committed = self.collect(current, lambda name: self.call(name, "commit", block, votes))
        # A valid certificate is already final. Require confirmation from
        # one durable store before reporting success. Remaining nodes catch
        # up from certified history at the next operation.
        require(bool(committed), "commit_outcome_unknown")
        return {"block": block, "votes": votes}


def read_validators(filename):
    nodes = read_json(filename.read_bytes())
    require(type(nodes) is dict and len(nodes) == 4, "invalid_validator_enrollments")
    keys, endpoints = {}, {}
    for identity, node in nodes.items():
        fields(node, "url public_key")
        keys[identity], endpoints[identity] = hex32(node["public_key"]), node["url"]
    require(len(set(keys.values())) == 4, "shared_validator_keys")
    return keys, endpoints
