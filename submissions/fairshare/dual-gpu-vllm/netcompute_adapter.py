"""NetCompute physical worker inventory and fail-closed eligibility preview."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape
from http.server import ThreadingHTTPServer

from deploy import MANIFEST, ROOT, WORKERS, credentials, local_settings
from inferentienet.compute_worker.adapters import LocalHTTP, OpenAIEngine
from inferentienet.compute_worker.worker import Worker
from inferentienet.model import Site, load_world
from inferentienet.router import Request, hard_exclusions

TELEMETRY_URL = f"http://127.0.0.1:{MANIFEST.get('telemetry_forwarded_port', 18082)}"


def build_workers():
    workers = {}
    for config, key in zip(WORKERS, credentials(local_settings()), strict=True):
        worker_id = config["id"]
        workers[worker_id] = Worker(
            site=worker_id,
            model=config["model"],
            digest=config["revision"],
            adapter=OpenAIEngine(LocalHTTP(f"http://127.0.0.1:{config['forwarded_port']}", key), "vllm"),
            hardware={
                "accelerator": config["gpu_name"],
                "physical_host_id": MANIFEST["host_id"],
                "gpu_uuid": config["gpu_uuid"],
                "vram_bytes": config["vram_mib"] * 1024**2,
                "jurisdiction": MANIFEST["jurisdiction"],
                "source": MANIFEST["jurisdiction_source"],
            },
            version=MANIFEST["runtime_version"],
            context=MANIFEST["context_tokens"],
        )
    return workers


def policy_exclusions(world, worker_id):
    # Only assert the location verified in the provisioning manifest. No ZDR claim.
    # This candidate record never enters the ordinary government catalogue.
    properties = frozenset({"eu_jurisdiction"}) if MANIFEST["jurisdiction"] == "DE" else frozenset()
    site = Site(
        id=worker_id,
        name=worker_id,
        owner=None,
        kind="commercieel",
        gpus=1,
        speed_factor=1,
        models=(),
        tariff_eur_per_gpu_hour=0,
        kwh_per_gpu_hour=0,
        accepts_data_classes=("openbaar",),
        accepts_tiers=("interactief",),
        max_external_share=1,
        properties=properties,
        availability=(),
    )
    return {
        label: hard_exclusions(
            Request("gemeenten", "interactief", label, "chat", 100, 64), site, "commercieel", world
        )
        for label in world.policy.data_classes
    }


class PhysicalInventory:
    def __init__(self):
        self.workers = build_workers()
        world = load_world()
        self.exclusions = {worker: policy_exclusions(world, worker) for worker in self.workers}
        self.transport = LocalHTTP(TELEMETRY_URL)

    def snapshot(self):
        try:
            telemetry = self.transport.read("/telemetry")
            if telemetry["host_id"] != MANIFEST["host_id"] or not (
                telemetry["observed_ms"] <= time.time_ns() // 1_000_000 < telemetry["expires_ms"]
            ):
                telemetry = None
        except (OSError, KeyError, ValueError):
            telemetry = None
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(Worker.inventory, self.workers.values()))
        for row, config in zip(rows, WORKERS, strict=True):
            hardware = row["hardware"]
            observation = telemetry["workers"].get(row["worker_id"], {}) if telemetry else {}
            gpu = observation.get("gpu") or {}
            row.update(
                candidate=True,
                enrolled=False,
                hybrid_verified=False,
                available_slots=0,
                online=row["online"]
                and observation.get("online") is True
                and gpu.get("uuid") == hardware["gpu_uuid"],
                nvidia=observation if gpu.get("uuid") == hardware["gpu_uuid"] else None,
                telemetry_observed_ms=telemetry["observed_ms"] if telemetry else None,
                checkpoint=config["checkpoint"],
                quantization=MANIFEST["artifact_format"],
                policy_exclusions=self.exclusions[row["worker_id"]],
            )
        return {
            "host": {
                "id": MANIFEST["host_id"],
                "jurisdiction": MANIFEST["jurisdiction"],
                "gpu_count": len(WORKERS),
                "vram_mib": sum(worker["vram_mib"] for worker in WORKERS),
                "usd_per_host_hour_observed": MANIFEST.get("usd_per_host_hour_observed", 0.30),
            },
            "workers": rows,
            "latest": None,
            "counts": {},
        }


def portal(inventory, port):
    # Import the existing portal modules via PYTHONPATH from the physical-runtime worktree.
    from portal_shell import footer, header
    from server import make_handler, portal_configuration

    config = portal_configuration("fixture")
    config["capabilities"]["compute"] = {"available": True}
    base_handler = make_handler("fixture", None)
    country = {"DE": "Duitsland", "KR": "Zuid-Korea"}.get(MANIFEST["jurisdiction"], MANIFEST["jurisdiction"])
    page = f"""<!doctype html>
<html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rekeninfrastructuur | NetCompute</title>
<link rel="stylesheet" href="/style.css"><script type="module" src="/vast-workers.js"></script>
</head><body>{header("/rekeninfrastructuur", config)}
<main class="wrap compute-page" id="main">
  <h1>Fysieke rekeninfrastructuur</h1>
  <p>Vast.ai · {escape(country)} · {len(WORKERS)} GPU’s</p>
  <p id="compute-health" role="status">Actuele status ophalen…</p>
  <dl id="vast-host" class="compute-facts"></dl>
  <div id="workers" class="compute-grid"></div>
  <section class="compute-run" aria-labelledby="route-title">
    <div><h2 id="route-title">Routering geblokkeerd</h2>
    <p>Het NetCompute-beleid vereist een EU-locatie en zero data retention voor commerciële verwerking.
       Deze werkers zijn zichtbaar voor beheer en wachten op inschrijving.</p></div>
  </section>
</main>{footer()}</body></html>""".encode()

    class Handler(base_handler):
        def do_GET(self):
            if not self.local_host():
                return super().do_GET()
            if self.path == "/rekeninfrastructuur":
                self.send_bytes(200, page, "text/html; charset=utf-8")
            elif self.path == "/api/config":
                self.json(200, config)
            elif self.path == "/api/compute/v1":
                self.json(200, inventory.snapshot())
            elif self.path == "/vast-workers.js":
                self.send_bytes(
                    200, (ROOT / "vast-workers.js").read_bytes(), "text/javascript; charset=utf-8"
                )
            else:
                super().do_GET()

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as http:
        print(f"http://127.0.0.1:{http.server_port}/rekeninfrastructuur", flush=True)
        http.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dashboard-port", type=int)
    args = parser.parse_args()
    inventory = PhysicalInventory()
    if args.dashboard_port:
        portal(inventory, args.dashboard_port)
    else:
        print(json.dumps(inventory.snapshot(), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
