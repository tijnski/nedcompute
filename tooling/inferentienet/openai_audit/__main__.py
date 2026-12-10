"""Start the synthetic one-organisation API on a fresh isolated demo generation."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import sys
import threading
from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

from ..confidential_audit import deploy, prover
from ..confidential_audit.demo import export
from ..model import load_world
from ..onchain_market.chain import Network
from ..onchain_market.protocol import MarketRejected
from ..secure_runtime.cluster import ClusterState, cluster, read_private
from .audit import MandatorySink
from .clearing import CreditClearing, market_for_audit
from .gateway import Gateway, serve
from .identity import load_config
from .protocol import pack
from .provider_clearing import ProviderClearing
from .replicas import BlobPublisher, blob_ledger


@contextmanager
def portal(runtime_url, gateway, port):
    path = Path(__file__).resolve().parents[3] / "submissions" / "fairshare" / "dashboard"
    sys.path.insert(0, str(path))
    try:
        from inference_view import InferenceView
        from server import make_handler

        handler = make_handler("runtime", runtime_url, inference=InferenceView(gateway))
        with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
            server.daemon_threads = False
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            worker.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}/gateway"
            finally:
                server.shutdown()
                worker.join()
    finally:
        sys.path.remove(str(path))


def sync_extensions(gateway):
    published = None
    for extension in (gateway.replicas, gateway.clearing):
        if extension is None:
            continue
        try:
            result = extension.sync()
            if isinstance(extension, BlobPublisher):
                published = result
        except (OSError, ValueError, sqlite3.Error) as error:
            reason = str(error) if isinstance(error, MarketRejected) else type(error).__name__
            extension.status = {**extension.status, "state": "retry_pending", "reason": reason}
    return published


def maintenance(audit, gateway, stop, reload_config, identity_file):
    while not stop.is_set():
        if reload_config.is_set():
            reload_config.clear()
            try:
                gateway.identity.reload(load_config(json.loads(read_private(identity_file)), os.environ))
            except (OSError, ValueError, TypeError, KeyError):
                print("Identity reload rejected", file=sys.stderr)
        # The existing pipeline stages and retries incomplete blocks and proof submissions.
        try:
            audit.pipeline.tick()
            sync_extensions(gateway)
            gateway.sink.prune(gateway.org)
        except (OSError, ValueError, sqlite3.Error):
            audit.pipeline.last_error = "maintenance_failed"
        stop.wait(1)


def run(args, stop, reload_config):
    identity = load_config(json.loads(read_private(args.identity)), os.environ)
    world = load_world()
    if identity.org not in world.network.organisations:
        raise ValueError("organisation_not_in_catalogue")
    options = {}
    if args.replicate_blobs:
        options["blob_ledger"] = blob_ledger(args.rows)
    if args.settle_to:
        if args.settle_to not in world.network.organisations or args.settle_to == identity.org:
            raise ValueError("invalid_clearing_organisation")
        options["credit_invoices"] = True
    if args.escrow_credits is not None:
        if args.escrow_credits < 1:
            raise ValueError("invalid_escrow_funding")
        options.update(credit_invoices=True, provider_payouts=True)
    args.state.mkdir(mode=0o700)
    binary = (
        prover.binary() if prover.BINARY_ENV in os.environ else prover.build_binary(args.state)
    )
    os.environ[prover.BINARY_ENV] = str(binary)
    artifacts = args.state / "artifacts"
    manifest = deploy.artifacts(binary, artifacts, "bls12-381", args.rows)
    genesis, keys, validators, signers = deploy.provision(
        world, [manifest], curve=manifest["curve"], **options
    )
    state = ClusterState.provision(args.state / "runtime")
    with (
        ExitStack() as extensions,
        Network(args.state, world, genesis, validators) as network,
        cluster(world, state) as (urls, runtimes),
        prover.Worker(binary, artifacts) as worker,
    ):
        worker.call("load", circuit=manifest["circuit_id"], timeout_s=300)
        audits = deploy.install(
            state,
            world,
            args.state / "audit",
            network,
            keys,
            signers,
            worker,
            manifest,
            sink_factory=MandatorySink,
        )
        gateway = Gateway(identity, runtimes[identity.org], state, audits[identity.org])
        if args.replicate_blobs:
            gateway.replicas = BlobPublisher(gateway)
        if args.settle_to or args.escrow_credits is not None:
            market_dir = args.state / "market"
            market_dir.mkdir(mode=0o700)
            market_genesis, market_keys, market_validators = market_for_audit(
                world,
                genesis,
                args.settle_to,
                provider_escrow=args.escrow_credits is not None,
            )
            market = extensions.enter_context(Network(market_dir, world, market_genesis, market_validators))
            if args.escrow_credits is not None:
                ProviderClearing(gateway, market, market_keys, funding=args.escrow_credits)
            else:
                gateway.clearing = CreditClearing(gateway.audit.pipeline, market, market_keys)
        gateway.sink.recover(identity.org)
        public = gateway.runtime.signer.public_key
        (args.state / "receipt-key.json").write_bytes(
            pack(
                {
                    "organisation": public.organisation,
                    "key_id": public.key_id,
                    "network": state.network,
                    "ed25519": public.ed25519.hex(),
                    "mldsa65": public.mldsa65.hex(),
                }
            )
        )
        with (
            serve(gateway, args.port) as base,
            portal(urls[identity.org], gateway, args.dashboard_port) as view,
        ):
            background = threading.Thread(
                target=maintenance,
                args=(gateway.audit, gateway, stop, reload_config, args.identity),
                daemon=True,
            )
            background.start()
            print(json.dumps({"api": base + "/v1", "dashboard": view, "profile": "secure_mock"}), flush=True)
            stop.wait()
        background.join()
        result = gateway.audit.pipeline.drain()
        if result["error"] is None:
            for _ in range(64):
                if sync_extensions(gateway) is None:
                    break
        (args.state / "public-proof-evidence.json").write_bytes(pack(export(world, network)))
        if gateway.clearing:
            market = gateway.clearing.market
            history = market.call(market.synchronize(), "history", 0)
            (args.state / "public-credit-evidence.json").write_bytes(
                pack(
                    {
                        "genesis": market.genesis,
                        "chain": history,
                    }
                )
            )
        failed_extension = any(
            item and item.status["state"] == "retry_pending" for item in (gateway.replicas, gateway.clearing)
        )
        return 1 if result["error"] is not None or gateway.audit.pipeline.pending() or failed_extension else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identity", type=Path, required=True, help="organisation-owned mode-0600 JSON file")
    parser.add_argument("--state", type=Path, required=True, help="new private directory for this generation")
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--dashboard-port", type=int, default=8089)
    parser.add_argument("--rows", type=int, choices=(8, 64), default=8)
    parser.add_argument("--replicate-blobs", action="store_true", help="replicate encrypted MVIA evidence")
    settlement = parser.add_mutually_exclusive_group()
    settlement.add_argument(
        "--settle-to", help="approve synthetic cohort disclosure and clear to this organisation"
    )
    settlement.add_argument(
        "--escrow-credits", type=int, help="fund private request holds and provider payouts"
    )
    args = parser.parse_args()
    stop = threading.Event()
    reload_config = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    signal.signal(signal.SIGHUP, lambda *_: reload_config.set())
    try:
        return run(args, stop, reload_config)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print("Gateway startup or shutdown failed (" + type(error).__name__ + ")", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
