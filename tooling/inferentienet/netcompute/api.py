"""The OpenAI-compatible gateway next to the live session, in the same portal.

``openai_audit`` is a profile of its own: one organisation's API with mandatory auditing,
credit reservation, provider payouts and encrypted replicas. It needs its own audit sink
and its own ledgers, so it does not share the live session's. This module starts it in
the same process and hands its page to the same portal, so that one command shows both:

* the live session: a synthetic job followed across the market and the audit ledger;
* the API: a request from an SDK or a coding tool, audited, proven and cleared.

They are two job paths in one portal, not one. Everything stays synthetic and local: the
gateway runs the secure mock runtime only, and the key printed at start is random and
valid for this process alone.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from contextlib import ExitStack, contextmanager

from ..confidential_audit import deploy, prover
from ..model import load_world
from ..onchain_market.chain import Network
from ..secure_runtime.cluster import ClusterState, cluster

ROWS = 8  # replicas that also hold request and result content need the eight-row circuit
GRANT = {
    "department": "onderzoek",
    "cost_center": "onderzoek-demo",
    "application": "netcompute-live",
    "subject": "synthetic-operator",
    "principal_type": "service",
    "purposes": {"demo": "chat"},
    "default_purpose": "demo",
    "classifications": ["intern"],
    "tiers": ["interactief"],
    "retention_s": 3600,
    "legal_basis": "synthetic-demo",
    "roles": ["inference", "organisation_admin"],
}


class Unavailable(RuntimeError):
    """The optional gateway dependencies are not installed."""


@contextmanager
def api_profile(directory, binary, artifact_dir, *, organisation="gemeenten", port=0, escrow=None, log=None):
    """Start the gateway. Yields ``(gateway, base_url, api_key)``; stops everything on exit."""
    try:
        from ..openai_audit.__main__ import maintenance
        from ..openai_audit.audit import MandatorySink
        from ..openai_audit.clearing import market_for_audit
        from ..openai_audit.gateway import Gateway, serve
        from ..openai_audit.identity import load_config
        from ..openai_audit.provider_clearing import ProviderClearing
        from ..openai_audit.replicas import BlobPublisher, blob_ledger
    except ImportError as error:
        raise Unavailable(
            "the API profile needs submissions/fairshare/openai-audit/requirements.txt installed"
        ) from error
    log = log or (lambda message: None)
    world = load_world()
    key = "ned_" + secrets.token_urlsafe(32)
    variable = "NETCOMPUTE_LIVE_PSEUDONYM_KEY"
    identity = load_config(
        {
            "organisation_id": organisation,
            "pseudonym_key_env": variable,
            "api_keys": [
                {"sha256": hashlib.sha256(key.encode()).hexdigest(), "grant": {**GRANT, "org": organisation}}
            ],
        },
        # A fresh pseudonym key for this process; nothing is read from the real environment.
        {variable: secrets.token_hex(32)},
    )
    options = {"blob_ledger": blob_ledger(ROWS)}
    if escrow is not None:
        options.update(credit_invoices=True, provider_payouts=True)
    directory.mkdir(mode=0o700, parents=True)
    log(f"Preparing the API profile (circuit n={ROWS}) ...")
    manifest = deploy.artifacts(binary, artifact_dir, "bls12-381", ROWS)
    genesis, keys, validators, signers = deploy.provision(
        world, [manifest], curve=manifest["curve"], **options
    )
    state = ClusterState.provision(directory / "runtime")
    stop = threading.Event()
    with ExitStack() as stack:
        (directory / "audit-chain").mkdir(mode=0o700)
        network = stack.enter_context(Network(directory / "audit-chain", world, genesis, validators))
        urls, runtimes = stack.enter_context(cluster(world, state))
        worker = stack.enter_context(prover.Worker(binary, artifact_dir))
        worker.call("load", circuit=manifest["circuit_id"], timeout_s=300)
        audits = deploy.install(
            state, world, directory / "audit", network, keys, signers, worker, manifest,
            sink_factory=MandatorySink,
        )  # fmt: skip
        gateway = Gateway(identity, runtimes[organisation], state, audits[organisation])
        gateway.replicas = BlobPublisher(gateway)
        if escrow is not None:
            (directory / "market").mkdir(mode=0o700)
            market_genesis, market_keys, market_validators = market_for_audit(
                world, genesis, None, provider_escrow=True
            )
            market = stack.enter_context(
                Network(directory / "market", world, market_genesis, market_validators)
            )
            ProviderClearing(gateway, market, market_keys, funding=escrow)
        gateway.sink.recover(organisation)
        base = stack.enter_context(serve(gateway, port))
        background = threading.Thread(
            target=maintenance, args=(gateway.audit, gateway, stop, threading.Event(), None), daemon=True
        )
        background.start()
        try:
            yield gateway, base, key
        finally:
            stop.set()
            background.join(timeout=30)
