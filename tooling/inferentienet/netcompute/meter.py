"""A meter: the small service on a GPU host that measures and signs what its engine did.

The demonstration engine alone gives real text with estimated accounting: the controller
asks a model for an answer, and the ledger settles the token estimate of the mock runtime.
A meter closes that gap for the token count and for who did the work:

* it runs on the GPU host, next to one inference engine, and holds a hybrid signing key
  (Ed25519 and ML-DSA-65) that is generated there and never leaves that host;
* it accepts one bounded chat request for one named job, passes it to its engine on
  loopback, and reads the token usage the engine reports;
* it signs a receipt that binds the job, the ledger, the model, the measured tokens and
  digests of the prompt and of the answer, and returns it with the answer.

The block-driven market settles a job on those measured tokens when the receipt verifies
against the meter key enrolled in its genesis (``block_market.state.metered``).

What this does not establish: the key attests the meter process on that host, not a piece
of hardware; the token count is what the engine reports; nothing here is a hardware
attestation or a proof of correct inference.

Only the standard library and the repository's signing module are needed, so that the
meter runs in the Python environment of the engine's host.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from ..post_quantum.signing import HybridSigner

KIND = "inference_receipt"
AUDIENCE = re.compile(r"meter/[0-9a-f]{64}\Z")
JOB = re.compile(r"[0-9a-f]{32}\Z")
ISSUER = re.compile(r"meter-[a-z0-9][a-z0-9-]{0,31}\Z")
VALID_S = 300  # the longest a signing envelope may be valid
MAX_BODY = 64 * 1024
MAX_REPLY = 256 * 1024
MAX_MESSAGES = 16
MAX_TEXT = 16_000
MAX_OUTPUT = 256
ROLES = ("system", "user", "assistant")
# What a caller may set besides model, messages and max_tokens. Nothing that streams, calls
# tools or changes what is counted.
OPTIONS = {"temperature", "top_p", "chat_template_kwargs"}


class MeterError(ValueError):
    """The request is not one this meter signs for. ``status`` is the HTTP answer."""

    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def prompt_commitment(messages):
    """What was asked. The ledger computes the same digest from the request that was bid for
    (``block_market.state.prompt_commitment``) and accepts a receipt for that request only."""
    raw = json.dumps({"messages": messages}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(b"NEDcompute/meter/prompt/v1\0" + raw.encode("ascii")).hexdigest()


def result_digest(text):
    return hashlib.sha256(b"NEDcompute/meter/result/v1\0" + text.encode("utf-8")).hexdigest()


def check(body, model):
    """The bounds of a request, enforced here whatever the caller checked."""
    if type(body) is not dict or set(body) - {"model", "messages", "max_tokens"} - OPTIONS:
        raise MeterError(400, "unsupported_request")
    if body.get("model") != model:
        raise MeterError(404, "model_not_served_by_this_meter")
    messages, limit = body.get("messages"), body.get("max_tokens")
    if type(limit) is not int or not 1 <= limit <= MAX_OUTPUT:
        raise MeterError(400, "output_bound")
    if type(messages) is not list or not 1 <= len(messages) <= MAX_MESSAGES:
        raise MeterError(400, "invalid_messages")
    size = 0
    for message in messages:
        if (
            type(message) is not dict
            or set(message) != {"role", "content"}
            or message["role"] not in ROLES
            or type(message["content"]) is not str
        ):
            raise MeterError(400, "text_messages_only")
        size += len(message["content"].encode("utf-8"))
    if not 1 <= size <= MAX_TEXT:
        raise MeterError(400, "input_bound")
    options = body.get("chat_template_kwargs", {})
    if type(options) is not dict or set(options) - {"enable_thinking"}:
        raise MeterError(400, "unsupported_request")
    return messages, limit


# --- the key, on the engine's host only ---------------------------------------------------
def write_private(path, data):
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "wb") as out:
        out.write(data)


def read_private(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise MeterError(500, "meter_key_must_be_private")
    return path.read_bytes()


def hardware(index):
    """Name and identifier of one GPU as the driver reports them, or nothing."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,uuid", "--format=csv,noheader", "-i", str(index)],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
        name, uuid = (part.strip() for part in out.split(",", 1))
        return {"gpu": name.removeprefix("NVIDIA GeForce ")[:48], "gpu_uuid": uuid[:64]}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def enroll(state, identifier, model, label, gpu=None, gpu_index=None):
    """Create the key if there is none and return the public enrollment record."""
    issuer = "meter-" + identifier
    if not ISSUER.fullmatch(issuer):
        raise MeterError(400, "invalid_meter_id")
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.is_symlink() or state.stat().st_mode & 0o077:
        raise MeterError(500, "meter_state_must_be_private")
    path = state / "meter.json"
    if not path.exists():
        signer = HybridSigner.generate(issuer)
        record = {
            "issuer": issuer,
            "model": model,
            "label": label[:48],
            "gpu": (gpu or "GPU")[:48],
            **(hardware(gpu_index) if gpu_index is not None else {}),
        }
        if gpu:
            record["gpu"] = gpu[:48]
        secret = {
            "record": record,
            "ed25519": signer._ed.private_bytes_raw().hex(),
            "mldsa65": signer._pq.private_bytes_raw().hex(),
        }
        write_private(path, json.dumps(secret).encode("ascii"))
    signer, record = load(state)
    # An existing key keeps its name and its model; another meter needs its own directory.
    if (record["issuer"], record["model"]) != (issuer, model):
        raise MeterError(409, "directory_holds_another_meter")
    public = signer.public_key
    return {**record, "ed25519": public.ed25519.hex(), "mldsa65": public.mldsa65.hex()}


def load(state):
    secret = json.loads(read_private(state / "meter.json"))
    record = secret["record"]
    signer = HybridSigner(
        record["issuer"],
        Ed25519PrivateKey.from_private_bytes(bytes.fromhex(secret["ed25519"])),
        MLDSA65PrivateKey.from_seed_bytes(bytes.fromhex(secret["mldsa65"])),
    )
    return signer, record


class Meter:
    """One engine on loopback and the key that signs for it."""

    def __init__(self, signer, record, engine, *, timeout_s=60):
        if not engine.startswith("http://127.0.0.1:"):
            raise MeterError(500, "engine_must_be_loopback")
        self.signer, self.record, self.engine, self.timeout_s = signer, record, engine.rstrip("/"), timeout_s
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.lock, self.signed = threading.Lock(), 0

    def forward(self, path, authorization, body=None, timeout_s=None):
        """Pass a request to the engine. ``timeout_s`` is how long the caller itself will wait."""
        headers = {"Authorization": authorization or ""}
        data = None
        if body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        ask = urllib.request.Request(self.engine + path, data, headers)
        try:
            with self.opener.open(ask, timeout=min(self.timeout_s, timeout_s or self.timeout_s)) as response:
                return response.status, response.read(MAX_REPLY)
        except urllib.error.HTTPError as error:
            return error.code, b'{"error":"engine_refused"}'
        except (OSError, ValueError):
            return 502, b'{"error":"engine_unavailable"}'

    def complete(self, body, authorization, job=None, audience=None, timeout_s=None):
        """Run one request on the engine and sign for what it reported.

        A request that names neither a job nor a ledger is passed on within the same bounds
        and answered without a receipt: there is nothing to sign for.
        """
        named = job is not None or audience is not None
        if named and (type(job) is not str or not JOB.fullmatch(job)):
            raise MeterError(400, "job_required")
        if named and (type(audience) is not str or not AUDIENCE.fullmatch(audience)):
            raise MeterError(400, "ledger_required")
        messages, limit = check(body, self.record["model"])
        started = int(time.time() * 1000)
        status, raw = self.forward("/chat/completions", authorization, {**body, "stream": False}, timeout_s)
        finished = int(time.time() * 1000)
        if status != 200:
            raise MeterError(status if status in (401, 403, 429) else 502, "engine_did_not_answer")
        try:
            reply = json.loads(raw)
            if not named:
                return reply
            text = reply["choices"][0]["message"]["content"] or ""
            usage = reply["usage"]
            inputs, outputs = usage["prompt_tokens"], usage["completion_tokens"]
            if type(text) is not str or type(inputs) is not int or type(outputs) is not int:
                raise ValueError
            if not (1 <= inputs <= 1_000_000 and 0 <= outputs <= limit):
                raise ValueError
        except (ValueError, KeyError, TypeError, IndexError):
            # No usage, no receipt: an answer that was not measured is not signed for.
            raise MeterError(502, "engine_reported_no_usage") from None
        claim = {
            "job": job,
            "model": self.record["model"],
            "input_tokens": inputs,
            "output_tokens": outputs,
            "prompt": prompt_commitment(messages),
            "result": result_digest(text),
            "started_ms": started,
            "finished_ms": finished,
        }
        now = finished // 1000
        wire = self.signer.sign(
            kind=KIND,
            audience=audience,
            message_id=job,
            sequence=0,
            issued_at=now,
            expires_at=now + VALID_S,
            payload=claim,
        ).decode("ascii")
        with self.lock:
            self.signed += 1
        return {**reply, "meter": {"issuer": self.record["issuer"], "claim": claim, "wire": wire}}


def patience(value):
    """How long the caller says it will wait, in seconds; nothing when it does not say."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if 0.5 <= seconds <= 600 else None


def handler(meter):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "NEDcomputeMeter/1"

        def log_message(self, *_):  # no request ever reaches a log
            pass

        def send(self, status, raw):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/v1/models":
                # The engine decides whether the caller's credential is good.
                self.send(*meter.forward("/models", self.headers.get("Authorization")))
            elif self.path == "/meter":
                public = meter.signer.public_key
                with meter.lock:
                    signed = meter.signed
                record = {**meter.record, "ed25519": public.ed25519.hex(), "mldsa65": public.mldsa65.hex()}
                self.send(200, json.dumps({"meter": record, "signed": signed}).encode())
            else:
                self.send(404, b'{"error":"not_found"}')

        def do_POST(self):
            try:
                if self.path != "/v1/chat/completions":
                    raise MeterError(404, "not_found")
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= MAX_BODY:
                    raise MeterError(413, "request_too_large")
                body = json.loads(self.rfile.read(size))
                answer = meter.complete(
                    body,
                    self.headers.get("Authorization"),
                    self.headers.get("X-Meter-Job"),
                    self.headers.get("X-Meter-Ledger"),
                    patience(self.headers.get("X-Meter-Timeout")),
                )
                self.send(200, json.dumps(answer).encode())
            except MeterError as error:
                self.send(error.status, json.dumps({"error": error.code}).encode())
            except (ValueError, OSError):
                try:
                    self.send(400, b'{"error":"invalid_request"}')
                except OSError:
                    pass

    return Handler


def serve(meter, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(meter))
    server.daemon_threads = True
    return server


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("enroll", "serve"))
    parser.add_argument("--state", type=Path, required=True, help="private directory of this meter's key")
    parser.add_argument("--id", help="enroll: short name, e.g. gpu0")
    parser.add_argument("--model", help="enroll: the model name the engine serves")
    parser.add_argument("--label", help="enroll: the model as people call it")
    parser.add_argument("--gpu", help="enroll: the GPU as people call it")
    parser.add_argument("--gpu-index", type=int, help="enroll: read name and identifier from the driver")
    parser.add_argument("--engine", help="serve: http://127.0.0.1:PORT/v1 of the engine")
    parser.add_argument("--port", type=int, help="serve: loopback port of the meter")
    args = parser.parse_args()
    if args.action == "enroll":
        if not (args.id and args.model):
            parser.error("enroll needs --id and --model")
        record = enroll(args.state, args.id, args.model, args.label or args.model, args.gpu, args.gpu_index)
        print(json.dumps(record))
        return
    if not (args.engine and args.port):
        parser.error("serve needs --engine and --port")
    signer, record = load(args.state)
    with serve(Meter(signer, record, args.engine), args.port) as server:
        print(f"{record['issuer']} meters {record['model']} on loopback port {args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
