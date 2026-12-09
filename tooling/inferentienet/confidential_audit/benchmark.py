"""End-to-end measurements of the confidential-audit path on one machine.

    python -m inferentienet.confidential_audit.benchmark --rows 64 --out result.json

Cryptographic latency (solve, prove, verify) is measured by ``zkaudit bench``.
This script measures what surrounds it, on synthetic mock inference:

* gateway request latency without audit intake, with it, and while a proof is
  being computed on the same machine;
* registration (receipt verification, normalization, commitments, encryption);
* registration-to-finalized-proof latency of one full batch, by stage;
* block cadence and finality of the audit ledger while proving is in progress.

These are fixed-load samples on a single host. They are not a saturation
benchmark, and mock placement says nothing about GPU throughput or real
inference latency.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

from ..model import load_world
from ..onchain_market.chain import Network
from ..secure_runtime.cluster import ClusterState, cluster
from . import deploy, prover
from .demo import ORG, Clock, chat


def spread(values):
    ordered = sorted(values)
    return {
        "samples": len(ordered),
        "p50_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[max(0, int(len(ordered) * 0.95 + 0.999999) - 1)], 3),
        "max_ms": round(ordered[-1], 3),
    }


def timed(action):
    started = time.perf_counter()
    result = action()
    return (time.perf_counter() - started) * 1000, result


def requests(urls, token, count):
    latencies = []
    for _ in range(count):
        elapsed, result = timed(lambda: chat(urls[ORG], token, "intern", "chat"))
        if result[2] != 200:
            raise RuntimeError("benchmark_request_failed")
        latencies.append(elapsed)
    return spread(latencies)


def cadence(network, blocks, interval_s):
    """Finalize empty blocks at a fixed target cadence, like the market measurement."""
    times, finality = [], []
    started = time.monotonic()
    for index in range(blocks):
        delay = started + index * interval_s - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elapsed, block = timed(lambda: network.finalize([]))
        finality.append(elapsed)
        times.append(block["block"]["header"]["time_ms"])
    return {
        "blocks": blocks,
        "target_interval_ms": interval_s * 1000,
        "mean_interval_ms": round(statistics.mean(b - a for a, b in zip(times, times[1:], strict=False)), 2),
        "finality": spread(finality),
    }


def measure(directory, binary, artifact_dir, *, curve, rows, samples, blocks):
    world = load_world()
    clock = Clock()
    manifest = deploy.artifacts(binary, artifact_dir, curve, rows)
    os.environ[prover.BINARY_ENV] = str(binary)
    genesis, keys, validators, signers = deploy.provision(world, [manifest], curve=curve)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = ClusterState.provision(directory / "runtime")
    with (
        Network(directory, world, genesis, validators) as network,
        cluster(world, state) as (urls, _),
        prover.Worker(binary, artifact_dir) as worker,
    ):
        load_ms, _ = timed(lambda: worker.call("load", circuit=manifest["circuit_id"], timeout_s=600))
        token = state.workload_token(ORG, "intern")
        requests(urls, token, 5)  # warm the gateways
        without = requests(urls, token, samples)

        audits = deploy.install(
            state, world, directory / "audit", network, keys, signers, worker, manifest, clock=clock,
            max_unproven=64 * rows,
        )  # fmt: skip
        audit = audits[ORG]
        with_intake = requests(urls, token, samples)
        audit.pipeline.drain()

        # One full batch, stage by stage.
        requests(urls, token, rows)
        accepted = time.perf_counter()
        stages = {}
        stages["registration"], _ = timed(audit.pipeline.deliver)
        stages["close_interval"], _ = timed(lambda: audit.registrar.close(force=True))
        stages["attest_on_ledger"], _ = timed(lambda: audit.pipeline.attest(audit.registrar.current()))
        stages["prove"], _ = timed(lambda: audit.pipeline.prove(audit.registrar.current()))
        stages["submit_and_finalize"], _ = timed(lambda: audit.pipeline.submit(audit.registrar.current()))
        total = (time.perf_counter() - accepted) * 1000
        timing = audit.pipeline.timings[-1]

        idle = cadence(network, blocks, 0.5)

        # The same measurements while proofs are computed continuously on this host.
        busy, stop = {}, threading.Event()
        witness_source = audits["ministerie"]
        requests({ORG: urls["ministerie"]}, state.workload_token("ministerie", "intern"), rows)
        witness_source.pipeline.deliver()
        witness_source.registrar.close(force=True)
        witness_source.pipeline.attest(witness_source.registrar.current())
        field = witness_source.registrar.field
        witness, _ = witness_source.registrar.witness(
            witness_source.registrar.current(),
            manifest["circuit_id"],
            {"new": field.random(), "batch": field.random()},
        )
        proofs = []

        def prove_forever():
            with prover.Worker(binary, artifact_dir) as second:
                second.call("load", circuit=manifest["circuit_id"], timeout_s=600)
                while not stop.is_set():
                    proofs.append(
                        timed(lambda: second.call("prove", witness, circuit=manifest["circuit_id"]))[0]
                    )

        thread = threading.Thread(target=prove_forever)
        thread.start()
        try:
            while not proofs:
                time.sleep(0.05)
            busy["gateway"] = requests(urls, token, samples)
            busy["cadence"] = cadence(network, blocks, 0.5)
        finally:
            stop.set()
            thread.join()
        busy["concurrent_proofs"] = len(proofs)
        audit.pipeline.drain()

        return {
            "circuit_id": manifest["circuit_id"],
            "constraints": manifest["constraints"],
            "execution": "secure_loopback_mock",
            "environment": {
                "machine": platform.machine(),
                "system": f"{platform.system()} {platform.release()}",
                "python": platform.python_version(),
                "cpus": os.cpu_count(),
                "prover": manifest["versions"],
            },
            "proving_key_load_ms": round(load_ms, 1),
            "gateway_request_latency": {
                "without_audit_intake": without,
                "with_audit_intake": with_intake,
                "with_audit_intake_while_proving": busy["gateway"],
            },
            "full_batch": {
                "records": rows,
                "stage_ms": {name: round(value, 1) for name, value in stages.items()},
                "registration_ms_per_record": round(stages["registration"] / rows, 2),
                "registration_to_finalized_ms": round(total, 1),
                "of_which_cryptographic_ms": {
                    "witness_preparation": timing["witness_preparation"],
                    "solve_and_prove": timing["solve_and_prove"],
                    "prover_self_verify": timing["self_verify"],
                },
            },
            "block_cadence": {"idle": idle, "while_proving": busy["cadence"]},
            "concurrent_proofs_during_busy_phase": busy["concurrent_proofs"],
            "notes": [
                "registration_to_finalized_ms starts after the last receipt of the batch was accepted and "
                "includes delivery, registration, closing, ledger attestation, proving and ledger admission.",
                "prove stage includes Python witness assembly from the vault and native recomputation of the "
                "expected statement; of_which_cryptographic_ms is reported by the prover process.",
                "One development setup; synthetic mock inference; single host; not a saturation benchmark.",
            ],
        }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--curve", default="bls12-381", choices=["bls12-381", "bn254"])
    parser.add_argument("--rows", type=int, default=64)
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--blocks", type=int, default=10)
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="onegov-audit-bench-") as scratch:
        scratch = Path(scratch)
        binary = Path(os.environ.get(prover.BINARY_ENV) or prover.build_binary(scratch))
        result = measure(
            scratch / "run", binary, args.artifacts or scratch / "artifacts",
            curve=args.curve, rows=args.rows, samples=args.samples, blocks=args.blocks,
        )  # fmt: skip
    raw = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(raw)
    else:
        sys.stdout.write(raw)


if __name__ == "__main__":
    main()
