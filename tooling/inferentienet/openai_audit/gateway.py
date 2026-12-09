"""Authenticated loopback gateway; policy, routing and proof intake reuse the secure runtime."""

from __future__ import annotations

import hmac
import sqlite3
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..post_quantum.signing import Rejected
from ..router import Request, hard_exclusions
from .audit import CURRENT, MandatorySink, content_commitment
from .protocol import AUTO, CLIENT_ID, MAX_BODY, APIError, pack, prepare, unpack

ERROR_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    409: "conflict_error",
    413: "invalid_request_error",
    429: "rate_limit_error",
    502: "api_error",
    503: "api_error",
    504: "api_error",
}


class Gateway:
    def __init__(self, identity, runtime, runtime_state, audit, *, parallel=4, per_minute=60, timeout_s=30):
        sink = runtime.registry.audit_sink
        if (
            not isinstance(sink, MandatorySink)
            or runtime.gw.org != identity.org
            or identity.org != audit.org
            or sink.intakes[identity.org].vault is not audit.vault
            or runtime.live is not None
        ):
            raise ValueError("mandatory_mock_profile_required")
        self.identity, self.runtime, self.runtime_state = identity, runtime, runtime_state
        self.audit, self.sink, self.org = audit, sink, identity.org
        self.clearing = self.replicas = None
        self.timeout_s = timeout_s
        self.parallel = threading.BoundedSemaphore(parallel)
        self.rate_lock = threading.Lock()
        self.minute, self.rate, self.per_minute = None, Counter(), per_minute

    def models(self, grant, *, classification=None, tier=None, task=None, estimate=1, output=1):
        world = self.runtime.gw.world
        network = world.network
        classifications = (classification,) if classification else grant.classifications
        tiers = (tier,) if tier else grant.tiers
        tasks = (task,) if task else tuple(set(grant.purposes.values()))
        models = set()
        for site in network.sites.values():
            if site.owner is None or (
                site.owner != self.org
                and site.owner not in self.runtime.gw.peers
                or site.owner == self.org
                and site.id not in self.runtime.local
            ):
                continue
            relation = network.relation(self.org, site)
            for name in site.models:
                model = network.models[name]
                # The inherited explicit-model selector passes a class to route().
                # Only expose IDs that resolve unambiguously to that exact class member.
                if (
                    model.model_class == "embedding"
                    or sum(item.model_class == model.model_class for item in network.models.values()) != 1
                ):
                    continue
                if any(
                    not hard_exclusions(
                        Request(self.org, t, dc, k, estimate, output, model_class=model.model_class),
                        site,
                        relation,
                        world,
                    )
                    for dc in classifications
                    for t in tiers
                    for k in tasks
                ):
                    models.add(name)
        return sorted(models)

    def rate_limit(self, principal):
        with self.rate_lock:
            minute = int(time.monotonic() // 60)
            if self.minute != minute:
                self.minute = minute
                self.rate.clear()
            if self.rate[principal] >= self.per_minute:
                raise APIError(429, "rate_limit_exceeded")
            self.rate[principal] += 1

    def chat(self, grant, principal, idempotency, body, credential):
        if "inference" not in grant.roles:
            raise APIError(403, "inference_not_allowed")
        if idempotency is not None and not CLIENT_ID.fullmatch(idempotency):
            raise APIError(400, "invalid_idempotency_key")
        value, raw = body
        work = prepare(value, raw, grant, principal, self.identity, self.runtime.policy_version)
        # HTTP credentials are never forwarded or staged. Also reject an accidentally
        # duplicated caller bearer in the supplied JSON, including escaped characters.
        if len(credential) >= 16 and credential.encode() in pack(value):
            raise APIError(400, "transport_credential_in_request")

        model = work.original["model"]
        if model != AUTO and model not in self.models(
            grant,
            classification=work.context["data_classification"],
            tier=work.context["priority"],
            task=work.task,
            output=work.body["max_tokens"],
        ):
            raise APIError(404, "model_not_available", "model")
        replay = (
            self.identity.tag("idempotency-v1", grant.application, principal, idempotency)
            if idempotency
            else None
        )
        self.rate_limit(principal)
        if not self.parallel.acquire(blocking=False):
            raise APIError(429, "concurrency_limit")
        try:
            if replay and (row := self.sink.lookup(self.org, replay, replay=True)):
                original, _ = self.sink.open(row, "request")
                if not hmac.compare_digest(pack(original["original_request"]), pack(value)):
                    raise APIError(409, "idempotency_conflict")
                original_context = original["context"]
                fields = (
                    "department_id",
                    "cost_center",
                    "data_classification",
                    "purpose",
                    "priority",
                    "legal_basis_reference",
                    "retention_seconds",
                )
                if (
                    original["effective_task"] != work.task
                    or original["routing_policy_version"] != work.policy_version
                    or any(original_context[field] != work.context[field] for field in fields)
                ):
                    raise APIError(409, "idempotency_policy_changed")
                if row["state"] != "completed" or not row["signed"]:
                    raise APIError(409, "idempotency_already_admitted")
                return row["attempt"], self.sink.open(row, "result")[0]

            return self.execute(work, replay)
        except (OSError, sqlite3.Error, Rejected, ValueError) as exc:
            if isinstance(exc, APIError):
                raise
            raise APIError(503, "audit_unavailable") from None
        finally:
            self.parallel.release()

    def execute(self, work, replay):
        uid = work.request_id
        dc, tier = work.context["data_classification"], work.context["priority"]
        token = self.runtime_state.workload_token(self.org, dc, critical=tier == "kritiek")
        headers = {
            "Authorization": "Bearer " + token,
            "X-Request-Id": uid,
            "X-Attempt-Id": uid,
            "X-Data-Class": dc,
            "X-Tier": tier,
            "X-Task": work.task,
            "X-Deadline": str(time.time() + self.timeout_s),
        }
        active = CURRENT.set((work, replay))
        try:
            status, data, _ = self.runtime.chat(work.body, headers)
        finally:
            CURRENT.reset(active)
            with self.runtime.gw.lock:
                # The legacy origin cache includes a response body. The replayable copy for
                # this profile is exclusively the encrypted, expiring audit record.
                self.runtime.outgoing.pop(uid, None)
                self.runtime.logical_requests.pop(uid, None)
                decision = self.runtime.gw.decisions.get(uid, {})
        row = self.sink.lookup(self.org, uid)
        if not row:
            if status in {400, 409, 429}:
                raise APIError(status, data.get("reason_code", "inference_unavailable"))
            raise APIError(503, "audit_intake_unavailable")
        if row["state"] == "pending":
            self.sink.interrupted(row)
            row = self.sink.lookup(self.org, uid)
        route = {key: decision[key] for key in ("outcome", "site", "model", "steps") if key in decision}
        self.sink.finalize(row, self.runtime, route=route)
        if status != 200 or row["state"] != "completed":
            code = data.get("reason_code", "inference_unavailable")
            error_status = 504 if code == "deadline_expired" else status
            raise APIError(
                error_status if error_status in ERROR_TYPES else 503, code, receipt_id="rec_" + uid
            )
        return uid, self.sink.open(row, "result")[0]

    def _receipt(self, receipt_id, grant, principal):
        try:
            uid = receipt_id.removeprefix("rec_")
            if receipt_id != "rec_" + str(uuid.UUID(uid)):
                raise ValueError()
        except ValueError:
            raise APIError(404, "receipt_unavailable") from None
        sid = self.sink.lookup(self.org, uid)
        if not sid or sid["state"] == "pending":
            raise APIError(404, "receipt_unavailable")
        owner = hmac.compare_digest(
            sid["owner_tag"], self.identity.tag("receipt-owner-v1", grant.application, principal)
        )
        scope = hmac.compare_digest(
            sid["scope_tag"], self.identity.tag("receipt-scope-v1", grant.department, grant.application)
        )
        auditor = scope and "receipt_auditor" in grant.roles
        disclosure = self.identity.disclosure(grant, receipt_id, sid["classification"]) if scope else None
        if not (owner or auditor or disclosure):
            raise APIError(404, "receipt_unavailable")
        return sid, disclosure

    def receipt(self, receipt_id, grant, principal, *, content=False):
        try:
            row, disclosure = self._receipt(receipt_id, grant, principal)
            if content and not disclosure:
                raise APIError(404, "receipt_unavailable")
            wire = self.sink.finalize(row, self.runtime)
            events = self.audit.service.detail(row["attempt"])
            if not content:
                return {"receipt": wire, "network": self.runtime.registry.network, "audit": events}

            # Commit a scoped access event before any plaintext leaves the organisation vault.
            now = self.audit.intake.clock()
            event = self.audit.vault.put(
                "access",
                pack(
                    {
                        "principal": principal,
                        "organisation_id": self.org,
                        "receipt_id": receipt_id,
                        "purpose": disclosure.purpose,
                        "basis": disclosure.basis,
                        "approval_references": disclosure.approvals,
                        "scope": ["request", "result"],
                        "at": now,
                    }
                ),
                group=row["grp"],
                aad={"part": "access"},
                source_deadline=row["deadline"],
            )
            if event.state != "retained":
                raise APIError(503, "access_log_unavailable")
            source, input_hash = self.sink.open(row, "request")
            result, output_hash = self.sink.open(row, "result")
            return {
                "request": source,
                "result": result,
                "receipt": wire,
                "commitment": content_commitment(input_hash, output_hash),
            }
        except APIError:
            raise
        except ValueError:
            raise APIError(404, "receipt_unavailable") from None

    def credits(self, grant):
        if not {"organisation_admin", "finops"}.intersection(grant.roles):
            raise APIError(403, "credits_not_allowed")
        if self.clearing is None:
            raise APIError(404, "credit_clearing_unavailable")
        return {"organisation_id": self.org, **self.clearing.view()}

    def status(self, grant):
        if not set(grant.roles) & {
            "organisation_admin",
            "finops",
            "security_officer",
            "dpo",
        }:
            raise APIError(403, "status_not_allowed")
        with self.sink.registry._transaction() as db:
            stats = dict(
                db.execute(
                    "SELECT state, COUNT(*) FROM mvia_jobs WHERE org=? AND deadline>? GROUP BY state",
                    (self.org, self.audit.intake.clock()),
                )
            )
        state = self.audit.service.status()
        return {
            "source": "secure_mock",
            "organisation_id": self.org,
            "active_and_retained": stats,
            "audit": state,
            "financial_settlement": "audit_cohort" if self.clearing else "unavailable",
            **({"credit_settlement": self.clearing.view()} if self.clearing else {}),
            **({"validator_replica": self.replicas.status} if self.replicas else {}),
        }


def handler(gateway):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(10)
            super().setup()

        def log_message(self, fmt, *args):
            pass

        def send_json(self, status, value, headers=None):
            data = pack(value)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def read_body(self):
            lengths = self.headers.get_all("Content-Length") or []
            if self.headers.get_all("Transfer-Encoding") or len(lengths) != 1:
                raise APIError(400, "content_length_required")
            if not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 8:
                raise APIError(400, "invalid_content_length")
            size = int(lengths[0])
            if not 0 < size <= MAX_BODY:
                raise APIError(413, "request_size_limit")
            if self.headers.get_content_type() != "application/json":
                raise APIError(400, "json_required")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise APIError(400, "incomplete_request")
            return unpack(raw), raw

        def reply_completion(self, attempt, result):
            headers = {
                "x-request-id": attempt,
                "x-nedcompute-receipt": "rec_" + attempt,
                "x-nedcompute-provenance": "secure_mock",
            }
            if not result["terminated_sse"]:
                self.send_json(200, result["response"], headers)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            # All frames were encrypted and committed before the native receipt was accepted.
            for chunk in result["sse"]:
                self.wfile.write(b"data: " + pack(chunk) + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")

        def route(self):
            hosts = self.headers.get_all("Host") or []
            allowed = {f"{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")}
            if len(hosts) != 1 or hosts[0].lower() not in allowed:
                raise APIError(403, "loopback_host_required")
            auth = self.headers.get_all("Authorization") or []
            identity = gateway.identity.authenticate(auth[0]) if len(auth) == 1 else None
            if not identity:
                raise APIError(401, "invalid_api_key")
            grant, issuer = identity
            principal = gateway.identity.principal(grant, issuer)
            if self.command == "GET" and self.path == "/v1/models":
                models = gateway.models(grant) if "inference" in grant.roles else []
                self.send_json(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {
                                "object": "model",
                                "id": model,
                                "created": 0,
                                "owned_by": "nedcompute",
                                "nedcompute": {
                                    "modalities": ["text"],
                                    "streaming": "buffered",
                                    "provenance": "secure_mock",
                                    "tools": False,
                                    "structured_outputs": False,
                                },
                            }
                            for model in ([AUTO, *models] if models else [])
                        ],
                    },
                )
            elif self.command == "POST" and self.path == "/v1/chat/completions":
                keys = self.headers.get_all("Idempotency-Key") or []
                if len(keys) > 1:
                    raise APIError(400, "invalid_idempotency_key")
                result = gateway.chat(
                    grant, principal, keys[0] if keys else None, self.read_body(), auth[0][7:]
                )
                self.reply_completion(*result)
            elif self.command == "GET" and self.path == "/v1/network/status":
                self.send_json(200, gateway.status(grant))
            elif self.command == "GET" and self.path == "/v1/network/credits":
                self.send_json(200, gateway.credits(grant))
            elif self.path.startswith("/v1/network/receipts/"):
                parts = self.path.removeprefix("/v1/network/receipts/").split("/")
                if self.command == "GET" and len(parts) == 1:
                    self.send_json(200, gateway.receipt(parts[0], grant, principal))
                elif self.command == "POST" and parts[1:] == ["content"] and self.read_body()[0] == {}:
                    self.send_json(200, gateway.receipt(parts[0], grant, principal, content=True))
                else:
                    raise APIError(404, "endpoint_not_found")
            else:
                raise APIError(404, "endpoint_not_found")

        def send_response(self, code, message=None):
            self.response_started = True
            return super().send_response(code, message)

        def run_request(self):
            self.response_started = False
            try:
                self.route()
            except APIError as exc:
                self.send_json(
                    exc.status,
                    {
                        "error": {
                            "message": exc.code.replace("_", " "),
                            "type": ERROR_TYPES[exc.status],
                            "code": exc.code,
                            "param": exc.param,
                        }
                    },
                    {"x-request-id": exc.receipt_id[4:], "x-nedcompute-receipt": exc.receipt_id}
                    if exc.receipt_id
                    else None,
                )
            except (OSError, sqlite3.Error, ValueError):
                # Socket failures after output starts may only terminate the connection.
                self.close_connection = True
                if not self.response_started:
                    self.send_json(
                        503,
                        {
                            "error": {
                                "message": "gateway unavailable",
                                "type": "api_error",
                                "code": "gateway_unavailable",
                                "param": None,
                            }
                        },
                    )

        do_GET = do_POST = run_request

    return Handler


class Server(ThreadingHTTPServer):
    def __init__(self, port, gateway):
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(("127.0.0.1", port), handler(gateway))

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        # BaseServer prints traceback by default, potentially including request data.
        pass


@contextmanager
def serve(gateway, port=0):
    with Server(port, gateway) as server:
        server.daemon_threads = False
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()
