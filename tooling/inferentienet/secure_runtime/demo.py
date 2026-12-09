"""Synthetic local gateway and checkpoint demonstration."""

import ssl
import time

from ..httpjson import request_json
from ..post_quantum.signing import HYBRID_V1
from .cluster import ClusterState, cluster
from .registry import nonce, require
from .tls import GROUP


def local_request(url, token, classification, attempt=None, job=None):
    return request_json(
        url + "/v1/chat/completions",
        {
            "model": "auto",
            "messages": [{"role": "user", "content": "OneGov synthetic example"}],
            "max_tokens": 64,
        },
        {
            "Authorization": "Bearer " + token,
            "X-Data-Class": classification,
            "X-Request-Id": job or nonce(),
            "X-Attempt-Id": attempt or nonce(),
        },
    )


def demo(world, directory, *, observe=None):
    state = ClusterState.provision(directory)
    with cluster(world, state) as (urls, _):
        observations = []
        for org, url in urls.items():
            classification = "vertrouwelijk" if org == "gemeenten" else "bijzonder"
            started = time.perf_counter()
            status, body, _ = local_request(url, state.workload_token(org, classification), classification)
            require(status == 200 and body["state"] == "completed", f"demo_request_failed_{org}_{status}")
            observations.append(
                {
                    "organization": org,
                    "route": body["routing"]["outcome"],
                    "mock_completed": True,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                }
            )
        require(any(row["route"] == "federatie" for row in observations), "demo_requires_federation")
        audit = state.audit()
        started = time.perf_counter()
        bundle = audit.checkpoint(list(audit.nodes)[:3])
        checkpoint_ms = (time.perf_counter() - started) * 1000
        count = bundle["checkpoint"]["size"]
        require(count == len(urls), "expected_one_receipt_per_demo_request")
        for index in range(count):
            audit.proof(index, bundle)
        status, snap, _ = request_json(urls["ministerie"] + "/demo/v1/snapshot")
        require(status == 200, "snapshot_unavailable")
        result = {
            "profile": HYBRID_V1,
            "transport": f"TLS 1.3 {GROUP} mTLS",
            "openssl": ssl.OPENSSL_VERSION,
            "requests": observations,
            "receipt_count": count,
            "merkle_inclusions_verified": count,
            "hybrid_checkpoint_attestations": len(bundle["votes"]),
            "checkpoint_ms": round(checkpoint_ms, 3),
            "dashboard_security_status": [
                entry for entry in snap["errors"] if entry["code"].startswith("security_")
            ],
            "independent_proof_of_execution": False,
            "paid_provider_calls": 0,
        }

        if observe is not None:
            observe(urls, snap, result)
        return result
