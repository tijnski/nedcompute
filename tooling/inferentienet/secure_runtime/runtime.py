"""Gateway enforcement over the existing admission and provider runtime."""

from __future__ import annotations

import hmac
import secrets
import sqlite3
import time

from ..post_quantum.signing import Rejected, _decode
from ..providers.gateway_runtime import StrictGateway, error
from .registry import digest, nonce, require, uuid_id
from .tls import GROUP, is_peer_url, peer_post

CAPACITY = "/federation/v1/status"
INFERENCE = "/federation/v1/chat/completions"
REQUEST_HEADERS = {
    "X-Origin-Org",
    "X-Target-Site",
    "X-Data-Class",
    "X-Tier",
    "X-Task",
    "X-Request-Id",
    "X-Attempt-Id",
    "X-Deadline",
}


class SecureGateway(StrictGateway):
    legacy_peer_status = False
    return_cached_attempt = False

    def __init__(self, *args, registry, signer, fingerprint, tls_context, workload_grants, **kwargs):
        self.registry, self.signer = registry, signer
        self.key_id, self.fingerprint = signer.public_key.key_id, fingerprint
        self.tls_context = tls_context
        self.workload_grants = workload_grants
        super().__init__(*args, **kwargs)
        self.registry.current(self.gw.org, fingerprint, self.key_id)

    loopback = staticmethod(is_peer_url)

    def signed(self, kind, recipient, exchange, payload):
        now = int(time.time())
        return self.signer.sign(
            kind=kind,
            audience=self.registry.audience(recipient, exchange),
            message_id=exchange,
            sequence=0,
            issued_at=now,
            expires_at=now + 90,
            payload=payload,
        ).decode("ascii")

    def exchange(self, org, url, path, packet, timeout):
        self.registry.current(self.gw.org, self.fingerprint, self.key_id)
        return peer_post(
            url,
            path,
            packet,
            self.tls_context,
            lambda fingerprint: self.registry.current(org, fingerprint),
            timeout,
        )

    def capacity_claim(self, exchange, data):
        return {"challenge": exchange, "policy": self.policy_version, "status_digest": digest(data)}

    def peer_status(self, org, url):
        exchange = nonce()
        query = {"policy": self.policy_version}
        status, response, fingerprint = self.exchange(
            org,
            url,
            CAPACITY,
            {"wire": self.signed("capacity_query", org, exchange, query)},
            self.gw.timeout,
        )
        require(status == 200 and type(response) is dict, "capacity_query_rejected")
        data = response["data"]
        with self.registry._transaction() as db:
            self.registry._active(db, self.gw.org, key_id=self.key_id)
            self.registry.accept_message(
                db,
                response["wire"].encode("ascii"),
                "capacity_announcement",
                org,
                self.gw.org,
                exchange,
                fingerprint,
                self.capacity_claim(exchange, data),
            )
        return status, data, {}

    @staticmethod
    def workload(headers):
        return {
            "classification": headers["X-Data-Class"],
            "tier": headers["X-Tier"],
            "task": headers["X-Task"],
        }

    def binding(self, origin, executor, job, attempt, site, model, execution_mode, request_digest, workload):
        return {
            "origin": origin,
            "executor": executor,
            "job": uuid_id(job),
            "attempt": uuid_id(attempt),
            "policy": self.policy_version,
            "site": site,
            "model": model,
            "execution_mode": execution_mode,
            "request_digest": request_digest,
            "workload": workload,
        }

    def peer_execution_mode(self, site):
        return "mock"

    def peer_chat(self, org, url, body, headers):
        salt = secrets.token_hex(32)
        data = {"body": body, "headers": headers, "salt": salt}
        binding = self.binding(
            self.gw.org,
            org,
            headers["X-Request-Id"],
            headers["X-Attempt-Id"],
            headers["X-Target-Site"],
            body["model"],
            self.peer_execution_mode(headers["X-Target-Site"]),
            digest(data, salt),
            self.workload(headers),
        )
        attempt = binding["attempt"]
        status, response, fingerprint = self.exchange(
            org,
            url,
            INFERENCE,
            {"wire": self.signed("inference_request", org, attempt, binding), "data": data},
            40,
        )
        require(type(response) is dict, "invalid_inference_response")
        if status == 200:
            result = response["data"]
            require(
                result["state"] == "completed"
                and result["attempt_id"] == attempt
                and result["request_id"] == binding["job"]
                and result["model"] == binding["model"]
                and result["execution_mode"] == binding["execution_mode"],
                "inference_result_mismatch",
            )
            self.accept_completed(binding, response, fingerprint)
        else:
            result = response
        return status, result, {}

    def authenticate_client(self, headers):
        value = headers.get("Authorization", "")
        if not value.startswith("Bearer ") or len(value) > 1024:
            return None
        classification = headers.get("X-Data-Class")
        claim = digest(value.removeprefix("Bearer "))
        for role in ("critical", "client"):
            expected = self.workload_grants[role].get(classification)
            if expected and hmac.compare_digest(claim, expected):
                return role == "critical"
        return None

    def peer_critical_allowed(self, origin):
        # The mTLS-authenticated origin issues and checks critical grants for its own workloads.
        return origin in self.registry.orgs

    def chat(self, body, headers):
        try:
            self.registry.current(self.gw.org, self.fingerprint, self.key_id)
        except (Rejected, sqlite3.Error):
            return error(403, "security_rejected")
        return super().chat(body, headers)

    def dispatch(self, parsed, body, headers):
        classification, tier, task, _, _, _, _, job, attempt = parsed
        sink = self.registry.audit_sink
        try:
            # Content staging, if any, happens before and outside the registry transaction.
            staged = sink.stage_request(self.gw.org, parsed) if sink is not None else None
            self.registry.start_outgoing(self.gw.org, job, attempt, self.key_id,
                                         workload=(classification, tier, task), audit=staged)
        except Rejected as exc:
            if str(exc) == "duplicate_job_or_attempt":
                return error(409, "duplicate_attempt")
            if str(exc) == "insufficient_credits":
                return error(429, "insufficient_credits")
            return error(403, "security_rejected")
        response = super().dispatch(parsed, body, headers)
        state = response[1].get("state")
        if state == "rejected":
            self.registry.reject_outgoing(self.gw.org, attempt)
        elif state in {"failed", "cancelled", "unknown"}:
            self.registry.note_outcome(self.gw.org, attempt, state, response[1].get("routing"))
        return response

    def federation(self, body, headers):
        # The existing HTTP ingress serves local clients and the snapshot only.
        return error(403, "hybrid_peer_transport_required")

    def _receive_with_retention(self, parsed, origin, provider_id, model_id, rt, backend, work, eligible):
        status, response, headers = super().receive(
            parsed, origin, provider_id, model_id, rt, backend, work, eligible
        )
        if getattr(self.registry.audit_sink, "discard_receiver_payloads", False):
            timing = rt.discard_payload(parsed[-1], origin)
            if timing is not None:
                response["receiver_timing"] = timing
        return status, response, headers

    def receive(self, parsed, origin, provider_id, model_id, rt, backend, work, eligible):
        if origin != self.gw.org:
            return self._receive_with_retention(
                parsed, origin, provider_id, model_id, rt, backend, work, eligible
            )
        classification, tier, task, _, _, _, _, job, attempt = parsed
        binding = self.binding(
            origin,
            origin,
            job,
            attempt,
            provider_id,
            model_id,
            backend.execution_mode,
            digest(parsed, secrets.token_hex(32)),
            {"classification": classification, "tier": tier, "task": task},
        )
        with self.registry._transaction() as db:
            self.registry._active(db, origin, key_id=self.key_id)
            self.registry.reserve_execution(db, binding)
        status, response, headers = self._receive_with_retention(
            parsed,
            origin,
            provider_id,
            model_id,
            rt,
            backend,
            work,
            eligible,
        )
        if status == 200:
            self.accept_completed(binding, self.seal_result(binding, response), self.fingerprint)
        elif response["state"] in {"rejected", "failed", "cancelled"}:
            self.registry.finish_execution(binding, response["state"])
        return status, response, headers

    def seal_result(self, binding, response):
        salt = secrets.token_hex(32)
        payload = {**binding, "result_digest": digest(response, salt)}
        wire = self.signed("inference_receipt", binding["origin"], binding["attempt"], payload)
        self.registry.finish_execution(binding, "completed")
        return {"wire": wire, "data": response, "salt": salt}

    def accept_completed(self, binding, packet, fingerprint):
        require(
            set(packet) == {"wire", "data", "salt"}
            and isinstance(packet["salt"], str)
            and len(packet["salt"]) == 64,
            "invalid_receipt_packet",
        )
        payload = {**binding, "result_digest": digest(packet["data"], packet["salt"])}
        sink = self.registry.audit_sink
        # The result digest above binds this response to the executor's signature, so the
        # usage counters taken from it here are the ones the receipt authenticates.
        staged = sink.stage_result(binding, packet["data"]) if sink is not None else None
        return self.registry.accept_receipt(
            packet["wire"].encode("ascii"), payload, fingerprint, self.key_id, audit=staged
        )

    def peer_ingress(self, path, origin, fingerprint, packet):
        org = self.gw.org
        require(
            origin != org and type(packet) is dict and type(packet.get("wire")) is str, "invalid_peer_packet"
        )
        wire = packet["wire"].encode("ascii")
        if path == CAPACITY:
            require(set(packet) == {"wire"}, "invalid_capacity_query")
            exchange = uuid_id(_decode(wire)["message_id"])
            with self.registry._transaction() as db:
                self.registry._active(db, org, key_id=self.key_id)
                self.registry.accept_message(
                    db,
                    wire,
                    "capacity_query",
                    origin,
                    org,
                    exchange,
                    fingerprint,
                    {"policy": self.policy_version},
                )
            data = self.status()
            return 200, {
                "data": data,
                "wire": self.signed(
                    "capacity_announcement", origin, exchange, self.capacity_claim(exchange, data)
                ),
            }

        require(path == INFERENCE and set(packet) == {"wire", "data"}, "invalid_inference_endpoint")
        data = packet["data"]
        require(type(data) is dict and set(data) == {"body", "headers", "salt"}, "invalid_request_packet")
        headers, body, salt = data["headers"], data["body"], data["salt"]
        require(
            type(headers) is dict
            and set(headers) == REQUEST_HEADERS
            and all(type(value) is str for value in headers.values())
            and headers["X-Origin-Org"] == origin
            and type(body) is dict
            and type(body.get("model")) is str
            and type(salt) is str
            and len(salt) == 64,
            "invalid_request_binding",
        )
        binding = self.binding(
            origin,
            org,
            headers["X-Request-Id"],
            headers["X-Attempt-Id"],
            headers["X-Target-Site"],
            body["model"],
            self.peer_execution_mode(headers["X-Target-Site"]),
            digest(data, salt),
            self.workload(headers),
        )
        with self.registry._transaction() as db:
            self.registry._active(db, org, key_id=self.key_id)
            self.registry.accept_message(
                db,
                wire,
                "inference_request",
                origin,
                org,
                binding["attempt"],
                fingerprint,
                binding,
            )
            self.registry.reserve_execution(db, binding)
        status, response, _ = self.receive_federated(body, headers, origin, binding["site"])
        if status == 200:
            response = self.seal_result(binding, response)
        elif response["state"] in {"rejected", "failed", "cancelled"}:
            self.registry.finish_execution(binding, response["state"])
        return status, response

    def snapshot(self):
        snapshot = super().snapshot()
        with self.registry._transaction() as db:
            active = db.execute(
                """SELECT COUNT(*) FROM key_records JOIN runtime_certs USING(key_id)
                WHERE status='active' AND active_from<=?""",
                (int(time.time()),),
            ).fetchone()[0]
            accepted = db.execute("SELECT COUNT(*) FROM runtime_receipts").fetchone()[0]
            latest = db.execute("SELECT MAX(tree_size) FROM runtime_checkpoints").fetchone()[0]
        if active < len(self.registry.orgs):
            snapshot["errors"].append(
                {
                    "provider_id": None,
                    "code": "security_identity_unavailable",
                    "message": f"{active}/{len(self.registry.orgs)} active organization identities.",
                }
            )
        if accepted and (latest or 0) < accepted:
            snapshot["errors"].append(
                {
                    "provider_id": None,
                    "code": "security_audit_pending",
                    "message": f"{accepted - (latest or 0)} accepted receipts await checkpoint attestation.",
                }
            )
        # Keep the frozen snapshot contract intact. The status has zero secrets, IDs or roots.
        snapshot["errors"].append(
            {
                "provider_id": None,
                "code": "security_hybrid_profile",
                "message": f"Ed25519 + ML-DSA-65, TLS 1.3 {GROUP}. "
                f"Accepted receipts {accepted}, covered by 3-of-4 checkpoints {latest or 0}.",
            }
        )
        return snapshot
