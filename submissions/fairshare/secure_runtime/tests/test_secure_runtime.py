"""Defensive checks against the actual secure gateway and transaction boundaries."""

import json
import os
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

pytest.importorskip("cryptography.hazmat.primitives.asymmetric.mldsa")
if not hasattr(ssl.SSLContext, "set_groups"):
    pytest.skip(
        "secure runtime qualification requires Python 3.15+ TLS controls",
        allow_module_level=True,
    )

from inferentienet.httpjson import request_json  # noqa: E402
from inferentienet.model import load_world  # noqa: E402
from inferentienet.post_quantum import merkle  # noqa: E402
from inferentienet.post_quantum.signing import HYBRID_V1, Rejected, canonical  # noqa: E402
from inferentienet.secure_runtime.cluster import ClusterState, cluster, negotiate  # noqa: E402
from inferentienet.secure_runtime.demo import demo, local_request  # noqa: E402
from inferentienet.secure_runtime.registry import digest, nonce  # noqa: E402
from inferentienet.secure_runtime.runtime import CAPACITY, INFERENCE  # noqa: E402
from inferentienet.secure_runtime.tls import context, peer_post  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
ORIGIN, TARGET = "gemeenten", "uitvoering"


@pytest.fixture(scope="session")
def world():
    return load_world()


@pytest.fixture
def state(tmp_path):
    return ClusterState.provision(tmp_path / "security")


@pytest.fixture
def running(world, state):
    with cluster(world, state) as (urls, runtimes):
        yield state, urls, runtimes


def org_post(runtimes, packet, path, *, org=ORIGIN, target=TARGET, ctx=None):
    sender = runtimes[org]
    return peer_post(
        sender.gw.peers[target],
        path,
        packet,
        ctx or sender.tls_context,
        lambda _: None,
        3,
    )


def capacity_query(sender, target=TARGET):
    exchange = nonce()
    return exchange, {
        "wire": sender.signed(
            "capacity_query", target, exchange, {"policy": sender.policy_version}
        )
    }


def test_four_organizations_and_checkpoint(world, tmp_path):
    evidence = demo(world, tmp_path / "demo")
    assert evidence["profile"] == HYBRID_V1
    assert [r["route"] for r in evidence["requests"]].count("federatie") >= 1
    assert evidence["receipt_count"] == evidence["merkle_inclusions_verified"] == 4
    assert evidence["hybrid_checkpoint_attestations"] == 3
    assert evidence["paid_provider_calls"] == 0
    assert evidence["independent_proof_of_execution"] is False


def test_replayed_tampered_downgraded_or_misbound_capacity(running):
    _, urls, runtimes = running
    sender = runtimes[ORIGIN]
    _, good = capacity_query(sender)
    assert org_post(runtimes, good, CAPACITY)[0] == 200
    assert org_post(runtimes, good, CAPACITY)[0] == 403
    assert request_json(urls[TARGET] + CAPACITY)[0] == 403
    assert request_json(urls[TARGET] + INFERENCE, {})[0] == 403
    assert (
        org_post(runtimes, capacity_query(sender)[1], CAPACITY, org="provincie")[0]
        == 403
    )
    assert (
        org_post(runtimes, capacity_query(sender)[1], CAPACITY, target="provincie")[0]
        == 403
    )

    for attack in ("missing_pq", "missing_ed", "policy_tamper", "classical_profile"):
        exchange, packet = capacity_query(sender)
        envelope = json.loads(packet["wire"])
        if attack == "missing_pq":
            del envelope["signatures"]["mldsa65"]
        elif attack == "missing_ed":
            del envelope["signatures"]["ed25519"]
        elif attack == "policy_tamper":
            envelope["payload"]["policy"] = "obsolete"
        else:
            envelope["profile"] = "ed25519-only"
        assert (
            org_post(runtimes, {"wire": canonical(envelope).decode("ascii")}, CAPACITY)[
                0
            ]
            == 403
        )
        assert org_post(runtimes, packet, CAPACITY)[0] == 200, exchange


def test_wrong_group_missing_alpn_or_no_certificate(running):
    state, _, runtimes = running
    _, _, cert, key = state.identity(ORIGIN)
    packet = capacity_query(runtimes[ORIGIN])[1]
    classical = context(cert, key, state.ca_path, server=False)
    classical.set_groups("X25519")
    with pytest.raises(ssl.SSLError):
        org_post(runtimes, packet, CAPACITY, ctx=classical)
    no_alpn = context(cert, key, state.ca_path, server=False)
    no_alpn.set_alpn_protocols(["legacy-profile"])
    with pytest.raises(Rejected, match="transport_profile_mismatch"):
        org_post(runtimes, packet, CAPACITY, ctx=no_alpn)
    anonymous = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    anonymous.check_hostname = False
    anonymous.load_verify_locations(cafile=str(state.ca_path))
    anonymous.set_alpn_protocols([HYBRID_V1])
    # The peer may close the socket while TLS sends the certificate-required alert.
    with pytest.raises((ssl.SSLError, Rejected, ConnectionError)):
        org_post(runtimes, packet, CAPACITY, ctx=anonymous)
    assert org_post(runtimes, packet, CAPACITY)[0] == 200
    with pytest.raises(Rejected, match="unsupported_security_profile"):
        negotiate("legacy-profile")


def test_capacity_response_requires_matching_signed_challenge(running, monkeypatch):
    _, _, runtimes = running
    sender = runtimes[ORIGIN]
    target = runtimes[TARGET]
    original = target.peer_ingress

    def change_capacity(*args):
        status, response = original(*args)
        if args[0] == CAPACITY:
            response["data"]["sites"].clear()
        return status, response

    monkeypatch.setattr(target, "peer_ingress", change_capacity)
    with pytest.raises(Rejected, match="message_binding_mismatch"):
        sender.peer_status(TARGET, sender.gw.peers[TARGET])


def test_policy_binding_body_tamper_confidentiality_and_peer_replay(running):
    state, _, runtimes = running
    sender, receiver = runtimes[ORIGIN], runtimes[TARGET]
    site = next(iter(receiver.local))
    data = {
        "body": {
            "model": receiver.gw.world.network.sites[site].models[0],
            "messages": [{"role": "user", "content": "synthetic"}],
            "max_tokens": 64,
        },
        "headers": {
            "X-Origin-Org": ORIGIN,
            "X-Target-Site": site,
            "X-Data-Class": "bijzonder",
            "X-Tier": "interactief",
            "X-Task": "chat",
            "X-Request-Id": nonce(),
            "X-Attempt-Id": nonce(),
            "X-Deadline": str(time.time() + 30),
        },
        "salt": "a" * 64,
    }
    headers, body = data["headers"], data["body"]
    binding = sender.binding(
        ORIGIN,
        TARGET,
        headers["X-Request-Id"],
        headers["X-Attempt-Id"],
        site,
        body["model"],
        "mock",
        digest(data, data["salt"]),
        sender.workload(headers),
    )
    state.registry.start_outgoing(
        ORIGIN, binding["job"], binding["attempt"], sender.key_id,
        workload=("bijzonder", "interactief", "chat"),
    )
    stale_policy = sender.signed(
        "inference_request", TARGET, binding["attempt"], {**binding, "policy": "old"}
    )
    assert org_post(runtimes, {"wire": stale_policy, "data": data}, INFERENCE)[1] == {
        "error": "security_rejected",
    }
    wire = sender.signed("inference_request", TARGET, binding["attempt"], binding)
    packet = {"wire": wire, "data": data}
    changed_data = {**data, "body": {**body, "max_tokens": 63}}
    assert org_post(runtimes, {"wire": wire, "data": changed_data}, INFERENCE)[0] == 403
    status, rejected, _ = org_post(runtimes, packet, INFERENCE)
    assert status == 403 and rejected["reason_code"] == "policy_denied"
    assert org_post(runtimes, packet, INFERENCE)[1] == {"error": "security_rejected"}
    assert state.registry.ledger.entries() == []


@pytest.mark.parametrize(
    "change",
    ["different_result", "missing_signature", "different_job", "different_policy"],
)
def test_origin_withholds_unverified_completion(running, monkeypatch, change):
    state, urls, runtimes = running
    for target in runtimes.values():
        original = target.seal_result

        def tamper(binding, response, original=original, target=target):
            packet = original(binding, response)
            if change == "different_result":
                packet["data"]["choices"][0]["message"]["content"] = (
                    "modified synthetic answer"
                )
            else:
                envelope = json.loads(packet["wire"])
                if change == "missing_signature":
                    del envelope["signatures"]["mldsa65"]
                    packet["wire"] = canonical(envelope).decode("ascii")
                else:
                    field = "job" if change == "different_job" else "policy"
                    envelope["payload"][field] = nonce()
                    packet["wire"] = target.signed(
                        "inference_receipt",
                        binding["origin"],
                        binding["attempt"],
                        envelope["payload"],
                    )
            return packet

        monkeypatch.setattr(target, "seal_result", tamper)
    status, response, _ = local_request(
        urls[ORIGIN], state.workload_token(ORIGIN, "vertrouwelijk"), "vertrouwelijk"
    )
    assert status == 503 and response["state"] == "unknown"
    assert "choices" not in response
    assert state.registry.ledger.entries() == []


def test_rotation_revocation_and_restart(state, world):
    with cluster(world, state) as (urls, runtimes):
        sender = runtimes[ORIGIN]
        old = sender.key_id
        _, old_packet = capacity_query(sender)
        new = state.install(ORIGIN, previous=old)
        assert new != old and state.registry.current(ORIGIN) == new
        with pytest.raises(Rejected, match="rotation_requires_current_key"):
            state.install(ORIGIN, previous=old)
        assert org_post(runtimes, old_packet, CAPACITY)[0] == 403
        assert (
            local_request(
                urls[ORIGIN], state.workload_token(ORIGIN, "vertrouwelijk"), "vertrouwelijk"
            )[0]
            == 403
        )
    with cluster(world, state) as (_, rotated):
        assert org_post(rotated, capacity_query(rotated[ORIGIN])[1], CAPACITY)[0] == 200
        state.registry.revoke(ORIGIN, new)
        assert org_post(rotated, capacity_query(rotated[ORIGIN])[1], CAPACITY)[0] == 403


def test_durable_no_duplicate_job_or_receipt(world, state):
    token = state.workload_token(ORIGIN, "vertrouwelijk")
    job, attempt = nonce(), nonce()
    with cluster(world, state) as (urls, _):
        assert (
            local_request(urls[ORIGIN], token, "vertrouwelijk", attempt, job)[0] == 200
        )
        assert (
            local_request(urls[ORIGIN], token, "vertrouwelijk", attempt, job)[0] == 409
        )
        code, snap, _ = request_json(urls[TARGET] + "/demo/v1/snapshot")
        assert code == 200
        schema = json.loads(
            (ROOT / "submissions/fairshare/contracts/snapshot.schema.json").read_text()
        )
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(snap)
        assert "security_audit_pending" in {e["code"] for e in snap["errors"]}
        assert token not in json.dumps(snap)
    with cluster(world, ClusterState(state.path)) as (urls, _):
        assert (
            local_request(urls[ORIGIN], token, "vertrouwelijk", attempt, job)[0] == 409
        )
        assert (
            local_request(urls[ORIGIN], token, "vertrouwelijk", nonce(), job)[0] == 409
        )
    audit = state.audit()
    bundle = audit.checkpoint(list(audit.nodes)[:3])
    proof = audit.proof(0, bundle)
    assert not audit.verify_certificate({**bundle, "votes": bundle["votes"][:2]})
    assert not audit.verify_certificate({**bundle, "votes": [bundle["votes"][0]] * 3})
    assert not merkle.verify_inclusion(
        b"tampered",
        0,
        1,
        proof["proof"],
        bundle["checkpoint"]["root"],
        root_profile=merkle.ROOT_PROFILE,
    )
    assert bundle["checkpoint"]["size"] == 1
    raw = state.registry.ledger.entries()[0]
    assert b"OneGov synthetic example" not in raw and b"gesimuleerd" not in raw
    assert b"cost_eur" not in raw


def test_process_death_rolls_back_receipt_replay_and_audit(running, monkeypatch):
    state, urls, runtimes = running
    sender = runtimes[ORIGIN]
    saved = []
    original = sender.accept_completed

    def capture(binding, packet, fingerprint):
        saved.append((binding, packet, fingerprint))
        raise Rejected("test_interrupted_before_commit")

    monkeypatch.setattr(sender, "accept_completed", capture)
    assert (
        local_request(urls[ORIGIN], state.workload_token(ORIGIN, "vertrouwelijk"), "vertrouwelijk")[0]
        == 503
    )
    binding, packet, fingerprint = saved[0]
    # The child is killed after SQL inserts the audit leaf but before the encompassing COMMIT.
    code = """
import json, os, sys
from contextlib import contextmanager
from inferentienet.secure_runtime.cluster import ClusterState
state = ClusterState(sys.argv[1])
registry = state.registry
transaction = registry._transaction
@contextmanager
def crash_after_writes():
    with transaction() as db:
        yield db
        os._exit(73)
registry._transaction = crash_after_writes
wire, payload, fingerprint, key = json.load(sys.stdin)
registry.accept_receipt(wire.encode("ascii"), payload, fingerprint, key)
"""
    payload = {**binding, "result_digest": digest(packet["data"], packet["salt"])}
    result = subprocess.run(
        [sys.executable, "-c", code, str(state.path)],
        cwd=ROOT,
        timeout=10,
        input=json.dumps([packet["wire"], payload, fingerprint, sender.key_id]),
        text=True,
        check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    assert result.returncode == 73
    with sqlite3.connect(state.registry.path) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM runtime_receipts").fetchone() == (0,)
        assert db.execute(
            "SELECT COUNT(*) FROM messages WHERE kind='inference_receipt'"
        ).fetchone() == (0,)
        status = db.execute(
            "SELECT state FROM runtime_outgoing WHERE attempt=?", (binding["attempt"],)
        )
        assert status.fetchone() == ("unknown",)
    original(binding, packet, fingerprint)
    with pytest.raises(Rejected):
        original(binding, packet, fingerprint)
    assert len(state.registry.ledger.entries()) == 1


def test_expired_capacity_and_wrong_outbound_transport_identity(running):
    state, _, runtimes = running
    sender = runtimes[ORIGIN]
    now = int(time.time())
    exchange = nonce()
    expired = sender.signer.sign(
        kind="capacity_query",
        audience=state.registry.audience(TARGET, exchange),
        message_id=exchange,
        sequence=0,
        issued_at=now - 100,
        expires_at=now - 1,
        payload={"policy": sender.policy_version},
    )
    assert org_post(runtimes, {"wire": expired.decode("ascii")}, CAPACITY)[0] == 403
    with pytest.raises(Rejected, match="transport_identity_mismatch"):
        sender.peer_status(TARGET, sender.gw.peers["provincie"])


def test_same_state_cannot_start_second_cluster(world, running):
    state, _, _ = running
    with pytest.raises(Rejected, match="runtime_state_in_use"), cluster(world, state):
        pytest.fail("admission and provider budgets would be duplicated")


def test_dashboard_proxy_consumes_hybrid_snapshot(running, monkeypatch):
    from http.server import ThreadingHTTPServer
    from threading import Thread

    state, urls, _ = running
    dashboard_path = ROOT / "submissions/fairshare/dashboard"
    monkeypatch.syspath_prepend(str(dashboard_path))
    from submissions.fairshare.dashboard.server import make_handler, runtime_endpoint

    assert (
        local_request(urls[ORIGIN], state.workload_token(ORIGIN, "vertrouwelijk"), "vertrouwelijk")[0]
        == 200
    )
    audit = state.audit()
    audit.checkpoint(list(audit.nodes)[:3])
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler("runtime", runtime_endpoint(urls[ORIGIN]))
    ) as proxy:
        worker = Thread(
            target=proxy.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
        )
        worker.start()
        try:
            status, body, _ = request_json(
                f"http://127.0.0.1:{proxy.server_port}/api/snapshot"
            )
            assert status == 200 and body["source"] == "runtime"
            messages = body["snapshot"]["errors"]
            security = next(
                msg for msg in messages if msg["code"] == "security_hybrid_profile"
            )
            assert (
                "Accepted receipts 1, covered by 3-of-4 checkpoints 1."
                in security["message"]
            )
            assert "OneGov synthetic example" not in json.dumps(body)
            assert "signatures" not in json.dumps(body)
        finally:
            proxy.shutdown()
            worker.join()


def test_worker_uses_class_bound_grants_and_records_authorization(world, state):
    org = TARGET
    credentials = state.path / org
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with cluster(
        world,
        state,
        organization=org,
        credentials_dir=credentials,
        peer_endpoints={peer: "https://127.0.0.1:1" for peer in state.registry.orgs - {org}},
        peer_port=port,
    ) as (urls, runtimes):
        assert set(urls) == set(runtimes) == {org}
        gateway = runtimes[org]
        assert gateway.client == gateway.peer == gateway.critical == {}
        token = state.workload_token(org, "bijzonder")
        attempt = nonce()
        assert local_request(urls[org], token, "bijzonder", attempt=attempt)[0] == 200
        assert gateway.authenticate_client({
            "Authorization": "Bearer " + token,
            "X-Data-Class": "openbaar",
        }) is None
        with state.registry._transaction() as db:
            assert db.execute(
                "SELECT classification, tier, task FROM runtime_workload_authorizations WHERE attempt=?",
                (attempt,),
            ).fetchone() == ("bijzonder", "interactief", "chat")
        event = json.loads(state.registry.ledger.entries()[0])
        payload = event["envelope"]["payload"]
        assert payload["workload"] == {"classification": "bijzonder", "tier": "interactief", "task": "chat"}
        assert payload["executor"] == org
        assert payload["policy"] == world.policy.version


def test_unresolved_execution_requires_reconciliation_before_restart(state, world):
    job, attempt = nonce(), nonce()
    binding = {"origin": ORIGIN, "executor": TARGET, "job": job, "attempt": attempt}
    with state.registry._transaction() as db:
        state.registry.reserve_execution(db, binding)
    reopened = ClusterState(state.path)
    assert reopened.registry.unresolved_executions(TARGET) == [
        {"origin": ORIGIN, "job": job, "attempt": attempt},
    ]
    with pytest.raises(Rejected, match="requires_operator_reconciliation"), cluster(world, reopened):
        pass
    reopened.registry.reconcile_execution(TARGET, ORIGIN, attempt, "operator-record-1")
    assert reopened.registry.unresolved_executions(TARGET) == []
    with cluster(world, reopened) as (urls, _):
        assert len(urls) == 4
    with reopened.registry._transaction() as db:
        assert db.execute(
            "SELECT state FROM runtime_executions WHERE origin=? AND attempt=?", (ORIGIN, attempt)
        ).fetchone() == ("reconciled",)
