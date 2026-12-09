"""Reproduce the policy sweep and independent holdout on the unchanged evaluation contract."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from inferentienet import simulate
from inferentienet.model import load_world

from submissions.fairshare.evaluation.evaluator import evaluate

from .policy import CONFIGS, RECOMMENDED
from .replay import replay

ROOT = Path(__file__).resolve().parents[3]
TUNING = ("werkdag", "drukke-dag", "storing-ministerie")
HOLDOUT = ("piek-uitvoering", "handhaving", "netcongestie", "drukke-dag", "storing-ministerie")
SEEDS = (101, 202, 303)
BASELINES = ("naive", "coordinated", "fair-share")


@dataclass(frozen=True)
class Case:
    split: str
    scenario: str
    seed: int | None
    policy: str


def digest(value) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(payload).hexdigest()


def group_metrics(group: dict) -> dict:
    keys = ("offered_chunks", "offered_requests", "offered_ref_work", "on_time_share",
            "confirmed_completed_original_ref_work", "buckets")
    return {key: group[key] for key in keys}


def jain(values: list[float]) -> float | None:
    squared_sum = math.fsum(v * v for v in values)
    return math.fsum(values) ** 2 / (len(values) * squared_sum) if squared_sum else None


def run_case(case: Case) -> dict:
    world = load_world()
    policy = CONFIGS.get(case.policy)
    result, counts, planner = replay(
        world, case.scenario, "fair-share" if policy else case.policy, policy=policy, seed=case.seed,
    )
    manifest = [asdict(item) for item in result.offered]
    events = [asdict(item) for item in result.attempts]
    check = evaluate(
        manifest, events, request_counts=counts,
        provider_owners={site.id: site.owner for site in world.network.sites.values()},
    )
    metrics = check["metrics"]
    if check["status"] != "evaluated":
        raise RuntimeError(f"{case}: {check['inconsistencies'][:3]}")
    native_share = result.summary["evaluation"]["totals"]["primary_on_time_share"]
    if not math.isclose(metrics["on_time_share"], native_share):
        raise RuntimeError(f"{case}: native simulator and Agent 4 evaluator disagree")
    records = {record.chunk_id: record for record in result.records}
    day = [row for row in result.site_slots if row["slot"] < simulate.DAY_SLOTS]
    replay_slots = max(row["slot"] for row in result.site_slots) + 1
    per_org = {k: group_metrics(v) for k, v in check["by_org"].items() if v["offered_ref_work"]}
    rates = [row["on_time_share"] for row in per_org.values()]
    p95_by_org_tier = {}
    critical_trace = []
    end_pending = []
    transfer = 0
    for workload in result.offered:
        rec = records[workload.workload_id]
        if workload.tier == "kritiek":
            critical_trace.append((workload.workload_id, rec.site, rec.realized_delay_s))
        if rec.outcome == "uitgesteld" and rec.routed_slot < 0:
            end_pending.append(workload.offered_ref_work)
        if rec.realized_delay_s is not None:
            transfer += rec.outcome != "lokaal"
            key = f"{workload.origin_org}/{workload.tier}"
            p95_by_org_tier.setdefault(key, []).append(rec.realized_delay_s)
    by_org_tier = {
        key: {
            **group_metrics(value),
            "p95_slot_relative_delay_s": simulate._p95(p95_by_org_tier.get(key, [])),
        }
        for key, value in check["by_org_tier"].items() if value["offered_ref_work"]
    }
    critical = [v for k, v in by_org_tier.items() if k.endswith("/kritiek")]
    critical_offered = math.fsum(v["offered_ref_work"] for v in critical)
    critical_on_time = math.fsum(v["buckets"]["on_time"]["original_ref_work"] for v in critical)
    completed = metrics["confirmed_completed_original_ref_work"]
    day_seconds = simulate.DAY_SLOTS * world.policy.slot_seconds
    replay_hours = replay_slots * world.policy.slot_seconds / 3600
    return {
        **asdict(case),
        "status": check["status"],
        "input_hashes": result.input_hashes,
        "offered_manifest_sha256": digest(manifest),
        "request_counts_sha256": digest(counts),
        "critical_trace_sha256": digest(critical_trace),
        "replay_slots": replay_slots,
        "metrics": {
            **group_metrics(metrics),
            "completed_share": completed / metrics["offered_ref_work"],
            "completed_original_ref_work_per_sim_hour": completed / replay_hours,
            "day_completed_original_ref_work_per_sim_hour": math.fsum(
                item.offered_ref_work for item in result.offered
                if (rec := records[item.workload_id]).realized_delay_s is not None
                and max(0, rec.realized_delay_s - (
                    world.network.transfer_overhead_s.get(
                        world.network.relation(rec.org, world.network.sites[rec.site]), 0,
                    )
                )) + (rec.arrival_slot + 1) * world.policy.slot_seconds <= day_seconds
            ) * 3600 / day_seconds,
            "jain_org_on_time_share": jain(rates),
            "worst_org_on_time_share": min(rates),
            "critical_offered_ref_work": critical_offered,
            "critical_on_time_share": critical_on_time / critical_offered if critical_offered else None,
            "p95_slot_relative_delay_s": simulate._p95(
                [delay for delays in p95_by_org_tier.values() for delay in delays],
            ),
            "day_capacity_utilisation": math.fsum(row["served_s"] for row in day) / math.fsum(
                row["capacity_s"] for row in day
            ),
            "planning_attempts": sum(event["state"] in {"queued", "rejected"} for event in events),
            "completed_external_chunks": transfer,
            "end_pending_after_backpressure_chunks": len(end_pending),
            "end_pending_after_backpressure_ref_work": math.fsum(end_pending),
        },
        "by_org": per_org,
        "by_org_tier": by_org_tier,
        "planner": planner,
    }


def compare_pairs(results: list[dict]) -> None:
    fingerprints = {}
    critical = {}
    for row in results:
        key = (row["split"], row["scenario"], row["seed"])
        paired = (row["offered_manifest_sha256"], row["request_counts_sha256"], row["input_hashes"])
        if paired != fingerprints.setdefault(key, paired):
            raise RuntimeError(f"unpaired workload {key}")
        if row["policy"] == "fair-share":
            critical[key] = row["critical_trace_sha256"]
    for row in results:
        key = (row["split"], row["scenario"], row["seed"])
        if row["policy"] in CONFIGS and row["critical_trace_sha256"] != critical[key]:
            raise RuntimeError(f"critical trace changed for {key}, {row['policy']}")


def pareto(results: list[dict], split: str) -> dict:
    """Compare mean, equally weighted scenario/seed scores; both objectives maximise."""
    rows = [r for r in results if r["split"] == split]
    policies = sorted({row["policy"] for row in rows})
    keys = ("on_time_share", "jain_org_on_time_share")
    coords = {
        p: {key: mean(row["metrics"][key] for row in rows if row["policy"] == p) for key in keys}
        for p in policies
    }

    def dominates(a, b):
        return all(a[k] >= b[k] for k in keys) and any(a[k] > b[k] for k in keys)

    return {
        "objectives": keys,
        "policies": coords,
        "frontier": [p for p in policies if not any(dominates(coords[q], coords[p]) for q in policies)],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--split", choices=("all", "tuning", "holdout"), default="all")
    parser.add_argument(
        "--policy", choices=CONFIGS, default=RECOMMENDED, help="policy for a single scenario or holdout",
    )
    parser.add_argument("--scenario", choices=sorted(set(TUNING + HOLDOUT)))
    parser.add_argument("--seed", type=int, help="optional demand perturbation for a single scenario")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    if args.seed is not None and args.scenario is None:
        parser.error("--seed requires --scenario")
    if args.workers < 1:
        parser.error("--workers must be positive")
    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()

    if git("status", "--porcelain", "--untracked-files=no"):
        parser.error("benchmark evidence requires a clean tracked worktree")
    revision = git("rev-parse", "HEAD")
    cases = []
    if args.scenario:
        cases = [Case("single", args.scenario, args.seed, policy) for policy in (*BASELINES, args.policy)]
    if not args.scenario and args.split in {"all", "tuning"}:
        cases += [
            Case("tuning", scenario, None, policy)
            for scenario in TUNING for policy in (*BASELINES, *CONFIGS)
        ]
    if not args.scenario and args.split in {"all", "holdout"}:
        cases += [
            Case("holdout", scenario, seed, policy)
            for scenario in HOLDOUT for seed in SEEDS for policy in (*BASELINES, args.policy)
        ]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = []
        for row in pool.map(run_case, cases):
            results.append(row)
            print(row["split"], row["scenario"], row["seed"], row["policy"],
                  f'{row["metrics"]["on_time_share"]:.4%}', flush=True)
    if git("rev-parse", "HEAD") != revision or git("status", "--porcelain", "--untracked-files=no"):
        raise RuntimeError("execution revision changed during benchmark")
    compare_pairs(results)
    world = load_world()
    report = {
        "schema_version": "0.1.0",
        "report_kind": "onegov-performance-comparison",
        "run_id": digest([revision, *(asdict(case) for case in cases)])[:20],
        "commit_sha": revision,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "measurement_source": "simulator",
        "execution_mode": "mock",
        "runtime": simulate._execution_metadata("sweep", "fair-share")["runtime"],
        "command": sys.orig_argv,
        "holdout_policy": args.policy,
        "configurations": {name: asdict(p) for name, p in CONFIGS.items()},
        "replay": {
            "offer_rule": "default-model-reference-work-v1",
            "chunk_s": 300,
            "drain_slots": 32,
            "slot_seconds": world.policy.slot_seconds,
            "policy_version": world.policy.version,
        },
        "pareto": {split: pareto(results, split) for split in {row["split"] for row in results}},
        "results": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # Keep one compact, independently addressable result object per line.
    metadata = json.dumps({k: v for k, v in report.items() if k != "results"},
                          sort_keys=True, allow_nan=False)
    rows = ",\n".join(json.dumps(row, sort_keys=True, allow_nan=False) for row in results)
    args.out.write_text(metadata[:-1] + ',\n"results": [\n' + rows + "\n]}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
