"""Sustained synthetic market run on four independently replaying local processes."""

import argparse
import json
import platform
import ssl
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

from ..httpjson import request_json
from ..onchain_market.chain import audit_chain, clock_ms, transaction_profile, vote_profile
from ..onchain_market.demo import SYNTHETIC_MESSAGES
from ..onchain_market.evaluate import percentile
from ..onchain_market.market import accounting_units
from ..onchain_market.protocol import digest
from .__main__ import ROOT, SITES, demo
from .policy import VERSION
from .sequencer import worker_availability

BODY = {"model": "auto", "messages": SYNTHETIC_MESSAGES, "max_tokens": 64}


def percentiles(values):
    return {f"p{int(p * 100)}": percentile(values, p) for p in (0.50, 0.95, 0.99)}


def storage(directory):
    return sum(path.stat().st_size for path in directory.rglob("*") if path.is_file())


def stage(service, name, seconds, rate, address, submitted, number):
    seq = service.seq
    clients = sorted(
        ((profile.actor, token, profile) for token, profile in service.profiles.items()),
        key=lambda row: row[0],
    )
    tiers = ("batch", "laag", "interactief", "automatic", "kritiek")
    with seq.lock:
        start_height = seq.state["height"]
        start_state_bytes = len(seq.machine.encode_storage(seq.state))
    started = time.monotonic()
    due = started
    finalities = {}
    clearing = {}
    pending = 0
    peak_state = start_state_bytes
    throughput = 0
    while time.monotonic() - started < seconds:
        if rate and time.monotonic() >= due:
            actor, token, profile = clients[number % len(clients)]
            tier = tiers[number % len(tiers)]
            if tier not in profile.priorities:
                tier = "laag"
            headers = {
                "Authorization": "Bearer " + token,
                "Idempotency-Key": f"bench-{number}",
                "X-Priority": tier,
                "X-Max-Credits": "30",
            }
            status, result, _ = request_json(address + "/v1/market/jobs", BODY, headers)
            submitted.append((actor, tier, token, profile, status, result.get("id")))
            number += 1
            throughput += 1
            due += 1 / rate
        with seq.lock:
            finality = seq.view.get("finality_ms")
            if finality is not None and seq.view["height"] > start_height:
                finalities[seq.view["height"]] = finality
                clearing[seq.view["height"]] = seq.state["last_clearing"].get("allocated", 0)
            pending = max(pending, seq.state["last_clearing"].get("deferred", 0))
            peak_state = max(peak_state, len(seq.machine.encode_storage(seq.state)))
        time.sleep(0.015 if rate else 0.06)
    elapsed = time.monotonic() - started
    with seq.lock:
        node = seq.network.synchronize()
        records = seq.network.call(node, "history", start_height)
        end = seq.state["height"]
        archived = seq.state["archive"]["count"]
        transactions = sum(record["block"]["header"]["tx_count"] for record in records)
        allocations = sum(clearing.values())
    stamps = [item["block"]["header"]["time_ms"] for item in records]
    intervals = [after - before for before, after in zip(stamps, stamps[1:], strict=False)]
    return {
        "stage": name,
        "empty_blocks": sum(not record["block"]["transactions"] for record in records),
        "seconds": round(elapsed, 3),
        "blocks": end - start_height,
        "requests_offered": throughput,
        "transactions": transactions,
        "transactions_per_second": round(transactions / elapsed, 3),
        "allocations": allocations,
        "allocations_per_second": round(allocations / elapsed, 3),
        "block_interval_ms": percentiles(intervals),
        "intervals": len(intervals),
        "intervals_within_475_525ms": sum(475 <= ms <= 525 for ms in intervals),
        "maximum_interval_ms": max(intervals, default=None),
        "finality_ms": percentiles(list(finalities.values())),
        "blocks_by_vote_count": dict(Counter(len(item["votes"]) for item in records)),
        "peak_pending": pending,
        "state_bytes_start": start_state_bytes,
        "state_bytes_peak": peak_state,
        "compacted_terminal_jobs": archived,
    }, number


def outcome(service, submitted):
    groups = {}
    providers = {}
    counts = Counter()
    allocation, completion = [], []
    offered = on_time = 0
    for actor, tier, _, profile, status, handle in submitted:
        result = service.status(profile, handle) if handle else {"state": f"http_{status}"}
        expected = "klein" if profile.classification == "bijzonder" else "middel"
        model = service.world.network.default_model(expected)
        units = accounting_units(
            model, len(SYNTHETIC_MESSAGES[0]["content"].encode()) // 4, BODY["max_tokens"]
        )
        offered += units
        counts[result["state"]] += 1
        key = actor.removeprefix("worker-").rsplit("-", 1)[0] + "/" + tier
        group = groups.setdefault(key, {"offered_milli_rwu": 0, "on_time_milli_rwu": 0, "credits": 0})
        group["offered_milli_rwu"] += units
        if result.get("allocated_ms") is not None:
            allocation.append(result["allocated_ms"] - result["submitted_ms"])
        if result["state"] == "SETTLED":
            completion.append(result["completed_ms"] - result["submitted_ms"])
            group["credits"] += result["cost"]
            provider = providers.setdefault(result["site"], {"completed": 0, "credits": 0})
            provider["credits"] += result["cost"]
            provider["completed"] += 1
            if result["completed_ms"] <= result["expires"]:
                on_time += units
                group["on_time_milli_rwu"] += units
    return {
        "states": dict(counts),
        "offered_original_milli_rwu": offered,
        "on_time_original_milli_rwu": on_time,
        "primary_metric": on_time / offered if offered else None,
        "allocation_wait_ms": percentiles(allocation),
        "inference_completion_ms": percentiles(completion),
        "by_org_requested_tier": groups,
        "provider_settlement": providers,
        "physical_gpu_utilisation": None,
        "ttft_ms": None,
    }


def run(directory, duration):
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    submitted = []
    with demo(directory) as (address, service):
        seq = service.seq
        with seq.changed:
            if not seq.changed.wait_for(lambda: seq.state["offers"].keys() == SITES.keys(), timeout=10):
                raise RuntimeError("initial provider offers did not certify")
        stages = []
        number = 0

        def measure(name, scale, rate):
            nonlocal number
            report, number = stage(service, name, duration * scale, rate, address, submitted, number)
            stages.append(report)

        start_disk = storage(directory)
        measure("idle", 1, 0)
        measure("mixed_2_per_second", 2, 2)
        with worker_availability(seq, "provincie"):
            with seq.lock:
                offer = seq.state["offers"]["gem-shared"]
                tag = seq.submit(
                    "provider-gem-shared",
                    "offer",
                    {
                        **offer,
                        "version": offer["version"] + 1,
                        "start": clock_ms(),
                        "status": "unavailable",
                    },
                )
            offer_status, _ = seq.wait(tag)
            if offer_status != "certified":
                raise RuntimeError(f"offer transition failed: {offer_status}, sequencer={seq.view['status']}")
            measure("contested_6_per_second_with_provider_and_validator_outage", 1, 6)
            with seq.lock:
                offer = seq.state["offers"]["gem-shared"]
                tag = seq.submit(
                    "provider-gem-shared",
                    "offer",
                    {
                        **offer,
                        "version": offer["version"] + 1,
                        "start": clock_ms(),
                        "status": "available",
                    },
                )
            offer_status, _ = seq.wait(tag)
            if offer_status != "certified":
                raise RuntimeError(f"offer transition failed: {offer_status}, sequencer={seq.view['status']}")
        measure("recovery_and_drain", 1, 0)
        with seq.lock:
            node = seq.network.synchronize()
            records = seq.network.call(node, "history", 0)
            genesis = seq.network.genesis
            _, replay = audit_chain(seq.network.world, genesis, records, digest(genesis))
            assert replay == seq.state
            resources = {name: seq.network.call(name, "resource_usage") for name in seq.network.nodes}
            assert all(seq.network.call(node, "state") == replay for node in seq.network.nodes)
            final_disk = storage(directory)
            outcomes = outcome(service, submitted)
            totals = dict(replay["totals"])
    return {
        "profile": VERSION,
        "vote_profile": vote_profile(genesis),
        "transaction_profile": transaction_profile(genesis),
        "commit_sha": revision,
        "scope": "single_host_secure_mock_runtime_and_four_local_validator_processes",
        "platform": platform.platform(),
        "python": platform.python_version(),
        "openssl": ssl.OPENSSL_VERSION,
        "hardware": subprocess.check_output(["sysctl", "-n", "hw.model"], text=True).strip()
        if platform.system() == "Darwin"
        else platform.machine(),
        "target_interval_ms": 500,
        "storage_bytes_start": start_disk,
        "storage_bytes_end": final_disk,
        "validator_resources": resources,
        "stages": stages,
        "outcome": outcomes,
        "ledger_totals": totals,
        "replay_and_independent_state_match": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-seconds", type=float, default=20)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.stage_seconds < 3:
        parser.error("--stage-seconds must be at least 3")
    with tempfile.TemporaryDirectory(prefix="onegov-block-market-") as directory:
        result = run(Path(directory), args.stage_seconds)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
