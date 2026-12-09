"""Measure the audited synthetic profile, including real independent proof replay."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import secrets
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from confidential_audit_support import ORG, deployment
from cryptography.hazmat.primitives.ciphers.aead import AESGCMSIV
from inferentienet.confidential_audit.demo import export, verify_report
from inferentienet.openai_audit.audit import MandatorySink
from inferentienet.openai_audit.gateway import Gateway, serve
from inferentienet.openai_audit.identity import Grant, Identity
from inferentienet.openai_audit.protocol import pack


def percentiles(milliseconds):
    samples = sorted(milliseconds)
    return {
        label: round(samples[math.ceil(quantile * len(samples)) - 1], 3)
        for label, quantile in (("p50", 0.50), ("p95", 0.95), ("p99", 0.99))
    }


def encryption_sample():
    """Measure the primitive separately, without removing encryption from any gateway request."""
    cipher = AESGCMSIV(AESGCMSIV.generate_key(bit_length=256))
    content = b"synthetic-audit" * 256
    measurements = []
    for _ in range(500):
        nonce = secrets.token_bytes(12)
        started = time.perf_counter_ns()
        cipher.encrypt(nonce, content, b"synthetic-audit-aad")
        measurements.append((time.perf_counter_ns() - started) / 1000)
    return {
        "bytes": len(content),
        "samples": len(measurements),
        "median_us": round(median(measurements), 3),
    }


def run(directory, count, concurrency):
    credential = "ned_" + secrets.token_urlsafe(32)
    grant = Grant(
        ORG,
        "onderzoek",
        "onderzoek-demo",
        "benchmark",
        "synthetic-bench",
        "service",
        {"demo": "chat"},
        "demo",
        ("intern",),
        ("interactief",),
        600,
        "synthetic-demo",
    )
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={
            hashlib.sha256(credential.encode()).hexdigest(): grant,
        },
    )
    request = pack(
        {
            "model": "nedcompute-auto",
            "messages": [{"role": "user", "content": "Benchmark met demogegevens."}],
            "max_completion_tokens": 64,
            "stream": True,
        }
    )
    with deployment(directory, sink_factory=MandatorySink) as d:
        audit = d.audits[ORG]
        gateway = Gateway(
            identity,
            d.runtime[ORG],
            d.state,
            audit,
            parallel=concurrency,
            per_minute=count + 1,
        )
        measurements = {"request": [], "result": [], "receipt": []}
        put = audit.vault.put
        chain_finalizations = []
        finalize = d.network.finalize

        def timed_finalize(*args, **kwargs):
            started = time.perf_counter()
            result = finalize(*args, **kwargs)
            chain_finalizations.append((time.perf_counter() - started) * 1000)
            return result

        d.network.finalize = timed_finalize

        def instrumented(kind, content, **kwargs):
            start = time.perf_counter()
            result = put(kind, content, **kwargs)
            part = kwargs["aad"].get("part")
            if part in measurements:
                measurements[part].append((time.perf_counter() - start) * 1000)
            return result

        audit.vault.put = instrumented
        with serve(gateway) as base:

            def complete(_):
                headers = {
                    "Authorization": "Bearer " + credential,
                    "Content-Type": "application/json",
                }
                start = time.perf_counter()
                first = None
                done = False
                with urlopen(
                    Request(base + "/v1/chat/completions", request, headers), timeout=45
                ) as response:
                    for line in response:
                        if line.strip() == b"data: [DONE]":
                            done = True
                            break
                        if line.startswith(b"data: "):
                            value = json.loads(line[6:])
                            if first is None and value["choices"][0]["delta"].get(
                                "content"
                            ):
                                first = time.perf_counter()
                    if first is None or not done:
                        raise RuntimeError("incomplete_benchmark_response")
                return (first - start) * 1000, (time.perf_counter() - start) * 1000

            start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                timings = list(pool.map(complete, range(count)))
            elapsed = time.perf_counter() - start

        started = time.perf_counter()
        if audit.pipeline.drain()["error"] or audit.pipeline.pending():
            raise RuntimeError("benchmark_proof_not_committed")
        finalized = time.perf_counter() - started
        report = export(d.world, d.network)
        started = time.perf_counter()
        verification = verify_report(d.world, report, audit.pipeline.ledger.chain)
        replayed = time.perf_counter() - started
        object_dir = audit.vault._objects  # benchmark measures vault ciphertext on disk
        size = sum(item.stat().st_size for item in object_dir.iterdir())
        objects = len(list(object_dir.iterdir()))
        d.clock.advance(601)
        started = time.perf_counter()
        audit.pipeline.retain()
        gateway.sink.prune(ORG)
        pruned = time.perf_counter() - started
        ingest = {part: percentiles(latency) for part, latency in measurements.items()}
        return {
            "hardware": {
                "platform": platform.platform(),
                "arch": platform.machine(),
                "logical_cpu": os.cpu_count(),
            },
            "python": platform.python_version(),
            "openssl": ssl.OPENSSL_VERSION,
            "profile": "secure_mock",
            "curve": d.manifest["curve"],
            "circuit_rows": d.manifest["rows"],
            "request_count": count,
            "request_bytes": len(request),
            "concurrent_sse_clients": concurrency,
            "requests_per_second": round(count / elapsed, 3),
            "tokens_per_second": None,
            "ttft_ms_buffered": percentiles([item[0] for item in timings]),
            "end_to_end_ms": percentiles([item[1] for item in timings]),
            "vault_stage_ms_encryption_and_durable_io": ingest,
            "aes_256_gcm_siv_in_memory": encryption_sample(),
            "chain_finalization_ms_per_block": percentiles(chain_finalizations),
            "audit_pipeline_to_certified_proofs_s": round(finalized, 4),
            "audit_pipeline_timings": audit.pipeline.timings,
            "independent_proof_and_chain_replay_s": round(replayed, 4),
            "proofs_verified": verification["proofs_verified"],
            "ciphertext_bytes_before_prune": size,
            "ciphertext_objects_before_prune": objects,
            "objects_pruned_per_second": round(objects / pruned, 2),
            "ciphertext_objects_after_prune": len(list(object_dir.iterdir())),
            "median_client_latency_ms": round(median(item[1] for item in timings), 3),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.concurrency <= min(args.count, 8) or args.count > 256:
        parser.error("Use 1–256 requests and 1–8 concurrent clients.")
    with TemporaryDirectory(prefix="nedcompute-benchmark-") as directory:
        print(json.dumps(run(Path(directory), args.count, args.concurrency), indent=2))
