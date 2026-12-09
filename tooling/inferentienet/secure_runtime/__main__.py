"""Secure four-organization runtime and operator commands."""

import argparse
import json
import tempfile
import threading
from pathlib import Path

from ..model import load_world
from ..post_quantum.signing import HYBRID_V1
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
    proof = sub.add_parser("proof")
    proof.add_argument("leaf", type=int)
    for name in ("rotate", "revoke"):
        cmd = sub.add_parser(name)
        cmd.add_argument("organization")
        cmd.add_argument("current_key_id")
    args = parser.parse_args()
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
    if args.action == "rotate":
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
        with cluster(
            load_world(),
            state,
            execution_mode=args.execution_mode,
            provider_config=args.provider_config,
            use_default_ports=True,
        ) as (urls, _):
            print(json.dumps(urls), flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
