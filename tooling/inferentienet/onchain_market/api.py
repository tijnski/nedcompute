"""A bounded loopback ingress for authorized synthetic inference requests."""

from __future__ import annotations

import hmac
from contextlib import contextmanager
from http.server import HTTPServer
from threading import Thread

from ..httpjson import JSONHandler
from .protocol import MarketRejected, read_json, require

PATH = "/v1/chat/completions"
MAX_BODY = 24_000
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@contextmanager
def gateway_endpoint(submit, token):
    """Expose one authenticated gateway context on a loopback-only single-request server."""

    class Handler(JSONHandler):
        server_version = "OneGovMarket/1"
        timeout = 5

        def _read_body(self):
            require(not self.headers.get("Transfer-Encoding"), "unsupported_transfer_encoding")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                require(0 < length <= MAX_BODY, "invalid_body_length")
                raw = self.rfile.read(length)
                require(len(raw) == length, "incomplete_body")
                return read_json(raw.decode("utf-8"))
            except ValueError:
                raise MarketRejected("invalid_request_json") from None

        def route(self, method, path, query, body, headers):
            if headers.get("Host") not in {f"127.0.0.1:{self.server.server_port}"}:
                return 403, {"error": {"code": "invalid_host"}}, HEADERS
            if method != "POST" or path != PATH or query:
                return 404, {"error": {"code": "unknown_endpoint"}}, HEADERS
            auth = headers.get("Authorization", "")
            if not auth.isascii() or not hmac.compare_digest(auth, "Bearer " + token):
                return 403, {"error": {"code": "unauthorized"}}, HEADERS
            if "X-Origin-Org" in headers or "X-Target-Site" in headers:
                return 400, {"error": {"code": "routing_override_forbidden"}}, HEADERS
            try:
                status, result = submit(body, headers)
            except MarketRejected as error:
                reason = str(error)
                status = (
                    409
                    if reason == "duplicate_job"
                    else 403
                    if reason in {"tier_forbidden", "invalid_classification", "actor_revoked"}
                    else 503
                    if reason in {"execution_not_confirmed", "quorum_unavailable"}
                    else 400
                )
                return status, {"error": {"code": reason}}, HEADERS
            except (TypeError, ValueError):
                return 400, {"error": {"code": "invalid_request"}}, HEADERS
            return status, result, HEADERS

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{PATH}"
        finally:
            server.shutdown()
            thread.join()
