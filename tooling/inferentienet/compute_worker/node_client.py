"""Controller client holding only public worker keys and the controller signer."""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic, sleep

from ..onchain_market.chain import clock_ms
from ..onchain_market.protocol import digest, fields, read_json, require, verify
from ..onchain_market.state import verify_settlement
from ..providers.backends import BackendResult
from ..secure_runtime.registry import nonce
from .adapters import LocalHTTP, lines
from .gateway import MESSAGES, OUTPUT
from .node_protocol import (
    STATE_TTL_MS,
    accept,
    command_claim,
    metered_usage,
    node_audience,
    observation_digest,
    public_key,
    signed,
)
from .worker import MODE


def await_receipt_clock(wire, max_wait_ms=0):
    # The receipt is still subject to the original signature and time checks.
    # A bounded wait accommodates remote clock lead without accepting future receipts.
    if max_wait_ms:
        issued = read_json(wire)["issued_at"]
        require(type(issued) is int, "invalid_receipt_time")
        ahead = issued * 1000 - clock_ms()
        require(ahead <= max_wait_ms, "receipt_clock_skew")
        if ahead > 0:
            sleep(ahead / 1000 + 0.02)


class NodeClient:
    def __init__(self, site, url, enrollment, *, receipt_wait_ms=0):
        require(type(receipt_wait_ms) is int and 0 <= receipt_wait_ms <= 2000, "invalid_receipt_wait")
        self.receipt_wait_ms = receipt_wait_ms
        fields(enrollment, "site key receipt_key worker_registration")
        require(enrollment["site"] == site, "worker_enrollment_site_mismatch")
        self.site = site
        self.http = LocalHTTP(url)
        self.enrollment = enrollment
        self.registration = enrollment["worker_registration"]
        self.model = self.registration["model"]
        self.runtime_name = self.registration["runtime"]

    def bind(self, network, authority):
        self.network, self.authority = network, authority
        self.genesis = network.genesis
        self.actor_name = f"provider-{self.site}"
        self.actor = self.genesis["actors"][self.actor_name]
        self.public = public_key(self.actor["org"], self.actor["receipt_key"])
        self.audience = node_audience(digest(self.genesis), self.site)

    def signed_inventory(self):
        challenge = nonce()
        packet = self.http.read("/status", payload={"challenge": challenge}, decode=read_json)
        payload = accept(packet["wire"], self.public, "capacity_announcement", self.audience, challenge)
        inventory = packet["inventory"]
        require(
            payload == {"inventory": observation_digest(inventory)}
            and inventory["worker_id"] == self.site
            and inventory["model"] == self.model
            and inventory["model_digest"] == self.registration["model_digest"],
            "worker_inventory_mismatch",
        )
        return inventory

    def inventory(self):
        from http.client import HTTPException

        try:
            return self.signed_inventory()
        except (OSError, ValueError, KeyError, TypeError, HTTPException):
            # SecureGateway signs this wrapper too. This fallback is explicitly
            # marked unverifiable and never qualifies for a market offer.
            return {
                "worker_id": self.site,
                "model": self.model,
                "runtime": self.runtime_name,
                "online": False,
                "available_slots": 0,
                "observed_ms": None,
            }

    def command(self, action, job):
        snapshot = self.network.certified_state()
        certificate = snapshot["certificate"]
        if action != "execute" and (
            certificate is None or clock_ms() - certificate["header"]["time_ms"] > STATE_TTL_MS // 2
        ):
            self.network.finalize([])
            snapshot = self.network.certified_state()
        challenge = nonce()
        return {
            "job": job,
            "snapshot": snapshot,
            "challenge": challenge,
            "wire": signed(
                self.authority,
                "inference_request",
                self.audience,
                challenge,
                command_claim(action, job, snapshot),
            ),
        }

    def sign_transaction(self, action, job=None):
        tx = self.http.read("/" + action, payload=self.command(action, job), decode=read_json)
        fields(tx, "actor nonce kind payload signature")
        require(tx["actor"] == self.actor_name and tx["kind"] == action, "worker_transaction_mismatch")
        verify(
            self.actor["key"],
            "transaction",
            digest(self.genesis),
            {key: value for key, value in tx.items() if key != "signature"},
            tx["signature"],
        )
        return tx

    def execution(self, grant, emit):
        return RemoteExecution(self, grant, emit)

    def execution_packet(self, grant, request):
        require(
            request.messages == MESSAGES and request.max_output_tokens == OUTPUT, "worker_request_mismatch"
        )
        return self.command("execute", grant["job"])


@dataclass
class RemoteExecution:
    node: NodeClient
    grant: dict
    emit: object
    execution_mode = MODE

    def generate(self, request, timeout_s):
        node, grant = self.node, self.grant
        require(
            request.request_id == request.attempt_id == grant["job"]
            and request.provider_id == node.site
            and request.model_id == grant["model_id"]
            and request.origin_org == grant["org"]
            and request.max_output_tokens == grant["output"],
            "worker_request_mismatch",
        )
        started = monotonic()
        parts = []
        final = None
        with node.http.open("/execute", node.execution_packet(grant, request), timeout=timeout_s) as response:
            for raw in lines(response, started + timeout_s):
                packet = read_json(raw)
                require(final is None, "unexpected_worker_frame")
                if "delta" in packet:
                    fields(packet, "delta")
                    require(type(packet["delta"]) is str, "invalid_fragment")
                    parts.append(packet["delta"])
                    self.emit(packet["delta"])
                else:
                    fields(packet, "report receipt")
                    final = packet
        require(final is not None, "worker_result_unavailable")
        text = "".join(parts)
        report, receipt = final["report"], final["receipt"]
        fields(report, "input output finish_reason measurements")
        usage = metered_usage(node.network.world, grant, report, text)
        require(receipt == {**usage, "wire": receipt["wire"]}, "worker_result_mismatch")
        await_receipt_clock(receipt["wire"], node.receipt_wait_ms)
        verify_settlement(node.actor, digest(node.genesis), grant, usage, receipt["wire"], clock_ms())
        return BackendResult(
            request.request_id,
            request.attempt_id,
            request.provider_id,
            request.model_id,
            MODE,
            "completed",
            "completed",
            content=text,
            input_tokens_actual=report["input"],
            output_tokens_actual=report["output"],
            usage_source="provider_reported",
            finish_reason=report["finish_reason"],
            elapsed_s=monotonic() - started,
            measurements={
                **report["measurements"],
                "node_result_commitment": usage["native_receipt"],
                "node_receipt_key_id": node.public.key_id,
            },
        )
