"""Install and control the two loopback services on the Vast.ai container."""

import argparse
import concurrent.futures
import http.client
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = json.loads(Path(os.environ.get("NETCOMPUTE_WORKER_MANIFEST", ROOT / "workers.json")).read_text())
WORKERS = MANIFEST["workers"]
VENV = Path("/venv/main/bin")
MONITOR = "netcompute-vast-telemetry"
SUPERVISOR_CONFIG = Path("/etc/supervisor/conf.d/netcompute-dual-gpu.conf")


def local_settings():
    settings = {}
    file = ROOT / "environment"
    if file.exists():
        if stat.S_IMODE(file.stat().st_mode) & 0o077:
            raise SystemExit("Set the environment file mode to 0600.")
        for line in file.read_text().splitlines():
            if line and not line.startswith("#"):
                key, value = line.split("=", 1)
                settings[key] = value
    return settings | os.environ


def credentials(settings):
    keys = [settings.get(f"NETCOMPUTE_GPU{index}_BEARER", "") for index in range(len(WORKERS))]
    if len(set(keys)) != 2 or any(len(key) < 32 or not key.isascii() or not key.isalnum() for key in keys):
        raise SystemExit("Configure two distinct, alphanumeric worker keys of at least 32 characters.")
    return keys


def supervisor(*args, check=True):
    return subprocess.run(["supervisorctl", *args], check=check)


def cache_path(settings):
    return Path(settings.get("NETCOMPUTE_HF_CACHE", "/dev/shm/netcompute-hf"))


def checkpoint_present(worker, cache):
    snapshot = (
        cache / ("models--" + worker["checkpoint"].replace("/", "--")) / "snapshots" / worker["revision"]
    )
    try:
        index = json.loads((snapshot / "model.safetensors.index.json").read_text())
        shards = set(index["weight_map"].values())
        return bool(shards) and all(
            (snapshot / name).is_file()
            for name in shards | {"config.json", "tokenizer.json", "tokenizer_config.json"}
        )
    except (OSError, KeyError, ValueError):
        return False


def download(settings):
    from huggingface_hub import snapshot_download

    cache = cache_path(settings)
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    unstaged = [worker for worker in WORKERS if not checkpoint_present(worker, cache)]
    missing = sum(worker["download_bytes"] for worker in unstaged)
    if missing and shutil.disk_usage(cache).free < missing + 2 * 1024**3:
        raise SystemExit("Insufficient cache space for the pinned checkpoints and 2 GiB headroom.")

    def fetch(worker):
        path = snapshot_download(
            worker["checkpoint"],
            revision=worker["revision"],
            cache_dir=cache,
            token=False,
            allow_patterns=["*.safetensors", "*.json", "merges.txt", "LICENSE", "chat_template.jinja"],
            max_workers=2,
        )
        print(f"Staged {worker['checkpoint']} at {Path(path).name}", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(fetch, unstaged))


def serve(index, settings):
    worker = WORKERS[index]
    env = os.environ | {
        "CUDA_VISIBLE_DEVICES": worker["gpu_uuid"],
        "HF_HUB_CACHE": str(cache_path(settings)),
        "HF_HUB_OFFLINE": "1",
        "OMP_NUM_THREADS": "1",
        "VLLM_API_KEY": credentials(settings)[index],
    }
    args = [
        str(VENV / "vllm"),
        "serve",
        worker["checkpoint"],
        "--revision",
        worker["revision"],
        "--tokenizer-revision",
        worker["revision"],
        "--served-model-name",
        worker["model"],
        "--host",
        "127.0.0.1",
        "--port",
        str(worker["port"]),
        "--tensor-parallel-size",
        "1",
        "--pipeline-parallel-size",
        "1",
        "--max-model-len",
        str(MANIFEST["context_tokens"]),
        "--max-num-seqs",
        str(MANIFEST["max_num_seqs"]),
        "--gpu-memory-utilization",
        str(MANIFEST["gpu_memory_utilization"]),
        "--load-format",
        "safetensors",
        "--enforce-eager",
        "--generation-config",
        "vllm",
        "--no-enable-log-requests",
        "--enable-auto-tool-choice",
        "--tool-call-parser",
        "hermes",
    ]
    if worker["reasoning_parser"]:
        args += ["--reasoning-parser", worker["reasoning_parser"]]
    os.execve(args[0], args, env)


def health(settings, forwarded=False):
    keys = credentials(settings)
    success = True
    for worker, key in zip(WORKERS, keys, strict=True):
        port = worker["forwarded_port"] if forwarded else worker["port"]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/health")
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError("unhealthy")
                response.read(1024)
            conn.request("GET", "/v1/models", headers={"Authorization": f"Bearer {key}"})
            with conn.getresponse() as response:
                ready = response.status == 200 and [
                    entry["id"] for entry in json.loads(response.read(65536))["data"]
                ] == [worker["model"]]
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            ready = False
        finally:
            conn.close()
        print(f"{worker['id']} {'ready' if ready else 'unavailable'}")
        success &= ready
    return success


def start(settings):
    credentials(settings)
    if os.environ.get("CONTAINER_ID") != str(MANIFEST["instance_id"]):
        raise SystemExit(f"The deployment is pinned to Vast.ai instance {MANIFEST['instance_id']}.")
    visible_uuids = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader"], text=True
    ).splitlines()
    if set(visible_uuids) != {worker["gpu_uuid"] for worker in WORKERS}:
        raise SystemExit("Visible GPU UUIDs do not match the manifest.")
    groups = []
    for index, worker in enumerate(WORKERS):
        groups.append(
            f"[program:{worker['id']}]\n"
            f"command={VENV / 'python'} {ROOT / 'deploy.py'} serve {index}\n"
            "autostart=false\nautorestart=false\nstartsecs=5\nstartretries=0\n"
            "stopasgroup=true\nkillasgroup=true\nstopwaitsecs=35\nredirect_stderr=true\n"
            f"stdout_logfile=/var/log/portal/{worker['id']}.log\n"
            "stdout_logfile_maxbytes=8MB\nstdout_logfile_backups=1\n"
        )
    cache = cache_path(settings)
    for worker in WORKERS:
        if not checkpoint_present(worker, cache):
            raise SystemExit(f"Run stage-models.sh to complete {worker['checkpoint']} before starting.")
    groups.append(
        f"[program:{MONITOR}]\n"
        f"command={VENV / 'python'} {ROOT / 'telemetry.py'} --serve\n"
        "autostart=false\nautorestart=false\nstartsecs=5\nstartretries=0\n"
        "stopasgroup=true\nkillasgroup=true\nredirect_stderr=true\n"
        f"stdout_logfile=/var/log/portal/{MONITOR}.log\n"
        "stdout_logfile_maxbytes=1MB\nstdout_logfile_backups=1\n"
    )
    SUPERVISOR_CONFIG.write_text("\n".join(groups))
    supervisor("reread")
    supervisor("update", *(worker["id"] for worker in WORKERS), MONITOR)
    for service in [*(worker["id"] for worker in WORKERS), MONITOR]:
        status = subprocess.run(["supervisorctl", "status", service], capture_output=True, text=True)
        if " RUNNING " not in status.stdout:
            supervisor("start", service, check=False)
    deadline = time.monotonic() + 210
    while time.monotonic() < deadline:
        if health(settings):
            return
        time.sleep(8)
    supervisor("status", *(worker["id"] for worker in WORKERS), check=False)
    raise SystemExit("Readiness timed out. Inspect each service log before retrying.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["stage", "start", "serve", "stop", "status", "health"])
    parser.add_argument("index", type=int, nargs="?", choices=[0, 1])
    parser.add_argument("--forwarded", action="store_true")
    args = parser.parse_args()
    settings = local_settings()
    if args.action == "stage":
        download(settings)
    elif args.action == "start":
        start(settings)
    elif args.action == "serve":
        if args.index is None:
            parser.error("serve requires the worker index")
        serve(args.index, settings)
    elif args.action == "health":
        sys.exit(not health(settings, args.forwarded))
    else:
        supervisor(args.action, *(worker["id"] for worker in WORKERS), MONITOR)


if __name__ == "__main__":
    main()
