"""Qualify the optional blob ledger: encrypted, expiring replicas held by the validators.

The audit ledger commits to a digest, a size and an expiry. The ciphertext is a sidecar
that every voting validator stores and deletes at the expiry. Validators use real time,
so the expiry test waits about two seconds.
"""

from __future__ import annotations

import hashlib
import os
import time

import pytest
from confidential_audit_support import ORG, OTHER, chat, deployment, history, toolchain, transactions

from inferentienet.confidential_audit import deploy, ledger, replica
from inferentienet.confidential_audit.demo import export, verify_report
from inferentienet.confidential_audit.journal import AuditError
from inferentienet.confidential_audit.vault import Unavailable
from inferentienet.onchain_market.chain import audit_chain, clock_ms
from inferentienet.onchain_market.protocol import MarketRejected, digest

DAY_MS = 24 * 3600 * 1000


def replicated(directory, **options):
    zk = toolchain()
    return deployment(directory, genesis_options={"blob_ledger": deploy.blob_ledger(zk.manifest)}, **options)


def stream(d, org=ORG):
    return d.network.state()["streams"][org]


def finalize_without_replica(d, org=ORG, count=1):
    """One more finalized interval that the pipeline has not replicated."""
    pipeline = d.audits[org].pipeline
    rule, pipeline.blob_rule = pipeline.blob_rule, None
    try:
        for _ in range(count):
            assert chat(d, org, "vertrouwelijk").status == 200
        assert pipeline.drain()["error"] is None
    finally:
        pipeline.blob_rule = rule
    return stream(d, org)["epoch"] - 1


def commitment(d, epoch, blob, *, expires_in_ms=60_000, **changes):
    payload = {
        "stream": ORG,
        "epoch": epoch,
        "digest": hashlib.sha256(blob).hexdigest(),
        "size": len(blob),
        "expires_ms": clock_ms() + expires_in_ms,
    }
    return {**payload, **changes}


def validator_files(d):
    return b"".join(path.read_bytes() for path in sorted(d.directory.glob("*.db*")))


def test_finalized_interval_is_replicated_at_one_fixed_size_and_recovered_from_a_validator(tmp_path):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        size = replica.blob_size(d.manifest["rows"])
        assert d.genesis["blob_ledger"] == {"size": size, "retention_ms": 30 * DAY_MS}
        first = chat(d, ORG, "vertrouwelijk")
        assert first.status == 200 and audit.pipeline.drain()["error"] is None
        later = [chat(d, ORG, "bijzonder", "classificeren") for _ in range(3)]
        assert all(item.status == 200 for item in later)
        assert audit.pipeline.drain()["error"] is None

        commitments = [tx["payload"] for tx in transactions(d, "blob")]
        assert [item["epoch"] for item in commitments] == [0, 1]
        assert stream(d)["blobs"] == 2 and stream(d)["blob_epoch"] == 2
        blobs = []
        for item in commitments:
            assert set(item) == {"stream", "epoch", "digest", "size", "expires_ms"}
            copies = {d.network.call(name, "sidecar", item["digest"]) for name in d.network.nodes}
            assert len(copies) == 1  # every validator holds the same bytes
            (blob,) = copies
            assert hashlib.sha256(blob).hexdigest() == item["digest"]
            assert clock_ms() < item["expires_ms"] <= clock_ms() + 30 * DAY_MS
            blobs.append(blob)
        # One event or three: the replica is the same size, so it does not reveal the count.
        assert [len(blob) for blob in blobs] == [size, size] == [item["size"] for item in commitments]
        # Ciphertext only. No identifier, class or receipt field is readable in it.
        for marker in (first.attempt, first.job, "vertrouwelijk", "inference_receipt", ORG):
            assert all(marker.encode() not in blob for blob in blobs)

        # The organisation reads its records back from the validators' copy and they match its journal.
        (entry,) = audit.pipeline.recover(0)
        sequence, record, _ = entry
        (event,) = audit.service.detail(first.attempt)
        assert sequence == event["sequence"] and record["attempt"] == first.attempt
        assert record["receipt"] is not None and event["evidence_check"]["commitment_matches_journal"]
        assert sorted(item[1]["attempt"] for item in audit.pipeline.recover(1)) == sorted(
            item.attempt for item in later
        )
        assert audit.pipeline.replica_status(0) == {
            "epoch": 0,
            "state": "replicated",
            "digest": commitments[0]["digest"],
            "expires_ms": commitments[0]["expires_ms"],
            "size": size,
            "validators_holding": 4,
        }
        counters = audit.pipeline.status()["counters"]
        assert counters["replicas_replicated"] == 2 and audit.pipeline.status()["replica_error"] is None
        # Another organisation has no key for it and no replica of its own to confuse it with.
        with pytest.raises(AuditError, match="replica_unavailable_or_expired"):
            d.audits[OTHER].pipeline.recover(0)
        records = history(d)
        report = export(d.world, d.network)
    # Independent replay accepts the commitments without ever seeing a blob.
    head, state = audit_chain(d.world, d.genesis, records, digest(d.genesis))
    assert head[0] == len(records) and state["streams"][ORG]["blobs"] == 2
    assert verify_report(d.world, report, digest(d.genesis))["proofs_verified"] == 2


def test_validators_vote_only_for_a_blob_they_hold_and_the_ledger_bounds_what_it_commits_to(tmp_path):
    with replicated(tmp_path / "run") as d:
        client = d.audits[ORG].pipeline.ledger
        registrar, size = "registrar-" + ORG, d.genesis["blob_ledger"]["size"]
        # Interval 0 is replicated by the pipeline; interval 1 is left for this test to commit to.
        assert chat(d, ORG, "vertrouwelijk").status == 200 and d.audits[ORG].pipeline.drain()["error"] is None
        epoch = finalize_without_replica(d)
        assert epoch == 1 and stream(d)["blob_epoch"] == 1
        blob = os.urandom(size)
        payload = commitment(d, epoch, blob)
        height = len(history(d))

        def refused(reason, payload=payload, sidecars=None, actor=registrar):
            with pytest.raises(MarketRejected, match=reason):
                client.send(actor, "blob", payload, sidecars=sidecars)
            assert len(history(d)) == height and stream(d)["blob_epoch"] == epoch

        # Availability: no blob, other bytes or a truncated blob means no vote and no block.
        refused("invalid_quorum")
        refused("invalid_quorum", sidecars={})
        refused("invalid_quorum", sidecars={payload["digest"]: os.urandom(size)})
        refused("invalid_quorum", sidecars={payload["digest"]: blob[:-1]})
        refused("invalid_quorum", sidecars={"00" * 32: blob})
        assert all(d.network.call(name, "pending") is None for name in d.network.nodes)

        # Ledger rules, each with a blob that would otherwise be accepted.
        attached = {payload["digest"]: blob}
        short = os.urandom(size - 1)
        refused("wrong_blob_size", commitment(d, epoch, short), {hashlib.sha256(short).hexdigest(): short})
        refused(
            "blob_retention_out_of_bounds",
            commitment(d, epoch, blob, expires_in_ms=30 * DAY_MS + 60_000),
            attached,
        )
        refused("blob_retention_out_of_bounds", commitment(d, epoch, blob, expires_in_ms=-1), attached)
        refused("wrong_blob_epoch", commitment(d, epoch + 1, blob), attached)  # not finalized yet
        refused("wrong_blob_epoch", commitment(d, 0, blob), attached)  # already has its replica
        refused("stream_forbidden", payload, attached, "registrar-" + OTHER)
        refused("registrar_required", payload, attached, "prover-" + ORG)
        refused("invalid_digest", {**payload, "digest": payload["digest"].upper()}, attached)
        refused("invalid_digest", {**payload, "digest": "zz" * 32}, attached)
        refused("invalid_fields", {**payload, "note": "x"}, attached)
        refused(
            "invalid_fields", {key: value for key, value in payload.items() if key != "expires_ms"}, attached
        )

        client.send(registrar, "blob", payload, sidecars=attached)
        assert stream(d)["blob_epoch"] == epoch + 1 and len(history(d)) == height + 1
        assert all(d.network.call(name, "sidecar", payload["digest"]) == blob for name in d.network.nodes)
        # Once per interval.
        with pytest.raises(MarketRejected, match="wrong_blob_epoch"):
            client.send(registrar, "blob", commitment(d, epoch, blob), sidecars=attached)

    # The retention of a chain is bounded at its genesis.
    for rule in (
        {"size": size, "retention_ms": 30 * DAY_MS + 1},
        {"size": size, "retention_ms": 0},
        {"size": 0, "retention_ms": DAY_MS},
        {"size": (1 << 20) + 1, "retention_ms": DAY_MS},
        {"size": size},
        {"size": size, "retention_ms": DAY_MS, "extra": 1},
    ):
        with pytest.raises(MarketRejected):
            ledger.initial_state({**d.genesis, "blob_ledger": rule})


def test_a_chain_without_the_option_has_no_blob_transaction_and_no_replica(tmp_path):
    with deployment(tmp_path / "run") as d:
        audit = d.audits[ORG]
        assert chat(d, ORG, "vertrouwelijk").status == 200 and audit.pipeline.drain()["error"] is None
        state = d.network.state()
        assert "blob_ledger" not in state and "blobs" not in state["streams"][ORG]
        assert audit.pipeline.replicate() is None and audit.registrar.replica(0) is None
        blob = os.urandom(replica.blob_size(d.manifest["rows"]))
        with pytest.raises(MarketRejected, match="unsupported_transaction"):
            audit.pipeline.ledger.send(
                "registrar-" + ORG,
                "blob",
                commitment(d, 0, blob),
                sidecars={hashlib.sha256(blob).hexdigest(): blob},
            )
        assert transactions(d, "blob") == []
        assert all(d.network.call(name, "sidecar_status")["held"] == 0 for name in d.network.nodes)


def test_validators_delete_the_blob_at_its_expiry_and_the_commitment_stays(tmp_path):
    with replicated(tmp_path / "run") as d:
        client = d.audits[ORG].pipeline.ledger
        epoch = finalize_without_replica(d)
        blob = os.urandom(d.genesis["blob_ledger"]["size"])
        payload = commitment(d, epoch, blob, expires_in_ms=1_500)
        client.send("registrar-" + ORG, "blob", payload, sidecars={payload["digest"]: blob})
        assert client.holders(payload["digest"]) == 4
        assert blob[:64] in validator_files(d)

        deadline = time.monotonic() + 10
        while client.holders(payload["digest"]) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert clock_ms() >= payload["expires_ms"]
        assert client.holders(payload["digest"]) == 0
        with pytest.raises(MarketRejected, match="sidecar_unavailable_or_expired"):
            client.sidecar(payload["digest"])
        for name in d.network.nodes:
            status = d.network.call(name, "sidecar_status")
            assert payload["digest"] not in [item["digest"] for item in status["missing"]]
            # An expired blob cannot be put back.
            with pytest.raises(MarketRejected, match="sidecar_unknown_or_expired"):
                d.network.call(name, "store_sidecar", payload["digest"], blob)
        # Gone from the validators' files, write-ahead logs included.
        files = validator_files(d)
        assert all(blob[offset : offset + 64] not in files for offset in (0, 4096, len(blob) - 64))
        # The commitment is history and stays: digest, size and expiry, nothing else.
        assert transactions(d, "blob")[-1]["payload"] == payload
        records = history(d)
    head, _ = audit_chain(d.world, d.genesis, records, digest(d.genesis))
    assert head[0] == len(records)


def test_erasing_one_record_revokes_the_replica_of_its_interval(tmp_path):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        kept, erased = chat(d, ORG, "vertrouwelijk"), chat(d, ORG, "vertrouwelijk")
        assert kept.status == erased.status == 200 and audit.pipeline.drain()["error"] is None
        row = audit.registrar.replica(0)
        assert row["state"] == "replicated" and len(audit.pipeline.recover(0)) == 2
        key_item = row["key_item"]

        assert audit.registrar.erase(erased.attempt) >= 1
        # The copy at the validators is still there, and unreadable from this moment.
        after = audit.registrar.replica(0)
        assert after["state"] == "revoked" and after["key_item"] is None
        with pytest.raises(Unavailable):
            audit.vault.get(key_item, purpose="replica_recovery")
        with pytest.raises(AuditError, match="replica_unavailable_or_expired"):
            audit.pipeline.recover(0)
        assert audit.pipeline.ledger.holders(row["digest"]) == 4
        assert audit.pipeline.replica_status(0)["state"] == "revoked"
        # The record that was not erased is still in the organisation's own vault.
        assert audit.service.detail(kept.attempt)[0]["record"]["attempt"] == kept.attempt
        assert audit.service.detail(erased.attempt) == []
        assert audit.pipeline.tick()["error"] is None and audit.registrar.replica(0)["state"] == "revoked"

        # A record erased before its interval is replicated never enters a replica.
        alone = chat(d, ORG, "vertrouwelijk")
        assert alone.status == 200
        audit.pipeline.deliver()
        audit.registrar.erase(alone.attempt)
        assert audit.pipeline.drain()["error"] is None
        assert [tx["payload"]["epoch"] for tx in transactions(d, "blob")] == [0]
        assert all(
            audit.registrar.replica(epoch)["state"] != "replicated" for epoch in range(1, stream(d)["epoch"])
        )


def test_a_validator_that_missed_the_blob_gets_it_from_its_peers(tmp_path):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        d.network.stop("provincie", crash=True)
        assert chat(d, ORG, "vertrouwelijk").status == 200 and audit.pipeline.drain()["error"] is None
        (payload,) = [tx["payload"] for tx in transactions(d, "blob")]
        assert audit.pipeline.ledger.holders(payload["digest"]) == 3
        d.network.start("provincie")
        d.network.synchronize()
        missing = d.network.call("provincie", "sidecar_status")["missing"]
        assert missing == [{"digest": payload["digest"], "size": payload["size"]}]
        with pytest.raises(MarketRejected, match="sidecar_unavailable_or_expired"):
            d.network.call("provincie", "sidecar", payload["digest"])
        # Only the committed bytes are accepted, and only for a digest a block names.
        with pytest.raises(MarketRejected, match="sidecar_mismatch"):
            d.network.call("provincie", "store_sidecar", payload["digest"], os.urandom(payload["size"]))
        with pytest.raises(MarketRejected, match="sidecar_unknown_or_expired"):
            d.network.call("provincie", "store_sidecar", "11" * 32, os.urandom(payload["size"]))
        assert d.network.repair_sidecars() == 1 and d.network.repair_sidecars() == 0
        assert audit.pipeline.ledger.holders(payload["digest"]) == 4
        blob = d.network.call("provincie", "sidecar", payload["digest"])
        assert hashlib.sha256(blob).hexdigest() == payload["digest"]
        assert len(audit.pipeline.recover(0)) == 1


def test_a_replica_that_cannot_be_placed_is_offered_again_and_never_blocks_proving(tmp_path, monkeypatch):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        send, failures = audit.pipeline.ledger.send, []

        def flaky(actor, kind, payload, sidecars=None):
            if kind == "blob" and not failures:
                failures.append(payload["digest"])
                raise MarketRejected("validator_unavailable")
            return send(actor, kind, payload, sidecars)

        monkeypatch.setattr(audit.pipeline.ledger, "send", flaky)
        assert chat(d, ORG, "vertrouwelijk").status == 200
        result = audit.pipeline.drain()
        # The interval is proven and finalized although its replica was not placed.
        assert result["error"] is None and stream(d)["epoch"] == 1 and "replica_sealed" in result["stages"]
        assert audit.pipeline.status()["replica_error"] == "validator_unavailable"
        assert audit.registrar.replica(0)["state"] == "sealed" and transactions(d, "blob") == []
        assert audit.pipeline.unavailable() is None  # intake stays open

        assert "replica_replicated" in audit.pipeline.tick()["stages"]
        (payload,) = [tx["payload"] for tx in transactions(d, "blob")]
        assert payload["digest"] != failures[0]  # sealed again with a fresh nonce under the same key
        assert audit.pipeline.status()["replica_error"] is None and len(audit.pipeline.recover(0)) == 1


def test_replica_format_is_bound_padded_and_fails_closed():
    key, size = os.urandom(32), 4096
    context = {"chain": "ab" * 32, "stream": ORG, "epoch": 3, "size": size, "expires_ms": 1_800_000_000_000}
    entries = [(7, b"first record"), (8, b""), (9, os.urandom(500))]
    blob = replica.seal(key, entries, **context)
    assert len(blob) == size and replica.unseal(key, blob, **context) == entries
    assert (
        len(replica.seal(key, [], **context)) == size
        and replica.unseal(key, replica.seal(key, [], **context), **context) == []
    )
    assert replica.seal(key, entries, **context) != blob  # fresh nonce
    for change in ({"epoch": 4}, {"stream": OTHER}, {"chain": "cd" * 32}, {"expires_ms": 1}):
        with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
            replica.unseal(key, blob, **{**context, **change})
    for bad in (
        blob[:-1],
        blob + b"\0",
        bytes([blob[0] ^ 1]) + blob[1:],
        blob[:-1] + bytes([blob[-1] ^ 1]),
        None,
    ):
        with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
            replica.unseal(key, bad, **context)
    with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
        replica.unseal(os.urandom(32), blob, **context)
    with pytest.raises(replica.ReplicaError, match="replica_too_large"):
        replica.seal(key, [(1, bytes(size))], **context)
    # Padding is part of the authenticated plaintext and must be zero.
    room = size - replica.NONCE - replica.TAG
    assert replica.unpack(replica.pack(entries, size)) == entries and len(replica.pack(entries, size)) == room
    with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
        replica.unpack(replica.pack(entries, size)[:-1] + b"\x01")
    with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
        replica.unpack(b"other" + bytes(room - 5))
    assert replica.blob_size(64) == 64 * 8192 + 4096 <= ledger.MAX_BLOB
