"""A validator with a node-local signing key and authenticated private RPC."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..model import load_world
from ..secure_runtime.cluster import read_private, sync_directory, write_private
from ..secure_runtime.registry import uuid_id
from .chain import DISTRIBUTED_VERSION, Validator, clock_ms
from .protocol import MarketRejected, digest, fields, integer, read_json, require, sign, verify

RPC_BYTES = 2 * 1024 * 1024
HISTORY_PAGE = 12
CLOCK_WINDOW_MS = 5_000
OPERATIONS = {
    "head": 0,
    "state": 0,
    "pending": 0,
    "propose": 2,
    "prepare": 1,
    "commit": 2,
    "history": 2,
}


def payload_digest(value):
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def validate_directory(directory):
    require(
        directory.is_dir()
        and not directory.is_symlink()
        and directory.stat().st_uid == os.geteuid()
        and not directory.stat().st_mode & 0o077,
        "private_validator_state_required",
    )


def enroll(directory, identity):
    require(identity in load_world().network.organisations, "invalid_validator_identity")
    directory.mkdir(mode=0o700)
    key = Ed25519PrivateKey.generate()
    write_private(directory / "vote.key", key.private_bytes_raw())
    sync_directory(directory)
    return {"identity": identity, "public_key": key.public_key().public_bytes_raw().hex()}


class ValidatorNode:
    def __init__(self, directory, identity, genesis, trusted_digest):
        validate_directory(directory)
        self.directory, self.identity, self.genesis = directory, identity, genesis
        self.chain = digest(genesis)
        require(
            genesis["version"] == DISTRIBUTED_VERSION and self.chain == trusted_digest,
            "untrusted_validator_genesis",
        )
        self.world = load_world()
        self.key = Ed25519PrivateKey.from_private_bytes(read_private(directory / "vote.key"))
        self.coordinator = genesis["validator_sequencer"]
        require(self.coordinator not in genesis["validators"].values(), "sequencer_is_validator")
        self.database = directory / "ledger.db"
        require(not self.database.is_symlink(), "invalid_validator_database")

    def validator(self):
        return Validator(self.database, self.world, self.genesis, self.identity, self.key)

    def call(self, request):
        fields(request, "claim args signature")
        claim, args = request["claim"], request["args"]
        fields(claim, "validator method challenge issued_ms args_digest")
        verify(self.coordinator, "validator-rpc/request", self.chain, claim, request["signature"])
        now = clock_ms()
        integer(claim["issued_ms"], max(0, now - CLOCK_WINDOW_MS), now + 2_000)
        uuid_id(claim["challenge"])
        require(
            claim["validator"] == self.identity and claim["args_digest"] == payload_digest(args),
            "validator_request_mismatch",
        )
        method = claim["method"]
        require(
            method in OPERATIONS and type(args) is list and len(args) == OPERATIONS[method],
            "unsupported_validator_operation",
        )
        if method == "history":
            integer(args[0])
            integer(args[1], 1, HISTORY_PAGE)
        try:
            with closing(self.validator()) as validator:
                value = getattr(validator, method)(*args)
            ok = True
        except (ValueError, KeyError, TypeError, RecursionError) as error:
            ok, value = False, str(error) if isinstance(error, MarketRejected) else "invalid_protocol_input"

        reply = {"request": digest(claim), "ok": ok, "value_digest": payload_digest(value)}
        return {
            "claim": reply,
            "value": value,
            "signature": sign(self.key, "validator-rpc/reply", self.chain, reply),
        }


@contextmanager
def serve(node, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.connection.settimeout(3)
            try:
                hosts = self.headers.get_all("Host") or []
                require(
                    self.path == "/validator"
                    and len(hosts) == 1
                    and hosts[0].split(":")[0] == "127.0.0.1"
                    and self.headers.get("Origin") is None,
                    "invalid_validator_request",
                )
                length = integer(int(self.headers.get("Content-Length", "0")), 1, RPC_BYTES)
                raw = self.rfile.read(length)
                require(len(raw) == length, "incomplete_validator_request")
                reply = json.dumps(node.call(read_json(raw)), ensure_ascii=True, allow_nan=False).encode(
                    "ascii"
                )
                require(len(reply) <= RPC_BYTES, "validator_reply_too_large")
            except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
                self.send_error(403)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with (node.directory / "validator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(node.validator()), ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
            yield server


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enroll", "serve"))
    parser.add_argument("--identity", required=True)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--genesis", type=Path)
    parser.add_argument("--genesis-hash")
    parser.add_argument("--port", type=int, default=21438)
    args = parser.parse_args()
    if args.action == "enroll":
        print(json.dumps(enroll(args.state, args.identity)))
        return
    require(args.genesis and args.genesis_hash, "pinned_validator_genesis_required")
    node = ValidatorNode(args.state, args.identity, read_json(args.genesis.read_bytes()), args.genesis_hash)
    with serve(node, args.port) as server:
        print(f"Validator {node.identity} listening on 127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
