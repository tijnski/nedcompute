"""The OpenAI-compatible gateway next to the live session, in the same portal.

``openai_audit`` is a profile of its own: one organisation's API with mandatory auditing,
credit reservation, provider payouts and encrypted replicas. It needs its own audit sink
and its own ledgers, so it does not share the live session's. This module starts it in
the same process and hands its page to the same portal, so that one command shows both:

* the live session: a synthetic job followed across the market and the audit ledger;
* the API: a request from an SDK or a coding tool, audited, proven and cleared.

They are two job paths in one portal, not one. Everything stays synthetic and local: the
gateway runs the secure mock runtime only, and the key printed at start is random and
valid for this process alone.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer

from ..confidential_audit import deploy, prover
from ..model import load_world
from ..onchain_market.chain import Network
from ..secure_runtime.cluster import ClusterState, cluster

CLASS_NAMES = {
    "public": "openbaar",
    "internal": "intern",
    "confidential": "vertrouwelijk",
    "restricted": "bijzonder",
}
ROWS = 8  # replicas that also hold request and result content need the eight-row circuit
GRANT = {
    "department": "onderzoek",
    "cost_center": "onderzoek-demo",
    "application": "netcompute-live",
    "subject": "synthetic-operator",
    "principal_type": "service",
    "purposes": {"demo": "chat"},
    "default_purpose": "demo",
    "classifications": ["intern"],
    "tiers": ["interactief"],
    # The longest the audit profile keeps a request: 30 days. After that the record, its
    # content and the validators' replica are gone; the proof on the ledger stays.
    "retention_s": 30 * 24 * 3600,
    "legal_basis": "synthetic-demo",
    "roles": ["inference", "organisation_admin"],
}


class Unavailable(RuntimeError):
    """The optional gateway dependencies are not installed."""


# What the market answered -> what the API answers. Anything else is a conflict with its code.
REFUSALS = {
    "tier_forbidden": (403, "prioriteit_niet_toegestaan_voor_deze_medewerker"),
    "actor_revoked": (403, "medewerker_ingetrokken"),
    "sequencer_queue_full": (503, "veiling_wachtrij_vol"),
    "storage_unavailable": (503, "veiling_opslag_niet_beschikbaar"),
    "still_waiting": (504, "veiling_wacht_nog_op_capaciteit"),
    "budget_limit": (429, "creditlimiet_van_de_medewerker_bereikt"),
    "expired": (409, "opdracht_verlopen_zonder_toewijzing"),
    "engines_unavailable": (503, "gpu_niet_bereikbaar"),
}
ROLES = {"system": "system", "developer": "system", "user": "user", "assistant": "assistant"}
# What a visitor of the chat reads when the shared employee's limit is used up. An API client
# gets the refusal as a status; a conversation is better served by a sentence.
REAL_ANSWER = (
    "Let op · dit antwoord kwam van een open model op een {location}. Dit is een demo: "
    "voer geen persoonsgegevens of vertrouwelijke informatie in."
)
# What a chat visitor reads when the market did not serve a request. A chat shows an HTTP
# error as a failure of the page; these are outcomes of the auction, and say what was charged.
NOT_ALLOCATED = (
    "Geen toewijzing binnen de doeltijd. Alle rekenkracht was bezet, dus de veiling heeft deze opdracht "
    "laten verlopen. Er is niets afgerekend en de gereserveerde credits zijn vrijgegeven. Stuur het "
    "bericht opnieuw, of kies een prioriteit met een ruimere doeltijd."
)
NOT_FINISHED = (
    "Niet op tijd afgerond. De opdracht was toegewezen maar haalde de doeltijd niet. Er is niets "
    "afgerekend; de gereserveerde credits blijven vastgezet tot de uitvoering is opgehelderd. Stuur het "
    "bericht opnieuw."
)
STILL_WAITING = (
    "Nog niet klaar. De opdracht staat nog in de veiling of is in uitvoering, en deze chat wacht niet "
    "langer. Wordt zij alsnog uitgevoerd, dan wordt zij binnen de limiet afgerekend. Stuur het bericht "
    "eventueel opnieuw."
)
LIMIT_REACHED = (
    "Creditlimiet bereikt. De synthetische medewerker van deze demo heeft het budget van deze periode "
    "verbruikt, dus de veiling neemt geen nieuw bod aan. Zo werkt de harde limiet per medewerker. "
    "Probeer het in een volgende periode opnieuw."
)
ENGINES_UNAVAILABLE = (
    "Fout: de GPU's van deze demo zijn nu niet bereikbaar. Er is geen antwoord gegeven; er komt geen "
    "gesimuleerd antwoord voor in de plaats. Probeer het over een paar minuten opnieuw."
)
CHAT_REFUSALS = {
    "engines_unavailable": ENGINES_UNAVAILABLE,
    "budget_limit": LIMIT_REACHED,
    "expired": NOT_ALLOCATED,
    "disputed": NOT_FINISHED,
    "still_waiting": STILL_WAITING,
}


def front(gateway, auction, auction_only=False):
    """The gateway's request handler with the auction's priority models in front of it.

    A chat completion for one of those models is a bid in the block-driven market. Every
    other request, and every other model, is the audited gateway's, unchanged.
    """
    from ..openai_audit.gateway import handler
    from ..openai_audit.protocol import MAX_OUTPUT, APIError, frames, pack
    from .auction import MODELS, RECEIPT_RULE, SPEED_PRIORITIES, Refused

    class Front(handler(gateway)):
        def read_body(self):
            if self.parsed is None:
                self.parsed = super().read_body()
            return self.parsed

        def send_json(self, status, value, headers=None):
            if status == 200 and self.command == "GET" and self.path == "/v1/models" and value.get("data"):
                extra = [
                    {
                        "object": "model",
                        "id": row["id"],
                        "created": 0,
                        "owned_by": "nedcompute",
                        "nedcompute": {
                            "modalities": ["text"],
                            "streaming": "buffered",
                            "provenance": "secure_mock",
                            "tools": False,
                            "structured_outputs": False,
                            "auction": {key: row[key] for key in row if key != "id"},
                        },
                    }
                    for row in auction.models()
                ]
                # The priority models lead the list: a chat client takes the first as its default,
                # and Automatisch is the one that shows a visitor the auction without a choice.
                # A deployment may offer these models only: the audited model answers with the mock
                # runtime, and a demonstration of real answers leaves it out of its list.
                value = {**value, "data": extra if auction_only else [*extra, *value["data"]]}
            super().send_json(status, value, headers)

        def caller(self):
            # The same two checks as the gateway, before any body is read.
            hosts = self.headers.get_all("Host") or []
            allowed = {f"{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")}
            if len(hosts) != 1 or hosts[0].lower() not in allowed:
                raise APIError(403, "loopback_host_required")
            auth = self.headers.get_all("Authorization") or []
            identity = gateway.identity.authenticate(auth[0]) if len(auth) == 1 else None
            if not identity:
                raise APIError(401, "invalid_api_key")
            return identity[0]

        def route(self):
            self.parsed = None
            if self.command == "POST" and self.path == "/v1/chat/completions":
                grant = self.caller()
                value, _ = self.read_body()
                if type(value) is dict and value.get("model") in MODELS:
                    if "inference" not in grant.roles:
                        raise APIError(403, "inference_role_required")
                    self.bid(value)
                    return
            super().route()

        def bid(self, value):
            if set(value) - {"model", "messages", "stream", "max_tokens", "metadata"}:
                raise APIError(400, "unsupported_parameter")
            stream, raw = value.get("stream", False), value.get("messages")
            limit = value.get("max_tokens", MAX_OUTPUT)
            if type(stream) is not bool:
                raise APIError(400, "invalid_stream", "stream")
            if type(limit) is not int or not 1 <= limit <= MAX_OUTPUT:
                raise APIError(400, "invalid_max_tokens", "max_tokens")
            if type(raw) is not list or not 1 <= len(raw) <= 16:
                raise APIError(400, "invalid_messages", "messages")
            messages = []
            for item in raw:
                if (
                    type(item) is not dict
                    or set(item) != {"role", "content"}
                    or item["role"] not in ROLES
                    or type(item["content"]) is not str
                ):
                    raise APIError(400, "text_messages_only", "messages")
                messages.append({"role": ROLES[item["role"]], "content": item["content"]})
            # Earlier answers come back without the receipt this service wrote under them.
            messages = auction.without_receipts(messages)
            if not 1 <= sum(len(item["content"].encode("utf-8")) for item in messages) <= 16_000:
                raise APIError(400, "input_bound_exceeded", "messages")
            metadata = value.get("metadata", {})
            if (
                type(metadata) is not dict
                or len(metadata) > 16
                or any(type(key) is not str or len(key) > 64 for key in metadata)
            ):
                raise APIError(400, "invalid_metadata", "metadata")
            classification = metadata.get("nedcompute.classification", "openbaar")
            if type(classification) is not str or classification not in {
                "openbaar",
                "intern",
                "vertrouwelijk",
                "bijzonder",
                "public",
                "internal",
                "confidential",
                "restricted",
            }:
                raise APIError(400, "invalid_classification", "metadata")
            # The declared class goes into the bid on the ledger, and the allocation holds the
            # sites to it. It is a declaration about synthetic text: this demonstration's
            # engines are rented GPUs whatever the class, and the answer says so.
            classification = CLASS_NAMES.get(classification, classification)
            chat = type(metadata) is dict and str(metadata.get("userID", "")).startswith("nedchat_")
            priority = MODELS[value["model"]]
            if type(metadata) is dict and "nedcompute.auction_speed" in metadata:
                speed = metadata["nedcompute.auction_speed"]
                if type(speed) is not str or speed not in SPEED_PRIORITIES:
                    raise APIError(400, "invalid_auction_speed", "metadata")
                # The automatic model takes a speed preference. A model that is named after a
                # priority keeps it: another speed with it is a contradiction, and is refused
                # instead of guessed at. The same market profile and its tier grant, policy,
                # budget and admission checks apply to a preference as to a named priority.
                if priority not in ("automatic", SPEED_PRIORITIES[speed]):
                    raise APIError(400, "auction_speed_conflicts_with_model", "metadata")
                priority = SPEED_PRIORITIES[speed]
            try:
                # Without a limit of its own a request gets an answer of the ordinary length.
                completion, job = auction.complete(
                    messages, priority, max_tokens=value.get("max_tokens"), classification=classification
                )
            except Refused as refusal:
                sentence = CHAT_REFUSALS.get(refusal.code)
                if sentence and chat:
                    said = {"role": "assistant", "content": sentence}
                    self.answer(
                        {
                            "id": "chatcmpl-limit",
                            "object": "chat.completion",
                            "created": int(time.time()),
                            "model": value["model"],
                            "simulated": True,
                            "choices": [{"index": 0, "message": said, "finish_reason": "stop"}],
                        },
                        {"x-nedcompute-auction-refusal": refusal.code},
                        stream,
                    )
                    return
                status, code = REFUSALS.get(refusal.code, (409, "veiling_geweigerd_" + refusal.code[:48]))
                raise APIError(status, code) from None
            choice = completion["choices"][0]
            if chat:
                # A chat gets the compact receipt; it names the engine's place and says not to
                # enter personal data with every real answer, so the separate notice is not added.
                text = choice["message"]["content"] + RECEIPT_RULE + auction.chat_footer(job, completion)
            else:
                text = choice["message"]["content"] + "\n\n" + auction.footer(job, completion)
                if auction.source(completion) and sum(item["role"] == "user" for item in messages) == 1:
                    # The first real answer of a conversation says once where it came from.
                    text += "\n" + REAL_ANSWER.format(location=auction.source(completion)["location"])
            response = {
                **completion,
                "id": completion.get("id") or "chatcmpl-" + job["id"],
                "created": completion.get("created") or int(time.time()),
                "model": value["model"],
                # True for the mock sentence, false when the demonstration engine wrote the text.
                "simulated": auction.source(completion) is None,
                "choices": [{**choice, "message": {**choice["message"], "content": text}}],
            }
            headers = {
                "x-request-id": job["id"],
                "x-nedcompute-provenance": "secure_mock",
                # mock_token_estimate, or worker_metered_v1 when a meter's signed count was settled.
                "x-nedcompute-usage-source": str((job.get("usage") or {}).get("source")),
                "x-nedcompute-auction-job": job["id"],
                "x-nedcompute-auction-block": str(job.get("allocation_height")),
            }
            self.answer(response, headers, stream)

        def answer(self, response, headers, stream):
            if not stream:
                self.send_json(200, response, headers)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            for name, item in headers.items():
                self.send_header(name, item)
            self.end_headers()
            for chunk in frames(response, False):
                self.wfile.write(b"data: " + pack(chunk) + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")

    return Front


@contextmanager
def serve_front(gateway, auction, port=0, auction_only=False):
    """Like the gateway's own ``serve``, with the auction's models in front."""
    from ..openai_audit.gateway import Server

    class FrontServer(Server):
        def __init__(self):
            self.slots = threading.BoundedSemaphore(32)
            ThreadingHTTPServer.__init__(self, ("127.0.0.1", port), front(gateway, auction, auction_only))

    with FrontServer() as server:
        server.daemon_threads = False
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


@contextmanager
def api_profile(
    directory,
    binary,
    artifact_dir,
    *,
    organisation="gemeenten",
    port=0,
    escrow=None,
    log=None,
    auction=None,
    auction_only=False,
):
    """Start the gateway. Yields ``(gateway, base_url, api_key)``; stops everything on exit.

    With ``auction``, the API also offers one model per priority of the block-driven market;
    with ``auction_only`` its model list holds those models and no other.
    """
    try:
        from ..openai_audit.__main__ import maintenance
        from ..openai_audit.audit import MandatorySink
        from ..openai_audit.clearing import market_for_audit
        from ..openai_audit.gateway import Gateway, serve
        from ..openai_audit.identity import load_config
        from ..openai_audit.provider_clearing import ProviderClearing
        from ..openai_audit.replicas import BlobPublisher, blob_ledger
    except ImportError as error:
        raise Unavailable(
            "the API profile needs submissions/fairshare/openai-audit/requirements.txt installed"
        ) from error
    log = log or (lambda message: None)
    world = load_world()
    key = "ned_" + secrets.token_urlsafe(32)
    variable = "NETCOMPUTE_LIVE_PSEUDONYM_KEY"
    identity = load_config(
        {
            "organisation_id": organisation,
            "pseudonym_key_env": variable,
            "api_keys": [
                {"sha256": hashlib.sha256(key.encode()).hexdigest(), "grant": {**GRANT, "org": organisation}}
            ],
        },
        # A fresh pseudonym key for this process; nothing is read from the real environment.
        {variable: secrets.token_hex(32)},
    )
    options = {"blob_ledger": blob_ledger(ROWS)}
    if escrow is not None:
        options.update(credit_invoices=True, provider_payouts=True)
    directory.mkdir(mode=0o700, parents=True)
    log(f"Preparing the API profile (circuit n={ROWS}) ...")
    manifest = deploy.artifacts(binary, artifact_dir, "bls12-381", ROWS)
    genesis, keys, validators, signers = deploy.provision(
        world, [manifest], curve=manifest["curve"], **options
    )
    state = ClusterState.provision(directory / "runtime")
    stop = threading.Event()
    with ExitStack() as stack:
        (directory / "audit-chain").mkdir(mode=0o700)
        network = stack.enter_context(Network(directory / "audit-chain", world, genesis, validators))
        urls, runtimes = stack.enter_context(cluster(world, state))
        worker = stack.enter_context(prover.Worker(binary, artifact_dir))
        worker.call("load", circuit=manifest["circuit_id"], timeout_s=300)
        audits = deploy.install(
            state, world, directory / "audit", network, keys, signers, worker, manifest,
            sink_factory=MandatorySink,
        )  # fmt: skip
        gateway = Gateway(identity, runtimes[organisation], state, audits[organisation])
        gateway.replicas = BlobPublisher(gateway)
        if escrow is not None:
            (directory / "market").mkdir(mode=0o700)
            market_genesis, market_keys, market_validators = market_for_audit(
                world, genesis, None, provider_escrow=True
            )
            market = stack.enter_context(
                Network(directory / "market", world, market_genesis, market_validators)
            )
            ProviderClearing(gateway, market, market_keys, funding=escrow)
        gateway.sink.recover(organisation)
        base = stack.enter_context(
            serve(gateway, port)
            if auction is None
            else serve_front(gateway, auction, port, auction_only=auction_only)
        )
        background = threading.Thread(
            target=maintenance, args=(gateway.audit, gateway, stop, threading.Event(), None), daemon=True
        )
        background.start()
        try:
            yield gateway, base, key
        finally:
            stop.set()
            background.join(timeout=30)
