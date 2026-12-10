"""The demonstration engine: real text when an engine answers, the mock sentence when not."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from inferentienet.netcompute.auction import auction_profile
from inferentienet.netcompute.engine import (
    BRIEF,
    PATIENCE_S,
    URGENT,
    DemoEngine,
    Engine,
    EngineError,
    allowance,
    load,
    margin,
    weight,
    whole,
)
from inferentienet.providers.backends import BackendRequest

QUESTION = [{"role": "user", "content": "Wat is de hoofdstad van Nederland? (synthetische vraag)"}]


@contextmanager
def fake_engine(reply="Amsterdam is de hoofdstad.", *, status=200, delay=0.0, key="sleutel"):
    """An OpenAI-compatible endpoint on loopback that records what it was asked."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            ok = status == 200 and self.headers.get("Authorization") == "Bearer " + key
            data = b'{"data": []}'
            self.send_response(200 if ok else 401)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
            time.sleep(delay)
            ok = status == 200 and self.headers.get("Authorization") == "Bearer " + key
            answer = {
                "choices": [{"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 21, "completion_tokens": 7},
            }
            data = json.dumps(answer if ok else {"error": "refused"}).encode()
            try:
                self.send_response(200 if ok else (status if status != 200 else 401))
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass  # the caller gave up waiting

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", seen
        finally:
            server.shutdown()
            thread.join()


def engine(url, *, key="sleutel", sites=("min-rc1",), **options):
    return Engine("gpu0", url, "qwen-test", "Qwen-test", "RTX 5070 Ti", key, tuple(sites), **options)


def ask(backend, site="min-rc1", messages=QUESTION):
    request = BackendRequest("req-1", "att-1", "ministerie", site, "nl-middel-32b", messages, 256)
    return backend.generate(request, 10.0)


def test_a_reachable_engine_writes_the_answer_and_the_accounting_stays_the_mock_runtimes():
    with fake_engine("<think>even denken</think>Amsterdam is de hoofdstad.") as (url, seen):
        backend = DemoEngine([engine(url, extra={"top_p": 0.9})], "gehuurde GPU buiten de EU")
        backend.hint(QUESTION, "kritiek")
        result = ask(backend)
    assert result.content == "Amsterdam is de hoofdstad."  # reasoning text never reaches the answer
    # Receipts and settlement are bound to these; they stay what the mock runtime reports.
    assert (result.execution_mode, result.usage_source, result.state) == ("mock", "estimated", "completed")
    assert result.input_tokens_actual is None and result.output_tokens_actual is None
    measured = result.measurements["demo_engine"]
    assert (measured["model"], measured["gpu"]) == ("Qwen-test", "RTX 5070 Ti")
    assert measured["location"] == "gehuurde GPU buiten de EU"
    assert (measured["prompt_tokens"], measured["completion_tokens"]) == (21, 7) and measured[
        "elapsed_ms"
    ] >= 0
    # The engine got a brief, the credential and a limit that fits a five-second class.
    (call,) = seen
    assert call["path"] == "/v1/chat/completions" and call["auth"] == "Bearer sleutel"
    assert call["body"]["model"] == "qwen-test" and call["body"]["top_p"] == 0.9
    brief = {"role": "system", "content": BRIEF + URGENT["kritiek"][2]}
    assert call["body"]["messages"] == [brief, *QUESTION] and 16 <= call["body"]["max_tokens"] <= 36
    (shown,) = backend.status()
    assert shown == {
        "id": "gpu0",
        "label": "Qwen-test",
        "gpu": "RTX 5070 Ti",
        "sites": ["min-rc1"],
        "status": "online",
        "served": 1,
        "failed": 0,
        "last_ms": measured["elapsed_ms"],
        "meter": None,  # no meter in front of this engine: the accounting stays the estimate
        "location": None,  # no location of its own: the file's common one
    }


@pytest.mark.parametrize("fault", ["refused", "wrong_key", "empty", "slow", "gone"])
def test_a_request_gets_the_mock_sentence_when_no_engine_answers_in_time(fault):
    options = {
        "refused": {"status": 500},
        "wrong_key": {"key": "andere"},
        "empty": {"reply": "   "},
        "slow": {"delay": 4.0},
        "gone": {},
    }[fault]
    with fake_engine(**options) as (url, seen):
        if fault == "gone":
            url = "http://127.0.0.1:9/v1"  # nothing listens there
        backend = DemoEngine([engine(url)], "elders")
        backend.hint(QUESTION, "kritiek")  # three seconds at most
        started = time.monotonic()
        result = ask(backend)
        took = time.monotonic() - started
        assert result.content == "[gesimuleerd] Antwoord van min-rc1 (nl-middel-32b)."
        assert (result.execution_mode, result.usage_source, result.measurements) == (
            "mock",
            "estimated",
            None,
        )
        assert took < 3.8
        # The engine is left alone for a while: the next request does not wait for it again.
        assert backend.status()[0]["status"] == "paused" and backend.status()[0]["failed"] == 1
        before = len(seen)
        started = time.monotonic()
        assert ask(backend).content.startswith("[gesimuleerd]")
        assert time.monotonic() - started < 0.2 and len(seen) == before


def test_a_request_at_the_parsers_limit_goes_to_the_engine_without_a_brief():
    """The brief must never push a request over the bounds a gateway or a meter enforces."""
    from inferentienet.netcompute.engine import briefed

    short = briefed(QUESTION, " Antwoord beknopt.")
    assert short[0] == {"role": "system", "content": BRIEF + " Antwoord beknopt."} and short[1:] == QUESTION
    own = [{"role": "system", "content": "Eigen instructie."}, *QUESTION]
    assert briefed(own, "") == own
    full = [{"role": "user", "content": "x" * 15_500}]
    assert briefed(full, "") == full
    many = [{"role": "user" if i % 2 == 0 else "assistant", "content": "x"} for i in range(16)]
    assert briefed(many, "") == many
    # What is reserved: the briefed request, the answer that was asked for, and on top of it a
    # margin that grows with the request because an engine counts more input than the estimate.
    messages, limit = DemoEngine.prepare(QUESTION, "kritiek", 256)
    assert messages[0]["role"] == "system" and 36 < limit < 100
    assert limit == 36 + margin(weight(messages))
    assert DemoEngine.prepare(QUESTION, "kritiek", 8)[1] == 8 + margin(weight(messages))
    # Never beyond the bound of the gateways' parser.
    assert DemoEngine.prepare(full, "interactief", 256)[1] == 256
    assert DemoEngine.prepare(QUESTION, "batch", 256)[1] == 256


def test_the_output_limit_decides_the_length_and_spoed_stays_one_short_sentence():
    # Every priority but Spoed: the length that was asked, with the time and wording it needs.
    for priority in ("interactief", "laag", "batch", "automatic", None):
        short, medium, long = (allowance(priority, limit) for limit in (64, 128, 256))
        assert [row[1] for row in (short, medium, long)] == [64, 128, 256]
        assert short[0] < medium[0] < long[0] <= PATIENCE_S - 1.0
        assert len({short[2], medium[2], long[2]}) == 3
        assert allowance(priority) == medium  # no limit named: the ordinary length
        assert allowance(priority, 8) == (short[0], 8, short[2])
        assert allowance(priority, 100) == (medium[0], 100, medium[2])
        assert allowance(priority, 10_000) == long
    # Spoed keeps its deadline: one sentence, whatever length the slider is on.
    seconds, tokens, wording = URGENT["kritiek"]
    assert [allowance("kritiek", limit) for limit in (None, 64, 256)] == [(seconds, tokens, wording)] * 3
    assert allowance("kritiek", 8) == (seconds, 8, wording)
    # A request reserves the answer plus its margin; the wording of the brief follows the length.
    for limit, (_, _, wording) in zip((64, 128, 256), (short, medium, long), strict=True):
        messages, reserved = DemoEngine.prepare(QUESTION, "interactief", limit)
        assert messages[0]["content"] == BRIEF + wording
        assert reserved == min(256, limit + margin(weight(messages)))


def test_the_engine_writes_no_more_than_was_asked_and_leaves_the_margin_of_its_reservation():
    def written(priority, limit, seconds=30.0):
        with fake_engine("Een antwoord.") as (url, seen):
            backend = DemoEngine([engine(url, tokens_per_s=40)], "elders")
            messages, reserved = DemoEngine.prepare(QUESTION, priority, limit)
            backend.hint(messages, priority, limit)
            request = BackendRequest(
                "req-1", "att-1", "ministerie", "min-rc1", "nl-middel-32b", messages, reserved
            )
            assert backend.generate(request, seconds).content == "Een antwoord."
        (call,) = seen
        assert call["body"]["messages"] == messages
        return call["body"]["max_tokens"], reserved, margin(weight(messages))

    # Short and ordinary: exactly what was asked, with the whole margin left to settle on.
    for limit in (64, 128):
        wrote, reserved, room = written("interactief", limit)
        assert wrote == limit and reserved - wrote == room
    # Long: the reservation is at the parser's bound, so the answer leaves the margin free.
    wrote, reserved, room = written("batch", 256)
    assert reserved == 256 and wrote == 256 - room and wrote > 128
    # A site that gives an execution less time than the answer needs gets a shorter answer.
    assert written("batch", 256, seconds=5.0)[0] < 128
    # Spoed: at most its one sentence, also with the slider on long.
    assert written("kritiek", 256)[0] <= URGENT["kritiek"][1]


def test_the_engine_of_the_executing_site_comes_first_and_another_is_its_reserve():
    with fake_engine("van nul") as (first, seen_first), fake_engine("van een") as (second, seen_second):
        rows = [
            Engine("gpu0", first, "a", "A", "GPU", "sleutel", ("min-rc1",)),
            Engine("gpu1", second, "b", "B", "GPU", "sleutel", ("uvo-rc1",)),
        ]
        backend = DemoEngine(rows, "elders")
        assert ask(backend, "min-rc1").content == "van nul"
        assert ask(backend, "uvo-rc1").content == "van een"
        assert ask(backend, "prov-dc1").content == "van nul"  # no engine of its own: the first in the file
        assert (len(seen_first), len(seen_second)) == (2, 1)
    # With the first gone, its site is served by the other.
    with fake_engine("van een") as (second, _):
        rows = [
            Engine("gpu0", "http://127.0.0.1:9/v1", "a", "A", "GPU", "sleutel", ("min-rc1",)),
            Engine("gpu1", second, "b", "B", "GPU", "sleutel", ("uvo-rc1",)),
        ]
        backend = DemoEngine(rows, "elders")
        assert ask(backend, "min-rc1").content == "van een"
        assert [row["status"] for row in backend.status()] == ["paused", "online"]


def test_a_late_answer_does_not_pause_an_engine_that_answered_moments_ago():
    """Under a burst an urgent answer may miss its deadline; the engine still serves the others."""
    with fake_engine("snel") as (fast, _), fake_engine("traag", delay=4.0) as (slow, _):
        backend = DemoEngine([engine(fast)], "elders")
        (row,) = backend.engines
        assert ask(backend).content == "snel"  # the engine works
        row.base_url = slow  # and is then too slow for one urgent request
        backend.hint(QUESTION, "kritiek")
        assert ask(backend).content.startswith("[gesimuleerd]")
        assert backend.status()[0]["failed"] == 1 and backend.status()[0]["status"] != "paused"
        row.base_url = fast  # it is asked again at once
        backend.hint(QUESTION, "kritiek")  # a new urgent request, with its own five seconds
        assert ask(backend).content == "snel"
        # Lateness without a recent answer leaves the engine alone, as any other failure does.
        row.base_url, row.last_success = slow, time.monotonic() - 60
        backend.hint(QUESTION, "kritiek")
        assert ask(backend).content.startswith("[gesimuleerd]")
        assert backend.status()[0]["status"] == "paused" and row.active == 0


def test_a_busy_engine_yields_to_one_with_fewer_requests_in_flight():
    with fake_engine("van nul") as (first, _), fake_engine("van een") as (second, _):
        rows = [
            Engine("gpu0", first, "a", "A", "GPU", "sleutel", ("min-rc1",)),
            Engine("gpu1", second, "b", "B", "GPU", "sleutel", ("uvo-rc1",)),
        ]
        backend = DemoEngine(rows, "elders")
        assert ask(backend, "min-rc1").content == "van nul"
        rows[0].active = 4  # four requests in flight at the site's own engine
        assert ask(backend, "min-rc1").content == "van een"
        rows[1].active = 4  # both busy: the site's own again
        assert ask(backend, "min-rc1").content == "van nul"
        assert (rows[0].active, rows[1].active) == (4, 4)  # every request left the count as it found it


def test_every_engine_says_where_it_is_and_its_answers_carry_that(tmp_path):
    """Engines in and outside the EU in one file: an answer names the place of the engine that wrote it."""
    with fake_engine("uit Duitsland") as (german, _), fake_engine("van elders") as (other, _):
        rows = [
            {"id": "de0", "base_url": german, "model": "a", "bearer": "sleutel", "sites": ["min-rc1"],
             "location": "gehuurde GPU in Duitsland"},
            {"id": "gpu0", "base_url": other, "model": "b", "bearer": "sleutel", "sites": []},
        ]  # fmt: skip
        path = tmp_path / "engines.json"
        path.write_text(json.dumps({"engines": rows, "location": "gehuurde GPU buiten de EU"}))
        path.chmod(0o600)
        engines, common = load(path)
        assert [row.location for row in engines] == ["gehuurde GPU in Duitsland", "gehuurde GPU buiten de EU"]
        backend = DemoEngine(engines, common)
        first = ask(backend, "min-rc1")
        assert first.content == "uit Duitsland"
        assert first.measurements["demo_engine"]["location"] == "gehuurde GPU in Duitsland"
        engines[0].active = 4  # busy: the reserve without a site of its own answers
        second = ask(backend, "min-rc1")
        assert second.measurements["demo_engine"]["location"] == "gehuurde GPU buiten de EU"
        assert [row["location"] for row in backend.status()] == [engines[0].location, engines[1].location]
        for bad in ("", "   ", 7):
            path.write_text(json.dumps({"engines": [{**rows[0], "location": bad}]}))
            with pytest.raises(EngineError):
                load(path)


def test_the_engine_file_is_private_and_names_loopback_addresses_only(tmp_path):
    def write(rows, mode=0o600):
        path = tmp_path / "engines.json"
        path.write_text(json.dumps({"engines": rows, "location": "gehuurde GPU buiten de EU"}))
        path.chmod(mode)
        return path

    good = {
        "id": "gpu0",
        "base_url": "http://127.0.0.1:18200/v1/",
        "model": "m",
        "bearer": "geheim",
        "label": "Qwen",
        "gpu": "RTX",
        "sites": ["min-rc1"],
        "tokens_per_s": 18,
    }
    rows, location = load(write([good]))
    assert location == "gehuurde GPU buiten de EU"
    assert (rows[0].base_url, rows[0].sites, rows[0].tokens_per_s) == (
        "http://127.0.0.1:18200/v1",
        ("min-rc1",),
        18.0,
    )
    assert "geheim" not in json.dumps(DemoEngine(rows, location).status())
    for bad in (
        {**good, "base_url": "https://voorbeeld.example/v1"},
        {**good, "base_url": "http://10.0.0.5:8000/v1"},
        {**good, "base_url": "http://gebruiker@127.0.0.1:8000/v1"},
        {**good, "bearer": ""},
    ):
        with pytest.raises(EngineError):
            load(write([bad]))
    with pytest.raises(EngineError):
        load(write([]))
    with pytest.raises(EngineError):
        load(write([good], mode=0o644))  # readable by others


def test_the_auction_settles_a_request_whose_answer_a_real_engine_wrote(tmp_path):
    with fake_engine("Dit is een echt modelantwoord.") as (url, seen):
        row = {
            "id": "gpu0",
            "base_url": url,
            "model": "qwen-test",
            "label": "Qwen-test",
            "gpu": "RTX 5070 Ti",
            "bearer": "sleutel",
            "sites": ["min-rc1"],
        }
        path = tmp_path / "engines.json"
        path.write_text(json.dumps({"engines": [row], "location": "gehuurde GPU buiten de EU"}))
        path.chmod(0o600)
        with auction_profile(tmp_path / "market", interval_ms=100, engines=path) as auction:
            completion, job = auction.complete(QUESTION, "interactief")
            assert completion["choices"][0]["message"]["content"] == "Dit is een echt modelantwoord."
            # Certified, executed and settled exactly as a mock execution is.
            assert job["state"] == "SETTLED" and job["cost"] >= 1 and completion["execution_mode"] == "mock"
            assert completion["usage"]["usage_source"] == "estimated"
            footer = auction.footer(job, completion)
            lead = "Antwoord · Qwen-test op een RTX 5070 Ti (gehuurde GPU buiten de EU) · 7 tokens"
            assert footer.startswith(lead) and "\nVeiling · prioriteit Normaal (1×)" in footer
            assert seen[-1]["body"]["messages"][-1] == QUESTION[0]
            assert auction.snapshot()["engines"][0]["status"] == "online"
    # The engine is gone: the same request is still served, settled, and labelled as simulated.
    with auction_profile(tmp_path / "market-2", interval_ms=100, engines=path) as auction:
        completion, job = auction.complete(QUESTION, "interactief")
        assert completion["choices"][0]["message"]["content"].startswith("[gesimuleerd]")
        assert job["state"] == "SETTLED" and auction.source(completion) is None
        assert auction.footer(job, completion).startswith("Veiling · ")
    # A deployment that wants real answers only refuses instead: nothing is bid or charged.
    from inferentienet.netcompute.auction import Refused

    with auction_profile(tmp_path / "market-3", interval_ms=100, engines=path, real_only=True) as auction:
        before = auction.account()["remaining_spendable"]
        with pytest.raises(Refused) as refusal:
            auction.complete(QUESTION, "interactief")
        assert refusal.value.code == "engines_unavailable"
        assert auction.account()["remaining_spendable"] == before and auction.snapshot()["jobs"] == []


def test_a_conversation_comes_back_without_the_receipts_under_its_earlier_answers():
    from inferentienet.netcompute.auction import RECEIPT_HEAD, RECEIPT_RULE, Auction

    receipt = RECEIPT_RULE + RECEIPT_HEAD + " · Openbaar · Normaal (1×) · 34 credits"
    talk = [
        {"role": "system", "content": "Kort."},
        {"role": "user", "content": "Wat is een blok?" + receipt},  # what a visitor typed stays
        {"role": "assistant", "content": "Een blok sluit elke 500 ms." + receipt},
        {"role": "user", "content": "En dan?"},
        # An answer in which the engine wrote a receipt of its own above the real one.
        {"role": "assistant", "content": "Dan volgt het volgende." + receipt + receipt},
        {"role": "assistant", "content": "Zonder bonnetje."},
    ]
    cleaned = Auction.without_receipts(talk)
    assert [message["content"] for message in cleaned] == [
        "Kort.",
        "Wat is een blok?" + receipt,
        "Een blok sluit elke 500 ms.",
        "En dan?",
        "Dan volgt het volgende.",
        "Zonder bonnetje.",
    ]
    assert [message["role"] for message in cleaned] == [message["role"] for message in talk]
    assert talk[2]["content"].endswith("34 credits")  # the caller's list is not changed


def test_an_answer_that_hit_its_limit_ends_on_a_whole_sentence():
    assert whole("Een zin. Nog een zin! En een halve") == "Een zin. Nog een zin!"
    assert whole("Versie 2.5 is uit. De rest volgt la") == "Versie 2.5 is uit."
    # Without a sentence end the last word goes too: the limit usually falls inside it.
    assert whole("Geen enkel zinseinde in dit lange stuk tek") == "Geen enkel zinseinde in dit lange stuk …"
    assert whole("In de veiling sluit elke 500 ms een blo") == "In de veiling sluit elke 500 ms een …"
    assert whole("Eerst dit, dan da") == "Eerst dit, dan …" and whole("Eerst dit, da") == "Eerst dit …"
    assert whole("Onafgebrokenwoord") == "Onafgebrokenwoord …"
    # A first sentence that is only a small part of the text is not all that is kept.
    assert whole("Ja. " + "woord " * 30).endswith(" …")


def test_a_watched_engine_is_skipped_while_it_is_gone_and_used_again_when_it_is_back():
    with fake_engine("er weer") as (url, seen):
        backend = DemoEngine([engine(url)], "elders")
        (row,) = backend.engines
        assert backend.probe(row) is True
        # What the watch does with a probe's finding: gone means skipped without waiting ...
        row.reachable, row.down_until = False, time.monotonic() + 60
        started = time.monotonic()
        assert ask(backend).content.startswith("[gesimuleerd]") and time.monotonic() - started < 0.2
        assert backend.status()[0]["status"] == "paused" and not seen
        # ... and back means used at once, and shown as reachable before it served anything.
        row.reachable, row.down_until = True, 0.0
        assert backend.status()[0]["status"] == "online"
        assert ask(backend).content == "er weer"
    assert backend.probe(row) is False  # nothing listens any more
    wrong = DemoEngine([engine("http://127.0.0.1:9/v1")], "elders", watch=True)
    try:
        deadline = time.monotonic() + 5
        while wrong.engines[0].reachable is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert wrong.status()[0]["status"] == "paused" and wrong.engines[0].reachable is False
    finally:
        wrong.close()


def test_an_urgent_request_that_waited_for_its_turn_leaves_the_engine_less_time_or_none():
    with fake_engine("op tijd", delay=0.3) as (url, seen):
        backend = DemoEngine([engine(url)], "elders")
        backend.hint(QUESTION, "kritiek")
        assert ask(backend).content == "op tijd"
        # Submitted four seconds ago: of its five seconds nothing is left for an engine.
        backend.hints[backend.key(QUESTION)] = ("kritiek", time.monotonic() - 4.0, None)
        started = time.monotonic()
        assert ask(backend).content.startswith("[gesimuleerd]") and time.monotonic() - started < 0.2
        assert len(seen) == 1 and backend.status()[0]["failed"] == 0  # not asked, so not blamed
        # A class without such a deadline is not hurried by its wait.
        backend.hints[backend.key(QUESTION)] = ("laag", time.monotonic() - 60.0, None)
        assert ask(backend).content == "op tijd"


def test_an_answer_that_arrives_after_its_deadline_is_still_delivered():
    """A job is UNKNOWN between its deadline and its late receipt; the caller keeps waiting."""
    from threading import Condition, RLock
    from types import SimpleNamespace

    from inferentienet.netcompute.auction import Auction

    views = [
        {"id": "h", "state": "DISPATCHED"},
        {"id": "h", "state": "UNKNOWN"},
        {
            "id": "h",
            "state": "SETTLED",
            "completion": {"choices": [{"message": {"content": "laat maar goed"}}]},
        },
    ]
    lock = RLock()
    service = SimpleNamespace(
        submit=lambda profile, body, headers: "h",
        status=lambda profile, handle, completion=False: views.pop(0) if len(views) > 1 else views[0],
    )
    auction = object.__new__(Auction)
    auction.service, auction.profile, auction.wait_s = service, None, 5
    auction.seq = SimpleNamespace(changed=Condition(lock), lock=lock)
    completion, job = auction.bid({"model": "auto", "messages": QUESTION, "max_tokens": 8}, "kritiek")
    assert job["state"] == "SETTLED" and completion["choices"][0]["message"]["content"] == "laat maar goed"


def test_the_api_names_the_engine_and_says_once_where_a_real_answer_came_from(tmp_path):
    from confidential_audit_support import toolchain

    from inferentienet.httpjson import request_json
    from inferentienet.netcompute.api import REAL_ANSWER, api_profile
    from inferentienet.netcompute.auction import PREFIX

    zk = toolchain()
    with fake_engine("Een echt antwoord.") as (url, seen):
        row = {
            "id": "gpu0",
            "base_url": url,
            "model": "qwen-test",
            "label": "Qwen-test",
            "gpu": "RTX 5070 Ti",
            "bearer": "sleutel",
            "sites": ["min-rc1"],
        }
        path = tmp_path / "engines.json"
        path.write_text(json.dumps({"engines": [row], "location": "gehuurde GPU buiten de EU"}))
        path.chmod(0o600)
        with (
            auction_profile(tmp_path / "market", interval_ms=100, engines=path) as auction,
            api_profile(tmp_path / "api", zk.binary, zk.artifacts, auction=auction) as (_, api, key),
        ):
            auth = {"Authorization": "Bearer " + key}
            body = {"model": PREFIX + "normaal", "messages": QUESTION, "max_tokens": 64}
            status, first, _ = request_json(api + "/v1/chat/completions", body, auth, timeout=60)
            text = first["choices"][0]["message"]["content"]
            assert status == 200 and first["simulated"] is False
            assert text.startswith("Een echt antwoord.\n\nAntwoord · Qwen-test op een RTX 5070 Ti")
            notice = REAL_ANSWER.format(location="gehuurde GPU buiten de EU")
            assert "\nVeiling · prioriteit Normaal (1×)" in text and text.endswith(notice)
            assert "{" not in text
            # Later in the same conversation the footer stays, the notice is not repeated.
            said = {"role": "assistant", "content": "Een echt antwoord."}
            again = {**body, "messages": [*QUESTION, said, {"role": "user", "content": "En verder?"}]}
            status, second, _ = request_json(api + "/v1/chat/completions", again, auth, timeout=60)
            later = second["choices"][0]["message"]["content"]
            assert status == 200 and "Antwoord · Qwen-test" in later and "Let op · " not in later
            # A chat gets a receipt under its answer and sends that answer back as the
            # conversation. The engine then reads what was said, never the receipt: it would
            # copy one, and every turn would pay for the receipts before it.
            chat = {**body, "metadata": {"userID": "nedchat_test"}}
            status, told, _ = request_json(api + "/v1/chat/completions", chat, auth, timeout=60)
            shown = told["choices"][0]["message"]["content"]
            assert status == 200 and shown.startswith(
                "Een echt antwoord.\n\n---\n\n**NEDcompute · Afgerond**"
            )
            turn = [
                *QUESTION,
                {"role": "assistant", "content": shown},
                {"role": "user", "content": "En verder?"},
            ]
            status, _, _ = request_json(
                api + "/v1/chat/completions", {**chat, "messages": turn}, auth, timeout=60
            )
            read = seen[-1]["body"]["messages"]
            assert status == 200 and [message["role"] for message in read] == [
                "system",
                "user",
                "assistant",
                "user",
            ]
            assert read[2]["content"] == "Een echt antwoord." and "NEDcompute · Afgerond" not in json.dumps(
                read
            )
            # Each site of this market runs as many executions at once as it offers: an engine
            # takes seconds, and dispatched work must not wait behind its own site.
            receivers = [rt for gateway in auction.service.gateways.values() for rt in gateway.local.values()]
            assert receivers and all(rt.concurrency == 4 and len(rt.workers) == 4 for rt in receivers)
            receivers[0].widen(2)  # never narrowed
            assert receivers[0].concurrency == 4 and len(receivers[0].workers) == 4

            # When the auction does not serve a request, a chat reads what happened and what was
            # charged; any other client gets the refusal as a status and a code.
            from inferentienet.netcompute import api as front
            from inferentienet.netcompute.auction import Refused

            outcomes = {
                "expired": (front.NOT_ALLOCATED, 409, "opdracht_verlopen_zonder_toewijzing"),
                "disputed": (front.NOT_FINISHED, 409, "veiling_geweigerd_disputed"),
                "still_waiting": (front.STILL_WAITING, 504, "veiling_wacht_nog_op_capaciteit"),
                "budget_limit": (front.LIMIT_REACHED, 429, "creditlimiet_van_de_medewerker_bereikt"),
            }
            served = auction.complete
            try:
                for reason, (sentence, refusal, code) in outcomes.items():

                    def refuse(*_, reason=reason, **__):
                        raise Refused(reason)

                    auction.complete = refuse
                    chat = {**body, "metadata": {"userID": "nedchat_synthetisch"}}
                    status, said, headers = request_json(api + "/v1/chat/completions", chat, auth, timeout=30)
                    assert status == 200 and said["choices"][0]["message"]["content"] == sentence
                    assert said["simulated"] is True and headers["x-nedcompute-auction-refusal"] == reason
                    status, error, _ = request_json(api + "/v1/chat/completions", body, auth, timeout=30)
                    assert status == refusal and error["error"]["code"] == code
            finally:
                auction.complete = served
