"""Wire the confidential-audit profile onto an existing secure runtime and quorum log."""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import HTTPServer
from pathlib import Path
from threading import Thread

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..httpjson import JSONHandler
from ..onchain_market.chain import clock_ms
from ..onchain_market.protocol import world_commitment
from ..post_quantum.signing import HybridSigner
from . import fieldhash as fh
from . import ledger, prover
from .journal import Registrar
from .outbox import AuditSink, Intake
from .pipeline import LedgerClient, Pipeline
from .profile import MAX_RETENTION_S, MIN_COHORT, TARIFF_ROWS, policy_document
from .replica import blob_size
from .service import HEADERS, AuditService, provision_grants
from .vault import EvidenceVault

DEV_SETUP = "dev-local-single-party"


def artifacts(binary, directory, curve, rows, tariff_rows=TARIFF_ROWS, label=None):
    """Load a circuit manifest, running the labelled development setup when it is missing.

    The setup is circuit-specific and happens here, never on a request path. ``label``
    names a further setup of the same circuit shape; it is a name, not provenance.
    """
    name = fh.circuit_id(curve, rows, tariff_rows, label)
    manifest = Path(directory) / name / "manifest.json"
    if not manifest.is_file():
        Path(directory).mkdir(mode=0o700, parents=True, exist_ok=True)
        prover.run_tool(
            binary, "setup", "--curve", curve, "--rows", str(rows), "--tariff", str(tariff_rows),
            "--dir", str(directory), *(("--label", label) if label else ()),
        )  # fmt: skip
    return json.loads(manifest.read_text())


def circuit_spec(manifest, *, setup=DEV_SETUP, active_from_ms=0):
    """The governed registry entry: key, digests, curve, setup provenance and activation."""
    return {
        "curve": manifest["curve"],
        "scheme": manifest["scheme"],
        "rows": manifest["rows"],
        "tariff_rows": manifest["tariff_rows"],
        "vk": manifest["vk"],
        "vk_sha256": manifest["vk_sha256"],
        "cs_sha256": manifest["cs_sha256"],
        "setup": setup,
        "active_from_ms": active_from_ms,
    }


def blob_ledger(manifest, retention_s=MAX_RETENTION_S):
    """The genesis option that enables encrypted replicas at the validators for this circuit size."""
    return {"size": blob_size(manifest["rows"]), "retention_ms": retention_s * 1000}


def provision(world, manifests, *, curve, min_cohort=MIN_COHORT, **genesis_options):
    """Genesis of an audit ledger: validators, role keys, governed circuits and policy."""
    orgs = list(world.network.organisations)
    validators = {org: Ed25519PrivateKey.generate() for org in orgs}
    keys, actors, signers = {}, {}, {}
    for org in orgs:
        # The registrar's hybrid attestation identity is separate from the gateway's receipt key.
        signers[org] = HybridSigner.generate(org)
        for role in ledger.ROLES:
            name = f"{role}-{org}"
            keys[name] = Ed25519PrivateKey.generate()
            actors[name] = {"role": role, "org": org, "key": keys[name].public_key().public_bytes_raw().hex()}
        public = signers[org].public_key
        actors[f"registrar-{org}"]["attest_key"] = {
            "ed25519": public.ed25519.hex(),
            "mldsa65": public.mldsa65.hex(),
        }
    genesis = {
        "version": ledger.VERSION,
        "time_ms": clock_ms(),
        "world": world_commitment(world),
        "validators": {name: key.public_key().public_bytes_raw().hex() for name, key in validators.items()},
        "actors": actors,
        "policy": policy_document(world),
        "min_cohort": min_cohort,
        "streams": dict.fromkeys(orgs, curve),
        "circuits": {manifest["circuit_id"]: circuit_spec(manifest) for manifest in manifests},
        **genesis_options,
    }
    return genesis, keys, validators, signers


@dataclass
class OrgAudit:
    org: str
    vault: EvidenceVault
    registrar: Registrar
    intake: Intake
    pipeline: Pipeline
    service: AuditService
    tokens: dict


def generation_start(directory, now):
    """First persistence time of this runtime generation. The native ledger is purged as a whole."""
    marker = Path(directory) / "generation.json"
    try:
        with os.fdopen(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as target:
            json.dump({"started_at": now}, target)
    except FileExistsError:
        pass
    return json.loads(marker.read_text())["started_at"]


def install(
    state,
    world,
    directory,
    network,
    keys,
    signers,
    worker,
    manifest,
    *,
    clock=None,
    orgs=None,
    content=None,
    retention_s=None,
    sink_factory=AuditSink,
    **options,
):
    """Attach one audit pipeline per organisation to the runtime registry and the audit ledger."""
    clock = clock or (lambda: int(time.time()))
    directory = Path(directory)
    directory.mkdir(mode=0o700, exist_ok=True)
    started = generation_start(directory, clock())
    client = LedgerClient(network, keys)
    result, intakes = {}, []
    # The tariff in force is the governed one, which may have replaced the genesis tariff.
    policy = client.state()["policy"]
    for org in orgs or list(world.network.organisations):
        home = directory / org
        home.mkdir(mode=0o700, exist_ok=True)
        vault = EvidenceVault(home / "vault", clock=clock, bucket_s=options.get("bucket_s", 3600))
        registrar = Registrar(
            home,
            org=org,
            registry=state.registry,
            world=world,
            vault=vault,
            chain=client.chain,
            curve=manifest["curve"],
            rows=manifest["rows"],
            policy=policy,
            clock=clock,
            **({"retention_s": retention_s} if retention_s else {}),
            **{key: options[key] for key in ("abandon_after_s", "max_batch_delay_s", "proof_margin_s",
                                             "authorize_adjustment") if key in options},
        )  # fmt: skip
        intake = Intake(org=org, vault=vault, clock=clock, content=(content or {}).get(org))
        intakes.append(intake)
        result[org] = [vault, registrar, intake]
    sink = sink_factory(state.registry, intakes)
    for org, (vault, registrar, intake) in result.items():
        pipeline = Pipeline(
            org=org,
            registrar=registrar,
            sink=sink,
            vault=vault,
            ledger=client,
            worker=worker,
            signer=signers[org],
            circuit=manifest["circuit_id"],
            tariff_rows=manifest["tariff_rows"],
            generation_started_at=started,
            **{
                key: options[key]
                for key in ("max_unproven", "gate_ttl_s", "generation_limit_s", "cadence_s")
                if key in options
            },
            # A profile that installs its own sink publishes its own replicas, with what that
            # sink retains. The pipeline then leaves the chain's blob transactions to it.
            replicate=options.get("replicate", sink_factory is AuditSink),
        )
        intake.unavailable = pipeline.unavailable
        pipeline.refresh_gate()
        tokens, grants = provision_grants()
        service = AuditService(
            org=org,
            registrar=registrar,
            pipeline=pipeline,
            vault=vault,
            registry=state.registry,
            grants=grants,
        )
        result[org] = OrgAudit(org, vault, registrar, intake, pipeline, service, tokens)
    return result


@contextmanager
def serve(service):
    """Expose one organisation's audit API on a loopback-only listener."""

    class Handler(JSONHandler):
        server_version = "OneGovAudit/1"
        timeout = 5

        def route(self, method, path, query, body, headers):
            if headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                return 403, {"error": {"code": "invalid_host"}}, HEADERS
            if query:
                return 400, {"error": {"code": "unexpected_query"}}, HEADERS
            status, payload = service.route(method, path, body, headers)
            return status, payload, HEADERS

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
