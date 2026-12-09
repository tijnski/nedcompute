"""TLS 1.3 with a single allowed KEX group, mTLS and mandatory ALPN."""

from __future__ import annotations

import hashlib
import http.client
import json
import ssl
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from ..httpjson import JSONHandler
from ..post_quantum.signing import HYBRID_V1, Rejected, _unique_pairs
from .registry import require

GROUP = "X25519MLKEM768"
MAX_BODY = 128_000


def context(cert, key, ca, *, server):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    if not hasattr(ctx, "set_groups") or not hasattr(ssl.SSLSocket, "group"):
        raise RuntimeError("secure runtime requires Python SSL group controls (Python 3.15+)")
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
    ctx.set_groups(GROUP)
    ctx.set_alpn_protocols([HYBRID_V1])
    ctx.options |= ssl.OP_NO_TICKET
    if server:
        ctx.num_tickets = 0
    # The registry pins the exact leaf to the expected organization.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=str(ca))
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    return ctx


def peer_fingerprint(conn):
    require(
        conn.version() == "TLSv1.3"
        and (conn.group() or "").lower() == GROUP.lower()
        and conn.selected_alpn_protocol() == HYBRID_V1
        and not conn.session_reused,
        "transport_profile_mismatch",
    )
    peer = conn.getpeercert(binary_form=True)
    require(peer is not None, "missing_peer_certificate")
    return hashlib.sha256(peer).hexdigest()


def is_peer_url(url):
    p = urlsplit(url)
    return (
        p.scheme == "https"
        and p.hostname == "127.0.0.1"
        and p.port is not None
        and not (p.username or p.password or p.path or p.query or p.fragment)
    )


def peer_post(url, path, packet, tls_context, check_peer, timeout):
    require(is_peer_url(url), "secure_peer_url_required")
    p = urlsplit(url)
    conn = http.client.HTTPSConnection(p.hostname, p.port, context=tls_context, timeout=timeout)
    try:
        conn.connect()
        fingerprint = peer_fingerprint(conn.sock)
        check_peer(fingerprint)
        conn.request("POST", path, json.dumps(packet, allow_nan=False), {"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read(MAX_BODY + 1)
        require(len(raw) <= MAX_BODY and not 300 <= response.status < 400, "invalid_peer_response")
        return response.status, json.loads(raw), fingerprint
    except http.client.HTTPException:
        raise Rejected("invalid_peer_response") from None
    finally:
        conn.close()


class PeerServer(ThreadingHTTPServer):
    def __init__(self, runtime, ctx, port=0):
        self.runtime, self.ctx = runtime, ctx
        super().__init__(("127.0.0.1", port), PeerHandler)

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(5)
            conn = self.ctx.wrap_socket(request, server_side=True)
        except OSError:
            request.close()
            return
        with conn:
            super().process_request_thread(conn, client_address)

    def handle_error(self, request, client_address):
        # Tracebacks and untrusted request paths are outside the evidence contract.
        pass


class PeerHandler(JSONHandler):
    def _read_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        require(0 < length <= MAX_BODY, "invalid_peer_body_size")
        raw = self.rfile.read(length)
        require(len(raw) == length, "incomplete_peer_body")
        return json.loads(raw, object_pairs_hook=_unique_pairs)

    def _dispatch(self, method):
        try:
            require(method == "POST", "peer_post_required")
            fingerprint = peer_fingerprint(self.connection)
            origin = self.server.runtime.registry.organization(fingerprint)
            status, response = self.server.runtime.peer_ingress(
                self.path, origin, fingerprint, self._read_body()
            )
        except (ValueError, KeyError, TypeError, RecursionError):
            status, response = 403, {"error": "security_rejected"}
        except OSError:
            return
        self.send_json(status, response)
