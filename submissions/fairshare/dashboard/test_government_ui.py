"""Focused local browser checks for the government-UI stack (no provider calls)."""
import contextlib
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

from playwright.sync_api import sync_playwright, expect
import server

HERE = Path(__file__).resolve().parent
OUT = HERE / "evidence/government-ui"
OUT.mkdir(parents=True, exist_ok=True)
original = json.loads(server.FIXTURE.read_text())


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def dashboard(source, origin=None):
    p = port()
    args = [sys.executable, "-B", str(HERE / "server.py"), "--host", "127.0.0.1",
            "--port", str(p), "--source", source]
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
        page.viewport_size, page.evaluate("document.documentElement.scrollWidth")
    )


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
        ("--ink", "--white", 4.5), ("--muted", "--white", 4.5),
        ("--muted", "--paper", 4.5), ("--blue", "--white", 4.5),
        ("--blue", "--paper", 4.5), ("--white", "--navy", 4.5),
        ("--white", "--navy-deep", 4.5), ("--white", "--blue", 4.5),
        ("--navy", "--soft", 4.5), ("--warn", "--warnbg", 4.5),
        ("--bad", "--badbg", 4.5), ("--good", "--goodbg", 4.5),
        ("--focus", "--white", 3), ("--focus", "--paper", 3),
        ("--focus", "--soft", 3),
    ]
    tokens = page.evaluate("""() => Object.fromEntries(
        Array.from(document.styleSheets[0].cssRules[0].style)
        .filter(k => k.startsWith('--')).map(k => [k, getComputedStyle(document.documentElement).getPropertyValue(k)]))""")
    for fg, bg, minimum in pairs:
        ratio = contrast(rgb(tokens[fg]), rgb(tokens[bg]))
        assert ratio >= minimum, (fg, bg, ratio)
        print(f"PASS contrast {fg}/{bg}: {ratio:.2f}:1 (minimum {minimum}:1)")
    assert contrast(rgb("ffcf77"), rgb(tokens["--navy"])) >= 3
    assert contrast(rgb("718a9f"), rgb(tokens["--white"])) >= 3
    print("PASS navigation focus and form-field border contrast")


class Stub(BaseHTTPRequestHandler):
    calls = 0

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path != "/demo/v1/snapshot":
            self.send_error(404)
            return
        type(self).calls += 1
        data = json.loads(json.dumps(original))
        data.update(fixture=False, generated_at=dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="seconds").replace("+00:00", "Z"), stale_after_s=60,
            run_id="controlled-ui-test-no-provider")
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
        page = browser.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=1,
                                reduced_motion="no-preference")
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(base)
        expect(page.locator("#notice")).to_contain_text("VOORBEELDDATA")
        expect(page.get_by_role("navigation", name="Hoofdnavigatie")).to_be_visible()
        expect(page.get_by_role("heading", level=1)).to_have_count(1)
        expect(page.get_by_role("main")).to_have_count(1)
        expect(page.locator("html")).to_have_attribute("lang", "nl")
        assert page.get_by_role("navigation", name="Hoofdnavigatie").get_by_role("link").all_text_contents() == [
            "Overzicht", "Organisaties", "Capaciteit", "Routering", "Verrekening", "Veiligheid", "Over dit netwerk"
        ]
        expect(page.locator(".prototype")).to_contain_text("geen officiële overheidsdienst")
        expect(page.locator("#issues")).to_contain_text("Geen quantumveilige status toegekend")
        expect(page.locator("#evaluation-output")).to_contain_text("Geen afzonderlijke evaluatierapporten")
        expect(page.locator("#comparison-default")).to_be_visible()
        assert page.locator("#evaluation-output table").count() == 0
        expect(page.locator("#auto-refresh")).to_be_disabled()
        print("PASS Dutch landmarks, seven navigation items, prototype and evidence caveats, no unconfigured evaluation scores")
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.className") == "skip"
        page.keyboard.press("Enter")
        assert page.evaluate("document.activeElement.id") == "main"
        page.get_by_role("link", name="Routering", exact=True).focus()
        page.keyboard.press("Enter")
        expect(page.get_by_role("link", name="Routering", exact=True)).to_have_attribute("aria-current", "location")
        assert page.locator("#routes").evaluate("(e) => e.getBoundingClientRect().top >= document.querySelector('.top').getBoundingClientRect().bottom - 1")
        print("PASS keyboard skip link moves focus, hash navigation, current-location and sticky header clearance")
        page.get_by_label("Focus op herkomst").focus()
        assert page.evaluate("document.activeElement.id") == "origin-filter"
        # Native macOS select popup is not reliably controllable in headless Chromium.
        # Test focus/label and selection separately; manual keyboard selection remains open.
        page.get_by_label("Focus op herkomst").select_option("ministerie")
        expect(page.get_by_label("Focus op herkomst")).to_have_value("ministerie")
        assert page.locator("#origin-filter").evaluate("(e) => getComputedStyle(e).outlineStyle === 'solid'")
        page.get_by_label("Focus op herkomst").select_option("")
        expect(page.locator("#comparison-default article")).to_have_count(3)
        assert page.locator("#route-overview th[scope=row]").count() > 0
        assert page.locator("meter[aria-label]").count() > 0
        print("PASS labelled filter focus and selection, visible focus, table row headers and capacity meter labels (native popup keyboard not verified)")
        check_tokens(page)
        route_button = page.get_by_role("button", name="Toon routeanimatie")
        route_button.focus()
        assert page.locator("#route-preview .route-motion").count() == 0
        page.keyboard.press("Enter")
        animated = page.locator("#route-preview .route-motion")
        assert animated.count() > 0
        assert page.locator("#route-preview .route-motion:not([data-allowed])").count() == 0
        props = animated.first.evaluate("(e) => {const s=getComputedStyle(e); return [s.animationName,s.animationDuration,s.animationIterationCount]}")
        assert props == ["route-illustration", "0.62s", "1"], props
        expect(page.locator("#motion-status")).to_contain_text("geen live verkeer")
        page.wait_for_function(
            """() => document.querySelector('#route-preview').getAnimations({subtree: true})
                .filter(animation => animation.animationName === 'route-illustration')
                .every(animation => animation.playState === 'finished')""",
            timeout=5000,
        )
        print("PASS keyboard-triggered 620ms one-shot animation, allowed routes only, no autoplay or looping")
        page.emulate_media(reduced_motion="reduce")
        expect(route_button).to_be_disabled()
        expect(page.locator("#motion-status")).to_contain_text("bewegingsvoorkeur")
        assert animated.first.evaluate("(e)=>getComputedStyle(e).animationName") == "none"
        assert page.locator(".navigation a").first.evaluate("(e)=>getComputedStyle(e).transitionDuration") == "0s"
        print("PASS reduced-motion setting disables route animation and link transitions, including live preference changes")
        page.emulate_media(reduced_motion="no-preference")
        expect(route_button).to_be_enabled()
        # Start the overview screenshots on their actual native navigation location.
        page.goto(base)
        expect(page.locator("#notice")).to_contain_text("VOORBEELDDATA")
        expect(page.get_by_role("link", name="Overzicht", exact=True)).to_have_attribute("aria-current", "location")
        no_overflow(page)
        capture(page, "desktop.png")
        page.locator("#route-preview").scroll_into_view_if_needed()
        capture(page, "route-visualisation.png")
        page.locator("#comparison").scroll_into_view_if_needed()
        capture(page, "scenario-comparison.png")
        page.locator("#issues").scroll_into_view_if_needed()
        capture(page, "security-evidence.png")
        # Browser reflow at the effective CSS viewport of 400% on a 1280px display.
        for width, height in [(390, 844), (320, 700), (720, 550), (1024, 768)]:
            page.set_viewport_size({"width": width, "height": height})
            page.evaluate("scrollTo(0,0)")
            no_overflow(page)
            assert page.locator(".navigation a").first.evaluate("(e)=>e.getBoundingClientRect().height >= 44")
            print(f"PASS responsive reflow at {width}x{height}, navigation target >= 44px")
            if width == 390:
                capture(page, "mobile.png")
            if width == 320:
                capture(page, "mobile-320.png")
        page.set_viewport_size({"width": 1440, "height": 1100})
        page.evaluate("document.documentElement.style.fontSize = '200%'")
        no_overflow(page)
        print("PASS 200% text resizing without page-level horizontal overflow")
        page.evaluate("document.documentElement.style.fontSize = ''")
        page.emulate_media(forced_colors="active")
        page.get_by_role("link", name="Routering", exact=True).focus()
        assert page.get_by_role("link", name="Routering", exact=True).evaluate("(e)=>getComputedStyle(e).outlineStyle==='solid'")
        expect(page.locator("#issues")).to_contain_text("Niet beschikbaar")
        print("PASS forced-colors focus and non-colour security labels")
        assert not errors, errors
        page.close()

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    try:
        with dashboard("runtime", f"http://127.0.0.1:{upstream.server_port}") as base:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(base)
            expect(page.locator("#notice")).to_contain_text("RUNTIME")
            toggle = page.get_by_role("button", name="Automatisch verversen")
            expect(toggle).to_have_attribute("aria-pressed", "true")
            toggle.click()
            expect(toggle).to_have_attribute("aria-pressed", "false")
            expect(page.locator("#auto-refresh-status")).to_contain_text("Gepauzeerd")
            initial = Stub.calls
            page.wait_for_timeout(5500)
            assert Stub.calls == initial, (Stub.calls, initial)
            page.get_by_role("button", name="Vernieuwen").click()
            expect(page.locator("#refresh")).to_be_enabled()
            assert Stub.calls == initial + 1
            toggle.click()
            expect(toggle).to_have_attribute("aria-pressed", "true")
            expect(page.locator("#refresh")).to_be_enabled()
            assert Stub.calls == initial + 2
            print("PASS actual polling pause (5.5 seconds, no requests), manual refresh and resume")
            page.close()
    finally:
        upstream.shutdown()
        upstream.server_close()
        thread.join(timeout=3)
    browser.close()
print("ALL GOVERNMENT UI CHECKS PASSED (synthetic fixture and controlled local runtime only)")
