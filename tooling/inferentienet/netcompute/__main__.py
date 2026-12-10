"""Start the NetCompute live profile: one portal, one job path, two ledgers.

    python -m inferentienet.netcompute

Opens a loopback portal on which a visitor submits a synthetic compute job and follows
it through routing, market reservation, execution, receipt, settlement, audit
registration, zero-knowledge proof and finalization, next to an explorer of both
ledgers. Everything is synthetic and local: mock inference, fictional credits, a
development trusted setup. Needs Go on PATH to build the pinned prover.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import tempfile
import threading
import time
import webbrowser
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path

from ..catalog import DATA_DIR
from ..confidential_audit import prover
from .api import api_profile
from .auction import auction_profile
from .session import LiveSession


def serve(
    session,
    port=0,
    organisation="gemeenten",
    gateway=None,
    auction=None,
    security_evidence=None,
    hidden=(),
    home=(),
    hidden_pages=(),
    wording=(),
):
    """Mount the session on the existing portal. Returns the server and its URL.

    The network pages of the portal read the live snapshot of one organisation's gateway
    of this same session, so routing, capacity and the job path describe one system. With
    ``gateway``, the inference-audit page of the OpenAI-compatible API is mounted as well.
    With ``auction``, the public page of the block-driven market is mounted too. With
    ``security_evidence``, a directory of recorded cryptographic test evidence, the portal
    shows that evidence after recomputing the hashes its manifests list; evidence that does
    not match is refused and shown as refused. ``hidden`` names sections of the portal's
    pages that this deployment leaves out, ``hidden_pages`` pages it leaves out of the menu,
    and ``home`` sections of other pages that it shows on the home page instead.
    ``wording`` is the deployment's own wording of the pages: pairs of plain text, each
    phrase replaced by the one given for it.
    """
    dashboard = DATA_DIR.parent / "submissions" / "fairshare" / "dashboard"
    sys.path.insert(0, str(dashboard))
    from server import make_handler, runtime_endpoint  # noqa: I001

    inference = None
    if gateway is not None:
        from inference_view import InferenceView

        inference = InferenceView(gateway)
    extra = {}
    if auction is not None:
        from auction_view import AuctionView

        extra["auction"] = AuctionView(auction)
    security = None
    if security_evidence is not None:
        from security_view import InvalidSecurityEvidence, load_security_evidence

        try:
            security = load_security_evidence(security_evidence)
        except InvalidSecurityEvidence as refusal:
            security = {"source": "recorded_local_evidence", "error": str(refusal)}
    handler = make_handler(
        "runtime",
        runtime_endpoint(session.urls[organisation]),
        security=security,
        live=session,
        inference=inference,
        hidden=hidden,
        home=home,
        hidden_pages=hidden_pages,
        wording=wording,
        **extra,
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    return server, f"http://127.0.0.1:{server.server_port}"


def walkthrough(session, log, timeout=120):
    """Submit one job of each path and report where each step is anchored. True when both finish."""
    requests = (
        {"organisation": "gemeenten", "class": "openbaar", "tier": "interactief", "task": "chat"},
        {"organisation": "provincie", "class": "vertrouwelijk", "tier": "interactief", "task": "samenvatten"},
    )
    handles = []
    for request in requests:
        status, body = session.submit(request)
        if status != 202:
            log(f"submit refused: {status} {body}")
            return False
        handles.append(body["handle"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and any(session.job(h)["state"] == "running" for h in handles):
        time.sleep(0.1)
    ok = True
    for handle in handles:
        view = session.job(handle)
        ok &= view["state"] == "completed"
        log(f"{handle}  {view['organisation']} / {view['class']} / {view['task']}  ->  {view['state']}")
        for step in view["steps"]:
            anchor = step["ledger"]
            where = f"  [{anchor['chain']} ledger, block {anchor['height']}]" if anchor else ""
            facts = ", ".join(f"{key}={value}" for key, value in step["facts"].items())
            log(f"    {step['id']:<13}{step['status']:<8}{where}  {facts}")
    state = session.state()
    log("chains: " + ", ".join(f"{name} height {row['height']}" for name, row in state["chains"].items()))
    return ok


def cloud_options(args, log):
    """The EU cloud provider's options from the command line, or None. The key is never logged."""
    if not args.greenpt_config:
        return None
    from ..secure_runtime.cluster import read_private

    try:
        key = read_private(args.greenpt_key_file).decode("ascii").strip()
        if not key:
            raise ValueError("empty key")
    except (OSError, ValueError):
        log("GreenPT EU not configured: the key file is missing, empty or not private.")
        return None
    return {"config": args.greenpt_config, "key": key, "state": args.greenpt_state_dir}


def write_api_key(path, key):
    """Atomically hand a session key to a local UI without putting it in logs."""
    path = Path(path).absolute()
    descriptor, temporary = tempfile.mkstemp(prefix=".nedcompute-key-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as output:
            output.write(key + "\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--curve", default="bls12-381", choices=["bls12-381", "bn254"])
    parser.add_argument("--rows", type=int, default=64, help="batch capacity of the circuit")
    parser.add_argument("--artifacts", type=Path, help="reuse a directory of development setup artifacts")
    parser.add_argument("--port", type=int, default=0, help="loopback port (default: any free port)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the portal in a browser")
    parser.add_argument(
        "--selftest", action="store_true", help="run one job of each path, print its timeline and exit"
    )
    parser.add_argument(
        "--api",
        action="store_true",
        help="also start the OpenAI-compatible gateway with mandatory auditing and show it in the portal",
    )
    parser.add_argument("--api-port", type=int, default=8088, help="loopback port of the API (default 8088)")
    parser.add_argument(
        "--auction-real-answers-only",
        action="store_true",
        help="with --demo-engines: when no engine answers, the request is refused instead of simulated",
    )
    parser.add_argument(
        "--api-auction-models-only",
        action="store_true",
        help="with --api and --auction: the API's model list holds the auction's models only",
    )
    parser.add_argument(
        "--api-credits",
        type=int,
        default=1000,
        help="fictional credits the organisation puts in escrow for API requests; 0 runs without clearing",
    )
    parser.add_argument(
        "--api-key-file",
        type=Path,
        help="write the API key atomically to a private 0600 file instead of printing it",
    )
    parser.add_argument(
        "--auction",
        action="store_true",
        help="also start the block-driven market: a block every 500 ms, one API model per priority",
    )
    parser.add_argument(
        "--auction-budget",
        type=int,
        help="credit limit of the auction's synthetic employee per budget period (default 2000)",
    )
    parser.add_argument(
        "--demo-engines",
        type=Path,
        help="private file of demonstration engines that write the answers of the auction's requests",
    )
    parser.add_argument(
        "--public-portal",
        action="store_true",
        help="omit private inference-administration routes from the public demo portal",
    )
    parser.add_argument(
        "--greenpt-config",
        type=Path,
        help="private provider file (fixed budgets, verified assurances) to configure GreenPT EU"
        " in the gateways; needs --greenpt-key-file and --greenpt-state-dir",
    )
    parser.add_argument("--greenpt-key-file", type=Path, help="private file with the GreenPT API key")
    parser.add_argument("--greenpt-state-dir", type=Path, help="private directory for the budget journal")
    parser.add_argument(
        "--greenpt-check",
        action="store_true",
        help="after start, send the one fixed synthetic question to GreenPT EU and log the outcome",
    )
    parser.add_argument(
        "--hide-page",
        action="append",
        default=[],
        metavar="PATH",
        help="leave a page out of the portal's menu (repeatable), e.g. /routering; it stays reachable",
    )
    parser.add_argument(
        "--wording",
        type=Path,
        metavar="FILE",
        help="this deployment's own wording of the portal: a JSON list of [phrase, replacement] pairs",
    )
    parser.add_argument(
        "--home-section",
        action="append",
        default=[],
        metavar="ID",
        help="move a section of another page of the portal to its home page (repeatable), e.g. security",
    )
    parser.add_argument(
        "--hide-section",
        action="append",
        default=[],
        metavar="ID",
        help="leave a section of the portal's page out, by its id (repeatable), e.g. network",
    )
    parser.add_argument(
        "--security-evidence-dir",
        type=Path,
        help="directory of recorded cryptographic test evidence for the portal's security page"
        " (see tooling/scripts/record_security_evidence.py)",
    )
    args = parser.parse_args()
    if args.api_key_file and not args.api:
        parser.error("--api-key-file requires --api")
    if args.demo_engines and not args.auction:
        parser.error("--demo-engines requires --auction")
    greenpt = (args.greenpt_config, args.greenpt_key_file, args.greenpt_state_dir)
    if any(greenpt) and not all(greenpt):
        parser.error("--greenpt-config, --greenpt-key-file and --greenpt-state-dir go together")
    if args.greenpt_check and not all(greenpt):
        parser.error("--greenpt-check requires the GreenPT options")
    # Read before anything starts, so a wrong file stops the launch.
    wording = ()
    if args.wording is not None:
        sys.path.insert(0, str(DATA_DIR.parent / "submissions" / "fairshare" / "dashboard"))
        from server import load_wording

        try:
            wording = load_wording(args.wording)
        except ValueError as refusal:
            parser.error(f"--wording: {refusal}")

    def log(text):
        print(text, file=sys.stderr, flush=True)

    # A terminated launcher still stops its validators and removes its scratch directory.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with tempfile.TemporaryDirectory(prefix="netcompute-live-") as scratch:
        scratch = Path(scratch)
        binary = Path(os.environ.get(prover.BINARY_ENV) or prover.build_binary(scratch))
        artifacts = args.artifacts or scratch / "artifacts"
        with (
            ExitStack() as stack,
            LiveSession(
                scratch / "run",
                binary,
                artifacts,
                curve=args.curve,
                rows=args.rows,
                log=log,
                cloud=cloud_options(args, log),
            ) as session,
        ):
            if args.greenpt_check and session.cloud:
                # Counts and timing only; neither the question nor the answer is logged.
                log(f"GreenPT EU check: {session.cloud_check()}")
            if args.selftest:
                if not walkthrough(session, log):
                    raise SystemExit("NetCompute live selftest failed")
                log("NetCompute live selftest passed: both job paths finished with a verified proof.")
                return
            gateway = auction = None
            if args.auction:
                auction = stack.enter_context(
                    auction_profile(
                        scratch / "auction",
                        engines=args.demo_engines,
                        budget=args.auction_budget,
                        log=log,
                        real_only=args.auction_real_answers_only,
                    )
                )
                log("Block-driven market: see /veiling in the portal.")
            if args.api:
                gateway, base, key = stack.enter_context(
                    api_profile(
                        scratch / "api", binary, artifacts, port=args.api_port, log=log,
                        escrow=args.api_credits or None, auction=auction,
                        auction_only=args.api_auction_models_only,
                    )
                )  # fmt: skip
                log(f"OpenAI-compatible API: {base}/v1")
                if not args.public_portal:
                    log("  Inference audit: see /gateway in the private portal.")
                if args.api_key_file:
                    write_api_key(args.api_key_file, key)
                    log("  API key written to the configured private file.")
                else:
                    # A random key of this process only, for an interactive SDK/tool demo.
                    log(f"  API key for this session: {key}")
            server, url = serve(
                session,
                args.port,
                gateway=None if args.public_portal else gateway,
                auction=auction,
                security_evidence=args.security_evidence_dir,
                hidden=args.hide_section,
                home=args.home_section,
                hidden_pages=args.hide_page,
                wording=wording,
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            log(f"NetCompute live demo: {url}/demo   (explorer: {url}/verkenner)")
            log("Synthetic data, mock inference, development trusted setup. Press Ctrl-C to stop.")
            if not args.no_browser:
                webbrowser.open(url + "/demo")
            try:
                while thread.is_alive():
                    thread.join(0.5)
            except KeyboardInterrupt:
                log("Stopping ...")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    main()
