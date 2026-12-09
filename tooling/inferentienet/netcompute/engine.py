"""A demonstration engine: real model text in the place of the mock runtime's fixed sentence.

The mock gateways answer every request with one simulated sentence. For a public
demonstration that is honest but mute. This backend asks a real model on a rented GPU for
the text instead, and changes nothing else:

* it stands in for the mock backend of the gateways of ONE profile, the auction's
  synthetic employee in the public class. The live session, the audited API and every
  other profile keep the mock backend, and the routing policy that excludes commercial
  hosts outside the EU is untouched;
* the execution mode stays ``mock`` and the usage stays the token estimate. Receipts,
  settlement and their checks are exactly those of the mock runtime: they do not attest
  that a physical GPU did the work, and the charge is not the engine's measured tokens;
* what the engine measured travels with the answer as ``measurements.demo_engine``, so
  that a caller can say which text was real;
* when no engine answers in time, the request gets the mock sentence. It never fails and
  never waits longer because an engine is gone.

The engines are reached over loopback only, through a tunnel the operator keeps. Their
host is outside the EU: nothing but synthetic, public demonstration text may go there, and
the caller has to tell its users so.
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
    "Handtekeningen zijn hybride: klassiek en post-quantum. Deze demo is synthetisch: fictieve credits "
    "en vier fictieve organisaties. Staat iets over NEDcompute hier niet, zeg dan dat het nog niet is "
    "vastgesteld; verzin niets. Antwoord in de taal van de vraag, kort en feitelijk."
)
# How long an engine may take and how much it may write, per priority of the request.
BUDGETS = {
    "kritiek": (2.6, 36, " Antwoord in een enkele korte zin."),
    "interactief": (8.0, 130, " Antwoord in hooguit vier zinnen."),
    "laag": (8.5, 160, " Antwoord beknopt."),
    "batch": (8.5, 160, " Antwoord beknopt."),
    "automatic": (8.5, 160, " Antwoord beknopt."),
}
DEFAULT = BUDGETS["interactief"]
THINK = re.compile(r"<think>.*?</think>", re.S)
SENTENCE = re.compile(r"[.!?](?=\s|$)")
PAUSE_S = 20  # an engine that failed is left alone this long
# A class with a deadline this short counts it from the moment the request was submitted:
# the time it waited for its block and its turn is the engine's time no longer.
DEADLINES = {"kritiek": 5.0}
SETTLE_S = 1.2  # what remains to be done after the engine: receipt and a block
PROBE_S = 30  # how often a watched engine is asked whether it is there


def whole(text):
    """An answer that hit its token limit, cut back to its last whole sentence."""
    ends = [match.end() for match in SENTENCE.finditer(text)]
    if ends and ends[-1] >= len(text) * 0.4:
        return text[: ends[-1]]
    return text.rstrip() + " …"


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
        }


def load(path):
    """Read the operator's private engine file. Loopback addresses only."""
    from ..secure_runtime.cluster import read_private

    try:
        raw = json.loads(read_private(path))
        location = raw.get("location", "gehuurde GPU buiten de EU")
        engines = []
        for row in raw["engines"]:
            url = urlsplit(row["base_url"])
            if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.username:
                raise EngineError("engine_must_be_loopback")
            if not row["bearer"] or not row["model"]:
                raise EngineError("engine_incomplete")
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
                )
            )
    except (OSError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, EngineError):
            raise
        raise EngineError("engine_file_unreadable") from None
    if not engines or type(location) is not str:
        raise EngineError("engine_file_unreadable")
    return engines, location[:64]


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

    # --- what the request's priority allows ---------------------------------------------
    @staticmethod
    def key(messages):
        return digest(messages)

    def hint(self, messages, priority):
        """The caller says which priority a request it is about to submit has."""
        with self.lock:
            if len(self.hints) > 512:
                self.hints.clear()
            self.hints[self.key(messages)] = (priority, time.monotonic())

    def forget(self, messages):
        with self.lock:
            self.hints.pop(self.key(messages), None)

    def order(self, site):
        """Engines of this site first, the others after them as a reserve."""
        now = time.monotonic()
        with self.lock:
            ready = [engine for engine in self.engines if now >= engine.down_until]
        return sorted(ready, key=lambda engine: site not in engine.sites)

    # --- the backend interface ----------------------------------------------------------
    def generate(self, request, timeout_s):
        try:
            with self.lock:
                priority, submitted = self.hints.get(self.key(request.messages), (None, None))
            budget, tokens, brevity = BUDGETS.get(priority, DEFAULT)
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
        limit = max(16, min(request.max_output_tokens, tokens, int((left - 0.8) * engine.tokens_per_s)))
        messages = list(request.messages)
        if messages[0]["role"] != "system":
            messages.insert(0, {"role": "system", "content": BRIEF + brevity})
        body = {
            "model": engine.model,
            "messages": messages,
            "max_tokens": limit,
            "temperature": 0.4,
            **engine.extra,
        }
        outgoing = urllib.request.Request(
            engine.base_url + "/chat/completions",
            json.dumps(body).encode(),
            {"Authorization": "Bearer " + engine.bearer, "Content-Type": "application/json"},
        )
        started = time.monotonic()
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
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            # Covers timeouts, refusals and a closed tunnel. The secret never reaches a log.
            with self.lock:
                engine.failed += 1
                engine.last_ok = False
                engine.down_until = time.monotonic() + PAUSE_S
            self.log(f"demo engine {engine.id} did not answer; simulated text until it does")
            return None
        elapsed = round((time.monotonic() - started) * 1000)
        with self.lock:
            engine.served += 1
            engine.last_ok = True
            engine.last_ms = elapsed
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
                    "location": self.location,
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                    "elapsed_ms": elapsed,
                }
            },
            finish_reason=finish if finish in {"stop", "length"} else "stop",
        )

    def status(self):
        now = time.monotonic()
        with self.lock:
            return [engine.public(now) for engine in self.engines]
