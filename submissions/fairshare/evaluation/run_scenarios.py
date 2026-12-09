"""Capture actual pre-routing workload and replay the installed day simulator.

Run with the starter's installed Python from the repository root.
No external calls. Evidence requires a clean tracked code revision.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.metadata
import json
import math
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from evaluator import evaluate, manifest_index
from inferentienet import catalog, simulate
from inferentienet.model import load_world
from inferentienet.router import RoutingError

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS = ("werkdag", "drukke-dag", "storing-ministerie")
MODES = ("naive", "coordinated", "fair-share")
RULE = "starter-default-model-v1: chunk tokens_in/1000*gpu_s_per_1k_in + tokens_out/1000*gpu_s_per_1k_out"
SCHEMA_VERSION = "0.1.0"


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical(value) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
    ).encode()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def write_gzip(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(canonical(value), mtime=0))


def input_hashes(scenario_id: str) -> dict[str, str]:
    scenario = simulate.scenario_by_id(scenario_id)
    demand = Path(scenario["demand"])
    if not demand.is_absolute():
        demand = catalog.DATA_DIR / demand
    files = [catalog.DATA_DIR / v for v in catalog.CATALOGUES.values()]
    files += [demand, *sorted(catalog.SCHEMA_DIR.glob("*.json"))]
    return {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in files}


def group_placement(result, world, originals: dict[str, dict]) -> dict:
    """Ledger is written at placement; none of these EUR figures are executed invoices."""
    keys = [(org, tier) for org in world.network.organisations for tier in world.policy.tiers]
    rows = {
        f"{org}/{tier}": {
            "placed_original_ref_work": 0.0,
            "placed_destination_model_ref_work": 0.0,
            "completed_destination_model_ref_work": 0.0,
            "federation_payable_placement_estimate_eur": 0.0,
            "federation_receivable_placement_estimate_eur": 0.0,
            "external_placement_estimate_eur": 0.0,
            "settled_eur": None,
            "actual_external_cost_eur": None,
            "received_federation_placed_ref_work": 0.0,
            "supplied_federation_placed_ref_work": 0.0,
            "received_federation_completed_ref_work": 0.0,
            "supplied_federation_completed_ref_work": 0.0,
        }
        for org, tier in keys
    }
    by_id = {}
    for rec in result.records:
        if rec.chunk_id in by_id:
            raise ValueError(f"duplicate simulator record: {rec.chunk_id}")
        by_id[rec.chunk_id] = rec
        if not rec.site:
            continue
        row = rows[f"{rec.org}/{rec.tier}"]
        amount = originals[rec.chunk_id]["offered_ref_work"]
        row["placed_original_ref_work"] += amount
        row["placed_destination_model_ref_work"] += rec.work_s
        finished = rec.realized_delay_s is not None
        if finished:
            row["completed_destination_model_ref_work"] += rec.work_s
        site = world.network.sites[rec.site]
        if site.owner is not None and site.owner != rec.org:
            supplier = rows[f"{site.owner}/{rec.tier}"]
            row["received_federation_placed_ref_work"] += amount
            supplier["supplied_federation_placed_ref_work"] += amount
            if finished:
                row["received_federation_completed_ref_work"] += amount
                supplier["supplied_federation_completed_ref_work"] += amount
    for ledger in result.ledger:
        rec = by_id.get(ledger.request_id)
        if rec is None or rec.org != ledger.consumer or rec.tier != ledger.tier or rec.site != ledger.site:
            raise ValueError(f"placement ledger cannot be matched: {ledger.request_id}")
        row = rows[f"{ledger.consumer}/{ledger.tier}"]
        if ledger.relation == "federatie":
            row["federation_payable_placement_estimate_eur"] += ledger.amount_eur
            rows[f"{ledger.provider}/{ledger.tier}"]["federation_receivable_placement_estimate_eur"] += (
                ledger.amount_eur
            )
        else:
            row["external_placement_estimate_eur"] += ledger.amount_eur
    by_org = {}
    for org in world.network.organisations:
        org_rows = [rows[f"{org}/{tier}"] for tier in world.policy.tiers]
        by_org[org] = {
            key: (None if org_rows[0][key] is None else sum(r[key] for r in org_rows)) for key in org_rows[0]
        }
    return {"by_org_tier": rows, "by_org": by_org, "source": "simulator placement ledger"}


def adapt_records(result, offered: list[dict], world) -> tuple[list[dict], set[str]]:
    originals = manifest_index(offered)
    observed = set()
    remaining = set()
    events = []
    for rec in result.records:
        wid = rec.chunk_id
        if wid not in originals or wid in observed:
            raise ValueError(f"unknown or duplicate simulator chunk record {wid}")
        original = originals[wid]
        for attr, key in (
            ("org", "origin_org"),
            ("tier", "tier"),
            ("data_class", "data_class"),
            ("arrival_slot", "arrival_slot"),
        ):
            if getattr(rec, attr) != original[key]:
                raise ValueError(f"simulator record conflicts with manifest: {wid}/{key}")
        observed.add(wid)
        if rec.outcome == "uitgesteld" and not rec.site and rec.realized_delay_s is None:
            remaining.add(wid)
            continue
        if rec.outcome == "geweigerd" and not rec.site and rec.realized_delay_s is None:
            state, reason, done, on_time = "rejected", "provider_unavailable", 0.0, None
        elif rec.site and rec.outcome in ("lokaal", "federatie", "extern"):
            if rec.realized_delay_s is not None:
                if not math.isfinite(rec.realized_delay_s) or rec.realized_delay_s < 0:
                    raise ValueError(f"negative delay: {wid}")
                state, reason, done = "completed", "completed", original["offered_ref_work"]
                on_time = rec.realized_delay_s <= world.policy.tiers[rec.tier].max_delay_s
            else:
                state, reason, done, on_time = "queued", "accepted", 0.0, None
        else:
            raise ValueError(f"unrecognised simulator record {wid}/{rec.outcome}/{rec.site}")
        events.append(
            {
                "workload_id": wid,
                "request_id": wid,
                "attempt_id": f"sim:{wid}",
                "provider_id": rec.site or None,
                "state": state,
                "completed_ref_work": done,
                "completed_at": None,
                "on_time": on_time,
                "execution_mode": "mock",
                "measurement_source": "simulator",
                "reason_code": reason,
                "event_sequence": 0,
            }
        )
    # Missing records are not inferred to be rejected or unfinished.
    return events, remaining


def run_one(
    scenario_id: str,
    mode: str,
    out: Path,
    revision: str,
    exact_command: list[str],
    expected_digest: tuple[str, str, dict] | None,
) -> dict:
    world = load_world()
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "run_id": f"{revision[:12]}-{scenario_id}-{mode}",
        "commit_sha": revision,
        "started_utc": now(),
        "scenario": scenario_id,
        "mode": mode,
        "policy_version": str(catalog.load("policy")["version"]),
        "input_hashes": input_hashes(scenario_id),
        "policy_variant": {
            key: list(value.allowed_relations) for key, value in world.policy.data_classes.items()
        },
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "dependencies": {
                name: importlib.metadata.version(name)
                for name in ("pyyaml", "jsonschema", "onegov3-inferentie-netwerk-tooling")
            },
        },
        "units": {"work": "fictional reference GPU-seconds", "time": "slot-relative seconds", "cost": "EUR"},
        "measurement_sources": ["simulator"],
        "command": exact_command,
        "working_directory": "repository root",
        "reference_work_rule": RULE,
        "chunk_target_ref_seconds": 300.0,
        "drain_slots": 32,
        "slot_norm_seconds": {key: value.max_delay_s for key, value in world.policy.tiers.items()},
        "seed": None,
        "execution_mode": "mock",
    }
    out.mkdir(parents=True, exist_ok=True)
    manifest = []
    request_counts = {}
    original_make = simulate.make_chunks
    captures = 0

    def capture(*args, **kwargs):
        nonlocal captures
        arrivals = original_make(*args, **kwargs)
        captures += 1
        if captures != 1:
            raise ValueError("unexpected multiple manifest captures")
        for slot, chunks in sorted(arrivals.items()):
            for chunk in chunks:
                req = chunk.request
                model = world.network.default_model(req.model_class)
                manifest.append(
                    {
                        "workload_id": chunk.chunk_id,
                        "origin_org": req.org,
                        "tier": req.tier,
                        "data_class": req.data_class,
                        "offered_ref_work": model.ref_gpu_seconds(req.tokens_in, req.tokens_out),
                        "arrival_slot": slot,
                        "deadline": None,
                    }
                )
                request_counts[chunk.chunk_id] = req.requests
        manifest_index(manifest)
        manifest.sort(key=lambda r: r["workload_id"])
        metadata["offered_manifest_sha256"] = digest(canonical(manifest))
        metadata["request_counts_sha256"] = digest(canonical(request_counts))
        fingerprint = (
            metadata["offered_manifest_sha256"],
            metadata["request_counts_sha256"],
            metadata["input_hashes"],
        )
        if expected_digest is not None and fingerprint != expected_digest:
            raise ValueError("modes generated different original demand before routing")
        # This write occurs inside make_chunks before control returns to the routing loop.
        write_gzip(out / "offered.json.gz", manifest)
        write_gzip(out / "request-counts.json.gz", request_counts)
        write_json(out / "run.json", metadata)
        return arrivals

    try:
        with patch.object(simulate, "make_chunks", capture):
            result = simulate.run(world, scenario_id, mode, chunk_s=300.0, drain_slots=32)
    except RoutingError as exc:
        if mode == "fair-share" and str(exc) == "unknown mode 'fair-share'":
            # The inherited router explicitly rejects the mode; do not score it.
            report = {
                "schema_version": SCHEMA_VERSION,
                "run_id": metadata["run_id"],
                "commit_sha": revision,
                "scenario": scenario_id,
                "mode": mode,
                "status": "not available",
                "metrics": None,
                "reason": str(exc),
            }
            metadata["finished_utc"] = now()
            metadata["status"] = "not available"
            write_json(out / "run.json", metadata)
            write_json(out / "report.json", report)
            return report
        raise
    if captures != 1:
        raise ValueError("no pre-routing capture; simulator integration adapter needs review")
    events, remaining = adapt_records(result, manifest, world)
    owners = {site.id: site.owner for site in world.network.sites.values()}
    evaluation = evaluate(
        manifest,
        events,
        request_counts=request_counts,
        remaining_without_attempt=remaining,
        provider_owners=owners,
    )
    # Retain exact observations independently, not only rolled-up results.
    write_gzip(out / "attempts.json.gz", events)
    write_gzip(out / "remaining-without-attempt.json.gz", sorted(remaining))
    write_gzip(out / "outcomes.json.gz", evaluation.pop("outcomes"))
    evaluation.pop("attempts")
    placements = group_placement(result, world, manifest_index(manifest))
    report = {
        "schema_version": SCHEMA_VERSION,
        "run_id": metadata["run_id"],
        "commit_sha": revision,
        "scenario": scenario_id,
        "mode": mode,
        "input_hashes": metadata["input_hashes"],
        "offered_manifest_sha256": metadata["offered_manifest_sha256"],
        "request_counts_sha256": metadata["request_counts_sha256"],
        **evaluation,
        "placement": placements,
        "inherited_summary": result.summary,
        "limitations": [
            "All demand and model coefficients are fictional; no physical GPU or energy measurement.",
            "Completion is a full simulator chunk with a non-null realized_delay_s, not placement.",
            "Slot-relative norm is not TTFT; no meaningful calendar timestamp, deadline=null.",
            "No runtime reservation, usage or cost telemetry; only final simulated records.",
            "Deferral is not a new offered request or an execution attempt; missing records are unknown.",
            "No GreenPT call; simulated eu-cloud is not GreenPT.",
        ],
        "artifacts": [
            "run.json",
            "offered.json.gz",
            "request-counts.json.gz",
            "attempts.json.gz",
            "remaining-without-attempt.json.gz",
            "outcomes.json.gz",
        ],
    }
    # No runtime reservation observations; absence is not zero.
    for group in [report["metrics"], *report["by_org"].values(), *report["by_org_tier"].values()]:
        group["observed_reserved_original_ref_work"] = None
    if metadata["input_hashes"] != input_hashes(scenario_id):
        raise ValueError("input changed during evaluation")
    metadata["finished_utc"] = now()
    metadata["status"] = report["status"]
    metadata["artifact_hashes"] = {
        name: digest((out / name).read_bytes()) for name in report["artifacts"] if name != "run.json"
    }
    write_json(out / "report.json", report)
    metadata["artifact_hashes"]["report.json"] = digest((out / "report.json").read_bytes())
    write_json(out / "run.json", metadata)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=(*SCENARIOS, "all"), default="all")
    parser.add_argument("--mode", choices=(*MODES, "all"), default="all")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if git("status", "--porcelain", "--untracked-files=no"):
        parser.error("tracked worktree must be clean to record exact executing commit")
    revision = git("rev-parse", "HEAD")
    scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
    modes = MODES if args.mode == "all" else (args.mode,)
    executable = Path(sys.executable)
    command = [
        str(executable.relative_to(ROOT)) if executable.is_relative_to(ROOT) else executable.name,
        *sys.argv,
    ]
    results = []
    for scenario in scenarios:
        expected_digest = None
        for mode in modes:
            report = run_one(scenario, mode, args.out / scenario / mode, revision, command, expected_digest)
            metrics = report["metrics"]
            if metrics is not None:
                expected_digest = (
                    report["offered_manifest_sha256"],
                    report["request_counts_sha256"],
                    report["input_hashes"],
                )
            results.append(
                {
                    "scenario": scenario,
                    "mode": mode,
                    "status": report["status"],
                    "offered_ref_work": metrics["offered_ref_work"] if metrics is not None else None,
                    "offered_chunks": metrics["offered_chunks"] if metrics is not None else None,
                    "offered_requests": metrics["offered_requests"] if metrics is not None else None,
                    "on_time_share": metrics["on_time_share"] if metrics is not None else None,
                    "placed_norm_share": report["inherited_summary"]["totals"]["within_norm_share"]
                    if metrics is not None
                    else None,
                    "report": f"{scenario}/{mode}/report.json",
                }
            )
            print(json.dumps(results[-1], ensure_ascii=False), flush=True)
    write_json(
        args.out / "comparison.json",
        {"schema_version": SCHEMA_VERSION, "commit_sha": revision, "results": results},
    )
    return 1 if any(row["status"] == "inconsistent" for row in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
