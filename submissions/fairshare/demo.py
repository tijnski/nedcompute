"""OneGov offline jury demo with four simulated government organisations."""

import argparse
import json
import os
import secrets
import ssl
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
    parser.add_argument("--browser-check", action="store_true", help="verify the secure dashboard in Chromium")
    parser.add_argument("--legacy", action="store_true", help="select only the bearer-authenticated mock profile")
    parser.add_argument(
        "--evaluation-dir", type=Path, default=ROOT / "evidence/integration/aef7b9a/scenarios"
    )
    args = parser.parse_args()
    if args.browser_check and args.legacy:
        parser.error("--browser-check is for the hybrid demo")
    if not args.legacy:
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).set_groups("X25519MLKEM768")
        except (AttributeError, ValueError, ssl.SSLError):
            parser.error("hybrid mode requires Python 3.15 with OpenSSL support for X25519MLKEM768")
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
        if args.legacy:
            print(f"Dashboard {dashboard_url}/", flush=True)
        if args.legacy and not args.check_only:
            print("Press Ctrl+C to stop the demo.", flush=True)
            threading.Event().wait()
    except KeyboardInterrupt:
        return
    finally:
        if dashboard:
            stop(dashboard)
        for server in servers.values():
            stop(server)
        for gateway in gateways.values():
            gateway.runtime.close()

    if args.legacy:
        return

    from inferentienet.secure_runtime.demo import demo as secure_demo

    def secure_dashboard(secure_urls, _snapshot, result):
        require(
            result["receipt_count"] == 4 and result["hybrid_checkpoint_attestations"] == 3,
            "four hybrid runtime receipts and three checkpoint votes",
        )
        endpoint = runtime_endpoint(secure_urls["ministerie"])
        handler = make_handler("runtime", endpoint, reports)
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as viewer:
            threading.Thread(target=viewer.serve_forever, daemon=True).start()
            try:
                url = f"http://127.0.0.1:{viewer.server_port}"
                code, envelope, _ = request_json(url + "/api/snapshot")
                require(code == 200 and envelope["source"] == "runtime", "dashboard reads hybrid mock runtime")
                Draft202012Validator(SCHEMA, format_checker=FormatChecker()).validate(envelope["snapshot"])
                require(
                    all(entry in envelope["snapshot"]["errors"] for entry in result["dashboard_security_status"]),
                    "dashboard reports the secure runtime's receipt and audit status",
                )
                if args.browser_check:
                    from playwright.sync_api import expect, sync_playwright

                    chrome = Path(os.environ.get(
                        "CHROME_EXECUTABLE", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
                    ))
                    with sync_playwright() as pw:
                        options = {"executable_path": str(chrome)} if chrome.exists() else {}
                        browser = pw.chromium.launch(headless=True, **options)
                        page = browser.new_page()
                        page.goto(url + "/veiligheid")
                        expect(page.locator("#security-profile")).to_be_visible()
                        expect(page.locator("#security-profile")).to_contain_text(
                            "Accepted receipts 4, covered by 3-of-4 checkpoints 4"
                        )
                        snapshot = envelope["snapshot"]
                        reported_security = next(
                            entry["message"] for entry in snapshot["errors"]
                            if entry["code"] == "security_hybrid_profile"
                        )
                        expect(page.locator("#security-profile-message")).to_have_text(reported_security)
                        page.locator('.navigation a[href="/capaciteit"]').click()
                        expect(page.locator('.page[data-path="/capaciteit"]')).to_be_visible()
                        counts = page.locator("#counts .count.total")
                        unique_requests = len({
                            (row["origin_org"], row["request_id"]) for row in snapshot["requests"]
                        })
                        expect(counts.filter(has_text="Zichtbare unieke aanvragen").locator("strong")).to_have_text(
                            str(unique_requests)
                        )
                        expect(counts.filter(has_text="Zichtbare pogingrecords").locator("strong")).to_have_text(
                            str(len(snapshot["requests"]))
                        )
                        expect(page.locator("#portal-profile")).to_have_text("Profiel: Gatewayfederatie")
                        expect(page.locator('.navigation a[data-capability="market"]')).to_be_hidden()
                        expect(page.locator('.navigation a[data-capability="audit"]')).to_be_hidden()
                        browser.close()
                    print("PASS Chromium matches the actual gateway snapshot's status, request counts and profile", flush=True)
                print(f"Hybrid mock dashboard {url}/", flush=True)
                if not args.check_only:
                    print("Press Ctrl+C to stop the demo.", flush=True)
                    threading.Event().wait()
            finally:
                viewer.shutdown()

    print("SECURE MOCK · signed capacity, hybrid TLS and durable receipts", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="onegov-secure-demo-") as directory:
            secure_demo(world, Path(directory) / "state", observe=secure_dashboard)
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
