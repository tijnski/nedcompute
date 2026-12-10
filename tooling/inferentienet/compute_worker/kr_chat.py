"""Private, bounded OpenAI-compatible live demo gateway with certified reservations."""

from __future__ import annotations

import argparse
import fcntl
import hmac
import http.client
import json
import os
import secrets
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..onchain_market.chain import Network, clock_ms
from ..onchain_market.demo import Operator
from ..onchain_market.market import HOLDING
from ..onchain_market.protocol import digest, read_json, require, world_commitment
from ..providers.backends import BackendRequest
from ..secure_runtime.cluster import load_signer, read_private, write_private
from .kr_chat_node import ChatClient
from .kr_chat_protocol import (
    AUTO_MODEL,
    CONSENT,
    IDEMPOTENCY,
    INPUT_LIMIT,
    MODELS,
    OUTPUT_LIMIT,
    chat_world,
    prompt_commitment,
    validate_messages,
)
from .kr_demo import SITES
from .node_client import await_receipt_clock
from .node_protocol import ORIGIN
from .profile import atomic_json, key_data, load_keys

MAX_REQUEST_BYTES = 16 * 1024
MAX_JOBS = 20  # Includes deferred or unresolved attempts. Persistent across restart.
BUDGET = 500
ACTORS = ("kr-chat-department", "kr-chat-team", "kr-chat-employee")


class ChatError(ValueError):
    def __init__(self, status, code, job=None):
        self.status, self.code, self.job = status, code, job


def reject(condition, status, code):
    if not condition:
        raise ChatError(status, code)


def parse_request(body, consent, idempotency):
    reject(consent == CONSENT, 403, "explicit_kr_demo_consent_required")
    reject(type(idempotency) is str and IDEMPOTENCY.fullmatch(idempotency), 400, "idempotency_key_required")
    reject(
        type(body) is dict
        and not set(body) - {"model", "messages", "max_tokens", "stream", "stream_options"},
        400,
        "unsupported_request",
    )
    model = body.get("model", AUTO_MODEL)
    reject(type(model) is str and model in MODELS, 404, "model_not_available")
    stream = body.get("stream", False)
    options = body.get("stream_options", {})
    reject(
        type(stream) is bool
        and type(options) is dict
        and not set(options) - {"include_usage"}
        and type(options.get("include_usage", False)) is bool
        and (not options or stream),
        400,
        "invalid_stream_options",
    )
    messages, output = body.get("messages"), body.get("max_tokens", OUTPUT_LIMIT)
    try:
        validate_messages(messages, output)
    except (ValueError, UnicodeError, TypeError):
        raise ChatError(400, "demo_text_or_output_limit") from None
    return model, messages, output, stream, options.get("include_usage", False)


class LockedNetwork:
    """Serialize access to validator pipes, including NodeClient's snapshot reads."""

    def __init__(self, network):
        self.network = network
        self.world, self.genesis = network.world, network.genesis
        self.lock = threading.RLock()

    def state(self):
        with self.lock:
            return self.network.state()

    def finalize(self, *args, **kwargs):
        with self.lock:
            return self.network.finalize(*args, **kwargs)

    def certified_state(self):
        with self.lock:
            return self.network.certified_state()


class LiveChat:
    def __init__(self, network, keys, nodes, secret):
        self.net, self.nodes, self.secret = network, nodes, secret
        self.op = Operator(network, keys)
        self.slots = threading.BoundedSemaphore(len(nodes))

    def status(self):
        state = self.net.state()
        active = {j.get("site") for j in state["jobs"].values() if j["state"] in HOLDING}
        workers = []
        for site, node in self.nodes.items():
            inventory = node.inventory()
            now = clock_ms()
            offer = state["offers"].get(site)
            fresh = (
                inventory.get("online") is True
                and type(inventory.get("expires_ms")) is int
                and inventory["expires_ms"] > now
            )
            workers.append(
                {
                    "id": site,
                    "model": node.model,
                    "jurisdiction": "KR",
                    "online": fresh,
                    "available_slots": int(
                        fresh and inventory.get("available_slots") == 1 and site not in active
                    ),
                    "signed_offer_active": bool(offer and offer["start"] <= now < offer["expires"]),
                }
            )
        return {
            "profile": "kr-chat-v1",
            "scope": "non-government opt-in demo",
            "workers": workers,
            "jobs_recorded": len(state["jobs"]),
            "job_limit": MAX_JOBS,
            "settled": sum(j["state"] == "SETTLED" for j in state["jobs"].values()),
        }

    def recover(self):
        # Recover completed journals only. Never redispatch an unresolved job.
        with self.net.lock:
            self.net.finalize([])
            for job in self.net.state()["jobs"].values():
                if job["state"] == "DISPATCHED":
                    try:
                        self.settle(job)
                    except (OSError, ValueError, KeyError, http.client.HTTPException):
                        pass

    def maintain(self, stop):
        while not stop.is_set():
            try:
                with self.net.lock:
                    if len(self.net.state()["jobs"]) < MAX_JOBS:
                        self.offers(AUTO_MODEL)
            except (OSError, ValueError, KeyError, http.client.HTTPException):
                # On-demand requests still revalidate; no stale offer is trusted.
                pass
            stop.wait(8)

    def settle(self, job):
        with self.net.lock:
            tx = self.nodes[job["site"]].sign_transaction("settle", job["job"])
            await_receipt_clock(tx["payload"]["wire"], 2000)
            self.net.finalize([tx])
            result = self.net.state()["jobs"][job["job"]]
            require(result["state"] == "SETTLED", "settlement_failed")
            return result

    def offers(self, model):
        # Called under the chain lock. No stale or unobserved provider can be selected.
        active = {j.get("site") for j in self.net.state()["jobs"].values() if j["state"] in HOLDING}
        selected = MODELS[model]
        candidates = []
        for site, node in self.nodes.items():
            if site in active or (selected and selected != site):
                continue
            try:
                inv = node.signed_inventory()
                if not inv["online"] or inv["available_slots"] != 1 or inv["expires_ms"] <= clock_ms():
                    continue
                tx = node.sign_transaction("offer")
            except (OSError, ValueError, KeyError, http.client.HTTPException):
                continue
            self.net.finalize([tx])
            candidates.append(site)
        if not candidates:
            return []
        offers = self.net.state()["offers"]
        delay = (max(offers[site]["start"] for site in candidates) - clock_ms()) / 1000
        require(delay <= 2, "worker_clock_skew")
        if delay > 0:
            time.sleep(delay + 0.02)
        now = clock_ms()
        return sorted(site for site in candidates if offers[site]["start"] <= now < offers[site]["expires"])

    def submit(self, model, messages, output, idempotency):
        # Deterministic identity for every admitted request; no plaintext or idempotency key on-chain.
        job_id = str(
            uuid.UUID(bytes=hmac.digest(self.secret, idempotency.encode("ascii"), "sha256")[:16], version=4)
        )
        if not self.slots.acquire(blocking=False):
            raise ChatError(429, "all_demo_slots_busy")
        try:
            salt = secrets.token_hex(32)
            with self.net.lock:
                state = self.net.state()
                reject(job_id not in state["jobs"], 409, "idempotency_already_admitted")
                reject(len(state["jobs"]) < MAX_JOBS, 429, "demo_job_budget_exhausted")
                candidates = self.offers(model)
                reject(bool(candidates), 503, "no_live_eligible_worker")
                self.op.send(
                    ACTORS[-1],
                    "bid",
                    {
                        "job": job_id,
                        "class": "openbaar",
                        "tier": "interactief",
                        "task": "chat",
                        "input": INPUT_LIMIT,
                        "output": output,
                        "max_price": 100,
                        "policy": state["policy"],
                        "expires": clock_ms() + 45000,
                        "prompt_commitment": prompt_commitment(salt, job_id, messages, output),
                        "provider_candidates": candidates,
                    },
                )
                job = self.net.state()["jobs"][job_id]
                if job["state"] != "RESERVED":
                    raise ChatError(503, "market_did_not_reserve", job_id)
                try:
                    self.op.send(ACTORS[-1], "dispatch", {"job": job_id})
                except (OSError, ValueError):
                    # Only cancel if we can prove dispatch did not finalize.
                    if self.net.state()["jobs"][job_id]["state"] == "RESERVED":
                        self.op.send(ACTORS[-1], "cancel", {"job": job_id})
                    raise ChatError(503, "dispatch_failed", job_id) from None
                job = self.net.state()["jobs"][job_id]
                require(job["state"] == "DISPATCHED", "dispatch_not_certified")
            node = self.nodes[job["site"]]
            # Do not keep the controller lock during remote inference. Another GPU can run.
            try:
                result = node.execution({**job, "private_salt": salt}, lambda _: None).generate(
                    BackendRequest(job_id, job_id, ORIGIN, job["site"], job["model_id"], messages, output), 35
                )
                require(result.state == "completed", "execution_not_completed")
                settled = self.settle(job)
                require(
                    settled["receipt"]["native_receipt"] == result.measurements["node_result_commitment"],
                    "settlement_receipt_mismatch",
                )
            except (OSError, ValueError, KeyError, http.client.HTTPException):
                # The durable dispatch and worker journal are retained for settlement recovery.
                raise ChatError(503, "execution_or_settlement_unresolved_no_retry", job_id) from None
            return {
                "id": "chatcmpl-" + job_id,
                "object": "chat.completion",
                "created": int(time.time()),
                "model": node.model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": result.content},
                        "finish_reason": result.finish_reason,
                    }
                ],
                "usage": {
                    "prompt_tokens": result.input_tokens_actual,
                    "completion_tokens": result.output_tokens_actual,
                    "total_tokens": result.input_tokens_actual + result.output_tokens_actual,
                },
                "nedcompute": {
                    "job": job_id,
                    "provider": node.site,
                    "jurisdiction": "KR",
                    "state": "SETTLED",
                    "credits": settled["cost"],
                    "chain": digest(self.net.genesis),
                    "receipt_verified": True,
                },
            }
        finally:
            self.slots.release()


@contextmanager
def open_market(directory, ports=(22446, 22447)):
    require(
        directory.is_dir() and not directory.is_symlink() and not directory.stat().st_mode & 0o077,
        "private_market_required",
    )
    with (directory / "chat.lock").open("a") as lockfile:
        fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        idem_path = directory / "chat-idempotency.key"
        if not idem_path.exists():
            write_private(idem_path, secrets.token_bytes(32))
        secret = read_private(idem_path)
        require(len(secret) == 32, "invalid_idempotency_secret")
        world = chat_world()
        genesis = read_json((directory / "genesis.json").read_bytes())
        require(genesis["world"] == world_commitment(world), "wrong_chat_genesis")
        cfg = read_json(read_private(directory / "private.json"))
        keys = load_keys(cfg["keys"])
        rows = read_json((directory / "enrollments.json").read_bytes())
        authority = load_signer(directory / "authority", ORIGIN)
        actor_path = directory / "chat-actors.json"
        if not actor_path.exists():
            atomic_json(actor_path, key_data({name: Ed25519PrivateKey.generate() for name in ACTORS}))
        actor_keys = load_keys(read_json(read_private(actor_path)))
        keys.update(actor_keys)
        with Network(directory, world, genesis, load_keys(cfg["validators"])) as network:
            net = LockedNetwork(network)
            op = Operator(net, keys)
            parent = "admin-" + ORIGIN
            for actor in ACTORS:
                row = net.state()["actors"].get(actor)
                key = actor_keys[actor]
                if row is None:
                    op.enroll(parent, actor, BUDGET, ["interactief"], key=key)
                else:
                    require(
                        row["key"] == key.public_key().public_bytes_raw().hex(), "chat_actor_key_mismatch"
                    )
                parent = actor
            nodes = {
                site: ChatClient(site, f"http://127.0.0.1:{port}", rows[site], receipt_wait_ms=2000)
                for site, port in zip(SITES, ports, strict=True)
            }
            for node in nodes.values():
                node.bind(net, authority)
            chat = LiveChat(net, keys, nodes, secret)
            chat.recover()
            yield chat


def stream_frames(response, include_usage):
    # Buffer until settlement has finalized; never emit success for an unsettled job.
    base = {key: response[key] for key in ("id", "created", "model")}
    base["object"] = "chat.completion.chunk"
    option = {"usage": None} if include_usage else {}
    choice = {"index": 0, "finish_reason": None}
    yield {**base, **option, "choices": [{**choice, "delta": {"role": "assistant"}}]}
    yield {
        **base,
        **option,
        "choices": [{**choice, "delta": {"content": response["choices"][0]["message"]["content"]}}],
    }
    yield {
        **base,
        **option,
        "choices": [{**choice, "delta": {}, "finish_reason": response["choices"][0]["finish_reason"]}],
        "nedcompute": response["nedcompute"],
    }
    if include_usage:
        yield {**base, "choices": [], "usage": response["usage"]}


def handler(chat, credential, origin):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def json(self, status, body):
            raw = json.dumps(body, ensure_ascii=True, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def access(self):
            supplied = self.headers.get("Authorization", "")
            reject(
                len(supplied) <= 512 and hmac.compare_digest(supplied, "Bearer " + credential),
                401,
                "demo_access_required",
            )
            request_origin = self.headers.get("Origin")
            reject(request_origin is None or request_origin == origin, 403, "origin_denied")

        def do_GET(self):
            try:
                if self.path in ("/chat/kr", "/chat/kr/"):
                    html = Path(__file__).with_name("kr_chat_ui.html").read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header(
                        "Content-Security-Policy",
                        "default-src 'none'; script-src 'unsafe-inline'; "
                        "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
                    )
                    self.send_header("Content-Length", str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)
                    return
                self.access()
                if self.path in ("/v1/models", "/chat/kr/v1/models"):
                    self.json(
                        200,
                        {
                            "object": "list",
                            "data": [
                                {
                                    "id": name,
                                    "object": "model",
                                    "created": 0,
                                    "owned_by": "NEDcompute KR demo",
                                }
                                for name in MODELS
                            ],
                        },
                    )
                elif self.path in ("/status", "/chat/kr/status"):
                    self.json(200, chat.status())
                else:
                    raise ChatError(404, "not_found")
            except ChatError as e:
                self.json(e.status, {"error": {"code": e.code, "message": e.code}})

        def do_POST(self):
            self.connection.settimeout(8)
            try:
                self.access()
                reject(
                    self.path in ("/v1/chat/completions", "/chat/kr/v1/chat/completions"), 404, "not_found"
                )
                reject(
                    not self.headers.get("Transfer-Encoding")
                    and len(self.headers.get_all("Content-Length", [])) == 1,
                    400,
                    "invalid_body",
                )
                length = int(self.headers["Content-Length"])
                reject(0 < length <= MAX_REQUEST_BYTES, 413, "body_limit")
                raw = self.rfile.read(length)
                reject(credential.encode("ascii") not in raw, 400, "credential_in_request")
                body = read_json(raw)
                parsed = parse_request(
                    body, self.headers.get("X-NEDcompute-Demo-Consent"), self.headers.get("Idempotency-Key")
                )
                model, messages, output, stream, include_usage = parsed
                response = chat.submit(model, messages, output, self.headers["Idempotency-Key"])
            except ChatError as e:
                self.json(e.status, {"error": {"code": e.code, "message": e.code, "job": e.job}})
                return
            except (OSError, ValueError, TypeError, KeyError, RecursionError, http.client.HTTPException):
                self.json(
                    400,
                    {
                        "error": {
                            "code": "invalid_or_unavailable_request",
                            "message": "Request invalid or unavailable. Do not retry blindly.",
                        }
                    },
                )
                return
            if stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                for frame in stream_frames(response, include_usage):
                    self.wfile.write(b"data: " + json.dumps(frame).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
            else:
                self.json(200, response)

    return Handler


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--key-file", required=True, type=Path)
    parser.add_argument("--port", type=int, default=22445)
    parser.add_argument("--origin", default="http://127.0.0.1:22445")
    parser.add_argument("--serve-seconds", type=int, default=1800)
    args = parser.parse_args()
    require(1 <= args.serve_seconds <= 7200, "bounded_demo_lease_required")
    credential = read_private(args.key_file).decode("ascii").strip()
    require(len(credential) >= 32 and credential.isalnum(), "private_demo_key_required")
    with open_market(args.state) as chat:
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler(chat, credential, args.origin)) as http:
            http.daemon_threads = False
            print(f"KR live demo at http://127.0.0.1:{http.server_port}/chat/kr/", flush=True)
            stop = threading.Event()
            maintenance = threading.Thread(target=chat.maintain, args=(stop,), daemon=True)
            timer = threading.Timer(args.serve_seconds, http.shutdown)
            maintenance.start()
            timer.start()
            try:
                http.serve_forever()
            finally:
                timer.cancel()
                stop.set()
                maintenance.join()


if __name__ == "__main__":
    main()
