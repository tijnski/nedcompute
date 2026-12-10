"""Measured settlement: a meter on the engine's host signs the tokens, the ledger settles on them."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from inferentienet.block_market.policy import charge
from inferentienet.block_market.state import (
    ESTIMATED,
    METERED,
    meter_digest,
    meter_roster,
    metered,
    prompt_commitment,
)
from inferentienet.httpjson import request_json
from inferentienet.model import load_world
from inferentienet.netcompute import meter as metering
from inferentienet.netcompute.auction import auction_profile
from inferentienet.netcompute.engine import BRIEF, DemoEngine, EngineError, allowance, load
from inferentienet.onchain_market.market import accounting_units
from inferentienet.onchain_market.protocol import MarketRejected
from inferentienet.post_quantum.signing import HybridPublicKey, verify_signature

QUESTION = [{"role": "user", "content": "Wat is de hoofdstad van Nederland? (synthetische vraag)"}]
LEDGER = "meter/" + "ab" * 32
JOB = "0123456789abcdef" * 2
KEY = "Bearer sleutel"


@contextmanager
def fake_engine(reply="Amsterdam.", *, usage=(412, 9), key=KEY, delay=0.0):
    """An OpenAI-compatible engine on loopback that reports the usage it is told to."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def answer(self, status, value):
            data = json.dumps(value).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass  # the caller gave up waiting

        def do_GET(self):
            ok = self.headers.get("Authorization") == key
            self.answer(200 if ok else 401, {"data": []})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            time.sleep(delay)
            if self.headers.get("Authorization") != key:
                self.answer(401, {"error": "refused"})
                return
            said = {"role": "assistant", "content": reply}
            value = {"choices": [{"message": said, "finish_reason": "stop"}]}
            if usage is not None:
                value["usage"] = {"prompt_tokens": usage[0], "completion_tokens": usage[1]}
            self.answer(200, value)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", seen
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def meter_service(state, engine_url, identifier="gpu0", model="qwen-test"):
    """A meter in front of ``engine_url``. Yields ``(url, public record, meter)``."""
    record = metering.enroll(state, identifier, model, "Qwen-test", "RTX 5070 Ti")
    signer, kept = metering.load(state)
    meter = metering.Meter(signer, kept, engine_url)
    with metering.serve(meter, 0) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", record, meter
        finally:
            server.shutdown()
            thread.join()


def body(**changes):
    return {"model": "qwen-test", "messages": QUESTION, "max_tokens": 32, **changes}


def public(record):
    return HybridPublicKey(
        record["issuer"], bytes.fromhex(record["ed25519"]), bytes.fromhex(record["mldsa65"])
    )


def test_a_meter_signs_for_the_job_the_ledger_and_the_tokens_its_engine_reported(tmp_path):
    with (
        fake_engine("<think>x</think>Amsterdam.") as (engine, seen),
        meter_service(tmp_path / "m", engine) as (_, record, meter),
    ):
        before = int(time.time() * 1000)
        answer = meter.complete(body(temperature=0.4), KEY, JOB, LEDGER)
        # The engine's answer comes back whole, with the receipt next to it.
        assert answer["choices"][0]["message"]["content"] == "<think>x</think>Amsterdam."
        assert seen == [body(temperature=0.4, stream=False)]
        sealed = verify_signature(
            answer["meter"]["wire"].encode("ascii"),
            public(record),
            expected_kind="inference_receipt",
            expected_issuer="meter-gpu0",
            expected_audience=LEDGER,
        )
        claim = sealed["payload"]
        assert claim == answer["meter"]["claim"] and sealed["message_id"] == JOB
        assert (claim["job"], claim["model"], claim["input_tokens"], claim["output_tokens"]) == (
            JOB,
            "qwen-test",
            412,
            9,
        )
        # The ledger and the meter, which share no code on the engine's host, agree on the digest.
        assert claim["prompt"] == metering.prompt_commitment(QUESTION) == prompt_commitment(QUESTION)
        assert prompt_commitment([*QUESTION, {"role": "user", "content": "x"}]) != claim["prompt"]
        assert claim["result"] == metering.result_digest("<think>x</think>Amsterdam.")
        assert before <= claim["started_ms"] <= claim["finished_ms"] <= int(time.time() * 1000)
        # Without a job and a ledger there is nothing to sign for: the answer comes back bare.
        bare = meter.complete(body(), KEY)
        assert "meter" not in bare and bare["usage"]["prompt_tokens"] == 412 and meter.signed == 1
        # The key is created once and kept private; enrolling again names the same key.
        assert metering.enroll(tmp_path / "m", "gpu0", "qwen-test", "Qwen-test") == record
        for other in (("gpu1", "qwen-test"), ("gpu0", "ander-model")):
            with pytest.raises(metering.MeterError):  # another meter needs its own directory
                metering.enroll(tmp_path / "m", *other, "Qwen-test")
        assert (tmp_path / "m" / "meter.json").stat().st_mode & 0o077 == 0
        assert "ed25519" in record and record["gpu"] == "RTX 5070 Ti" and meter.signed == 1


@pytest.mark.parametrize(
    ("request_body", "job", "ledger", "status"),
    [
        (body(model="ander-model"), JOB, LEDGER, 404),
        (body(max_tokens=257), JOB, LEDGER, 400),
        (body(stream=True), JOB, LEDGER, 400),
        (body(tools=[]), JOB, LEDGER, 400),
        (body(messages=[]), JOB, LEDGER, 400),
        (body(messages=[{"role": "tool", "content": "x"}]), JOB, LEDGER, 400),
        (body(messages=[{"role": "user", "content": "x" * 16_001}]), JOB, LEDGER, 400),
        (body(), None, LEDGER, 400),
        (body(), "kort", LEDGER, 400),
        (body(), JOB, None, 400),
        (body(), JOB, "market/" + "ab" * 32, 400),
    ],
)
def test_a_meter_signs_nothing_outside_its_bounds(tmp_path, request_body, job, ledger, status):
    with fake_engine() as (engine, seen), meter_service(tmp_path / "m", engine) as (_, _, meter):
        with pytest.raises(metering.MeterError) as refused:
            meter.complete(request_body, KEY, job, ledger)
        assert refused.value.status == status and not seen and meter.signed == 0


def test_an_answer_without_a_usable_count_or_from_a_refusing_engine_gets_no_receipt(tmp_path):
    for usage in (None, (412, 33), (0, 9)):  # no usage; more output than was allowed; no input at all
        with (
            fake_engine(usage=usage) as (engine, _),
            meter_service(tmp_path / str(usage), engine) as (
                _,
                _,
                meter,
            ),
        ):
            with pytest.raises(metering.MeterError) as refused:
                meter.complete(body(), KEY, JOB, LEDGER)
            assert (refused.value.status, refused.value.code) == (502, "engine_reported_no_usage")
    with fake_engine() as (engine, _), meter_service(tmp_path / "key", engine) as (url, _, meter):
        # The engine decides about the credential; the meter passes its refusal on, unsigned.
        with pytest.raises(metering.MeterError) as refused:
            meter.complete(body(), "Bearer andere", JOB, LEDGER)
        assert refused.value.status == 401 and meter.signed == 0
        assert request_json(url + "/models", None, {"Authorization": "Bearer andere"}, timeout=5)[0] == 401
        assert request_json(url + "/models", None, {"Authorization": KEY}, timeout=5)[0] == 200
    with pytest.raises(metering.MeterError):
        metering.Meter(*metering.load(tmp_path / "key"), "http://10.0.0.5:8000/v1")


def test_a_meter_gives_up_on_its_engine_when_its_caller_does(tmp_path):
    with fake_engine(delay=1.5) as (engine, _), meter_service(tmp_path / "m", engine) as (_, _, meter):
        started = time.monotonic()
        with pytest.raises(metering.MeterError) as refused:
            meter.complete(body(), KEY, JOB, LEDGER, timeout_s=0.5)
        assert refused.value.status == 502 and time.monotonic() - started < 1.2 and meter.signed == 0
    assert metering.patience("2.5") == 2.5 and metering.patience(None) is None
    assert [metering.patience(value) for value in ("x", "0", "9999", "nan")] == [None] * 4


def ledger_state(record, sites=("min-rc1",)):
    row = {key: record[key] for key in ("ed25519", "mldsa65", "model", "gpu")}
    return {"meters": {record["issuer"]: {**row, "sites": sorted(sites)}}}


def test_the_ledger_takes_a_measured_count_only_from_an_enrolled_meter_for_this_job(tmp_path):
    chain = LEDGER.removeprefix("meter/")
    with fake_engine() as (engine, _), meter_service(tmp_path / "m", engine) as (_, record, meter):
        wire = meter.complete(body(), KEY, JOB, LEDGER)["meter"]["wire"]
        other = meter.complete(body(), KEY, "f" * 32, LEDGER)["meter"]["wire"]
    now = int(time.time() * 1000)
    job = {
        "job": JOB + "9" * 32,
        "site": "min-rc1",
        "output": 32,
        "dispatched_ms": now - 2_000,
        "prompt": prompt_commitment(QUESTION),  # what the employee's signed bid committed to
    }
    state = ledger_state(record)
    assert metered(state, chain, job, wire, now) == (412, 9)
    # Later blocks accept what an earlier moment accepted.
    assert metered(state, chain, job, wire, now + 3_600_000) == (412, 9)

    def refused(reason, *, state=state, chain=chain, job=job, wire=wire, now=now):
        with pytest.raises(MarketRejected) as error:
            metered(state, chain, job, wire, now)
        assert str(error.value) == reason, error.value

    refused("meter_not_enrolled", state={})
    refused("meter_not_enrolled", state=ledger_state(record, ("uvo-rc1",)))
    refused("invalid_meter_receipt", chain="cd" * 32)  # signed for another ledger
    refused("invalid_meter_binding", wire=other)  # signed for another job
    # A receipt for another request than the one that was bid for, under this job's name: a
    # padded prompt would raise the count, so the bid's commitment decides.
    padded = prompt_commitment([{"role": "user", "content": "opvulling " * 500}, *QUESTION])
    refused("invalid_meter_binding", job={**job, "prompt": padded})
    refused("invalid_meter_binding", job={key: value for key, value in job.items() if key != "prompt"})
    refused("invalid_meter_binding", state=ledger_state({**record, "model": "ander-model"}))
    refused("invalid_meter_receipt", wire=wire.replace('"input_tokens":412', '"input_tokens":4'))
    refused("invalid_meter_receipt", wire="[" * 4000)
    refused("meter_receipt_required", wire=None)
    refused("meter_receipt_required", wire="x" * 8193)
    refused("invalid_integer", job={**job, "output": 8})  # more output than the job reserved
    refused("invalid_integer", job={**job, "dispatched_ms": now + 60_000})  # measured before its dispatch
    refused("invalid_meter_binding", now=now - 60_000)  # a receipt from the future
    # Another meter's key under this meter's name does not verify.
    stranger = metering.enroll(tmp_path / "other", "gpu0", "qwen-test", "Qwen-test")
    refused("invalid_meter_receipt", state=ledger_state(stranger))
    assert len(meter_digest(wire)) == 64


def test_a_genesis_enrolls_meters_for_its_own_provider_sites_only(tmp_path):
    record = metering.enroll(tmp_path / "m", "gpu0", "qwen-test", "Qwen-test", "RTX 5070 Ti")
    actors = {"provider-min-rc1": {"role": "provider", "site": "min-rc1"}, "admin": {"role": "org_admin"}}
    row = ledger_state(record)["meters"]["meter-gpu0"]

    def roster(meters):
        return meter_roster({"actors": actors, "meters": meters})

    assert roster({"meter-gpu0": row}) == {"meter-gpu0": row}
    for bad in (
        {},
        {"Meter GPU": row},
        {"meter-gpu0": {**row, "sites": ["uvo-rc1"]}},
        {"meter-gpu0": {**row, "sites": []}},
        {"meter-gpu0": {**row, "ed25519": "00"}},
        {"meter-gpu0": {**row, "mldsa65": "zz"}},
        {"meter-gpu0": {**row, "bearer": "geheim"}},
        {"meter-gpu0": {**row, "model": ""}},
    ):
        with pytest.raises(MarketRejected):
            roster(bad)


def engine_file(tmp_path, url, record=None, **changes):
    row = {
        "id": "gpu0",
        "base_url": url,
        "model": "qwen-test",
        "label": "Qwen-test",
        "gpu": "RTX 5070 Ti",
        "bearer": "sleutel",
        "sites": ["min-rc1"],
        **changes,
    }
    if record is not None:
        row["meter"] = {key: record[key] for key in ("issuer", "ed25519", "mldsa65")}
    path = tmp_path / f"engines-{len(list(tmp_path.glob('engines-*')))}.json"
    path.write_text(json.dumps({"engines": [row], "location": "gehuurde GPU buiten de EU"}))
    path.chmod(0o600)
    return path


def test_the_market_settles_on_the_tokens_the_meter_measured_and_signed(tmp_path):
    world = load_world()
    with (
        fake_engine("Dit is een echt modelantwoord.") as (engine, seen),
        meter_service(tmp_path / "meter", engine) as (url, record, meter),
    ):
        path = engine_file(tmp_path, url, record)
        with auction_profile(tmp_path / "market", interval_ms=100, engines=path) as auction:
            completion, job = auction.complete(QUESTION, "interactief")
            assert completion["choices"][0]["message"]["content"] == "Dit is een echt modelantwoord."
            # The engine read the brief, and the request that was reserved contains it.
            # No length was asked for: the ordinary one, and the brief says so.
            brief = {"role": "system", "content": BRIEF + allowance("interactief")[2]}
            assert seen[-1]["messages"] == [brief, *QUESTION]
            # Settled on the meter's count: 412 tokens in, 9 out, not the estimate.
            model = world.network.models[job["model_id"]]
            units = accounting_units(model, 412, 9)
            assert job["state"] == "SETTLED" and job["usage"] == {
                "source": METERED,
                "input_tokens": 412,
                "output_tokens": 9,
                "units": units,
                "meter": job["usage"]["meter"],
            }
            with auction.seq.lock:
                kept = auction.seq.state["jobs"][job["job_id"]]
                assert kept["cost"] == job["cost"] == charge(units, kept["unit_price"])
                assert kept["refund"] == kept["escrow"] - kept["cost"] and units <= kept["work"]
                # The ledger keeps the digest of the meter's receipt, not the receipt itself.
                assert "meter_wire" not in kept["receipt"] and len(kept["receipt"]["meter"]) == 64
                assert auction.seq.state["meters"]["meter-gpu0"]["model"] == "qwen-test"
            assert kept["receipt"]["meter"] == meter_digest(completion["measurements"]["meter_receipt"])
            # The bid committed to the request, brief included, and the meter signed for that one.
            assert kept["prompt"] == prompt_commitment([brief, *QUESTION])
            assert meter.signed == 1
            footer = auction.footer(job, completion).splitlines()
            assert footer[0].startswith("Antwoord · Qwen-test op een RTX 5070 Ti (gehuurde GPU buiten de EU)")
            assert footer[1] == (
                "Bonnetje · gemeten door de GPU-worker: 412 tokens in, 9 uit · ondertekend met de sleutel"
                " van de worker (hybride) en gecontroleerd door de validators"
            )
            assert footer[2].startswith("Veiling · prioriteit Normaal (1×)") and "aanbieder " in footer[2]
            assert " afgerekend op de gemeten tokens · " in footer[2]
            shown = auction.snapshot()
            assert shown["jobs"][0]["usage"] == METERED and shown["engines"][0]["meter"] == "meter-gpu0"
            # An urgent request is measured and settled the same way.
            _, urgent = auction.complete(QUESTION, "kritiek")
            assert urgent["state"] == "SETTLED" and urgent["usage"]["source"] == METERED


def test_a_count_that_does_not_fit_the_reservation_leaves_the_estimate_in_place(tmp_path):
    # The engine claims far more input than the request could hold: more work than was reserved.
    with (
        fake_engine("Een antwoord.", usage=(30_000, 9)) as (engine, _),
        meter_service(tmp_path / "meter", engine) as (url, record, meter),
    ):
        path = engine_file(tmp_path, url, record)
        with auction_profile(tmp_path / "market", interval_ms=100, engines=path) as auction:
            completion, job = auction.complete(QUESTION, "interactief")
            assert job["state"] == "SETTLED" and meter.signed == 1
            assert job["usage"]["source"] == ESTIMATED and "meter" not in job["usage"]
            footer = auction.footer(job, completion)
            assert "Bonnetje" not in footer and " afgerekend op een schatting · " in footer


def test_a_receipt_of_a_meter_the_genesis_does_not_know_is_not_settled_on(tmp_path):
    with (
        fake_engine("Een antwoord.") as (engine, _),
        meter_service(tmp_path / "meter", engine) as (
            url,
            record,
            _,
        ),
    ):
        # The operator's file names another key than the one the meter signs with.
        stranger = metering.enroll(tmp_path / "other", "gpu0", "qwen-test", "Qwen-test")
        path = engine_file(tmp_path, url, stranger)
        with auction_profile(tmp_path / "market", interval_ms=100, engines=path) as auction:
            completion, job = auction.complete(QUESTION, "interactief")
            assert completion["choices"][0]["message"]["content"] == "Een antwoord."
            assert job["state"] == "SETTLED" and job["usage"]["source"] == ESTIMATED
        # An existing enrollment keeps its meters: starting it with other ones is refused, not
        # silently settled on estimates.
        with pytest.raises(MarketRejected, match="meters_differ_from_the_existing_enrollment"):
            with auction_profile(
                tmp_path / "market", interval_ms=100, engines=engine_file(tmp_path, url, record)
            ):
                pass
        # Without a meter in the file there is no roster, and the engine asks for no receipt.
        bare = engine_file(tmp_path, url)
        rows, location = load(bare)
        assert DemoEngine(rows, location).meters(["min-rc1"]) == {}
        with pytest.raises(EngineError):
            load(engine_file(tmp_path, url, meter={"issuer": "meter-gpu0"}))
