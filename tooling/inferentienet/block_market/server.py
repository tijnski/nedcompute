"""Loopback HTTP surface for the block-driven profile."""

import json
import time
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit

from ..httpjson import JSONHandler
from ..onchain_market.protocol import MarketRejected, read_json, require

CHAT = "/v1/chat/completions"
JOBS = "/v1/market/jobs"
TERMINAL = {"SETTLED", "EXPIRED", "CANCELLED", "REJECTED", "REFUNDED", "DISPUTED", "UNKNOWN"}
SECURITY = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
}


def error(code):
    if code in {
        "unauthorized",
        "tier_forbidden",
        "classification_forbidden",
        "actor_revoked",
        "routing_override_forbidden",
    }:
        status = 403
    elif code == "job_not_found":
        status = 404
    elif code == "idempotency_conflict":
        status = 409
    elif code in {"sequencer_queue_full", "storage_unavailable"}:
        status = 503
    else:
        status = 400
    return status, {"error": {"message": code, "type": code, "code": code}}, SECURITY


@contextmanager
def endpoint(service, assets, *, port=0):
    class Handler(JSONHandler):
        server_version = "OneGovMarket/2"
        timeout = 5

        def _dispatch(self, method):
            path = urlsplit(self.path)
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                self.send_json(403, error("unauthorized")[1], SECURITY)
                return
            if method == "GET" and not path.query and path.path in assets:
                kind, data = assets[path.path]
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                for key, value in SECURITY.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)
                return
            try:
                require(not path.query, "unsupported_query")
                profile = service.authenticate(self.headers)
                body = None
                if method == "POST":
                    require(not self.headers.get("Transfer-Encoding"), "unsupported_transfer_encoding")
                    size = int(self.headers.get("Content-Length", 0))
                    require(1 <= size <= 24_000, "invalid_body_length")
                    raw = self.rfile.read(size)
                    require(len(raw) == size, "invalid_body_length")
                    body = read_json(raw.decode("utf-8"))
                status, payload, headers = self.route_market(method, path.path, profile, body)
            except MarketRejected as exc:
                status, payload, headers = error(str(exc))
            except (TypeError, ValueError, UnicodeError, json.JSONDecodeError):
                status, payload, headers = error("invalid_request")
            self.send_json(status, payload, headers)

        def route_market(self, method, path, profile, body):
            if method == "GET" and path == "/v1/market/summary":
                return 200, service.summary(profile), SECURITY
            if method == "GET" and path.startswith(JOBS + "/"):
                return 200, service.status(profile, path.removeprefix(JOBS + "/"), completion=True), SECURITY
            if method == "POST" and path == "/v1/market/quote":
                return 200, service.quote(profile, body, self.headers), SECURITY
            if method == "POST" and path in {CHAT, JOBS}:
                handle = service.submit(profile, body, self.headers)
                headers = {**SECURITY, "Location": JOBS + "/" + handle}
                if path == CHAT and self.headers.get("Prefer") != "respond-async":
                    end = time.monotonic() + 20
                    with service.seq.changed:
                        while time.monotonic() < end:
                            result = service.status(profile, handle, completion=True)
                            if "completion" in result:
                                response_headers = {
                                    **headers,
                                    "X-Market-Job": handle,
                                    "X-Market-Receipt": result["receipt"],
                                }
                                return 200, result["completion"], response_headers
                            if result["state"] in TERMINAL:
                                return 409, {"error": {"code": result["state"], "job": result}}, headers
                            service.seq.changed.wait(min(0.25, max(0, end - time.monotonic())))
                return 202, service.status(profile, handle), headers
            return 404, {"error": {"code": "unknown_endpoint"}}, SECURITY

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
