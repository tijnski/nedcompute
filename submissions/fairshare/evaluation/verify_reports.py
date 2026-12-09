"""Verify saved simulator evidence using its manifest, hashes and independent reconciliation.

This checks internal consistency, not authenticity of hardware or live provider execution.
"""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

from evaluator import evaluate
from inferentienet.model import load_world
from run_scenarios import canonical, digest, input_hashes


def read(path: Path):
    return json.loads(gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes())


def require(test, message):
    if not test:
        raise ValueError(message)


def verify(root: Path) -> int:
    index = read(root / "comparison.json")
    world = load_world()
    owners = {site.id: site.owner for site in world.network.sites.values()}
    fingerprints = {}
    count = 0
    for item in index["results"]:
        path = root / item["report"]
        manifest = read(path.parent / "run.json")
        report = read(path)
        key = f"{item['scenario']}/{item['mode']}"
        require(manifest["commit_sha"] == report["commit_sha"] == index["commit_sha"], f"{key}: revision")
        require(manifest["status"] == report["status"] == item["status"], f"{key}: status")
        require(input_hashes(item["scenario"]) == manifest["input_hashes"], f"{key}: input hashes")
        offered = read(path.parent / "offered.json.gz")
        requests = read(path.parent / "request-counts.json.gz")
        fingerprint = (digest(canonical(offered)), digest(canonical(requests)), manifest["input_hashes"])
        require(fingerprint[0] == manifest["offered_manifest_sha256"], f"{key}: offered hash")
        require(fingerprint[1] == manifest["request_counts_sha256"], f"{key}: requests hash")
        require(
            fingerprints.setdefault(item["scenario"], fingerprint) == fingerprint, f"{key}: input differs"
        )
        if item["status"] == "not available":
            require(report["metrics"] is None and item["on_time_share"] is None, f"{key}: unavailable scored")
            print(f"{key}: unavailable, no score")
            continue
        require(report["status"] == "evaluated", f"{key}: inconsistent report")
        for filename, hash_value in manifest["artifact_hashes"].items():
            require(digest((path.parent / filename).read_bytes()) == hash_value, f"{key}: {filename} hash")
        source = report.get("attempt_history_source", "legacy-final-records")
        require(source in {"native-simulator", "legacy-final-records"}, f"{key}: attempt history source")
        awaiting_retry = set()
        if source == "native-simulator":
            name = "awaiting-retry.json.gz"
            require(name in manifest["artifact_hashes"], f"{key}: missing retry sidecar hash")
            awaiting_retry = set(read(path.parent / name))
        result = evaluate(
            offered,
            read(path.parent / "attempts.json.gz"),
            request_counts=requests,
            remaining_without_attempt=set(read(path.parent / "remaining-without-attempt.json.gz")),
            awaiting_retry=awaiting_retry,
            provider_owners=owners,
        )
        if source == "legacy-final-records":
            for group in [result["metrics"], *result["by_org"].values(), *result["by_org_tier"].values()]:
                group["observed_reserved_original_ref_work"] = None
        for field in ("status", "metrics", "by_org", "by_org_tier", "inconsistencies"):
            require(result[field] == report[field], f"{key}: recomputed {field} differs")
        require(result["outcomes"] == read(path.parent / "outcomes.json.gz"), f"{key}: outcomes")
        require(report["metrics"]["on_time_share"] == item["on_time_share"], f"{key}: comparison metric")
        count += 1
        print(f"{key}: input/artefact hashes, denominator and outcomes verified")
    print(f"{count} evaluated reports verified; unavailable modes remain unscored.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    raise SystemExit(verify(parser.parse_args().directory))
