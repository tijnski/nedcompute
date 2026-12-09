"""Summarize physical benchmark telemetry without retaining raw requests."""

import argparse
import json
from pathlib import Path

from deploy import WORKERS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmark", type=Path)
    parser.add_argument("samples", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    readings = json.loads(args.benchmark.read_text())["readings"]
    samples = [json.loads(line) for line in args.samples.read_text().splitlines()]
    result = []
    for phase in readings:
        in_phase = [
            row for row in samples if phase["started_ms"] <= row["observed_ms"] <= phase["finished_ms"]
        ]
        groups = [worker["id"] for worker in WORKERS]
        paired = [
            row
            for row in in_phase
            if all(
                row["workers"][worker]["online"]
                and (row["workers"][worker]["vllm"].get("active_requests") or 0) > 0
                and (row["workers"][worker]["gpu"].get("utilization.gpu") or 0) > 0
                for worker in groups
            )
        ]
        result.append(
            {
                "profile": phase["profile"],
                "concurrency_per_model": phase["concurrency_per_model"],
                "samples": len(in_phase),
                "simultaneous_samples": len(paired),
                "first_overlap": paired[0] if paired else None,
                "gpus": {
                    worker: {
                        label: max(
                            (
                                value
                                for row in in_phase
                                if row["workers"][worker]["gpu"]
                                if (value := row["workers"][worker]["gpu"].get(label)) is not None
                            ),
                            default=None,
                        )
                        for label in ("utilization.gpu", "memory.used", "power.draw", "temperature.gpu")
                    }
                    for worker in groups
                },
            }
        )
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    raise SystemExit(int(not any(row["profile"] == "C" and row["simultaneous_samples"] for row in result)))


if __name__ == "__main__":
    main()
