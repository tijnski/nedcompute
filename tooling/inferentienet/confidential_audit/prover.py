"""Typed, bounded interface to the pinned Go prover and verifier.

A worker is one local ``zkaudit serve`` process speaking newline-delimited JSON
over pipes. Witness data only ever travels over that pipe: never in command
arguments, environment variables, temporary files or diagnostics. The process
gets an empty environment and a private working directory, its standard error is
discarded, and every request has a size limit and a deadline. A worker that
misses its deadline is killed; its lease ends and the caller decides to retry.
No witness is sent to an external proving service.
"""

from __future__ import annotations

import atexit
import json
import os
import selectors
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import fieldhash as fh

BINARY_ENV = "ONEGOV_ZKAUDIT_BIN"
SOURCE = fh.ARTIFACTS
MAX_REQUEST = 32 << 20
MAX_RESPONSE = 8 << 20
MAX_PROOF_B64 = 4 * ((4 << 10) // 3 + 1)
MAX_VK_B64 = 4 * ((64 << 10) // 3 + 1)


class ProverError(ValueError):
    """Stable error code from the prover boundary. Never contains witness data."""


def binary():
    path = os.environ.get(BINARY_ENV, "")
    if not path or not Path(path).is_file():
        raise ProverError("prover_binary_unavailable")
    return Path(path)


def build_binary(destination):
    """Compile the pinned prover from the checked-in module. Not on any request path."""
    target = Path(destination) / "zkaudit"
    subprocess.run(
        ["go", "build", "-trimpath", "-o", str(target), "./cmd/zkaudit"],
        cwd=SOURCE,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return target


def run_tool(path, command, *arguments, timeout=900):
    """One-shot commands that carry no witness: setup, bench, params, vectors."""
    done = subprocess.run(
        [str(path), command, *arguments], capture_output=True, timeout=timeout, env={}, check=False
    )
    try:
        value = json.loads(done.stdout)
    except ValueError:
        raise ProverError("invalid_prover_response") from None
    if done.returncode != 0:
        raise ProverError(value.get("error", "prover_failed") if isinstance(value, dict) else "prover_failed")
    return value


class Worker:
    def __init__(self, path=None, artifacts=None, *, timeout_s=300.0):
        self.path = Path(path) if path else binary()
        self.artifacts = None if artifacts is None else str(artifacts)
        self.timeout_s = timeout_s
        self.lock = threading.Lock()
        self.process = None
        self.directory = None
        self.counter = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _start(self):
        self.directory = tempfile.TemporaryDirectory(prefix="onegov-zk-")
        os.chmod(self.directory.name, 0o700)
        arguments = [str(self.path), "serve"]
        if self.artifacts:
            arguments += ["--dir", self.artifacts]
        self.process = subprocess.Popen(
            arguments,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=self.directory.name,
            env={},
            close_fds=True,
        )
        os.set_blocking(self.process.stdout.fileno(), False)

    def close(self):
        with self.lock:
            self._stop()

    def _stop(self):
        process, self.process = self.process, None
        if process is not None:
            for stream in (process.stdin, process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            if process.poll() is None:
                process.kill()
            process.wait()
        if self.directory is not None:
            self.directory.cleanup()
            self.directory = None

    def _read_line(self, deadline):
        chunks, size = [], 0
        descriptor = self.process.stdout.fileno()
        with selectors.DefaultSelector() as selector:
            selector.register(descriptor, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise ProverError("prover_timeout")
                data = os.read(descriptor, 1 << 16)
                if not data:
                    raise ProverError("prover_unavailable")
                chunks.append(data)
                size += len(data)
                if size > MAX_RESPONSE:
                    raise ProverError("prover_response_too_large")
                if data.endswith(b"\n"):
                    return b"".join(chunks)

    def call(self, operation, body=None, *, circuit="", timeout_s=None):
        """Send one request. Returns the response object or raises a stable code."""
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self._stop()
                try:
                    self._start()
                except OSError:
                    self._stop()
                    raise ProverError("prover_unavailable") from None
            self.counter += 1
            request = {"id": self.counter, "op": operation, "circuit": circuit, "body": body or {}}
            raw = json.dumps(request, separators=(",", ":")).encode() + b"\n"
            if len(raw) > MAX_REQUEST:
                raise ProverError("request_too_large")
            try:
                self.process.stdin.write(raw)
                self.process.stdin.flush()
                line = self._read_line(time.monotonic() + (timeout_s or self.timeout_s))
                response = json.loads(line)
            except ProverError:
                self._stop()
                raise
            except (OSError, ValueError):
                self._stop()
                raise ProverError("prover_unavailable") from None
            if type(response) is not dict or response.get("id") != self.counter:
                self._stop()
                raise ProverError("invalid_prover_response")
            if response.get("ok") is not True:
                code = response.get("error")
                raise ProverError(code if type(code) is str and len(code) <= 80 else "prover_failed")
            return response


_verifier = None
_verifier_lock = threading.Lock()


def _shared_verifier():
    global _verifier
    with _verifier_lock:
        if _verifier is None:
            _verifier = Worker(timeout_s=20.0)
            atexit.register(_verifier.close)
        return _verifier


def verify(curve, vk, proof, public):
    """Verify one Groth16 proof against an explicit governed key and exactly seven inputs.

    The input schema, encoding and lengths are validated before the verifier runs.
    """
    if (
        curve not in fh.CURVES
        or type(vk) is not str
        or not 0 < len(vk) <= MAX_VK_B64
        or type(proof) is not str
        or not 0 < len(proof) <= MAX_PROOF_B64
    ):
        raise ProverError("malformed_proof")
    if type(public) is not list or len(public) != fh.NUM_PUBLIC:
        raise ProverError("invalid_public_input_length")
    modulus = fh.field(curve).modulus
    for value in public:
        if type(value) is not int or not 0 <= value < modulus:
            raise ProverError("invalid_public_input")
    body = {"curve": curve, "vk": vk, "proof": proof, "public": [str(value) for value in public]}
    try:
        _shared_verifier().call("verify", body)
    except ProverError as error:
        if str(error) not in ("prover_unavailable", "prover_timeout"):
            raise
        # A verifier process that died is replaced once. Validators must not disagree about a
        # valid proof because one of them lost its helper process.
        _shared_verifier().call("verify", body)
