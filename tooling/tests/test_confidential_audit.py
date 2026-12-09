"""Qualify the confidential-audit path: receipts, commitments, real proofs, ledger admission, access."""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
import time
import uuid
from types import SimpleNamespace

import pytest
from confidential_audit_support import (
    CURVE,
    MESSAGE,
    ORG,
    OTHER,
    ROWS,
    call,
    chat,
    deployment,
    dump,
    history,
    toolchain,
    totals,
    transactions,
)

from inferentienet.confidential_audit import deploy, ledger, prover, records
from inferentienet.confidential_audit import fieldhash as fh
from inferentienet.confidential_audit.demo import export, verify_report
from inferentienet.confidential_audit.profile import PROFILE, SEALED_CLASSES, policy_document
from inferentienet.confidential_audit.service import public_summary
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import Network, audit_chain
from inferentienet.onchain_market.demo import Operator, provision, provision_employee
from inferentienet.onchain_market.protocol import MarketRejected, digest, transaction
from inferentienet.onchain_market.runtime import execute
from inferentienet.onchain_market.state import initial_state
from inferentienet.post_quantum.signing import HybridSigner


def rejected(code):
    return pytest.raises(MarketRejected, match=f"^{code}$")


def prepared_interval(d, org=ORG):
    """Register the pending events, close and attest one interval, and prove it out of band."""
    audit = d.audits[org]
    audit.pipeline.deliver()
    audit.registrar.close(force=True)
    audit.pipeline.attest(audit.registrar.current())
    interval = audit.registrar.current()
    field = audit.registrar.field
    witness, projected = audit.registrar.witness(
        interval, d.manifest["circuit_id"], {"new": field.random(), "batch": field.random()}
    )
    result = d.worker.call("prove", witness, circuit=d.manifest["circuit_id"])["result"]
    statement = {
        "stream": org,
        "epoch": interval["epoch"],
        "circuit": d.manifest["circuit_id"],
        "proof": result["proof"],
        "new_acc": result["public"][4],
        "batch_commitment": result["public"][5],
        "gap": int(result["public"][6]),
    }
    return audit, interval, witness, statement


# --- 1. receipt -> proof -> ledger -> independent replay ------------------------------------


def test_gateway_receipts_become_a_verified_proof_and_replay_independently(tmp_path):
    with deployment(tmp_path) as d:
        federated = chat(d, ORG, "vertrouwelijk")
        local = chat(d, ORG, "bijzonder", "classificeren")
        assert federated.status == local.status == 200
        audit = d.audits[ORG]
        assert audit.pipeline.drain()["error"] is None

        # The records rest on genuine native receipts issued through the existing gateway path.
        with deployment_api(audit) as api:
            status, detail = call(api, f"/audit/v1/attempts/{federated.attempt}", audit.tokens["auditor"])
        event = detail["events"][0]
        assert status == 200 and event["record"]["evidence"]["kind"] == "executor_hybrid_receipt"
        assert event["evidence_check"] == {
            "commitment_matches_journal": True,
            "receipt": {"verified": True, "basis": event["evidence_check"]["receipt"]["basis"]},
        }
        assert event["record"]["executor"] != ORG and event["record"]["relation"] == "federatie"
        assert event["record"]["usage"]["measurement_source"] == "mock_token_estimate"
        assert event["status"]["inclusion"] == "recomputed_source_commitment_matches"
        # Separate lifecycle states: a verified proof is not financial settlement.
        assert event["status"]["proof_verified"] and event["status"]["audit_transition_finalized"]
        assert event["status"]["financial_settlement_finalized"] is False

        # A real serialized proof was verified by every validator in ledger admission.
        (batch,) = transactions(d, "batch")
        assert len(base64.b64decode(batch["payload"]["proof"])) in (164, 244)
        state = d.network.state()
        stream = state["streams"][ORG]
        assert stream["epoch"] == 1 and stream["source"] is None and stream["incomplete"] == 0
        assert totals(audit)["attempts"] == 2 and totals(audit)["receipts"] == 2

        # Independent replay from the export alone: certificates, state roots and every proof.
        report = export(d.world, d.network)
        chain = digest(d.genesis)
        head, replayed = audit_chain(d.world, report["genesis"], report["chain"], chain)
        assert replayed == state and head[0] == len(report["chain"])
        assert verify_report(d.world, report, chain)["proofs_verified"] == 1
        with rejected("untrusted_genesis"):
            audit_chain(d.world, report["genesis"], report["chain"], "00" * 32)
        envelopes, _ = ledger.envelopes(d.world, report["genesis"], report["chain"])
        forged = json.loads(dump(envelopes[0]))
        forged["public"]["new_acc"] = str(int(forged["public"]["new_acc"]) + 1)
        with rejected("invalid_proof"):
            ledger.verify_envelope(forged, state["circuits"])
        tampered = json.loads(dump(report))
        tampered["chain"][-1]["block"]["transactions"][0]["payload"]["new_acc"] = forged["public"]["new_acc"]
        with pytest.raises(MarketRejected):
            verify_report(d.world, tampered, chain)


def deployment_api(audit):
    return deploy.serve(audit.service)


# --- 2. idempotent delivery and submission; real retries stay accountable -------------------


def test_repeated_delivery_and_proof_submission_change_nothing_and_retries_are_counted(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        sink = audit.pipeline.sink
        refused = chat(d, ORG, "bijzonder", "analyse")
        retry = chat(d, ORG, "bijzonder", "classificeren", job=refused.job)
        assert refused.response["state"] == "rejected" and retry.status == 200

        # At-least-once transport: every event is delivered twice before it is acknowledged.
        events = sink.drain(ORG)
        first = [audit.registrar.apply(kind, body) for _, kind, body in events]
        again = [audit.registrar.apply(kind, body) for _, kind, body in events]
        assert sorted(first) == ["noted", "noted", "registered", "registered"]
        assert set(again) == {"duplicate"}
        sink.acknowledge([identifier for identifier, _, _ in events])
        assert audit.registrar.status()["registered_events"] == 2
        assert audit.pipeline.drain()["error"] is None

        # A retry is a second attempt of one logical job, and only the completion is billable.
        observed = totals(audit)
        assert (observed["attempts"], observed["logical_jobs"]) == (2, 1)
        assert (observed["rejected"], observed["completed"], observed["billable"]) == (1, 1, 1)
        assert observed["unknown_usage_attempts"] == 1 and observed["charge"] > 0

        # Late redelivery after finalization, and evidence without an open intent.
        receipt = next(body for _, kind, body in events if kind == "receipt")
        assert audit.registrar.apply("receipt", receipt) == "duplicate"
        stray = {
            "attempt": str(uuid.uuid4()),
            "state": "failed",
            "at": d.clock(),
            "site": None,
            "model": None,
        }
        assert audit.registrar.apply("outcome", stray) == "stale"
        assert audit.registrar.status()["registered_events"] == 2 and totals(audit) == observed

        # Submitting the accepted proof again changes neither the ledger nor the totals.
        before = d.network.state()
        (accepted,) = transactions(d, "batch")
        client = audit.pipeline.ledger
        with rejected("wrong_epoch"):
            client.send(f"prover-{ORG}", "batch", accepted["payload"])
        with rejected("invalid_nonce"):
            d.network.finalize([accepted])
        assert d.network.state() == before and totals(audit) == observed
        assert audit.pipeline.drain()["stages"] == []


# --- 3. the ledger rejects every unauthorized, altered or malformed submission ---------------


def test_ledger_rejects_unauthorized_altered_and_malformed_submissions(tmp_path):
    with deployment(tmp_path) as d:
        for _ in range(3):
            assert chat(d, ORG, "intern").status == 200
        audit = d.audits[ORG]
        audit.pipeline.deliver()
        audit.registrar.close(force=True)
        interval = audit.registrar.current()
        client = audit.pipeline.ledger
        chain = client.chain
        root = interval["root"]

        policy = str(audit.pipeline.policy_root)

        def attestation(signer=None, *, audience=None, issued=None, source=root, revision=0, tariff=policy):
            now = int(time.time()) if issued is None else issued
            claim = {
                "profile": PROFILE,
                "stream": ORG,
                "epoch": 0,
                "revision": revision,
                "source_root": source,
                "policy_root": tariff,
                "verification": interval["verification"],
            }
            return (
                (signer or d.signers[ORG])
                .sign(
                    kind="checkpoint",
                    audience=audience or "audit/" + chain,
                    message_id=f"{ORG}.0.{revision}",
                    sequence=0,
                    payload=claim,
                    issued_at=now,
                    expires_at=now + 90,
                )
                .decode()
            )

        def source(wire, actor=f"registrar-{ORG}", **changes):
            payload = {
                "stream": ORG,
                "epoch": 0,
                "revision": 0,
                "root": root,
                "policy": policy,
                "verification": interval["verification"],
                "attestation": wire,
                **changes,
            }
            return client.send(actor, "source", payload)

        # An unauthorized source root never becomes the statement a proof is checked against.
        with rejected("invalid_source_attestation"):
            source(attestation(HybridSigner.generate(ORG)))
        with rejected("invalid_source_attestation"):
            source(attestation(audience="audit/" + "00" * 32))
        with rejected("invalid_source_attestation"):
            source(attestation(issued=int(time.time()) - 1000))
        with rejected("invalid_source_attestation"):
            source(attestation(), root=str(int(root) + 1))
        envelope = json.loads(attestation())
        signature = envelope["signatures"]["mldsa65"]
        envelope["signatures"]["mldsa65"] = ("B" if signature[0] == "A" else "A") + signature[1:]
        with rejected("invalid_source_attestation"):
            source(dump(envelope))
        with rejected("registrar_required"):
            source(attestation(), actor=f"prover-{ORG}")
        with rejected("stream_forbidden"):
            source(attestation(), actor=f"registrar-{OTHER}")
        with rejected("wrong_epoch"):
            source(attestation(), epoch=1)
        with rejected("invalid_field_element"):
            source(attestation(), root=str(fh.field(CURVE).modulus))
        with rejected("invalid_fields"):
            source(attestation(), job=str(uuid.uuid4()))
        # The interval must name a governed tariff: a convenient one is refused, signed or not.
        convenient = str(int(policy) + 1)
        with rejected("ungoverned_policy"):
            source(attestation(tariff=convenient), policy=convenient)
        with rejected("invalid_source_attestation"):
            source(attestation(tariff=convenient))
        assert d.network.state()["streams"][ORG]["source"] is None

        audit, interval, witness, statement = prepared_interval(d)
        send = lambda **changes: client.send(f"prover-{ORG}", "batch", {**statement, **changes})  # noqa: E731
        bump = lambda name: str(int(statement[name]) + 1)  # noqa: E731

        # Altered totals: any change to the committed statement invalidates the proof.
        with rejected("invalid_proof"):
            send(new_acc=bump("new_acc"))
        with rejected("invalid_proof"):
            send(batch_commitment=bump("batch_commitment"))
        with rejected("invalid_proof"):
            send(gap=1)
        # A proof cannot choose its own key: only governed circuits are accepted.
        with rejected("ungoverned_circuit"):
            send(circuit=fh.circuit_id(CURVE, ROWS * 2, d.manifest["tariff_rows"]))
        other_setup = deploy.artifacts(d.zk.binary, tmp_path / "other-setup", CURVE, ROWS)
        assert other_setup["vk_sha256"] != d.manifest["vk_sha256"]
        with prover.Worker(d.zk.binary, tmp_path / "other-setup") as stranger:
            foreign = stranger.call("prove", witness, circuit=d.manifest["circuit_id"])["result"]
        with rejected("invalid_proof"):
            send(proof=foreign["proof"])
        # Malformed proof and public inputs are refused before any pairing check.
        with rejected("malformed_proof"):
            send(proof="AAAA")
        with rejected("malformed_proof"):
            send(proof=statement["proof"][:-8])
        with rejected("malformed_proof"):
            send(proof="not base64 !!")
        # A proof of this relation declares zero commitments. A crafted count is refused before
        # the decoder can allocate anything for it.
        crafted = bytearray(base64.b64decode(statement["proof"]))
        crafted[192:196] = b"\xff\xff\xff\xff"
        with rejected("malformed_proof"):
            send(proof=base64.b64encode(bytes(crafted)).decode())
        with rejected("invalid_field_element"):
            send(new_acc=str(fh.field(CURVE).modulus))
        with rejected("invalid_field_element"):
            send(new_acc="0" + statement["new_acc"])
        with rejected("invalid_integer"):
            send(gap=2)
        with rejected("invalid_fields"):
            send(vk=d.manifest["vk"])
        with rejected("prover_required"):
            client.send(f"registrar-{ORG}", "batch", statement)
        with rejected("stream_forbidden"):
            client.send(f"prover-{OTHER}", "batch", statement)
        # Wrong network: a transaction signed for another genesis is not valid here.
        foreign_genesis = {**d.genesis, "time_ms": d.genesis["time_ms"] + 1}
        nonce = d.network.state()["nonces"].get(f"prover-{ORG}", 0) + 1
        with rejected("invalid_signature"):
            d.network.finalize(
                [
                    transaction(
                        d.keys[f"prover-{ORG}"], foreign_genesis, f"prover-{ORG}", nonce, "batch", statement
                    )
                ]
            )
        with rejected("unsupported_transaction"):
            client.send(f"prover-{ORG}", "settle", statement)
        assert d.network.state()["streams"][ORG]["epoch"] == 0

        # The unmodified statement is accepted, exactly once.
        send()
        assert d.network.state()["streams"][ORG]["epoch"] == 1
        with rejected("wrong_epoch"):
            send()


def adopt_tariff(d, client):
    """Three organisations adopt another governed tariff."""
    governors = [f"governor-{org}" for org in d.world.network.organisations]
    policy = json.loads(dump(policy_document(d.world)))
    policy["rows"][0]["price"] += 1
    vote = {"proposal": "tariff-2", "action": "set_policy", "subject": "policy", "value": policy}
    client.send(governors[0], "govern", vote)
    with rejected("duplicate_approval"):
        client.send(governors[0], "govern", vote)
    with rejected("proposal_mismatch"):
        client.send(governors[1], "govern", {**vote, "value": policy_document(d.world)})
    with rejected("governor_required"):
        client.send(f"auditor-{ORG}", "govern", vote)
    client.send(governors[1], "govern", vote)
    assert d.network.state()["policy_changes"] == 0
    client.send(governors[2], "govern", vote)
    state = d.network.state()
    assert state["policy_changes"] == 1 and state["approvals"] == {}
    assert state["policy_roots"] != state["policy_previous"]["roots"]


def test_wrong_policy_is_refused_and_a_tariff_change_keeps_attested_intervals_provable(tmp_path):
    with deployment(tmp_path, genesis_options={"policy_grace_ms": 0}) as d:
        assert chat(d, ORG, "intern").status == 200
        audit = d.audits[ORG]
        assert audit.pipeline.drain()["error"] is None
        client = audit.pipeline.ledger
        circuit = d.manifest["circuit_id"]

        # Wrong policy: the prover uses a cheaper tariff than the governed one. Its proof is for
        # another policy root than the one the registrar attested, so the ledger refuses it.
        assert chat(d, ORG, "intern").status == 200
        audit, interval, witness, statement = prepared_interval(d)
        cheap = json.loads(dump(witness))
        first = cheap["records"][0]
        used = next(
            row
            for row in cheap["policy"]["rows"]
            if (row["site"], row["model"], row["tier"]) == (first["site"], first["model"], first["tier"])
        )
        used["price"] = 1
        first["charge"] = fh.charge(used, first["units"])
        discount = d.worker.call("prove", cheap, circuit=circuit)["result"]
        honest = fh.batch_totals(witness["policy"], witness["records"])[fh.T["charge"]]
        assert discount["public"][1] != str(audit.pipeline.policy_root)
        assert int(discount["batch_totals"][fh.T["charge"]]) < honest
        with rejected("invalid_proof"):
            client.send(
                f"prover-{ORG}",
                "batch",
                {
                    **statement,
                    "proof": discount["proof"],
                    "new_acc": discount["public"][4],
                    "batch_commitment": discount["public"][5],
                },
            )
        # One more event arrives after that interval was closed.
        assert chat(d, ORG, "intern").status == 200
        audit.pipeline.deliver()

        adopt_tariff(d, client)
        # The interval attested under the replaced tariff is still proven against that tariff.
        result = audit.pipeline.tick()
        assert result["error"] is None and d.network.state()["streams"][ORG]["epoch"] == 2
        # Work normalized under the replaced tariff can no longer be attested (no grace here),
        # and the gateway stops accepting work it could not prove.
        assert audit.pipeline.unavailable() == "audit_policy_out_of_date"
        assert chat(d, ORG, "intern").status == 403
        result = audit.pipeline.tick(close=True)
        assert result["error"] == "ungoverned_policy"
        stream = d.network.state()["streams"][ORG]
        assert stream["epoch"] == 2 and stream["source"] is None
        assert audit.registrar.status()["unproven_events"] == 1
        report = export(d.world, d.network)
        assert verify_report(d.world, report, digest(d.genesis))["proofs_verified"] == 2

    with deployment(tmp_path / "grace") as d:  # default grace window of one hour
        audit = d.audits[ORG]
        assert chat(d, ORG, "intern").status == 200
        audit.pipeline.deliver()
        adopt_tariff(d, audit.pipeline.ledger)
        # Inside the grace window the registrar can still close what it normalized before.
        assert audit.pipeline.drain()["error"] is None
        state = d.network.state()
        assert state["streams"][ORG]["epoch"] == 1
        (envelope,) = ledger.envelopes(d.world, d.genesis, history(d))[0]
        key = f"{CURVE}/{d.manifest['tariff_rows']}"
        assert envelope["public"]["policy_root"] == state["policy_previous"]["roots"][key]
        assert envelope["public"]["policy_root"] != state["policy_roots"][key]


def test_disabled_key_stops_new_admissions_but_not_archival_checks_and_state_stays_bounded(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        client = audit.pipeline.ledger
        governors = [f"governor-{org}" for org in d.world.network.organisations]
        circuit = d.manifest["circuit_id"]
        disable = {"proposal": "disable-1", "action": "disable_circuit", "subject": circuit, "value": None}
        for governor in governors[:2]:
            client.send(governor, "govern", disable)
        # Two approvals are not a decision: proofs are still admitted.
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None
        (accepted,) = ledger.envelopes(d.world, d.genesis, history(d))[0]
        assert ledger.verify_envelope(accepted, d.network.state()["circuits"]) == "active"

        assert chat(d, ORG, "intern").status == 200
        audit, interval, witness, statement = prepared_interval(d)
        client.send(governors[2], "govern", disable)
        state = d.network.state()
        assert (
            state["circuits"][circuit]["status"] == "disabled"
            and state["circuits"][circuit]["status_changed_ms"]
        )
        # Emergency disabling: nothing new is admitted under the key.
        with rejected("circuit_not_active"):
            client.send(f"prover-{ORG}", "batch", statement)
        assert audit.pipeline.tick()["error"] == "circuit_not_active"
        # Historical evidence stays verifiable, from the retained key.
        assert ledger.verify_envelope(accepted, state["circuits"]) == "disabled"
        assert verify_report(d.world, export(d.world, d.network), digest(d.genesis))["proofs_verified"] == 1

        # Open proposals are capped, so governance cannot grow state past the chain's limit.
        retire = {"action": "retire_circuit", "subject": circuit, "value": None}
        for index in range(ledger.MAX_OPEN_PROPOSALS):
            client.send(governors[index % 4], "govern", {**retire, "proposal": f"p-{index}"})
        with rejected("too_many_open_proposals"):
            client.send(governors[0], "govern", {**retire, "proposal": "one-too-many"})
        assert len(d.network.state()["approvals"]) == ledger.MAX_OPEN_PROPOSALS
        oversized = {**d.genesis["circuits"][circuit], "rows": 16, "vk": "A" * (ledger.MAX_VK_TEXT + 1)}
        # A registry entry cannot carry an oversized key either.
        with rejected("invalid_circuit"):
            ledger.check_circuit(oversized)
        assert len(dump(d.network.state())) < 60_000


# --- 4. a subset cannot stand in for the registered interval --------------------------------


def test_selected_subset_cannot_masquerade_as_the_complete_registered_interval(tmp_path):
    with deployment(tmp_path) as d:
        for _ in range(3):
            assert chat(d, ORG, "intern").status == 200
        audit, interval, witness, statement = prepared_interval(d)
        attested = d.network.state()["streams"][ORG]["source"]["root"]
        assert interval["count"] == 3 and attested == interval["root"]

        # The prover drops one registered record. The proof it can make is for another interval.
        subset = {**witness, "records": witness["records"][:2]}
        partial = d.worker.call("prove", subset, circuit=d.manifest["circuit_id"])["result"]
        assert partial["count"] == 2 and partial["public"][2] != attested
        with rejected("invalid_proof"):
            audit.pipeline.ledger.send(
                f"prover-{ORG}",
                "batch",
                {**statement, "proof": partial["proof"], "new_acc": partial["public"][4],
                 "batch_commitment": partial["public"][5]},
            )  # fmt: skip
        # Reordering is a different interval too: the records commit to their sequence numbers.
        swapped = {
            **witness,
            "records": [witness["records"][1], witness["records"][0], witness["records"][2]],
        }
        reordered = d.worker.call("prove", swapped, circuit=d.manifest["circuit_id"])["result"]
        assert reordered["public"][2] != attested
        # Accounting rules are enforced on the hidden records, not trusted from the host.
        cheaper = json.loads(dump(witness))
        cheaper["records"][0]["charge"] -= 1
        with pytest.raises(prover.ProverError, match="charge_does_not_follow_tariff"):
            d.worker.call("prove", cheaper, circuit=d.manifest["circuit_id"])
        assert audit.pipeline.drain()["error"] is None and totals(audit)["attempts"] == 3


# --- 5. native/circuit agreement and canonical serialization -------------------------------


@pytest.mark.parametrize("curve", fh.CURVES)
def test_python_go_and_circuit_commitments_agree(curve):
    zk = toolchain()
    committed = json.loads((fh.ARTIFACTS / "vectors" / f"usage-batch-v1-{curve}.json").read_text())
    # The checked-in vectors are what the pinned prover produces today.
    assert prover.run_tool(zk.binary, "vectors", "--curve", curve) == committed
    assert prover.run_tool(zk.binary, "params", "--curve", curve) == json.loads(
        (fh.ARTIFACTS / "params" / f"poseidon2-{curve}.json").read_text()
    )
    field = fh.field(curve)
    assert str(field.modulus) == committed["modulus"]
    for left, right, out in committed["compress"]:
        assert field.compress(int(left), int(right)) == int(out)
    for item in committed["tagged"]:
        assert field.tagged(item["tag"], [int(value) for value in item["items"]]) == int(item["digest"])
    batch, given = committed["batch"], committed["batch"]["input"]
    domain, gap, first = int(given["domain"]), given["gap_count"], given["prev"]["next_seq"]
    leaves = []
    for index, record in enumerate(given["records"]):
        assert [str(word) for word in fh.pack_record(record, first + gap + index)] == batch["packed"][index]
        leaves.append(field.leaf(domain, record, first + gap + index))
    assert [str(leaf) for leaf in leaves] == batch["leaves"][: len(leaves)]
    observed = fh.batch_totals(given["policy"], given["records"], gap)
    assert [str(value) for value in observed] == batch["batch_totals"]
    new = {
        "next_seq": batch["new_next_seq"],
        "batches": batch["new_batches"],
        "totals": [int(value) for value in batch["new_totals"]],
        "blinding": int(given["new_blinding"]),
    }
    previous = {"next_seq": first, "batches": given["prev"]["batches"],
                "totals": [int(value) for value in given["prev"]["totals"]], "blinding": 0}  # fmt: skip
    public = [
        domain,
        field.policy_root(given["policy"], batch["tariff_rows"]),
        field.source_root(domain, first, gap, leaves, int(given["interval_blinding"]), batch["rows"]),
        field.acc(domain, previous),
        field.acc(domain, new),
        field.batch_commitment(domain, first, gap, len(leaves), observed, int(given["batch_blinding"])),
        1,
    ]
    assert [str(value) for value in public] == batch["public"]
    assert tuple(batch["total_names"]) == fh.TOTALS and tuple(batch["public_names"]) == fh.PUBLIC_NAMES


def test_go_circuit_soundness_suite_passes():
    done = subprocess.run(
        ["go", "test", "./...", "-count=1"], cwd=fh.ARTIFACTS, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]


def sample_record(**changes):
    record = {
        "network": "onegov-test", "origin": ORG, "requester": None, "job": str(uuid.uuid4()),
        "attempt": str(uuid.uuid4()), "kind": 0, "first_attempt": 1, "executor": "uitvoering",
        "site": "uvo-rc1", "model": "nl-middel-32b", "classification": 2, "tier": 1, "task": "chat",
        "relation": 1, "policy_version": "0.2", "tariff_version": "audit-tariff-fictional-1", "outcome": 1,
        "source": 1, "in_tokens": 14, "out_tokens": 12, "units": 9, "charge": 2, "adj_credit": 0,
        "adj_debit": 0, "ref_seq": None, "evidence_kind": 0, "receipt": b'{"synthetic":"receipt"}',
        "receipt_key": "ab" * 48, "accepted_at": 1_796_000_000, "first_persisted_at": 1_796_000_000,
        "deadline": 1_798_592_000, "content_manifest": None, "content_purpose": None,
        "content_blinding": None,
    }  # fmt: skip
    record.update(changes)
    return record


def test_canonical_record_serialization_round_trips_and_rejects_invalid_encodings():
    record = sample_record()
    raw = records.encode(record)
    assert records.decode(raw) == record and records.encode(records.decode(raw)) == raw
    blob = records.seal(record, 12345)
    assert records.unseal(blob) == (record, 12345)
    # Unknown usage is absent, never zero; absent and zero encode differently.
    unknown = sample_record(source=0, in_tokens=None, out_tokens=None, units=None, charge=None, outcome=3,
                            evidence_kind=1, receipt=None, receipt_key=None, accepted_at=None)  # fmt: skip
    assert records.decode(records.encode(unknown))["units"] is None
    assert records.project(unknown, {"sites": {"uvo-rc1": 6}, "models": {"nl-middel-32b": 4}})["units"] == 0

    invalid = {
        "truncated_record": raw[:-1],
        "trailing_record_bytes": raw + b"\x00",
        "unsupported_record": b"OGAR\x02" + raw[5:],
        "invalid_record_text": raw.replace(b"onegov-test", b"onegov test"),
    }
    presence = raw.index(b"\x00", len(records.MAGIC) + 2 + 11 + 2 + len(ORG))
    invalid["noncanonical_record"] = raw[:presence] + b"\x02" + raw[presence + 1 :]
    for code, data in invalid.items():
        with pytest.raises(records.RecordError, match=f"^{code}$"):
            records.decode(data)
    semantic = {
        "invalid_record_fields": [{**record, "prompt": "x"}, {k: v for k, v in record.items() if k != "job"}],
        "invalid_record_enum": [
            sample_record(outcome=7),
            sample_record(classification=4),
            sample_record(tier=3),
        ],
        "usage_presence": [sample_record(units=None), sample_record(source=0)],
        "kind_outcome_mismatch": [sample_record(kind=1), sample_record(outcome=0)],
        "attempt_carries_adjustment": [sample_record(adj_credit=1), sample_record(ref_seq=0)],
        "evidence_presence": [sample_record(receipt=None), sample_record(evidence_kind=1)],
        "content_presence": [sample_record(content_purpose="review")],
        "invalid_record_integer": [
            sample_record(in_tokens=1 << 32),
            sample_record(units=-1),
            sample_record(units=1.5),
        ],
        "invalid_record_text": [sample_record(task="chat\n"), sample_record(origin="geméénten")],
        "invalid_record_identifier": [
            sample_record(job="not-a-uuid"),
            sample_record(attempt=record["job"].upper()),
        ],
        "invalid_retention": [sample_record(deadline=1)],
    }
    for code, cases in semantic.items():
        for case in cases:
            with pytest.raises(records.RecordError, match=f"^{code}$"):
                records.encode(case)
    # Field elements are never reduced or truncated silently.
    field = fh.field(CURVE)
    for text in ("", "01", "-1", "1e3", " 1", str(field.modulus), "9" * 79):
        with pytest.raises(fh.FieldError):
            field.parse(text)
    with pytest.raises(fh.FieldError):
        fh.limbs(b"\x00" * 31)
    hi, lo = fh.limbs(bytes(range(32)))
    assert (hi << 128 | lo).to_bytes(32, "big") == bytes(range(32))


def test_python_and_go_agree_on_the_canonical_record_serialization():
    zk = toolchain()
    committed = json.loads((fh.ARTIFACTS / "vectors" / "record-v1.json").read_text())
    # The checked-in vectors are what the Python reference produces today.
    assert committed == json.loads(dump(records.vectors()))
    assert len(committed["valid"]) >= 4 and len({item["error"] for item in committed["invalid"]}) >= 12
    with prover.Worker(zk.binary) as worker:
        for item in committed["valid"]:
            raw = bytes.fromhex(item["hex"])
            ours = records.decode(raw)
            theirs = worker.call("record", {"hex": item["hex"]})
            assert theirs["record"] == records.jsonable(ours) == item["record"]
            hi, lo = fh.limbs(records.evidence_digest(raw))
            assert (theirs["evidence_hi"], theirs["evidence_lo"]) == (str(hi), str(lo))
            assert (item["evidence_hi"], item["evidence_lo"]) == (str(hi), str(lo))
        # Both implementations reject the same bytes with the same stable code.
        for item in committed["invalid"]:
            with pytest.raises(records.RecordError, match=f"^{item['error']}$"):
                records.decode(bytes.fromhex(item["hex"]))
            with pytest.raises(prover.ProverError, match=f"^{item['error']}$"):
                worker.call("record", {"hex": item["hex"]})
        with pytest.raises(prover.ProverError, match="^invalid_request$"):
            worker.call("record", {"hex": "zz"})


def test_prover_boundary_rejects_noncanonical_and_unknown_input():
    zk = toolchain()
    field = fh.field(CURVE)
    given = json.loads((fh.ARTIFACTS / "vectors" / f"usage-batch-v1-{CURVE}.json").read_text())["batch"][
        "input"
    ]
    given["circuit"] = zk.manifest["circuit_id"]
    cases = {
        "invalid_request": [
            {**given, "job": "x"},
            {**given, "records": [{**given["records"][0], "prompt": "x"}]},
        ],
        "invalid_field_element": [
            {**given, "domain": "0" + given["domain"]},
            {**given, "domain": str(field.modulus)},
        ],
        "wrong_circuit": [{**given, "circuit": fh.circuit_id(CURVE, 4, 4)}],
        "invalid_totals_length": [
            {**given, "prev": {**given["prev"], "totals": given["prev"]["totals"][1:]}}
        ],
    }
    with prover.Worker(zk.binary, zk.artifacts) as worker:
        for code, bodies in cases.items():
            for body in bodies:
                with pytest.raises(prover.ProverError, match=f"^{code}$"):
                    worker.call("prove", body, circuit=zk.manifest["circuit_id"])
        with pytest.raises(prover.ProverError, match="^unknown_circuit$"):
            worker.call("prove", given, circuit="../../etc/passwd")
        with pytest.raises(prover.ProverError, match="^unsupported_operation$"):
            worker.call("shell", {})
        assert worker.call("ping")["ok"] is True
    # The verifier interface validates schema, encoding and length before verifying.
    vk = zk.manifest["vk"]
    with pytest.raises(prover.ProverError, match="^invalid_public_input_length$"):
        prover.verify(CURVE, vk, "AAAA", [1] * 6)
    with pytest.raises(prover.ProverError, match="^invalid_public_input$"):
        prover.verify(CURVE, vk, "AAAA", [1] * 6 + [field.modulus])
    with pytest.raises(prover.ProverError, match="^malformed_proof$"):
        prover.verify(CURVE, vk, "", [1] * 7)
    with pytest.raises(prover.ProverError, match="^invalid_verification_key$"):
        prover.verify(CURVE, base64.b64encode(b"\x01" * 64).decode(), "AAAA", [1] * 7)


def test_audit_api_document_is_valid_and_names_every_served_endpoint():
    import yaml
    from openapi_spec_validator import validate

    spec = yaml.safe_load((fh.ARTIFACTS / "openapi.yaml").read_text())
    validate(spec)
    assert set(spec["paths"]) == {
        "/audit/v1/status",
        "/audit/v1/attempts",
        "/audit/v1/attempts/{attempt}",
        "/audit/v1/attempts/{attempt}/content",
        "/audit/v1/attempts/{attempt}/erase",
        "/audit/v1/epochs/{epoch}",
    }


# --- 6. authorized lookup, and denial across tenants and roles ------------------------------


def test_authorized_job_lookup_and_denial_across_tenant_and_role_boundaries(tmp_path):
    content = {ORG: lambda workload: {"purpose": "synthetic_quality_review", "retention_s": 3600}}
    with deployment(tmp_path, content=content) as d:
        job = chat(d, ORG, "vertrouwelijk")
        foreign = chat(d, OTHER, "intern")
        audit, other = d.audits[ORG], d.audits[OTHER]
        assert audit.pipeline.drain()["error"] is None and other.pipeline.drain()["error"] is None
        path = f"/audit/v1/attempts/{job.attempt}"
        with deploy.serve(audit.service) as api, deploy.serve(other.service) as other_api:
            status, detail = call(api, path, audit.tokens["auditor"])
            record = detail["events"][0]["record"]
            assert status == 200 and record["job"] == job.job and record["classification"] == "vertrouwelijk"
            assert {record["outcome"], record["policy_version"], record["tariff_version"]} == {
                "completed", "0.2", "audit-tariff-fictional-1",
            }  # fmt: skip
            assert record["usage"]["units_milli_rwu"] > 0 and record["charge_credits"] > 0
            assert MESSAGE not in dump(detail), "job inspection must not return content"
            status, listing = call(api, "/audit/v1/attempts", audit.tokens["auditor"])
            assert status == 200 and [row["attempt"] for row in listing["attempts"]] == [job.attempt]

            # Content needs its own role and a stated purpose.
            assert call(api, path + "/content", audit.tokens["auditor"], {"purpose": "review"})[0] == 403
            assert call(api, path + "/content", audit.tokens["content_auditor"], {})[0] == 400
            status, body = call(
                api, path + "/content", audit.tokens["content_auditor"], {"purpose": "review"}
            )
            assert status == 200 and MESSAGE in body["request"] and body["retention_purpose"]
            # Request and result are both readable, and both match their salted digests.
            assert (
                body["digests_match"] is True
                and body["result"] == job.response["choices"][0]["message"]["content"]
            )
            with audit.registrar.tx() as db:
                reference = json.loads(db.execute("SELECT content FROM attempts").fetchone()[0])
            unsalted = hashlib.sha256(body["request"].encode()).hexdigest()
            assert reference["request_sha256"] != unsalted and len(reference["request_sha256"]) == 64

            denied = [
                call(api, path, other.tokens["auditor"]),  # another organisation's auditor
                call(other_api, path, audit.tokens["auditor"]),  # this auditor at another organisation
                call(api, path, d.state.workload_token(ORG, "vertrouwelijk")),  # an ordinary workload client
                call(api, path, audit.tokens["observer"]),
                call(api, path, audit.tokens["erasure_officer"]),
                call(api, path, audit.tokens["content_auditor"]),
                call(api, path + "/erase", audit.tokens["auditor"], {}),
                call(api, path, "x" * 43),
                call(api, "/audit/v1/status", ""),
            ]
            assert [status for status, _ in denied] == [403] * len(denied)
            assert all(job.job not in dump(payload) for _, payload in denied)
            # A valid role at the right organisation still cannot see another tenant's job.
            assert call(api, f"/audit/v1/attempts/{foreign.attempt}", audit.tokens["auditor"])[0] == 410
            assert call(other_api, path, other.tokens["auditor"])[0] == 410
            assert call(api, "/audit/v1/attempts/not-a-uuid", audit.tokens["auditor"])[0] == 410
            status, overview = call(api, "/audit/v1/status", audit.tokens["observer"])
            assert status == 200 and overview["retained_records"] == 1 and job.job not in dump(overview)
            status, _ = call(api, "/market/v1", audit.tokens["auditor"])
            assert status == 404


# --- 7. nothing private in replicated, exported or logged material --------------------------


def test_no_private_material_in_ledger_exports_state_validator_stores_or_logs(tmp_path, capfd):
    content = {ORG: lambda workload: {"purpose": "synthetic_quality_review", "retention_s": 3600}}
    with deployment(tmp_path, content=content) as d:
        jobs = [
            chat(d, ORG, "vertrouwelijk"),
            chat(d, ORG, "bijzonder", "classificeren"),
            chat(d, ORG, "openbaar"),
        ]
        refused = chat(d, ORG, "bijzonder", "analyse")
        audit = d.audits[ORG]
        assert audit.pipeline.drain()["error"] is None and audit.pipeline.disclose() == 0
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None

        forbidden = {MESSAGE, str(tmp_path)}
        for job in [*jobs, refused]:
            forbidden |= {job.job, job.attempt}
        forbidden |= {job.response["choices"][0]["message"]["content"] for job in jobs}
        forbidden |= {d.state.workload_token(ORG, name) for name in fh.CLASSES} | set(audit.tokens.values())
        with audit.registrar.tx() as db:
            rows = db.execute("SELECT leaf, item, grp FROM journal").fetchall()
            blindings = db.execute("SELECT blinding_item, batch_item FROM intervals").fetchall()
        for leaf, item, group in rows:
            record, blinding = records.unseal(audit.vault.get(item, purpose="test_scan"))
            forbidden |= {leaf, item, group, str(blinding), record["receipt_key"] or leaf}
            forbidden |= (
                {json.loads(record["receipt"])["signatures"]["ed25519"]} if record["receipt"] else set()
            )
        for blinding_item, batch_item in blindings:
            forbidden |= {blinding_item, batch_item}
            forbidden.add(str(int.from_bytes(audit.vault.get(blinding_item, purpose="test_scan"), "big")))
            forbidden.add(json.loads(audit.vault.get(batch_item, purpose="test_scan"))["blinding"])
        forbidden.discard(None)
        assert len(forbidden) > 40

        report = export(d.world, d.network)
        organisation_view = public_summary(d.world, d.genesis, history(d), retention=audit.service.status())
        haystacks = {
            "export": dump(report),
            "state": dump(d.network.state()),
            "envelopes": dump(ledger.envelopes(d.world, d.genesis, history(d))[0]),
            "organisation_summary": dump(organisation_view),
        }
        for path in tmp_path.glob("*.db*"):
            haystacks["validator:" + path.name] = path.read_bytes().decode("latin-1")
        assert sum(name.startswith("validator:") for name in haystacks) >= 4
        captured = capfd.readouterr()
        haystacks["stdout"], haystacks["stderr"] = captured.out, captured.err
        for name, text in haystacks.items():
            leaked = [value for value in forbidden if value in text]
            assert not leaked, f"{name} discloses private material ({len(leaked)} values)"

        # The portal page accepts exactly these summaries and renders nothing private from them.
        sys.path.insert(0, str(fh.ARTIFACTS.parent / "dashboard"))
        import audit_view

        for view in (organisation_view, report["summary"]):
            html = audit_view.page(view).decode()
            assert "Bewijs geverifieerd" in html and not [value for value in forbidden if value in html]
        assert "Bewaartermijn en verwijdering" in audit_view.page(organisation_view).decode()
        assert "Bewaartermijn en verwijdering" not in audit_view.page(report["summary"]).decode()
        with pytest.raises(ValueError):
            audit_view.page({**report["summary"], "job": jobs[0].job})

        # A replicated record is exactly one of four closed shapes.
        shapes = {
            "source": {"stream", "epoch", "revision", "root", "policy", "verification", "attestation"},
            "batch": {"stream", "epoch", "circuit", "proof", "new_acc", "batch_commitment", "gap"},
            "disclose": {"stream", "epoch", "opening"},
        }
        for tx in transactions(d):
            assert set(tx["payload"]) == shapes[tx["kind"]]
        assert report["summary"]["retention"] is None and report["summary"]["audience"] == "public"
        # Delivered retry payloads are gone from the runtime store.
        assert audit.pipeline.sink.backlog(ORG) == {"outbox": 0, "in_flight": 0}
        with d.state.registry._transaction() as db:
            assert db.execute("SELECT COUNT(*) FROM audit_outbox").fetchone()[0] == 0


def test_small_cohorts_stay_protected_and_reports_cannot_be_subtracted(tmp_path):
    with deployment(tmp_path, min_cohort=3) as d:
        audit = d.audits[ORG]
        client = audit.pipeline.ledger
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None

        def opening():
            value = audit.registrar.opening()
            return {
                "next_seq": str(value["next_seq"]),
                "batches": str(value["batches"]),
                "totals": [str(item) for item in value["totals"]],
                "blinding": str(value["blinding"]),
            }

        # One attempt is an individual's usage: the pipeline does not offer it, the ledger refuses it.
        assert audit.pipeline.disclose() is None
        with rejected("disclosure_below_cohort_minimum"):
            client.send(f"auditor-{ORG}", "disclose", {"stream": ORG, "epoch": 0, "opening": opening()})
        assert d.network.state()["streams"][ORG]["disclosure"] is None
        for _ in range(2):
            assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None
        forged = opening()
        forged["totals"][fh.T["charge"]] = "0"
        with rejected("opening_mismatch"):
            client.send(f"auditor-{ORG}", "disclose", {"stream": ORG, "epoch": 1, "opening": forged})
        with rejected("only_latest_epoch_disclosable"):
            client.send(f"auditor-{ORG}", "disclose", {"stream": ORG, "epoch": 0, "opening": opening()})
        with rejected("auditor_required"):
            client.send(f"prover-{ORG}", "disclose", {"stream": ORG, "epoch": 1, "opening": opening()})
        assert audit.pipeline.disclose() == 1
        disclosed = d.network.state()["streams"][ORG]["disclosure"]
        assert disclosed["totals"][fh.T["attempts"]] == "3"

        # One more attempt: a second report would isolate it by subtraction, so it is refused.
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None
        assert audit.pipeline.disclose() is None
        with rejected("disclosure_below_cohort_minimum"):
            client.send(f"auditor-{ORG}", "disclose", {"stream": ORG, "epoch": 2, "opening": opening()})
        assert d.network.state()["streams"][ORG]["disclosure"] == disclosed


def test_cohort_rule_also_covers_billable_completions_and_adjustments(tmp_path):
    zero = [0] * len(fh.TOTALS)

    def window(**values):
        totals = list(zero)
        for name, value in values.items():
            totals[fh.T[name]] = value
        return totals

    assert ledger.cohort_allows(window(attempts=5, billable=5), zero, 5)
    assert ledger.cohort_allows(window(attempts=5, billable=0), zero, 5)
    # Five attempts of which one is billable would publish that one job's usage and charge.
    assert not ledger.cohort_allows(window(attempts=5, billable=1), zero, 5)
    assert not ledger.cohort_allows(window(attempts=9, billable=5, adjustments=1), zero, 5)
    assert not ledger.cohort_allows(window(attempts=4, billable=4), zero, 5)
    earlier = window(attempts=5, billable=5)
    assert not ledger.cohort_allows(window(attempts=10, billable=6), earlier, 5)
    assert ledger.cohort_allows(window(attempts=10, billable=10, adjustments=5), earlier, 5)

    with deployment(tmp_path, min_cohort=3) as d:
        audit = d.audits[ORG]
        client = audit.pipeline.ledger
        assert chat(d, ORG, "intern").status == chat(d, ORG, "intern").status == 200
        assert chat(d, ORG, "bijzonder", "analyse").response["state"] == "rejected"
        assert audit.pipeline.drain()["error"] is None
        value = audit.registrar.opening()
        opening = {
            "next_seq": str(value["next_seq"]),
            "batches": str(value["batches"]),
            "totals": [str(item) for item in value["totals"]],
            "blinding": str(value["blinding"]),
        }
        # Three attempts, but only two billable completions: their usage stays protected.
        assert audit.pipeline.disclose() is None
        with rejected("disclosure_below_cohort_minimum"):
            client.send(f"auditor-{ORG}", "disclose", {"stream": ORG, "epoch": 0, "opening": opening})
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None and audit.pipeline.disclose() == 1


def test_governance_inputs_are_bounded_and_replay_matches_validators_after_a_proposal_lapses(tmp_path):
    with deployment(tmp_path, genesis_options={"proposal_ttl_ms": 300}) as d:
        audit = d.audits[ORG]
        client = audit.pipeline.ledger
        governors = [f"governor-{org}" for org in d.world.network.organisations]
        circuit = d.manifest["circuit_id"]
        spec = d.genesis["circuits"][circuit]

        # A registry entry's key digest is checked against the key bytes it carries.
        with rejected("invalid_circuit"):
            ledger.check_circuit({**spec, "vk_sha256": "0" * 64})
        with rejected("invalid_circuit"):
            ledger.check_circuit({**spec, "cs_sha256": "not-a-digest"})
        assert ledger.check_circuit(spec) == spec
        # A new setup for the same circuit shape is registered under a labelled identifier.
        assert ledger.circuit_name(circuit, spec) and ledger.circuit_name(circuit + "_ceremony-2027", spec)
        assert not ledger.circuit_name(circuit + "_Not Valid", spec)
        assert not ledger.circuit_name(fh.circuit_id(CURVE, ROWS * 2, spec["tariff_rows"]), spec)
        assert fh.circuit_id(CURVE, ROWS, spec["tariff_rows"], "ceremony-2027") == circuit + "_ceremony-2027"

        # A policy document cannot smuggle unbounded content into replicated state.
        bloated = json.loads(dump(policy_document(d.world)))
        bloated["source"]["note"] = "x" * 8000
        vote = {"proposal": "bloat", "action": "set_policy", "subject": "policy", "value": bloated}
        for governor in governors[:2]:
            client.send(governor, "govern", vote)
        with rejected("invalid_policy"):
            client.send(governors[2], "govern", vote)
        extra = {**json.loads(dump(policy_document(d.world))), "comment": "x"}
        vote = {"proposal": "extra", "action": "set_policy", "subject": "policy", "value": extra}
        for governor in governors[:2]:
            client.send(governor, "govern", vote)
        with rejected("invalid_fields"):
            client.send(governors[2], "govern", vote)
        # One organisation cannot occupy every proposal slot.
        retire = {"action": "retire_circuit", "subject": circuit, "value": None}
        for index in range(ledger.PROPOSALS_PER_ORGANISATION):
            client.send(governors[3], "govern", {**retire, "proposal": f"mine-{index}"})
        with rejected("too_many_open_proposals"):
            client.send(governors[3], "govern", {**retire, "proposal": "mine-too-many"})
        assert len(d.network.state()["approvals"]) == 6

        # The proposals lapse. Validators drop them at the next block, and the independent
        # replay reaches exactly the same state.
        time.sleep(0.4)
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None
        state = d.network.state()
        assert state["approvals"] == {} and state["policy_changes"] == 0
        report = export(d.world, d.network)
        assert verify_report(d.world, report, digest(d.genesis))["proofs_verified"] == 1
        _, replayed = ledger.envelopes(d.world, report["genesis"], report["chain"])
        assert replayed == state


def test_a_new_setup_is_registered_by_three_organisations_and_replaces_the_retired_key(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        client = audit.pipeline.ledger
        governors = [f"governor-{org}" for org in d.world.network.organisations]
        old = d.manifest["circuit_id"]
        assert chat(d, ORG, "intern").status == 200 and audit.pipeline.drain()["error"] is None

        # A second setup of the same circuit shape gets its own governed identifier.
        fresh = deploy.artifacts(d.zk.binary, tmp_path / "second-setup", CURVE, ROWS, label="rehearsal-1")
        new = fresh["circuit_id"]
        assert new == old + "_rehearsal-1" and fresh["vk_sha256"] != d.manifest["vk_sha256"]
        spec = deploy.circuit_spec(fresh, setup="rehearsal-not-a-ceremony")
        register = {"proposal": "key-2", "action": "register_circuit", "subject": new, "value": spec}
        with rejected("governor_required"):
            client.send(f"prover-{ORG}", "govern", register)
        for governor in governors[:2]:
            client.send(governor, "govern", register)
        assert new not in d.network.state()["circuits"]  # two organisations do not decide
        with rejected("proposal_mismatch"):
            client.send(governors[2], "govern", {**register, "value": {**spec, "vk": d.manifest["vk"]}})
        client.send(governors[2], "govern", register)
        retire = {"proposal": "retire-1", "action": "retire_circuit", "subject": old, "value": None}
        for governor in governors[1:]:
            client.send(governor, "govern", retire)
        circuits = d.network.state()["circuits"]
        assert (circuits[old]["status"], circuits[new]["status"], circuits[new]["setup"]) == (
            "retired", "active", "rehearsal-not-a-ceremony",
        )  # fmt: skip

        # The retired key admits nothing new.
        other = d.audits[OTHER]
        assert chat(d, OTHER, "intern").status == 200
        assert other.pipeline.tick(close=True)["error"] == "circuit_not_active"
        # A registrar reloaded with the new key continues the same stream from its hidden state.
        with prover.Worker(d.zk.binary, tmp_path / "second-setup") as worker:
            renewed = deploy.install(
                d.state, d.world, d.directory / "audit", d.network, d.keys, d.signers, worker, fresh,
                clock=d.clock,
            )[ORG]  # fmt: skip
            assert chat(d, ORG, "intern").status == 200
            assert renewed.pipeline.drain()["error"] is None and totals(renewed)["attempts"] == 2
        envelopes, state = ledger.envelopes(d.world, d.genesis, history(d))
        assert [item["circuit"] for item in envelopes] == [old, new]
        # Evidence accepted under the retired key still verifies and is labelled by its status.
        assert [ledger.verify_envelope(item, state["circuits"]) for item in envelopes] == [
            "retired",
            "active",
        ]
        report = export(d.world, d.network)
        assert verify_report(d.world, report, digest(d.genesis))["proofs_verified"] == 2
        assert (
            report["summary"]["circuit"]["id"] == new and report["summary"]["circuit"]["status"] == "active"
        )


# --- 12. the legacy market path refuses sealed classes; legacy behaviour is unchanged -------


def test_legacy_market_rejects_sealed_classes_and_keeps_legacy_genesis_unchanged(tmp_path):
    world = load_world()
    legacy, *_ = provision(world)
    assert "sealed_classes" not in legacy and "sealed_classes" not in initial_state(legacy)
    genesis, keys, validators = provision(world, sealed_classes=SEALED_CLASSES)
    assert initial_state(genesis)["sealed_classes"] == sorted(SEALED_CLASSES)
    with Network(tmp_path, world, genesis, validators) as network:
        operator = Operator(network, keys)
        worker = provision_employee(operator, "gemeenten", "gemeenten", ["interactief"])
        operator.offer("uvo-rc1", 12_000, 15)
        for classification in SEALED_CLASSES:
            with rejected("confidential_profile_requires_audit_path"):
                operator.bid(worker, classification)
        assert network.state()["jobs"] == {}
        assert operator.bid(worker, "openbaar")["state"] == "RESERVED"
    # A gateway under the audit profile does not dispatch its sealed classes through the market either.
    job = {"state": "DISPATCHED", "org": "gemeenten", "class": "bijzonder"}
    gateway = SimpleNamespace(
        gw=SimpleNamespace(org="gemeenten"),
        registry=SimpleNamespace(audit_sink=SimpleNamespace(sealed_classes=frozenset(SEALED_CLASSES))),
    )
    with rejected("confidential_profile_requires_audit_path"):
        execute(SimpleNamespace(state=lambda: {"jobs": {"r": job}}), gateway, None, "", "r", {})
