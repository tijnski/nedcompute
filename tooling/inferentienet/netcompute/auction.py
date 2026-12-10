"""The block-driven market next to the live session and the audited API.

``block_market`` is a profile of its own: every interval, 500 ms by default, the four
validators certify a block, and every block clears the pending bids of that moment. A
request names a priority, which sets how soon it must be served and what it pays per unit
of work; an employee's delegated limits bound what it may hold and spend.

This module starts that market in the same process and gives it two narrow openings:

* the OpenAI-compatible API offers one model per priority. A request for such a model is
  a bid in the market; it is answered once a block has allocated it, the mock runtime has
  executed it and the receipt has been settled, with the outcome of the auction appended;
* the portal shows the market's public state: blocks, priorities, queue, capacity and
  the budget of the one synthetic employee these requests are charged to.

Everything stays synthetic and local. The answers are simulated; the credits are
fictional. Requests through these models are settled in the market and receipted with a
hybrid signature; they do not pass the Groth16 audit pipeline, which the audited model
of the API does.

With a demonstration engine (``engine.py``) a model on a rented GPU writes the answers.
When that engine stands behind a meter (``meter.py``), the market's genesis enrolls the
meter's public key and a job is settled on the tokens the meter measured and signed for,
not on the estimate. The credits stay fictional either way.
"""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from dataclasses import replace

from ..block_market.state import METERED
from ..onchain_market.chain import QUORUM, clock_ms, transaction_profile, vote_profile
from ..onchain_market.protocol import MarketRejected, canonical, digest, read_json

CONTRACT = "netcompute-auction/v1"
PREFIX = "nedcompute-veiling-"
# Model of the API -> priority in the market. Dutch names, as the portal shows them.
MODELS = {
    PREFIX + "automatisch": "automatic",
    PREFIX + "spoed": "kritiek",
    PREFIX + "normaal": "interactief",
    PREFIX + "laag": "laag",
    PREFIX + "batch": "batch",
}
SPEED_PRIORITIES = {"batch": "batch", "laag": "laag", "normaal": "interactief", "spoed": "kritiek"}
ORDER = ("batch", "laag", "interactief", "kritiek")
# States after which nothing more happens to a job. UNKNOWN is not one of them: a job whose
# deadline passed while it ran is unknown until its receipt arrives, and then settles.
FINAL = {"SETTLED", "EXPIRED", "CANCELLED", "REJECTED", "REFUNDED", "DISPUTED"}
# How a chat answer's receipt begins. The Chat UI sends earlier answers back as the
# conversation; the receipt is taken out again there (see ``without_receipts``).
RECEIPT_RULE, RECEIPT_HEAD = "\n\n---\n\n", "**NEDcompute · Afgerond**"
JOB_FIELDS = ("tier", "state", "submitted_ms", "allocation_height", "terminal_ms", "cost", "refund", "site")


# What the ledger explorer may show of a transaction of this market: public figures only.
EXPLORER_FIELDS = (
    "job", "class", "task", "input", "output", "max_price", "site", "capacity", "price", "units",
    "input_tokens", "output_tokens", "source", "native_receipt", "attempt",
)  # fmt: skip
# The signer is shown as a role, never as an account name.
EXPLORER_ROLES = {
    "employee": "medewerker (synthetisch)",
    "provider": "aanbieder",
    "org_admin": "organisatiebeheer",
}


class Refused(Exception):
    """The market did not serve the request. ``code`` says why; ``job`` is its last known view."""

    def __init__(self, code, job=None):
        super().__init__(code)
        self.code, self.job = code, job


def comma(value):
    """A number the Dutch way: 1,5 and 0,25, without trailing zeros."""
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def thousands(value):
    return f"{value:,}".replace(",", ".")


class Auction:
    """One synthetic employee's opening into the block-driven market."""

    def __init__(self, service, profile, *, wait_s=30, engine=None, real_only=False):
        from ..block_market.policy import SERVICES
        from ..block_market.state import budget

        self.service, self.seq, self.wait_s = service, service.seq, wait_s
        # This profile may send its own text. It is a public class; the special-category
        # profiles of the market keep their fixed corpus.
        world = service.world
        # In this demonstration it may declare each of the policy's classes. The class is in
        # the bid on the ledger, and the allocation gives the job only to a site that the
        # policy allows for it.
        self.classes = {row: world.policy.data_classes[row].label for row in world.policy.data_classes}
        self.profile = replace(profile, free_text=True, classes=tuple(sorted(self.classes)))
        self.services, self.budget = SERVICES, budget
        self.owner = {site.id: site.owner for site in world.network.sites.values()}
        self.validators = len(self.seq.network.genesis["validators"])
        # A demonstration engine writes the text in the place of the mock sentence, for the
        # gateways of this market only. Receipts and settlement stay the mock runtime's.
        self.engine = engine
        # With real_only a request gets the engine's text or a refusal, never the mock sentence.
        self.real_only = real_only and engine is not None
        if engine is not None:
            # A meter signs its receipts for this ledger and no other.
            engine.ledger = service.seq.chain
            from ..block_market.__main__ import OFFER_CONCURRENCY, SITES
            from .engine import PATIENCE_S

            for gateway in service.gateways.values():
                gateway.mock = engine
                # An engine takes seconds per answer. Each site runs as many executions at once
                # as it offers to the market, so that dispatched work does not wait behind it,
                # and gives one execution the time the longest answer takes.
                for site, receiver in gateway.local.items():
                    if site in SITES:
                        receiver.widen(OFFER_CONCURRENCY, PATIENCE_S)

    # --- the API side -------------------------------------------------------------------
    def models(self):
        """Model entries for ``GET /v1/models``, one per priority this employee may ask for."""
        rows = []
        for model, priority in MODELS.items():
            if priority not in self.profile.priorities:
                continue
            service = self.services.get(priority)
            rows.append(
                {
                    "id": model,
                    "priority": priority,
                    "label": service.label if service else "Automatisch",
                    "objective_ms": service.objective_ms if service else None,
                    "multiplier": service.multiplier if service else None,
                    "multiplier_denominator": 100,
                }
            )
        return rows

    def account(self):
        with self.seq.lock:
            state = self.seq.state
            actor = state["actors"][self.profile.actor]
            return self.budget(state, actor["account"], state["time_ms"])

    def complete(self, messages, priority, *, max_tokens=None, classification="openbaar"):
        """Bid, wait for the auction and the execution, and return ``(completion, job)``.

        ``max_tokens`` is the longest answer the caller asked for; without it the answer has
        the ordinary length. Raises ``Refused`` when the market turns the request down or does
        not serve it within the waiting time; a bid that is still open then stays in the market.
        """
        asked, reserved = max_tokens, 256 if max_tokens is None else max_tokens
        if self.real_only and not any(row["status"] == "online" for row in self.engine.status()):
            # No engine to write the answer: nothing is bid and nothing is charged.
            raise Refused("engines_unavailable")
        if self.engine is not None:
            # The brief the engine reads is part of the request that is reserved and paid for,
            # and so is the room a measured count needs on top of the answer that was asked.
            messages, reserved = self.engine.prepare(messages, priority, asked)
        body = {"model": "auto", "messages": messages, "max_tokens": reserved}
        if self.engine is not None:
            self.engine.hint(messages, priority, asked)
        try:
            completion, view = self.bid(body, priority, classification)
            if self.real_only and self.source(completion) is None:
                # The engine went away while the job ran. The market settled the job on the
                # mock runtime's estimate; the visitor gets a refusal, not that sentence.
                raise Refused("engines_unavailable", view)
            return completion, view
        finally:
            if self.engine is not None:
                self.engine.forget(messages)

    def bid(self, body, priority, classification="openbaar"):
        try:
            headers = {"X-Priority": priority, "X-Data-Class": classification}
            handle = self.service.submit(self.profile, body, headers)
        except MarketRejected as error:
            raise Refused(str(error)) from None
        end = time.monotonic() + self.wait_s
        with self.seq.changed:
            while True:
                view = self.service.status(self.profile, handle, completion=True)
                if "completion" in view or view["state"] in FINAL or time.monotonic() >= end:
                    break
                self.seq.changed.wait(min(0.25, max(0.0, end - time.monotonic())))
        if "completion" not in view:
            state = view["state"]
            if state == "REJECTED":
                raise Refused(str(view.get("reason") or "rejected"), view)
            # SETTLED without a completion: the answer is no longer in the vault.
            raise Refused("still_waiting" if state not in FINAL else state.lower(), view)
        return view["completion"], view

    @staticmethod
    def source(completion):
        """What wrote the answer: the demonstration engine's own account, or None for the mock."""
        measured = (completion or {}).get("measurements") or {}
        return measured.get("demo_engine")

    def footer(self, view, completion=None):
        """What the auction decided for this request, and which engine wrote the answer."""
        engine = self.source(completion)
        lead = ""
        if engine:
            took = f" in {comma(engine['elapsed_ms'] / 1000)} s" if engine.get("elapsed_ms") else ""
            wrote = (
                f" · {engine['completion_tokens']} tokens{took}" if engine.get("completion_tokens") else ""
            )
            lead = f"Antwoord · {engine['model']} op een {engine['gpu']} ({engine['location']}){wrote}\n"
        usage = view.get("usage") or {}
        measured = usage.get("source") == METERED
        if measured:
            counted = f"{thousands(usage['input_tokens'])} tokens in, {thousands(usage['output_tokens'])} uit"
            lead += (
                f"Bonnetje · gemeten door de GPU-worker: {counted} · ondertekend met de sleutel van de"
                " worker (hybride) en gecontroleerd door de validators\n"
            )
        requested, tier = view.get("requested"), view.get("tier")
        service = self.services.get(tier)
        label = service.label if service else str(tier)
        parts = [
            f"prioriteit {label} ({comma(service.multiplier / 100)}×)" if service else f"prioriteit {label}"
        ]
        if requested == "automatic":
            parts[0] = "Automatisch koos " + parts[0]
        if view.get("allocation_height") is not None:
            parts.append(f"toegewezen in blok {thousands(view['allocation_height'])}")
        if view.get("site"):
            # With an engine the site is the provider that is paid; the answer was written elsewhere.
            parts.append(f"{'aanbieder' if engine else 'uitgevoerd op'} {view['site']}")
        if view.get("cost") is not None:
            basis = " op de gemeten tokens" if measured else " op een schatting" if engine else ""
            parts.append(
                f"{thousands(view['cost'])} {'credit' if view['cost'] == 1 else 'credits'} afgerekend{basis}"
            )
        account = self.account()
        parts.append(
            f"nog {thousands(account['remaining_spendable'])} van {thousands(account['allocation'])}"
            " credits binnen de limiet"
        )
        return lead + "Veiling · " + " · ".join(parts)

    def transaction(self, tx_id):
        """Return only the certified public-demo settlement reference, never its payload."""
        if not isinstance(tx_id, str) or not re.fullmatch(r"[0-9a-f]{64}", tx_id):
            return None
        with self.seq.lock:
            row = self.seq.db.execute(
                """SELECT s.height, s.tx FROM outbox s
                JOIN requests r ON r.settlement=s.id
                WHERE s.id=? AND s.status='certified' AND r.actor=?""",
                (tx_id, self.profile.actor),
            ).fetchone()
            if row is None:
                return None
            height, raw = row
            tx = read_json(raw)
            if tx["kind"] != "settle" or digest(tx) != tx_id or type(height) is not int or height < 1:
                return None
            return {"id": tx_id, "height": height, "kind": "settle"}

    def explorer(self):
        """This market's ledger in the shape of the portal's ledger explorer.

        The newest certified blocks that hold a transaction; the empty blocks between them
        are left out. Per transaction: its kind, the role that signed it and a few public
        fields. No content, no prompt digests, no account names and no signed receipts.
        """
        genesis = self.seq.network.genesis
        with self.seq.lock:
            records = list(self.seq.recent)
            height = self.seq.view.get("height")
            roles = {name: actor.get("role") for name, actor in self.seq.state["actors"].items()}
        blocks = []
        for record in reversed(records):
            header = record["block"]["header"]
            transactions = []
            for index, tx in enumerate(record["block"]["transactions"]):
                payload = tx["payload"] if type(tx.get("payload")) is dict else {}
                fields = {
                    key: str(payload[key])[:80]
                    for key in EXPLORER_FIELDS
                    if type(payload.get(key)) in (str, int)
                }
                if type(payload.get("priority")) is str:
                    fields["tier"] = payload["priority"][:80]
                transactions.append(
                    {
                        "index": index,
                        "kind": tx["kind"],
                        "actor": EXPLORER_ROLES.get(roles.get(tx["actor"]), "deelnemer"),
                        "bytes": len(canonical(tx)),
                        "fields": fields,
                    }
                )
            blocks.append(
                {
                    "height": header["height"],
                    "time_ms": header["time_ms"],
                    "hash": digest(header),
                    "parent": header["parent"],
                    "tx_root": header["tx_root"],
                    "state_root": header["state_root"],
                    "signers": sorted(record["votes"]),
                    "transactions": transactions,
                }
            )
        return {
            "id": "auction",
            "profile": genesis["version"],
            "chain": self.seq.chain,
            "height": height,
            "quorum": QUORUM,
            "validators": sorted(genesis["validators"]),
            "vote_signatures": vote_profile(genesis),
            "transaction_signatures": transaction_profile(genesis),
            "blocks": blocks,
        }

    def chat_footer(self, view, completion=None):
        """Short receipt for the text-only browser demo, with a genuine settlement reference.

        One line: the declared class, as it stands in the bid on the ledger, the priority that
        was served, which engine wrote the answer and where it is (or that the answer is
        simulated), the tokens when a meter measured and signed them, the charge and what it
        was based on, and the certified settlement.
        """
        parts = [RECEIPT_HEAD, self.classes.get(view.get("classification"), "Openbaar")]
        service = self.services.get(view.get("tier"))
        if service:
            served = f"{service.label} ({comma(service.multiplier / 100)}×)"
            # With the automatic priority the auction chose the class; the receipt says so.
            parts.append("Automatisch koos " + served if view.get("requested") == "automatic" else served)
        engine = self.source(completion)
        usage = view.get("usage") or {}
        measured = usage.get("source") == METERED
        if engine:
            parts.append(f"{engine['model']} op een {engine['location']}; voer geen persoonsgegevens in")
        else:
            parts.append("Gesimuleerd")
        if measured:
            counted = f"{thousands(usage['input_tokens'])} tokens in, {thousands(usage['output_tokens'])} uit"
            parts.append(f"{counted}, gemeten en ondertekend door de GPU-worker")
        if type(view.get("cost")) is int:
            basis = " op gemeten tokens" if measured else " op een schatting" if engine else ""
            parts.append(f"{thousands(view['cost'])} credits{basis}")
        transaction = self.transaction(view.get("settlement_tx_id"))
        if transaction:
            parts.append(f"[Bekijk blockchaintransactie](/veiling/tx/{transaction['id']})")
        else:
            parts.append("Transactie niet beschikbaar")
        return " · ".join(parts)

    @staticmethod
    def without_receipts(messages):
        """A conversation without the receipts under its earlier answers.

        A receipt is the system's line about one answer, not part of what was said. Left in,
        the engine reads it as an example and writes one of its own, and every turn pays for
        the receipts of the turns before it.
        """
        mark = RECEIPT_RULE + RECEIPT_HEAD
        return [
            {**message, "content": message["content"].split(mark, 1)[0]}
            if message["role"] == "assistant" and mark in message["content"]
            else message
            for message in messages
        ]

    # --- the portal side ----------------------------------------------------------------
    def snapshot(self):
        """The market's public state. No content, no account names, no tokens."""
        with self.seq.lock:
            summary = self.service.summary(self.profile)
            state = self.seq.state
            offers = state["offers"]
            newest = sorted(
                state["jobs"].values(), key=lambda job: job.get("submitted_ms") or 0, reverse=True
            )[:12]
            jobs = [
                {
                    "priority": job.get("requested"),
                    "class": job.get("class"),
                    **{key: job.get(key) for key in JOB_FIELDS},
                    # How the charged usage was established, once the job is settled.
                    "usage": (job.get("receipt") or {}).get("source"),
                }
                for job in newest
            ]
            organisation = state["actors"][self.profile.actor].get("org")
            prices = {site: offer.get("base_price") for site, offer in offers.items()}
        block, account = summary["block"], summary["account"]
        return {
            "contract": CONTRACT,
            "as_of_ms": clock_ms(),
            "block": {
                "height": block.get("height"),
                "as_of_ms": block.get("as_of_ms"),
                "target_ms": block.get("target_ms"),
                "interval_ms": block.get("interval_ms"),
                "finality_ms": round(block["finality_ms"]) if block.get("finality_ms") is not None else None,
                "status": block.get("status"),
                "validators": self.validators,
                "quorum": QUORUM,
                "vote_profile": block.get("vote_profile"),
                "transaction_profile": block.get("transaction_profile"),
            },
            "services": [
                {
                    "id": tier,
                    "label": self.services[tier].label,
                    "objective_ms": self.services[tier].objective_ms,
                    "multiplier": self.services[tier].multiplier,
                }
                for tier in ORDER
                if tier in self.services
            ],
            "multiplier_denominator": 100,
            "automatic": "automatic" in self.profile.priorities,
            "queue": {
                "pending": summary["pending"],
                "reserved": summary["reservations"],
                "reserved_credits": summary["reserved_credits"],
            },
            "totals": {key: summary["totals"].get(key) for key in ("settled", "credits", "expired")},
            "employee": {
                "organisation": organisation,
                "limit": account["allocation"],
                "per_request": account["per_request"],
                "used": account["used"],
                "pending": account["pending"],
                "reserved": account["reserved"],
                "remaining": account["remaining_spendable"],
                "period_ms": account["period_ms"],
                "period_end_ms": account["period_end_ms"],
            },
            "providers": [
                {
                    "site": row["site"],
                    "organisation": self.owner.get(row["site"]),
                    "capacity": row["capacity"],
                    "reserved": row["reserved"],
                    "status": row["status"],
                    "base_price": prices.get(row["site"]),
                    "source": row["measurement_source"],
                }
                for row in summary["providers"]
            ],
            "jobs": jobs,
            "transactions": [
                {"kind": row["kind"], "height": row["height"], "id": str(row["id"])[:12]}
                for row in summary["transactions"]
            ],
            "engines": [
                {**row, "sites": ", ".join(row["sites"]), "location": row["location"] or self.engine.location}
                for row in (self.engine.status() if self.engine else [])
            ],
        }


@contextmanager
def auction_profile(
    directory,
    *,
    organisation="ministerie",
    interval_ms=500,
    wait_s=30,
    period_days=7,
    budget=None,
    engines=None,
    log=None,
    real_only=False,
):
    """Start the block-driven market. Yields an ``Auction``; stops everything on exit.

    The employee is the public-class worker of ``organisation``. The ministry's may also
    ask for Spoed, which the market grants to enrolled actors only. Its limits count per day
    and per budget period of ``period_days``; ``budget`` sets the employee's limit in credits
    (2,000 without it). ``engines`` names the operator's private file of
    demonstration engines; without it every answer is the mock runtime's sentence.
    """
    from ..block_market.__main__ import demo

    log = log or (lambda message: None)
    log(f"Starting the block-driven market (a block every {interval_ms} ms) ...")
    period_ms = period_days * 86_400_000
    # A public demonstration shares one employee among its visitors: room for a day of them.
    budgets = None if budget is None else {organisation: (budget + budget // 2, budget + budget // 4, budget)}
    engine, meters = None, None
    if engines is not None:
        from ..block_market.__main__ import SITES
        from .engine import DemoEngine, load

        rows, location = load(engines)
        engine = DemoEngine(rows, location, log=log, watch=True)
        log(f"Demonstration engine: {len(rows)} engine(s) write the answers of the auction's requests.")
        # The public keys of the engines' meters go into the genesis of this market.
        meters = engine.meters(SITES) or None
        if meters:
            log(f"Measured settlement: {len(meters)} meter(s) enrolled ({', '.join(sorted(meters))}).")
    try:
        with demo(
            directory,
            interval_ms=interval_ms,
            serve=False,
            period_ms=period_ms,
            budgets=budgets,
            meters=meters,
        ) as (_, service):
            actor = f"worker-{organisation}-public"
            profile = next(profile for profile in service.profiles.values() if profile.actor == actor)
            yield Auction(service, profile, wait_s=wait_s, engine=engine, real_only=real_only)
    finally:
        if engine is not None:
            engine.close()
