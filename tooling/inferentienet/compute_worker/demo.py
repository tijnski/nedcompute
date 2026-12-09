"""Run a private physical compute demonstration or independently replay an export."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

from ..model import load_world
from ..onchain_market.chain import audit_chain
from ..onchain_market.protocol import MarketRejected, digest, fields, read_json, require
from ..onchain_market.remote_network import read_validators
from .adapters import LocalHTTP, Ollama, OpenAIEngine
from .gateway import MESSAGES, OUTPUT
from .node_client import NodeClient
from .profile import profile
from .worker import Worker


def load_workers(filename):
    workers = {}
    for site, settings in json.loads(filename.read_text()).items():
        settings = dict(settings)
        key_env = settings.pop("key_env", None)
        transport = LocalHTTP(settings.pop("url"), os.environ[key_env] if key_env else None)
        engine = settings.pop("runtime")
        adapter = Ollama(transport) if engine == "ollama" else OpenAIEngine(transport, engine)
        workers[site] = Worker(site, adapter, **settings)
    return workers


def load_nodes(filename):
    nodes = {}
    for site, settings in read_json(filename.read_bytes()).items():
        fields(settings, "url enrollment")
        nodes[site] = NodeClient(site, settings["url"], settings["enrollment"])
    return nodes


def direct(worker):
    started = time.monotonic()
    first = None
    usage = None
    for frame in worker.adapter.stream(worker.model, MESSAGES, OUTPUT, 30, worker.context):
        if first is None and frame.text:
            first = (time.monotonic() - started) * 1000
        if frame.terminal:
            usage = frame.usage
    require(usage is not None, "benchmark_missing_real_usage")
    elapsed = (time.monotonic() - started) * 1000
    return {"ttft_ms": first, "elapsed_ms": elapsed, "input_tokens": usage[0], "output_tokens": usage[1]}


def dashboard(market):
    from http.server import ThreadingHTTPServer

    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "submissions/fairshare/dashboard"))
    import server

    token = os.environ.get("NETCOMPUTE_DEMO_TOKEN", "")
    require(len(token) >= 32 and token.isascii(), "set_NETCOMPUTE_DEMO_TOKEN")
    handler = server.make_handler(
        "runtime", market.urls["gemeenten"] + "/demo/v1/snapshot", compute=market, compute_token=token
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http:
        http.daemon_threads = False
        print(f"http://127.0.0.1:{http.server_port}/rekeninfrastructuur", flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass


def release_hold(market, identifier):
    try:
        market.operator.send(market.actor, "cancel", {"job": identifier})
    except MarketRejected as error:
        if str(error) != "invalid_cancel_state":
            raise
        # The market applies expiry before each transaction. If a valid
        # benchmark hold expired during execution, commit that expiry.
        market.net.finalize([])
        require(market.net.state()["jobs"][identifier]["state"] == "EXPIRED", "benchmark_release_failed")


def evidence_run(market, args):
    rows = []
    measurements = {}
    for site, worker in market.workers.items():
        direct_samples, mediated = [], []
        for _ in range(args.samples):
            if not isinstance(worker, NodeClient):
                direct_samples.append(direct(worker))
            # Reserve other sites for this sample only. The signed offers are
            # short-lived and can expire before a slow distributed benchmark ends.
            holds = []
            try:
                while True:
                    market.refresh_offers()
                    identifier = str(uuid.uuid4())
                    market.reserve(identifier)
                    hold = market.net.state()["jobs"][identifier]
                    require(hold["state"] == "RESERVED", "benchmark_site_unavailable")
                    if hold["site"] == site:
                        release_hold(market, identifier)
                        break
                    holds.append(identifier)
                    require(len(holds) < len(market.workers), "benchmark_site_unavailable")
                stream = []

                def emit(event, data, stream=stream):
                    if event == "delta":
                        stream.append(data["text"])
                    elif event == "job":
                        print(f"{data['request_id']} {data['site']} {data['state']}", flush=True)

                row = market.run(str(uuid.uuid4()), emit)
                require(
                    row["state"] == "SETTLED" and row["site"] == site and bool(stream), "live_market_failed"
                )
                rows.append(row)
                mediated.append(row["timings_ms"]["secure_execution_and_receipt"])
            finally:
                for identifier in holds:
                    release_hold(market, identifier)
        measurements[site] = {
            "direct_samples": direct_samples,
            "mediated_samples_ms": mediated,
            "median_direct_ms": statistics.median(sample["elapsed_ms"] for sample in direct_samples)
            if direct_samples
            else None,
            "median_mediated_execution_ms": statistics.median(mediated),
        }
    return {**market.evidence(), "jobs": rows, "benchmark": measurements}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    configuration = parser.add_mutually_exclusive_group()
    configuration.add_argument("--nodes", type=Path, help="Public enrollments and loopback worker URLs.")
    configuration.add_argument("--workers", type=Path, help="Legacy in-process worker configuration.")
    parser.add_argument(
        "--prepare", type=Path, help="Write public genesis for enrollment after provisioning."
    )
    parser.add_argument(
        "--in-process", action="store_true", help="Explicitly allow legacy controller-owned workers."
    )
    parser.add_argument("--validators", type=Path, help="Four public enrollments and private forwarded URLs.")
    parser.add_argument("--state", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--samples", type=int, default=3, choices=range(1, 11))
    parser.add_argument("--dashboard", action="store_true")
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--genesis")
    args = parser.parse_args()
    if args.verify:
        require(args.genesis, "trusted_genesis_required")
        report = json.loads(args.verify.read_text())
        head, state = audit_chain(load_world(), report["genesis"], report["history"], args.genesis)
        require(
            state["issued"] == report["issued"] and state["balances"] == report["balances"],
            "balance_mismatch",
        )
        print(f"Verified height {head[0]} and {state['issued']} credits")
        return
    if not args.state or not (args.nodes or args.workers and args.in_process):
        parser.error("--state and --nodes are required, or explicitly opt in with --workers and --in-process")
    if args.prepare and (not args.nodes or args.dashboard or args.output):
        parser.error("--prepare needs --nodes and runs separately from the dashboard or benchmark")
    if not (args.output or args.dashboard or args.prepare):
        parser.error("select --prepare, --output or --dashboard")
    workers = load_nodes(args.nodes) if args.nodes else load_workers(args.workers)
    if args.validators and not args.nodes:
        parser.error("--validators requires --nodes")
    validators = read_validators(args.validators) if args.validators else None
    if args.prepare:
        with profile(args.state, workers, validator_configuration=validators, prepare=True) as genesis:
            with args.prepare.open("x") as stream:
                json.dump(genesis, stream, indent=2)
            print(digest(genesis))
        return
    with profile(args.state, workers, validator_configuration=validators) as market:
        if args.output:
            result = evidence_run(market, args)
            with args.output.open("x") as stream:
                json.dump(result, stream, indent=2, allow_nan=False)
        if args.dashboard:
            dashboard(market)


if __name__ == "__main__":
    main()
