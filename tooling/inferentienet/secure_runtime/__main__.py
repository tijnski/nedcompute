"""Secure four-organization runtime and operator commands."""

import argparse
import fcntl
import json
import os
import re
import tempfile
import threading
from pathlib import Path

from ..model import load_world
from ..post_quantum.signing import HYBRID_V1
from ..providers.config import ORGS, allocation_directory
from ..providers.journal import LiveJournal
from .cluster import ClusterState, cluster, negotiate
from .demo import demo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default=HYBRID_V1, choices=[HYBRID_V1])
    parser.add_argument("--state", type=Path, help="owner-only state directory outside the repository")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("demo", "provision", "checkpoint", "identity-status"):
        sub.add_parser(name)
    serve = sub.add_parser("serve")
    serve.add_argument("--execution-mode", choices=["mock", "live"], default="mock")
    serve.add_argument("--provider-config", type=Path)
    serve.add_argument("--organization")
    serve.add_argument("--credentials-dir", type=Path)
    serve.add_argument("--peer", action="append", default=[], metavar="ORG=URL")
    serve.add_argument("--peer-port", type=int, default=0)
    proof = sub.add_parser("proof")
    proof.add_argument("leaf", type=int)
    for name in ("rotate", "revoke"):
        cmd = sub.add_parser(name)
        cmd.add_argument("organization")
        cmd.add_argument("current_key_id")
    pending = sub.add_parser("execution-pending")
    pending.add_argument("organization", choices=ORGS)
    reconcile = sub.add_parser("execution-reconcile")
    reconcile.add_argument("organization", choices=ORGS)
    reconcile.add_argument("origin", choices=ORGS)
    reconcile.add_argument("attempt")
    reconcile.add_argument("reference")
    for name in ("live-pending", "live-reconcile"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--budget-state", type=Path, required=True)
        cmd.add_argument("organization", choices=ORGS)
        if name == "live-reconcile":
            cmd.add_argument("attempt")
            cmd.add_argument("charge_eur")
            cmd.add_argument("reference")
    args = parser.parse_args()
    if args.action in ("live-pending", "live-reconcile"):
        directory = allocation_directory(args.budget_state, "operator", args.organization)
        if not (directory / "greenpt-dispatch.sqlite").is_file():
            parser.error("existing GreenPT journal required")
        journal = LiveJournal(directory)
        if args.action == "live-pending":
            print(json.dumps(journal.pending(args.organization), indent=2))
        else:
            journal.reconcile(args.organization, args.attempt, args.charge_eur, args.reference)
        return
    negotiate(args.profile)
    if args.action == "demo":
        with tempfile.TemporaryDirectory(prefix="onegov-secure-") as path:
            print(json.dumps(demo(load_world(), Path(path) / "state"), indent=2))
        return
    if args.state is None:
        parser.error("--state is required")
    if args.action == "provision":
        ClusterState.provision(args.state)
        return
    state = ClusterState(args.state)
    if args.action == "execution-pending":
        print(json.dumps(state.registry.unresolved_executions(args.organization), indent=2))
    elif args.action == "execution-reconcile":
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", args.reference):
            parser.error("provide an opaque evidence reference")
        with os.fdopen(os.open(state.path / "cluster.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600),
                       "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("stop workers before reconciling an execution")
            state.registry.reconcile_execution(args.organization, args.origin, args.attempt, args.reference)
    elif args.action == "rotate":
        print(state.install(args.organization, previous=args.current_key_id))
    elif args.action == "revoke":
        state.registry.revoke(args.organization, args.current_key_id)
    elif args.action == "identity-status":
        print(json.dumps(state.registry.identity_status()))
    elif args.action in ("checkpoint", "proof"):
        audit = state.audit()
        bundle = audit.checkpoint()
        if args.action == "proof":
            print(json.dumps(audit.proof(args.leaf, bundle)))
        else:
            print(
                json.dumps(
                    {
                        "tree_size": bundle["checkpoint"]["size"],
                        "attestations": len(bundle["votes"]),
                    }
                )
            )
    elif args.action == "serve":
        try:
            peers = dict(value.split("=", 1) for value in args.peer)
        except ValueError:
            parser.error("--peer expects ORG=URL")
        if len(peers) != len(args.peer):
            parser.error("duplicate --peer")
        with cluster(
            load_world(),
            state,
            execution_mode=args.execution_mode,
            provider_config=args.provider_config,
            use_default_ports=True,
            organization=args.organization,
            credentials_dir=args.credentials_dir,
            peer_endpoints=peers or None,
            peer_port=args.peer_port,
        ) as (urls, _):
            print(json.dumps(urls), flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
