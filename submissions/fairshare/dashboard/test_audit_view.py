"""Browser, disclosure and accessibility checks for the read-only Audit & privacy page.

    python -u test_audit_view.py

Every fixture is synthetic and defined below. No ledger, prover, gateway or provider runs,
and no screenshot is written.
"""
import contextlib
import copy
import json
import os
from pathlib import Path
import re
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import sync_playwright, expect
import audit_view
import server

CIRCUIT = "usage-batch-v1.bls12-381.groth16.n64.t64"
BIG = "123456789012345678901234567890"  # far above 2**53: has to arrive as the same text
ACCEPTING = "Nieuwe vertrouwelijke opdrachten konden worden geaccepteerd"


def totals(**changes):
    values = {"attempts": "8", "logical_jobs": "7", "receipts": "5", "completed": "5", "partial": "0",
              "failed": "1", "cancelled": "0", "rejected": "1", "unknown_outcome": "1", "billable": "5",
              "unknown_usage_attempts": "3", "units_mock_token_estimate": "160", "units_provider_reported": "0",
              "units_independently_measured": "0", "input_tokens": "64", "output_tokens": "256", "charge": "72",
              "adjustments": "0", "adjustment_credit": "0", "adjustment_debit": "0", "policy_exceptions": "0",
              "gap_records": "2"}
    values.update(changes)
    return values


def stream(organisation, status, epochs=0, incomplete=0, disclosure=None):
    return {"organisation": organisation, "epochs_finalized": epochs, "incomplete_intervals": incomplete,
            "source_pending": status == "pending", "proof_status": status,
            "disclosures": 0 if disclosure is None else 1, "disclosure": disclosure}


def envelope(organisation, epoch, height, gap):
    return {"stream": organisation, "epoch": epoch, "height": height, "circuit": CIRCUIT, "gap": gap,
            "source_revision": epoch, "proof_bytes": 244, "verified": True}


FIXTURE = {
    "schema_version": "onegov-confidential-audit/v1",
    "audience": "organisation",
    "execution": "secure_loopback_mock",
    "as_of_ms": 1796821565749,
    "ledger": {"profile": "onegov-audit/v1", "chain": "9f" + "0" * 62, "height": 12, "validators": 4,
               "finalized_by": ["gemeenten", "ministerie", "provincie"]},
    "circuit": {"id": CIRCUIT, "curve": "bls12-381", "scheme": "groth16", "status": "active",
                "setup": "dev-local-single-party", "vk_sha256": "ab" * 32},
    "min_cohort": 5,
    "streams": [
        stream("gemeenten", "verified", 3, 1, {"epoch": 2, "events": "9", "totals": totals()}),
        stream("ministerie", "pending"),
        stream("provincie", "verified", 2, 0, {"epoch": 1, "events": "6", "totals": totals(
            attempts="6", logical_jobs="6", receipts="6", completed="6", failed="0", rejected="0",
            unknown_outcome="0", billable="6", unknown_usage_attempts="0", units_mock_token_estimate="0",
            units_provider_reported=BIG, charge="90", gap_records="0")}),
        stream("uitvoering", "none"),
    ],
    "envelopes": [envelope("gemeenten", 0, 5, 0), envelope("gemeenten", 1, 8, 1), envelope("provincie", 0, 9, 0)],
    "retention": {
        "organisation": "gemeenten", "max_retention_hours": 720,
        "registered_events": 9, "proven_events": 9, "unproven_events": 0, "gap_events": 2,
        "retained_records": 5, "open_attempts": 0, "content_items_retained": 1,
        "vault": {"retained": 6, "expired": 0, "purge_pending": 0, "purge_failed": 0, "missed_bound": 0},
        "last_purge": {"observed_at": 1796821500, "purged": 3, "purge_pending": 0, "purge_failed": 0, "complete": True},
        "intake": {"accepting": True, "reason": None},
    },
}
# Every key name of the v1 contract. Anything else in a served summary is a disclosure failure.
CONTRACT_KEYS = set(totals()) | set("""
    schema_version audience execution as_of_ms ledger circuit min_cohort streams envelopes retention
    profile chain height validators finalized_by id curve scheme status setup vk_sha256
    organisation epochs_finalized incomplete_intervals source_pending proof_status disclosures disclosure
    epoch events totals stream gap source_revision proof_bytes verified
    max_retention_hours registered_events proven_events unproven_events gap_events retained_records
    open_attempts content_items_retained vault last_purge intake retained expired purge_pending purge_failed
    missed_bound observed_at purged complete accepting reason""".split())
# Names of identifiers and payloads. The contract's own aggregate counters (attempts, output_tokens,
# open_attempts, content_items_retained, ...) contain these words, so the names are matched whole.
PAYLOAD_KEY = re.compile(r"(?:job|attempt|prompt|output|blinding|opening|item|token)(?:_ids?)?|.*_ids?")

# Malformed summaries that carry what this page must never show. Markers are matched case-insensitively.
PLANTED = {
    "job identifier": lambda d: d.update(job_id="synthetic-job-marker-4711"),
    "prompt": lambda d: d["streams"][0].update(prompt="SYNTHETIC-PROMPT-MARKER vertrouwelijke burgerbrief"),
    "total outside the allowlist": lambda d: d["streams"][0]["disclosure"]["totals"].update(per_job_units="987650001234"),
    "blob location": lambda d: d["retention"].update(blob_location="file:///synthetic-marker/vault/blob-0001"),
    "commitment opening": lambda d: d["envelopes"][0].update(blinding="5e11e7-synthetic-opening-marker"),
    "markup in a known field": lambda d: d["streams"][1].update(organisation="<img src=x onerror=alert(1)>synthetic-markup-marker"),
    "text in a total": lambda d: d["streams"][0]["disclosure"]["totals"].update(attempts="8 synthetic-total-marker"),
}
MARKERS = [b"job_id", b"prompt", b"per_job_units", b"blob_location", b"blinding", b"onerror", b"987650001234",
           b"synthetic-job-marker", b"synthetic-prompt-marker", b"synthetic-marker/vault",
           b"synthetic-opening-marker", b"synthetic-markup-marker", b"synthetic-total-marker"]
REFUSED = {
    "missing field": lambda d: d.pop("min_cohort"),
    "other schema version": lambda d: d.update(schema_version="onegov-confidential-audit/v2"),
    "unknown audience": lambda d: d.update(audience="auditor"),
    "unknown execution": lambda d: d.update(execution="live"),
    "unknown proof status": lambda d: d["streams"][0].update(proof_status="trusted"),
    "missing total": lambda d: d["streams"][0]["disclosure"]["totals"].pop("gap_records"),
    "integer total": lambda d: d["streams"][0]["disclosure"]["totals"].update(attempts=8),
    "decimal-point total": lambda d: d["streams"][0]["disclosure"]["totals"].update(charge="72.0"),
    "negative total": lambda d: d["streams"][0]["disclosure"]["totals"].update(charge="-1"),
    "zero-padded total": lambda d: d["streams"][0]["disclosure"]["totals"].update(charge="072"),
    "exponent total": lambda d: d["streams"][0]["disclosure"]["totals"].update(charge="7e1"),
    "non-ASCII digit total": lambda d: d["streams"][0]["disclosure"]["totals"].update(charge="٧٢"),
    "non-decimal event count": lambda d: d["streams"][0]["disclosure"].update(events=9),
    "boolean as count": lambda d: d["ledger"].update(height=True),
    "float as count": lambda d: d["ledger"].update(height=12.0),
    "count a browser would round": lambda d: d["ledger"].update(height=2**53),
    "negative count": lambda d: d["streams"][0].update(incomplete_intervals=-1),
    "gap flag out of range": lambda d: d["envelopes"][0].update(gap=2),
    "envelope status as text": lambda d: d["envelopes"][0].update(verified="true"),
    "short key digest": lambda d: d["circuit"].update(vk_sha256="ab"),
    "duplicate organisation": lambda d: d["streams"][1].update(organisation="gemeenten"),
    "public view with retention status": lambda d: d.update(audience="public"),
    "refused intake without reason": lambda d: d["retention"]["intake"].update(accepting=False),
    "empty cohort": lambda d: d.update(min_cohort=0),
    "streams not a list": lambda d: d.update(streams={}),
}


def variant(*changes):
    data = copy.deepcopy(FIXTURE)
    for change in changes:
        change(data)
    return data


def retention(change):
    return variant(lambda d: change(d["retention"]))


def leaked(body):
    return [marker.decode() for marker in MARKERS if marker in body.lower()]


def refused(data):
    """Both entry points raise ValueError, with a message that repeats nothing from the input."""
    for check in (audit_view.validate, audit_view.page):
        try:
            check(data)
        except ValueError as exc:
            assert not leaked(str(exc).encode()), exc
        else:
            return False
    return True


def keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys(item)


@contextlib.contextmanager
def viewer(**sources):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler("fixture", None, **sources))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def get(url, method="GET", headers=None):
    try:
        with urlopen(Request(url, method=method, headers=headers or {}), timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def browse(page, url):
    """Load ``url`` and return the body of every response the browser received, by path."""
    responses = []

    def record(response):
        responses.append(response)

    page.on("response", record)
    try:
        page.goto(url)
        page.wait_for_load_state("networkidle")
    finally:
        page.remove_listener("response", record)
    return {urlsplit(response.url).path: response.body() for response in responses}


def region(page, name):
    return page.get_by_role("region", name=name, exact=True)


def cells(scope, name):
    """The data cells of the table row whose row header is exactly ``name``."""
    return scope.get_by_role("row").filter(has=scope.page.get_by_role("rowheader", name=name, exact=True)).get_by_role("cell")


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (page.url, page.viewport_size)


def axe_scan(page, label):
    result = Axe().run(page, options={"runOnly": {"type": "tag", "values": [
        "wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]}})
    violations = result.response["violations"]
    assert not violations, (label, [(v["id"], v["impact"], [n["target"] for n in v["nodes"]][:3]) for v in violations])
    return len(result.response["passes"])


# ── The view itself: closed input contract, no browser needed ──────────────────────────────
audit_view.validate(FIXTURE)
shown = [name for _, rows in audit_view.DISCLOSED for _, name, _ in rows]
assert len(audit_view.TOTALS) == 22 and set(audit_view.TOTALS) == set(totals()) and sorted(shown) == sorted(audit_view.TOTALS)
html = audit_view.page(FIXTURE).decode("utf-8")
assert html.startswith("<!doctype html>\n<html lang=\"nl\">") and "<title>Audit &amp; privacy | NEDcompute</title>" in html
assert "<h1>Audit &amp; privacy</h1>" in html and BIG in html
# The one image of a page is the logo in the header, a file of this portal.
assert not re.search(r"<script|<style|<img(?! class=.brand-logo[ a-z-]*. src=./nedcompute-logo(-white)?\.svg. )|<iframe|\sstyle=|\son[a-z]+=", html), "no inline script, style or handler"
assert set(re.findall(r'(?:href|src)="([^"]*)"', html)) == {
    "/favicon.svg", "/nedcompute-logo.svg", "/nedcompute-logo-white.svg", "/style.css", "#main", "/", "/chat", "/organisaties", "/capaciteit",
    "/routering", "/verrekening", "/veiligheid", "/over", "/audit", "/api/audit/v1",
    "/veiligheid#mock-validatoren",
}
assert all(refused(value) for value in (None, [], "audit", 5, {}))
for name, change in {**PLANTED, **REFUSED}.items():
    assert refused(variant(change)), name
for name, change in PLANTED.items():
    assert leaked(json.dumps(variant(change)).encode()), f"{name}: fixture plants no marker"
assert not leaked(json.dumps(FIXTURE).encode()) and not leaked(html.encode())
for accepted in (variant(lambda d: d.update(audience="public", retention=None)),
                 variant(lambda d: d.update(retention=None)),
                 retention(lambda r: r.update(last_purge=None)),
                 variant(lambda d: d.update(streams=[], envelopes=[]), lambda d: d["ledger"].update(finalized_by=[]))):
    audit_view.page(accepted)
# States the fixture does not reach: a setup that is not the development one gets no setup claim at
# all, a disabled circuit is named, and an envelope that failed verification is never shown as verified.
other = audit_view.page(variant(lambda d: d["circuit"].update(setup="other-setup", status="disabled"),
                                lambda d: d["envelopes"][0].update(verified=False))).decode("utf-8")
assert "ontwikkelsetup" in html and "ontwikkelsetup" not in other and "ceremonie" not in other
assert "Uitgeschakeld" in other and "Uitgeschakeld" not in html
assert "Bewijs niet geverifieerd" in other and "Bewijs niet geverifieerd" not in html
print(f"PASS closed input contract: 22 allowlisted totals each shown once, {len(PLANTED) + len(REFUSED) + 5} "
      "malformed summaries refused with a message that repeats no input, totals above 2**53 kept as text", flush=True)

with sync_playwright() as pw:
    chrome_path = os.environ.get("CHROME_EXECUTABLE", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    launch = {"executable_path": chrome_path} if Path(chrome_path).exists() else {}
    browser = pw.chromium.launch(headless=True, **launch)
    print("Browser Chromium", browser.version, flush=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    # A blocked inline style or script, or a failed asset, is logged as a console error.
    page.on("console", lambda msg: msg.type == "error" and errors.append(msg.text))

    # ── Organisation view: structure, status labels, totals, envelopes ─────────────────────
    with viewer(audit=FIXTURE) as base:
        bodies = browse(page, base + "/audit")
        assert set(bodies) - {"/favicon.svg", "/nedcompute-logo.svg", "/nedcompute-logo-white.svg"} == {"/audit", "/style.css"}, sorted(bodies)
        expect(page).to_have_title("Audit & privacy | NEDcompute")
        expect(page.locator("html")).to_have_attribute("lang", "nl")
        expect(page.get_by_role("banner")).to_have_count(1)
        expect(page.get_by_role("main")).to_have_count(1)
        expect(page.get_by_role("heading", level=1)).to_have_text("Audit & privacy")
        expect(page.locator("main h2")).to_have_text([
            "Bewijsstatus per organisatie", "Vrijgegeven totalen", "Bewijsenveloppen",
            "Bewaartermijn en verwijdering", "Grootboek en sleutel", "Wat dit wel en niet aantoont"])
        assert page.locator("main > section:not([aria-labelledby])").count() == 0
        expect(page.locator(".page-head")).to_contain_text("gesimuleerde inferentie")
        expect(page.locator(".page-head")).to_contain_text("lokale ontwikkelsetup van één partij, geen ceremonie")
        assert page.locator("img:not(.brand-logo), script, style, [style]").count() == 0
        assert page.evaluate("performance.getEntriesByType('resource').every(r => new URL(r.name).origin === location.origin)")
        assert "Seravek" in page.evaluate("getComputedStyle(document.body).fontFamily"), "portal stylesheet applied"
        status, headers, body = get(base + "/audit")
        assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8" and body == bodies["/audit"]
        assert headers["Content-Security-Policy"].startswith("default-src 'none'; script-src 'self'; style-src 'self'")
        print("PASS /audit: Dutch landmarks, six labelled sections, prototype and development-setup note, "
              "strict CSP, only the portal stylesheet loaded", flush=True)

        proofs = region(page, "Afgeronde epochs en bewijsstatus")
        expect(cells(proofs, "gemeenten")).to_have_text(["3", "Bewijs geverifieerd · broninterval onvolledig", "1"])
        expect(cells(proofs, "ministerie")).to_have_text(["0", "Bewijs in behandeling", "0"])
        expect(cells(proofs, "provincie")).to_have_text(["2", "Bewijs geverifieerd", "0"])
        expect(cells(proofs, "uitvoering")).to_have_text(["0", "Nog geen bewijs", "0"])
        print("PASS proof status: verified, verified with incomplete source interval, pending and none "
              "are four different texts", flush=True)

        released = region(page, "Vrijgegeven cumulatieve totalen per organisatie")
        expect(released.get_by_role("columnheader")).to_have_text(["Onderdeel", "gemeenten", "provincie", "Eenheid"])
        for label, expected in {
            "Epoch van de vrijgave": ["2", "1", "volgnummer"],
            "Gebeurtenissen": ["9", "6", "aantal"],
            "Pogingen": ["8", "6", "aantal"],
            "Logische opdrachten": ["7", "6", "aantal"],
            "Ontvangstbewijzen": ["5", "6", "aantal"],
            "Uitkomst: onbekend": ["1", "0", "aantal"],
            "Geschat (mock-tokenschatting)": ["160", "0", "milli-RWU"],
            "Door aanbieder gerapporteerd": ["0", BIG, "milli-RWU"],
            "Onafhankelijk gemeten": ["0", "0", "milli-RWU"],
            "Gebruik onbekend (pogingen)": ["3", "0", "aantal"],
            "Kosten": ["72", "90", "credits"],
            "Beleidsuitzonderingen": ["0", "0", "aantal"],
            "Niet-bewezen gebeurtenissen": ["2", "0", "aantal"],
        }.items():
            expect(cells(released, label)).to_have_text(expected)
        disclosed = page.locator('section[aria-labelledby="audit-totals"]')
        expect(disclosed.locator(".evidence-label")).to_have_text(
            "Totalen van ministerie en uitvoering: nog niet vrijgegeven; minimaal 5 pogingen vereist.")
        expect(disclosed).to_contain_text("Onbekend gebruik is niet nul")
        expect(disclosed).to_contain_text("fictieve referentie-werkeenheden")
        expect(disclosed).to_contain_text("fictieve credits")
        print("PASS totals: disclosed for two organisations with estimated and provider-reported usage apart, "
              "a 30-digit total unchanged, protected (not zero) for the two without a disclosure", flush=True)

        ledgered = region(page, "Bewijsenveloppen op het grootboek")
        expect(ledgered.locator("tbody tr").nth(0).get_by_role("cell")).to_have_text(
            ["0", "5", CIRCUIT, "Bewijs geverifieerd", "244"])
        expect(ledgered.locator("tbody tr").nth(1).get_by_role("cell")).to_have_text(
            ["1", "8", CIRCUIT, "Broninterval onvolledig", "244"])
        key = region(page, "Laatste gecertificeerde blok en verificatiesleutel")
        expect(cells(key, "Ondertekenaars van het laatste blok")).to_have_text(["gemeenten, ministerie, provincie"])
        expect(cells(key, "Verificatiesleutel (SHA-256)")).to_have_text(["ab" * 32])
        expect(cells(key, "Status van het circuit")).to_have_text(["Actief"])
        expect(page.get_by_role("link", name="Samenvatting als JSON")).to_have_attribute("href", "/api/audit/v1")
        limits = page.locator('section[aria-labelledby="audit-limits"]')
        for text in ("geregistreerde records de rekenregels", "niet aan dat een aanbieder een bepaald model",
                     "GPU-capaciteit", "beheerde bewijsdetails niet meer via de auditvault op te zoeken",
                     "geen verwijdering van alle kopieën in het hele systeem", "geen juridische certificering"):
            expect(limits).to_contain_text(text)
        print("PASS envelopes flag the incomplete source interval; ledger, key digest, JSON link and the "
              "stated limits are shown", flush=True)

        kept = page.locator('section[aria-labelledby="audit-retention"]')
        expect(kept.locator(".tag")).to_have_text(["Verwijdering bevestigd", ACCEPTING])
        expect(kept.locator(".notice")).to_have_count(0)
        state = region(page, "Bewaarstatus van gemeenten")
        expect(cells(state, "Maximale bewaartermijn")).to_have_text(["720 uur"])
        expect(cells(state, "Bewaarde records")).to_have_text(["5"])
        expect(cells(state, "Geregistreerde gebeurtenissen")).to_have_text(["9"])
        expect(cells(state, "Bewezen gebeurtenissen")).to_have_text(["9"])

        # ── Keyboard: skip link, then every table region and the one link in main ──────────
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.className") == "skip"
        page.keyboard.press("Enter")
        page.wait_for_function("document.activeElement.id === 'main'")
        assert page.locator('.table-wrap:not([role="region"][tabindex="0"][aria-label])').count() == 0
        assert page.locator(".table-wrap:not(:has(caption))").count() == 0
        names = page.locator(".table-wrap").evaluate_all("els => els.map(e => e.getAttribute('aria-label'))")
        assert len(names) == 5 and len(set(names)) == 5, names
        stops = []
        for _ in range(len(names) + 2):
            page.keyboard.press("Tab")
            stops.append(page.evaluate("""(() => { const e = document.activeElement;
                return [e.getAttribute('aria-label') || e.textContent.trim(), getComputedStyle(e).outlineStyle]; })()"""))
        assert stops == [[name, "solid"] for name in names + [
            "Samenvatting als JSON", "Bekijk de vier mock-validatororganisaties",
        ]], stops
        for width in (390, 320):
            page.set_viewport_size({"width": width, "height": 700})
            no_overflow(page)
        scrolled = 0
        for wrap in page.locator(".table-wrap").all():
            if wrap.evaluate("e => e.scrollWidth > e.clientWidth"):
                wrap.focus()
                page.keyboard.press("ArrowRight")
                page.wait_for_function("e => e.scrollLeft > 0", arg=wrap.element_handle())
                scrolled += 1
        assert scrolled, "at 320px at least one table is wider than its region"
        page.set_viewport_size({"width": 1440, "height": 900})
        print(f"PASS keyboard: skip link to main, all {len(names)} table regions focusable with a visible ring, in order; "
              f"no page-level overflow at 390 and 320px; {scrolled} wider table(s) scrolled with the arrow key", flush=True)

        # ── Disclosure: server responses and everything the browser loaded ─────────────────
        status, headers, body = get(base + "/api/audit/v1")
        served = json.loads(body)
        assert status == 200 and headers["Content-Type"] == "application/json; charset=utf-8" and served == FIXTURE
        found = set(keys(served))
        assert found <= CONTRACT_KEYS, sorted(found - CONTRACT_KEYS)
        assert not [key for key in found if PAYLOAD_KEY.fullmatch(key)]
        assert all(PAYLOAD_KEY.fullmatch(key) for key in ("job", "job_id", "attempt_ids", "prompt", "output", "token", "item_id"))
        checked = sorted({"/audit", "/api/audit/v1", "/style.css", "/favicon.svg", *bodies})
        for path in checked:
            status, _, body = get(base + path)
            assert status == 200 and not leaked(body) and not leaked(bodies.get(path, b"")), path
        assert not leaked(page.content().encode())
        for path, expected in {"/": 200, "/markt": 404, "/api/market/v1": 404, "/audit/": 404, "/audit?x=1": 404,
                               "/api/audit": 404, "/audit_view.py": 404}.items():
            assert get(base + path)[0] == expected, path
        assert get(base + "/audit", "POST")[0] == 405 and get(base + "/api/audit/v1", "POST")[0] == 405
        assert get(base + "/audit", headers={"Host": "external.invalid"})[0] == 403
        print(f"PASS valid summary: served JSON equals the input, only contract keys, no identifier or payload "
              f"key; no planted marker in {', '.join(checked)}", flush=True)

    # ── Retention: deletion confirmed, not confirmed, deadline missed, expired, intake refused ──
    unconfirmed = "Verwijdering nog niet bevestigd"
    refusing = "Nieuwe vertrouwelijke opdrachten werden geweigerd (proof_backlog_exceeded)"
    cases = [
        ("purge pending", lambda r: r["vault"].update(purge_pending=2), [unconfirmed, ACCEPTING], 0),
        ("purge failed", lambda r: r["vault"].update(purge_failed=1), [unconfirmed, ACCEPTING], 0),
        ("last purge incomplete", lambda r: r["last_purge"].update(complete=False), [unconfirmed, ACCEPTING], 0),
        ("last purge left work", lambda r: r["last_purge"].update(purge_pending=1), [unconfirmed, ACCEPTING], 0),
        ("no purge reported", lambda r: r.update(last_purge=None), [unconfirmed, ACCEPTING], 0),
        ("deadline missed", lambda r: r["vault"].update(missed_bound=1), ["Verwijdering bevestigd", ACCEPTING], 1),
        ("data expired", lambda r: r["vault"].update(expired=4), ["Verwijdering bevestigd", "Gegevens verlopen", ACCEPTING], 0),
        ("intake refused", lambda r: r["intake"].update(accepting=False, reason="proof_backlog_exceeded"),
         ["Verwijdering bevestigd", refusing], 0),
    ]
    for name, change, tags, missed in cases:
        with viewer(audit=retention(change)) as base:
            page.goto(base + "/audit")
            kept = page.locator('section[aria-labelledby="audit-retention"]')
            expect(kept.locator(".tag")).to_have_text(tags)
            expect(kept.locator(".notice")).to_have_count(missed)
            if missed:
                expect(kept.locator(".notice")).to_contain_text("Verwijdertermijn overschreden")
                expect(kept.locator(".notice")).to_contain_text("aantal onderdelen: 1")
            else:
                expect(kept).not_to_contain_text("Verwijdertermijn overschreden")
            if name == "data expired":
                expect(kept.locator("dd").filter(has_text="Gegevens verlopen")).to_contain_text("Gegevens verlopen Aantal onderdelen: 4")
            else:
                expect(kept).not_to_contain_text("Gegevens verlopen")
            if name == "no purge reported":
                expect(cells(region(page, "Bewaarstatus van gemeenten"), "Laatste verwijderronde")).to_have_text(["Nog niet gemeld"])
    print(f"PASS retention: confirmed deletion, {sum(tags[0] == unconfirmed for _, _, tags, _ in cases)} "
          "unconfirmed causes, missed deadline, expired data and refused intake each show their own label", flush=True)

    # ── Public view: no retention at all ───────────────────────────────────────────────────
    public = variant(lambda d: d.update(audience="public", retention=None, min_cohort=7))
    with viewer(audit=public) as base:
        bodies = browse(page, base + "/audit")
        expect(page.locator("main h2")).to_have_text([
            "Bewijsstatus per organisatie", "Vrijgegeven totalen", "Bewijsenveloppen",
            "Grootboek en sleutel", "Wat dit wel en niet aantoont"])
        assert page.locator('#audit-retention, [aria-labelledby="audit-retention"]').count() == 0
        expect(page.locator(".table-wrap")).to_have_count(4)
        for text in ("Bewaartermijn en verwijdering", "Bewaarstatus", "Bewaarde records", "Verwijdering bevestigd",
                     "Verwijdering nog niet bevestigd", "Verwijdertermijn overschreden", "Gegevens verlopen",
                     "Nieuwe vertrouwelijke opdrachten", "720"):
            expect(page.locator("body")).not_to_contain_text(text)
            assert text.encode() not in bodies["/audit"], text
        expect(page.locator("main")).to_contain_text("Publieke weergave")
        expect(page.locator("main")).to_contain_text("minimaal 7 pogingen vereist")
        assert json.loads(get(base + "/api/audit/v1")[2]) == public
    print("PASS public view: five sections, no retention section, label or value in the page or its HTML", flush=True)
    assert not errors, errors

    # ── Malformed summaries: refused over HTTP, nothing planted reaches a body ─────────────
    probe = browser.new_page(viewport={"width": 1440, "height": 900})
    for name, change in PLANTED.items():
        with viewer(audit=variant(change)) as base:
            for path in ("/audit", "/api/audit/v1"):
                status, _, body = get(base + path)
                assert status == 502 and json.loads(body) == {"error": "Auditsamenvatting geweigerd"}, (name, path)
            bodies = browse(probe, base + "/audit")
            for path in sorted({"/style.css", "/favicon.svg", *bodies}):
                assert not leaked(bodies.get(path, b"")) and not leaked(get(base + path)[2]), (name, path)
            assert not leaked(probe.content().encode()), name
            expect(probe.locator("body")).to_contain_text("Auditsamenvatting geweigerd")
            assert probe.locator(".table-wrap, h1").count() == 0, name
    with viewer(audit=variant(REFUSED["public view with retention status"])) as base:
        assert get(base + "/audit")[0] == 502 and b"720" not in get(base + "/api/audit/v1")[2]
    probe.close()
    print(f"PASS {len(PLANTED)} malformed summaries with planted identifiers, payloads and markup: 502 on /audit "
          "and /api/audit/v1, no marker in any server response or browser-loaded body", flush=True)

    # ── Not configured: both routes are the ordinary 404 ───────────────────────────────────
    with viewer() as base:
        for path in ("/audit", "/api/audit/v1"):
            status, _, body = get(base + path)
            assert status == 404 and json.loads(body) == {"error": "Niet beschikbaar"}, path
        assert get(base + "/")[0] == 200
        config = json.loads(get(base + "/api/config")[2])
        assert config["source"] == "fixture" and config["profile"] == "federation"
        assert set(config["capabilities"]) == {"market", "audit"}
        for name, capability in config["capabilities"].items():
            assert capability == {
                "available": False, "status": "not_configured",
                "page": "/markt" if name == "market" else "/audit", "endpoint": f"/api/{name}/v1",
                "data_mode": "recorded_demo", "as_of_ms": None, "execution": None,
                **({"retention_clock": None} if name == "audit" else {}),
            }
    print("PASS without an audit summary /audit and /api/audit/v1 return the existing 404", flush=True)

    # ── axe-core, desktop and narrow, including every warning state at once ────────────────
    alarm = retention(lambda r: (r["vault"].update(purge_pending=2, purge_failed=1, missed_bound=1, expired=4),
                                 r["last_purge"].update(complete=False),
                                 r["intake"].update(accepting=False, reason="proof_backlog_exceeded")))
    scan = browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True).new_page()
    passes = 0
    for label, data in (("organisation", FIXTURE), ("all warnings", alarm), ("public", public)):
        with viewer(audit=data) as base:
            for width, height in ((1440, 900), (390, 844)):
                scan.set_viewport_size({"width": width, "height": height})
                scan.goto(base + "/audit")
                expect(scan.get_by_role("heading", level=1)).to_have_text("Audit & privacy")
                no_overflow(scan)
                passes += axe_scan(scan, f"{label} at {width}px")
    scan.context.close()
    print(f"PASS axe-core WCAG 2.0/2.1/2.2 A+AA and best-practice rules: 0 violations on the organisation, "
          f"all-warnings and public views at 1440px and 390px ({passes} rule passes)", flush=True)
    assert not errors, errors
    browser.close()
print("ALL AUDIT VIEW CHECKS PASSED (synthetic fixtures only; no ledger, prover or provider involved)")
