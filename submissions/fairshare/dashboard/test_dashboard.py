"""Contract and real Chromium browser checks. Run with Python + playwright + jsonschema.

The inherited Agent 3 regression suite, with the same assertions, adapted to the
multi-page portal: a check that needs a visible control first opens that page.
"""
import contextlib
import copy
import datetime as dt
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jsonschema import Draft202012Validator, FormatChecker
from playwright.sync_api import sync_playwright, expect
import server

HERE = Path(__file__).resolve().parent
# The baseline screenshots in evidence/ and evidence/government-ui/ stay untouched as "before".
EVIDENCE = HERE / "evidence" / "portal"
EVIDENCE.mkdir(parents=True, exist_ok=True)
original = json.loads(server.FIXTURE.read_text())
validator = Draft202012Validator(server.SCHEMA, format_checker=FormatChecker())
validator.validate(original)
print("PASS independent Draft 2020-12 fixture validation", flush=True)

# Controlled summaries, not outputs of a ledger/prover run. Unequal heights, timestamps,
# and terminal/nonterminal jobs make accidental cross-source values detectable.
MARKET = {
    "schema_version": "onegov-market/v1", "execution": "secure_loopback_mock",
    "as_of_ms": 1796821200123, "issued": 1499, "balances": {"gemeenten": 600, "ministerie": 899},
    "jobs": [
        {"job": "controlled-settled", "org": "gemeenten", "class": "openbaar", "tier": "batch",
         "site": "prov-dc1", "eligible": ["prov-dc1"], "reason": "accepted", "state": "SETTLED", "escrow": 23, "cost": 23},
        {"job": "controlled-reserved", "org": "ministerie", "class": "openbaar", "tier": "batch",
         "site": None, "eligible": ["min-dc1"], "reason": "accepted", "state": "RESERVED", "escrow": 17, "cost": None},
    ],
    "height": 9, "validators": ["gemeenten", "ministerie", "provincie", "uitvoering"],
    "finalized_by": ["gemeenten", "ministerie", "provincie"], "tx_root": "12" * 48, "state_root": "34" * 32,
    "pressure": {"borrowing_observed": True, "borrowed_from": "provincie",
                 "concurrent_ordinary_market_result": "ACCEPTED", "overloaded_local_job": "DEFERRED",
                 "critical_local_job": "RESERVED", "source": "synthetic_capacity_reservation"},
    "mean_interval_ms": 31.5, "median_finality_ms": 12.5, "observed_transactions_per_second": 8.25,
}
AUDIT = {
    "schema_version": "onegov-confidential-audit/v1", "audience": "public", "execution": "secure_loopback_mock",
    "as_of_ms": 1796734800456,
    "ledger": {"profile": "onegov-audit/v1", "chain": "56" * 32, "height": 17, "validators": 4,
               "finalized_by": ["gemeenten", "ministerie", "provincie"]},
    "circuit": {"id": "usage-batch-v1.bls12-381.groth16.n64.t64", "curve": "bls12-381", "scheme": "groth16",
                "status": "active", "setup": "dev-local-single-party", "vk_sha256": "78" * 32},
    "min_cohort": 5,
    "streams": [
        {"organisation": "gemeenten", "epochs_finalized": 1, "incomplete_intervals": 0, "disclosures": 0,
         "source_pending": False, "proof_status": "verified", "disclosure": None},
        {"organisation": "ministerie", "epochs_finalized": 0, "incomplete_intervals": 0, "disclosures": 0,
         "source_pending": True, "proof_status": "pending", "disclosure": None},
    ],
    "envelopes": [{"stream": "gemeenten", "epoch": 0, "height": 15, "circuit": "usage-batch-v1.bls12-381.groth16.n64.t64",
                   "gap": 0, "source_revision": 1, "proof_bytes": 244, "verified": True}],
    "retention": None,
}
BASE_NAV = ["Overzicht", "Chatdemo", "Organisaties", "Capaciteit", "Routering", "Verrekening", "Veiligheid", "Over dit netwerk"]


def utc(delta=0):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delta)).isoformat(timespec="seconds").replace("+00:00", "Z")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def fetch(url, method="GET", headers=None):
    try:
        with urlopen(Request(url, method=method, headers=headers or {}), timeout=5) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


@contextlib.contextmanager
def dashboard(source, origin=None):
    port = free_port()
    args = [sys.executable, "-B", str(HERE / "server.py"), "--host", "127.0.0.1", "--port", str(port), "--source", source]
    if origin:
        args += ["--runtime-url", origin]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(50):
                try:
                    if fetch(base + "/api/config")[0] == 200:
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Dashboard failed to start")
            yield base
        finally:
            proc.terminate()
            proc.wait(timeout=5)


@contextlib.contextmanager
def mounted_dashboard(source="fixture", origin=None, **summaries):
    """Use the real portal handler with controlled recorded summaries."""
    handler = server.make_handler(source, server.runtime_endpoint(origin) if origin else None, **summaries)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}"
        finally:
            httpd.shutdown()
            thread.join(timeout=3)


def fact_value(page, selector, name):
    term = page.locator(selector).locator("dt").filter(has_text=re.compile("^" + re.escape(name) + "$"))
    expect(term).to_have_count(1)
    return term.locator("..").locator("dd")


def recorded_time(page, name):
    return page.locator(f"#{name}-as-of time[datetime], time#{name}-as-of[datetime]")


def iso_ms(value):
    seconds, milliseconds = divmod(value, 1000)
    at = dt.datetime.fromtimestamp(seconds, dt.timezone.utc) + dt.timedelta(milliseconds=milliseconds)
    return at.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def module_values(page):
    expect(fact_value(page, "#market-summary", "Uitgegeven credits")).to_have_text("1.499")
    expect(fact_value(page, "#market-summary", "Blokhoogte")).to_have_text("9")
    expect(fact_value(page, "#market-summary", "Afgewikkelde opdrachten")).to_have_text("1 van 2")
    expect(fact_value(page, "#audit-summary", "Blokhoogte")).to_have_text("17")
    expect(fact_value(page, "#audit-summary", "Geverifieerde bewijzen")).to_have_text("1 van 1")
    expect(fact_value(page, "#audit-summary", "Vrijgegeven organisaties")).to_have_text("0 van 2")
    for name, summary in (("market", MARKET), ("audit", AUDIT)):
        expect(recorded_time(page, name)).to_have_attribute("datetime", iso_ms(summary["as_of_ms"]))
        expect(page.locator(f"#module-{name}")).to_contain_text("Vastgelegd demomoment")


def capture(page, name, full=False):
    page.screenshot(path=str(EVIDENCE / name), full_page=full, animations="disabled")


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "page has horizontal overflow"


def load(page, base, expected):
    page.goto(base)
    expect(page.locator("#notice")).to_contain_text(expected, timeout=10000)
    no_overflow(page)


def go(page, path):
    """Open a portal page through its navigation link; loaded data and filters are kept."""
    link = page.locator(f'.navigation a[href="{path}"]')
    if not link.is_visible():
        page.locator("#menu-button").click()
    link.click()
    expect(page.locator(f'.page[data-path="{path}"]')).to_be_visible()
    no_overflow(page)


def refresh(page, expected):
    page.locator("#refresh").click()
    expect(page.locator("#notice")).to_contain_text(expected, timeout=10000)
    no_overflow(page)


payload = copy.deepcopy(original)
payload.update(fixture=False, generated_at=utc(), run_id="controlled-contract-test-not-a-provider-run", stale_after_s=60)
for p in payload["providers"]:
    if p["observed_at"] is not None:
        p["observed_at"] = utc()
payload["errors"].append({
    "provider_id": None,
    "code": "security_hybrid_profile",
    "message": "Synthetic runtime profile",
})
validator.validate(payload)
state = {"payload": payload, "status": 200, "calls": [], "raw": None, "redirect": None, "delay": 0}


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        state["calls"].append(self.path)
        time.sleep(state["delay"])
        if self.path != "/demo/v1/snapshot":
            self.send_error(404)
            return
        raw = state["raw"] if state["raw"] is not None else json.dumps(state["payload"]).encode()
        self.send_response(state["status"])
        if state["redirect"]:
            self.send_header("Location", state["redirect"])
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


def update_payload(s):
    validator.validate(s)
    state["payload"] = s


def wording_checks():
    """The deployment's wording table: whole phrases, applied in order; text that could break a page refused."""
    from server import load_wording

    table = HERE.parents[2] / "submissions" / "fairshare" / "huggingface-chat" / "ops" / "wording-public-demo.json"
    wording = load_wording(table)
    assert (b" (fictief)", b"") in wording and all(type(a) is bytes and type(b) is bytes for a, b in wording)
    for wrong in ({"a": "b"}, [["a"]], [["", "b"]], [["a", "b<"]], [["a", 'b"']], [["a\n", "b"]], [[1, "b"]], [["a", "b"]] * 201):
        path = HERE / "evidence" / "portal" / "wording-refused.json"
        path.write_text(json.dumps(wrong))
        try:
            load_wording(path)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {wrong!r}")
        finally:
            path.unlink()
    try:
        load_wording(HERE / "evidence" / "portal" / "wording-missing.json")
    except ValueError:
        pass
    else:
        raise AssertionError("a missing wording file was accepted")


wording_checks()
with sync_playwright() as pw:
    chrome_path = os.environ.get("CHROME_EXECUTABLE", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    launch = {"executable_path": chrome_path} if Path(chrome_path).exists() else {}
    browser = pw.chromium.launch(headless=True, **launch)
    print("Browser Chromium", browser.version, flush=True)
    desktop = browser.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=1)
    errors = []
    desktop.on("pageerror", lambda exc: (errors.append(str(exc)), print("BROWSER ERROR", exc, flush=True)))
    with dashboard("fixture") as base:
        load(desktop, base, "VOORBEELDDATA")
        expect(desktop.locator("#portal-profile")).to_have_text("Profiel: Gatewayfederatie")
        expect(desktop.locator('.navigation a[data-capability="market"]')).to_be_hidden()
        expect(desktop.locator('.navigation a[data-capability="audit"]')).to_be_hidden()
        expect(desktop.locator("#market-status")).to_have_text("Niet gestart in deze sessie")
        expect(desktop.locator("#audit-status")).to_have_text("Niet gestart in deze sessie")
        expect(desktop.locator("#orgs .org")).to_have_count(4)
        expect(desktop.locator("#cloud")).to_contain_text("GreenPT EU")
        expect(desktop.locator("#cloud")).to_contain_text("Niet geconfigureerd")
        expect(desktop.locator("#cloud")).to_contain_text("Geen live connectiviteit geverifieerd")
        expect(desktop.locator("#notice")).to_contain_text("Verouderde historische")
        expect(desktop.locator("#orgs .tag.good")).to_have_count(0)
        expect(desktop.locator("#decisions")).to_contain_text("Rechtstreekse federatie")
        expect(desktop.locator("#decisions")).to_contain_text("Lokaal")
        expect(desktop.locator("#org-profiles")).to_contain_text("Lokale route gekozen")
        expect(desktop.locator("#decisions")).to_contain_text("Geweigerd")
        expect(desktop.locator("#usage-data")).to_contain_text("Onbekend")
        expect(desktop.locator("#share-data")).to_contain_text("Waarvan actief geleend (RWU)")
        expect(desktop.locator("#share-data")).to_contain_text("Afgerond in rekenvenster (RWU)")
        expect(desktop.locator("#comparison")).to_contain_text("Geen fair-share-rapport in deze historische basislijn")
        assert fetch(base + "/api/snapshot", "POST")[0] == 405
        assert fetch(base + "/demo/v1/snapshot")[0] == 404
        assert fetch(base + "/server.py")[0] == 404
        for path in ["/organisaties", "/capaciteit", "/routering", "/verrekening", "/veiligheid", "/over",
                     "/app.js", "/lib.js", "/network.js", "/views.js", "/style.css", "/favicon.svg"]:
            assert fetch(base + path)[0] == 200, path
        for path in ["/routering/", "/routering?x=1", "/index.html", "/security_view.py", "/../server.py", "/api/unknown"]:
            assert fetch(base + path)[0] == 404, path
        assert fetch(base + "/api/security")[1] == b'{"source": "not_configured"}'
        assert fetch(base + "/api/security", "POST")[0] == 405
        assert fetch(base + "/api/snapshot", headers={"Host":"external.invalid"})[0] == 403
        desktop.locator("#matrix-disclosure > summary").click()
        matrix = desktop.locator("#route-overview")
        ministry = matrix.get_by_role("row").filter(has=desktop.get_by_role("rowheader",name="Ministerie",exact=True))
        expect(ministry).to_contain_text("1 gekozen")
        expect(ministry).to_contain_text("1 uitgesloten")
        expect(ministry).to_contain_text("1 geweigerd")
        expect(matrix).to_contain_text("Niet gemeld")
        expect(desktop.locator("#top-source")).to_have_text("Fixture · voorbeelddata")
        matrix.scroll_into_view_if_needed()
        capture(desktop, "fixture-route-matrix.png")
        desktop.evaluate("window.scrollTo(0,0)")
        print("PASS route matrix reports chosen/excluded/denied only; foreign Host rejected", flush=True)
        capture(desktop, "fixture-wide.png")
        capture(desktop, "fixture-full.png", full=True)
        go(desktop, "/routering")
        capture(desktop, "fixture-routing.png")
        desktop.goto(base)
        expect(desktop.locator("#notice")).to_contain_text("VOORBEELDDATA")
        desktop.keyboard.press("Tab")
        assert desktop.evaluate("document.activeElement.className") == "skip"
        desktop.keyboard.press("Enter")
        assert desktop.evaluate("location.hash") == "#main"
        desktop.locator("#refresh").focus()
        desktop.keyboard.press("Enter")
        expect(desktop.locator("#refresh")).to_be_enabled()
        desktop.locator('nav a[href="/routering"]').focus()
        desktop.keyboard.press("Enter")
        assert desktop.evaluate("location.pathname") == "/routering"
        expect(desktop.locator("#routes")).to_be_visible()
        print("PASS fixture, keyboard skip/refresh/navigation, read-only HTTP, historical freshness, route and unknown labels", flush=True)
        desktop.locator("#origin-filter").select_option("uitvoering")
        expect(desktop.locator("#requests article")).to_have_count(1)
        expect(desktop.locator("#requests")).to_contain_text("fixture-request-2")
        expect(desktop.locator("#decisions article")).to_have_count(1)
        expect(desktop.locator("#usage-data tbody tr")).to_have_count(1)
        expect(desktop.locator("#filter-summary")).to_contain_text("1 van 3")
        expect(desktop.locator("#counts .count").first).to_contain_text("3")
        desktop.locator("#mode-filter").select_option("live")
        expect(desktop.locator("#requests")).to_contain_text("Geen pogingrecords voor dit filter")
        expect(desktop.locator("#usage-data")).to_contain_text("voor dit filter")
        desktop.locator("#mode-filter").select_option("")
        desktop.locator("#origin-filter").select_option("")
        expect(desktop.locator("#requests article")).to_have_count(3)
        print("PASS read-only origin/mode filters, details and usage filtered without changing global counts", flush=True)
        mobile = browser.new_page(viewport={"width":390,"height":844}, device_scale_factor=1, is_mobile=True, has_touch=True)
        mobile.on("pageerror", lambda exc: (errors.append(str(exc)), print("BROWSER ERROR", exc, flush=True)))
        load(mobile, base, "VOORBEELDDATA")
        capture(mobile, "fixture-narrow.png")
        mobile.locator("#network").scroll_into_view_if_needed()
        capture(mobile, "fixture-narrow-network.png")
        go(mobile, "/capaciteit")
        mobile.locator("#shares .disclosure > summary").click()
        mobile.locator("#share-data").scroll_into_view_if_needed()
        assert mobile.locator("#share-data .table-wrap").evaluate("(e) => e.scrollWidth > e.clientWidth")
        no_overflow(mobile)
        print("PASS 390px mobile layout, no page overflow, horizontally scrollable share table", flush=True)
        mobile.set_viewport_size({"width":320,"height":700})
        no_overflow(mobile)
        expect(mobile.locator("#top-source")).to_be_visible()
        print("PASS narrow 320px layout and persistent source label", flush=True)
        mobile.close()

    # Configured capabilities determine navigation and the source of each visible value.
    for summaries, profile, optional in [
        ({"market": MARKET}, "Profiel: Computemarkt", ["Computemarkt"]),
        ({"audit": AUDIT}, "Profiel: Audit & privacy", ["Audit & privacy"]),
        ({"market": {}, "audit": AUDIT}, "Profiel: Meerdere profielen · afzonderlijke grootboeken", ["Audit & privacy"]),
        ({"market": MARKET, "audit": AUDIT}, "Profiel: Meerdere profielen · afzonderlijke grootboeken", ["Computemarkt", "Audit & privacy"]),
    ]:
        with mounted_dashboard(**summaries) as base:
            load(desktop, base, "VOORBEELDDATA")
            expect(desktop.locator("#portal-profile")).to_have_text(profile)
            nav = desktop.get_by_role("navigation", name="Hoofdnavigatie")
            expect(nav.get_by_role("link")).to_have_text(BASE_NAV[:-1] + optional + BASE_NAV[-1:])
            for name in ("market", "audit"):
                supplied = summaries.get(name)
                if supplied:
                    expect(recorded_time(desktop, name)).to_have_attribute("datetime", iso_ms(supplied["as_of_ms"]))
                else:
                    expected = "Niet beschikbaar" if name in summaries else "Niet gestart in deze sessie"
                    expect(desktop.locator(f"#{name}-status")).to_contain_text(expected)
                    expect(desktop.locator(f"#{name}-summary dd")).to_have_count(0)
                    expect(recorded_time(desktop, name)).to_have_count(0)
            if optional != ["Computemarkt", "Audit & privacy"]:
                continue

            module_values(desktop)
            go(desktop, "/verrekening")
            settlement = desktop.locator("#market-settlement")
            expect(settlement).to_contain_text("Credits zijn fictieve rekeneenheden")
            expect(settlement).to_contain_text("niet opgeteld bij de EUR-kosten")
            for organisation, balance in (("Gemeenten", "600"), ("Ministerie", "899")):
                row = settlement.get_by_role("row").filter(has=desktop.get_by_role("rowheader", name=organisation, exact=True))
                expect(row.get_by_role("cell")).to_have_text([balance])
            expect(settlement.locator("time[datetime]")).to_have_attribute("datetime", iso_ms(MARKET["as_of_ms"]))
            go(desktop, "/veiligheid")
            expect(fact_value(desktop, "#audit-integration", "Blokhoogte")).to_have_text("17")
            expect(desktop.locator("#audit-integration")).to_contain_text("los van de native receiptcheckpoints")
            roster = desktop.locator("#mock-validatoren")
            organisations = [
                "Provincie Zuid-Holland (PZH)",
                "Ministerie van Binnenlandse Zaken en Koninkrijksrelaties (MinBZK)",
                "Vereniging van Nederlandse Gemeenten (VNG)",
                "Belastingdienst",
            ]
            expect(roster.locator("dt")).to_have_text(organisations)
            expect(roster.locator("dd code")).to_have_text(["provincie", "ministerie", "gemeenten", "uitvoering"])
            expect(roster).to_contain_text("quorum van drie")
            expect(roster).to_contain_text("geen bevestiging van daadwerkelijke deelname of goedkeuring")
            assert desktop.request.get(base + "/api/market/v1").json() == MARKET
            assert desktop.request.get(base + "/api/audit/v1").json() == AUDIT
            for path in ("/markt", "/audit"):
                desktop.goto(base + path)
                if path == "/markt":
                    row = desktop.get_by_role("row").filter(has_text="Validatoren (mock)")
                    expect(row).to_have_count(1)
                    for organisation in organisations:
                        expect(row).to_contain_text(organisation)
                    for validator_id in MARKET["validators"]:
                        expect(row).to_contain_text(f"[{validator_id}]")
                roster_link = desktop.get_by_role("link", name="Bekijk de vier mock-validatororganisaties")
                expect(roster_link).to_have_attribute("href", "/veiligheid#mock-validatoren")
                roster_link.click()
                expect(roster).to_be_visible()
                expect(roster.locator("dt")).to_have_text(organisations)
                assert desktop.url.endswith("/veiligheid#mock-validatoren")
            print("PASS four mock validator organisations match existing technical IDs; market/audit payloads unchanged", flush=True)

            # Saved inside qualify.sh's disposable browser export, never source evidence.
            # These screenshots are controlled synthetic inputs, not executed ledger evidence.
            for width, height, size in ((1440, 1100, "desktop"), (390, 844, "mobile")):
                desktop.set_viewport_size({"width": width, "height": height})
                load(desktop, base, "VOORBEELDDATA")
                module_values(desktop)
                capture(desktop, f"controlled-synthetic-profiles-{size}.png", full=True)
                for path, title, supplied in (("/markt", "Computemarkt", MARKET), ("/audit", "Audit & privacy", AUDIT)):
                    desktop.goto(base + path)
                    expect(desktop.get_by_role("heading", level=1)).to_have_text(title)
                    expect(desktop.locator("time.recorded-at")).to_have_attribute("datetime", iso_ms(supplied["as_of_ms"]))
                    expect(desktop.locator("body")).to_contain_text("Gatewaybron: synthetische fixture")
                    expect(desktop.get_by_role("navigation", name="Hoofdnavigatie").get_by_role("link", name=title, exact=True)).to_have_attribute("aria-current", "page")
                    no_overflow(desktop)
                    capture(desktop, f"controlled-synthetic-{path[1:]}-{size}.png", full=True)
            desktop.set_viewport_size({"width": 1440, "height": 1100})
    print("PASS configured profile navigation, independent recorded market/audit values, unavailable states and controlled synthetic desktop/mobile views", flush=True)

    wide_timestamp = copy.deepcopy(AUDIT)
    wide_timestamp["as_of_ms"] = 2**53 - 1  # valid v1 integer, outside the JavaScript Date range
    with mounted_dashboard(audit=wide_timestamp) as base:
        load(desktop, base, "VOORBEELDDATA")
        expect(desktop.locator("#audit-status")).to_have_text("Vastgelegde mockrun")
        expect(desktop.locator("#audit-as-of")).to_contain_text(str(wide_timestamp["as_of_ms"]))
        expect(recorded_time(desktop, "audit")).to_have_count(0)
    print("PASS valid large recorded timestamp remains exact instead of rejecting the v1 source or inventing a date", flush=True)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    try:
        origin = f"http://127.0.0.1:{upstream.server_port}"
        with dashboard("runtime", origin) as base:
            load(desktop, base, "RUNTIME")
            expect(desktop.locator("#source-name")).to_have_text("Runtimebron")
            go(desktop, "/veiligheid")
            expect(desktop.locator("#security-profile")).to_contain_text("actuele runtime-snapshot")
            expect(desktop.locator("#security-profile")).to_contain_text("Synthetic runtime profile")
            expect(desktop.locator("#errors")).not_to_contain_text("security_hybrid_profile")
            go(desktop, "/routering")
            expect(desktop.locator("#requests")).to_contain_text("Mock-runtime")
            expect(desktop.locator("#requests")).not_to_contain_text("live providerrespons gemeld")
            expect(desktop.locator("#metadata")).to_contain_text("controlled-contract-test")
            expect(desktop.locator("#counts .prov-runtime")).to_have_text("Runtime-snapshot")
            print("PASS schema-conformant controlled runtime response, explicitly mock, no provider proof", flush=True)
            # Exercise the live metadata display using a controlled stub only.
            live = copy.deepcopy(payload)
            live["run_id"] = "controlled-live-shaped-contract-test-not-a-provider-run"
            r = live["requests"][0]
            r.update(provider_id="greenpt-eu", execution_mode="live", measurement_source="provider_response")
            r["usage"].update(input_tokens_actual=120, output_tokens_actual=40, usage_source="provider_reported", cost_eur=0.000000012, tariff_version="synthetic-test-tariff")
            live["decisions"][0]["selected_provider_id"] = "greenpt-eu"
            update_payload(live)
            refresh(desktop, "RUNTIME")
            expect(desktop.locator("#requests")).to_contain_text("live providerrespons gemeld")
            expect(desktop.locator("#decisions")).to_contain_text("EU-cloud")
            expect(desktop.locator("#usage-data")).to_contain_text("Provider gerapporteerd")
            expect(desktop.locator("#usage-data")).to_contain_text("1,200e-8")
            expect(desktop.locator("#metadata")).to_contain_text("controlled-live-shaped-contract-test")
            live_record = desktop.locator("#requests article").filter(has_text=live["requests"][0]["attempt_id"])
            expect(live_record.locator(".prov-live")).to_have_text("Live gemeld")
            expect(desktop.locator("#counts .prov-runtime")).to_have_text("Runtime-snapshot")
            incomplete = copy.deepcopy(live)
            incomplete["requests"][0].update(state="running", reason_code="accepted", finished_at=None)
            update_payload(incomplete)
            refresh(desktop, "RUNTIME")
            expect(live_record.locator(".prov-configured")).to_have_text("Live ingesteld")
            expect(live_record.locator(".prov-live")).to_have_count(0)
            expect(desktop.locator("#evidence-ladder .rung").filter(has_text="Live gemeld")).to_contain_text("Geen live providerrespons gemeld")
            update_payload(live)
            refresh(desktop, "RUNTIME")
            desktop.locator("#mode-filter").select_option("live")
            expect(desktop.locator("#requests article")).to_have_count(1)
            expect(desktop.locator("#decisions article")).to_have_count(1)
            expect(desktop.locator("#usage-data tbody tr")).to_have_count(1)
            desktop.locator("#mode-filter").select_option("")
            print("PASS live-shaped stub, sub-micro nonzero cost, per-mode filter; NOT a real provider response", flush=True)

            malicious = copy.deepcopy(payload)
            malicious["decisions"][0]["explanation"] = '<img src=x onerror="window.__injected=1"> & <script>window.__injected=2</script>'
            malicious["providers"][0]["capacity"]["outstanding_work_units"] = None
            malicious["providers"][0]["capacity"]["limit_work_units"] = None
            update_payload(malicious)
            refresh(desktop, "RUNTIME")
            expect(desktop.locator("#decisions")).to_contain_text("<img src=x")
            expect(desktop.locator("#decisions img")).to_have_count(0)
            assert desktop.evaluate("window.__injected === undefined")
            expect(desktop.locator("#orgs .org").first).to_contain_text("Onbekend / Onbekend RWU")
            print("PASS untrusted HTML rendered as text, null capacity unknown", flush=True)

            empty = copy.deepcopy(payload)
            for key in ["organisations","providers","requests","decisions","shares","errors"]:
                empty[key] = []
            update_payload(empty)
            refresh(desktop, "RUNTIME")
            expect(desktop.locator("#orgs")).to_contain_text("Geen organisatierecord")
            expect(desktop.locator("#requests")).to_contain_text("Geen pogingrecords")
            expect(desktop.locator("#work-note")).to_contain_text("onbekend")
            go(desktop, "/")
            capture(desktop, "runtime-empty.png")
            go(desktop, "/routering")
            print("PASS empty lists, unknown aggregate workload, no invented provider data", flush=True)

            stale = copy.deepcopy(payload)
            stale["generated_at"] = utc(-120)
            update_payload(stale)
            refresh(desktop, "VEROUDERD")
            expect(desktop.locator("#orgs .tag.good")).to_have_count(0)
            expect(desktop.locator("#top-source")).to_have_text("Runtime · verouderd")
            go(desktop, "/")
            capture(desktop, "runtime-stale.png")
            go(desktop, "/veiligheid")
            expect(desktop.locator("#security-profile")).to_contain_text("laatste bekende runtime-snapshot · verouderd")
            go(desktop, "/routering")
            print("PASS stale runtime, ready status not green", flush=True)

            missing = copy.deepcopy(payload)
            del missing["requests"][0]["usage"]["cost_eur"]
            state["payload"] = missing
            assert fetch(base+"/api/snapshot")[0] == 502
            refresh(desktop, "STORING")
            expect(desktop.locator("#notice")).to_contain_text("cost_eur")
            expect(desktop.locator("#notice")).to_contain_text("Laatste bekende snapshot")
            expect(desktop.locator("#orgs .tag.good")).to_have_count(0)
            print("PASS missing required field rejected; last snapshot marked stale", flush=True)
            for raw in [b'{"fixture": false, "fixture": true}', b'{"value": NaN}', b'not-json']:
                state["raw"] = raw
                code, body = fetch(base+"/api/snapshot")
                assert code == 502 and b'"snapshot"' not in body
            state["raw"] = None
            malformed = copy.deepcopy(payload)
            malformed["generated_at"] = "2026-12-09T01Z"
            state["payload"] = malformed
            assert fetch(base+"/api/snapshot")[0] == 502
            malformed = copy.deepcopy(payload)
            malformed["requests"][0]["input_tokens_estimate"] = 2**53+1
            state["payload"] = malformed
            assert fetch(base+"/api/snapshot")[0] == 502
            malformed = copy.deepcopy(payload)
            malformed["decisions"][0]["explanation"] = "\ud800"
            state["payload"] = malformed
            assert fetch(base+"/api/snapshot")[0] == 502
            print("PASS malformed JSON, duplicate keys, invalid UTC time, unsafe integer and invalid Unicode rejected", flush=True)

            extra = copy.deepcopy(payload)
            extra["prompt"] = "NEVER_FORWARD_THIS"
            state["payload"] = extra
            code, body = fetch(base+"/api/snapshot")
            assert code == 502 and b"NEVER_FORWARD_THIS" not in body and b'"snapshot"' not in body
            print("PASS unexpected prompt field rejected before forwarding", flush=True)

            state["payload"] = original
            assert fetch(base+"/api/snapshot")[0] == 502
            refresh(desktop, "Runtime leverde een fixture")
            expect(desktop.locator("#source-name")).to_have_text("Runtimebron")
            print("PASS runtime fixture refused, no silent fallback", flush=True)
            update_payload(payload)
            refresh(desktop, "RUNTIME")
            state["status"] = 302
            state["redirect"] = origin + "/not-the-snapshot"
            assert fetch(base+"/api/snapshot")[0] == 502
            assert "/not-the-snapshot" not in state["calls"]
            state["redirect"] = None
            print("PASS upstream redirects not followed", flush=True)
            state["status"] = 503
            refresh(desktop, "STORING")
            expect(desktop.locator("#notice")).to_contain_text("Laatste bekende snapshot")
            expect(desktop.locator("#notice")).to_contain_text("Geen terugval")
            expect(desktop.locator("#top-source")).to_have_text("Storing · data niet actueel")
            go(desktop, "/")
            capture(desktop, "runtime-outage-retained.png")
            go(desktop, "/routering")
            assert state["calls"] and set(state["calls"]) == {"/demo/v1/snapshot"}
            print("PASS upstream 503, retained snapshot labeled stale, only fixed snapshot GET forwarded", flush=True)
            recovered = copy.deepcopy(payload)
            recovered["generated_at"] = utc()
            recovered["run_id"] = "controlled-recovered-runtime"
            for provider in recovered["providers"]:
                if provider["observed_at"] is not None:
                    provider["observed_at"] = utc()
            update_payload(recovered)
            state["status"] = 200
            desktop.locator("#origin-filter").select_option("uitvoering")
            # Wait for the browser's real polling timer; no manual refresh here.
            expect(desktop.locator("#notice")).to_contain_text("RUNTIME", timeout=10000)
            expect(desktop.locator("#metadata")).to_contain_text("controlled-recovered-runtime")
            expect(desktop.locator("#requests article")).to_have_count(1)
            expect(desktop.locator("#origin-filter")).to_have_value("uitvoering")
            print("PASS automatic runtime recovery through polling, active filter retained", flush=True)
            desktop.locator("#origin-filter").select_option("")
            aging = copy.deepcopy(recovered)
            aging.update(generated_at=utc(), stale_after_s=10)
            for provider in aging["providers"]:
                if provider["observed_at"] is not None:
                    provider["observed_at"] = utc()
            aging["providers"][0]["observed_at"] = utc(-7)
            update_payload(aging)
            refresh(desktop, "RUNTIME")
            expect(desktop.locator("#status-facts")).to_contain_text(re.compile(r"Actueel als gereed gemeld\s*4"))
            expect(desktop.locator("#status-facts")).to_contain_text(re.compile(r"Actueel als gereed gemeld\s*3"), timeout=6000)
            expect(desktop.locator("#notice")).to_contain_text("RUNTIME")
            expect(desktop.locator('#orgs [data-node="ministerie"] .tag.good')).to_have_count(0)
            print("PASS provider observation expires while the enclosing runtime snapshot stays current", flush=True)
            short = copy.deepcopy(recovered)
            short["generated_at"] = utc()
            short["stale_after_s"] = 2
            update_payload(short)
            refresh(desktop, "RUNTIME")
            expect(desktop.locator("#notice")).to_contain_text("VEROUDERD", timeout=6000)
            expect(desktop.locator("#top-source")).to_have_text("Runtime · verouderd")
            expect(desktop.locator("#federation-status")).to_contain_text("verouderd")
            expect(desktop.locator("#status-facts")).to_contain_text("Niet bevestigd")
            expect(desktop.locator("#evidence-ladder .rung").filter(has_text="Mock-runtime")).to_contain_text("Laatste snapshot is verouderd")
            expect(desktop.locator("#evidence-ladder .rung.is-on").filter(has_text="Mock-runtime")).to_have_count(0)
            expect(desktop.locator("#orgs .tag.good")).to_have_count(0)
            print("PASS snapshot becomes stale automatically without user interaction", flush=True)
            state["delay"] = 3.5
            started = time.monotonic()
            assert fetch(base+"/api/snapshot")[0] == 502
            elapsed = time.monotonic()-started
            assert elapsed < 4.5, elapsed
            state["delay"] = 0
            print("PASS upstream inactivity timeout returns a bounded error", flush=True)

        current = copy.deepcopy(payload)
        current.update(generated_at=utc(), stale_after_s=2, run_id="controlled-modules-runtime-not-provider")
        for provider in current["providers"]:
            if provider["observed_at"] is not None:
                provider["observed_at"] = utc()
        update_payload(current)
        with mounted_dashboard("runtime", origin, market=MARKET, audit=AUDIT) as base:
            load(desktop, base, "RUNTIME")
            module_values(desktop)
            expect(desktop.locator("#federation-status")).to_contain_text("Actuele gatewaysnapshot")
            # The real browser timer ages the snapshot; neither recorded result becomes live.
            expect(desktop.locator("#notice")).to_contain_text("VEROUDERD", timeout=6000)
            expect(desktop.locator("#federation-status")).to_contain_text("verouderd")
            module_values(desktop)
            for name in ("market", "audit"):
                expect(desktop.locator(f"#{name}-status")).to_have_text("Vastgelegde mockrun")
            newer = copy.deepcopy(current)
            newer.update(generated_at=utc(), stale_after_s=60, run_id="controlled-modules-refreshed")
            update_payload(newer)
            refresh(desktop, "RUNTIME")
            expect(desktop.locator("#metadata")).to_contain_text("controlled-modules-refreshed")
            module_values(desktop)

            # An ordinary source outage must clear that summary without poisoning the other one.
            desktop.route("**/api/market/v1", lambda route: route.fulfill(
                status=503, content_type="application/json", body='{"error":"controlled source unavailable"}'
            ))
            desktop.locator("#refresh").click()
            expect(desktop.locator("#market-status")).to_contain_text("Niet beschikbaar")
            expect(desktop.locator("#market-summary dd")).to_have_count(0)
            expect(recorded_time(desktop, "market")).to_have_count(0)
            expect(desktop.locator("#market-settlement")).to_contain_text("Niet beschikbaar")
            expect(desktop.locator("#market-settlement table")).to_have_count(0)
            expect(fact_value(desktop, "#audit-summary", "Blokhoogte")).to_have_text("17")
            desktop.unroute("**/api/market/v1")
            desktop.locator("#refresh").click()
            module_values(desktop)
            print("PASS recorded timestamps survive runtime expiry/refresh; market outage clears values and recovery preserves the original recorded source", flush=True)
    finally:
        upstream.shutdown()
        upstream.server_close()
        thread.join(timeout=3)
    with dashboard("runtime", f"http://127.0.0.1:{free_port()}") as base:
        load(desktop, base, "STORING")
        expect(desktop.locator("#notice")).to_contain_text("Geen bruikbare snapshot")
        expect(desktop.locator("#counts")).to_contain_text("Onbekend")
        expect(desktop.locator("#counts strong")).to_have_count(0)
        expect(desktop.locator("#source-name")).to_have_text("Runtimebron")
        capture(desktop, "runtime-unreachable.png")
        print("PASS unreachable runtime on first load, no fixture or fake zero", flush=True)
    assert not errors, errors
    print("PASS no uncaught browser errors", flush=True)
    browser.close()

bad = subprocess.run([sys.executable,"-B",str(HERE/"server.py"),"--source","runtime"],capture_output=True,text=True)
assert bad.returncode != 0 and "vereist --runtime-url" in bad.stderr
print("PASS missing runtime configuration fails explicitly", flush=True)
for invalid in ["http://localhost:8101/path", "http://u:p@localhost:8101", "http://localhost:8101?x=y", "file:///tmp/x"]:
    try:
        server.runtime_endpoint(invalid)
    except ValueError:
        pass
    else:
        raise AssertionError(invalid)
print("PASS invalid runtime origins rejected", flush=True)
print("ALL CHECKS PASSED (controlled contract test; no actual provider calls)", flush=True)
