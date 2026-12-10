"""Loopback read-only snapshot viewer; no third-party runtime dependencies.

A caller that mounts a backend adds its pages and at most one writable route each: a live
demonstration (``live=``) accepts one synthetic job request, the inference audit
(``inference=``) one content request, the compute page (``compute=``) one local run.
The auction page (``auction=``) is read-only: one page, one script and one GET route.
"""
import argparse
import datetime as dt
import hmac
import json
import math
import re
import uuid
from copy import deepcopy
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, ProxyHandler, build_opener

import portal_shell
from evaluation_view import InvalidEvaluation, load_evaluation
from security_view import InvalidSecurityEvidence, load_security_evidence

ROOT = Path(__file__).resolve().parent
CONTRACTS = ROOT.parent / "contracts"
SCHEMA = json.loads((CONTRACTS / "snapshot.schema.json").read_text())
FIXTURE = CONTRACTS / "fixtures" / "snapshot.mock.json"
MAX_BYTES = 8 * 1024 * 1024
# Every portal page is the same static shell; the browser renders the page for its path.
PAGES = ("/", "/organisaties", "/capaciteit", "/routering", "/verrekening", "/veiligheid", "/over")
ASSETS = {"/app.js": "text/javascript", "/lib.js": "text/javascript", "/network.js": "text/javascript",
          "/views.js": "text/javascript", "/style.css": "text/css", "/favicon.svg": "image/svg+xml",
          "/nedcompute-logo.svg": "image/svg+xml", "/nedcompute-logo-white.svg": "image/svg+xml",
          "/nedcompute-mark.svg": "image/svg+xml", "/nedcompute-mark-white.svg": "image/svg+xml"}
UTC_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z")
# Live demonstration profile: mounted only when a backend object is supplied to make_handler.
LIVE_API = "/api/live/v1/"
LIVE_SUBMIT = LIVE_API + "jobs"
LIVE_REQUEST_KEYS = ("organisation", "class", "tier", "task")
LIVE_MAX_BODY = 2048
LIVE_UNAVAILABLE = {"error": {"code": "live_backend_unavailable"}}


class InvalidSnapshot(ValueError):
    pass


def validate(value, schema=SCHEMA, path="$"):
    """Validate the keyword subset actually used by frozen snapshot v0.1.0.

    Fail closed if the shared schema adds an unsupported keyword.
    """
    supported = {"$schema", "$id", "title", "type", "additionalProperties",
                 "properties", "required", "const", "enum", "format", "items",
                 "minimum", "exclusiveMinimum", "minLength"}
    if set(schema) - supported:
        raise InvalidSnapshot("Onbekende schemaregel; dashboardupdate nodig")
    def fail():
        raise InvalidSnapshot(f"Onbekend/ongeldig verplicht veld: {path}")
    if "const" in schema and value != schema["const"]:
        fail()
    if "enum" in schema and value not in schema["enum"]:
        fail()
    types = schema.get("type")
    if types:
        types = types if isinstance(types, list) else [types]
        matches = {
            "object": isinstance(value, dict), "array": isinstance(value, list),
            "string": isinstance(value, str), "null": value is None,
            "boolean": type(value) is bool,
            "integer": type(value) is int or (type(value) is float and value.is_integer()),
            "number": type(value) is int or (type(value) is float and math.isfinite(value)),
        }
        if not any(matches.get(t, False) for t in types):
            fail()
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                raise InvalidSnapshot(f"Onbekend/ontbrekend verplicht veld: {path}.{key}")
        if schema.get("additionalProperties") is False and set(value) - set(props):
            # Do not expose unexpected field names or values to the browser.
            raise InvalidSnapshot(f"Onverwachte velden in {path}")
        for key, rule in props.items():
            if key in value:
                validate(value[key], rule, f"{path}.{key}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            validate(item, schema["items"], f"{path}[{index}]")
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeError:
            fail()
        if len(value) < schema.get("minLength", 0):
            fail()
        if schema.get("format") == "date-time":
            try:
                # The shared contract requires UTC ISO 8601 with Z.
                if not UTC_DATE.fullmatch(value):
                    fail()
                dt.datetime.fromisoformat(value[:-1] + "+00:00")
            except ValueError:
                fail()
    if type(value) in (int, float):
        # The browser must not silently round an integer token/count to a different integer.
        if abs(value) > 2**53 - 1:
            fail()
        if "minimum" in schema and value < schema["minimum"]:
            fail()
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            fail()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def runtime_endpoint(origin):
    try:
        p = urlsplit(origin)
        if (p.scheme not in ("http", "https") or not p.hostname
                or p.username or p.password or p.path not in ("", "/")
                or p.query or p.fragment or p.port == 0):
            raise ValueError
        return f"{p.scheme}://{p.netloc}/demo/v1/snapshot"
    except (ValueError, TypeError):
        raise ValueError("Gebruik een expliciete HTTP(S)-origin, zonder credentials of pad")


def load_snapshot(source, endpoint=None):
    if source == "fixture":
        raw = FIXTURE.read_bytes()
    else:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(Request(endpoint, headers={"Accept": "application/json"},
                                 method="GET"), timeout=3) as response:
            raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InvalidSnapshot("Snapshot te groot")
    try:
        def reject_constant(_):
            raise ValueError("Invalid JSON constant")
        def unique_object(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("Duplicate key")
                obj[key] = value
            return obj
        snap = json.loads(raw, parse_constant=reject_constant, object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidSnapshot("Snapshot bevat geen geldige JSON") from None
    validate(snap)
    if source == "runtime" and snap["fixture"]:
        raise InvalidSnapshot("Runtime leverde een fixture; geen runtimebewijs")
    if source == "fixture" and not snap["fixture"]:
        raise InvalidSnapshot("Fixture mist het synthetische bronlabel")
    return snap


def portal_configuration(source, market=None, audit=None, *, live=False):
    """Describe only supplied, validated reports without extending snapshot v0.1.0.

    ``live`` adds the two live demonstration capabilities; without it the response is unchanged.
    """
    import audit_view
    import market_view

    def capability(data, validator, page, endpoint):
        status = "not_configured"
        if data is not None:
            try:
                validator(data)
            except ValueError:
                status = "error"
            else:
                status = "available"
        available = status == "available"
        return {
            "available": available,
            "status": status,
            "page": page,
            "endpoint": endpoint,
            "data_mode": "recorded_demo",
            "as_of_ms": data["as_of_ms"] if available else None,
            "execution": data["execution"] if available else None,
        }

    market_cap = capability(market, market_view.validate, "/markt", "/api/market/v1")
    audit_cap = capability(audit, audit_view.validate, "/audit", "/api/audit/v1")
    audit_cap["retention_clock"] = "injected_demo" if audit_cap["available"] else None
    # A configured but rejected report remains visible as an error in its requested profile.
    profile = ("combined" if market is not None and audit is not None
               else "market" if market is not None
               else "confidential_audit" if audit is not None
               else "federation")
    config = {"source": source, "profile": profile, "capabilities": {"market": market_cap, "audit": audit_cap}}
    if live:
        # The live session is not a recorded report: no as_of_ms, and its own data mode.
        for name, page, endpoint in (("live", "/demo", LIVE_API + "state"),
                                     ("explorer", "/verkenner", LIVE_API + "explorer")):
            config["capabilities"][name] = {
                "available": True, "status": "available", "page": page, "endpoint": endpoint,
                "data_mode": "live_demo", "execution": "secure_loopback_mock",
            }
        config["profile"] = "live_demo"
    return config


SECTION_TAG = re.compile(rb"<section\b[^>]*>")
SECTION_EDGE = re.compile(rb"<section\b|</section>")
SECTION_NAME = re.compile(r"[a-z][a-z0-9-]{0,40}")
HOME = b'id="page-overzicht"'
HOME_GUIDE = b'aria-labelledby="guide-title"'


def find_section(page, name):
    """The opening tag of the one section with this id, or labelled by this name or its heading."""
    wanted = tuple(
        mark.encode() for mark in (f'id="{name}"', f'aria-labelledby="{name}-title"', f'aria-labelledby="{name}"')
    )
    found = [
        match
        for match in SECTION_TAG.finditer(page)
        if any(mark in match.group(0) for mark in wanted) and b'class="page"' not in match.group(0)
    ]
    if not SECTION_NAME.fullmatch(name) or len(found) != 1:
        raise ValueError("Unknown page section: " + repr(name))
    return found[0]


def section_end(page, tag):
    """Where the section that opens with ``tag`` closes, sections inside it included."""
    depth = 1
    for edge in SECTION_EDGE.finditer(page, tag.end()):
        depth += 1 if edge.group(0) != b"</section>" else -1
        if depth == 0:
            return edge.end()
    raise ValueError("Unclosed page section")


def leave_out_links(page, tag):
    """Hide the list items of a page's own table of contents that point at this section."""
    identifier = re.search(rb'\bid="([^"]+)"', tag.group(0))
    if identifier:
        link = b'<li><a href="#' + identifier.group(1) + b'">'
        page = page.replace(link, link.replace(b"<li>", b"<li hidden>"))
    return page


def with_sections_on_home(page, moved):
    """The page with the named sections moved to the home page: a deployment may put them first.

    A moved section keeps its markup and its ids, so the scripts that fill it do not notice.
    It is placed in front of the home page's guide to the other pages, in the order given.
    The link to it in the table of contents of the page it came from is left out. A section
    that is already on the home page, or a name that is not exactly one section, is refused.
    """
    for name in moved:
        tag = find_section(page, name)
        home = next(match for match in SECTION_TAG.finditer(page) if HOME in match.group(0))
        if home.end() <= tag.start() < section_end(page, home):
            raise ValueError("Section is already on the home page: " + repr(name))
        page = leave_out_links(page, tag)
        tag = find_section(page, name)
        block = page[tag.start() : section_end(page, tag)]
        page = page[: tag.start()] + page[tag.start() + len(block) :]
        home = next(match for match in SECTION_TAG.finditer(page) if HOME in match.group(0))
        guides = [
            match.start()
            for match in SECTION_TAG.finditer(page, home.end(), section_end(page, home))
            if HOME_GUIDE in match.group(0)
        ]
        at = guides[0] if guides else section_end(page, home) - len(b"</section>")
        page = page[:at] + block + b"\n\n    " + page[at:]
    return page


NAVIGATION = re.compile(rb'<nav class="navigation".*?</nav>', re.S)


def without_navigation(page, paths):
    """The page with the main navigation's links to these pages marked ``hidden``.

    A deployment may keep its menu short. The pages themselves stay where they are, so a
    link that points at one from elsewhere still works; they are only no longer offered.
    """
    block = NAVIGATION.search(page)
    if block is None or not paths:
        return page
    menu = block.group(0)
    for path in paths:
        menu = menu.replace(f'<a href="{path}"'.encode(), f'<a hidden href="{path}"'.encode())
    return page[: block.start()] + menu + page[block.end() :]


def has_section(page, name):
    try:
        find_section(page, name)
    except ValueError:
        return False
    return True


def without_sections(page, hidden, *, strict=True):
    """The page with the named sections marked ``hidden``: a deployment may leave a section out.

    A section is named by its ``id`` or by the heading that labels it (``ladder`` for the
    section labelled by ``ladder-title``). It stays in the document, so the scripts that
    fill it keep working, but it is not shown and not in the accessibility tree. A name
    that is not exactly one section of a page is refused, so that a typing error does not
    silently show what was meant to be left out. Whole pages cannot be left out this way.
    A link to the section in a page's own table of contents is left out with it.
    """
    for name in hidden:
        if not strict and not has_section(page, name):
            continue  # a section of another page of the portal
        tag = find_section(page, name)
        if b" hidden" not in tag.group(0):
            page = page[: tag.start()] + tag.group(0)[:-1] + b" hidden>" + page[tag.end() :]
        page = leave_out_links(page, tag)
    return page


WORDING_KINDS = ("text/html", "text/javascript", "application/json")


def load_wording(path):
    """A deployment's own wording: ``[[phrase, replacement], ...]`` from a JSON file.

    Each pair is literal text. Neither side may hold a character that could change the
    structure of a page, a script or JSON (quotes, backslash, angle brackets, a line break),
    so a table can change what a page says and nothing about how it works.
    """
    try:
        raw = Path(path).read_bytes()
        if len(raw) > 64 * 1024:
            raise ValueError
        table = json.loads(raw)
        if type(table) is not list or len(table) > 200:
            raise ValueError
        pairs = []
        for row in table:
            if type(row) is not list or len(row) != 2 or any(type(part) is not str for part in row):
                raise ValueError
            phrase, replacement = row
            if not 1 <= len(phrase) <= 200 or len(replacement) > 200:
                raise ValueError
            if any(char in part for part in row for char in '"\\<>\r\n\t\x00'):
                raise ValueError
            pairs.append((phrase.encode("utf-8"), replacement.encode("utf-8")))
    except (OSError, ValueError, RecursionError):
        raise ValueError("The wording file is not a list of at most 200 pairs of plain text") from None
    return tuple(pairs)


def with_wording(body, wording):
    """The response in this deployment's wording: each phrase replaced, in the order given.

    A deployment may present the same demonstration in other words. The phrases are whole
    words and sentences of the pages; digests and identifiers in the data do not hold them.
    """
    for phrase, replacement in wording:
        body = body.replace(phrase, replacement)
    return body


def make_handler(source, endpoint, evaluation=None, security=None, *, market=None, audit=None, live=None,
                 compute=None, compute_token=None, inference=None, auction=None, hidden=(), home=(),
                 hidden_pages=(), wording=()):
    import auction_view
    import audit_view
    import live_view
    import market_view

    hidden, home, hidden_pages = tuple(hidden), tuple(home), tuple(hidden_pages)
    wording = tuple(wording)

    if compute is not None and (not compute_token or len(compute_token) < 32 or not compute_token.isascii()):
        raise ValueError("A local compute demo requires a bearer token")

    def freeze_report(data, validator):
        if data is None:
            return None
        try:
            validator(data)
            frozen = deepcopy(data)
            validator(frozen)
        except ValueError:
            # Keep "supplied but invalid" distinct from absence, without retaining its contents.
            return {}
        return frozen

    market = freeze_report(market, market_view.validate)
    audit = freeze_report(audit, audit_view.validate)
    config = portal_configuration(source, market, audit, live=live is not None)
    if compute is not None:
        config["capabilities"]["compute"] = {"available": True}
    if inference is not None:
        config["capabilities"]["inference"] = {"available": True}
    if auction is not None:
        # Accept the view or the bare backend; either way every answer passes the view's allowlist.
        if not isinstance(auction, auction_view.AuctionView):
            auction = auction_view.AuctionView(auction)
        config["capabilities"]["auction"] = dict(auction_view.CAPABILITY)
    config_bytes = json.dumps(config, ensure_ascii=False).encode("utf-8")
    reports = {}
    for name, data, view in (("market", market, market_view), ("audit", audit, audit_view)):
        if config["capabilities"][name]["available"]:
            # Freeze every report response; a caller cannot mutate its timestamp, fields or navigation.
            reports[name] = (
                json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                view.page(data, config),
            )
    assets, live_pages = ASSETS, {}
    if live is not None:
        assets = {**ASSETS, "/live.js": "text/javascript"}
        live_pages = {"/demo": live_view.demo_page(config), "/verkenner": live_view.explorer_page(config)}
    auction_page = None
    if auction is not None:
        assets = {**assets, auction_view.SCRIPT: "text/javascript"}
        auction_page = auction_view.page(config)

    # Refuse at start what this deployment cannot mean: a section that is on none of the
    # portal's pages or on more than one, and a page the menu does not have.
    documents = [with_sections_on_home((ROOT / "index.html").read_bytes(), home), *live_pages.values()]
    if auction_page is not None:
        documents.append(auction_page)
    for name in hidden:
        if sum(has_section(document, name) for document in documents) != 1:
            raise ValueError("Unknown page section: " + repr(name))
    menu = {path for path, _ in portal_shell.BASE_PAGES} | {path for _, path, _ in portal_shell.OPTIONAL_PAGES}
    for path in hidden_pages:
        if path == "/" or path not in menu:
            raise ValueError("Unknown page of the menu: " + repr(path))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # No URLs, payloads, tokens or upstream error bodies in logs.
            pass

        def send_bytes(self, status, body, kind):
            if kind.startswith("text/html"):
                # What this deployment leaves out of a page and of the menu, on every page.
                body = without_navigation(without_sections(body, hidden, strict=False), hidden_pages)
            if wording and kind.startswith(WORDING_KINDS):
                body = with_wording(body, wording)
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def json(self, status, value):
            self.send_bytes(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def local_host(self):
            # Reject non-loopback Host headers (including DNS-rebinding origins).
            port = self.server.server_port
            allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                allowed_hosts.update({"127.0.0.1", "localhost"})
            hosts = self.headers.get_all("Host") or []
            return len(hosts) == 1 and hosts[0].lower() in allowed_hosts

        def loopback_host(self):
            """The request's Host when it names this loopback origin; otherwise answer 403."""
            if not self.local_host():
                self.json(403, {"error": "Alleen lokale dashboardorigin toegestaan"})
                return None
            return self.headers.get_all("Host")[0].lower()

        def live_read(self, name):
            """Serve one live view, reduced to the closed v1 shape; a backend error is never echoed."""
            if name == "state":
                method, shape, arguments = "state", live_view.STATE, ()
            elif name == "explorer":
                method, shape, arguments = "explorer", live_view.EXPLORER, ()
            elif name.startswith("jobs/") and live_view.HANDLE.fullmatch(name[5:]):
                method, shape, arguments = "job", live_view.JOB, (name[5:],)
            else:
                self.json(404, {"error": "Niet beschikbaar"})
                return
            try:
                value = getattr(live, method)(*arguments)
                if method == "explorer" and auction is not None and isinstance(value, dict):
                    ledger = auction.chain()
                    if ledger is not None:
                        # First: it is the ledger that an answer in the chat links to.
                        value = {**value, "chains": [ledger, *(value.get("chains") or [])]}
                # Only a job lookup may answer "unknown"; every other missing answer is a backend fault.
                body = None if value is None and method == "job" else json.dumps(
                    live_view.project(value, shape), ensure_ascii=False, allow_nan=False).encode("utf-8")
            except Exception:
                self.json(502, LIVE_UNAVAILABLE)
                return
            if body is None:
                self.json(404, {"error": "Niet beschikbaar"})
            else:
                self.send_bytes(200, body, "application/json; charset=utf-8")

        def auction_read(self):
            """Serve the auction snapshot in its closed shape; a failure is the fixed 503, never earlier numbers."""
            try:
                status, value = auction.state()
                body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except Exception:
                status, body = 503, json.dumps(auction_view.UNAVAILABLE).encode("utf-8")
            self.send_bytes(status, body, "application/json; charset=utf-8")

        def live_submit(self):
            """The live route: one synthetic job request, every check failing closed."""
            def refuse(status, code):
                self.json(status, {"error": {"code": code}})

            lengths = self.headers.get_all("Content-Length") or []
            length = int(lengths[0]) if len(lengths) == 1 and re.fullmatch(r"[0-9]{1,9}", lengths[0]) else None
            raw = b""
            if length and length <= 32 * LIVE_MAX_BODY and "Transfer-Encoding" not in self.headers:
                # Take a declared small body off the socket first, so that a refusal reaches the client intact.
                try:
                    self.connection.settimeout(5)
                    raw = self.rfile.read(length)
                except OSError:
                    raw = b""
            host = self.loopback_host()
            if host is None:
                return
            origins = self.headers.get_all("Origin") or []
            if len(origins) != 1 or origins[0] != "http://" + host:
                return refuse(403, "cross_origin_refused")
            kinds = self.headers.get_all("Content-Type") or []
            if len(kinds) != 1 or kinds[0].split(";")[0].strip().lower() != "application/json":
                return refuse(415, "unsupported_media_type")
            if length is not None and length > LIVE_MAX_BODY:
                return refuse(413, "request_too_large")
            if not length or len(raw) != length:
                return refuse(400, "invalid_request")
            try:
                def reject_constant(_):
                    raise ValueError("Invalid JSON constant")
                def unique_object(pairs):
                    if len({key for key, _ in pairs}) != len(pairs):
                        raise ValueError("Duplicate key")
                    return dict(pairs)
                request = json.loads(raw, parse_constant=reject_constant, object_pairs_hook=unique_object)
            except (ValueError, UnicodeError, RecursionError):
                return refuse(400, "invalid_request")
            if (not isinstance(request, dict) or set(request) != set(LIVE_REQUEST_KEYS)
                    or not all(isinstance(value, str) and len(value) <= 32 for value in request.values())):
                return refuse(400, "invalid_request")
            try:
                status, result = live_view.submitted(*live.submit(request))
            except Exception:
                self.json(502, LIVE_UNAVAILABLE)
                return
            self.json(status, result)

        def do_GET(self):
            if self.loopback_host() is None:
                return
            if self.path == "/api/config":
                self.send_bytes(200, config_bytes, "application/json; charset=utf-8")
            elif compute is not None and self.path == "/api/compute/v1":
                self.json(200, compute.snapshot())
            elif compute is not None and self.path == "/rekeninfrastructuur":
                import compute_view

                self.send_bytes(200, compute_view.page(config), "text/html; charset=utf-8")
            elif compute is not None and self.path == "/compute.js":
                self.send_bytes(200, (ROOT / "compute.js").read_bytes(), "text/javascript; charset=utf-8")
            elif self.path == "/api/evaluation":
                self.json(502 if evaluation and "error" in evaluation else 200,
                          evaluation if evaluation is not None else {"source": "not_configured"})
            elif self.path == "/api/security":
                self.json(502 if security and "error" in security else 200,
                          security if security is not None else {"source": "not_configured"})
            elif self.path in ("/api/market/v1", "/markt", "/api/audit/v1", "/audit"):
                name = "market" if self.path in ("/api/market/v1", "/markt") else "audit"
                capability = config["capabilities"][name]
                if capability["status"] == "not_configured":
                    self.json(404, {"error": "Niet beschikbaar"})
                    return
                if not capability["available"]:
                    # Never echo an unknown field, value, or the validator's diagnostic.
                    error = "Marktsamenvatting geweigerd" if name == "market" else "Auditsamenvatting geweigerd"
                    self.json(502, {"error": error})
                    return
                if self.path == capability["endpoint"]:
                    self.send_bytes(200, reports[name][0], "application/json; charset=utf-8")
                else:
                    self.send_bytes(200, reports[name][1], "text/html; charset=utf-8")
            elif self.path in live_pages:
                self.send_bytes(200, live_pages[self.path], "text/html; charset=utf-8")
            elif live is not None and self.path.startswith(LIVE_API):
                self.live_read(self.path[len(LIVE_API):])
            elif auction is not None and self.path == auction_view.ENDPOINT:
                self.auction_read()
            elif auction is not None and self.path.startswith(auction_view.PAGE + "/tx/"):
                # A link that was passed on may carry a query, a closing slash or capitals.
                tx_id = self.path.removeprefix(auction_view.PAGE + "/tx/").split("?", 1)[0]
                status, row = auction.transaction(tx_id.removesuffix("/").lower())
                page = auction_view.transaction_page(row, config, unavailable=status == 503)
                self.send_bytes(status, page, "text/html; charset=utf-8")
            elif auction is not None and self.path == auction_view.PAGE:
                self.send_bytes(200, auction_page, "text/html; charset=utf-8")
            elif inference is not None and inference.get(self, config):
                return
            elif self.path == "/api/snapshot":
                try:
                    snap = load_snapshot(source, endpoint)
                    self.json(200, {"source": source, "snapshot": snap})
                except InvalidSnapshot as exc:
                    self.json(502, {"source": source, "error": str(exc)})
                except (URLError, OSError, TimeoutError, ValueError, HTTPException, RecursionError):
                    self.json(502, {"source": source, "error": "Snapshotbron onbereikbaar of onleesbaar"})
            else:
                if self.path in PAGES:
                    name, kind = "index.html", "text/html"
                elif self.path in assets:
                    name, kind = self.path[1:], assets[self.path]
                else:
                    self.json(404, {"error": "Niet beschikbaar"})
                    return
                raw = (ROOT / name).read_bytes()
                if name == "index.html":
                    raw = with_sections_on_home(raw, home)
                self.send_bytes(200, raw, kind + "; charset=utf-8")

        def read_only(self):
            self.json(405, {"error": "Dashboard is uitsluitend lezend"})

        def do_POST(self):
            # Three writable routes, each only when its backend is mounted: the live job request,
            # the content request of the inference-audit page and the local compute run.
            if live is not None and self.path == LIVE_SUBMIT:
                self.live_submit()
                return
            if inference is not None and inference.post(self):
                return
            if compute is None or self.path != "/demo/compute/v1":
                self.read_only()
                return
            origin = self.headers.get("Origin")
            auth = self.headers.get("Authorization", "")
            if (
                not self.local_host()
                or origin not in (None, "http://" + self.headers.get("Host", ""))
                or not hmac.compare_digest(auth.encode(), ("Bearer " + compute_token).encode())
            ):
                self.json(403, {"error": "Lokale demoautorisatie vereist"})
                return
            self.connection.settimeout(4)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= 128 or self.headers.get_content_type() != "application/json":
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                identifier = body["request_id"]
                if set(body) != {"request_id"} or str(uuid.UUID(identifier)) != identifier:
                    raise ValueError
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.json(400, {"error": "Ongeldige demonstratieaanvraag"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            connected = True

            def emit(event, data):
                nonlocal connected
                if connected:
                    try:
                        self.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
                        self.wfile.flush()
                    except OSError:
                        # Keep consuming the bounded upstream stream so usage and
                        # settlement remain accurate even when the browser leaves.
                        connected = False

            try:
                compute.run(identifier, emit)
            except Exception:
                emit("job_error", {"message": "Uitvoering geweigerd of verrekening vereist controle."})
            self.close_connection = True

        do_PUT = do_PATCH = do_DELETE = read_only

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", choices=["127.0.0.1", "localhost"])
    parser.add_argument("--port", type=int, default=8033)
    parser.add_argument("--source", required=True, choices=["fixture", "runtime"])
    parser.add_argument("--runtime-url")
    parser.add_argument("--evaluation-dir", type=Path, help="optionele lokale map met Agent 4 scenario-evidence")
    parser.add_argument("--security-evidence-dir", type=Path,
                        help="optionele lokale kopie van Agent 6 evidence/post_quantum")
    args = parser.parse_args()
    if args.source == "runtime" and not args.runtime_url:
        parser.error("--source runtime vereist --runtime-url (zie data/network.yaml)")
    if args.source == "fixture" and args.runtime_url:
        parser.error("--runtime-url is alleen voor runtime")
    try:
        endpoint = runtime_endpoint(args.runtime_url) if args.runtime_url else None
    except ValueError as exc:
        parser.error(str(exc))
    evaluation = None
    if args.evaluation_dir:
        try:
            evaluation = load_evaluation(args.evaluation_dir)
        except InvalidEvaluation:
            evaluation = {"source": "saved_simulator_reports", "error": "Rapporten onvolledig, gewijzigd of niet vergelijkbaar"}
    security = None
    if args.security_evidence_dir:
        try:
            security = load_security_evidence(args.security_evidence_dir)
        except InvalidSecurityEvidence as exc:
            security = {"source": "recorded_local_evidence", "error": str(exc)}
    server = ThreadingHTTPServer((args.host, args.port),
                                 make_handler(args.source, endpoint, evaluation, security))
    print(f"OneGov dashboard: http://{args.host}:{args.port}/ ({args.source})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
