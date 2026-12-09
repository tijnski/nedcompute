"""Isolated opt-in chat worker. Payload must match a certified reservation."""

from __future__ import annotations

import argparse
import json
import os
import secrets
from pathlib import Path

from ..onchain_market.chain import clock_ms
from ..onchain_market.market import check_dispatch
from ..onchain_market.protocol import fields, require
from ..onchain_market.runtime import sign_settlement
from ..onchain_market.state import ancestors
from ..providers.backends import BackendRequest
from .adapters import LocalHTTP, OpenAIEngine
from .kr_chat_protocol import INPUT_LIMIT, chat_world, prompt_commitment, validate_messages
from .kr_demo import SITES, make_worker, manifest, prepare
from .node import Node, enroll, serve
from .node_client import NodeClient
from .node_protocol import ORIGIN, metered_usage


class DemoTransport(LocalHTTP):
    """Independent model, route, text and output bounds at the GPU boundary."""

    def __init__(self, base, key, model):
        super().__init__(base, key)
        self.model = model

    def open(self, path, payload=None, **kwargs):
        if path == "/v1/chat/completions":
            require(
                type(payload) is dict and payload.get("model") == self.model,
                "demo_model_mismatch",
            )
            validate_messages(payload.get("messages"), payload.get("max_tokens"))
            if self.model == "netcompute/qwen3-8b":
                payload = {**payload, "chat_template_kwargs": {"enable_thinking": False}}
        else:
            require(
                payload is None and path in ("/health", "/version", "/v1/models", "/metrics"),
                "demo_runtime_route_denied",
            )
        return super().open(path, payload, **kwargs)


def chat_worker(site):
    worker = make_worker(site)
    i = SITES.index(site)
    row = manifest()["workers"][i]
    worker.adapter = OpenAIEngine(
        DemoTransport(
            f"http://127.0.0.1:{row['port']}", os.environ[f"NETCOMPUTE_GPU{i}_BEARER"], row["model"]
        )
    )
    return worker


class ChatNode(Node):
    def dispatch(self, packet):
        fields(packet, "challenge job snapshot wire messages salt")
        messages, salt = packet["messages"], packet["salt"]
        signed_packet = {k: v for k, v in packet.items() if k not in ("messages", "salt")}
        with self.authorized("execute", signed_packet) as (state, identifier, db):
            job = self.job(state, identifier)
            require(
                job["org"] == ORIGIN
                and job["class"] == "openbaar"
                and job["tier"] == "interactief"
                and job["task"] == "chat"
                and job["input"] == INPUT_LIMIT
                and prompt_commitment(salt, identifier, messages, job["output"]) == job["prompt_commitment"],
                "worker_chat_commitment_mismatch",
            )
            require(
                not any(account in state["revoked"] for account in ancestors(state, job["account"])),
                "worker_workload_account_revoked",
            )
            check_dispatch(state, self.world, job, clock_ms())
            require(
                db.execute("SELECT 1 FROM attempts WHERE job=?", (identifier,)).fetchone() is None,
                "worker_duplicate_dispatch",
            )
            require(
                db.execute("SELECT 1 FROM attempts WHERE usage IS NULL LIMIT 1").fetchone() is None,
                "worker_unresolved_attempt",
            )
            require(job["expires"] > clock_ms(), "worker_grant_expired")
            db.execute("INSERT INTO attempts VALUES (?, NULL)", (identifier,))
        return {**job, "private_messages": messages}

    def execute(self, job, emit):
        # The plaintext lives only in this request, not the admission journal or ledger.
        job = dict(job)
        messages = job.pop("private_messages")
        identifier = job["job"]
        request = BackendRequest(
            identifier, identifier, job["org"], self.worker.site, job["model_id"], messages, job["output"]
        )
        result = self.worker.execution({**job, "attempt": identifier, "messages": messages}, emit).generate(
            request, 30
        )
        require(result.state == "completed", "worker_execution_unresolved")
        report = {
            "input": result.input_tokens_actual,
            "output": result.output_tokens_actual,
            "finish_reason": result.finish_reason,
            "measurements": {**result.measurements, "commitment_nonce": secrets.token_hex(32)},
        }
        usage = metered_usage(self.world, job, report, result.content)
        with self.db() as db:
            db.execute("UPDATE attempts SET usage=? WHERE job=?", (json.dumps(usage), identifier))
        return {"report": report, "receipt": sign_settlement(self.genesis, self.signer, job, usage)}


class ChatClient(NodeClient):
    def execution_packet(self, grant, request):
        require(
            prompt_commitment(
                grant["private_salt"], grant["job"], request.messages, request.max_output_tokens
            )
            == grant["prompt_commitment"],
            "controller_chat_commitment_mismatch",
        )
        return {
            **self.command("execute", grant["job"]),
            "messages": request.messages,
            "salt": grant["private_salt"],
        }


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enroll", "prepare", "serve"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--site", choices=SITES)
    parser.add_argument("--enrollments", type=Path)
    parser.add_argument("--genesis", type=Path)
    parser.add_argument("--genesis-hash")
    args = parser.parse_args()
    world = chat_world()
    if args.action == "prepare":
        require(args.enrollments is not None, "enrollments_required")
        prepare(args.state, args.enrollments, world=world)
    else:
        require(args.site is not None, "site_required")
        worker = chat_worker(args.site)
        if args.action == "enroll":
            print(json.dumps(enroll(args.state, worker, world, external="chat")))
        else:
            require(args.genesis and args.genesis_hash, "pinned_genesis_required")
            node = ChatNode(
                args.state,
                worker,
                world,
                json.loads(args.genesis.read_text()),
                args.genesis_hash,
                external="chat",
            )
            with serve(node, 22446 + SITES.index(args.site)) as server:
                print(f"{args.site} chat demo listening on loopback", flush=True)
                server.serve_forever()


if __name__ == "__main__":
    main()
