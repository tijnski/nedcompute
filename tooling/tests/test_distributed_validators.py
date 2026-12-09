"""Private validator RPC, quorum loss and durable restart tests."""

import json
import threading
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_compute_worker import worker

from inferentienet.compute_worker.node import enroll as enroll_worker
from inferentienet.compute_worker.node_client import NodeClient
from inferentienet.compute_worker.profile import profile
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import DISTRIBUTED_VERSION, audit_chain, clock_ms
from inferentienet.onchain_market.demo import provision
from inferentienet.onchain_market.protocol import MarketRejected, digest, sign
from inferentienet.onchain_market.remote_network import RemoteNetwork
from inferentienet.onchain_market.validator_node import ValidatorNode, enroll, payload_digest, serve


def credentials(root):
    world = load_world()
    public = {org: enroll(root / org, org)["public_key"] for org in world.network.organisations}
    genesis, _, private = provision(world, validator_roster=public)
    assert private == {}
    sequencer = Ed25519PrivateKey.generate()
    genesis.update(
        version=DISTRIBUTED_VERSION, validator_sequencer=sequencer.public_key().public_bytes_raw().hex()
    )
    return world, genesis, sequencer


@contextmanager
def online(node, port=0):
    with serve(node, port) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def test_remote_quorum_survives_one_outage_and_catches_up_after_restart(tmp_path):
    world, genesis, sequencer = credentials(tmp_path)
    names = list(genesis["validators"])

    def node(name):
        return ValidatorNode(tmp_path / name, name, genesis, digest(genesis))

    with ExitStack() as stack:
        services = {name: stack.enter_context(ExitStack()) for name in names}
        ports = {name: services[name].enter_context(online(node(name))) for name in names}
        endpoints = {name: f"http://127.0.0.1:{port}" for name, port in ports.items()}
        with RemoteNetwork(world, genesis, endpoints, sequencer) as network:
            assert len(network.finalize([])["votes"]) == 4
            services[names[0]].close()
            assert len(network.finalize([])["votes"]) == 3
            services[names[1]].close()
            with pytest.raises(MarketRejected, match="quorum_unavailable"):
                network.finalize([])
            services[names[0]].enter_context(online(node(names[0]), ports[names[0]]))
            assert len(network.finalize([])["votes"]) == 3
            services[names[1]].enter_context(online(node(names[1]), ports[names[1]]))
            network.synchronize()
            records = network.call(names[1], "history", 0)
            head, state = audit_chain(world, genesis, records, digest(genesis))
            assert head[0] == 3 and state == network.state()


def test_rpc_authentication_and_vote_lock_survive_restart(tmp_path):
    _, genesis, sequencer = credentials(tmp_path)
    identity = next(iter(genesis["validators"]))
    directory = tmp_path / identity
    node = ValidatorNode(directory, identity, genesis, digest(genesis))
    nonce = str(uuid4())

    def packet(method, args, *, key=sequencer):
        claim = {
            "validator": identity,
            "method": method,
            "challenge": nonce,
            "issued_ms": clock_ms(),
            "args_digest": payload_digest(args),
        }
        return {
            "claim": claim,
            "args": args,
            "signature": sign(key, "validator-rpc/request", digest(genesis), claim),
        }

    with pytest.raises(MarketRejected, match="invalid_signature"):
        node.call(packet("state", [], key=Ed25519PrivateKey.generate()))
    altered = packet("history", [0, 1])
    altered["args"][0] = 1
    with pytest.raises(MarketRejected, match="validator_request_mismatch"):
        node.call(altered)

    now = max(clock_ms(), genesis["time_ms"] + 1)
    first = node.call(packet("propose", [[], now]))["value"]
    second = node.call(packet("propose", [[], now + 1]))["value"]
    initial_vote = node.call(packet("prepare", [first]))
    assert initial_vote["claim"]["ok"]
    restarted = ValidatorNode(directory, identity, genesis, digest(genesis))
    assert restarted.call(packet("prepare", [first]))["value"] == initial_vote["value"]
    conflict = restarted.call(packet("prepare", [second]))
    assert not conflict["claim"]["ok"] and conflict["value"] == "already_voted_for_different_block"
    with pytest.raises(MarketRejected, match="untrusted_validator_genesis"):
        ValidatorNode(directory, identity, genesis, "0" * 64)


def test_distributed_bootstrap_never_creates_controller_vote_keys(tmp_path):
    world, genesis, _ = credentials(tmp_path)
    site = "min-rc1"
    public = enroll_worker(tmp_path / "worker", worker(site), world)
    node = NodeClient(site, "http://127.0.0.1:21436", public)
    roster = genesis["validators"]
    urls = {name: f"http://127.0.0.1:{21500 + i}" for i, name in enumerate(roster)}
    directory = tmp_path / "controller"
    with profile(directory, {site: node}, validator_configuration=(roster, urls), prepare=True) as pinned:
        assert pinned["validators"] == roster and pinned["version"] == DISTRIBUTED_VERSION
        assert pinned["validator_sequencer"] not in roster.values()
    local = json.loads((directory / "market.json").read_text())
    assert local["validators"] == {} and not list(directory.glob("*.db"))
    assert not list(directory.glob("**/vote.key"))


def test_benchmark_release_finalizes_a_hold_that_expired_before_cancel():
    from unittest.mock import Mock

    from inferentienet.compute_worker.demo import release_hold

    market = Mock()
    market.operator.send.side_effect = MarketRejected("invalid_cancel_state")
    market.net.state.return_value = {"jobs": {"held": {"state": "EXPIRED"}}}
    release_hold(market, "held")
    market.net.finalize.assert_called_once_with([])


def test_worker_observation_tolerates_bounded_host_clock_skew():
    from inferentienet.compute_worker.profile import current_observation

    row = {"worker_id": "min-rc1", "observed_ms": 10_400, "expires_ms": 25_400}
    assert current_observation(row, "min-rc1", 10_000)
    assert not current_observation(row, "min-rc1", 8000)
    assert not current_observation(row, "min-rc1", 25_400)
    assert not current_observation({**row, "expires_ms": 25_401}, "min-rc1", 10_000)
