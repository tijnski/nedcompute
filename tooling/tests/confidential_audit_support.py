"""Shared synthetic deployment for the confidential-audit tests.

The pinned Go prover is compiled once per test process and a small development
setup (8 rows) is generated once. Nothing here is skipped when Go is missing:
the audit tests then fail, because the feature is unqualified without them.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from types import SimpleNamespace

from inferentienet.confidential_audit import deploy, prover
from inferentienet.httpjson import request_json
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import Network, hybrid_transactions, hybrid_votes
from inferentienet.secure_runtime.cluster import ClusterState, cluster

CURVE = "bls12-381"
ROWS = 8
MESSAGE = "OneGov openbare oefenvraag over openbare dienstverlening."
ORG, OTHER = "gemeenten", "ministerie"


@cache
def toolchain():
    """Build the prover and one development setup. Returns binary, artifact dir and manifest."""
    scratch = Path(tempfile.mkdtemp(prefix="onegov-zk-test-"))
    atexit.register(shutil.rmtree, scratch, ignore_errors=True)
    preset = os.environ.get(prover.BINARY_ENV)
    binary = Path(preset) if preset else prover.build_binary(scratch)
    os.environ[prover.BINARY_ENV] = str(binary)
    manifest = deploy.artifacts(binary, scratch / "artifacts", CURVE, ROWS)
    return SimpleNamespace(binary=binary, artifacts=scratch / "artifacts", manifest=manifest, scratch=scratch)


class Clock:
    """Injected trusted retention time. The ledger keeps real time."""

    def __init__(self):
        self.offset = 0

    def __call__(self):
        return int(time.time()) + self.offset

    def advance(self, seconds):
        self.offset += seconds


@contextmanager
def deployment(directory, *, min_cohort=3, manifest=None, genesis_options=None, **options):
    """Four secure mock gateways, four validator processes and one audit pipeline per organisation."""
    zk = toolchain()
    manifest = manifest or zk.manifest
    world = load_world()
    clock = options.pop("clock", None) or Clock()
    genesis, keys, validators, signers = deploy.provision(
        world, [manifest], curve=manifest["curve"], min_cohort=min_cohort, **(genesis_options or {})
    )
    if options.pop("hybrid", False):
        # Every actor and every validator signs with Ed25519 and ML-DSA-65.
        genesis, keys = hybrid_transactions(genesis, keys)
        genesis, validators = hybrid_votes(genesis, validators)
    directory.mkdir(parents=True, exist_ok=True)
    state = ClusterState.provision(directory / "runtime")
    with (
        Network(directory, world, genesis, validators) as network,
        cluster(world, state) as (urls, runtime),
        prover.Worker(zk.binary, zk.artifacts) as worker,
    ):
        audits = deploy.install(
            state,
            world,
            directory / "audit",
            network,
            keys,
            signers,
            worker,
            manifest,
            clock=clock,
            **options,
        )
        yield SimpleNamespace(
            world=world, genesis=genesis, keys=keys, signers=signers, validators=validators, state=state,
            network=network, urls=urls, runtime=runtime, worker=worker, audits=audits, clock=clock,
            manifest=manifest, directory=directory, zk=zk,
        )  # fmt: skip


def chat(d, org, classification, task="chat", *, job=None, attempt=None, tier="interactief", message=MESSAGE):
    """One synthetic request through the real authenticated gateway ingress."""
    job, attempt = job or str(uuid.uuid4()), attempt or str(uuid.uuid4())
    headers = {
        "Authorization": "Bearer " + d.state.workload_token(org, classification),
        "X-Data-Class": classification,
        "X-Tier": tier,
        "X-Task": task,
        "X-Request-Id": job,
        "X-Attempt-Id": attempt,
    }
    body = {"model": "auto", "messages": [{"role": "user", "content": message}], "max_tokens": 64}
    status, response, _ = request_json(d.urls[org] + "/v1/chat/completions", body, headers, timeout=30)
    return SimpleNamespace(job=job, attempt=attempt, status=status, response=response)


def history(d):
    return d.network.call(next(iter(d.network.nodes)), "history", 0)


def transactions(d, kind=None):
    return [
        tx
        for record in history(d)
        for tx in record["block"]["transactions"]
        if kind is None or tx["kind"] == kind
    ]


def totals(audit):
    from inferentienet.confidential_audit import fieldhash as fh

    return dict(zip(fh.TOTALS, audit.registrar.opening()["totals"], strict=True))


def call(api, path, token, body=None):
    status, payload, _ = request_json(api + path, body, {"Authorization": "Bearer " + token})
    return status, payload


def dump(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))
