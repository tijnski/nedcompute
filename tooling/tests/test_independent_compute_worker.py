"""End-to-end tests for node-owned authorization and settlement."""

import copy
import json
import threading
from contextlib import ExitStack, contextmanager

import pytest
from test_compute_worker import identifier, worker

from inferentienet.compute_worker.node import Node, enroll, serve
from inferentienet.compute_worker.node_client import NodeClient
from inferentienet.compute_worker.profile import profile
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import NODE_VERSION
from inferentienet.onchain_market.protocol import MarketRejected, digest


@contextmanager
def enrolled_market(root, sites):
    world = load_world()
    workers = {site: worker(site) for site in sites}
    clients = {
        site: NodeClient(site, "http://127.0.0.1:1", enroll(root / site, backend, world))
        for site, backend in workers.items()
    }
    with profile(root / "controller", clients) as market, ExitStack() as stack:
        nodes = {}
        for site, client in clients.items():
            node = nodes[site] = Node(
                root / site, workers[site], world, market.genesis, digest(market.genesis)
            )
            listener = stack.enter_context(serve(node, 0))
            client.http.port = listener.server_port
            thread = threading.Thread(target=listener.serve_forever)
            thread.start()
            stack.callback(thread.join)
            stack.callback(listener.shutdown)
        yield market, clients, nodes


def dispatch(market):
    market.refresh_offers()
    job = identifier()
    market.reserve(job)
    market.operator.send(market.actor, "dispatch", {"job": job})
    return market.net.state()["jobs"][job]


def test_distinct_custody_and_two_node_market(tmp_path):
    with enrolled_market(tmp_path, ("min-rc1", "uvo-rc1")) as (market, clients, nodes):
        assert market.genesis["version"] == NODE_VERSION
        central = json.loads((tmp_path / "controller" / "market.json").read_text())
        for site in clients:
            assert (
                f"provider-{site}" not in market.operator.keys and f"provider-{site}" not in central["keys"]
            )
            assert all(
                (tmp_path / site / name).stat().st_mode & 0o777 == 0o600
                for name in ("ed.pem", "pq.pem", "provider.key")
            )
        assert nodes["min-rc1"].signer.public_key.key_id != nodes["uvo-rc1"].signer.public_key.key_id
        assert clients["min-rc1"].actor["key"] != clients["uvo-rc1"].actor["key"]
        with pytest.raises(MarketRejected, match="untrusted_worker_genesis"):
            site = "min-rc1"
            Node(tmp_path / site, nodes[site].worker, market.net.world, market.genesis, "0" * 64)

        market.refresh_offers()
        held = identifier()
        market.reserve(held)
        first = market.net.state()["jobs"][held]["site"]
        packets = []
        row = market.run(identifier(), lambda event, data: packets.append((event, data)))
        assert row["state"] == "SETTLED" and row["site"] != first and row["receipt_verified"]
        assert row["measurements"]["node_receipt_key_id"] == clients[row["site"]].public.key_id
        assert ("delta", {"text": "fixture output"}) in packets
        paid = market.net.state()["jobs"][row["request_id"]]
        assert paid["receipt"]["native_receipt"] == row["measurements"]["node_result_commitment"]
        market.operator.send(market.actor, "cancel", {"job": held})
        result = market.evidence()
        assert sum(result["balances"].values()) == result["issued"]


def test_node_checks_certified_dispatch_and_persists_replay_fence(tmp_path):
    with enrolled_market(tmp_path, ("min-rc1", "uvo-rc1")) as (market, clients, nodes):
        job = dispatch(market)
        site, job_id = job["site"], job["job"]
        other = next(key for key in nodes if key != site)
        node, client = nodes[site], clients[site]
        command = client.command("execute", job_id)
        with pytest.raises(ValueError):
            nodes[other].dispatch(command)
        with pytest.raises(MarketRejected, match="worker_dispatch_not_authorized"):
            nodes[other].dispatch(clients[other].command("execute", job_id))
        tampered = copy.deepcopy(command)
        tampered["snapshot"]["state"]["jobs"][job_id]["input"] = 1
        with pytest.raises(MarketRejected, match="worker_state_root_mismatch"):
            node.dispatch(tampered)
        undersigned = copy.deepcopy(command)
        certificate = undersigned["snapshot"]["certificate"]
        certificate["votes"] = dict(list(certificate["votes"].items())[:2])
        with pytest.raises(MarketRejected, match="invalid_quorum"):
            node.dispatch(undersigned)
        unsigned = {**command, "wire": ""}
        with pytest.raises(ValueError):
            node.dispatch(unsigned)
        assert not node.worker.adapter.calls
        authorized = node.dispatch(command)
        assert authorized == job
        restarted = Node(
            tmp_path / site, node.worker, market.net.world, market.genesis, digest(market.genesis)
        )
        with pytest.raises(MarketRejected, match="worker_duplicate_dispatch"):
            restarted.dispatch(command)
        # Dispatch after a process crash is fenced even though the adapter did
        # not record a completed response.
        assert restarted.status({"challenge": identifier()})["inventory"]["available_slots"] == 0
        with pytest.raises(MarketRejected, match="worker_completion_missing"):
            restarted.settle(client.command("settle", job_id))


def test_revocation_advances_node_watermark_and_prevents_rollback(tmp_path):
    with enrolled_market(tmp_path, ("min-rc1",)) as (market, clients, nodes):
        job = dispatch(market)
        node, client = nodes["min-rc1"], clients["min-rc1"]
        before = client.command("execute", job["job"])
        market.operator.send("admin-ministerie", "revoke", {"participant": "provider-min-rc1"})
        with pytest.raises(MarketRejected, match="worker_revoked_or_changed"):
            node.dispatch(client.command("execute", job["job"]))
        with pytest.raises(MarketRejected, match="worker_stale_or_conflicting_tip"):
            node.dispatch(before)
        assert not node.worker.adapter.calls
