"""Consumer preflight against an isolated export of the actual gateway and scheduler.

No scheduler doubles, provider credentials, external inference, merges or deployment.
The source export is not a combined Git revision; its provenance is logged separately.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import uuid
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

from jsonschema import Draft202012Validator, FormatChecker
from playwright.sync_api import sync_playwright, expect
import server

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-tree", type=Path, required=True)
    parser.add_argument("--scheduler-revision", required=True)
    parser.add_argument("--runtime-revision", required=True)
    args = parser.parse_args()
    root = args.source_tree.resolve()
    sys.path.insert(0, str(root / "tooling"))
    from inferentienet.gateway import start_all
    from inferentienet.model import load_world
    from inferentienet.providers.gateway_runtime import request_json
    from inferentienet import admission

    assert Path(admission.__file__).resolve().is_relative_to(root)
    world = load_world()
    print("Source export, not a combined Git revision:", flush=True)
    print("Scheduler:", args.scheduler_revision, flush=True)
    print("Runtime:", args.runtime_revision, flush=True)
    print("Policy catalogue:", world.policy.version, flush=True)
    orgs = tuple(world.network.organisations)
    clients = {org: secrets.token_urlsafe(32) for org in orgs}
    peers = {org: secrets.token_urlsafe(32) for org in orgs}
    critical = {org: "" for org in orgs}
    # Match the documented strict startup defaults. No injected scheduler/policy test double.
    started = start_all(
        world,
        use_default_ports=False,
        runtime_options=dict(mode="fair-share", execution_mode="mock", creds=(clients, peers, critical)),
    )
    try:
        urls = {gw.org: f"http://127.0.0.1:{httpd.server_port}" for gw, httpd, _ in started}
        assert len(urls) == 4
        print("PASS four actual strict mock gateways started with real admission module", flush=True)
        origin = urls["uitvoering"]
        sentinel = "SYNTHETIC-CONTENT-DO-NOT-DISPLAY"
        body = {"model": "auto", "messages": [{"role":"user","content":sentinel}], "max_tokens": 64}
        cases = []
        def call(org, path, headers, payload=body):
            rid, aid = str(uuid.uuid4()), str(uuid.uuid4())
            status, reply, _ = request_json(
                urls[org]+path, payload,
                {**headers,"X-Request-Id":rid,"X-Attempt-Id":aid},
                timeout=15,
            )
            state = reply.get("state")
            reason = reply.get("reason_code")
            print("OBS", org, path, status, state, reason, flush=True)
            cases.append((rid, aid, status, state, reason))
            return status, state, reason, rid, aid
        status, state, _, local_rid, local_aid = call(
            "uitvoering", "/v1/chat/completions",
            {"Authorization":"Bearer "+clients["uitvoering"],"X-Data-Class":"bijzonder"},
        )
        assert (status,state)==(200,"completed"), "Local-only mock request did not complete"
        status, state, _, fed_rid, fed_aid = call(
            "provincie", "/federation/v1/chat/completions",
            {"Authorization":"Bearer "+peers["ministerie"], "X-Origin-Org":"ministerie",
             "X-Target-Site":"prov-dc1", "X-Data-Class":"openbaar"},
            {**body,"model":"nl-klein-8b"},
        )
        assert (status,state)==(200,"completed"), "Permitted direct federative mock request did not complete"
        status, state, reason, denied_rid, denied_aid = call(
            "provincie", "/federation/v1/chat/completions",
            {"Authorization":"Bearer "+peers["ministerie"],"X-Origin-Org":"ministerie",
             "X-Target-Site":"prov-dc1","X-Data-Class":"bijzonder"},
            {**body,"model":"nl-klein-8b"},
        )
        assert (status,state,reason)==(403,"rejected","policy_denied")
        print("PASS actual local-only, allowed peer and denied sensitive peer requests", flush=True)
        status, state, reason, auto_rid, auto_aid = call(
            "gemeenten", "/v1/chat/completions",
            {"Authorization":"Bearer "+clients["gemeenten"],"X-Data-Class":"vertrouwelijk"},
            {**body,"model":"nl-middel-32b"},
        )
        auto_completed = (status,state)==(200,"completed")
        if auto_completed:
            print("PASS original gateway automatically dispatched a nonlocal model request",flush=True)
        else:
            print("BLOCKED automatic origin-to-peer routing:",status,state,reason,flush=True)
        status, snap, _ = request_json(origin+"/demo/v1/snapshot")
        assert status==200 and snap["fixture"] is False
        Draft202012Validator(server.SCHEMA, format_checker=FormatChecker()).validate(snap)
        server.validate(snap)
        assert snap["routing_mode"]=="fair-share"
        assert len(snap["organisations"])==4 and len(snap["providers"])==5
        raw=json.dumps(snap)
        assert sentinel not in raw and "[gesimuleerd] Antwoord" not in raw
        assert not any(token in raw for token in [*clients.values(),*peers.values()])
        assert not any(r["execution_mode"]=="live" and r["state"]=="completed" for r in snap["requests"])
        rows={r["attempt_id"]:r for r in snap["requests"]}
        assert rows[local_aid]["origin_org"]=="uitvoering" and rows[local_aid]["state"]=="completed"
        assert rows[fed_aid]["origin_org"]=="ministerie" and rows[fed_aid]["state"]=="completed"
        assert rows[denied_aid]["state"]=="rejected"
        assert rows[auto_aid]["origin_org"]=="gemeenten"
        if auto_completed:
            assert rows[auto_aid]["state"]=="completed"
            selected=next(p for p in snap["providers"] if p["id"]==rows[auto_aid]["provider_id"])
            assert selected["owner_org"] not in (None,"gemeenten")
            print("PASS auto-dispatched attempt recorded on a peer organisation",flush=True)

        gp=next(p for p in snap["providers"] if p["id"]=="greenpt-eu")
        assert gp["status"]=="unconfigured" and gp["capacity"]["physical_gpu_count"] is None
        print("PASS actual producer snapshot conforms to Draft 2020-12 and dashboard validation; no content or credentials", flush=True)
        print("OBS snapshot policy:", snap["policy_version"], "code revision:", snap["commit_sha"], flush=True)
        print("OBS attempt policy versions:", sorted({r["policy_version"] for r in snap["requests"]}), flush=True)
        print("OBS completed",sum(r["state"]=="completed" for r in snap["requests"]),
              "rejected",sum(r["state"]=="rejected" for r in snap["requests"]),flush=True)
        httpd=ThreadingHTTPServer(("127.0.0.1",0),server.make_handler("runtime",server.runtime_endpoint(origin)))
        thread=threading.Thread(target=httpd.serve_forever,daemon=True)
        thread.start()
        try:
            base=f"http://127.0.0.1:{httpd.server_port}"
            with urlopen(base+"/api/snapshot",timeout=5) as response:
                payload=json.load(response)
            assert payload["source"]=="runtime" and not payload["snapshot"]["fixture"]
            with sync_playwright() as pw:
                chrome_path=os.environ.get("CHROME_EXECUTABLE","/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
                browser=pw.chromium.launch(headless=True,**({"executable_path":chrome_path} if Path(chrome_path).exists() else {}))
                page=browser.new_page(viewport={"width":1440,"height":1100},device_scale_factor=1)
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.goto(base)
                expect(page.locator("#notice")).to_contain_text("RUNTIME")
                expect(page.locator("#source-name")).to_have_text("Runtimebron")
                expect(page.locator("#metadata")).to_contain_text("fair-share")
                expect(page.locator("#orgs .org")).to_have_count(4)
                expect(page.locator("#cloud")).to_contain_text("Niet geconfigureerd")
                expect(page.locator("#requests")).to_contain_text(local_rid)
                expect(page.locator("#requests")).to_contain_text(fed_rid)
                expect(page.locator("#requests")).to_contain_text(denied_rid)
                expect(page.locator("#requests")).to_contain_text(auto_rid)
                expect(page.locator("#decisions")).to_contain_text("Lokaal")
                expect(page.locator("#decisions")).to_contain_text("Rechtstreekse federatie")
                expect(page.locator("#decisions")).to_contain_text("Geweigerd")
                assert sentinel not in page.locator("body").inner_text()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                page.screenshot(path=str(HERE/"evidence/portal/runtime-real-mock-wide.png"),animations="disabled")
                page.locator('.navigation a[href="/routering"]').click()
                expect(page.locator("#routes")).to_be_visible()
                page.screenshot(path=str(HERE/"evidence/portal/runtime-real-mock-routes.png"),animations="disabled")
                mobile=browser.new_page(viewport={"width":390,"height":844},device_scale_factor=1,is_mobile=True,has_touch=True)
                mobile.goto(base)
                expect(mobile.locator("#notice")).to_contain_text("RUNTIME")
                assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                mobile.screenshot(path=str(HERE/"evidence/portal/runtime-real-mock-mobile.png"),animations="disabled")
                assert not errors, errors
                browser.close()
            print("PASS actual runtime snapshot via dashboard HTTP and Chromium, desktop/mobile, no browser errors",flush=True)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)
    finally:
        for gw,httpd,_ in started:
            httpd.shutdown()
            httpd.server_close()
            gw.runtime.close()
    print("PREFLIGHT PASS: real source components, mock inference only, not a combined-release certification.",flush=True)
    if not auto_completed:
        print("LIMITATION: automatic nonlocal request did not complete; direct peer seam and dashboard only.",flush=True)


if __name__=="__main__":
    main()
