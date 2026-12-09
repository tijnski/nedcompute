"""Opt-in dispatch adapter for the existing secure mock gateways."""

from __future__ import annotations

import hashlib
import time

from ..post_quantum.signing import canonical
from ..router import Request, hard_exclusions
from .chain import clock_ms
from .market import accounting_units, check_dispatch
from .protocol import digest, read_json, require
from .state import settlement_claim


def execute(network, gateway, audit, token, reservation, body, *, runtime_ref=None):
    """Run one finalized reservation. Never retry a dispatched attempt."""
    state = network.state()
    job = state["jobs"].get(reservation)
    require(job and job["state"] == "DISPATCHED" and job["org"] == gateway.gw.org, "dispatch_not_authorized")
    # A gateway under the confidential-audit profile does not route its sealed classes
    # through this per-job settlement path.
    sink = gateway.registry.audit_sink
    require(
        sink is None or job["class"] not in sink.sealed_classes, "confidential_profile_requires_audit_path"
    )
    world = gateway.gw.world
    check_dispatch(state, world, job, clock_ms())
    site = world.network.sites[job["site"]]
    require(site.owner is not None, "external_runtime_not_configured")
    reference = runtime_ref or reservation
    now_ms = clock_ms()
    deadline_ms = min(job["expires"], now_ms + 295_000)
    headers = {
        "Authorization": "Bearer " + token,
        "X-Data-Class": job["class"],
        "X-Tier": job["tier"],
        "X-Task": job["task"],
        "X-Request-Id": reference,
        "X-Attempt-Id": reference,
        "X-Deadline": str(deadline_ms / 1000),
    }
    critical = gateway.authenticate_client(headers)
    require(critical is not None and (job["tier"] != "kritiek" or critical), "gateway_grant_required")
    parsed = gateway.parse(body, headers)
    _, tier, task, messages, estimate, output, _, _, _ = parsed
    require(estimate == job["input"] and output == job["output"], "reservation_estimate_mismatch")
    req = Request(job["org"], tier, job["class"], task, estimate, output)
    relation = world.network.relation(job["org"], site)
    require(not hard_exclusions(req, site, relation, world), "gateway_policy_denied")
    model = world.network.models[job["model_id"]]
    require(
        model.id in site.models and body.get("model", "auto") in {"auto", model.id},
        "reservation_model_mismatch",
    )
    gateway.registry.start_outgoing(
        job["org"], reference, reference, gateway.key_id, workload=(job["class"], tier, task)
    )
    if relation == "eigen":
        status, response, _ = gateway.receive(
            parsed,
            job["org"],
            site.id,
            model.id,
            gateway.local[site.id],
            gateway.mock,
            model.ref_gpu_seconds(estimate, output),
            True,
        )
    else:
        url = gateway.gw.peers.get(site.owner)
        require(url and gateway.loopback(url), "secure_peer_unavailable")
        status, response, _ = gateway.peer_chat(
            site.owner,
            url,
            {"model": model.id, "messages": messages, "max_tokens": output},
            {
                **{name: value for name, value in headers.items() if name != "Authorization"},
                "X-Origin-Org": job["org"],
                "X-Target-Site": site.id,
            },
        )
    require(
        status == 200 and response.get("state") == "completed" and response["execution_mode"] == "mock",
        "execution_not_confirmed",
    )
    entries = gateway.registry.ledger.entries()
    audit.verify_entries(entries)
    receipt = next(
        event for event in map(read_json, entries) if event["envelope"]["payload"]["job"] == reference
    )
    envelope = receipt["envelope"]
    # The existing secure receiver checks the full result digest before accepting
    # the native receipt. The chain carries only the hash and signed counters.
    binding = envelope["payload"]
    require(
        binding["site"] == site.id
        and binding["model"] == model.id
        and binding["workload"] == {"classification": job["class"], "tier": tier, "task": task},
        "native_receipt_mismatch",
    )
    usage = response["usage"]
    require(usage["usage_source"] == "estimated", "unsupported_usage_source")
    actual_input = usage["input_tokens_estimate"]
    output_bytes = response["choices"][0]["message"]["content"].encode("utf-8")
    actual_output = min(len(output_bytes) // 4, job["output"])
    usage = {
        "job": reservation,
        "attempt": reservation,
        "units": accounting_units(model, actual_input, actual_output),
        "input_tokens": actual_input,
        "output_tokens": actual_output,
        "source": "mock_token_estimate",
        "native_receipt": hashlib.sha256(canonical(envelope)).hexdigest(),
    }
    return usage, response


def seal_settlement(genesis, gateway, job, usage):
    now = int(time.time())
    wire = gateway.signer.sign(
        kind="inference_receipt",
        audience="market/" + digest(genesis),
        message_id=job["job"],
        sequence=0,
        issued_at=now,
        expires_at=now + 90,
        payload=settlement_claim(job, usage),
    )
    return {**usage, "wire": wire.decode("ascii")}
