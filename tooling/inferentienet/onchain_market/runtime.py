"""Opt-in dispatch adapter for the existing secure gateways."""

from __future__ import annotations

import hashlib
import time

from ..post_quantum.signing import canonical
from ..router import Request, hard_exclusions
from .chain import DISTRIBUTED_VERSION, NODE_VERSION, clock_ms
from .market import WORKER_USAGE, accounting_units, check_dispatch, worker_profile
from .protocol import digest, hex32, read_json, require
from .state import settlement_claim


def execute(network, gateway, audit, token, reservation, body, *, worker=False, runtime_ref=None):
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
    require(worker == (worker_profile(state, site.id) == WORKER_USAGE), "execution_profile_mismatch")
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
    require(
        (estimate <= job["input"] if worker else estimate == job["input"]) and output == job["output"],
        "reservation_estimate_mismatch",
    )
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
    if relation == "eigen" and worker:
        status, response, _ = gateway.receive_market(parsed, job["org"], site.id, model.id)
    elif relation == "eigen":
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
        status == 200
        and response.get("state") == "completed"
        and response["execution_mode"] == gateway.peer_execution_mode(site.id),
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
    if worker:
        require(usage["usage_source"] == "provider_reported", "unsupported_usage_source")
        actual_input, actual_output = usage["prompt_tokens"], usage["completion_tokens"]
        require(
            type(actual_input) is int
            and 1 <= actual_input <= job["input"]
            and type(actual_output) is int
            and 0 <= actual_output <= job["output"],
            "usage_outside_reservation",
        )
    else:
        require(usage["usage_source"] == "estimated", "unsupported_usage_source")
        actual_input = usage["input_tokens_estimate"]
        output_bytes = response["choices"][0]["message"]["content"].encode("utf-8")
        actual_output = min(len(output_bytes) // 4, job["output"])
    commitment = hashlib.sha256(canonical(envelope)).hexdigest()
    if network.genesis["version"] in (NODE_VERSION, DISTRIBUTED_VERSION):
        commitment = hex32(response["measurements"]["node_result_commitment"])
    usage = {
        "job": reservation,
        "attempt": reservation,
        "units": accounting_units(model, actual_input, actual_output),
        "input_tokens": actual_input,
        "output_tokens": actual_output,
        "source": WORKER_USAGE if worker else "mock_token_estimate",
        "native_receipt": commitment,
    }
    return usage, response


def seal_settlement(genesis, gateway, job, usage):
    return sign_settlement(genesis, gateway.signer, job, usage)


def sign_settlement(genesis, signer, job, usage):
    now = int(time.time())
    wire = signer.sign(
        kind="inference_receipt",
        audience="market/" + digest(genesis),
        message_id=job["job"],
        sequence=0,
        issued_at=now,
        expires_at=now + 90,
        payload=settlement_claim(job, usage),
    )
    return {**usage, "wire": wire.decode("ascii")}
