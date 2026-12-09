"""Measure this host's two worker GPUs and vLLM counters without prompt access."""

import argparse
import csv
import http.client
import json
import math
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from deploy import MANIFEST, WORKERS, credentials, local_settings

GPU_QUERY = {
    "uuid": str,
    "utilization.gpu": float,
    "utilization.memory": float,
    "memory.used": int,
    "memory.free": int,
    "memory.total": int,
    "power.draw": float,
    "temperature.gpu": float,
    "clocks.gr": int,
}
PROCESS_QUERY = {"gpu_uuid": str, "pid": int, "process_name": str, "used_gpu_memory": int}
COUNTERS = {
    "prompt_tokens_total": "prompt_tokens",
    "generation_tokens_total": "generated_tokens",
    "request_success_total": "completed_requests",
}
GAUGES = {
    "num_requests_running": "active_requests",
    "num_requests_waiting": "queue_depth",
    "kv_cache_usage_perc": "kv_cache_fraction",
    "gpu_cache_usage_perc": "legacy_kv_cache_fraction",
}
HISTOGRAMS = {
    "time_to_first_token_seconds",
    "inter_token_latency_seconds",
    "e2e_request_latency_seconds",
}
LINE = re.compile(r"vllm:(\w+)(?:\{.*\})?\s+(\S+)(?:\s+\d+)?")


def parse_csv(raw, fields):
    output = []
    for line in csv.reader(raw.splitlines(), skipinitialspace=True):
        if len(line) != len(fields):
            continue
        row = {}
        for (name, kind), value in zip(fields.items(), line, strict=True):
            try:
                row[name] = kind(value)
            except ValueError:
                row[name] = None
        output.append(row)
    return output


def nvidia(query, fields):
    raw = subprocess.check_output(
        ["nvidia-smi", f"--query-{query}=" + ",".join(fields), "--format=csv,noheader,nounits"],
        text=True,
        timeout=3,
    )
    return parse_csv(raw, fields)


def vllm_metrics(raw):
    values = {}
    for line in raw.splitlines():
        match = LINE.fullmatch(line)
        if not match:
            continue
        label, number = match.groups()
        try:
            number = float(number)
        except ValueError:
            continue
        if math.isfinite(number) and number >= 0:
            values.setdefault(label, []).append(number)
    result = {
        label: sum(values[source]) if source in values else None
        for source, label in (COUNTERS | GAUGES).items()
    }
    result["kv_cache_fraction"] = (
        max(values["kv_cache_usage_perc"])
        if "kv_cache_usage_perc" in values
        else (max(values["gpu_cache_usage_perc"]) if "gpu_cache_usage_perc" in values else None)
    )
    result.pop("legacy_kv_cache_fraction")
    for metric in sorted(HISTOGRAMS):
        count = sum(values.get(metric + "_count", []))
        sums = values.get(metric + "_sum")
        result[metric + "_mean"] = sum(sums) / count if sums and count else None
    return result


def data_get(worker, key):
    conn = http.client.HTTPConnection("127.0.0.1", worker["port"], timeout=1.5)
    headers = {"Authorization": f"Bearer {key}"}
    try:
        conn.request("GET", "/v1/models", headers=headers)
        with conn.getresponse() as response:
            if response.status != 200:
                return False, {}
            models = json.loads(response.read(65536))
            if [entry["id"] for entry in models["data"]] != [worker["model"]]:
                return False, {}
        conn.request("GET", "/metrics", headers=headers)
        with conn.getresponse() as response:
            raw = response.read(256 * 1024 + 1)
            return True, vllm_metrics(raw.decode()) if response.status == 200 and len(
                raw
            ) <= 256 * 1024 else {}
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        return False, {}
    finally:
        conn.close()


def collect(keys, previous=None):
    observed_ms = time.time_ns() // 1_000_000
    gpu_data = {row["uuid"]: row for row in nvidia("gpu", GPU_QUERY)}
    processes = nvidia("compute-apps", PROCESS_QUERY)
    result = {
        "host_id": MANIFEST["host_id"],
        "observed_ms": observed_ms,
        "expires_ms": observed_ms + 15_000,
        "hardware_source": "nvidia-smi on Vast.ai host",
        "worker_source": "vLLM Prometheus metrics",
        "workers": {},
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        status = list(pool.map(data_get, WORKERS, keys))
    for worker, (online, metrics) in zip(WORKERS, status, strict=True):
        gpu = gpu_data.get(worker["gpu_uuid"])
        row = {
            "online": online and gpu is not None,
            "gpu": gpu,
            "vllm": metrics,
            "compute_processes": [p for p in processes if p["gpu_uuid"] == worker["gpu_uuid"]],
        }
        if previous:
            before = previous["workers"][worker["id"]]
            elapsed = (observed_ms - previous["observed_ms"]) / 1000
            rates = {}
            for label in COUNTERS.values():
                old, new = before["vllm"].get(label), metrics.get(label)
                rates[label + "_per_second"] = (
                    (new - old) / elapsed
                    if before["online"]
                    and row["online"]
                    and 0 < elapsed <= 15
                    and old is not None
                    and new is not None
                    and new >= old
                    else None
                )
            row["interval_rates"] = rates
        result["workers"][worker["id"]] = row
    return result


def serve(keys, interval):
    latest = None
    stopped = threading.Event()

    def sample():
        nonlocal latest
        while not stopped.is_set():
            start = time.monotonic()
            try:
                latest = collect(keys, latest)
            except (OSError, ValueError, subprocess.SubprocessError):
                latest = None
            stopped.wait(max(0, interval - (time.monotonic() - start)))

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def log_message(self, *_):
            pass

        def do_GET(self):
            row = latest
            if self.path != "/telemetry":
                self.send_error(404)
            elif row is None or row["expires_ms"] <= time.time_ns() // 1_000_000:
                self.send_error(503, "Telemetry unavailable or stale")
            else:
                body = json.dumps(row, allow_nan=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 18082), Handler) as server:
        sampler = threading.Thread(target=sample, daemon=True)
        sampler.start()
        try:
            server.serve_forever()
        finally:
            stopped.set()
            sampler.join(timeout=8)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--samples", type=int, default=1, help="0 continuously updates an output file")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 0.25 <= args.interval <= 15 or args.samples < 0 or args.samples == 0 and args.output is None:
        parser.error("Use an interval of 0.25–15 seconds. Continuous collection requires an output file.")
    keys = credentials(local_settings())
    if args.serve:
        serve(keys, args.interval)
        return
    previous = None
    index = 0
    while args.samples == 0 or index < args.samples:
        started = time.monotonic()
        observed = collect(keys, previous)
        previous = observed
        row = json.dumps(observed, allow_nan=False)
        if args.output:
            temporary = args.output.with_suffix(".tmp")
            temporary.write_text(row + "\n")
            temporary.replace(args.output)
        else:
            print(row, flush=True)
        index += 1
        if args.samples == 0 or index < args.samples:
            time.sleep(max(0, args.interval - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
