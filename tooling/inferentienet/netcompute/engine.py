"""A demonstration engine: real model text in the place of the mock runtime's fixed sentence.

The mock gateways answer every request with one simulated sentence. For a public
demonstration that is honest but mute. This backend asks a real model on a rented GPU for
the text instead, and changes nothing else:

* it stands in for the mock backend of the gateways of ONE profile, the auction's
  synthetic employee in the public class. The live session, the audited API and every
  other profile keep the mock backend, and the routing policy that excludes commercial
  hosts outside the EU is untouched;
* the execution mode stays ``mock``. Without a meter the usage stays the token estimate:
  receipts, settlement and their checks are exactly those of the mock runtime, they do not
  attest that a GPU did the work, and the charge is not the engine's measured tokens;
* an engine may stand behind a meter (``meter.py``), a service on the engine's own host
  that measures the tokens and signs a receipt with a key that stays there. That receipt
  travels with the answer, and the block-driven market settles the job on the measured
  tokens when the receipt verifies against the meter enrolled in its genesis;
* what the engine measured travels with the answer as ``measurements.demo_engine``, so
  that a caller can say which text was real;
* when no engine answers in time, the request gets the mock sentence. It never fails and
  never waits longer because an engine is gone.

The engines are reached over loopback only, through a tunnel the operator keeps. They are
rented hosts, some outside the EU, and none with verified assurances: nothing but synthetic,
public demonstration text may go there, and the caller has to tell its users so. Every
engine says where it is, and every answer carries that.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..block_market.state import METER_RECEIPT
from ..onchain_market.protocol import digest
from ..providers.backends import BackendResult, MockBackend

BRIEF = (
    "Je bent de assistent van NEDcompute, een open-source hackathon-prototype (OneGov) waarmee "
    "overheidsorganisaties hun eigen rekenkracht delen. Het is een prototype, geen officiele dienst. "
    "Over kosten, tarieven en deelnemers is nog niets besloten: zeg dus nooit dat deelname gratis is. "
    "Feiten: elke organisatie houdt haar eigen GPU's; gedeeld wordt alleen de administratie. De "
    "marktplaats koppelt vraag en aanbod: elke 500 ms sluit een blok met een veiling, credits staan vast "
    "tot het werk klaar is en elke medewerker heeft een eigen creditlimiet. Een blok is geldig als 3 van "
    "de 4 validators het ondertekenen. Prioriteiten: batch (0,25x), laag (0,6x), normaal (1x), spoed "
    "(1,5x) of automatisch. Het logboek bevat ondertekende bonnetjes en zero-knowledge-bewijzen: gebruik "
    "en kosten zijn controleerbaar zonder de inhoud te zien. Opdrachten staan versleuteld in een "
    "tijdelijke kluis van hooguit 30 dagen. Bijzondere gegevens verlaten de eigen organisatie nooit. "
    "Handtekeningen zijn hybride: klassiek en post-quantum. Deze demo is synthetisch: de credits zijn "
    "rekeneenheden zonder geldwaarde en de vier organisaties zijn voorbeelden. Staat iets over NEDcompute "
    "hier niet, zeg dan dat het nog niet is "
    "vastgesteld; verzin niets. Antwoord in de taal van de vraag, kort en feitelijk."
)
# How long an engine may take, how much it may write and how the brief words that.
# Spoed has a deadline of seconds and gets one short sentence, whatever length was asked.
URGENT = {"kritiek": (2.6, 36, " Antwoord in een enkele zin van hooguit tien woorden.")}
# The other priorities differ in price and in turn, not in length: there the caller's output
# limit says how long the answer may be. Rows: limit up to, seconds, wording.
LENGTHS = (
    (64, 6.0, " Antwoord in een of twee korte zinnen."),
    (128, 10.5, " Antwoord beknopt, in hooguit vier zinnen."),
    (256, 17.0, " Antwoord uitgebreid, in hooguit drie korte alinea's."),
)
DEFAULT_OUTPUT = 128  # the length of an answer whose caller named none
# The longest an engine takes over one answer, with a second to hand it back: a site that
# runs an engine has to wait this long for an execution.
PATIENCE_S = LENGTHS[-1][1] + 1.0
THINK = re.compile(r"<think>.*?</think>", re.S)
SENTENCE = re.compile(r"[.!?](?=\s|$)")
PAUSE_S = 20  # an engine that failed is left alone this long
PROOF_S = 15  # an answer this recent shows that an engine works, whatever one late answer says
BUSY = 4  # with this many requests in flight an engine yields to one that has fewer
# What an answer costs besides writing its tokens, and how much slower an engine writes
# when it serves several requests at once. Both measured on the demonstration host.
OVERHEAD_S, UNDER_LOAD = 1.0, 0.8
# A class with a deadline this short counts it from the moment the request was submitted:
# the time it waited for its block and its turn is the engine's time no longer.
DEADLINES = {"kritiek": 5.0}
SETTLE_S = 1.2  # what remains to be done after the engine: receipt and a block
PROBE_S = 30  # how often a watched engine is asked whether it is there
# The bounds of the gateways' parser, which a request with a brief in front must still meet.
MAX_MESSAGES, MAX_TEXT, MAX_OUTPUT = 16, 16_000, 256
RUNTIME_REF = re.compile(r"[0-9a-f]{32}\Z")


def allowance(priority, limit=None):
    """``(seconds, tokens, wording)`` for one request: what its priority and output limit allow."""
    if priority in URGENT:
        seconds, tokens, brevity = URGENT[priority]
        return seconds, tokens if limit is None else max(1, min(tokens, limit)), brevity
    limit = DEFAULT_OUTPUT if limit is None else max(1, min(limit, MAX_OUTPUT))
    for tokens, seconds, brevity in LENGTHS:
        if limit <= tokens:
            return seconds, limit, brevity
    raise AssertionError("unreachable")  # the last row is the bound


def margin(size):
    """Output tokens to reserve on top of an answer, for a request of ``size`` bytes.

    The ledger reserves a quarter of the request's bytes as input tokens; an engine counts
    more, up to about twice that. An output token weighs ten input tokens in every model of
    the catalogue, so this much room on the output side lets a measured count fit.
    """
    return 4 + size // 40


def weight(messages):
    return sum(len(message["content"].encode("utf-8")) for message in messages)


def whole(text):
    """An answer that hit its token limit, cut back to its last whole sentence.

    Without a sentence end worth keeping, the last word goes: the limit usually falls inside it.
    """
    ends = [match.end() for match in SENTENCE.finditer(text)]
    if ends and ends[-1] >= len(text) * 0.4:
        return text[: ends[-1]]
    text = text.rstrip()
    head, gap, _ = text.rpartition(" ")
    if gap and len(head) >= len(text) * 0.4:
        text = head.rstrip(" ,;:(-")
    return text + " …"


def briefed(messages, brevity):
    """The messages with the brief in front, when they have no system message and it still fits.

    The bounds are those of the gateways' parser and of a meter: a request that is at its
    limit already goes to the engine as it is.
    """
    brief = {"role": "system", "content": BRIEF + brevity}
    if (
        messages[0]["role"] == "system"
        or len(messages) >= MAX_MESSAGES
        or weight(messages) + len(brief["content"].encode("utf-8")) > MAX_TEXT
    ):
        return list(messages)
    return [brief, *messages]


class EngineError(ValueError):
    """The engine file is not usable."""


@dataclass
class Engine:
    id: str
    base_url: str
    model: str
    label: str
    gpu: str
    bearer: str
    sites: tuple = ()
    tokens_per_s: float = 15.0
    extra: dict = field(default_factory=dict)
    served: int = 0
    failed: int = 0
    last_ms: int | None = None
    last_ok: bool | None = None
    down_until: float = 0.0
    reachable: bool | None = None  # what the last probe found; None without a watch
    active: int = 0  # requests in flight
    last_success: float = 0.0  # monotonic time of the last answer
    # The public record of the meter in front of this engine: issuer and its two public keys.
    meter: dict | None = None
    # Where this engine is, as its answers say it; without it, the file's common location.
    location: str | None = None

    def public(self, now):
        """What a portal may show: no address, no credential."""
        seen = self.last_ok if self.reachable is None else self.reachable
        state = {None: "unknown", True: "online", False: "offline"}[seen]
        return {
            "id": self.id,
            "label": self.label,
            "gpu": self.gpu,
            "sites": list(self.sites),
            "status": "paused" if now < self.down_until else state,
            "served": self.served,
            "failed": self.failed,
            "last_ms": self.last_ms,
            "meter": self.meter["issuer"] if self.meter else None,
            "location": self.location,
        }


def place(value):
    """Where an engine is, in words a visitor reads; bounded, and never empty."""
    if type(value) is not str or not value.strip():
        raise EngineError("engine_location_invalid")
    return value.strip()[:64]


def load(path):
    """Read the operator's private engine file. Loopback addresses only."""
    from ..secure_runtime.cluster import read_private

    try:
        raw = json.loads(read_private(path))
        location = place(raw.get("location", "gehuurde GPU buiten de EU"))
        engines = []
        for row in raw["engines"]:
            url = urlsplit(row["base_url"])
            if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.username:
                raise EngineError("engine_must_be_loopback")
            if not row["bearer"] or not row["model"]:
                raise EngineError("engine_incomplete")
            meter = row.get("meter")
            if meter is not None and (
                type(meter) is not dict
                or set(meter) != {"issuer", "ed25519", "mldsa65"}
                or not all(type(value) is str and value for value in meter.values())
            ):
                raise EngineError("engine_meter_invalid")
            engines.append(
                Engine(
                    id=str(row["id"])[:32],
                    base_url=row["base_url"].rstrip("/"),
                    model=row["model"],
                    label=str(row.get("label", row["model"]))[:48],
                    gpu=str(row.get("gpu", "GPU"))[:48],
                    bearer=row["bearer"],
                    sites=tuple(row.get("sites", ())),
                    tokens_per_s=float(row.get("tokens_per_s", 15.0)),
                    extra=dict(row.get("extra", {})),
                    meter=meter,
                    location=place(row.get("location", location)),
                )
            )
    except (OSError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, EngineError):
            raise
        raise EngineError("engine_file_unreadable") from None
    if not engines:
        raise EngineError("engine_file_unreadable")
    return engines, location


class DemoEngine:
    """The mock backend's interface, with a real model behind it when one answers."""

    # Deliberately the mock's: the runtime binds receipts and settlement to this mode.
    execution_mode = "mock"

    def __init__(self, engines, location, *, log=None, watch=False):
        self.engines, self.location = list(engines), location
        self.mock, self.lock, self.hints = MockBackend(), threading.Lock(), {}
        self.log = log or (lambda message: None)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.stop = threading.Event()
        # The ledger a meter signs its receipts for; the market that uses this engine names it.
        self.ledger = None
        if watch:
            # A long-running service asks each engine now and then whether it is there, so that
            # a request never waits for one that is gone and a portal shows what is true.
            threading.Thread(target=self.watch, name="demo-engine-watch", daemon=True).start()

    def close(self):
        self.stop.set()

    def probe(self, engine):
        ask = urllib.request.Request(
            engine.base_url + "/models", headers={"Authorization": "Bearer " + engine.bearer}
        )
        try:
            with self.opener.open(ask, timeout=4) as response:
                return response.status == 200
        except (OSError, ValueError):
            return False

    def watch(self):
        while True:
            for engine in self.engines:
                found = self.probe(engine)
                with self.lock:
                    if found != engine.reachable:
                        self.log(f"demo engine {engine.id} is {'reachable' if found else 'not reachable'}")
                    engine.reachable = found
                    # Gone: skipped until a probe finds it again. Back: used at once.
                    engine.down_until = 0.0 if found else time.monotonic() + PROBE_S + 10
            if self.stop.wait(PROBE_S):
                return

    # --- measured usage -----------------------------------------------------------------
    def meters(self, sites):
        """The roster a market's genesis enrolls: each meter may sign for each of ``sites``.

        An engine serves its own sites first and the others as a reserve, so every meter is
        enrolled for all of them.
        """
        return {
            engine.meter["issuer"]: {
                "ed25519": engine.meter["ed25519"],
                "mldsa65": engine.meter["mldsa65"],
                "model": engine.model,
                "gpu": engine.gpu,
                "sites": sorted(sites),
            }
            for engine in self.engines
            if engine.meter
        }

    @staticmethod
    def prepare(messages, priority, limit=None):
        """The request as the market should reserve it: with the brief, and room to settle.

        The brief is part of what the engine reads, so it is part of the request that is
        reserved and paid for. ``limit`` is the longest answer the caller asked for; the
        reservation adds the margin that lets a measured count fit, up to the bound of the
        gateways' parser. The engine itself writes no more than was asked (see ``ask``).
        """
        _, tokens, brevity = allowance(priority, limit)
        messages = briefed(messages, brevity)
        return messages, max(1, min(MAX_OUTPUT, tokens + margin(weight(messages))))

    # --- what the request's priority allows ---------------------------------------------
    @staticmethod
    def key(messages):
        return digest(messages)

    def hint(self, messages, priority, limit=None):
        """The caller says which priority a request it is about to submit has, and how long
        an answer it asked for (``None``: the ordinary length)."""
        with self.lock:
            if len(self.hints) > 512:
                self.hints.clear()
            self.hints[self.key(messages)] = (priority, time.monotonic(), limit)

    def forget(self, messages):
        with self.lock:
            self.hints.pop(self.key(messages), None)

    def order(self, site):
        """Engines of this site first, the others after them as a reserve.

        An engine that is busy yields to one that has fewer requests in flight, so that a
        burst is spread over the engines and does not queue at one of them.
        """
        now = time.monotonic()
        with self.lock:
            ready = [
                (engine.active // BUSY, site not in engine.sites, index, engine)
                for index, engine in enumerate(self.engines)
                if now >= engine.down_until
            ]
        return [row[3] for row in sorted(ready, key=lambda row: row[:3])]

    # --- the backend interface ----------------------------------------------------------
    def generate(self, request, timeout_s):
        try:
            with self.lock:
                priority, submitted, asked = self.hints.get(self.key(request.messages), (None, None, None))
            budget, tokens, brevity = allowance(priority, asked)
            now = time.monotonic()
            if priority in DEADLINES:
                budget = min(budget, submitted + DEADLINES[priority] - SETTLE_S - now)
            end = now + min(budget, max(0.0, timeout_s - 1.0))
            for engine in self.order(request.provider_id):
                left = end - time.monotonic()
                if left < 1.5:
                    break
                answer = self.ask(engine, request, left, tokens, brevity)
                if answer is not None:
                    return answer
        except Exception:  # noqa: BLE001 - a demonstration engine never fails a request
            pass
        return self.mock.generate(request, timeout_s)

    def ask(self, engine, request, left, tokens, brevity):
        # What the engine can write in the time that is left, also when it is busy. Never more
        # than was asked, and short of what the request reserved by the margin that lets a
        # measured count fit its reservation.
        messages = briefed(request.messages, brevity)
        writable = int((left - OVERHEAD_S) * engine.tokens_per_s * UNDER_LOAD)
        room = request.max_output_tokens - margin(weight(messages))
        limit = max(1, min(tokens, request.max_output_tokens, max(16, min(writable, room))))
        body = {
            "model": engine.model,
            "messages": messages,
            "max_tokens": limit,
            "temperature": 0.4,
            **engine.extra,
        }
        headers = {"Authorization": "Bearer " + engine.bearer, "Content-Type": "application/json"}
        # The runtime reference of a market job is the first 128 bits of its identity. A meter
        # signs for that job on that ledger; without both there is nothing to sign for.
        job = str(request.request_id).replace("-", "")
        if engine.meter and self.ledger and RUNTIME_REF.fullmatch(job):
            headers.update({"X-Meter-Job": job, "X-Meter-Ledger": "meter/" + self.ledger})
        if engine.meter:
            # The meter gives up on its engine when this caller does.
            headers["X-Meter-Timeout"] = f"{left:.1f}"
        outgoing = urllib.request.Request(
            engine.base_url + "/chat/completions", json.dumps(body).encode(), headers
        )
        started = time.monotonic()
        with self.lock:
            engine.active += 1
        try:
            with self.opener.open(outgoing, timeout=left) as response:
                if response.status != 200:
                    raise ValueError("engine_status")
                reply = json.loads(response.read(262_144))
            choice = reply["choices"][0]
            text = THINK.sub("", choice["message"]["content"] or "").strip()[:6000]
            if not text:
                raise ValueError("engine_empty")
            if choice.get("finish_reason") == "length":
                text = whole(text)
            usage = reply.get("usage") or {}
            receipt = (reply.get("meter") or {}).get("wire") if engine.meter else None
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
            # Covers timeouts, refusals and a closed tunnel. The secret never reaches a log.
            late = isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
            now = time.monotonic()
            with self.lock:
                engine.active -= 1
                engine.failed += 1
                engine.last_ok = False
                # One answer that missed its deadline says little about an engine that answered
                # others moments ago. Any other failure, or lateness without such an answer,
                # leaves the engine alone for a while.
                paused = not late or now - engine.last_success > PROOF_S
                if paused:
                    engine.down_until = now + PAUSE_S
            self.log(
                f"demo engine {engine.id} did not answer; simulated text until it does"
                if paused
                else f"demo engine {engine.id} was late for one request; simulated text for that one"
            )
            return None
        elapsed = round((time.monotonic() - started) * 1000)
        with self.lock:
            engine.active -= 1
            engine.served += 1
            engine.last_ok = True
            engine.last_ms = elapsed
            engine.last_success = time.monotonic()
        finish = choice.get("finish_reason")
        return BackendResult(
            request.request_id,
            request.attempt_id,
            request.provider_id,
            request.model_id,
            "mock",
            "completed",
            "completed",
            content=text,
            usage_source="estimated",
            measurements={
                "demo_engine": {
                    "id": engine.id,
                    "model": engine.label,
                    "gpu": engine.gpu,
                    "location": engine.location or self.location,
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                    "elapsed_ms": elapsed,
                },
                # The meter's signed count, for the market to verify and settle on.
                **({METER_RECEIPT: receipt} if type(receipt) is str else {}),
            },
            finish_reason=finish if finish in {"stop", "length"} else "stop",
        )

    def status(self):
        now = time.monotonic()
        with self.lock:
            return [engine.public(now) for engine in self.engines]
