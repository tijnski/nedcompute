"""OneGov offline jury demo with four simulated government organisations."""

import argparse
import json
import secrets
import sys
import tempfile
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from inferentienet.gateway import make_server, start_all
from inferentienet.model import load_world
from inferentienet.post_quantum.integration_demo import run_demo as run_hybrid_demo
from inferentienet.providers.gateway_runtime import request_json
from submissions.fairshare.trust.demo import run_demo as run_trust_demo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEMO_TEXT = "SYNTHETIC-DEMO-CONTENT"


def require(condition, label):
    if not condition:
        raise RuntimeError(label)
    print(f"PASS {label}", flush=True)


def stop(server):
    server.shutdown()
    server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="exit after the demo's checks")
    parser.add_argument(
        "--evaluation-dir", type=Path, default=ROOT / "evidence/integration/1a9ed44/scenarios"
    )
    args = parser.parse_args()
    sys.path.insert(0, str(HERE / "dashboard"))
    from server import SCHEMA, load_evaluation, make_handler, runtime_endpoint

    print("OFFLINE DEMO · deterministic mock inference · synthetic organisations", flush=True)
    reports = load_evaluation(args.evaluation_dir)
    require(len(reports["scenarios"]) >= 3, "scenario reports available to the dashboard")
    world = load_world()
    orgs = world.network.organisations
    clients = {org: secrets.token_urlsafe(32) for org in orgs}
    peers = {org: secrets.token_urlsafe(32) for org in orgs}
    started = start_all(
        world,
        use_default_ports=False,
        runtime_options=dict(
            mode="fair-share", execution_mode="mock", creds=(clients, peers, dict.fromkeys(orgs, ""))
        ),
    )
    gateways = {gateway.org: gateway for gateway, _, _ in started}
    servers = {gateway.org: server for gateway, server, _ in started}
    urls = {org: f"http://127.0.0.1:{server.server_port}" for org, server in servers.items()}
    dashboard = None

    def send(org, path, classification, model="auto", **headers):
        body = {"model": model, "messages": [{"role": "user", "content": DEMO_TEXT}], "max_tokens": 64}
        auth = {"Authorization": f"Bearer {clients[org]}", **headers}
        return request_json(
            urls[org] + path,
            body,
            {
                **auth,
                "X-Data-Class": classification,
                "X-Request-Id": str(uuid.uuid4()),
                "X-Attempt-Id": str(uuid.uuid4()),
            },
        )

    try:
        require(len(urls) == 4, "four loopback gateways")
        status_url = urls["provincie"] + "/federation/v1/status"
        peer_headers = {"Authorization": f"Bearer {peers['ministerie']}", "X-Origin-Org": "ministerie"}
        require(
            request_json(status_url)[0] == 403 and request_json(status_url, headers=peer_headers)[0] == 200,
            "capacity discovery requires a peer identity",
        )
        chat = "/v1/chat/completions"
        code, result, _ = send("uitvoering", chat, "bijzonder")
        require(code == 200 and result["routing"]["outcome"] == "lokaal", "local-only mock completion")
        code, result, _ = send("gemeenten", chat, "vertrouwelijk", model="nl-middel-32b")
        require(code == 200 and result["routing"]["outcome"] == "federatie", "automatic peer mock completion")
        federation = "/federation/v1/chat/completions"
        code, result, _ = send(
            "provincie", federation, "bijzonder", model="nl-klein-8b",
            **peer_headers, **{"X-Target-Site": "prov-dc1"},
        )
        require(code == 403 and result["reason_code"] == "policy_denied", "local-only payload refused at peer")

        # Stop one actual loopback listener and rediscover it after restart.
        province = servers.pop("provincie")
        port = province.server_port
        stop(province)
        require("prov-dc1" not in gateways["ministerie"].runtime.snapshots(), "offline gateway excluded")
        restarted = make_server(gateways["provincie"], port=port)
        threading.Thread(target=restarted.serve_forever, daemon=True).start()
        servers["provincie"] = restarted
        require("prov-dc1" in gateways["ministerie"].runtime.snapshots(), "restarted gateway rediscovered")

        endpoint = runtime_endpoint(urls["ministerie"])
        dashboard = ThreadingHTTPServer(("127.0.0.1", 0), make_handler("runtime", endpoint, reports))
        threading.Thread(target=dashboard.serve_forever, daemon=True).start()
        dashboard_url = f"http://127.0.0.1:{dashboard.server_port}"
        code, envelope, _ = request_json(dashboard_url + "/api/snapshot")
        require(code == 200 and envelope["source"] == "runtime", "dashboard reads actual mock runtime")
        snapshot = envelope["snapshot"]
        Draft202012Validator(SCHEMA, format_checker=FormatChecker()).validate(snapshot)
        joined = json.dumps(snapshot)
        require(
            snapshot["fixture"] is False
            and len(snapshot["organisations"]) == 4
            and DEMO_TEXT not in joined
            and all(token not in joined for token in (*clients.values(), *peers.values())),
            "valid dashboard snapshot excludes request text and credentials",
        )
        code, displayed, _ = request_json(dashboard_url + "/api/evaluation")
        require(code == 200 and displayed == reports, "dashboard report metrics match verified input")

        with tempfile.TemporaryDirectory(prefix="onegov-trust-") as directory:
            trust = run_trust_demo(directory)
        require(trust["quorum_valid"] and trust["replay_rejected"], "separate signed trust ledger demo")
        hybrid = run_hybrid_demo()
        require(all(hybrid["cases"].values()), "separate hybrid receipts and checkpoint demo")
        print("Signed trust and hybrid checks use temporary synthetic ledgers.", flush=True)
        print(f"Dashboard {dashboard_url}/", flush=True)
        if not args.check_only:
            print("Press Ctrl+C to stop the demo.", flush=True)
            threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        if dashboard:
            stop(dashboard)
        for server in servers.values():
            stop(server)
        for gateway in gateways.values():
            gateway.runtime.close()


if __name__ == "__main__":
    main()
