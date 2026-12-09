"""Qualify a real inference receipt in the separate Groth16 audit profile."""

from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from functools import partial
from pathlib import Path

from ..confidential_audit import deploy, prover
from ..confidential_audit.demo import export, verify_report
from ..httpjson import request_json
from ..model import load_world
from ..onchain_market.chain import Network
from ..onchain_market.protocol import require
from ..providers.gateway_runtime import error
from ..router import Request, hard_exclusions
from ..secure_runtime.cluster import ClusterState, cluster
from ..secure_runtime.runtime import SecureGateway
from .demo import load_workers
from .gateway import BODY, INPUT_BUDGET, OUTPUT
from .worker import MODE


class AuditGateway(SecureGateway):
    """Fixed synthetic local workload on a registered site and audit generation."""

    def __init__(self, *args, worker, **kwargs):
        self.worker = worker
        super().__init__(*args, **kwargs)

    def dispatch(self, parsed, body, headers):
        dc, tier, task, messages, _, output, deadline, job, attempt = parsed
        if (
            dc != "openbaar"
            or tier != "interactief"
            or task != "chat"
            or body != BODY
            or self.worker.site not in self.local
        ):
            return error(403, "audit_demo_only")
        org = self.gw.org
        world = self.gw.world
        site = world.network.sites[self.worker.site]
        request = Request(org, tier, dc, task, INPUT_BUDGET, output)
        model = world.network.model_for(site, "middel")
        sink = self.registry.audit_sink
        if sink is None or model is None or hard_exclusions(request, site, "eigen", world):
            return error(403, "audit_demo_only")
        staged = sink.stage_request(org, parsed)
        self.registry.start_outgoing(org, job, attempt, self.key_id, workload=(dc, tier, task), audit=staged)
        execution = self.worker.execution(
            {
                "job": job,
                "attempt": attempt,
                "org": org,
                "model_id": model.id,
                "output": output,
                "messages": messages,
                "input": INPUT_BUDGET,
                "expires": int(deadline * 1000),
            },
            lambda _: None,
        )
        result = self.receive(
            parsed,
            org,
            site.id,
            model.id,
            self.local[site.id],
            execution,
            model.ref_gpu_seconds(INPUT_BUDGET, output),
            True,
        )
        state = result[1]["state"]
        if state == "rejected":
            self.registry.reject_outgoing(org, attempt)
        elif state in {"unknown", "failed", "cancelled"}:
            self.registry.note_outcome(org, attempt, state)
        return result


def demonstrate(directory, hardware):
    world = load_world()
    org = world.network.sites[hardware.site].owner
    directory.mkdir(mode=0o700)
    runtime = ClusterState.provision(directory / "runtime")
    binary = prover.build_binary(directory).resolve()
    os.environ[prover.BINARY_ENV] = str(binary)
    artifact_dir = directory / "artifacts"
    manifest = deploy.artifacts(binary, artifact_dir, "bls12-381", 8)
    genesis, keys, validators, signers = deploy.provision(world, [manifest], curve="bls12-381")
    with (
        Network(directory, world, genesis, validators) as net,
        cluster(world, runtime, gateway_factory=partial(AuditGateway, worker=hardware)) as (urls, _),
        prover.Worker(binary, artifact_dir) as proof_worker,
    ):
        proof_worker.call("load", circuit=manifest["circuit_id"])
        audits = deploy.install(
            runtime,
            world,
            directory / "audit",
            net,
            keys,
            signers,
            proof_worker,
            manifest,
            orgs=[org],
            max_batch_delay_s=0,
        )
        audit = audits[org]
        identifier = str(uuid.uuid4())
        token = runtime.workload_token(org, "openbaar")
        status, response, _ = request_json(
            urls[org] + "/v1/chat/completions",
            BODY,
            {
                "Authorization": "Bearer " + token,
                "X-Data-Class": "openbaar",
                "X-Tier": "interactief",
                "X-Task": "chat",
                "X-Request-Id": identifier,
                "X-Attempt-Id": identifier,
            },
            timeout=40,
        )
        require(
            status == 200
            and response["usage"]["usage_source"] == "provider_reported"
            and response["usage"]["completion_tokens"] <= OUTPUT,
            "real_audit_execution_failed",
        )
        pipeline = audit.pipeline.drain()
        require(pipeline["error"] is None, f"audit_pipeline_failed:{pipeline['error']}")
        _, detail = audit.service.route(
            "GET",
            f"/audit/v1/attempts/{identifier}",
            None,
            {
                "Authorization": "Bearer " + audit.tokens["auditor"],
            },
        )
        event = detail["events"][0]
        require(
            event["status"]["proof_verified"]
            and event["evidence_check"]["receipt"]["verified"]
            and event["record"]["usage"]["measurement_source"] == "provider_reported",
            "real_audit_proof_required",
        )
        report = export(world, net, execution=MODE)
        report["verified"] = verify_report(world, report, report["genesis_hash"], execution=MODE)
        report["physical_execution"] = {
            "runtime": response["measurements"],
            "usage": response["usage"],
            "receipt_verified": True,
            "proof_verified": True,
            "organisation": org,
            "registered_ms": int(time.time() * 1000),
        }
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=Path)
    parser.add_argument("--site")
    parser.add_argument("--state", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--genesis")
    args = parser.parse_args()
    if args.verify:
        require(args.genesis, "trusted_genesis_required")
        report = json.loads(args.verify.read_text())
        print(json.dumps(verify_report(load_world(), report, args.genesis, execution=MODE)))
        return
    if not all((args.workers, args.site, args.state, args.output)):
        parser.error("--workers, --site, --state and --output are required")
    evidence = demonstrate(args.state, load_workers(args.workers)[args.site])
    with args.output.open("x") as stream:
        json.dump(evidence, stream, indent=2, allow_nan=False)
    print(json.dumps(evidence["verified"]))


if __name__ == "__main__":
    main()
