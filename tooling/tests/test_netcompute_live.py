"""Qualify the live profile: one job path across gateways, market ledger and confidential audit.

Everything runs for real on loopback: four secure mock gateways, two quorum logs with
four validator processes each, the registrar, the vault and the Groth16 prover.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import pytest
from confidential_audit_support import toolchain

from inferentienet.confidential_audit import deploy, replica
from inferentienet.httpjson import request_json
from inferentienet.netcompute import session as live
from inferentienet.onchain_market.demo import MESSAGE
from inferentienet.onchain_market.protocol import MarketRejected, digest

OPEN = {"organisation": "gemeenten", "class": "openbaar", "tier": "interactief", "task": "chat"}
SEALED = {"organisation": "provincie", "class": "vertrouwelijk", "tier": "interactief", "task": "samenvatten"}
DENIED = {"organisation": "gemeenten", "class": "bijzonder", "tier": "batch", "task": "analyse"}
FACTS = set(
    "input_tokens_estimate max_output_tokens route_basis destination relation model eligible "
    "estimated_delay_ms reason reference escrow_credits unit_price skipped_reason execution_mode "
    "measurement_source input_tokens output_tokens units_milli_rwu receipt_profile receipt_verified "
    "matches_market_settlement cost_credits refund_credits provider record_encrypted retention_hours "
    "outcome charge_credits charge_matches_market circuit proof_ms proof_bytes epoch gap validators "
    "replica_validators replica_bytes replica_expires_hours".split()
)
FIELDS = set(
    "stream epoch revision root policy verification circuit proof_bytes new_acc batch_commitment gap "
    "attestation_bytes job class tier task input output max_price site capacity price units "
    "input_tokens output_tokens source native_receipt attempt id limit proposal action subject "
    "events attempts digest size expires".split()
)


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    zk = toolchain()
    directory = tmp_path_factory.mktemp("netcompute") / "run"
    with live.LiveSession(directory, zk.binary, zk.artifacts, curve=zk.manifest["curve"], rows=8) as value:
        yield value


def run(session, request, timeout=90):
    status, body = session.submit(request)
    assert status == 202, body
    return wait(session, body["handle"], timeout)


def wait(session, handle, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = session.job(handle)
        if view["state"] != "running":
            return view
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {session.job(handle)}")


def steps(view):
    assert [step["id"] for step in view["steps"]] == list(live.STEPS)
    for step in view["steps"]:
        assert set(step) == {"id", "status", "at_ms", "facts", "ledger"}
        assert set(step["facts"]) <= FACTS
        assert all(type(value) is str for value in step["facts"].values())
    return {step["id"]: step for step in view["steps"]}


def raw(session, name):
    """The certified history of one ledger, as any consortium member holds it."""
    network, lock = (
        (session.market, session.market_lock)
        if name == "market"
        else (session.audit_chain, session.audit_client.lock)
    )
    with lock:
        return network.call(next(iter(network.nodes)), "history", 0)


def settle(session):
    """Wait until the mirrors hold every certified block."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        heights = {name: raw(session, name)[-1]["block"]["header"]["height"] for name in ("market", "audit")}
        if session.state()["chains"]["market"]["height"] == heights["market"] and (
            session.state()["chains"]["audit"]["height"] == heights["audit"]
        ):
            return
        time.sleep(0.05)
    raise AssertionError("ledger mirrors did not catch up")


def test_open_class_job_is_reserved_executed_settled_and_proven_as_one_job(session):
    before = session.state()["credits"]["balances"]["gemeenten"]
    view = run(session, OPEN)
    step = steps(view)
    assert view["state"] == "completed" and view["path"] == "market"
    assert all(item["status"] == "done" for item in step.values())
    assert [step[name]["ledger"] and step[name]["ledger"]["chain"] for name in live.STEPS] == [
        None, None, "market", None, None, "market", None, None, "audit",
    ]  # fmt: skip
    reference = step["reservation"]["facts"]["reference"]
    routing = step["routing"]["facts"]
    assert routing["route_basis"] == "market_offers" and routing["destination"] in routing["eligible"]
    assert step["execution"]["facts"]["execution_mode"] == "mock"
    assert step["receipt"]["facts"] == {
        "receipt_profile": "ed25519+mldsa65",
        "receipt_verified": "true",
        "matches_market_settlement": "true",
    }
    assert step["registration"]["facts"]["charge_matches_market"] == "true"
    assert step["registration"]["facts"]["retention_hours"] == "720"
    assert step["proof"]["facts"]["proof_bytes"] == "244"
    final = step["finalized"]["facts"]
    assert final["gap"] == "0" and final["validators"] == "4"
    # The interval's private records are replicated, encrypted, at all four validators.
    assert final["replica_validators"] == "4" and final["replica_bytes"] == str(replica.blob_size(8))
    assert 700 <= int(final["replica_expires_hours"]) <= 720

    # The four audit nodes attested the runtime's receipt log with their hybrid keys: the
    # gateway reports this receipt as covered by a checkpoint, and none as still waiting.
    accepted, _, _ = attested(session)
    assert accepted >= 1

    # The market ledger states the same job, cost and receipt, independently of the timeline.
    market = raw(session, "market")
    reserved = market[step["reservation"]["ledger"]["height"] - 1]["block"]["transactions"][0]
    settled = market[step["settlement"]["ledger"]["height"] - 1]["block"]["transactions"][0]
    assert reserved["kind"] == "bid" and reserved["payload"]["job"] == reference
    assert settled["kind"] == "settle" and settled["payload"]["job"] == reference
    job = session.market.state()["jobs"][reference]
    assert job["state"] == "SETTLED" and str(job["cost"]) == step["settlement"]["facts"]["cost_credits"]
    settle(session)
    assert session.state()["credits"]["balances"]["gemeenten"] == before - job["cost"]

    # The organisation's auditor finds the same attempt, with the receipt the settlement names.
    audit = session.audits["gemeenten"]
    (event,) = audit.service.detail(reference)
    assert event["record"]["charge_credits"] == job["cost"]
    assert event["evidence_check"] == {
        "commitment_matches_journal": True,
        "receipt": event["evidence_check"]["receipt"],
    }
    assert event["evidence_check"]["receipt"]["verified"] is True
    assert event["status"]["proof_verified"] and event["status"]["audit_transition_finalized"]
    assert live.LiveSession._receipt_digest(audit, reference) == settled["payload"]["native_receipt"]

    # The audit ledger accepted a proof for that interval and names nothing about the job.
    chain = raw(session, "audit")
    batch = chain[step["finalized"]["ledger"]["height"] - 1]["block"]["transactions"][0]
    assert batch["kind"] == "batch" and batch["payload"]["stream"] == "gemeenten"
    assert batch["payload"]["epoch"] == int(step["finalized"]["facts"]["epoch"])
    public = json.dumps(chain)
    assert reference not in public and settled["payload"]["native_receipt"] not in public
    assert reference in json.dumps(market)

    # The replica: a commitment on the audit ledger, ciphertext at the validators, the key in the vault.
    epoch = int(final["epoch"])
    (commitment,) = [
        tx["payload"]
        for record in chain
        for tx in record["block"]["transactions"]
        if tx["kind"] == "blob" and tx["payload"]["stream"] == "gemeenten" and tx["payload"]["epoch"] == epoch
    ]
    assert set(commitment) == {"stream", "epoch", "digest", "size", "expires_ms"}
    with session.audit_client.lock:
        blob = session.audit_chain.call("provincie", "sidecar", commitment["digest"])
    assert len(blob) == replica.blob_size(8) and reference.encode() not in blob
    assert reference in [record["attempt"] for _, record, _ in audit.pipeline.recover(epoch)]


def test_sealed_class_job_is_proven_without_any_per_job_ledger_entry(session):
    settle(session)
    jobs = set(session.market.state()["jobs"])
    view = run(session, SEALED)
    step = steps(view)
    assert view["state"] == "completed" and view["path"] == "audit_only"
    assert step["reservation"]["status"] == step["settlement"]["status"] == "skipped"
    assert step["reservation"]["facts"] == {"skipped_reason": "sealed_class_no_per_job_transaction"}
    assert step["settlement"]["facts"] == {"skipped_reason": "confidential_settlement_unavailable"}
    assert step["reservation"]["ledger"] is None and step["settlement"]["ledger"] is None
    assert step["routing"]["facts"]["route_basis"] == "gateway_policy"
    assert step["receipt"]["facts"] == {"receipt_profile": "ed25519+mldsa65", "receipt_verified": "true"}
    assert step["finalized"]["ledger"]["chain"] == "audit"

    attempt = session.jobs[view["handle"]].attempt
    assert set(session.market.state()["jobs"]) == jobs
    assert attempt not in json.dumps(raw(session, "market")) and attempt not in json.dumps(
        raw(session, "audit")
    )
    # Still individually inspectable by the organisation's own auditor during retention.
    (event,) = session.audits["provincie"].service.detail(attempt)
    assert event["record"]["classification"] == "vertrouwelijk" and event["status"]["proof_verified"]
    assert event["status"]["financial_settlement_finalized"] is False
    assert session.audits["gemeenten"].service.detail(attempt) == []

    # The market ledger refuses the class itself; this is not only a choice of this session.
    with pytest.raises(MarketRejected, match="confidential_profile_requires_audit_path"), session.market_lock:
        session.operator.bid(session.employees["provincie"], "vertrouwelijk")
    # A job of this path leaves a runtime receipt too, and it is attested like any other.
    assert attested(session)[0] >= 2


def covered(session):
    """``(accepted, covered, waiting)`` as the gateway's own snapshot reports its receipts."""
    status, snapshot, _ = request_json(session.urls["gemeenten"] + "/demo/v1/snapshot")
    reported = {entry["code"]: entry["message"] for entry in snapshot["errors"]}
    counts = re.search(
        r"Accepted receipts (\d+), covered by 3-of-4 checkpoints (\d+)", reported["security_hybrid_profile"]
    )
    assert status == 200
    return int(counts[1]), int(counts[2]), "security_audit_pending" in reported


def attested(session, timeout=15):
    """Wait for the checkpoint that follows a job, and require that every receipt is covered."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        accepted, checked, waiting = covered(session)
        if accepted == checked and not waiting:
            return accepted, checked, waiting
        time.sleep(0.1)
    raise AssertionError(f"{accepted} receipts accepted, {checked} covered by a checkpoint")


def test_policy_refusal_is_audited_without_execution(session):
    view = run(session, DENIED)
    step = steps(view)
    assert view["state"] == "refused"
    assert step["routing"]["status"] == "refused" and step["routing"]["facts"]["reason"] == "policy_denied"
    assert [step[name]["status"] for name in ("reservation", "execution", "receipt", "settlement")] == [
        "skipped"
    ] * 4
    assert step["registration"]["facts"]["outcome"] == "rejected"
    assert "charge_credits" not in step["registration"]["facts"]
    assert step["proof"]["status"] == step["finalized"]["status"] == "done"


def test_requests_are_validated_and_bounded(session):
    for request in (
        None,
        [],
        {},
        {**OPEN, "prompt": "x"},
        {**OPEN, "organisation": "elders"},
        {**OPEN, "organisation": ["gemeenten"]},
        {**OPEN, "class": "geheim"},
        {**OPEN, "tier": "kritiek"},
        {**OPEN, "task": {"a": 1}},
        {key: value for key, value in OPEN.items() if key != "task"},
    ):
        assert session.submit(request) == (400, {"error": {"code": "invalid_request"}})
    assert session.job("j-9999") is None

    known = len(session.order)
    handles = []
    with session.market_lock:  # the sequencer is busy: the worker cannot start a market job
        while len(handles) <= live.MAX_QUEUE + 1:
            status, body = session.submit(OPEN)
            if status == 429:
                assert body == {"error": {"code": "queue_full"}}
                break
            assert status == 202
            handles.append(body["handle"])
        else:
            raise AssertionError("the queue never filled")
    assert live.MAX_QUEUE <= len(handles) <= live.MAX_QUEUE + 1 and len(session.order) == known + len(handles)
    assert {wait(session, handle)["state"] for handle in handles} == {"completed"}


def test_market_ledger_capacity_is_refused_before_it_is_exceeded(session, monkeypatch):
    settle(session)
    height = session.state()["chains"]["market"]["height"]
    monkeypatch.setattr(live, "MARKET_STATE_BUDGET", 0)
    view = run(session, OPEN)
    step = steps(view)
    assert view["state"] == "refused"
    assert step["routing"]["facts"] == {
        "route_basis": "market_offers",
        "reason": "market_ledger_capacity_reached",
    }
    assert all(step[name]["status"] == "skipped" for name in live.STEPS[2:])
    assert raw(session, "market")[-1]["block"]["header"]["height"] == height
    # A sealed class does not depend on that ledger.
    assert run(session, SEALED)["state"] == "completed"


def consistent(session):
    """State, explorer and both certified histories, taken while no block was added in between.

    The scheduler adds blocks on its own (a disclosure, a replica), so a snapshot is retried
    until all three views show the same heights.
    """
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        settle(session)
        histories = {name: raw(session, name) for name in ("market", "audit")}
        state, explorer = session.state(), session.explorer()
        again = {name: len(raw(session, name)) for name in ("market", "audit")}
        heights = {chain["id"]: chain["height"] for chain in explorer["chains"]}
        if all(
            len(histories[name]) == again[name] == heights[name] == state["chains"][name]["height"]
            for name in ("market", "audit")
        ):
            return state, explorer, histories
        time.sleep(0.2)
    raise AssertionError("the ledgers did not come to rest")


def test_state_and_explorer_show_the_ledgers_and_nothing_private(session):
    run(session, SEALED)
    state, explorer, histories = consistent(session)
    assert set(state) == {
        "schema_version", "execution", "trusted_setup", "as_of_ms", "accepting", "options", "credits",
        "chains", "audit", "jobs",
    }  # fmt: skip
    assert state["schema_version"] == "netcompute-live/v1" and state["accepting"] is True
    assert state["execution"] == "secure_loopback_mock" and state["trusted_setup"] == deploy.DEV_SETUP
    assert state["options"]["organisations"] == ["ministerie", "uitvoering", "provincie", "gemeenten"]
    assert {row["id"]: row["path"] for row in state["options"]["classes"]} == {
        "openbaar": "market", "intern": "market", "vertrouwelijk": "audit_only", "bijzonder": "audit_only",
    }  # fmt: skip
    assert sum(state["credits"]["balances"].values()) == state["credits"]["issued"] == 100_000
    assert len(state["jobs"]) <= 20 and state["jobs"][0]["handle"] == session.order[-1]
    summary = {"handle", "organisation", "class", "tier", "task", "path", "state", "submitted_ms"}
    assert all(set(job) == summary for job in state["jobs"])
    assert [row["organisation"] for row in state["audit"]["streams"]] == state["options"]["organisations"]
    assert state["audit"]["circuit"] == toolchain().manifest["circuit_id"]

    assert [chain["id"] for chain in explorer["chains"]] == ["market", "audit"]
    for chain in explorer["chains"]:
        history = histories[chain["id"]]
        network = session.market if chain["id"] == "market" else session.audit_chain
        assert chain["chain"] == digest(network.genesis) and chain["quorum"] == 3
        # Both ledgers of the live profile are hybrid: votes and transactions carry two signatures.
        assert chain["vote_signatures"] == chain["transaction_signatures"] == "ed25519+mldsa65"
        assert all(
            set(vote) == {"ed25519", "mldsa65"} for record in history for vote in record["votes"].values()
        )
        assert all(
            set(tx["signature"]) == {"ed25519", "mldsa65", "pq_key"}
            for record in history
            for tx in record["block"]["transactions"]
        )
        assert chain["height"] == state["chains"][chain["id"]]["height"] == len(history)
        assert 0 < len(chain["blocks"]) <= live.BLOCKS
        for newer, older in zip(chain["blocks"], chain["blocks"][1:], strict=False):
            assert newer["height"] == older["height"] + 1 and newer["parent"] == older["hash"]
        for block in chain["blocks"]:
            record = history[block["height"] - 1]
            assert block["hash"] == digest(record["block"]["header"])
            assert block["signers"] == sorted(record["votes"]) and len(block["signers"]) >= chain["quorum"]
            assert len(block["transactions"]) == len(record["block"]["transactions"])
            for tx in block["transactions"]:
                assert (
                    set(tx) == {"index", "kind", "actor", "bytes", "fields"} and set(tx["fields"]) <= FIELDS
                )
                assert all(type(value) is str and len(value) <= 80 for value in tx["fields"].values())
    kinds = {
        chain["id"]: {tx["kind"] for block in chain["blocks"] for tx in block["transactions"]}
        for chain in explorer["chains"]
    }
    assert {"bid", "dispatch", "settle"} <= kinds["market"] and {"source", "batch", "blob"} <= kinds["audit"]
    replicas = [
        tx["fields"]
        for block in explorer["chains"][1]["blocks"]
        for tx in block["transactions"]
        if tx["kind"] == "blob"
    ]
    assert all(set(fields) == {"stream", "epoch", "digest", "size", "expires"} for fields in replicas)
    assert all(
        fields["size"] == str(replica.blob_size(8)) and fields["expires"].endswith("Z") for fields in replicas
    )
    assert all(type(row["replicated_intervals"]) is int for row in state["audit"]["streams"])
    audit_fields = {
        key
        for block in explorer["chains"][1]["blocks"]
        for tx in block["transactions"]
        for key in tx["fields"]
    }
    assert not audit_fields & {"job", "attempt", "class", "task", "tier", "units", "native_receipt", "site"}

    # Nothing the session publishes carries the prompt body, a credential or a private opening.
    published = json.dumps([state, explorer, [session.job(handle) for handle in session.order]])
    assert MESSAGE not in published and "niet getoond" in state["options"]["prompt"]
    for org in state["options"]["organisations"]:
        assert session.runtime_state.workload_token(org, "openbaar") not in published
        assert all(token not in published for token in session.audits[org].tokens.values())


def test_portal_serves_the_live_profile_end_to_end(session):
    from http.server import ThreadingHTTPServer
    from threading import Thread

    from inferentienet.netcompute.__main__ import serve

    server, url = serve(session)
    assert isinstance(server, ThreadingHTTPServer)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, config, _ = request_json(url + "/api/config")
        assert status == 200 and config["profile"] == "live_demo"
        assert config["capabilities"]["live"]["data_mode"] == "live_demo"
        assert config["capabilities"]["explorer"]["data_mode"] == "live_demo"
        origin = {"Origin": url}
        assert request_json(url + "/api/live/v1/jobs", OPEN)[0] == 403  # no same-origin proof
        assert request_json(url + "/api/live/v1/jobs", OPEN, {"Origin": "http://example.invalid"})[0] == 403
        assert request_json(url + "/api/live/v1/jobs", {**OPEN, "extra": "1"}, origin)[0] == 400
        status, body, _ = request_json(url + "/api/live/v1/jobs", SEALED, origin)
        assert status == 202
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status, view, _ = request_json(f"{url}/api/live/v1/jobs/{body['handle']}")
            assert status == 200
            if view["state"] != "running":
                break
            time.sleep(0.1)
        assert view["state"] == "completed" and steps(view)["finalized"]["ledger"]["chain"] == "audit"
        status, state, _ = request_json(url + "/api/live/v1/state")
        assert status == 200 and state["jobs"][0]["handle"] == body["handle"]
        status, explorer, _ = request_json(url + "/api/live/v1/explorer")
        assert status == 200 and [chain["id"] for chain in explorer["chains"]] == ["market", "audit"]
        assert request_json(url + "/api/live/v1/jobs/j-9999")[0] == 404
        # Every other route of the portal stays read-only.
        assert request_json(url + "/api/config", {}, origin)[0] == 405
    finally:
        server.shutdown()
        server.server_close()


def test_portal_shows_recorded_security_evidence_or_says_that_it_refused_it(session, tmp_path):
    from threading import Thread

    from inferentienet.netcompute.__main__ import serve

    recorded = Path(__file__).resolve().parents[2] / "evidence" / "post_quantum"
    changed = tmp_path / "changed"
    shutil.copytree(recorded, changed)
    (changed / "tls.json").write_text((changed / "tls.json").read_text().replace("true", "false", 1))
    for directory, expected in ((recorded, 200), (changed, 502), (tmp_path / "absent", 502), (None, 200)):
        server, url = serve(session, security_evidence=directory)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            status, body, _ = request_json(url + "/api/security")
            assert status == expected
            if directory is None:
                assert body == {"source": "not_configured"}
            elif expected == 200:
                # Hashes recomputed against the manifest; the hybrid handshake is the hybrid group.
                assert body["source"] == "recorded_local_evidence" and "error" not in body
                assert body["pq"]["tls"]["hybrid"]["negotiated_group"] == "X25519MLKEM768"
                assert all(row["verified"] for row in body["pq"]["files"] + body["audit"]["files"])
            else:
                assert set(body) == {"source", "error"} and "pq" not in body
        finally:
            server.shutdown()
            server.server_close()


def test_a_deployment_can_leave_a_section_of_the_page_out(session):
    from threading import Thread
    from urllib.request import urlopen

    from inferentienet.netcompute.__main__ import serve

    def home(**options):
        server, url = serve(session, **options)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(url + "/", timeout=10) as response:
                return response.read().decode("utf-8")
        finally:
            server.shutdown()
            server.server_close()

    shown, left_out = home(), home(hidden=["network", "ladder"])
    network = 'id="network" class="band band-flush" aria-labelledby="network-title"'
    ladder = 'class="wrap section" aria-labelledby="ladder-title"'
    assert f"<section {network}>" in shown and f"<section {ladder}>" in shown
    # A section is named by its id or by the heading that labels it. It is still in the
    # document for the scripts that fill it, but marked hidden; nothing else changes.
    assert f"<section {network} hidden>" in left_out and f"<section {ladder} hidden>" in left_out
    assert (
        left_out.replace(f"{network} hidden>", f"{network}>").replace(f"{ladder} hidden>", f"{ladder}>")
        == shown
    )
    # A section that a page's table of contents links to takes that link with it.
    contents = '<li><a href="#comparison">'
    without = home(hidden=["comparison"])
    assert contents in shown and contents not in without and '<li hidden><a href="#comparison">' in without
    # A section of another page can be shown on the home page instead: same markup and ids, in
    # front of the home page's guide to the other pages, and no longer linked where it was.
    moved = home(home=["security"], hidden=["network"])
    evidence = moved.index('<section id="security-evidence"')
    assert moved.index('id="page-overzicht"') < evidence < moved.index('aria-labelledby="guide-title"')
    assert moved.count('<section id="security-evidence"') == 1 and moved.count("<section") == shown.count(
        "<section"
    )
    assert moved.count("</section>") == shown.count("</section>") and 'id="security-output"' in moved
    assert '<li hidden><a href="#security-evidence">' in moved
    safety = moved[moved.index('id="page-veiligheid"') : moved.index('id="page-over"')]
    assert (
        'id="security-evidence"' not in safety and 'id="boundary"' in safety and 'id="operations"' in safety
    )
    for wrong in ("status", "page-veiligheid", "geen"):
        with pytest.raises(ValueError, match="(?i)section"):
            serve(session, home=[wrong])  # already on the home page, a whole page, or no section

    # A deployment may keep its menu short and trim other pages too: the links to a page are
    # left out of the menu on every page, a section is left out of the page it is on.
    def get(path, **options):
        server, url = serve(session, **options)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(url + path, timeout=10) as response:
                return response.read().decode("utf-8")
        finally:
            server.shutdown()
            server.server_close()

    options = {"hidden_pages": ["/organisaties", "/routering"], "hidden": ["demo-recent", "ladder"]}
    for path in ("/", "/demo"):
        trimmed, plain = get(path, **options), get(path)
        assert '<a hidden href="/organisaties"' in trimmed and '<a hidden href="/routering"' in trimmed
        assert '<a href="/organisaties"' in plain and "<a hidden" not in plain
        assert '<a href="/capaciteit"' in trimmed  # the rest of the menu is what it was
    assert 'aria-labelledby="demo-recent" hidden>' in get("/demo", **options)
    assert 'aria-labelledby="demo-recent">' in get("/demo") and "demo-recent" not in get("/", **options)
    assert 'aria-labelledby="ladder-title" hidden>' in get("/", **options)
    assert "<h1" in get("/organisaties", **options)  # left out of the menu, still reachable
    for wrong in ("/", "/bestaat-niet", "organisaties"):
        with pytest.raises(ValueError, match="page of the menu"):
            serve(session, hidden_pages=[wrong])
    for wrong in ("netwerk", "page-overzicht", "Network", "title"):
        with pytest.raises(ValueError, match="Unknown page section"):
            serve(session, hidden=[wrong])  # no section, a whole page, or not a name: refused at start


def test_a_deployment_can_present_the_pages_in_its_own_words(session, tmp_path):
    from threading import Thread
    from urllib.request import urlopen

    from inferentienet.netcompute.__main__ import serve

    def fetch(path, **options):
        server, url = serve(session, **options)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(url + path, timeout=10) as response:
                return response.read()
        finally:
            server.shutdown()
            server.server_close()

    paths = ("/", "/verkenner", "/live.js", "/api/config")
    plain = {path: fetch(path) for path in (*paths, "/style.css", "/favicon.svg")}
    from server import load_wording  # the launcher has put the dashboard on the path

    # The table: whole phrases, applied in order; text that could break a page is refused.
    table = tmp_path / "wording.json"
    pairs = [
        ["Gedeelde AI-capaciteit", "Samen rekenen"],
        ["Stand laden…", "Even geduld…"],
        ["De live demonstratie is nu niet bereikbaar", "De demo is er even niet"],
        ["live_demo", "live_voorbeeld"],
    ]
    table.write_text(json.dumps(pairs))
    wording = load_wording(table)
    assert wording == tuple((old.encode(), new.encode()) for old, new in pairs)
    refused = ({"a": "b"}, [["a"]], [["", "b"]], [["a", "b<"]], [["a", 'b"']], [["a\n", "b"]], [[1, "b"]])
    for wrong in (*refused, [["a", "b"]] * 201):
        table.write_text(json.dumps(wrong))
        with pytest.raises(ValueError, match="wording file"):
            load_wording(table)
    with pytest.raises(ValueError, match="wording file"):
        load_wording(tmp_path / "missing.json")

    # The launcher hands the table to the portal: a page, a script and JSON are in its words.
    for path, (old, new) in zip(paths, wording, strict=True):
        assert old in plain[path] and new not in plain[path], path
        body = fetch(path, wording=wording)
        assert new in body and old not in body, path
        assert body == plain[path].replace(old, new) or path == "/api/config", path
    # Anything else is sent as it is.
    for path in ("/style.css", "/favicon.svg"):
        assert fetch(path, wording=wording) == plain[path], path


def test_a_closed_session_accepts_nothing(tmp_path):
    zk = toolchain()
    with live.LiveSession(
        tmp_path / "run", zk.binary, zk.artifacts, curve=zk.manifest["curve"], rows=8
    ) as value:
        assert run(value, OPEN)["state"] == "completed"
    assert value.submit(OPEN) == (503, {"error": {"code": "not_accepting"}})
    assert value.state()["accepting"] is False
