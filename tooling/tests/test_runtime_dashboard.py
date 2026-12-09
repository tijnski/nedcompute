"""Optional cross-agent check against real local mock gateways and dashboard proxy."""

import importlib.util
import json
import os
import secrets
import subprocess
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from inferentienet.gateway import start_all
from inferentienet.httpjson import request_json
from inferentienet.providers.backends import DEMO_MESSAGES

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "submissions/fairshare/dashboard/server.py"
ORGS = ("ministerie", "uitvoering", "provincie", "gemeenten")


def test_runtime_dashboard_proxy_and_optional_browser(world, monkeypatch):
    pytest.importorskip("inferentienet.admission", reason="agent 1 not present on isolated branch")
    if not DASHBOARD.is_file():
        pytest.skip("agent 3 dashboard not present on isolated branch")
    monkeypatch.syspath_prepend(str(DASHBOARD.parent))
    spec = importlib.util.spec_from_file_location("onegov_dashboard_server", DASHBOARD)
    dashboard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dashboard)
    client = {org: secrets.token_urlsafe(32) for org in ORGS}
    peer = {org: secrets.token_urlsafe(32) for org in ORGS}
    started = start_all(
        world,
        use_default_ports=False,
        runtime_options=dict(creds=(client, peer, {org: "" for org in ORGS}), mode="fair-share"),
    )
    urls = {g.org: f"http://127.0.0.1:{s.server_address[1]}" for g, s, _ in started}
    proxy = None
    try:
        sent = {}
        for org, classification, expected in (
            ("uitvoering", "bijzonder", "lokaal"),
            ("gemeenten", "vertrouwelijk", "federatie"),
        ):
            request_id, attempt_id = str(uuid.uuid4()), str(uuid.uuid4())
            body = {
                "model": "auto",
                "messages": [{"role": "user", "content": "SYNTHETIC-DEMO-NOT-METADATA"}],
                "max_tokens": 64,
            }
            headers = {
                "Authorization": "Bearer " + client[org],
                "X-Data-Class": classification,
                "X-Request-Id": request_id,
                "X-Attempt-Id": attempt_id,
            }
            code, response, _ = request_json(urls[org] + "/v1/chat/completions", body, headers)
            assert code == 200 and response["routing"]["outcome"] == expected
            sent[attempt_id] = "completed"
        rejected_id = str(uuid.uuid4())
        code, _, _ = request_json(
            urls["gemeenten"] + "/v1/chat/completions",
            {"model": "gemma4", "messages": DEMO_MESSAGES, "max_tokens": 64},
            {
                "Authorization": "Bearer " + client["gemeenten"],
                "X-Data-Class": "openbaar",
                "X-Demo-Profile": "greenpt-public",
                "X-Request-Id": str(uuid.uuid4()),
                "X-Attempt-Id": rejected_id,
            },
        )
        assert code == 503
        sent[rejected_id] = "rejected"
        proxy = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            dashboard.make_handler("runtime", dashboard.runtime_endpoint(urls["ministerie"])),
        )
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{proxy.server_port}"
        code, envelope, _ = request_json(base + "/api/snapshot")
        assert code == 200 and envelope["source"] == "runtime"
        snap = envelope["snapshot"]
        assert not snap["fixture"] and snap["policy_version"] == world.policy.version
        schema = json.loads((ROOT / "submissions/fairshare/contracts/snapshot.schema.json").read_text())
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(snap)
        assert {r["attempt_id"]: r["state"] for r in snap["requests"]} == sent
        assert all(r["execution_mode"] == "mock" for r in snap["requests"] if r["state"] == "completed")
        assert "SYNTHETIC-DEMO-NOT-METADATA" not in json.dumps(snap)
        assert all(token not in json.dumps(snap) for token in [*client.values(), *peer.values()])
        assert request_json(base + "/api/snapshot", {})[0] == 405
        browser_python = os.environ.get("ONEGOV_DASHBOARD_BROWSER_PYTHON")
        if browser_python:
            script = """
import os, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
with sync_playwright() as pw:
    default_chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
    chrome = os.environ.get('CHROME_EXECUTABLE', default_chrome)
    options = {'executable_path': chrome} if Path(chrome).exists() else {}
    browser = pw.chromium.launch(headless=True, **options)
    page = browser.new_page(viewport={'width': 1440, 'height': 1100})
    errors = []
    page.on('pageerror', lambda exc: errors.append(str(exc)))
    page.goto(sys.argv[1])
    expect(page.locator('#top-source')).to_have_text('Runtime · actueel', timeout=10000)
    expect(page.locator('#orgs .org')).to_have_count(4)
    expect(page.locator('#cloud')).to_contain_text('Niet geconfigureerd')
    page.get_by_role('link', name='Routering', exact=True).first.click()
    expect(page.locator('#decisions')).to_be_visible()
    expect(page.locator('#decisions')).to_contain_text('Lokaal')
    expect(page.locator('#decisions')).to_contain_text('Rechtstreekse federatie')
    expect(page.locator('#decisions')).to_contain_text('Geweigerd')
    assert 'SYNTHETIC-DEMO-NOT-METADATA' not in page.locator('body').inner_text()
    assert not errors, errors
    print('Actual gateway -> dashboard proxy -> Chromium PASS', browser.version)
    browser.close()
"""
            subprocess.run([browser_python, "-c", script, base], check=True, timeout=30)
    finally:
        if proxy:
            proxy.shutdown()
            proxy.server_close()
        for g, s, _ in started:
            s.shutdown()
            s.server_close()
            g.runtime.close()
