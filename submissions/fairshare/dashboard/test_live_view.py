"""Browser, HTTP and accessibility checks for the Live demo and Verkenner pages.

    python -u test_live_view.py

The backend is ``FakeLive`` below: a synthetic object with the four methods of the
``netcompute-live/v1`` contract. No ledger, prover, gateway or provider runs, and no
screenshot is written.
"""
import contextlib
import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Error as PlaywrightError, sync_playwright, expect
import live_view
import portal_shell
import server

HERE = Path(__file__).resolve().parent
CIRCUIT = "usage-batch-v1.bls12-381.groth16.n64.t64"
ORGANISATIONS = ["ministerie", "uitvoering", "provincie", "gemeenten"]
STEP_IDS = [name for name, _ in live_view.STEPS]
STEP_TITLES = dict(live_view.STEPS)
SEALED = "Vertrouwelijke klasse: er komt geen transactie per opdracht op de keten"
NO_SETTLEMENT = "Vertrouwelijke financiële verrekening is niet beschikbaar; alleen bewezen totalen"
READ_ONLY = {"error": "Dashboard is uitsluitend lezend"}
NOT_FOUND = {"error": "Niet beschikbaar"}
UNAVAILABLE = {"error": {"code": "live_backend_unavailable"}}
# Planted by the fake outside the contract (or as markup inside it). Matched case-insensitively.
MARKERS = [b"planted-", b"internal_trace", b"operator_note", b"secret_blob", b"debug_dump", b"synthetic-exception"]
MARKUP = "<img src=x onerror=alert(1)>uvo-rc1"


def digest(text, size=64):
    return (hashlib.sha384 if size == 96 else hashlib.sha256)(text.encode()).hexdigest()


class FakeLive:
    """Synthetic stand-in for the live backend: the four contract methods and nothing behind them.

    A job follows a fixed script; one script entry is applied every ``step_s`` seconds, whenever
    any method is called. ``hold`` names a (step, status) entry that is not applied until cleared.
    """

    def __init__(self, step_s=0.15, plant=False, market_blocks=14):
        self.lock = threading.RLock()
        self.step_s = step_s
        self.jobs, self.order = {}, []
        self.balances = {"ministerie": 40000, "uitvoering": 25004, "provincie": 20000, "gemeenten": 14996}
        self.chains = {"market": [], "audit": []}
        self.accepting, self.capacity = True, 8
        self.failing = False  # every method raises
        self.hold = None  # (step, status) that waits
        self.gate = None  # threading.Event a submission waits for
        self.plant = plant  # add content outside the contract, and markup inside it
        self.refusal = "policy_denied"
        self.calls = []
        for height in range(1, market_blocks + 1):
            kinds = {1: ["delegate", "delegate"], 2: ["offer", "offer", "offer"], 9: ["govern"]}.get(height, [])
            self._block("market", [(kind, f"worker-{ORGANISATIONS[i]}", {"site": "uvo-rc1", "capacity": "12000",
                                                                         "price": "21"})
                                   for i, kind in enumerate(kinds)])  # fmt: skip
        for height in range(1, 8):
            kinds = {2: ["source"], 3: ["batch"], 5: ["source"], 6: ["batch"], 7: ["disclose"]}.get(height, [])
            self._block("audit", [(kind, "auditor-gemeenten", {
                "stream": "gemeenten", "epoch": str(height // 4), "circuit": CIRCUIT, "proof_bytes": "244", "gap": "0",
                "root": digest(f"root-{height}"), "batch_commitment": "1" + "0123456789" * 7,
            }) for kind in kinds])  # fmt: skip

    # ── helpers (always called with the lock held) ─────────────────────────────────────────
    def _block(self, chain, transactions):
        blocks = self.chains[chain]
        height = len(blocks) + 1
        block = {
            "height": height, "time_ms": int(time.time() * 1000), "hash": digest(f"{chain}-{height}"),
            "parent": digest(f"{chain}-{height - 1}"), "tx_root": digest(f"{chain}-tx-{height}", 96),
            "state_root": digest(f"{chain}-state-{height}"),
            "signers": ORGANISATIONS[:3] if height % 5 == 0 else sorted(ORGANISATIONS),
            "transactions": [{"index": index, "kind": kind, "actor": actor, "bytes": 400 + 16 * len(fields),
                              "fields": dict(fields)} for index, (kind, actor, fields) in enumerate(transactions)],
        }  # fmt: skip
        if self.plant:
            block["debug_dump"] = "PLANTED-BLOCK-KEY"
            for tx in block["transactions"]:
                tx["fields"]["secret_blob"] = "PLANTED-FIELD-VALUE"
                tx["operator_note"] = "PLANTED-TX-KEY"
        blocks.append(block)
        return height

    def _script(self, job):
        """The entries a job goes through: (step, status, facts, transaction or None)."""
        reference = "0f8fad5b-d9cb-469f-a165-7086{:08d}".format(int(job["handle"][2:]))
        org, sealed = job["organisation"], job["path"] == "audit_only"
        intake = ("intake", "done", {"input_tokens_estimate": "14", "max_output_tokens": "256"}, None)
        tail = [
            ("registration", "done", {"record_encrypted": "true", "retention_hours": "720", "outcome": "completed",
                                      "charge_credits": "4"}, None),
            ("proof", "active", {}, None),
            ("proof", "done", {"circuit": CIRCUIT, "proof_ms": "912", "proof_bytes": "244"}, None),
            ("finalized", "done", {"epoch": "0", "gap": "0", "validators": "4"},
             ("audit", "batch", f"auditor-{org}", {"stream": org, "epoch": "0", "circuit": CIRCUIT, "proof_bytes": "244",
                                                   "gap": "0", "new_acc": digest("acc-" + reference, 96)})),
        ]  # fmt: skip
        if job["class"] == "bijzonder" and job["tier"] == "batch":
            return [intake, ("routing", "active", {}, None),
                    ("routing", "refused", {"route_basis": "gateway_policy", "reason": self.refusal}, None)]
        if sealed:
            return [
                intake, ("routing", "active", {}, None),
                ("routing", "done", {"route_basis": "gateway_policy", "destination": "gem-shared", "relation": "eigen",
                                     "model": "nl-middel-32b"}, None),
                ("reservation", "skipped", {"skipped_reason": "sealed_class_no_per_job_transaction"}, None),
                ("execution", "active", {}, None),
                ("execution", "done", {"execution_mode": "mock", "measurement_source": "unknown"}, None),
                ("settlement", "skipped", {"skipped_reason": "confidential_settlement_unavailable"}, None),
                ("receipt", "done", {"receipt_profile": "ed25519+mldsa65", "receipt_verified": "true"}, None),
                *tail,
            ]  # fmt: skip
        bid = {"job": reference, "class": job["class"], "tier": job["tier"], "task": job["task"], "input": "14",
               "output": "256", "max_price": "100"}  # fmt: skip
        return [
            intake, ("routing", "active", {}, None),
            ("routing", "done", {"route_basis": "market_offers", "destination": MARKUP if self.plant else "uvo-rc1",
                                 "relation": "federatie", "model": "nl-middel-32b",
                                 "eligible": "gem-shared, min-rc1, prov-dc1, uvo-rc1", "estimated_delay_ms": "42"}, None),
            ("reservation", "done", {"reference": reference, "escrow_credits": "5", "unit_price": "21"},
             ("market", "bid", f"worker-{org}", bid)),
            ("execution", "active", {}, ("market", "dispatch", f"worker-{org}", {"job": reference})),
            ("execution", "done", {"execution_mode": "mock", "measurement_source": "mock_token_estimate",
                                   "input_tokens": "14", "output_tokens": "40", "units_milli_rwu": "186"}, None),
            ("receipt", "done", {"receipt_profile": "ed25519+mldsa65", "receipt_verified": "true"}, None),
            ("settlement", "done", {"cost_credits": "4", "refund_credits": "1", "provider": "uvo-rc1"},
             ("market", "settle", "provider-uvo-rc1", {"job": reference, "units": "186", "input_tokens": "14",
                                                       "output_tokens": "40", "source": "mock_token_estimate",
                                                       "native_receipt": digest("receipt-" + reference)})),
            ("receipt", "done", {"matches_market_settlement": "true"}, None),
            (tail[0][0], tail[0][1], {**tail[0][2], "charge_matches_market": "true"}, None),
            *tail[1:],
        ]  # fmt: skip

    def _advance(self):
        now = time.monotonic()
        for job in self.jobs.values():
            while job["script"] and now >= job["due"] and job["script"][0][:2] != self.hold:
                step_id, status, facts, transaction = job["script"].pop(0)
                step = job["steps"][step_id]
                step["status"], step["at_ms"] = status, int(time.time() * 1000)
                step["facts"].update(facts)
                if self.plant:
                    step["facts"].update(internal_trace="PLANTED-FACT-VALUE", prompt="PLANTED-PROMPT-TEXT")
                    step["debug_dump"] = "PLANTED-STEP-KEY"
                if transaction:
                    chain, kind, actor, fields = transaction
                    height = self._block(chain, [(kind, actor, fields)])
                    if status != "active":
                        step["ledger"] = {"chain": chain, "height": height, "kind": kind}
                if (step_id, status) == ("settlement", "done"):
                    self.balances[job["organisation"]] -= 4
                    self.balances["uitvoering"] += 4
                job["updated_ms"], job["due"] = step["at_ms"], now + self.step_s
                if not job["script"]:
                    refused = job["steps"]["routing"]["status"] == "refused"
                    for other in job["steps"].values():
                        if refused and other["status"] == "pending":
                            other["status"] = "skipped"
                    job["state"] = "refused" if refused else "completed"

    def _summary(self, job):
        return {key: job[key] for key in ("handle", "organisation", "class", "tier", "task", "path", "state", "submitted_ms")}

    def _enter(self, name):
        self.calls.append(name)
        if self.failing:
            raise RuntimeError("SYNTHETIC-EXCEPTION backend detail that must stay on the server")
        self._advance()

    # ── the contract ───────────────────────────────────────────────────────────────────────
    def options(self):
        return {"organisations": list(ORGANISATIONS),
                "classes": [{"id": "openbaar", "path": "market"}, {"id": "intern", "path": "market"},
                            {"id": "vertrouwelijk", "path": "audit_only"}, {"id": "bijzonder", "path": "audit_only"}],
                "tiers": ["interactief", "batch"], "tasks": ["chat", "samenvatten", "classificeren", "analyse"],
                "prompt": "OneGov openbare oefenvraag over openbare dienstverlening."}  # fmt: skip

    def state(self):
        with self.lock:
            self._enter("state")
            data = {
                "schema_version": "netcompute-live/v1", "execution": "secure_loopback_mock",
                "trusted_setup": "dev-local-single-party", "as_of_ms": int(time.time() * 1000),
                "accepting": self.accepting, "options": self.options(),
                "credits": {"issued": 100000, "balances": dict(self.balances)},
                "chains": {name: {"profile": f"onegov-{name}/v1", "chain": digest("chain-" + name),
                                  "height": len(blocks), "validators": 4} for name, blocks in self.chains.items()},
                "audit": {"circuit": CIRCUIT, "min_cohort": 5, "streams": [
                    {"organisation": "gemeenten", "epochs_finalized": 2, "incomplete_intervals": 0,
                     "proof_status": "verified", "disclosed_attempts": "7"},
                    {"organisation": "ministerie", "epochs_finalized": 0, "incomplete_intervals": 0,
                     "proof_status": "none", "disclosed_attempts": None},
                    {"organisation": "provincie", "epochs_finalized": 0, "incomplete_intervals": 0,
                     "proof_status": "pending", "disclosed_attempts": None},
                    {"organisation": "uitvoering", "epochs_finalized": 1, "incomplete_intervals": 1,
                     "proof_status": "verified", "disclosed_attempts": None}]},
                "jobs": [self._summary(self.jobs[handle]) for handle in reversed(self.order[-20:])],
            }  # fmt: skip
            if self.plant:
                data["operator_note"] = "PLANTED-STATE-KEY"
                data["audit"]["streams"][0]["internal_trace"] = "PLANTED-STREAM-KEY"
                data["credits"]["balances"]["<b>planted-markup</b>"] = 1
            return data

    def submit(self, request):
        if self.gate is not None:
            self.gate.wait(10)
        with self.lock:
            self._enter("submit")
            options = self.options()
            paths = {item["id"]: item["path"] for item in options["classes"]}
            if (set(request) != {"organisation", "class", "tier", "task"}
                    or request["organisation"] not in options["organisations"] or request["class"] not in paths
                    or request["tier"] not in options["tiers"] or request["task"] not in options["tasks"]):
                return 400, {"error": {"code": "invalid_request"}}
            if not self.accepting:
                return 503, {"error": {"code": "not_accepting"}}
            if sum(job["state"] == "running" for job in self.jobs.values()) >= self.capacity:
                return 429, {"error": {"code": "queue_full"}}
            handle = f"j-{len(self.order) + 1:04d}"
            now = int(time.time() * 1000)
            job = {"handle": handle, **request, "path": paths[request["class"]], "state": "running",
                   "submitted_ms": now, "updated_ms": now, "due": time.monotonic() + self.step_s,
                   "steps": {name: {"id": name, "status": "pending", "at_ms": None, "facts": {}, "ledger": None}
                             for name in STEP_IDS}}  # fmt: skip
            job["script"] = self._script(job)
            self.jobs[handle] = job
            self.order.append(handle)
            return 202, {"handle": handle, **({"operator_note": "PLANTED-SUBMIT-KEY"} if self.plant else {})}

    def job(self, handle):
        with self.lock:
            self._enter("job")
            job = self.jobs.get(handle)
            if job is None:
                return None
            view = {**self._summary(job), "updated_ms": job["updated_ms"],
                    "steps": [copy.deepcopy(job["steps"][name]) for name in STEP_IDS]}  # fmt: skip
            if self.plant:
                view["operator_note"] = "PLANTED-JOB-KEY"
            return view

    def explorer(self):
        with self.lock:
            self._enter("explorer")
            return {"schema_version": "netcompute-live/v1", "as_of_ms": int(time.time() * 1000), "chains": [
                {"id": name, "profile": f"onegov-{name}/v1", "chain": digest("chain-" + name), "height": len(blocks),
                 "quorum": 3, "validators": sorted(ORGANISATIONS), "blocks": copy.deepcopy(blocks[::-1][:30]),
                 "vote_signatures": "ed25519+mldsa65",
                 "transaction_signatures": "ed25519+mldsa65" if name == "audit" else "ed25519"}
                for name, blocks in self.chains.items()]}  # fmt: skip

    def finish(self, timeout=10):
        """Wait (in the test, not the browser) until no job is running."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                self._advance()
                if all(job["state"] != "running" for job in self.jobs.values()):
                    return
            time.sleep(0.02)
        raise AssertionError("fake jobs did not finish")


@contextlib.contextmanager
def viewer(live=None, source="fixture", **sources):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(source, None, live=live, **sources))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def call(base, path, method="GET", headers=None, body=None):
    """One raw HTTP exchange: exactly these headers, nothing added but Host and Content-Length."""
    target = urlsplit(base)
    connection = HTTPConnection(target.hostname, target.port, timeout=10)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()




# Controlled recorded summaries (not outputs of a ledger or prover run), to mount beside the live profile.
MARKET = {
    "schema_version": "onegov-market/v1", "execution": "secure_loopback_mock", "as_of_ms": 1796821200123,
    "issued": 1499, "balances": {"gemeenten": 600, "ministerie": 899}, "jobs": [], "height": 9,
    "validators": ["gemeenten", "ministerie", "provincie", "uitvoering"],
    "finalized_by": ["gemeenten", "ministerie", "provincie"], "tx_root": "12" * 48, "state_root": "34" * 32,
    "pressure": {"borrowing_observed": True, "borrowed_from": "provincie",
                 "concurrent_ordinary_market_result": "ACCEPTED", "overloaded_local_job": "DEFERRED",
                 "critical_local_job": "RESERVED", "source": "synthetic_capacity_reservation"},
    "mean_interval_ms": 31.5, "median_finality_ms": 12.5, "observed_transactions_per_second": 8.25,
}  # fmt: skip
AUDIT = {
    "schema_version": "onegov-confidential-audit/v1", "audience": "public", "execution": "secure_loopback_mock",
    "as_of_ms": 1796734800456,
    "ledger": {"profile": "onegov-audit/v1", "chain": "56" * 32, "height": 17, "validators": 4,
               "finalized_by": ["gemeenten", "ministerie", "provincie"]},
    "circuit": {"id": CIRCUIT, "curve": "bls12-381", "scheme": "groth16", "status": "active",
                "setup": "dev-local-single-party", "vk_sha256": "78" * 32},
    "min_cohort": 5, "streams": [], "envelopes": [], "retention": None,
}  # fmt: skip
VALID = {"organisation": "gemeenten", "class": "intern", "tier": "interactief", "task": "chat"}
BASE_NAV = ["Overzicht", "Chatdemo", "Organisaties", "Capaciteit", "Routering", "Verrekening", "Veiligheid", "Over dit netwerk"]
LIVE_NAV = BASE_NAV[:-1] + ["Live demo", "Verkenner"] + BASE_NAV[-1:]
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")
LIVE_CAPABILITIES = {
    "live": {"available": True, "status": "available", "page": "/demo", "endpoint": "/api/live/v1/state",
             "data_mode": "live_demo", "execution": "secure_loopback_mock"},
    "explorer": {"available": True, "status": "available", "page": "/verkenner", "endpoint": "/api/live/v1/explorer",
                 "data_mode": "live_demo", "execution": "secure_loopback_mock"},
}  # fmt: skip
SUBMIT_TEXT = {
    "queue_full": "De wachtrij is vol. Wacht tot een lopende opdracht klaar is en probeer het dan opnieuw.",
    "not_accepting": "Het netwerk neemt op dit moment geen nieuwe opdrachten aan.",
    "invalid_request": "Deze combinatie van keuzes is niet geldig. Controleer de vier keuzes en probeer het opnieuw.",
    "cross_origin_refused": "De opdracht is geweigerd omdat ze niet van deze pagina afkomstig lijkt. "
                            "Open de demo via het lokale adres van dit portaal.",
    "backend": "De opdracht kon niet worden verstuurd: de live demonstratie reageert niet. Probeer het opnieuw.",
    "network": "Geen verbinding met het portaal. Het is niet bekend of de opdracht is aangekomen; "
               "kijk onder Recente opdrachten.",
}  # fmt: skip


def leaked(body):
    return [marker.decode() for marker in MARKERS if marker in body.lower()]


def answer(base, path, method="GET", headers=None, body=None):
    status, _, raw = call(base, path, method, headers, body)
    return status, json.loads(raw)


def submit(base, request=VALID, raw=None, **headers):
    """POST a job request as the page would; a header set to None is left out."""
    sent = {"Origin": base, "Content-Type": "application/json", **headers}
    return answer(base, "/api/live/v1/jobs", "POST", {name: value for name, value in sent.items() if value is not None},
                  json.dumps(request).encode() if raw is None else raw)  # fmt: skip


def refused(code):
    return {"error": {"code": code}}


# ── Contract: label tables, closed response shape and page shells (no server, no browser) ──
def contract_checks():
    script = (HERE / "live.js").read_text(encoding="utf-8")

    def labelled(name):
        table = script.split(f"const {name} = [\n", 1)[1].split("\n];", 1)[0]
        return re.findall(r'^  \["([a-z_]+)", "[^"]+"', table, re.M)

    facts, fields = labelled("FACTS"), labelled("FIELDS")
    assert len(facts) == len(set(facts)) == 38 and set(facts) == live_view.FACT_KEYS, sorted(set(facts) ^ live_view.FACT_KEYS)
    assert len(fields) == len(set(fields)) == 38 and set(fields) == live_view.FIELD_KEYS, sorted(set(fields) ^ live_view.FIELD_KEYS)
    assert STEP_IDS == ["intake", "routing", "reservation", "execution", "receipt", "settlement", "registration",
                        "proof", "finalized"]  # fmt: skip
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", script)

    # A conforming backend answer passes through unchanged.
    quiet = FakeLive(step_s=0)
    assert quiet.submit(dict(VALID)) == (202, {"handle": "j-0001"})
    assert quiet.submit({**VALID, "class": "vertrouwelijk"})[0] == 202
    assert quiet.submit({**VALID, "class": "bijzonder", "tier": "batch"})[0] == 202
    quiet.finish()
    assert [quiet.jobs[handle]["state"] for handle in quiet.order] == ["completed", "completed", "refused"]
    for value, shape in ((quiet.state(), live_view.STATE), (quiet.explorer(), live_view.EXPLORER),
                         *((quiet.job(handle), live_view.JOB) for handle in quiet.order)):  # fmt: skip
        assert live_view.project(copy.deepcopy(value), shape) == value
    # Whatever is outside the contract is dropped, at every level; the fake really plants it.
    planted = FakeLive(step_s=0, plant=True)
    assert planted.submit(dict(VALID))[0] == 202
    planted.finish()
    for value, shape in ((planted.state(), live_view.STATE), (planted.job("j-0001"), live_view.JOB),
                         (planted.explorer(), live_view.EXPLORER)):  # fmt: skip
        assert leaked(json.dumps(value).encode()), "the fake plants no marker"
        assert not leaked(json.dumps(live_view.project(value, shape)).encode())
    step = {"id": "intake", "status": "done", "at_ms": 2**53, "ledger": "market", "extra": 1,
            "facts": {"epoch": 3, "gap": False, "reason": "x" * 600, "proof_ms": 1.5, "model": ["a"], "nope": "1"}}  # fmt: skip
    assert live_view.project({"handle": 7.5, "steps": [step], "nope": {}}, live_view.JOB) == {"handle": None, "steps": [
        {"id": "intake", "status": "done", "at_ms": None, "ledger": None,
         "facts": {"epoch": "3", "gap": "false", "reason": "x" * 512}}]}  # fmt: skip
    for value in (None, [], "state", 5):
        try:
            live_view.project(value, live_view.STATE)
        except ValueError as exc:
            assert not leaked(str(exc).encode())
        else:
            raise AssertionError("an answer that is not an object was accepted")
    assert live_view.submitted(202, {"handle": "j-0001", "operator_note": 1}) == (202, {"handle": "j-0001"})
    assert live_view.submitted(429, {"error": {"code": "queue_full", "detail": "x"}}) == (429, refused("queue_full"))
    for status, body in ((202, {"handle": "job-1"}), (202, {}), ("202", {"handle": "j-0001"}), (302, {"handle": "j-0001"}),
                         (500, {"error": "SYNTHETIC-EXCEPTION"}), (400, {"error": {"code": "Not A Code"}}), (202, None)):  # fmt: skip
        try:
            live_view.submitted(status, body)
        except ValueError:
            continue
        raise AssertionError(f"accepted {status} {body}")

    # Page shells: Dutch, script-free apart from the one static module, not labelled read-only.
    config = server.portal_configuration("fixture", live=True)
    assert config["profile"] == "live_demo" and {name: config["capabilities"][name] for name in LIVE_CAPABILITIES} == LIVE_CAPABILITIES
    for path, render, title in (("/demo", live_view.demo_page, "Live demo"), ("/verkenner", live_view.explorer_page, "Verkenner")):
        html = render(config).decode("utf-8")
        assert html.startswith('<!doctype html>\n<html lang="nl">') and f"<title>{title} | NEDcompute</title>" in html
        assert f"<h1>{title}</h1>" in html and '<main id="main" tabindex="-1">' in html
        assert '<a class="skip" href="#main">Naar hoofdinhoud</a>' in html
        assert re.findall(r"<script[^>]*>", html) == ['<script type="module" src="/live.js">']
        # The one image of a page is the logo in the header, a file of this portal.
        assert not re.search(r"<style|<img(?! class=.brand-logo[ a-z-]*. src=./nedcompute-logo(-white)?\.svg. )|<iframe|\sstyle=|\son[a-z]+=|\stitle=", html), "no inline style, handler or title attribute"
        assert "Alleen lezen" not in html and '<p class="read-only">Live demonstratie</p>' in html
        assert "Live demonstratie met synthetische gegevens." in html and "synthetische fixture" not in html
        assert f'<a href="{path}" aria-current="page">{title}</a>' in html
        assert set(re.findall(r'(?:href|src)="([^"]*)"', html)) == {
            "/favicon.svg", "/nedcompute-logo.svg", "/nedcompute-logo-white.svg", "/style.css", "/live.js", "#main", "/", "/chat", "/organisaties", "/capaciteit", "/routering",
            "/verrekening", "/veiligheid", "/over", "/demo", "/verkenner"}  # fmt: skip
    demo = live_view.demo_page(config).decode("utf-8")
    assert [title for title in STEP_TITLES.values() if f"<h3>{title}</h3>" in demo] == list(STEP_TITLES.values())
    # The recorded report pages keep their label; without a live capability the shell is as before.
    recorded = portal_shell.header("/audit", config)
    assert '<a href="/demo">Live demo</a>' in recorded and '<a href="/verkenner">Verkenner</a>' in recorded
    assert '<p class="read-only">Dashboard · alleen lezen</p>' in recorded
    for shell in (portal_shell.header("/audit"), portal_shell.header("/audit", server.portal_configuration("fixture"))):
        assert "/demo" not in shell and "/verkenner" not in shell and '<p class="read-only">Dashboard · alleen lezen</p>' in shell
    assert "<p>Hackathonprototype. Alleen lezen. Geen officiële overheidsdienst.</p>" in portal_shell.footer()
    print("PASS contract: 38 fact and 38 field labels equal the server allowlists, a conforming answer is served "
          "unchanged, planted keys are dropped at every level, page shells are script-free and not labelled "
          "read-only", flush=True)  # fmt: skip


# ── HTTP: nothing changes without a backend; with one, a single guarded writable route ─────
def http_checks():
    combinations = ({}, {"market": MARKET}, {"audit": AUDIT}, {"market": MARKET, "audit": AUDIT}, {"market": {}})
    for sources in combinations:
        for source in ("fixture", "runtime"):
            with viewer(source=source, **copy.deepcopy(sources)) as base:
                status, headers, body = call(base, "/api/config")
                before = server.portal_configuration(source, sources.get("market"), sources.get("audit"))
                assert status == 200 and body == json.dumps(before, ensure_ascii=False).encode("utf-8"), (source, sources)
                assert set(before) == {"source", "profile", "capabilities"} and set(before["capabilities"]) == {"market", "audit"}
                assert before["profile"] in ("federation", "market", "confidential_audit", "combined")
                for path in ("/demo", "/verkenner", "/live.js", "/api/live/v1/state", "/api/live/v1/explorer",
                             "/api/live/v1/jobs/j-0001", "/api/live/v1/jobs"):  # fmt: skip
                    assert answer(base, path) == (404, NOT_FOUND), path
                for method in ("POST", "PUT", "PATCH", "DELETE"):
                    for path in ("/api/live/v1/jobs", "/demo", "/api/config", "/"):
                        sent = {"Origin": base, "Content-Type": "application/json"}
                        assert answer(base, path, method, sent, json.dumps(VALID).encode()) == (405, READ_ONLY), (method, path)
                index = call(base, "/")[2].decode("utf-8")
                assert '<a href="/demo" data-capability="live" hidden>Live demo</a>' in index
                assert '<a href="/verkenner" data-capability="explorer" hidden>Verkenner</a>' in index
    print(f"PASS without a live backend ({len(combinations) * 2} configurations): /api/config is byte-identical to the "
          "configuration of the same inputs, the live pages, asset and endpoints are the existing 404, every "
          "POST/PUT/PATCH/DELETE is the existing 405", flush=True)  # fmt: skip

    fake = FakeLive(step_s=0)
    with viewer(live=fake, market=copy.deepcopy(MARKET)) as base:
        port = urlsplit(base).port
        status, headers, body = call(base, "/api/config")
        recorded = server.portal_configuration("fixture", MARKET)
        assert status == 200 and json.loads(body) == {"source": "fixture", "profile": "live_demo", "capabilities": {
            **recorded["capabilities"], **LIVE_CAPABILITIES}}  # fmt: skip
        for path, kind in (("/demo", "text/html"), ("/verkenner", "text/html"), ("/live.js", "text/javascript")):
            status, headers, body = call(base, path)
            assert status == 200 and headers["Content-Type"] == kind + "; charset=utf-8", path
            assert headers["Content-Security-Policy"] == CSP and headers["Cache-Control"] == "no-store"
            assert headers["X-Content-Type-Options"] == "nosniff" and headers["Referrer-Policy"] == "no-referrer"
        assert call(base, "/live.js")[2] == (HERE / "live.js").read_bytes()
        for path in ("/markt", "/demo", "/verkenner"):
            html = call(base, path)[2].decode("utf-8")
            assert all(f'<a href="{link}"' in html for link in ("/markt", "/demo", "/verkenner")), path
            assert ("Alleen lezen" in html) == (path == "/markt"), path

        assert submit(base) == (202, {"handle": "j-0001"})
        fake.finish()
        for path, expected in (("state", fake.state()), ("explorer", fake.explorer()), ("jobs/j-0001", fake.job("j-0001"))):
            status, headers, body = call(base, "/api/live/v1/" + path)
            served = json.loads(body)
            assert status == 200 and headers["Content-Type"] == "application/json; charset=utf-8", path
            assert headers["Content-Security-Policy"] == CSP and headers["Cache-Control"] == "no-store"
            assert {**served, "as_of_ms": 0} == {**expected, "as_of_ms": 0} if path != "jobs/j-0001" else served == expected, path
        looked_up = fake.calls.count("job")
        for path in ("/demo/", "/demo?x=1", "/verkenner/", "/live.js?x=1", "/api/live/v1", "/api/live/v1/", "/api/live/v1/jobs",
                     "/api/live/v1/jobs/", "/api/live/v1/jobs/j-1", "/api/live/v1/jobs/j-0000001", "/api/live/v1/jobs/j-00a1",
                     "/api/live/v1/jobs/J-0001", "/api/live/v1/jobs/j-0001/steps", "/api/live/v1/jobs/j-0001?x=1",
                     "/api/live/v1/state?x=1", "/api/live/v1/state/", "/api/live/v2/state", "/live_view.py",
                     "/test_live_view.py"):  # fmt: skip
            assert answer(base, path) == (404, NOT_FOUND), path
        assert fake.calls.count("job") == looked_up, "a malformed handle reached the backend"
        assert answer(base, "/api/live/v1/jobs/j-9999") == (404, NOT_FOUND) and fake.calls.count("job") == looked_up + 1
        outside = {"error": "Alleen lokale dashboardorigin toegestaan"}
        for path in ("/demo", "/verkenner", "/live.js", "/api/live/v1/state"):
            assert answer(base, path, headers={"Host": "external.invalid"}) == (403, outside), path
        print("PASS with a live backend: /api/config adds the live and explorer capabilities and the live_demo profile, "
              "pages and asset carry the strict CSP, the three read endpoints equal the backend's answer, malformed "
              "handles and unknown paths are 404 without reaching the backend, a foreign Host is 403", flush=True)  # fmt: skip

        # The one writable route: every refusal below leaves the backend untouched.
        jobs, submissions = len(fake.order), fake.calls.count("submit")
        pad = lambda size: json.dumps(VALID).encode().ljust(size)  # noqa: E731
        refusals = {
            "foreign Host": (dict(Host="external.invalid"), None, 403, outside),
            "foreign Host with matching Origin": (dict(Host="external.invalid", Origin="http://external.invalid"), None, 403, outside),
            "no Origin": (dict(Origin=None), None, 403, refused("cross_origin_refused")),
            "foreign Origin": (dict(Origin="http://evil.example"), None, 403, refused("cross_origin_refused")),
            "other loopback name": (dict(Origin=f"http://localhost:{port}"), None, 403, refused("cross_origin_refused")),
            "other port": (dict(Origin=f"http://127.0.0.1:{port + 1}"), None, 403, refused("cross_origin_refused")),
            "other scheme": (dict(Origin=f"https://127.0.0.1:{port}"), None, 403, refused("cross_origin_refused")),
            "opaque Origin": (dict(Origin="null"), None, 403, refused("cross_origin_refused")),
            "Origin with a path": (dict(Origin=base + "/"), None, 403, refused("cross_origin_refused")),
            "no Content-Type": ({"Content-Type": None}, None, 415, refused("unsupported_media_type")),
            "form Content-Type": ({"Content-Type": "application/x-www-form-urlencoded"}, None, 415, refused("unsupported_media_type")),
            "text Content-Type": ({"Content-Type": "text/plain"}, None, 415, refused("unsupported_media_type")),
            "oversized by one byte": ({}, pad(2049), 413, refused("request_too_large")),
            "oversized": ({}, pad(60000), 413, refused("request_too_large")),
            "empty body": ({}, b"", 400, refused("invalid_request")),
            "not JSON": ({}, b"{", 400, refused("invalid_request")),
            "not UTF-8": ({}, b"\xff\xfe{}", 400, refused("invalid_request")),
            "array": ({}, b"[]", 400, refused("invalid_request")),
            "null": ({}, b"null", 400, refused("invalid_request")),
            "missing key": ({}, json.dumps({key: VALID[key] for key in ("organisation", "class", "tier")}).encode(), 400, refused("invalid_request")),
            "extra key": ({}, json.dumps({**VALID, "prompt": "eigen tekst"}).encode(), 400, refused("invalid_request")),
            "other key": ({}, json.dumps({**{key: VALID[key] for key in ("organisation", "class", "tier")}, "taak": "chat"}).encode(), 400, refused("invalid_request")),
            "number value": ({}, json.dumps({**VALID, "tier": 1}).encode(), 400, refused("invalid_request")),
            "null value": ({}, json.dumps({**VALID, "task": None}).encode(), 400, refused("invalid_request")),
            "nested value": ({}, json.dumps({**VALID, "task": ["chat"]}).encode(), 400, refused("invalid_request")),
            "33 characters": ({}, json.dumps({**VALID, "task": "c" * 33}).encode(), 400, refused("invalid_request")),
            "duplicate key": ({}, b'{"organisation":"gemeenten","class":"intern","tier":"batch","tier":"interactief","task":"chat"}', 400, refused("invalid_request")),
            "JSON constant": ({}, b'{"organisation":NaN,"class":"intern","tier":"interactief","task":"chat"}', 400, refused("invalid_request")),
        }  # fmt: skip
        for name, (headers, raw, status, body) in refusals.items():
            assert submit(base, raw=raw, **headers) == (status, body), name
        for method in ("PUT", "PATCH", "DELETE"):
            assert answer(base, "/api/live/v1/jobs", method, {"Origin": base, "Content-Type": "application/json"},
                          json.dumps(VALID).encode()) == (405, READ_ONLY), method  # fmt: skip
        for path in ("/api/live/v1/state", "/api/live/v1/explorer", "/api/live/v1/jobs/j-0001", "/api/live/v1/jobs/",
                     "/api/live/v1/jobs?x=1", "/demo", "/verkenner", "/api/config", "/"):  # fmt: skip
            assert answer(base, path, "POST", {"Origin": base, "Content-Type": "application/json"},
                          json.dumps(VALID).encode()) == (405, READ_ONLY), path  # fmt: skip
        assert (len(fake.order), fake.calls.count("submit")) == (jobs, submissions), "a refused request reached the backend"
        # Accepted forms, and the backend's own refusals passed on as their code.
        assert submit(base, raw=pad(2048)) == (202, {"handle": "j-0002"})
        assert submit(base, **{"Content-Type": "Application/JSON; charset=utf-8"}) == (202, {"handle": "j-0003"})
        assert submit(base, {**VALID, "organisation": "waterschap"}) == (400, refused("invalid_request"))
        assert submit(base, {**VALID, "task": "c" * 32}) == (400, refused("invalid_request"))
        fake.accepting = False
        assert submit(base) == (503, refused("not_accepting"))
        fake.accepting, fake.capacity = True, 0
        assert submit(base) == (429, refused("queue_full"))
        fake.capacity = 8
        assert len(fake.order) == 3
        print(f"PASS POST /api/live/v1/jobs: {len(refusals)} refusals (Host, Origin, Content-Type, size, shape, duplicate "
              "keys) never reach the backend; every other POST/PUT/PATCH/DELETE is the existing 405; 2048 bytes is "
              "accepted; invalid_request, not_accepting and queue_full come back as their code", flush=True)  # fmt: skip

        # A backend that raises: fixed 502 body, no exception text, static pages unaffected.
        fake.failing = True
        for path in ("/api/live/v1/state", "/api/live/v1/explorer", "/api/live/v1/jobs/j-0001"):
            status, _, body = call(base, path)
            assert status == 502 and json.loads(body) == UNAVAILABLE and not leaked(body), path
        assert submit(base) == (502, UNAVAILABLE)
        assert call(base, "/demo")[0] == call(base, "/verkenner")[0] == call(base, "/api/config")[0] == 200
        fake.failing = False
        assert call(base, "/api/live/v1/state")[0] == 200 and submit(base) == (202, {"handle": "j-0004"})

    class Broken:
        """Answers outside the contract; ``explorer`` is missing altogether."""

        def state(self):
            return ["SYNTHETIC-EXCEPTION", "not an object"]

        def job(self, handle):
            return "SYNTHETIC-EXCEPTION " + handle

        def submit(self, request):
            return 200, {"handle": "PLANTED-HANDLE", "error": "SYNTHETIC-EXCEPTION"}

    with viewer(live=Broken()) as base:
        for path in ("/api/live/v1/state", "/api/live/v1/explorer", "/api/live/v1/jobs/j-0001"):
            status, _, body = call(base, path)
            assert status == 502 and json.loads(body) == UNAVAILABLE and not leaked(body), path
        assert submit(base) == (502, UNAVAILABLE)
    print("PASS backend failure: an exception, a missing method or an answer that is not an object gives the fixed "
          "502 body on all four routes, without exception text; the pages and /api/config stay available", flush=True)  # fmt: skip


# ── Browser helpers ────────────────────────────────────────────────────────────────────────
def fact(scope, label):
    """The value shown for exactly this Dutch label inside ``scope``."""
    return scope.locator("dt").filter(has_text=re.compile("^" + re.escape(label) + "$")).locator("xpath=following-sibling::dd[1]")


def step(page, name):
    return page.locator(f'#job-steps > li[data-step="{name}"]')


def shown_status(page):
    return fact(page.locator("#job-summary"), "Status")


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (page.url, page.viewport_size)


def axe_scan(page, label):
    result = Axe().run(page, options={"runOnly": {"type": "tag", "values": [
        "wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]}})  # fmt: skip
    violations = result.response["violations"]
    assert not violations, (label, [(v["id"], v["impact"], [n["target"] for n in v["nodes"]][:3]) for v in violations])
    return len(result.response["passes"])


def local_time(ms):
    return dt.datetime.fromtimestamp(ms // 1000).strftime("%H:%M:%S") + f".{ms % 1000:03d}"


def utc_time(ms):
    return dt.datetime.fromtimestamp(ms // 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{ms % 1000:03d}Z"


def opened(page, key, chain, height):
    """The block row a /verkenner#<chain>-<height> link lands on: marked, expanded, focused, in view."""
    row = page.locator(f"tr#{key}")
    expect(row).to_have_class(re.compile(r"\bis-target\b"))
    expect(row.get_by_role("button")).to_have_attribute("aria-expanded", "true")
    expect(row.get_by_role("button")).to_be_focused()
    expect(row).to_be_in_viewport()
    expect(page.locator(f"#{key}-detail")).to_be_visible()
    expect(page.locator("tr.is-target")).to_have_count(1)
    expect(page.locator("#explorer-target")).to_have_text(f"Blok {height} van het {chain} is geopend en gemarkeerd.")
    return page.locator(f"#{key}-detail")


def choose(page, **keys):
    """Pick options with the keyboard only: focus arrives by Tab order, the option by its first letter."""
    for name in ("organisation", "class", "tier", "task"):
        control = page.locator("#job-" + name)
        if name in keys:
            control.focus()
            page.keyboard.type(keys[name][0])
            expect(control).to_have_value(keys[name])


def send(page):
    page.locator("#job-submit").focus()
    page.keyboard.press("Enter")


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
            allowed = [f"status of {status} " for status in provoked if status] + (["net::ERR_FAILED"] if 0 in provoked else [])
            other = [text for text in errors if not (text.startswith("Failed to load resource") and any(item in text for item in allowed))]
            assert not other and not dialogs, (other, dialogs)
            errors.clear()

        page = watched(browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1))
        fake = FakeLive(step_s=0.2)
        with viewer(live=fake) as base:
            # ── /demo before any job: structure, framing, form, side information ───────────
            page.goto(base + "/demo")
            expect(page.locator("#job-organisation option")).to_have_count(4)
            expect(page).to_have_title("Live demo | NEDcompute")
            expect(page.locator("html")).to_have_attribute("lang", "nl")
            expect(page.get_by_role("banner")).to_have_count(1)
            expect(page.get_by_role("main")).to_have_count(1)
            expect(page.get_by_role("heading", level=1)).to_have_text("Live demo")
            expect(page.locator("main h2")).to_have_text(["Opdracht versturen", "Levensloop van de opdracht",
                                                          "Stand van het netwerk", "Recente opdrachten"])  # fmt: skip
            nav = page.get_by_role("navigation", name="Hoofdnavigatie")
            expect(nav.get_by_role("link")).to_have_text(LIVE_NAV)
            expect(nav.get_by_role("link", name="Live demo", exact=True)).to_have_attribute("aria-current", "page")
            expect(page.locator(".read-only")).to_have_text("Live demonstratie")
            expect(page.locator("body")).not_to_contain_text("Alleen lezen")
            for text in ("draait op één machine", "inferentie is gesimuleerd", "lokale ontwikkelsetup van één partij (geen ceremonie)",
                         "vaste, synthetische oefenvraag", "credits zijn fictieve rekeneenheden"):  # fmt: skip
                expect(page.locator(".page-head .lead")).to_contain_text(re.compile(r"\s+".join(map(re.escape, text.split()))))
            expect(page.locator("#live-mode")).to_have_text(
                " · Uitvoering: gesimuleerde inferentie op deze machine · Trusted setup: lokale ontwikkelsetup van één partij")
            expect(page.locator("#live-as-of time")).to_have_text(re.compile(r"^\d\d:\d\d:\d\d\.\d{3}$"))
            options = fake.options()
            for name, label, values in (("organisation", "Organisatie", options["organisations"]),
                                        ("class", "Dataklasse", [item["id"] for item in options["classes"]]),
                                        ("tier", "Prioriteit", options["tiers"]), ("task", "Taak", options["tasks"])):  # fmt: skip
                control = page.get_by_label(label, exact=True)
                expect(control).to_have_attribute("id", "job-" + name)
                expect(control).to_be_enabled()
                assert control.locator("option").evaluate_all("els => els.map(e => [e.value, e.textContent])") == [
                    [value, value.capitalize()] for value in values], name  # fmt: skip
            assert page.locator("#job-form").evaluate("e => e.tagName") == "FORM"
            expect(page.locator("#job-class")).to_have_attribute("aria-describedby", "class-paths")
            expect(page.locator("#class-paths li")).to_have_text([
                "openbaar, intern: verrekening per opdracht op de computemarkt, plus batchbewijs.",
                "vertrouwelijk, bijzonder: geen transactie per opdracht; alleen versleutelde registratie en een "
                "zero-knowledge-batchbewijs."])  # fmt: skip
            expect(page.locator("#job-prompt")).to_have_text(options["prompt"])
            assert page.locator("main textarea, main input").count() == 0, "the browser offers no free-text field"
            button = page.get_by_role("button", name="Verstuur opdracht", exact=True)
            expect(button).to_be_enabled()
            expect(page.locator("#job-steps > li h3")).to_have_text(list(STEP_TITLES.values()))
            expect(page.locator("#job-steps .tag")).to_have_count(0)
            status = page.locator("#job-status")
            expect(status).to_contain_text("Nog geen opdracht gekozen")
            expect(status).to_have_attribute("role", "status")
            expect(status).to_have_attribute("aria-live", "polite")
            assert page.locator("[aria-live]").count() == 1, "one polite status line; the step list itself is not live"
            credits = page.locator("#live-credits")
            for name, value in {**fake.balances, "Uitgegeven in totaal": 100000}.items():
                expect(fact(credits, name)).to_have_text(str(value))
            expect(credits).to_contain_text("Credits zijn fictieve rekeneenheden, geen eurobedragen.")
            expect(page.locator("#live-proofs li")).to_have_text([
                re.compile(r"^gemeenten\s*Bewijs geverifieerd\s*totalen vrijgegeven \(7 pogingen\) · afgeronde epochs: 2$"),
                re.compile(r"^ministerie\s*Nog geen bewijs\s*totalen beschermd; minimaal 5 pogingen vereist · afgeronde epochs: 0$"),
                re.compile(r"^provincie\s*Bewijs in behandeling\s*totalen beschermd; minimaal 5 pogingen vereist · afgeronde epochs: 0$"),
                re.compile(r"^uitvoering\s*Bewijs geverifieerd\s*totalen beschermd; minimaal 5 pogingen vereist · afgeronde epochs: 1"
                           r" · onvolledige bronintervallen: 1$")])  # fmt: skip
            expect(page.locator("#live-proofs")).to_contain_text("Circuit: " + CIRCUIT)
            ledgers = page.locator("#live-chains a")
            expect(ledgers).to_have_text(["Marktgrootboek, blok 14", "Auditgrootboek, blok 7"])
            assert ledgers.evaluate_all("els => els.map(e => e.getAttribute('href'))") == ["/verkenner#market-14", "/verkenner#audit-7"]
            expect(page.locator("#recent-jobs")).to_have_text("Nog geen opdrachten in deze sessie.")
            assert page.locator("img:not(.brand-logo), style, [style], [title]").count() == 0 and page.locator("script").count() == 1
            assert page.evaluate("performance.getEntriesByType('resource').every(r => new URL(r.name).origin === location.origin)")
            assert "Seravek" in page.evaluate("getComputedStyle(document.body).fontFamily"), "portal stylesheet applied"
            settled()
            print("PASS /demo: Dutch landmarks and navigation, honest framing, labelled selects filled from the backend's "
                  "options, fixed prompt read-only, both paths explained, credits, four proof statuses and ledger links; "
                  "labelled 'Live demonstratie', not 'Alleen lezen'", flush=True)  # fmt: skip

            # ── Keyboard only: skip link, four selects, submit; then the lifecycle of a market job ──
            page.evaluate("""() => { window.said = []; const node = document.getElementById('job-status');
                new MutationObserver(() => window.said.push(node.textContent)).observe(node, {childList: true, characterData: true, subtree: true}); }""")
            page.keyboard.press("Tab")
            assert page.evaluate("document.activeElement.className") == "skip"
            page.keyboard.press("Enter")
            page.wait_for_function("document.activeElement.id === 'main'")
            for control, key, value in (("job-organisation", "g", "gemeenten"), ("job-class", "i", "intern"),
                                        ("job-tier", "b", "batch"), ("job-task", "s", "samenvatten")):  # fmt: skip
                page.keyboard.press("Tab")
                assert page.evaluate("[document.activeElement.id, getComputedStyle(document.activeElement).outlineStyle]") == [control, "solid"]
                page.keyboard.type(key)
                expect(page.locator("#" + control)).to_have_value(value)
            page.keyboard.press("Tab")
            assert page.evaluate("[document.activeElement.id, getComputedStyle(document.activeElement).outlineStyle]") == ["job-submit", "solid"]
            fake.hold, fake.gate = ("intake", "done"), threading.Event()
            page.keyboard.press("Enter")
            expect(button).to_have_count(0)  # its name is now "Bezig…"
            expect(page.locator("#job-submit")).to_be_disabled()
            expect(page.locator("#job-submit")).to_have_text("Bezig…")
            assert not fake.order, "the held request has not created a job yet"
            fake.gate.set()
            expect(button).to_be_enabled()
            expect(button).to_be_focused()
            fake.gate = None
            expect(page).to_have_url(base + "/demo#j-0001")
            expect(shown_status(page)).to_have_text("Loopt")
            expect(page.locator("#job-steps .tag")).to_have_text(["Wacht"] * 9)
            assert {key: fake.jobs["j-0001"][key] for key in VALID} == {
                "organisation": "gemeenten", "class": "intern", "tier": "batch", "task": "samenvatten"}  # fmt: skip
            fake.hold = ("execution", "done")
            expect(page.locator("#job-steps .tag")).to_have_text(["Gereed", "Gereed", "Gereed", "Bezig"] + ["Wacht"] * 5)
            expect(step(page, "execution")).to_have_class("live-step is-active")
            expect(shown_status(page)).to_have_text("Loopt")
            polls, states = fake.calls.count("job"), fake.calls.count("state")
            page.wait_for_timeout(2100)
            polls, states = fake.calls.count("job") - polls, fake.calls.count("state") - states
            assert 3 <= polls <= 5 and 0 <= states <= 2, (polls, states)
            assert page.evaluate("getComputedStyle(document.querySelector('#job-steps .is-active .tag'), '::before').animationName") == "live-pulse"
            fake.hold = None
            expect(shown_status(page)).to_have_text("Afgerond")
            expect(page.locator("#job-steps .tag")).to_have_text(["Gereed"] * 9)
            page.wait_for_timeout(700)
            polls = fake.calls.count("job")
            page.wait_for_timeout(1600)
            assert fake.calls.count("job") == polls, "a finished job is no longer polled"
            job = fake.jobs["j-0001"]
            for label, value in {"Opdracht": "j-0001", "Organisatie": "gemeenten", "Dataklasse": "intern", "Prioriteit": "batch",
                                 "Taak": "samenvatten", "Route": "Computemarkt en audit", "Verstuurd": local_time(job["submitted_ms"]),
                                 "Laatst bijgewerkt": local_time(job["updated_ms"])}.items():  # fmt: skip
                expect(fact(page.locator("#job-summary"), label)).to_have_text(value)
            shown = {
                ("intake", "Geschatte invoertokens"): "14", ("intake", "Maximaal aantal uitvoertokens"): "256",
                ("routing", "Grondslag van de route"): "Aanbod op de computemarkt", ("routing", "Bestemming"): "uvo-rc1",
                ("routing", "Relatie tot de bestemming"): "Federatie", ("routing", "Model"): "nl-middel-32b",
                ("routing", "Geschikt aanbod"): "gem-shared, min-rc1, prov-dc1, uvo-rc1", ("routing", "Geschatte wachttijd (ms)"): "42",
                ("reservation", "Referentie"): "0f8fad5b-d9cb-469f-a165-708600000001", ("reservation", "Gereserveerd (credits)"): "5",
                ("reservation", "Eenheidsprijs"): "21", ("execution", "Uitvoeringsmodus"): "Gesimuleerde inferentie",
                ("execution", "Meetbron van het verbruik"): "Geschat (mock-tokenschatting)", ("execution", "Invoertokens"): "14",
                ("execution", "Uitvoertokens"): "40", ("execution", "Verbruik (milli-RWU)"): "186",
                ("receipt", "Handtekeningprofiel"): "Ed25519 + ML-DSA-65 (hybride)", ("receipt", "Ontvangstbewijs geverifieerd"): "Ja",
                ("receipt", "Komt overeen met de marktverrekening"): "Ja", ("settlement", "Kosten (credits)"): "4",
                ("settlement", "Terug uit de reservering (credits)"): "1", ("settlement", "Aanbieder"): "uvo-rc1",
                ("registration", "Record versleuteld"): "Ja", ("registration", "Bewaartermijn (uur)"): "720",
                ("registration", "Uitkomst"): "Voltooid", ("registration", "Geregistreerde kosten (credits)"): "4",
                ("registration", "Kosten gelijk aan de marktverrekening"): "Ja", ("proof", "Circuit"): CIRCUIT,
                ("proof", "Bewijsduur (ms)"): "912", ("proof", "Bewijsgrootte (bytes)"): "244", ("finalized", "Epoch"): "0",
                ("finalized", "Broninterval onvolledig"): "Nee", ("finalized", "Validatoren"): "4",
            }  # fmt: skip
            for (name, label), value in shown.items():
                expect(fact(step(page, name), label)).to_have_text(value)
            assert page.locator("#job-steps dt").count() == len(shown), "every shown fact has a Dutch label checked above"
            lifecycle = page.locator("#job-steps").inner_text()
            for raw in ("route_basis", "market_offers", "mock_token_estimate", "ed25519+mldsa65", "receipt_verified", "true"):
                assert raw not in lifecycle, raw
            for name in STEP_IDS:
                at = job["steps"][name]["at_ms"]
                expect(step(page, name).locator("time")).to_have_text(local_time(at))
                expect(step(page, name).locator("time")).to_have_attribute("datetime", utc_time(at))
            said = page.evaluate("window.said")
            spoken = " ".join(said)
            assert said[0] == "Opdracht j-0001 wordt geladen…" and said[1] == "Opdracht j-0001: Loopt.", said[:2]
            places = [spoken.index(f"Stap {number} van 9, {title}: Gereed.") for number, title in enumerate(STEP_TITLES.values(), 1)]
            assert places == sorted(places) and all(spoken.count(f"Stap {number} van 9, ") == 1 for number in range(1, 10)), said
            assert said[-1].endswith("Stap 9 van 9, Vastgelegd op het auditgrootboek: Gereed. Opdracht j-0001: Afgerond.")
            assert spoken.count("Opdracht j-0001: Afgerond.") == 1
            ledger = {name: job["steps"][name]["ledger"] for name in ("reservation", "settlement", "finalized")}
            bid, settle, batch = (ledger[name]["height"] for name in ("reservation", "settlement", "finalized"))
            links = page.locator("#job-steps a")
            expect(links).to_have_text([f"Blok {bid} op het marktgrootboek (Bod/reservering)",
                                        f"Blok {settle} op het marktgrootboek (Verrekening)",
                                        f"Blok {batch} op het auditgrootboek (Batchbewijs)"])  # fmt: skip
            assert links.evaluate_all("els => els.map(e => e.getAttribute('href'))") == [
                f"/verkenner#market-{bid}", f"/verkenner#market-{settle}", f"/verkenner#audit-{batch}"]  # fmt: skip
            expect(fact(credits, "gemeenten")).to_have_text("14992")
            expect(fact(credits, "uitvoering")).to_have_text("25008")
            expect(ledgers).to_have_text([f"Marktgrootboek, blok {settle}", f"Auditgrootboek, blok {batch}"])
            expect(page.locator("#recent-jobs tbody tr")).to_have_count(1)
            settled()
            print("PASS keyboard-only submission: skip link, four selects by Tab and first letter, Enter on the button; "
                  "'Bezig…' and disabled while in flight, focus kept; nine steps from 'Wacht' through 'Bezig' to 'Gereed', "
                  f"{len(shown)} facts under Dutch labels, local times, one polite line announcing each completion once; "
                  f"polled {polls and 'about every 500 ms'} while running and not at all once final", flush=True)  # fmt: skip

            # ── Ledger links land on the right block of the explorer ───────────────────────
            links.nth(0).focus()
            page.keyboard.press("Enter")
            expect(page).to_have_url(base + f"/verkenner#market-{bid}")
            detail = opened(page, f"market-{bid}", "marktgrootboek", bid)
            expect(detail.locator(".tag")).to_have_text(["Bod/reservering"])
            for label, value in {"Indiener": "worker-gemeenten", "Opdracht": "0f8fad5b-d9cb-469f-a165-708600000001",
                                 "Dataklasse": "intern", "Prioriteit": "batch", "Taak": "samenvatten", "Invoer (tokens)": "14",
                                 "Uitvoer (tokens)": "256", "Maximumprijs": "100"}.items():  # fmt: skip
                expect(fact(detail.locator(".tx-list"), label)).to_have_text(value)
            expect(fact(detail, "Blokhash")).to_have_text(digest(f"market-{bid}"))
            page.go_back()
            expect(page).to_have_url(base + "/demo#j-0001")
            expect(shown_status(page)).to_have_text("Afgerond")
            page.locator("#job-steps a").nth(2).click()
            expect(page).to_have_url(base + f"/verkenner#audit-{batch}")
            detail = opened(page, f"audit-{batch}", "auditgrootboek", batch)
            expect(detail.locator(".tag")).to_have_text(["Batchbewijs"])
            expect(fact(detail.locator(".tx-list"), "Organisatie (stroom)")).to_have_text("gemeenten")
            expect(fact(detail.locator(".tx-list"), "Broninterval onvolledig")).to_have_text("Nee")
            settled()
            print("PASS ledger links: reservation and finalisation open /verkenner on their block, which is marked, "
                  "expanded, focused and in view, and shows the transaction with Dutch kind and field labels", flush=True)  # fmt: skip

            # ── Audit-only path ────────────────────────────────────────────────────────────
            page.goto(base + "/demo")
            expect(page.locator("#job-organisation option")).to_have_count(4)
            choose(page, organisation="provincie", **{"class": "vertrouwelijk"})
            send(page)
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0002")
            expect(shown_status(page)).to_have_text("Afgerond")
            expect(page.locator("#job-steps .tag")).to_have_text(["Gereed", "Gereed", "Niet van toepassing", "Gereed", "Gereed",
                                                                  "Niet van toepassing", "Gereed", "Gereed", "Gereed"])  # fmt: skip
            expect(fact(step(page, "reservation"), "Waarom niet van toepassing")).to_have_text(SEALED)
            expect(fact(step(page, "settlement"), "Waarom niet van toepassing")).to_have_text(NO_SETTLEMENT)
            expect(fact(step(page, "routing"), "Grondslag van de route")).to_have_text("Beleid van de gateway (geen markttransactie)")
            expect(fact(step(page, "routing"), "Relatie tot de bestemming")).to_have_text("Eigen organisatie")
            expect(fact(step(page, "execution"), "Meetbron van het verbruik")).to_have_text("Onbekend (niet nul)")
            expect(fact(page.locator("#job-summary"), "Route")).to_have_text("Alleen audit")
            expect(page.locator("#job-steps a")).to_have_text([re.compile(r"^Blok \d+ op het auditgrootboek \(Batchbewijs\)$")])
            expect(page.locator("#job-steps")).not_to_contain_text("marktgrootboek")
            assert fake.jobs["j-0002"]["path"] == "audit_only" and len(fake.chains["market"]) == settle, "no market transaction"
            print("PASS audit-only path: reservation and settlement are 'Niet van toepassing' with their two explanations, "
                  "the route is the gateway's policy, the only ledger link is the audit batch", flush=True)  # fmt: skip

            # ── Refused: a known reason in Dutch, an unlisted one as its code ───────────────
            choose(page, tier="batch", **{"class": "bijzonder"})
            send(page)
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0003")
            expect(shown_status(page)).to_have_text("Geweigerd")
            expect(page.locator("#job-steps .tag")).to_have_text(["Gereed", "Geweigerd"] + ["Niet van toepassing"] * 7)
            expect(step(page, "routing")).to_have_class("live-step is-refused")
            expect(fact(step(page, "routing"), "Reden")).to_have_text("Beleid verbiedt deze route")
            expect(page.locator("#job-status")).to_contain_text("Stap 2 van 9, Routering: Geweigerd.")
            expect(page.locator("#job-status")).to_contain_text("Opdracht j-0003: Geweigerd.")
            expect(page.locator("#job-steps a")).to_have_count(0)
            fake.refusal = "synthetic_unlisted_reason"
            send(page)
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0004")
            expect(shown_status(page)).to_have_text("Geweigerd")
            expect(step(page, "routing").locator("dd code")).to_have_text(["synthetic_unlisted_reason"])
            fake.refusal = "policy_denied"
            print("PASS refused path: routing and the job say 'Geweigerd', later steps 'Niet van toepassing'; a known reason "
                  "is a Dutch sentence, an unlisted one is shown as its code", flush=True)  # fmt: skip

            # ── Recent jobs and deep links ─────────────────────────────────────────────────
            rows = page.locator("#recent-jobs tbody tr")
            expect(rows.locator("th")).to_have_text(["j-0004", "j-0003", "j-0002", "j-0001"])
            expect(page.get_by_role("region", name="Recente opdrachten van deze sessie").get_by_role("columnheader")).to_have_text(
                ["Opdracht", "Organisatie", "Dataklasse", "Prioriteit", "Taak", "Route", "Status", "Verstuurd"])
            expect(rows.nth(3).get_by_role("cell")).to_have_text([
                "gemeenten", "intern", "batch", "samenvatten", "Computemarkt en audit", "Afgerond", local_time(job["submitted_ms"])])
            expect(rows.nth(2).get_by_role("cell")).to_have_text([
                "provincie", "vertrouwelijk", "interactief", "chat", "Alleen audit", "Afgerond", re.compile(r"^\d\d:\d\d:\d\d\.\d{3}$")])
            expect(rows.nth(0)).to_have_class("is-target")
            expect(rows.nth(0).get_by_role("link")).to_have_attribute("aria-current", "true")
            rows.nth(3).get_by_role("link").focus()
            page.keyboard.press("Enter")
            expect(page).to_have_url(base + "/demo#j-0001")
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0001")
            expect(page.locator("#job-steps .tag")).to_have_text(["Gereed"] * 9)
            expect(page.locator("#demo-lifecycle")).to_be_focused()
            expect(page.locator("#demo-lifecycle")).to_be_in_viewport()
            expect(rows.nth(3)).to_have_class("is-target")
            assert page.locator("#recent-jobs [aria-current]").count() == 1 and page.locator("#recent-jobs .is-target").count() == 1
            page.go_back()
            expect(page).to_have_url(base + "/demo#j-0004")
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0004")
            fresh = watched(browser.new_page(viewport={"width": 1440, "height": 900}))
            fresh.goto(base + "/demo#j-0002")
            expect(fact(fresh.locator("#job-summary"), "Route")).to_have_text("Alleen audit")
            expect(fresh.locator("#job-status")).to_have_text("Opdracht j-0002: Afgerond.")
            expect(fresh.locator("#recent-jobs [aria-current]")).to_have_text("j-0002")
            settled()
            fresh.goto("about:blank")
            fresh.goto(base + "/demo#j-9999")
            expect(fresh.locator("#job-status")).to_have_text("Opdracht j-9999 is in deze sessie niet (meer) bekend.")
            expect(fresh.locator("#job-steps .tag")).to_have_count(0)
            fresh.close()
            settled(404)
            print("PASS recent jobs: newest first, choosing one by keyboard shows its lifecycle and moves focus to that "
                  "heading; /demo#j-0002 opens that job; an unknown handle says so in Dutch", flush=True)  # fmt: skip

            # ── Submission errors: each code its own Dutch sentence, the form stays usable ──
            problem = page.locator("#form-problem")
            expect(problem).to_be_hidden()
            expect(problem).to_have_attribute("role", "alert")

            def refusal(text):
                send(page)
                expect(problem).to_have_text(text)
                expect(problem).to_be_visible()
                expect(button).to_be_enabled()
                expect(button).to_be_focused()

            fake.capacity = 0
            refusal(SUBMIT_TEXT["queue_full"])
            fake.capacity, fake.accepting = 8, False
            refusal(SUBMIT_TEXT["not_accepting"])
            expect(page.locator("#live-mode")).to_contain_text("Neemt nu geen nieuwe opdrachten aan")
            fake.accepting = True
            def answering(reply, code):
                return lambda route: route.fulfill(status=reply, content_type="application/json", body=json.dumps(refused(code)))

            for code, reply in (("invalid_request", 400), ("cross_origin_refused", 403)):
                page.route("**/api/live/v1/jobs", answering(reply, code))
                refusal(SUBMIT_TEXT[code])
                page.unroute("**/api/live/v1/jobs")
            page.route("**/api/live/v1/jobs", lambda route: route.abort())
            refusal(SUBMIT_TEXT["network"])
            page.unroute("**/api/live/v1/jobs")
            assert len(fake.order) == 4, "no refused submission created a job"
            settled(429, 503, 400, 403, 0)

            # ── Backend failure while a job runs: a Dutch notice, then recovery without a reload ──
            alert = page.locator("#live-problem")
            expect(alert).to_be_hidden()
            expect(alert).to_have_attribute("role", "alert")
            choose(page, tier="interactief", **{"class": "openbaar"})
            fake.hold = ("execution", "done")
            send(page)
            expect(problem).to_be_hidden()
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0005")
            expect(step(page, "execution").locator(".tag")).to_have_text("Bezig")
            fake.failing = True
            expect(alert).to_be_visible()
            expect(alert).to_have_text("De live demonstratie is nu niet bereikbaar. De pagina probeert het vanzelf opnieuw; "
                                       "wat hieronder staat kan verouderd zijn.")  # fmt: skip
            refusal(SUBMIT_TEXT["backend"])
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0005")
            expect(page.locator("#job-steps .tag")).to_have_text(["Gereed", "Gereed", "Gereed", "Bezig"] + ["Wacht"] * 5)
            expect(rows).to_have_count(5)
            fake.failing, fake.hold = False, None
            expect(alert).to_be_hidden()
            expect(shown_status(page)).to_have_text("Afgerond")
            send(page)
            expect(problem).to_be_hidden()
            expect(fact(page.locator("#job-summary"), "Opdracht")).to_have_text("j-0006")
            expect(shown_status(page)).to_have_text("Afgerond")
            expect(rows.locator("th")).to_have_text(["j-0006", "j-0005", "j-0004", "j-0003", "j-0002", "j-0001"])
            assert not leaked(page.content().encode())
            settled(502)
            print("PASS errors: queue_full, not_accepting, invalid_request, cross_origin_refused, a failing backend and a "
                  "lost connection each show their Dutch sentence and leave the button usable; while the backend fails "
                  "the page keeps what it had under a Dutch notice, and continues by itself when it recovers", flush=True)  # fmt: skip

            # ── Reduced motion ─────────────────────────────────────────────────────────────
            calm = watched(browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce").new_page())
            calm.goto(base + "/demo")
            expect(calm.locator("#job-organisation option")).to_have_count(4)
            fake.hold = ("execution", "done")
            send(calm)
            expect(step(calm, "execution").locator(".tag")).to_have_text("Bezig")
            assert calm.evaluate("getComputedStyle(document.querySelector('#job-steps .is-active .tag'), '::before').animationName") == "none"
            assert calm.evaluate("getComputedStyle(document.querySelector('.button')).transitionDuration") == "0s"
            fake.hold = None
            expect(shown_status(calm)).to_have_text("Afgerond")
            calm.context.close()
            settled()
            print("PASS prefers-reduced-motion: the active step's pulse and the transitions are off", flush=True)

            # ── axe-core and narrow screens, idle and with jobs in every final state ───────
            fake.accepting = False
            scan = watched(browser.new_context(viewport={"width": 1440, "height": 900}, bypass_csp=True).new_page())
            passes, scans = 0, 0

            def lifecycle_of(state):
                return lambda: expect(shown_status(scan)).to_have_text(state)

            def refused_form():
                expect(scan.locator("#job-organisation option")).to_have_count(4)
                send(scan)
                expect(scan.locator("#form-problem")).to_be_visible()

            views = (
                ("demo without a chosen job", "/demo", lambda: expect(scan.locator("#recent-jobs tbody tr")).to_have_count(7)),
                ("demo with a completed market job", "/demo#j-0001", lifecycle_of("Afgerond")),
                ("demo with a completed audit-only job", "/demo#j-0002", lifecycle_of("Afgerond")),
                ("demo with a refused job", "/demo#j-0003", lifecycle_of("Geweigerd")),
                ("demo with a refused submission", "/demo", refused_form),
                ("explorer", "/verkenner", lambda: expect(scan.locator("#audit-1")).to_be_attached()),
                ("explorer with an opened block", f"/verkenner#market-{bid}", lambda: expect(scan.locator(f"#market-{bid}-detail")).to_be_visible()),
            )  # fmt: skip
            for width, height in ((1440, 900), (390, 844)):
                scan.set_viewport_size({"width": width, "height": height})
                for label, path, ready in views:
                    scan.goto("about:blank")
                    scan.goto(base + path)
                    ready()
                    expect(scan.locator("#live-as-of time")).to_be_visible()
                    scan.wait_for_timeout(300)  # the button's colour transition from disabled has ended
                    no_overflow(scan)
                    passes += axe_scan(scan, f"{label} at {width}px")
                    scans += 1
            scan.set_viewport_size({"width": 320, "height": 700})
            for label, path, ready in views:
                scan.goto("about:blank")
                scan.goto(base + path)
                ready()
                no_overflow(scan)
            wide = sum(scan.locator(".table-wrap").evaluate_all("els => els.map(e => e.scrollWidth > e.clientWidth)"))
            assert wide == 2 and scan.locator('.table-wrap:not([role="region"][tabindex="0"][aria-label])').count() == 0
            scan.context.close()
            fake.accepting = True
            page.goto("about:blank")  # stop polling before this server goes away
            settled(503)
            print(f"PASS axe-core WCAG 2.0/2.1/2.2 A+AA and best-practice rules: 0 violations in {scans} scans of {len(views)} "
                  f"states of /demo and /verkenner at 1440px and 390px ({passes} rule passes); no horizontal page overflow at "
                  "390px and 320px, where the block tables scroll inside their own keyboard-focusable region", flush=True)  # fmt: skip

        # ── Planted content: keys outside the contract and markup in a value ───────────────
        planted = FakeLive(step_s=0.05, plant=True)
        with viewer(live=planted) as base:
            probe = watched(browser.new_page(viewport={"width": 1440, "height": 900}))
            bodies = {}

            def tap(route):
                try:
                    response = route.fetch()
                    bodies.setdefault(urlsplit(route.request.url).path, []).append(response.body())
                    route.fulfill(response=response)
                except PlaywrightError:
                    pass  # a poll that was still under way when the page navigated on

            probe.route("**/*", tap)
            probe.goto(base + "/demo")
            expect(probe.locator("#job-organisation option")).to_have_count(4)
            send(probe)
            expect(shown_status(probe)).to_have_text("Afgerond")
            expect(fact(step(probe, "routing"), "Bestemming")).to_have_text(MARKUP)
            expect(probe.locator("#job-steps dt")).to_have_count(33)
            expect(fact(probe.locator("#live-credits"), "gemeenten")).to_be_visible()
            assert probe.locator("#live-credits dt").count() == 5, "a balance under a name that is not a name is not shown"
            demo_html = probe.content().encode()
            height = planted.jobs["j-0001"]["steps"]["reservation"]["ledger"]["height"]
            probe.goto(base + f"/verkenner#market-{height}")
            opened(probe, f"market-{height}", "marktgrootboek", height)
            probe.locator('button.block-toggle[aria-expanded="false"]').evaluate_all("els => els.forEach(e => e.click())")
            expect(probe.locator('button.block-toggle[aria-expanded="false"]')).to_have_count(0)
            expect(probe.locator(".tx-list li")).to_have_count(sum(
                len(block["transactions"]) for blocks in planted.chains.values() for block in blocks))  # fmt: skip
            for label, html in (("/demo", demo_html), ("/verkenner", probe.content().encode())):
                assert not leaked(html), (label, leaked(html))
            assert probe.locator("img:not(.brand-logo), iframe, [onerror], main script, [style]").count() == 0
            expected = {"/demo", "/verkenner", "/live.js", "/style.css", "/api/live/v1/state", "/api/live/v1/explorer",
                        "/api/live/v1/jobs", "/api/live/v1/jobs/j-0001"}  # fmt: skip
            assert expected <= set(bodies), sorted(expected - set(bodies))
            for path, received in bodies.items():
                assert received and not any(leaked(body) for body in received), path
            for path in sorted(expected - {"/api/live/v1/jobs"}) + ["/api/config", "/"]:
                assert not leaked(call(base, path)[2]), path
            for raw in (planted.state(), planted.job("j-0001"), planted.explorer()):
                assert leaked(json.dumps(raw).encode()), "the fake plants no marker"
            probe.close()
            settled()
            print(f"PASS planted content: keys outside the contract in facts, fields, steps, blocks, state and the submit "
                  f"answer are in no DOM and in none of {sum(map(len, bodies.values()))} bodies the browser received on "
                  f"{len(bodies)} paths; markup in a known value is shown as text and no dialog opened", flush=True)  # fmt: skip

        # ── /verkenner: both ledgers, keyboard expansion, refresh, deep links ──────────────
        ledger = FakeLive(step_s=0, market_blocks=29)
        with viewer(live=ledger) as base:
            page.goto(base + "/verkenner")
            expect(page.locator("#audit-1")).to_be_attached()
            expect(page).to_have_title("Verkenner | NEDcompute")
            expect(page.get_by_role("heading", level=1)).to_have_text("Verkenner")
            expect(page.locator("main h2")).to_have_text(["Marktgrootboek", "Auditgrootboek"])
            nav = page.get_by_role("navigation", name="Hoofdnavigatie")
            expect(nav.get_by_role("link")).to_have_text(LIVE_NAV)
            expect(nav.get_by_role("link", name="Verkenner", exact=True)).to_have_attribute("aria-current", "page")
            expect(page.locator(".read-only")).to_have_text("Live demonstratie")
            expect(page.locator("body")).not_to_contain_text("Alleen lezen")
            for text in ("twee besloten grootboeken", "ten minste 3 van de 4 validatoren", "transacties per opdracht voor de open dataklassen",
                         "alleen commitments en bewijzen", "Vertrouwelijke opdrachten staan hier niet afzonderlijk.",
                         "krijgt geen eigen transactie op een grootboek"):  # fmt: skip
                expect(page.locator(".page-head")).to_contain_text(re.compile(r"\s+".join(map(re.escape, text.split()))))
            for name, title, count in (("market", "marktgrootboek", 29), ("audit", "auditgrootboek", 7)):
                chain = digest("chain-" + name)
                details = page.locator(f"#{name}-facts")
                for label, value in {"Profiel": f"onegov-{name}/v1", "Keten-ID (ingekort)": chain[:12] + "…" + chain[-6:],
                                     "Blokhoogte": str(count), "Validatoren": "4: gemeenten, ministerie, provincie, uitvoering",
                                     "Quorum": "3 van 4 handtekeningen per blok",
                                     "Handtekeningen": "Stemmen van validatoren: Ed25519 + ML-DSA-65 (hybride) · Transacties: "
                                     + ("Ed25519 + ML-DSA-65 (hybride)" if name == "audit" else "Ed25519 (klassiek)"),
                                     }.items():  # fmt: skip
                    expect(fact(details, label)).to_have_text(value)
                blocks = page.get_by_role("region", name=f"Blokken van het {title}, nieuwste eerst")
                expect(blocks.get_by_role("columnheader")).to_have_text(
                    ["Hoogte", "Tijd", "Transacties", "Ondertekenaars", "Transactiewortel", "Toestandscommitment"])
                assert blocks.locator("tbody > tr:not(.block-detail)").evaluate_all("els => els.map(e => e.id)") == [
                    f"{name}-{height}" for height in range(count, 0, -1)]  # fmt: skip
                expect(blocks.locator("tr.block-detail:visible")).to_have_count(0)
            offers, tx_root, state_root = ledger.chains["market"][1], digest("market-tx-2", 96), digest("market-state-2")
            expect(page.locator("#market-2").get_by_role("cell")).to_have_text([
                local_time(offers["time_ms"]), "3", "4 van 4: gemeenten, ministerie, provincie, uitvoering",
                tx_root[:12] + "…" + tx_root[-6:], state_root[:12] + "…" + state_root[-6:]])  # fmt: skip
            expect(page.locator("#market-5").get_by_role("cell").nth(2)).to_have_text("3 van 4: ministerie, uitvoering, provincie")
            assert page.locator("[title]").count() == 0 and page.locator("img:not(.brand-logo), style, [style]").count() == 0

            # Keyboard only: skip link, the chain-id disclosure, the table region, the first block.
            page.keyboard.press("Tab")
            page.keyboard.press("Enter")
            page.wait_for_function("document.activeElement.id === 'main'")
            page.keyboard.press("Tab")
            assert page.evaluate("document.activeElement.textContent") == "Volledige keten-ID tonen"
            page.keyboard.press("Enter")
            expect(page.locator("#market-facts details code")).to_be_visible()
            expect(page.locator("#market-facts details code")).to_have_text(digest("chain-market"))
            page.keyboard.press("Tab")
            assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Blokken van het marktgrootboek, nieuwste eerst"
            page.keyboard.press("Tab")
            newest = page.locator("#market-29").get_by_role("button")
            expect(newest).to_be_focused()
            expect(newest).to_have_accessible_name("Blok 29, details")
            assert newest.evaluate("e => getComputedStyle(e).outlineStyle") == "solid"
            expect(newest).to_have_attribute("aria-controls", "market-29-detail")
            page.keyboard.press("Enter")
            expect(newest).to_have_attribute("aria-expanded", "true")
            expect(page.locator("#market-29-detail")).to_be_visible()
            expect(page.locator("#market-29-detail")).to_contain_text("Dit blok bevat geen transacties.")
            for label, value in {"Blokhash": digest("market-29"), "Voorgaand blok": digest("market-28"),
                                 "Transactiewortel": digest("market-tx-29", 96), "Toestandscommitment": digest("market-state-29")}.items():  # fmt: skip
                expect(fact(page.locator("#market-29-detail"), label)).to_have_text(value)
            page.keyboard.press("Space")
            expect(newest).to_have_attribute("aria-expanded", "false")
            expect(page.locator("#market-29-detail")).to_be_hidden()
            page.keyboard.press("Enter")
            expect(page.locator("#market-29-detail")).to_be_visible()
            kinds = {"market-1": ["Delegatie"] * 2, "market-2": ["Capaciteitsaanbod"] * 3, "market-9": ["Bestuursbesluit"],
                     "audit-2": ["Bronattestatie"], "audit-3": ["Batchbewijs"], "audit-7": ["Vrijgave totalen"]}  # fmt: skip
            for key, labels in kinds.items():
                toggle = page.locator(f"#{key}").get_by_role("button")
                toggle.focus()
                page.keyboard.press("Enter")
                expect(page.locator(f"#{key}-detail .tx-list .tag")).to_have_text(labels)
            first = page.locator("#market-2-detail .tx-list li").first
            expect(first.locator("strong")).to_have_text("Transactie 0")
            for label, value in {"Indiener": "worker-ministerie", "Grootte": "448 bytes", "Locatie": "uvo-rc1",
                                 "Capaciteit": "12000", "Prijs": "21"}.items():  # fmt: skip
                expect(fact(first, label)).to_have_text(value)
            proof = page.locator("#audit-3-detail .tx-list li")
            for label, value in {"Organisatie (stroom)": "gemeenten", "Epoch": "0", "Circuit": CIRCUIT, "Bewijsgrootte (bytes)": "244",
                                 "Broninterval onvolledig": "Nee", "Wortel": digest("root-3"),
                                 "Batchcommitment": "1" + "0123456789" * 7}.items():  # fmt: skip
                expect(fact(proof, label)).to_have_text(value)
            assert proof.locator("dt").count() == 9, "indiener, grootte and seven labelled fields"
            settled()
            print("PASS /verkenner: two ledgers with profile, shortened chain id, height, validators and quorum; block tables "
                  "newest first with row ids; blocks open and close with Enter and Space; transactions show Dutch kinds, "
                  "actor, size and labelled fields; long values are wrapped text, no title attribute", flush=True)  # fmt: skip

            # A refresh adds new blocks and drops the oldest, and leaves what the reader opened and focused.
            newest.focus()
            page.evaluate("() => { window.kept = [document.activeElement, document.getElementById('market-29'), document.getElementById('audit-7')]; }")
            reads = ledger.calls.count("explorer")
            assert submit(base) == (202, {"handle": "j-0001"})
            ledger.finish()
            expect(page.locator("#market-32")).to_be_attached()
            expect(page.locator("#audit-8")).to_be_attached()
            expect(fact(page.locator("#market-facts"), "Blokhoogte")).to_have_text("32")
            while ledger.calls.count("explorer") < reads + 3:
                page.wait_for_timeout(200)
            market = page.get_by_role("region", name="Blokken van het marktgrootboek, nieuwste eerst")
            assert market.locator("tbody > tr:not(.block-detail)").evaluate_all("els => els.map(e => e.id)") == [
                f"market-{height}" for height in range(32, 2, -1)], "thirty newest blocks; 2 and 1 left the window"  # fmt: skip
            assert page.evaluate("""() => document.activeElement === window.kept[0] && document.getElementById('market-29') === window.kept[1]
                && document.getElementById('audit-7') === window.kept[2] && document.querySelector('#market-facts details').open""")
            for key in ("market-29", "market-9", "audit-2", "audit-3", "audit-7"):
                expect(page.locator(f"#{key}").get_by_role("button")).to_have_attribute("aria-expanded", "true")
                expect(page.locator(f"#{key}-detail")).to_be_visible()
            expect(page.locator("#market-32").get_by_role("button")).to_have_attribute("aria-expanded", "false")
            expect(page.locator('button.block-toggle[aria-expanded="true"]')).to_have_count(5)

            # Deep links: in the same page, on a fresh load, to a block that is not there (yet).
            page.goto(base + "/verkenner#audit-7")
            opened(page, "audit-7", "auditgrootboek", 7)
            page.evaluate("location.hash = '#market-30'")
            detail = opened(page, "market-30", "marktgrootboek", 30)
            expect(detail.locator(".tag")).to_have_text(["Bod/reservering"])
            fresh = watched(browser.new_page(viewport={"width": 1440, "height": 900}))
            fresh.goto(base + "/verkenner#audit-7")
            detail = opened(fresh, "audit-7", "auditgrootboek", 7)
            expect(detail.locator(".tag")).to_have_text(["Vrijgave totalen"])
            fresh.evaluate("location.hash = '#market-1'")
            expect(fresh.locator("#explorer-target")).to_have_text(
                "Blok 1 van het marktgrootboek staat niet (meer) tussen de blokken die deze verkenner toont.")
            fresh.evaluate("location.hash = '#market-34'")
            expect(fresh.locator("#explorer-target")).to_have_text(
                "Blok 34 van het marktgrootboek is nog niet vastgelegd. De pagina toont het zodra het er is.")
            expect(fresh.locator("tr.is-target")).to_have_attribute("id", "audit-7")
            assert submit(base, {**VALID, "class": "openbaar"})[0] == 202  # blocks 33, 34 and 35
            ledger.finish()
            opened(fresh, "market-34", "marktgrootboek", 34)
            ledger.failing = True
            expect(fresh.locator("#live-problem")).to_contain_text("De live demonstratie is nu niet bereikbaar")
            expect(fresh.locator("#market-34-detail")).to_be_visible()
            ledger.failing = False
            expect(fresh.locator("#live-problem")).to_be_hidden()
            fresh.close()
            page.goto("about:blank")
            settled(502)
            print("PASS explorer refresh and deep links: new blocks appear on top and the oldest leave, while five opened "
                  "blocks, the chain-id disclosure and the keyboard focus stay as they were (same DOM nodes); #audit-7 works "
                  "in place and on a fresh load; a block outside the window or not yet certified is explained, and opens "
                  "once it exists; a failing backend shows the Dutch notice and recovers", flush=True)  # fmt: skip

        # ── The base pages follow the same capability-driven navigation ────────────────────
        with viewer(live=fake) as base:
            page.goto(base + "/")
            nav = page.get_by_role("navigation", name="Hoofdnavigatie")
            expect(nav.get_by_role("link")).to_have_text(LIVE_NAV)
            expect(page.locator("#portal-profile")).to_have_text("Profiel: Live demonstratie")
            for name, ledger_name in (("market", "marktgrootboek"), ("audit", "auditgrootboek")):
                card = page.locator(f"#module-{name}")
                expect(card.locator(".module-status")).to_have_text("Draait in deze live sessie")
                expect(card).to_contain_text(f"Het {ledger_name} draait in deze live sessie.")
                expect(card).not_to_contain_text("iet gestart")
                expect(card.get_by_role("link")).to_have_text(["Live demo openen", "Verkenner openen"])
                assert card.get_by_role("link").evaluate_all("els => els.map(e => e.getAttribute('href'))") == ["/demo", "/verkenner"]
            for title, host in (("Verrekening", "#market-settlement"), ("Veiligheid", "#audit-integration")):
                nav.get_by_role("link", name=title, exact=True).click()
                expect(page.locator(host + " .module-status")).to_have_text("Draait in deze live sessie")
                expect(page.locator(host)).not_to_contain_text("iet gestart")
                expect(page.locator(host).get_by_role("link")).to_have_text(["Live demo openen", "Verkenner openen"])
            nav.get_by_role("link", name="Verkenner", exact=True).click()
            expect(page).to_have_url(base + "/verkenner")
            expect(page.get_by_role("heading", level=1)).to_have_text("Verkenner")
            page.get_by_role("navigation", name="Hoofdnavigatie").get_by_role("link", name="Overzicht", exact=True).click()
            expect(page).to_have_url(base + "/")
            page.locator("#module-market").get_by_role("link", name="Live demo openen").click()
            expect(page).to_have_url(base + "/demo")
            expect(page.get_by_role("heading", level=1)).to_have_text("Live demo")
            page.goto("about:blank")
        with viewer(live=fake, market=copy.deepcopy(MARKET), audit=copy.deepcopy(AUDIT)) as base:
            page.goto(base + "/")
            nav = page.get_by_role("navigation", name="Hoofdnavigatie")
            expect(nav.get_by_role("link")).to_have_text(BASE_NAV[:-1] + ["Computemarkt", "Audit & privacy", "Live demo", "Verkenner"] + BASE_NAV[-1:])
            expect(page.locator("#portal-profile")).to_have_text("Profiel: Live demonstratie")
            for name in ("market", "audit"):
                expect(page.locator(f"#{name}-status")).to_have_text("Vastgelegde mockrun")
                expect(page.locator(f"#module-{name}").get_by_role("link")).to_have_count(1)
        for sources, profile in (({}, "Profiel: Gatewayfederatie"), ({"market": copy.deepcopy(MARKET)}, "Profiel: Computemarkt")):
            with viewer(**sources) as base:
                page.goto(base + "/")
                expect(page.locator("#portal-profile")).to_have_text(profile)
                nav = page.get_by_role("navigation", name="Hoofdnavigatie")
                expect(nav.get_by_role("link")).to_have_text(BASE_NAV[:-1] + (["Computemarkt"] if sources else []) + BASE_NAV[-1:])
                expect(page.locator('.navigation a[data-capability="live"]')).to_be_hidden()
                expect(page.locator('.navigation a[data-capability="explorer"]')).to_be_hidden()
                expect(page.locator("#audit-status")).to_have_text("Niet gestart in deze sessie")
                expect(page.locator("#module-audit")).to_contain_text("Audit & privacy is een afzonderlijk profiel en is hier niet gestart.")
                expect(page.locator("#module-audit").get_by_role("link")).to_have_count(0)
        settled()
        print("PASS base pages: with the live capability the navigation shows 'Live demo' and 'Verkenner' and the overview, "
              "settlement and security pages say both ledgers run in this live session, with links to the two pages; "
              "recorded summaries keep their own cards; without the live capability links and wording are as before", flush=True)  # fmt: skip
        browser.close()


if __name__ == "__main__":
    contract_checks()
    http_checks()
    browser_checks()
    print("ALL LIVE VIEW CHECKS PASSED (synthetic fake backend only; no ledger, prover, gateway or provider involved)")
