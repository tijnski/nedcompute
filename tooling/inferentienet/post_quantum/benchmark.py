"""Reproducible, synthetic microbenchmark; no private key material in results."""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from datetime import datetime, timezone

import cryptography
from cryptography.hazmat.backends.openssl.backend import backend
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from .signing import HybridSigner, canonical, verify_signature


def synthetic_receipt(now: int) -> dict:
    return {
        "kind": "receipt",
        "network_id": "synthetic-onegov",
        "ledger_id": "demo-ledger",
        "request_id": "job-demo-1",
        "attempt_id": "attempt-demo-1",
        "origin_org": "ministerie",
        "executor_org": "uitvoering",
        "provider_id": "uitvoering",
        "model_id": "synthetic-model",
        "execution_mode": "mock",
        "state": "completed",
        "input_tokens_actual": 20,
        "output_tokens_actual": 10,
        "usage_source": "estimated",
        "cost_eur_micros": 25,
        "cost_source": "estimated",
        "tariff_version": "demo-tariff-v1",
        "policy_version": "demo-v1",
        "completed_at": now,
    }


def run_benchmark(iterations: int = 500) -> dict:
    if not 10 <= iterations <= 100000:
        raise ValueError("iterations must be between 10 and 100000")

    def measure(operation):
        for _ in range(10):
            operation()
        samples = []
        for _ in range(iterations):
            started = time.perf_counter_ns()
            operation()
            samples.append((time.perf_counter_ns() - started) / 1000)
        return {
            "median_us": round(statistics.median(samples), 3),
            "p95_us": round(sorted(samples)[(95 * len(samples) + 99) // 100 - 1], 3),
        }

    signer = HybridSigner.generate("uitvoering")
    public = signer.public_key
    now = int(time.time())
    args = dict(
        kind="inference_receipt",
        audience="ministerie",
        message_id="attempt-demo-1",
        sequence=1,
        issued_at=now,
        expires_at=now + 60,
        payload=synthetic_receipt(now),
    )
    wire = signer.sign(**args)
    # Raw primitive baselines operate on exactly the same bytes as dual signing.
    from .signing import DOMAIN

    body = json.loads(wire)
    del body["signatures"]
    message = DOMAIN + canonical(body)
    ed = Ed25519PrivateKey.generate()
    pq = MLDSA65PrivateKey.generate()
    ed_pub, pq_pub = ed.public_key(), pq.public_key()
    ed_sig, pq_sig = ed.sign(message), pq.sign(message)
    omitted_pq = json.loads(wire)
    del omitted_pq["signatures"]["mldsa65"]
    # This counterfactual is only a byte-size baseline; never accepted by this module.
    classical_size = len(canonical(omitted_pq))

    return {
        "status": "measured_local_synthetic",
        "utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cryptography": cryptography.__version__,
        "backend_openssl": backend.openssl_version_text(),
        "iterations_per_operation": iterations,
        "warmup_iterations": 10,
        "message_bytes": len(message),
        "sizes_bytes": {
            "ed25519_public_key": len(ed_pub.public_bytes_raw()),
            "mldsa65_public_key": len(pq_pub.public_bytes_raw()),
            "hybrid_public_keys_total": len(public.ed25519) + len(public.mldsa65),
            "ed25519_private_seed": 32,
            "mldsa65_private_seed": 32,
            "mldsa65_expanded_private_key_fips204": 4032,
            "ed25519_signature": len(ed_sig),
            "mldsa65_signature": len(pq_sig),
            "hybrid_raw_signatures": len(ed_sig) + len(pq_sig),
            "hybrid_json_envelope": len(wire),
            "counterfactual_without_pq_signature_not_valid": classical_size,
            "additional_json_bytes": len(wire) - classical_size,
        },
        "operations": {
            "ed25519_keygen": measure(Ed25519PrivateKey.generate),
            "mldsa65_keygen": measure(MLDSA65PrivateKey.generate),
            "hybrid_keygen": measure(lambda: HybridSigner.generate("uitvoering")),
            "ed25519_sign": measure(lambda: ed.sign(message)),
            "mldsa65_sign": measure(lambda: pq.sign(message)),
            "ed25519_verify": measure(lambda: ed_pub.verify(ed_sig, message)),
            "mldsa65_verify": measure(lambda: pq_pub.verify(pq_sig, message)),
            "hybrid_envelope_sign": measure(lambda: signer.sign(**args)),
            "hybrid_envelope_verify": measure(
                lambda: verify_signature(
                    wire,
                    public,
                    expected_kind="inference_receipt",
                    expected_issuer="uitvoering",
                    expected_audience="ministerie",
                )
            ),
        },
        "limitations": [
            "Local single-process microbenchmark; not a network or gateway throughput estimate.",
            "Hybrid envelope timings include serialization and validation but not SQLite or TLS.",
            "Seed sizes and expanded ML-DSA-65 private key size are specified, not serialized or logged.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=500)
    args = parser.parse_args()
    print(json.dumps(run_benchmark(args.iterations), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
