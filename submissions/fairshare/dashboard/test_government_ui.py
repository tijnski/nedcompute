"""Portal UI, interaction and accessibility checks in real Chromium (no provider calls).

Run from this directory with Python + playwright (+ axe-playwright-python for the
automated WCAG scan). Optional evidence directories turn on the checks and
screenshots for saved simulation reports and recorded security evidence:

    python -u test_government_ui.py [--evaluation-dir DIR] [--security-evidence-dir DIR]
"""
import argparse
import contextlib
import copy
import datetime as dt
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import urlopen

from jsonschema import Draft202012Validator, FormatChecker
from playwright.sync_api import sync_playwright, expect
import server

try:
    from axe_playwright_python.sync_playwright import Axe
except ImportError:  # reported as SKIP, never as a pass
    Axe = None

HERE = Path(__file__).resolve().parent
OUT = HERE / "evidence" / "portal"
OUT.mkdir(parents=True, exist_ok=True)
original = json.loads(server.FIXTURE.read_text())
PAGES = [("/", "Overzicht"), ("/organisaties", "Organisaties"), ("/capaciteit", "Capaciteit"),
         ("/routering", "Routering"), ("/verrekening", "Verrekening"), ("/veiligheid", "Veiligheid"),
         ("/over", "Over dit netwerk")]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--evaluation-dir", type=Path)
parser.add_argument("--security-evidence-dir", type=Path)
options = parser.parse_args()


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def dashboard(source, origin=None, extra=()):
    p = port()
    args = [sys.executable, "-B", str(HERE / "server.py"), "--host", "127.0.0.1",
            "--port", str(p), "--source", source, *extra]
    if origin:
        args += ["--runtime-url", origin]
    with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT) as proc:
        base = f"http://127.0.0.1:{p}"
        try:
            for _ in range(50):
                try:
                    with urlopen(base + "/api/config", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Server did not start")
            yield base
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def capture(page, name, full=False):
    page.screenshot(path=str(OUT / name), full_page=full, animations="disabled")


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
        page.url, page.viewport_size, page.evaluate("document.documentElement.scrollWidth"))


def ready(page, url, text="VOORBEELDDATA"):
    page.goto(url)
    expect(page.locator("#notice")).to_contain_text(text)
    expect(page.locator("#status-facts .fact").first).to_be_attached()


def navlink(page, name):
    return page.get_by_role("navigation", name="Hoofdnavigatie").get_by_role("link", name=name, exact=True)


def luminance(rgb):
    values = [int(x) / 255 for x in rgb]
    values = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values]
    return sum(a * b for a, b in zip(values, (.2126, .7152, .0722)))


def contrast(a, b):
    a, b = sorted([luminance(a), luminance(b)])
    return (b + .05) / (a + .05)


def rgb(text):
    text = text.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    assert len(text) == 6, text
    return tuple(int(text[i:i+2], 16) for i in (0, 2, 4))


def check_tokens(page):
    pairs = [
        ("--ink", "--white", 4.5), ("--ink", "--paper", 4.5), ("--muted", "--white", 4.5),
        ("--muted", "--paper", 4.5), ("--muted", "--soft", 4.5), ("--blue", "--white", 4.5),
        ("--blue", "--paper", 4.5), ("--blue", "--soft", 4.5), ("--navy", "--soft", 4.5),
        ("--white", "--navy", 4.5), ("--white", "--navy-deep", 4.5), ("--white", "--blue", 4.5),
        ("--warn", "--warnbg", 4.5), ("--warn", "--white", 4.5), ("--bad", "--badbg", 4.5),
        ("--bad", "--white", 4.5), ("--good", "--goodbg", 4.5), ("--good", "--white", 4.5),
        # Non-text: focus rings, form borders and data marks need 3:1 against their surface.
        ("--focus", "--white", 3), ("--focus", "--paper", 3), ("--focus", "--soft", 3),
        ("--focus-inverse", "--navy", 3), ("--line-strong", "--white", 3), ("--line-strong", "--paper", 3),
        ("--route-local", "--white", 3), ("--route-fed", "--white", 3), ("--route-eu", "--white", 3),
        ("--mode-naive", "--white", 3), ("--mode-coordinated", "--white", 3), ("--mode-fair", "--white", 3),
    ]
    tokens = page.evaluate("""() => Object.fromEntries(
        Array.from(document.styleSheets[0].cssRules[0].style)
        .filter(k => k.startsWith('--')).map(k => [k, getComputedStyle(document.documentElement).getPropertyValue(k)]))""")
    lowest = {}
    for fg, bg, minimum in pairs:
        ratio = contrast(rgb(tokens[fg]), rgb(tokens[bg]))
        assert ratio >= minimum, (fg, bg, ratio)
        lowest[minimum] = min(lowest.get(minimum, 99), ratio)
    print(f"PASS {len(pairs)} design-token contrast pairs; lowest text pair {lowest[4.5]:.2f}:1 (min 4.5), lowest non-text pair {lowest[3]:.2f}:1 (min 3)")


def axe_scan(page, label):
    if Axe is None:
        return None
    for details in page.locator(".page:not([hidden]) details").all():
        details.evaluate("e => e.open = true")
    result = Axe().run(page, options={"runOnly": {"type": "tag", "values": [
        "wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]}})
    violations = result.response["violations"]
    assert not violations, (label, [(v["id"], v["impact"], [n["target"] for n in v["nodes"]][:3]) for v in violations])
    return len(result.response["passes"])


def dense_payload(data):
    """A busier, schema-valid controlled payload: ten decision records over twelve routes.

    It exists to check that the network drawing and charts scale. It is test data sent by
    the local stub below, never a provider run and never shipped as a fixture.
    """
    def decision(i, origin, selected, allowed, reason, excluded=()):
        return {"request_id": f"test-request-{i}", "attempt_id": f"test-attempt-{i}", "origin_org": origin,
                "selected_provider_id": selected, "allowed": allowed, "reason_code": reason,
                "explanation": "Controlled test record; not a measured routing result.",
                "excluded_provider_ids": list(excluded)}
    data["run_id"] = "controlled-dense-test-not-a-provider-run"
    cloud = data["providers"][4]
    cloud.update(status="ready", observed_at=data["generated_at"], execution_mode="mock", model_id="synthetic-model-fixture")
    data["providers"][3]["capacity"]["outstanding_work_units"] = 88
    data["providers"][3]["status"] = "degraded"
    data["decisions"] = [
        decision(1, "ministerie", "provincie-local", True, "completed"),
        decision(2, "ministerie", "provincie-local", True, "accepted"),
        decision(3, "ministerie", "greenpt-eu", True, "completed", ["gemeenten-local"]),
        decision(4, "uitvoering", "uitvoering-local", True, "accepted", ["greenpt-eu"]),
        decision(5, "uitvoering", "uitvoering-local", True, "completed"),
        decision(6, "gemeenten", "provincie-local", True, "accepted", ["uitvoering-local"]),
        decision(7, "provincie", "ministerie-local", True, "completed"),
        decision(8, "ministerie", None, False, "policy_denied", ["greenpt-eu"]),
        decision(9, "uitvoering", "provincie-local", False, "local_protection"),
        decision(10, "gemeenten", "gemeenten-local", True, "accepted"),
    ]
    states = ["completed", "running", "completed", "running", "completed", "queued", "completed", "rejected", "rejected", "reserved"]
    template = data["requests"][0]
    data["requests"] = []
    for record, state in zip(data["decisions"], states):
        request = copy.deepcopy(template)
        request.update(request_id=record["request_id"], attempt_id=record["attempt_id"], origin_org=record["origin_org"],
                       provider_id=record["selected_provider_id"], state=state, reason_code=record["reason_code"])
        data["requests"].append(request)
    for share, (reserved, served, borrowed) in zip(data["shares"], [(30, 22, 8), (40, 40, 0), (20, 10, 0), (45, 25, 20)]):
        share.update(reserved_work_units=reserved, served_work_units=served, borrowed_work_units=borrowed)
    data["errors"] = []
    Draft202012Validator(server.SCHEMA, format_checker=FormatChecker()).validate(data)
    return data


class Stub(BaseHTTPRequestHandler):
    calls = 0
    outstanding = 35
    dense = False

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path != "/demo/v1/snapshot":
            self.send_error(404)
            return
        type(self).calls += 1
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        data = copy.deepcopy(original)
        data.update(fixture=False, generated_at=now, stale_after_s=60, run_id="controlled-ui-test-no-provider")
        for provider in data["providers"]:
            if provider["observed_at"] is not None:
                provider["observed_at"] = now
        data["providers"][0]["capacity"]["outstanding_work_units"] = type(self).outstanding
        if type(self).dense:
            data = dense_payload(data)
        raw = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


with sync_playwright() as pw:
    chrome_path = os.environ.get("CHROME_EXECUTABLE", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    launch = {"executable_path": chrome_path} if Path(chrome_path).exists() else {}
    browser = pw.chromium.launch(headless=True, **launch)
    print("Browser Chromium", browser.version)
    with dashboard("fixture") as base:
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1,
                                reduced_motion="no-preference")
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: msg.type == "error" and errors.append(msg.text))
        ready(page, base)

        # ── Structure, identity, honesty labels ────────────────────────────
        expect(page.locator("html")).to_have_attribute("lang", "nl")
        expect(page.get_by_role("banner")).to_have_count(1)
        expect(page.get_by_role("main")).to_have_count(1)
        expect(page.get_by_role("contentinfo")).to_have_count(1)
        nav = page.get_by_role("navigation", name="Hoofdnavigatie")
        assert nav.get_by_role("link").all_text_contents() == [PAGES[0][1], "Chatdemo", *[title for _, title in PAGES[1:]]]
        expect(page.locator(".prototype")).to_contain_text("geen officiële overheidsdienst")
        expect(page.locator(".phase-tag")).to_have_text("Prototype")
        expect(page.locator("#about")).to_contain_text("geen Rijkswapen")
        expect(page.locator("#issues")).to_contain_text("Geen quantumveilige status toegekend")
        with urlopen(base + "/veiligheid") as response:
            policy = response.headers["Content-Security-Policy"]
        assert policy.startswith("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'")
        # A blocked inline style or script would be logged as a console error and fail the run below.
        assert page.locator("img:not(.brand-logo), script:not([src]), style").count() == 0
        assert page.evaluate("performance.getEntriesByType('resource').every(r => new URL(r.name).origin === location.origin)")
        fonts = page.evaluate("getComputedStyle(document.body).fontFamily")
        assert "Seravek" in fonts and "sans-serif" in fonts
        print("PASS Dutch landmarks, eight navigation items, prototype and identity disclaimers, same-origin resources only")

        # ── Seven pages: real URLs, one visible h1, title, focus, history ──
        for path, title in PAGES:
            nav.get_by_role("link", name=title, exact=True).click()
            assert page.evaluate("location.pathname") == path
            expect(page.locator(f'.page[data-path="{path}"]')).to_be_visible()
            expect(page.get_by_role("heading", level=1)).to_have_count(1)
            expect(nav.get_by_role("link", name=title, exact=True)).to_have_attribute("aria-current", "page")
            assert page.locator(".navigation a[aria-current]").count() == 1
            assert page.title() == f"{title} | NEDcompute"
            # A same-page click can leave the other assertions true while
            # startViewTransition() is still waiting to run its update.
            expect(page.get_by_role("heading", level=1)).to_be_focused()
            no_overflow(page)
        page.go_back()
        expect(page.locator('.page[data-path="/veiligheid"]')).to_be_visible()
        expect(nav.get_by_role("link", name="Veiligheid", exact=True)).to_have_attribute("aria-current", "page")
        ready(page, base + "/capaciteit")
        expect(page.locator('.page[data-path="/capaciteit"]')).to_be_visible()
        expect(page.get_by_role("heading", level=1)).to_have_text("Capaciteit")
        print("PASS seven pages with own URL, single visible h1, document title, heading focus, back button and direct load")

        # ── Keyboard ───────────────────────────────────────────────────────
        ready(page, base)
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.className") == "skip"
        page.keyboard.press("Enter")
        page.wait_for_function("document.activeElement.id === 'main'")
        page.keyboard.press("Tab")
        # The link to the chat demo leads the page; the profile link follows it.
        chat = page.get_by_role("link", name="Open de chatdemo", exact=True)
        expect(chat).to_be_focused()
        expect(chat).to_have_attribute("href", "/chat")
        page.keyboard.press("Tab")
        profile_route = page.locator("#module-federation").get_by_role("link", name="Routebeslissingen bekijken", exact=True)
        expect(profile_route).to_be_focused()
        expect(profile_route).to_have_attribute("href", "/routering")
        assert profile_route.evaluate("e => getComputedStyle(e).outlineStyle") == "solid"
        # The profile link precedes the original twelve network/control focus stops.
        order = []
        for _ in range(12):
            page.keyboard.press("Tab")
            order.append(page.evaluate("(document.activeElement.textContent || document.activeElement.value || document.activeElement.tagName).trim().slice(0, 24)"))
            # A radio shows its ring on the visible label box next to it.
            ring = page.evaluate("(() => { const e = document.activeElement; return getComputedStyle(e.type === 'radio' ? e.nextElementSibling : e).outlineStyle; })()")
            assert ring == "solid", (order, ring)
        assert order[0] == "all" and "Ministerie (fictief)" in order, order
        navlink(page, "Routering").focus()
        page.keyboard.press("Enter")
        expect(page.locator("#routes")).to_be_visible()
        page.get_by_label("Focus op herkomst").focus()
        assert page.evaluate("document.activeElement.id") == "origin-filter"
        # Native macOS select popup is not reliably controllable in headless Chromium.
        page.get_by_label("Focus op herkomst").select_option("ministerie")
        expect(page.locator("#decisions article")).to_have_count(2)
        page.locator("#decisions summary").first.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#decisions details").first).to_have_attribute("open", "")
        expect(page.locator("#decisions .record-body").first).to_contain_text("Routeruitleg")
        navlink(page, "Verrekening").click()
        expect(page.get_by_label("Focus op herkomst")).to_have_value("ministerie")
        expect(page.locator("#usage-data tbody tr")).to_have_count(2)
        page.get_by_label("Focus op herkomst").select_option("")
        print("PASS skip link, visible focus on every stop, keyboard page change, disclosure by keyboard, one filter state across pages (native popup keyboard not verified)")

        # ── Network: routes come from decision records only ───────────────
        ready(page, base)
        records = len(original["decisions"])
        expect(page.locator("#net-summary")).to_contain_text(f"{records} beslisrecords")
        assert page.locator("#net-routes .route").count() == page.locator("#net-panel .route-item").count() == 5
        assert page.locator("#net-routes .route.type-chosen").count() == 2
        assert page.locator("#net-routes .route.type-excluded").count() == 2
        assert page.locator("#net-routes .route.type-denied").count() == 1
        assert page.locator("#net-routes [marker-end]").count() == 2, "only chosen routes carry an arrowhead"
        assert page.locator("#net-routes").get_attribute("aria-hidden") == "true"
        assert page.evaluate("document.getElementById('net-stage').dataset.played") is None, "nothing plays on load"
        page.wait_for_timeout(1200)
        assert page.evaluate("document.getAnimations().filter(a => a.playState === 'running').length") == 0, "nothing moves on its own"
        assert page.evaluate("document.getElementById('net-stage').dataset.played") is None, "no autoplay"
        page.get_by_label("Geweigerd", exact=True).check()
        assert page.locator("#net-routes .route").count() == 1
        expect(page.locator("#net-panel .route-item")).to_have_count(1)
        page.get_by_label("Alle", exact=True).check()
        page.locator('[data-select="ministerie"]').click()
        expect(page.locator('[data-select="ministerie"]')).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#net-panel-title")).to_have_text("Ministerie (fictief)")
        assert page.locator("#net-routes .route.is-active").count() == 3
        assert page.locator('#orgs [data-node="gemeenten"]').get_attribute("class").count("is-dim") == 1
        page.locator("#network").scroll_into_view_if_needed()
        capture(page, "network-organisation-selected.png")
        page.get_by_role("button", name="Alle gemelde routes").click()
        expect(page.locator("#net-panel-title")).to_have_text("Gemelde routes")
        # An excluded route explains itself but offers nothing to replay.
        page.locator("#net-panel .route-item").filter(has_text="Uitgesloten").first.click()
        expect(page.locator("#net-play")).to_have_count(0)
        expect(page.locator("#net-panel")).to_contain_text("niet gekozen")
        page.get_by_role("button", name="Alle gemelde routes").click()
        item = page.locator("#net-panel .route-item").filter(has_text="Ministerie → Provincie")
        item.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#net-panel-title")).to_have_text("Ministerie → Provincie")
        expect(page.locator("#net-panel")).to_contain_text("fixture-request-1")
        play = page.get_by_role("button", name="Speel route af")
        play.focus()
        page.keyboard.press("Enter")
        expect(page.locator("#net-routes .route-line.is-playing")).to_have_count(1)
        assert page.locator("#net-marker").get_attribute("visibility") == "visible"
        page.wait_for_timeout(350)
        capture(page, "network-route-replay.png")
        expect(page.locator("#motion-status")).to_contain_text("geen live verkeer")
        expect(page.locator("#net-routes .route-line.is-playing")).to_have_count(0)
        assert page.locator("#net-marker").get_attribute("visibility") == "hidden"
        assert page.evaluate("document.getElementById('net-stage').dataset.played") == "1"
        print("PASS network draws 5 routes from 3 decision records, filter, organisation and route selection, keyboard-started single replay, no autoplay or loop")

        page.emulate_media(reduced_motion="reduce")
        expect(play).to_be_disabled()
        expect(page.locator("#motion-status")).to_contain_text("bewegingsvoorkeur")
        assert page.locator(".navigation a").first.evaluate("(e)=>getComputedStyle(e).transitionDuration") == "0s"
        assert page.locator("#orgs .bar-fill").first.evaluate("(e)=>getComputedStyle(e).transitionDuration") == "0s"
        navlink(page, "Capaciteit").click()
        expect(page.locator('.page[data-path="/capaciteit"]')).to_be_visible()
        page.emulate_media(reduced_motion="no-preference")
        navlink(page, "Overzicht").click()
        expect(play).to_be_enabled()
        assert page.locator("#orgs .bar-fill").first.evaluate("(e)=>getComputedStyle(e).transitionDuration") == "0.6s"
        print("PASS reduced-motion preference disables replay, transitions and page cross-fade, also when changed during use")

        # ── Semantics of charts and tables ─────────────────────────────────
        page.locator("#matrix-disclosure > summary").click()
        assert page.locator("#route-overview th[scope=row]").count() == 4
        assert page.locator("[role=meter][aria-label][aria-valuenow]").count() >= 12
        assert page.locator("[role=meter]:not([aria-valuenow])").count() == 0
        assert page.locator("[role=img][aria-label]").count() >= 3
        expect(page.locator(".evaluation-table")).to_contain_text("53,28%")
        expect(page.locator(".evaluation-table")).to_contain_text("51,71%")
        assert page.locator(".evaluation-table td").filter(has_text="Niet beschikbaar").count() == 3
        expect(page.get_by_role("region", name="Scenariovergelijking; horizontaal scrollbaar indien nodig")).to_have_count(0)
        navlink(page, "Capaciteit").click()
        expect(page.get_by_role("region", name="Scenariovergelijking; horizontaal scrollbaar indien nodig")).to_have_count(1)
        expect(page.locator("#evaluation-output")).to_contain_text("Geen afzonderlijke evaluatierapporten")
        expect(page.locator("#auto-refresh")).to_be_disabled()
        assert page.locator("#utilisation-chart .bar-fill.fill-fixture").count() == 4, "fixture values are hatched"
        expect(page.locator("#evidence-ladder .rung.is-on")).to_have_count(1)
        expect(page.locator("#evidence-ladder .rung.is-on")).to_contain_text("Fixture")
        print("PASS labelled meters and images, row headers, static baseline (6 values, fair-share unavailable), fixture hatching, evidence ladder shows fixture only")
        check_tokens(page)

        # ── Screenshots of every page, desktop ─────────────────────────────
        for path, title in PAGES:
            ready(page, base + path)
            name = path.strip("/") or "overzicht"
            capture(page, f"desktop-{name}.png")
            capture(page, f"desktop-{name}-full.png", full=True)

        # ── Reflow, target size, text resize, forced colours ───────────────
        for width, height in [(320, 700), (390, 844), (768, 1024), (1024, 768), (1440, 900), (1920, 1080)]:
            page.set_viewport_size({"width": width, "height": height})
            for path, _ in PAGES:
                ready(page, base + path)
                no_overflow(page)
                small = page.evaluate("""() => [...document.querySelectorAll('button, select, summary, input, .navigation a, .footer a, .guide a, .onpage a')]
                    .filter(e => e.offsetParent && !e.closest('[hidden]'))
                    .map(e => [e, e.type === 'radio' ? e.parentElement.getBoundingClientRect() : e.getBoundingClientRect()])
                    .filter(([e, r]) => r.width < 24 || r.height < 24).map(([e]) => e.outerHTML.slice(0, 80))""")
                assert not small, (width, path, small)
            if width <= 768:
                expect(page.locator("#menu-button")).to_be_visible()
                expect(page.locator(".navigation")).to_be_hidden()
                page.locator("#menu-button").click()
                expect(page.locator("#menu-button")).to_have_attribute("aria-expanded", "true")
                assert page.locator(".navigation a").first.evaluate("(e)=>e.getBoundingClientRect().height >= 44")
                page.keyboard.press("Escape")
                expect(page.locator("#menu-button")).to_have_attribute("aria-expanded", "false")
            else:
                expect(page.locator(".navigation")).to_be_visible()
            print(f"PASS reflow at {width}x{height} on all seven pages, no horizontal scroll, targets >= 24px")
        for width, name, paths in [(390, "mobile", ["/", "/capaciteit", "/routering", "/veiligheid"]),
                                   (320, "mobile-320", ["/"]), (768, "tablet", ["/", "/capaciteit"])]:
            page.set_viewport_size({"width": width, "height": 844 if width < 700 else 1024})
            for path in paths:
                ready(page, base + path)
                capture(page, f"{name}-{path.strip('/') or 'overzicht'}.png")
                if width == 390:
                    capture(page, f"{name}-{path.strip('/') or 'overzicht'}-full.png", full=True)
        page.set_viewport_size({"width": 390, "height": 844})
        ready(page, base)
        page.locator("#net-stage").scroll_into_view_if_needed()
        capture(page, "mobile-network-rail.png")
        page.set_viewport_size({"width": 1440, "height": 900})
        for path, _ in PAGES:
            ready(page, base + path)
            page.evaluate("document.documentElement.style.fontSize = '200%'")
            page.wait_for_timeout(100)
            no_overflow(page)
            page.evaluate("document.documentElement.style.fontSize = ''")
        print("PASS 200% text size on all seven pages without page-level horizontal overflow")
        ready(page, base)
        page.emulate_media(forced_colors="active")
        link = navlink(page, "Routering")
        link.focus()
        assert link.evaluate("(e)=>getComputedStyle(e).outlineStyle==='solid'")
        assert page.locator("#orgs .bar").first.evaluate("(e)=>getComputedStyle(e).borderTopStyle") == "solid"
        expect(page.locator("#orgs .tag").first).to_contain_text("fixture")
        page.emulate_media(forced_colors="none")
        print("PASS forced-colours focus, bar outlines and text status labels")

        if Axe is None:
            print("SKIP axe-core scan: axe-playwright-python not installed (not a pass)")
        else:
            scan = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True).new_page()
            total = 0
            for path, _ in PAGES:
                ready(scan, base + path)
                total += axe_scan(scan, path)
            scan.set_viewport_size({"width": 390, "height": 844})
            for path, _ in PAGES:
                ready(scan, base + path)
                total += axe_scan(scan, path + " mobile")
            scan.context.close()
            print(f"PASS axe-core WCAG 2.0/2.1/2.2 A+AA and best-practice rules: 0 violations on 7 pages at 1440px and 390px ({total} rule passes)")
        assert not errors, errors
        page.close()

    # ── Optional sources: saved simulation reports and recorded security evidence ──
    if options.evaluation_dir and options.security_evidence_dir:
        extra = ["--evaluation-dir", str(options.evaluation_dir), "--security-evidence-dir", str(options.security_evidence_dir)]
        with dashboard("fixture", extra=extra) as base:
            page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            ready(page, base + "/capaciteit")
            expect(page.locator("#comparison-default")).to_be_hidden()
            expect(page.locator("#evaluation-output")).to_contain_text("Opgeslagen simulatie · geen live meting")
            assert page.locator("#evaluation-output .bar-fill.fill-simulation").count() >= 6
            assert page.locator(".eval-detail tbody tr").count() == 4
            page.locator("#comparison").scroll_into_view_if_needed()
            capture(page, "evidence-scenario-comparison.png")
            page.locator(".eval-detail").scroll_into_view_if_needed()
            capture(page, "evidence-scenario-by-organisation.png")
            ready(page, base + "/veiligheid")
            expect(page.locator("#security-default")).to_be_hidden()
            expect(page.locator("#security-output")).to_contain_text("X25519MLKEM768")
            expect(page.locator("#security-output")).to_contain_text("Komt overeen met manifest")
            expect(page.locator("#issues")).to_contain_text("Geen quantumveilige status toegekend")
            expect(page.locator("#security-output")).not_to_contain_text("quantumveilig netwerk")
            capture(page, "evidence-security-full.png", full=True)
            page.locator("#security-evidence").scroll_into_view_if_needed()
            capture(page, "evidence-security.png")
            ready(page, base + "/verrekening")
            expect(page.locator("#settlement-steps .step.is-on")).to_have_count(2)
            capture(page, "evidence-settlement-full.png", full=True)
            ready(page, base)
            expect(page.locator("#evidence-ladder .rung.is-on")).to_have_count(3)
            capture(page, "evidence-overview-full.png", full=True)
            if Axe is not None:
                scan = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True).new_page()
                for path in ["/capaciteit", "/veiligheid", "/verrekening"]:
                    ready(scan, base + path)
                    axe_scan(scan, path + " with evidence")
                scan.context.close()
                print("PASS axe-core: 0 violations on the pages that show loaded simulation and security evidence")
            assert not errors, errors
            page.close()
            print("PASS saved simulation reports and recorded security evidence shown with their own evidence labels")
    else:
        print("SKIP evidence views: pass --evaluation-dir and --security-evidence-dir (not a pass)")

    # ── Controlled runtime: polling pause, and a capacity change that is seen ──
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    try:
        with dashboard("runtime", f"http://127.0.0.1:{upstream.server_port}") as base:
            page = browser.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="no-preference")
            ready(page, base, "RUNTIME")
            expect(page.locator("#top-source")).to_have_text("Runtime · actueel")
            expect(page.locator("#orgs .tag.good")).to_have_count(4)
            assert page.locator("#orgs .bar-fill.fill-mock").count() == 4 and page.locator("#orgs .bar-fill.fill-fixture").count() == 0
            expect(page.locator("#evidence-ladder .rung.is-on")).to_contain_text("Mock-runtime")
            expect(page.locator("#evidence-ladder .rung").filter(has_text="Live gemeld")).to_contain_text("Geen live providerrespons gemeld")
            capture(page, "runtime-mock-overview.png")
            toggle = page.get_by_role("button", name="Automatisch verversen")
            expect(toggle).to_have_attribute("aria-pressed", "true")
            toggle.click()
            expect(toggle).to_have_attribute("aria-pressed", "false")
            expect(page.locator("#auto-refresh-status")).to_contain_text("gepauzeerd")
            initial = Stub.calls
            page.wait_for_timeout(5500)
            assert Stub.calls == initial, (Stub.calls, initial)
            meter = page.locator('#orgs [data-bar-key="net:ministerie-local"]')
            expect(meter).to_have_attribute("aria-valuenow", "35")
            Stub.outstanding = 80
            page.get_by_role("button", name="Vernieuwen").click()
            expect(meter).to_have_attribute("aria-valuenow", "80")
            assert Stub.calls == initial + 1
            # The bar starts from its previous width and moves to the new one.
            widths = [meter.locator(".bar-fill").evaluate("e => e.getBoundingClientRect().width / e.parentElement.getBoundingClientRect().width") for _ in range(2) if not page.wait_for_timeout(120)]
            assert widths[0] < .8 and widths[0] > .34, widths
            page.wait_for_timeout(700)
            final = meter.locator(".bar-fill").evaluate("e => e.getBoundingClientRect().width / e.parentElement.getBoundingClientRect().width")
            assert abs(final - .8) < .02, final
            toggle.click()
            expect(toggle).to_have_attribute("aria-pressed", "true")
            expect(page.locator("#refresh")).to_be_enabled()
            assert Stub.calls == initial + 2
            print("PASS runtime: fresh ready status, solid (not hatched) bars, polling pause (5.5 s without requests), manual refresh, animated capacity change 35 to 80 RWU, resume")

            # A busier controlled payload: the drawing has to stay truthful and legible.
            Stub.dense, Stub.outstanding = True, 35
            page.get_by_role("button", name="Vernieuwen").click()
            expect(page.locator("#net-summary")).to_contain_text("10 beslisrecords")
            expect(page.locator("#net-summary")).to_contain_text("12 routes")
            assert page.locator("#net-routes .route").count() == 12
            assert page.locator("#net-routes .route.kind-eu.type-chosen").count() == 1
            assert page.locator("#net-routes .route-count").all_text_contents() == ["2×", "2×"]
            assert page.locator("#net-routes [marker-end]").count() == 6, "six chosen routes, six arrowheads"
            bars = page.locator("#orgs .port").evaluate_all("els => els.map(e => e.getBoundingClientRect().height)")
            assert max(bars) > 40 and min(bars) >= 11, bars
            expect(page.locator("#route-overview")).to_contain_text("2 gekozen")
            expect(page.locator('#orgs [data-node="gemeenten"] .tag.warn')).to_contain_text("Beperkt")
            no_overflow(page)
            page.locator("#net-stage").scroll_into_view_if_needed()
            page.evaluate("scrollBy(0, -130)")
            capture(page, "runtime-controlled-dense-network.png")
            page.get_by_label("Gekozen", exact=True).check()
            assert page.locator("#net-routes .route").count() == 6
            navlink(page, "Capaciteit").click()
            shares = page.locator("#share-chart")
            assert shares.locator('[role="meter"][aria-label*="actief geleend"]').evaluate_all(
                "els => els.map(e => Number(e.getAttribute('aria-valuenow')))"
            ) == [8, 0, 0, 20]
            expect(shares.get_by_role("meter", name="Gemeenten: gereserveerd 45 RWU", exact=True)).to_have_attribute("aria-valuenow", "45")
            expect(shares.get_by_role("meter", name="Gemeenten: waarvan actief geleend 20 RWU", exact=True)).to_have_attribute("aria-valuenow", "20")
            expect(shares.get_by_role("meter", name="Gemeenten: afgerond in rekenvenster 25 RWU", exact=True)).to_have_attribute("aria-valuenow", "25")
            expect(shares).not_to_contain_text("25 + 20 RWU")
            expect(shares).not_to_contain_text("Bediend uit eigen aandeel")
            assert page.locator("#counts .state-part").count() == 5
            page.wait_for_timeout(500)  # let the page cross-fade finish before a full-page capture
            page.evaluate("scrollTo(0, 0)")
            capture(page, "runtime-controlled-dense-capacity.png", full=True)
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(base)
            expect(page.locator("#net-summary")).to_contain_text("12 routes")
            no_overflow(page)
            page.locator("#net-stage").scroll_into_view_if_needed()
            capture(page, "runtime-controlled-dense-network-mobile.png")
            print("PASS controlled dense payload: 10 decision records drawn as 12 routes, counts, EU-cloud route, gateway bars sized to their routes, borrowing chart, desktop and mobile")
            page.close()
    finally:
        upstream.shutdown()
        upstream.server_close()
        thread.join(timeout=3)
    browser.close()
print("ALL PORTAL UI CHECKS PASSED (synthetic fixture, saved evidence and controlled local runtime only)")
