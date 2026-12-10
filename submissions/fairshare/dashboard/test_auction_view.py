"""Browser, HTTP and accessibility checks for the Veiling page.

    python -u test_auction_view.py

The backend is ``FakeAuction`` below: a synthetic object with the one method of the
``netcompute-auction/v1`` contract. No ledger, market, gateway or provider runs, and no
screenshot is written.
"""
import contextlib
import copy
import datetime as dt
import json
import os
from pathlib import Path
import re
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import sync_playwright, expect
import auction_view
import server

HERE = Path(__file__).resolve().parent
READ_ONLY = {"error": "Dashboard is uitsluitend lezend"}
NOT_FOUND = {"error": "Niet beschikbaar"}
UNAVAILABLE = {"error": {"code": "auction_unavailable"}}
CAPABILITY = {"available": True, "status": "available", "page": "/veiling", "endpoint": "/api/auction/v1/state",
              "data_mode": "live_demo", "execution": "secure_loopback_mock"}  # fmt: skip
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")
LEAD = ("Elke 500 ms sluit een blok. Elk blok is een veiling: het hoogste bod binnen de regels krijgt de rekenkracht, "
        "de rest wacht op het volgende blok.")
NOTE = ("Synthetische demo: fictieve credits en lokale validators. De antwoorden zijn gesimuleerd, of komen van een "
        "demo-engine op gehuurde GPU's in of buiten de EU. Voer geen persoonsgegevens of vertrouwelijke informatie in.")
UNREACHABLE = "De veiling is nu niet bereikbaar."
# Planted by the fake outside the contract. Matched case-insensitively, in every body and in the DOM.
MARKERS = [b"geheim", b"worker-x", b"synthetic-exception"]
PLANTED_KEYS = [b'"prompt"', b'"account"', b'"answer"']
MARKUP = "<img src=x onerror=alert(1)>min-rc2"
PERIOD_END = 1797292800000
SNAPSHOT = {
    "contract": "netcompute-auction/v1",
    "as_of_ms": 1796850000123,
    "block": {"height": 1234, "as_of_ms": 1796850000000, "target_ms": 500, "interval_ms": 498, "finality_ms": 31,
              "status": "ready", "validators": 4, "quorum": 3,
              "vote_profile": "ed25519+mldsa65", "transaction_profile": "ed25519+mldsa65"},
    # Deliberately not in display order: the page orders Batch, Laag, Normaal, Spoed.
    "services": [{"id": "kritiek", "label": "Spoed", "objective_ms": 5000, "multiplier": 150},
                 {"id": "batch", "label": "Batch", "objective_ms": 28800000, "multiplier": 25},
                 {"id": "interactief", "label": "Normaal", "objective_ms": 60000, "multiplier": 100},
                 {"id": "laag", "label": "Laag", "objective_ms": 900000, "multiplier": 60}],
    "multiplier_denominator": 100,
    "automatic": True,
    "queue": {"pending": 6, "reserved": 1, "reserved_credits": 3},
    "totals": {"settled": 17, "credits": 42, "expired": 0},
    "employee": {"organisation": "ministerie", "limit": 2000, "per_request": 400, "used": 45, "pending": 7,
                 "reserved": 9, "remaining": 1955, "period_ms": 604800000, "period_end_ms": PERIOD_END},
    "providers": [{"site": "min-rc1", "organisation": "ministerie", "capacity": 4000, "reserved": 120,
                   "status": "available", "base_price": 40, "source": "configured_mock"},
                  {"site": "prov-dc1", "organisation": "provincie", "capacity": 2500, "reserved": 80,
                   "status": "draining", "base_price": 55, "source": "measured"}],
    # Deliberately oldest first: the view serves the newest first.
    "jobs": [{"priority": "batch", "class": "openbaar", "tier": "batch", "state": "EXPIRED", "submitted_ms": 1796849980000,
              "allocation_height": None, "terminal_ms": 1796849985000, "cost": 0, "refund": 12, "site": None,
              "usage": None},
             {"priority": "automatic", "class": "vertrouwelijk", "tier": "laag", "state": "RESERVED", "submitted_ms": 1796849985000,
              "allocation_height": 1228, "terminal_ms": None, "cost": None, "refund": None, "site": "prov-dc1",
              "usage": "mock_token_estimate"},
             {"priority": "kritiek", "class": "bijzonder", "tier": "kritiek", "state": "SETTLED", "submitted_ms": 1796849990000,
              "allocation_height": 1230, "terminal_ms": 1796849991200, "cost": 31, "refund": 97, "site": "min-rc1",
              "usage": "worker_metered_v1"}],
    "transactions": [{"kind": "settle", "height": 1232, "id": "9f3a61c0d2e4"},
                     {"kind": "allocate", "height": 1231, "id": "0b7c"},
                     {"kind": "govern", "height": 1229, "id": "77aa51e09c3b44d1"}],
    "engines": [{"label": "Qwen3-8B", "gpu": "RTX 5070 Ti", "sites": "min-rc1, prov-dc1", "status": "online",
                 "served": 12, "failed": 1, "last_ms": 2460, "meter": "meter-gpu0", "location": "gehuurde GPU in Duitsland"},
                {"label": "Qwen2.5-Coder-7B", "gpu": "RTX 5070 Ti", "sites": "uvo-rc1, gem-shared", "status": "paused",
                 "served": 0, "failed": 2, "last_ms": None, "meter": None, "location": None}],
}  # fmt: skip
SERVED_JOBS = list(reversed(SNAPSHOT["jobs"]))


def planted(snapshot):
    """The same snapshot with keys outside the contract at every level."""
    value = copy.deepcopy(snapshot)
    extra = {"prompt": "geheim", "account": "worker-x", "answer": {"text": "GEHEIM antwoord"}}
    value.update(copy.deepcopy(extra))
    for name in ("block", "queue", "totals", "employee"):
        value[name].update(copy.deepcopy(extra))
    for name in ("services", "providers", "jobs", "transactions", "engines"):
        for row in value[name]:
            row.update(copy.deepcopy(extra))
    return value


SETTLEMENT = "9f3a61c0d2e4" + "5b" * 26  # a synthetic settlement digest of 64 hex characters


class FakeAuction:
    """Synthetic stand-in for the auction backend: ``snapshot()`` and nothing behind it."""

    def __init__(self, *value):
        self.lock = threading.Lock()
        self.value = value[0] if value else planted(SNAPSHOT)
        self.failing = False
        self.calls = 0

    def snapshot(self):
        with self.lock:
            self.calls += 1
            if self.failing:
                raise RuntimeError("SYNTHETIC-EXCEPTION geheim worker-x")
            return copy.deepcopy(self.value)

    def change(self, edit):
        with self.lock:
            edit(self.value)

    def transaction(self, tx_id):
        """One certified settlement of this synthetic session; nothing for any other digest."""
        with self.lock:
            if self.failing:
                raise RuntimeError("SYNTHETIC-EXCEPTION geheim worker-x")
            return {"id": tx_id, "height": 1232, "kind": "settle"} if tx_id == SETTLEMENT else None


@contextlib.contextmanager
def viewer(auction=None, source="fixture", **sources):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(source, None, auction=auction, **sources))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def call(base, path, method="GET", headers=None, body=None):
    target = urlsplit(base)
    connection = HTTPConnection(target.hostname, target.port, timeout=10)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def answer(base, path, method="GET", headers=None, body=None):
    status, _, raw = call(base, path, method, headers, body)
    return status, json.loads(raw)


def leaked(body):
    return [marker.decode() for marker in MARKERS if marker in body.lower()]


# ── The view: closed shape, bounds and failure (no server, no browser) ─────────────────────
def view_checks():
    served = auction_view.AuctionView(FakeAuction()).state()
    assert served == (200, {**SNAPSHOT, "jobs": SERVED_JOBS}), served
    assert not leaked(json.dumps(served[1]).encode()) and not any(key in json.dumps(served[1]).encode() for key in PLANTED_KEYS)
    # The shell page states the fixed texts and carries no backend value.
    html = auction_view.page().decode("utf-8")
    assert LEAD in html and NOTE.split(": ")[1] in html and '<script type="module" src="/auction.js"></script>' in html
    assert "1234" not in html and "style=" not in html and "<script>" not in html
    print("PASS view: a conforming snapshot is served unchanged with the jobs newest first, and keys outside the contract "
          "(prompt, account, answer) are dropped at every level", flush=True)  # fmt: skip

    def reduced(edit):
        value = copy.deepcopy(SNAPSHOT)
        edit(value)
        status, body = auction_view.AuctionView(FakeAuction(value)).state()
        assert status == 200, body
        return body

    wrong = (-1, 2**53, 1.0, 498.5, True, "12", [1], {"a": 1}, float("nan"))
    for value in wrong:
        body = reduced(lambda snap: (snap["block"].update(height=value, interval_ms=value), snap["queue"].update(pending=value),
                                     snap["jobs"][2].update(cost=value), snap.update(multiplier_denominator=value)))  # fmt: skip
        assert body["block"]["height"] is None and body["block"]["interval_ms"] is None, value
        assert body["queue"]["pending"] is None and body["jobs"][0]["cost"] is None and body["multiplier_denominator"] is None, value
        assert body["block"]["quorum"] == 3 and body["queue"]["reserved"] == 1, value
    assert reduced(lambda snap: snap["block"].update(height=2**53 - 1))["block"]["height"] == 2**53 - 1
    for value in ("x" * 65, "line\nbreak", "tab\there", "bidi‮", "nul\x00", "\ud800", 7, None, ["min-rc1"], True):
        body = reduced(lambda snap: (snap["providers"][0].update(site=value), snap["block"].update(status=value),
                                     snap["transactions"][0].update(id=value)))  # fmt: skip
        assert body["providers"][0]["site"] is None and body["block"]["status"] is None, repr(value)
        assert body["transactions"][0]["id"] is None, repr(value)
    assert reduced(lambda snap: snap["providers"][0].update(site="x" * 64))["providers"][0]["site"] == "x" * 64
    for value in (1, 0, "true", None):
        assert reduced(lambda snap: snap.update(automatic=value))["automatic"] is None, value
    # A section of the wrong type is null as a whole; a row that is not an object is dropped.
    body = reduced(lambda snap: snap.update(block=[1, 2], queue="vol", employee=None, services="x", jobs={"a": 1},
                                            providers=["min-rc1", 4, None, snap["providers"][1]]))  # fmt: skip
    assert body["block"] is None and body["queue"] is None and body["employee"] is None
    assert body["services"] is None and body["jobs"] is None and body["providers"] == [SNAPSHOT["providers"][1]]
    body = reduced(lambda snap: [snap.pop(name) for name in ("totals", "transactions", "as_of_ms")])
    assert body["totals"] is None and body["transactions"] is None and body["as_of_ms"] is None
    assert set(body) == set(auction_view.STATE)
    # Bounds: 8 services, 8 providers, 12 jobs (the newest 12), 12 transactions.
    body = reduced(lambda snap: snap.update(
        services=[{"id": f"s{i}", "label": f"S{i}", "objective_ms": 1000, "multiplier": i} for i in range(20)],
        providers=[{**snap["providers"][0], "site": f"site-{i}"} for i in range(20)],
        jobs=[{**snap["jobs"][0], "submitted_ms": 1000 + i} for i in range(30)] + [{**snap["jobs"][0], "submitted_ms": None}],
        transactions=[{"kind": "bid", "height": i, "id": f"id-{i}"} for i in range(30)]))  # fmt: skip
    assert [len(body[name]) for name in ("services", "providers", "jobs", "transactions")] == [8, 8, 12, 12]
    assert [job["submitted_ms"] for job in body["jobs"]] == list(range(1029, 1017, -1))
    assert [tx["id"] for tx in body["transactions"]] == [f"id-{i}" for i in range(12)]
    print(f"PASS bounds: {len(wrong)} wrong integer values and 10 wrong texts become null without touching their "
          "neighbours, a section of the wrong type is null, rows that are not objects are dropped, and lists stop at "
          "8 services, 8 providers, 12 jobs (the newest) and 12 transactions", flush=True)  # fmt: skip

    class Raises:
        def snapshot(self):
            raise RuntimeError("SYNTHETIC-EXCEPTION")

    malformed = [None, [], "SYNTHETIC-EXCEPTION", 7, {}, {**SNAPSHOT, "contract": "netcompute-auction/v2"},
                 {**SNAPSHOT, "contract": None}, {key: value for key, value in SNAPSHOT.items() if key != "contract"}]  # fmt: skip
    backends = [Raises(), object()] + [FakeAuction(value) for value in malformed]
    for backend in backends:
        assert auction_view.AuctionView(backend).state() == (503, UNAVAILABLE), backend
    print(f"PASS failure: {len(backends)} backends that raise, lack the method, answer something that is not an object "
          "or name another contract give the fixed 503 body", flush=True)  # fmt: skip


# ── HTTP: mounting, capability, headers, read-only ─────────────────────────────────────────
def http_checks():
    for sources in ({}, {"live": None}):
        with viewer(**sources) as base:
            status, _, body = call(base, "/api/config")
            before = server.portal_configuration("fixture")
            assert status == 200 and body == json.dumps(before, ensure_ascii=False).encode("utf-8")
            assert "auction" not in json.loads(body)["capabilities"]
            for path in ("/veiling", "/auction.js", "/api/auction/v1/state"):
                assert answer(base, path) == (404, NOT_FOUND), path
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                for path in ("/api/auction/v1/state", "/veiling"):
                    assert answer(base, path, method, {"Origin": base, "Content-Type": "application/json"}, b"{}") == (405, READ_ONLY)
            index = call(base, "/")[2].decode("utf-8")
            assert '<a href="/veiling" data-capability="auction" hidden>Veiling</a>' in index
    print("PASS without an auction backend: /api/config is byte-identical to the configuration without it, the page, "
          "script and endpoint are the existing 404, the navigation link ships hidden", flush=True)  # fmt: skip

    fake = FakeAuction()
    for mounted in (auction_view.AuctionView(fake), fake):  # the view, or the bare backend
        with viewer(auction=mounted) as base:
            config = answer(base, "/api/config")
            assert config == (200, {**server.portal_configuration("fixture"), "capabilities": {
                **server.portal_configuration("fixture")["capabilities"], "auction": CAPABILITY}}), config  # fmt: skip
            bodies = [call(base, "/api/config")[2]]
            for path, kind in (("/veiling", "text/html"), ("/auction.js", "text/javascript"), ("/api/auction/v1/state", "application/json")):
                status, headers, body = call(base, path)
                assert status == 200 and headers["Content-Type"] == kind + "; charset=utf-8", path
                assert headers["Content-Security-Policy"] == CSP and headers["Cache-Control"] == "no-store"
                assert headers["X-Content-Type-Options"] == "nosniff" and headers["Referrer-Policy"] == "no-referrer"
                bodies.append(body)
            assert bodies[2] == (HERE / "auction.js").read_bytes()
            assert json.loads(bodies[3]) == {**SNAPSHOT, "jobs": SERVED_JOBS}
            assert not any(key in bodies[3] for key in PLANTED_KEYS)
            html = bodies[1].decode("utf-8")
            assert '<a href="/veiling" aria-current="page">Veiling</a>' in html and "Dashboard · alleen lezen" in html
            assert "Gatewaybron: synthetische fixture" not in html  # the page shows its own session
            for path in ("/veiling/", "/veiling?x=1", "/auction.js?x=1", "/api/auction/v1", "/api/auction/v1/", "/api/auction/v1/state/",
                         "/api/auction/v1/state?x=1", "/api/auction/v2/state", "/api/auction/v1/jobs", "/auction_view.py",
                         "/test_auction_view.py"):  # fmt: skip
                assert answer(base, path) == (404, NOT_FOUND), path
            calls = fake.calls
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                for path in ("/api/auction/v1/state", "/veiling", "/auction.js"):
                    sent = {"Origin": base, "Content-Type": "application/json"}
                    assert answer(base, path, method, sent, json.dumps(SNAPSHOT).encode()) == (405, READ_ONLY), (method, path)
            outside = {"error": "Alleen lokale dashboardorigin toegestaan"}
            for path in ("/veiling", "/auction.js", "/api/auction/v1/state"):
                assert answer(base, path, headers={"Host": "external.invalid"}) == (403, outside), path
            assert fake.calls == calls, "a refused request reached the backend"
            fake.failing = True
            for _ in range(2):
                status, headers, body = call(base, "/api/auction/v1/state")
                assert status == 503 and json.loads(body) == UNAVAILABLE and not leaked(body)
                assert headers["Content-Type"] == "application/json; charset=utf-8" and headers["Cache-Control"] == "no-store"
            assert call(base, "/veiling")[0] == 200 and answer(base, "/api/config")[0] == 200
            fake.failing = False
            assert call(base, "/api/auction/v1/state")[0] == 200
            assert not [leaked(body) for body in bodies if leaked(body)]
    with viewer(auction=FakeAuction({"contract": "other"})) as base:
        assert answer(base, "/api/auction/v1/state") == (503, UNAVAILABLE)
    # The page of one settlement, as a chat answer links to it.
    fake = FakeAuction()
    with viewer(auction=auction_view.AuctionView(fake)) as base:
        # A link that was passed on still finds its transaction: query, closing slash, capitals.
        for path in (SETTLEMENT, SETTLEMENT + "?utm_source=x", SETTLEMENT + "?", SETTLEMENT + "/", SETTLEMENT.upper()):
            status, headers, body = call(base, "/veiling/tx/" + path)
            html = body.decode("utf-8")
            assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8", path
            assert headers["Content-Security-Policy"] == CSP and headers["Cache-Control"] == "no-store"
            assert f"<code>{SETTLEMENT}</code>" in html and "<dd>1232</dd>" in html and "style=" not in html
            assert 'rel="icon"' in html and '<main id="main" tabindex="-1"' in html
            assert '<a href="/veiling">' in html and '<a href="/chat">' in html
            assert "grootboek van de veiling" in html and "marktgrootboek" not in html
        # Another digest, or none: the page says that this session's ledger does not hold it, and why.
        for path in ("0" * 64, SETTLEMENT[:12], SETTLEMENT + "0", "abc", "", "%3Cscript%3E", "../state"):
            status, _, body = call(base, "/veiling/tx/" + path)
            html = body.decode("utf-8")
            assert status == 404 and "niet beschikbaar in de huidige demosessie" in html, path
            assert "herstart" in html and "<dd>" not in html and "<script" not in html.split("</head>")[1]
        # The lookup itself failed: said as that, not as a transaction that does not exist.
        fake.failing = True
        status, _, body = call(base, "/veiling/tx/" + SETTLEMENT)
        assert status == 503 and "niet bereikbaar" in body.decode("utf-8") and not leaked(body)
        assert "niet beschikbaar in de huidige demosessie" not in body.decode("utf-8")
    print("PASS the settlement page: found with a query, a closing slash or capitals; any other digest is a 404 that "
          "says the demo ledger restarts; a failing lookup is a 503 that says the auction is unreachable", flush=True)  # fmt: skip
    # Beside the live demonstration profile (its backend is not called for these pages).
    with viewer(auction=FakeAuction(), live=object()) as base:
        capabilities = answer(base, "/api/config")[1]["capabilities"]
        assert capabilities["auction"] == CAPABILITY and set(capabilities) == {"market", "audit", "live", "explorer", "auction"}
        for path in ("/demo", "/verkenner", "/veiling"):
            html = call(base, path)[2].decode("utf-8")
            assert all(f'<a href="{link}"' in html for link in ("/demo", "/verkenner", "/veiling")), path
        assert answer(base, "/api/auction/v1/state") == (200, {**SNAPSHOT, "jobs": SERVED_JOBS})
    print("PASS with an auction backend (mounted as view and as bare backend): /api/config adds exactly the auction "
          "capability, page, script and endpoint carry the strict CSP, the endpoint equals the allowlisted snapshot, "
          "POST/PUT/PATCH/DELETE are 405 without reaching the backend, a foreign Host is 403, unknown paths are 404, a "
          "failing or malformed backend is the fixed 503 with no exception text and no earlier numbers; mounted beside "
          "the live profile, the three session pages link to each other", flush=True)  # fmt: skip


# ── Browser helpers ────────────────────────────────────────────────────────────────────────
def fact(scope, label):
    """The value shown for exactly this Dutch label inside ``scope``."""
    return scope.locator("dt").filter(has_text=re.compile("^" + re.escape(label) + "$")).locator("xpath=following-sibling::dd[1]")


def cells(page, name):
    """The body rows of a section's table, as lists of trimmed cell texts."""
    return page.locator(f"#auction-{name} tbody tr").evaluate_all(
        "rows => rows.map(row => [...row.cells].map(cell => cell.innerText.replace(/\\s+/g, ' ').trim()))")


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (page.url, page.viewport_size)


def axe_scan(page, label):
    result = Axe().run(page, options={"runOnly": {"type": "tag", "values": [
        "wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]}})  # fmt: skip
    violations = result.response["violations"]
    assert not violations, (label, [(v["id"], v["impact"], [n["target"] for n in v["nodes"]][:3]) for v in violations])
    return len(result.response["passes"])


def local_moment(ms):
    return dt.datetime.fromtimestamp(ms // 1000).strftime("%d-%m-%Y %H:%M")


def browser_checks():
    with sync_playwright() as pw:
        chrome_path = os.environ.get("CHROME_EXECUTABLE", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        launch = {"executable_path": chrome_path} if Path(chrome_path).exists() else {}
        browser = pw.chromium.launch(headless=True, **launch)
        print("Browser Chromium", browser.version, flush=True)
        expect.set_options(timeout=10_000)
        errors, dialogs = [], []

        def watched(target):
            target.on("pageerror", lambda exc: errors.append(str(exc)))
            # A blocked inline style or script, or a failed load, is logged as a console error.
            target.on("console", lambda msg: msg.type == "error" and errors.append(msg.text))
            target.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
            return target

        def settled(*provoked):
            """Only the failed loads this part provoked on purpose may have been logged."""
            allowed = [f"status of {status} " for status in provoked]
            other = [text for text in errors if not (text.startswith("Failed to load resource") and any(item in text for item in allowed))]
            assert not other and not dialogs, (other, dialogs)
            errors.clear()

        page = watched(browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1))

        # ── Without the backend ────────────────────────────────────────────────────────────
        with viewer() as base:
            page.goto(base + "/")
            expect(page.locator("#portal-profile")).to_have_text("Profiel: Gatewayfederatie")
            expect(page.locator('.navigation a[data-capability="auction"]')).to_be_hidden()
            assert page.get_by_role("navigation", name="Hoofdnavigatie").get_by_role("link", name="Veiling").count() == 0
            assert page.goto(base + "/veiling").status == 404
            page.goto("about:blank")
        settled(404)
        print("PASS without an auction backend: no 'Veiling' link in the navigation and /veiling is 404", flush=True)

        fake = FakeAuction()
        with viewer(auction=fake) as base:
            # ── Navigation and framing ─────────────────────────────────────────────────────
            page.goto(base + "/")
            nav = page.get_by_role("navigation", name="Hoofdnavigatie")
            link = nav.get_by_role("link", name="Veiling", exact=True)
            expect(link).to_be_visible()
            link.click()
            expect(page).to_have_url(base + "/veiling")
            expect(page).to_have_title("Veiling | NEDcompute")
            assert page.locator("html").get_attribute("lang") == "nl"
            expect(page.get_by_role("heading", level=1)).to_have_text("Veiling")
            expect(page.get_by_role("navigation", name="Hoofdnavigatie").locator('a[aria-current="page"]')).to_have_text("Veiling")
            expect(page.locator("main .lead")).to_have_text(LEAD)
            expect(page.locator("main .auction-note")).to_have_text(NOTE)
            expect(page.locator("main .auction-note")).to_be_visible()
            expect(page.locator(".read-only")).to_have_text("Dashboard · alleen lezen")
            expect(page.get_by_role("heading", level=2)).to_have_text([
                "Blokstatus", "Prioriteiten", "Wachtrij", "Creditlimiet van de synthetische medewerker", "Aanbieders",
                "Rekenkracht achter de antwoorden",
                "Recente opdrachten", "Recente grootboektransacties"])  # fmt: skip
            assert page.locator("main form, main button, main input, main select, main textarea").count() == 0
            print("PASS /veiling: reached through the navigation link, Dutch title and landmarks, the lead and the "
                  "synthetic-demo note are visible, seven sections in order, no form control on the page", flush=True)  # fmt: skip

            # ── Every section's values ─────────────────────────────────────────────────────
            block = page.locator("#auction-block")
            expect(block.locator(".auction-height strong")).to_have_text("1234")
            expect(fact(block, "Status")).to_have_text("Actueel")
            expect(fact(block, "Laatste blok")).to_have_text("123 ms geleden")
            expect(fact(block, "Doelinterval")).to_have_text("500 ms")
            expect(fact(block, "Gemeten interval")).to_have_text("498 ms")
            expect(fact(block, "Quorum van validators")).to_have_text("3 van 4")
            expect(fact(block, "Handtekeningprofiel")).to_have_text("Ed25519 + ML-DSA-65 (hybride)")
            assert cells(page, "services") == [
                ["Batch", "binnen 8 uur", "0,25 ×"], ["Laag", "binnen 15 minuten", "0,6 ×"], ["Normaal", "binnen 1 minuut", "1 ×"],
                ["Spoed", "binnen 5 seconden", "1,5 ×"], ["Automatisch", "Kiest het beste moment"]]  # fmt: skip
            queue = page.locator("#auction-queue")
            for label, value in (("Wachtende aanvragen", "6"), ("Reserveringen", "1"), ("Gereserveerde credits", "3"),
                                 ("Verrekende opdrachten", "17"), ("Verrekende credits", "42"), ("Verlopen", "0")):  # fmt: skip
                expect(fact(queue, label)).to_have_text(value)
            employee = page.locator("#auction-employee")
            for label, value in (("Limiet per periode", "2000"), ("Gebruikt", "45"), ("In behandeling", "7"), ("Gereserveerd", "9"),
                                 ("Resterend", "1955"), ("Maximum per aanvraag", "400"), ("Einde van de periode", local_moment(PERIOD_END))):  # fmt: skip
                expect(fact(employee, label)).to_have_text(value)
            stamp = dt.datetime.fromtimestamp(PERIOD_END // 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            expect(fact(employee, "Einde van de periode").locator("time")).to_have_attribute("datetime", stamp)
            assert cells(page, "providers") == [
                ["ministerie", "min-rc1", "4000", "120", "Beschikbaar", "40", "geconfigureerde mock"],
                ["provincie", "prov-dc1", "2500", "80", "draining", "55", "measured"]]  # fmt: skip
            assert cells(page, "engines") == [
                ["Qwen3-8B", "RTX 5070 Ti", "gehuurde GPU in Duitsland", "min-rc1, prov-dc1", "Bereikbaar", "12", "1", "2,46 s",
                 "meter-gpu0"],
                ["Qwen2.5-Coder-7B", "RTX 5070 Ti", "onbekend", "uvo-rc1, gem-shared", "Gepauzeerd na een fout", "0", "2",
                 "onbekend", "geen"]]  # fmt: skip
            assert cells(page, "jobs") == [
                ["Spoed", "Spoed", "Verrekend SETTLED", "1230", "31", "97", "min-rc1", "Gemeten en ondertekend", "Bijzonder"],
                ["Automatisch", "Laag", "Gereserveerd RESERVED", "1228", "onbekend", "onbekend", "prov-dc1", "Schatting", "Vertrouwelijk"],
                ["Batch", "Batch", "Verlopen EXPIRED", "onbekend", "0", "12", "onbekend", "onbekend", "Openbaar"]]  # fmt: skip
            assert page.locator("#auction-jobs code.auction-raw").all_text_contents() == ["SETTLED", "RESERVED", "EXPIRED"]
            assert page.locator("main [title]").count() == 0
            assert cells(page, "transactions") == [["Verrekening", "1232", "9f3a61c0…"], ["Toewijzing", "1231", "0b7c"],
                                                   ["govern", "1229", "77aa51e0…"]]  # fmt: skip
            assert page.locator("#auction-status").inner_text() == ""
            print("PASS sections: block status (height, age, intervals, '3 van 4', hybrid profile, 'Actueel'), priorities in the "
                  "order Batch, Laag, Normaal, Spoed plus the automatic row, queue and totals, the employee's credit limit "
                  "with a local period end, providers, jobs newest first with Dutch and raw state, and ledger transactions "
                  "with Dutch kinds and shortened ids", flush=True)  # fmt: skip

            # ── Dutch formatting of durations and multipliers, labels of every state ───────
            def formats(snap):
                snap["automatic"] = False
                snap["multiplier_denominator"] = 3
                snap["services"] = [{"id": f"x{i}", "label": f"Dienst {i}", "objective_ms": objective, "multiplier": multiplier}
                                    for i, (objective, multiplier) in enumerate((
                                        (86400000, 3), (172800000, 4), (3600000, 1), (7200000, 2), (120000, 6), (1000, 7),
                                        (90000, 30)))] + [{"id": "interactief", "label": None, "objective_ms": 1500, "multiplier": 0}]  # fmt: skip
                snap["block"].update(status="stale", as_of_ms=snap["as_of_ms"] - 12345, vote_profile="ed25519",
                                     transaction_profile="ed25519+mldsa65", quorum=None)  # fmt: skip
                states = ["SUBMITTED", "PENDING", "RESERVED", "DISPATCHED", "SETTLED", "EXPIRED", "CANCELLED", "REJECTED",
                          "REFUNDED", "DISPUTED", "UNKNOWN", "PAUSED"]  # fmt: skip
                snap["jobs"] = [{**snap["jobs"][0], "state": state, "submitted_ms": 5000 - i, "priority": "interactief",
                                 "tier": "spot"} for i, state in enumerate(states)]  # fmt: skip
                snap["transactions"] = [{"kind": kind, "height": 7, "id": "abc"}
                                        for kind in ("bid", "allocate", "dispatch", "settle", "offer", "delegate")]  # fmt: skip

            fake.change(formats)
            expect(fact(block, "Status")).to_have_text("Verouderd")
            expect(fact(block, "Laatste blok")).to_have_text("12,3 s geleden")
            expect(fact(block, "Quorum van validators")).to_have_text("onbekend van 4")
            expect(fact(block, "Handtekeningprofiel")).to_have_text("Stemmen: Ed25519 (klassiek) · Transacties: Ed25519 + ML-DSA-65 (hybride)")
            assert cells(page, "services") == [
                ["Normaal", "binnen 1500 ms", "0 ×"], ["Dienst 0", "binnen 1 dag", "1 ×"], ["Dienst 1", "binnen 2 dagen", "1,33 ×"],
                ["Dienst 2", "binnen 1 uur", "0,33 ×"], ["Dienst 3", "binnen 2 uur", "0,67 ×"], ["Dienst 4", "binnen 2 minuten", "2 ×"],
                ["Dienst 5", "binnen 1 seconde", "2,33 ×"], ["Dienst 6", "binnen 90 seconden", "10 ×"]]  # fmt: skip
            assert [row[2] for row in cells(page, "jobs")] == [
                "Ingediend SUBMITTED", "In de wachtrij PENDING", "Gereserveerd RESERVED", "In uitvoering DISPATCHED",
                "Verrekend SETTLED", "Verlopen EXPIRED", "Geannuleerd CANCELLED", "Geweigerd REJECTED", "Terugbetaald REFUNDED",
                "Betwist DISPUTED", "Onbekend UNKNOWN", "Onbekend PAUSED"]  # fmt: skip
            assert cells(page, "jobs")[0][:2] == ["Normaal", "spot"]
            assert [row[0] for row in cells(page, "transactions")] == [
                "Bod", "Toewijzing", "Vrijgave voor uitvoering", "Verrekening", "Capaciteitsaanbod", "Delegatie"]
            for status, label in (("starting", "Start op"), ("halted", "Niet beschikbaar"), (None, "Niet beschikbaar"), ("ready", "Actueel")):
                fake.change(lambda snap: snap["block"].update(status=status))
                expect(fact(block, "Status")).to_have_text(label)
            print("PASS formatting: durations in words from objective_ms (dag/dagen, uur, minuut/minuten, seconde/seconden, "
                  "ms), multipliers with a decimal comma and at most two decimals, the age of the last block, two differing "
                  "signature profiles, eleven job states plus an unexpected one, six transaction kinds, four block "
                  "statuses", flush=True)  # fmt: skip

            # ── Polling: a new height, one request per second, none while hidden ───────────
            fake.change(lambda snap: snap.update(planted(SNAPSHOT)))
            expect(block.locator(".auction-height strong")).to_have_text("1234")
            jobs_region = page.locator("#auction-jobs .table-wrap")
            jobs_region.focus()
            fake.change(lambda snap: (snap["block"].update(height=1240), snap["jobs"][2].update(cost=32)))
            expect(block.locator(".auction-height strong")).to_have_text("1240")
            assert cells(page, "jobs")[0][4] == "32"
            expect(page.locator("#auction-jobs .table-wrap")).to_be_focused()  # rebuilt, the keyboard stays
            started = fake.calls
            page.wait_for_timeout(3200)
            assert 2 <= fake.calls - started <= 4, fake.calls - started
            page.evaluate("""() => { Object.defineProperty(document, "hidden", {configurable: true, get: () => true});
                document.dispatchEvent(new Event("visibilitychange")); }""")
            page.wait_for_timeout(300)
            paused = fake.calls
            fake.change(lambda snap: snap["block"].update(height=1250))
            page.wait_for_timeout(2500)
            assert fake.calls == paused, (fake.calls, paused)
            expect(block.locator(".auction-height strong")).to_have_text("1240")
            page.evaluate("""() => { delete document.hidden; document.dispatchEvent(new Event("visibilitychange")); }""")
            expect(block.locator(".auction-height strong")).to_have_text("1250", timeout=900)
            print("PASS polling: a new block height and a changed job appear without a reload while a focused table region "
                  "keeps the keyboard, about one request per second, none while the tab is hidden and an immediate one on "
                  "return", flush=True)  # fmt: skip

            # ── Null is 'onbekend', never zero ─────────────────────────────────────────────
            def nulls(snap):
                snap["block"].update(height=None, as_of_ms=None, target_ms=None, interval_ms=None, validators=None, quorum=None,
                                     vote_profile=None, transaction_profile=None)  # fmt: skip
                snap["services"][1].update(objective_ms=None, multiplier=None)
                snap["services"][0].update(label=None, id=None)
                snap["automatic"] = None
                snap["queue"].update(pending=None, reserved_credits=None)
                snap["totals"] = None
                snap["employee"].update(limit=None, remaining=None, period_end_ms=None)
                snap["providers"][0].update(organisation=None, capacity=None, status=None, source=None)
                snap["jobs"] = [{name: None for name in snap["jobs"][0]}]
                snap["transactions"] = None

            fake.change(nulls)
            expect(block.locator(".auction-height strong")).to_have_text("onbekend")
            for label in ("Laatste blok", "Doelinterval", "Gemeten interval", "Quorum van validators", "Handtekeningprofiel"):
                expect(fact(block, label)).to_have_text("onbekend")
            assert cells(page, "services") == [["Batch", "onbekend", "onbekend"], ["Laag", "binnen 15 minuten", "0,6 ×"],
                                               ["Normaal", "binnen 1 minuut", "1 ×"], ["onbekend", "binnen 5 seconden", "1,5 ×"]]  # fmt: skip
            for label, value in (("Wachtende aanvragen", "onbekend"), ("Reserveringen", "1"), ("Gereserveerde credits", "onbekend"),
                                 ("Verrekende opdrachten", "onbekend"), ("Verrekende credits", "onbekend"), ("Verlopen", "onbekend")):  # fmt: skip
                expect(fact(queue, label)).to_have_text(value)
            for label, value in (("Limiet per periode", "onbekend"), ("Gebruikt", "45"), ("Resterend", "onbekend"),
                                 ("Einde van de periode", "onbekend")):  # fmt: skip
                expect(fact(employee, label)).to_have_text(value)
            assert cells(page, "providers")[0] == ["onbekend", "min-rc1", "onbekend", "120", "onbekend", "40", "onbekend"]
            assert cells(page, "jobs") == [["onbekend"] * 9]  # every column, the settlement basis included
            expect(page.locator("#auction-transactions")).to_have_text("onbekend")
            assert not re.search(r"(?<![0-9,])0(?![0-9,])", page.locator("#auction-block, #auction-queue").nth(1).inner_text())
            fake.change(lambda snap: snap.update(providers=[], jobs=[], transactions=[], services=[]))
            expect(page.locator("#auction-providers")).to_have_text("Geen aanbieders in deze momentopname.")
            expect(page.locator("#auction-jobs")).to_have_text(
                "Geen opdrachten in de laatste halve minuut. Een afgeronde opdracht blijft 64 blokken in deze lijst.")
            expect(page.locator("#auction-transactions")).to_have_text("Nog geen transacties in deze sessie.")
            expect(page.locator("#auction-services")).to_have_text("Geen prioriteiten in deze momentopname.")
            settled()
            print("PASS null values: a null number, text, time, flag, row or whole section reads 'onbekend' and never 0, "
                  "while a real 0 and its neighbours stay; an empty list says so instead", flush=True)  # fmt: skip

            # ── Backend failure clears the numbers ─────────────────────────────────────────
            fake.change(lambda snap: snap.update(planted(SNAPSHOT)))
            expect(block.locator(".auction-height strong")).to_have_text("1234")
            fake.failing = True
            status = page.get_by_role("status")
            expect(status).to_have_text(UNREACHABLE)
            expect(page.locator("#auction-status p")).to_have_count(1)
            main = page.locator("main").inner_text()
            assert main.count(UNREACHABLE) == 1 and not re.search(r"[0-9]", main.replace(LEAD, "")), main
            assert page.locator("main table, main .auction-height, main dl").count() == 0
            assert page.locator("main .auction-host").all_text_contents() == ["Geen actuele gegevens."] * 8
            page.wait_for_timeout(1500)
            expect(page.locator("#auction-status p")).to_have_count(1)
            fake.failing = False
            expect(block.locator(".auction-height strong")).to_have_text("1234")
            expect(page.locator("#auction-status p")).to_have_count(0)
            fake.change(lambda snap: snap.update(contract="netcompute-auction/v9"))
            expect(status).to_have_text(UNREACHABLE)
            assert page.locator("main table").count() == 0
            fake.change(lambda snap: snap.update(contract="netcompute-auction/v1"))
            expect(page.locator("#auction-status p")).to_have_count(0)
            expect(page.locator("main table")).to_have_count(5)
            settled(503)
            print("PASS backend failure: one status message 'De veiling is nu niet bereikbaar.', every section cleared (no "
                  "digit of the last answer left on the page), the message is not repeated while it lasts and goes away "
                  "when the backend answers again; a snapshot of another contract is treated the same", flush=True)  # fmt: skip

            # ── Planted keys and markup ────────────────────────────────────────────────────
            seen = []

            def record(response):
                seen.append(urlsplit(response.url).path)

            page.on("response", record)
            fake.change(lambda snap: (snap["providers"][0].update(site=MARKUP), snap["services"][0].update(label="<b>Spoed</b>"),
                                      snap["transactions"][1].update(kind="<script>alert(2)</script>")))  # fmt: skip
            page.reload()
            expect(page.locator("#auction-providers tbody tr").first.locator("td").first).to_have_text(MARKUP)
            assert cells(page, "services")[3][0] == "<b>Spoed</b>"
            assert cells(page, "transactions")[1][0] == "<script>alert(2)</script>"
            assert page.locator("main img, main b, main script").count() == 0
            page.wait_for_timeout(1200)
            dom = page.content().lower()
            assert not [marker for marker in MARKERS if marker.decode() in dom] and "prompt" not in dom and "account" not in dom
            fake.failing = True
            expect(page.get_by_role("status")).to_have_text(UNREACHABLE)
            fake.failing = False
            expect(block.locator(".auction-height strong")).to_have_text("1234")
            page.remove_listener("response", record)
            # Everything the page loaded, fetched again as bytes, with the backend answering and failing.
            # A browser fetches the icon when it sees fit (headless Chromium on Linux did not); the rest is
            # exactly what the page needs.
            needed = {"/veiling", "/style.css", "/auction.js", "/api/auction/v1/state"}
            assert needed <= set(seen) <= needed | {"/favicon.svg", "/nedcompute-logo.svg", "/nedcompute-logo-white.svg"}, set(seen)
            assert seen.count("/api/auction/v1/state") >= 3
            bodies = [(path, call(base, path)[2]) for path in sorted(needed | {"/favicon.svg"}) + ["/api/config", "/"]]
            received = page.evaluate("async () => (await fetch('/api/auction/v1/state', {cache: 'no-store'})).text()").encode("utf-8")
            fake.failing = True
            bodies += [("/api/auction/v1/state", received), ("/api/auction/v1/state", call(base, "/api/auction/v1/state")[2])]
            fake.failing = False
            assert json.loads(bodies[-1][1]) == UNAVAILABLE and json.loads(received)["block"]["height"] == 1234
            assert not [(path, leaked(body)) for path, body in bodies if leaked(body)]
            assert not [key for path, body in bodies if path == "/api/auction/v1/state" for key in PLANTED_KEYS if key in body]
            expect(block.locator(".auction-height strong")).to_have_text("1234")
            settled(503)
            print(f"PASS planted content: 'prompt', 'account' and 'answer' keys at every level of the snapshot, and the text of "
                  f"a backend exception, are in none of {len(bodies)} response bodies and nowhere in the DOM; markup in a "
                  "site, a label and a transaction kind is shown as text, no element is created and no dialog opens", flush=True)  # fmt: skip

            # ── axe-core and narrow screens ────────────────────────────────────────────────
            fake.change(lambda snap: snap.update(planted(SNAPSHOT)))
            scan = watched(browser.new_context(viewport={"width": 1280, "height": 900}, bypass_csp=True).new_page())
            passes, scans = 0, 0
            for width, height in ((1280, 900), (320, 700)):
                scan.set_viewport_size({"width": width, "height": height})
                scan.goto("about:blank")
                scan.goto(base + "/veiling")
                expect(scan.locator("#auction-transactions tbody tr")).to_have_count(3)
                no_overflow(scan)
                passes += axe_scan(scan, f"veiling at {width}px")
                fake.failing = True
                expect(scan.get_by_role("status")).to_have_text(UNREACHABLE)
                no_overflow(scan)
                passes += axe_scan(scan, f"veiling unreachable at {width}px")
                fake.failing = False
                expect(scan.locator("#auction-transactions tbody tr")).to_have_count(3)
                scans += 2
            regions = scan.locator("main .table-wrap")
            expect(regions).to_have_count(5)
            assert scan.locator('main .table-wrap:not([role="region"][tabindex="0"][aria-label])').count() == 0
            assert len(set(regions.evaluate_all("els => els.map(e => e.getAttribute('aria-label'))"))) == 5
            wide = sum(regions.evaluate_all("els => els.map(e => e.scrollWidth > e.clientWidth)"))
            assert wide >= 2, wide
            # Keyboard only: the skip link, then every table region is a Tab stop and scrolls with the arrow keys.
            scan.keyboard.press("Tab")
            expect(scan.locator("a.skip")).to_be_focused()
            scan.keyboard.press("Enter")
            expect(scan.locator("#main")).to_be_focused()
            # The pointer to the chat demo, where a visitor places a bid, comes first.
            scan.keyboard.press("Tab")
            expect(scan.locator('main a[href="/chat"]')).to_be_focused()
            for index in range(5):
                scan.keyboard.press("Tab")
                expect(regions.nth(index)).to_be_focused()
            jobs = scan.locator("#auction-jobs .table-wrap")
            jobs.focus()
            scan.keyboard.press("ArrowRight")
            scan.wait_for_function("document.querySelector('#auction-jobs .table-wrap').scrollLeft > 0")
            fake.change(lambda snap: snap["jobs"][2].update(cost=33))
            expect(scan.locator("#auction-jobs tbody tr").first.locator("td").nth(3)).to_have_text("33")
            assert jobs.evaluate("e => e.scrollLeft") > 0 and jobs.evaluate("e => e === document.activeElement")
            scan.goto("about:blank")
            scan.context.close()
            page.goto("about:blank")  # stop polling before this server goes away
            settled(503)
            print(f"PASS axe-core WCAG 2.0/2.1/2.2 A+AA and best-practice rules: 0 violations in {scans} scans of /veiling, with "
                  f"data and unreachable, at 1280px and 320px ({passes} rule passes); no horizontal page overflow at 320px, "
                  "where the four tables scroll inside their own labelled regions, reachable by Tab from the skip link, and "
                  "a refresh keeps the scroll position and the focus", flush=True)  # fmt: skip
        browser.close()


if __name__ == "__main__":
    view_checks()
    http_checks()
    browser_checks()
    print("ALL AUCTION VIEW CHECKS PASSED (synthetic fake backend only; no ledger or market involved)")
