"""Reproducible synthetic demo. All keys/logs live in a temporary directory."""
import json
import tempfile
from pathlib import Path

from . import merkle
from .audit import AuditNode, CheckpointQuorum
from .crypto import TrustError, canonical, generate_key, sign
from .ledger import AuditLedger
from .store import ORGANIZATIONS, TrustStore

NETWORK = "onegov-synthetic"
LEDGER = "trust-demo-v1"
NOW = 1_800_000_000


def setup(directory):
    directory = Path(directory)
    source = AuditLedger(directory / "source.sqlite", NETWORK, LEDGER)
    store = TrustStore(source)
    keys = {}
    for org in sorted(ORGANIZATIONS):
        key = directory / (org + ".pem")
        pub = generate_key(key)
        keys[org] = key
        store.register(sign(key, org, {
            **store.context("register"), "organization": org, "public_key": pub}), now=NOW)
    return store, keys


def capacity(store, keys, org="provincie", sequence=1, **changes):
    payload = {**store.context("capacity"), "organization": org, "sequence": sequence,
               "issued_at": NOW+1, "expires_at": NOW+61, "available_ref_work": 30,
               "total_ref_work": 100, "model_ids": ["synthetic-model"], "policy_version": "demo-v1"}
    payload.update(changes)
    return sign(keys[org], org, payload)


def receipt(store, keys, attempt="attempt-001", job="job-001", **changes):
    payload = {**store.context("receipt"), "request_id": job, "attempt_id": attempt,
               "origin_org": "uitvoering", "executor_org": "provincie", "provider_id": "provincie",
               "model_id": "synthetic-model", "execution_mode": "mock", "state": "completed",
               "input_tokens_actual": 100, "output_tokens_actual": 20, "usage_source": "estimated",
               "cost_eur_micros": 1250, "cost_source": "tariff_calculated",
               "tariff_version": "synthetic-tariff-v1", "policy_version": "demo-v1",
               "completed_at": NOW+2}
    payload.update(changes)
    org = payload["executor_org"]
    return sign(keys[org], org, payload)


def action(store, keys, attempt, signer, name, reason, **changes):
    status = store.receipt_status(attempt)
    payload = {**store.context("receipt_action"), "action": name, "attempt_id": attempt,
               "receipt_hash": status["receipt_hash"], "receipt_version": status["receipt_version"],
               "reason_code": reason}
    payload.update(changes)
    return sign(keys[signer], signer, payload)


def auditors(directory, source):
    directory = Path(directory)
    nodes, pubs, paths = [], {}, {}
    for org in sorted(ORGANIZATIONS):
        name = "audit-" + org
        paths[name] = directory / (name + ".pem")
        pubs[name] = generate_key(paths[name])
    quorum = CheckpointQuorum(source.network_id, source.ledger_id, pubs)
    for name in sorted(pubs):
        replica = AuditLedger(directory / (name + ".sqlite"), source.network_id, source.ledger_id, role="replica")
        nodes.append(AuditNode(name, paths[name], replica, quorum))
    return quorum, nodes


def run_demo(directory):
    store, keys = setup(directory)
    source = store.ledger
    store.publish_capacity(capacity(store, keys), now=NOW+1)
    replay_rejected = False
    try:
        store.publish_capacity(capacity(store, keys), now=NOW+1)
    except TrustError:
        replay_rejected = True
    assert replay_rejected

    quorum, nodes = auditors(directory, source)
    first = source.checkpoint()
    votes = []
    for audit in nodes[:3]:  # fourth audit node is offline (simulated)
        audit.replica.replicate_from(source)
        votes.append(audit.attest(first, []))
    assert quorum.verify(first, votes)
    assert not quorum.verify(first, votes[:2])

    env = receipt(store, keys)
    submitted = store.submit_receipt(env, now=NOW+3)
    assert submitted["state"] == "pending"
    assert store.submit_receipt(env, now=NOW+3)["duplicate"]
    store.confirm(action(store, keys, "attempt-001", "uitvoering", "confirm", "accepted_claim"))
    store.dispute(action(store, keys, "attempt-001", "provincie", "dispute", "cost_mismatch"))
    assert store.receipt_status("attempt-001")["state"] == "disputed"
    store.resolve([action(store, keys, "attempt-001", org, "resolve", "resolved_claim")
                   for org in ("provincie", "uitvoering")])
    settlement = store.settle(["attempt-001"], execution_mode="mock")
    assert settlement["net_eur_micros"]["uitvoering"] == -1250
    assert settlement["net_eur_micros"]["provincie"] == 1250
    assert sum(settlement["net_eur_micros"].values()) == 0

    extension = source.consistency_proof(first["size"])
    last = extension["new"]
    assert merkle.verify_consistency(first["size"], last["size"], first["root"], last["root"],
                                     extension["proof"])
    inclusion = source.inclusion_proof(first["size"])
    assert merkle.verify_inclusion(canonical(inclusion["entry"]), inclusion["index"],
                                   last["size"], inclusion["proof"], last["root"])
    votes = []
    for audit in nodes[:3]:
        audit.replica.replicate_from(source)
        votes.append(audit.attest(last, extension["proof"]))
    assert quorum.verify(last, votes)
    assert not quorum.verify(last, votes[:2])
    return {"mode": "synthetic_demo", "replay_rejected": replay_rejected,
            "inclusion_verified": True, "consistency_verified": True,
            "quorum_valid": True, "two_votes_valid": False, "online_audit_nodes": 3,
            "configured_audit_nodes": 4, "bft_consensus": False,
            "first_checkpoint_size": first["size"], "final_checkpoint_size": last["size"],
            "settlement": settlement, "summary": store.summary()}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="onegov-trust-demo-") as directory:
        print(json.dumps(run_demo(directory), indent=2, sort_keys=True))
