"""Qualify the optional blob ledger: encrypted, expiring replicas held by the validators.

The audit ledger commits to a digest, a size and an expiry. The ciphertext is a sidecar
that every voting validator stores and deletes at the expiry. Validators use real time,
so the expiry tests wait a few seconds.
"""

from __future__ import annotations

import hashlib
import os
import time

import pytest
from confidential_audit_support import ORG, OTHER, chat, deployment, history, toolchain, transactions

from inferentienet.confidential_audit import deploy, ledger, pipeline, replica
from inferentienet.confidential_audit.demo import export, verify_report
from inferentienet.confidential_audit.journal import AuditError
from inferentienet.confidential_audit.vault import Unavailable, VaultError
from inferentienet.onchain_market.chain import STORAGE_UNAVAILABLE, audit_chain, clock_ms
from inferentienet.onchain_market.protocol import MarketRejected, digest, transaction

DAY_MS = 24 * 3600 * 1000
HOUR_MS = 3_600_000


def replicated(directory, rule=None, **options):
    zk = toolchain()
    option = {**deploy.blob_ledger(zk.manifest), **(rule or {})}
    return deployment(directory, genesis_options={"blob_ledger": option}, **options)


def stream(d, org=ORG):
    return d.network.state()["streams"][org]


def work(d, org=ORG, count=1, classification="vertrouwelijk"):
    jobs = [chat(d, org, classification) for _ in range(count)]
    assert all(job.status == 200 for job in jobs)
    return jobs


def finalize_without_replica(d, org=ORG, count=1):
    """One more finalized interval that the pipeline has not replicated."""
    pipeline = d.audits[org].pipeline
    rule, pipeline.blob_rule = pipeline.blob_rule, None
    try:
        work(d, org, count)
        assert pipeline.drain()["error"] is None
    finally:
        pipeline.blob_rule = rule
    return stream(d, org)["epoch"] - 1


def blob_for(d, epoch, org=ORG, size=None):
    """Synthetic bytes that carry the label of one stream and interval of this chain."""
    size = size or d.genesis["blob_ledger"]["size"]
    return replica.label(digest(d.genesis), org, epoch) + os.urandom(size - replica.LABEL)


def commitment(epoch, blob, *, expires_in_ms=600_000, **changes):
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


def skipped(audit, epoch):
    """The interval was decided without a replica.

    Its row says so until the registrar purges it, which it does at the row's expiry: for a skipped
    interval that is the moment of the decision, so the row is gone within a second or two. After
    that the cursor is what remembers the decision.
    """
    row = audit.registrar.replica(epoch)
    if row is not None:
        return row["state"] == "skipped"
    with audit.registrar.tx() as db:
        cursor = int(db.execute("SELECT value FROM meta WHERE name='replica_cursor'").fetchone()[0])
    return cursor >= epoch


def wait_until(condition, seconds=15):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "condition not reached in time"
        time.sleep(0.1)


def test_finalized_interval_is_replicated_at_one_fixed_size_and_recovered_from_a_validator(tmp_path):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        size = replica.blob_size(d.manifest["rows"])
        assert d.genesis["blob_ledger"] == {"size": size, "retention_ms": 30 * DAY_MS}
        (first,) = work(d)
        assert audit.pipeline.drain()["error"] is None
        later = work(d, count=3, classification="intern")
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
            assert blob.startswith(replica.label(digest(d.genesis), ORG, item["epoch"]))
            # The expiry is a whole hour: it does not date the interval's first event to the second.
            assert clock_ms() < item["expires_ms"] <= clock_ms() + 30 * DAY_MS
            assert item["expires_ms"] % HOUR_MS == 0
            blobs.append(blob)
        # One event or three: the replica is the same size, so it does not reveal the count.
        assert [len(blob) for blob in blobs] == [size, size] == [item["size"] for item in commitments]
        # Ciphertext only. No identifier, class or receipt field is readable in it.
        for marker in (first.attempt, first.job, "vertrouwelijk", "inference_receipt", ORG):
            assert all(marker.encode() not in blob for blob in blobs)

        # The organisation reads its records back from the validators' copy; they match its journal.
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
        # The copy that was kept for placing is gone from the vault once the validators hold it.
        assert audit.registrar.replica(0)["blob_item"] is None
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
        work(d)
        assert d.audits[ORG].pipeline.drain()["error"] is None
        epoch = finalize_without_replica(d)
        assert epoch == 1 and stream(d)["blob_epoch"] == 1
        (first,) = [tx["payload"] for tx in transactions(d, "blob")]
        blob = blob_for(d, epoch)
        payload = commitment(epoch, blob)
        attached = {payload["digest"]: blob}
        height = len(history(d))

        def refused(reason, payload=payload, sidecars=None, actor=registrar):
            with pytest.raises(MarketRejected, match=reason):
                client.send(actor, "blob", payload, sidecars=sidecars)
            assert len(history(d)) == height and stream(d)["blob_epoch"] == epoch
            assert all(d.network.call(name, "pending") is None for name in d.network.nodes)

        def with_blob(reason, data, **changes):
            refused(reason, commitment(epoch, data, **changes), {hashlib.sha256(data).hexdigest(): data})

        # Availability: no blob, other bytes or a truncated blob means no vote and no block.
        refused("invalid_quorum")
        refused("invalid_quorum", sidecars={})
        refused("invalid_quorum", sidecars={payload["digest"]: blob_for(d, epoch)})
        refused("invalid_quorum", sidecars={payload["digest"]: blob[:-1]})
        refused("invalid_quorum", sidecars={"00" * 32: blob})
        # The bytes must carry the label of this stream and interval. Unlabelled bytes, the
        # bytes of another interval and the ciphertext of another organisation fit no vote.
        with_blob("invalid_quorum", os.urandom(size))
        with_blob("invalid_quorum", blob_for(d, epoch + 1))
        with_blob("invalid_quorum", blob_for(d, epoch, org=OTHER))
        with_blob("invalid_quorum", d.network.call("gemeenten", "sidecar", first["digest"]))  # interval 0

        # Ledger rules, each with a blob that would otherwise be accepted.
        with_blob("wrong_blob_size", blob_for(d, epoch, size=size - 1))
        far = commitment(epoch, blob, expires_in_ms=30 * DAY_MS + 60_000)
        refused("blob_retention_out_of_bounds", far, attached)
        # Not so close to the block that the blob could be gone before the block is certified.
        for soon in (-1, 1, 30_000):
            refused("blob_retention_out_of_bounds", commitment(epoch, blob, expires_in_ms=soon), attached)
        refused("wrong_blob_epoch", commitment(epoch + 1, blob), attached)  # not finalized yet
        refused("wrong_blob_epoch", commitment(0, blob), attached)  # already has its replica
        refused("stream_forbidden", payload, attached, "registrar-" + OTHER)
        refused("registrar_required", payload, attached, "prover-" + ORG)
        good = payload["digest"]
        for bad in (good.upper(), "zz" * 32, good[:-2] + "  ", good + "00", 5):
            refused("invalid_digest", {**payload, "digest": bad}, attached)
        refused("invalid_fields", {**payload, "note": "x"}, attached)
        without = {key: value for key, value in payload.items() if key != "expires_ms"}
        refused("invalid_fields", without, attached)

        client.send(registrar, "blob", payload, sidecars=attached)
        assert stream(d)["blob_epoch"] == epoch + 1 and len(history(d)) == height + 1
        assert all(d.network.call(name, "sidecar", payload["digest"]) == blob for name in d.network.nodes)
        # Once per interval.
        with pytest.raises(MarketRejected, match="wrong_blob_epoch"):
            client.send(registrar, "blob", commitment(epoch, blob), sidecars=attached)
        # The pipeline finds the interval decided, without a replica of its own, and moves on.
        assert d.audits[ORG].pipeline.tick()["error"] is None
        assert skipped(d.audits[ORG], epoch)

    # The rule of a chain is bounded at its genesis.
    for rule in (
        {"size": size, "retention_ms": 30 * DAY_MS + 1},
        {"size": size, "retention_ms": 0},
        {"size": 0, "retention_ms": DAY_MS},
        {"size": (1 << 20) + 1, "retention_ms": DAY_MS},
        {"size": size},
        {"size": size, "retention_ms": DAY_MS, "extra": 1},
        {"size": size, "retention_ms": DAY_MS, "min_lifetime_ms": DAY_MS + 1},
        {"size": size, "retention_ms": DAY_MS, "min_lifetime_ms": 0},
        {"size": size, "retention_ms": DAY_MS, "max_per_retention": 0},
        [],
    ):
        with pytest.raises(MarketRejected):
            ledger.initial_state({**d.genesis, "blob_ledger": rule})


def test_a_chain_without_the_option_has_no_blob_transaction_and_no_replica(tmp_path):
    with deployment(tmp_path / "run") as d:
        audit = d.audits[ORG]
        work(d)
        assert audit.pipeline.drain()["error"] is None
        state = d.network.state()
        assert "blob_ledger" not in state
        assert not {"blobs", "blob_epoch", "blob_window"} & set(state["streams"][ORG])
        assert audit.pipeline.replicate() is None and audit.registrar.replica(0) is None
        blob = replica.label(digest(d.genesis), ORG, 0) + os.urandom(1024)
        attached = {hashlib.sha256(blob).hexdigest(): blob}
        with pytest.raises(MarketRejected, match="unsupported_transaction"):
            audit.pipeline.ledger.send("registrar-" + ORG, "blob", commitment(0, blob), sidecars=attached)
        assert transactions(d, "blob") == []
        # Without the option a validator has no sidecar store at all.
        for name in d.network.nodes:
            with pytest.raises(MarketRejected, match="sidecars_disabled"):
                d.network.call(name, "sidecar_status")


def test_validators_delete_the_blob_at_its_expiry_and_the_commitment_stays(tmp_path):
    with replicated(tmp_path / "run", {"min_lifetime_ms": 1_000}) as d:
        client = d.audits[ORG].pipeline.ledger
        epoch = finalize_without_replica(d)
        blob = blob_for(d, epoch)
        payload = commitment(epoch, blob, expires_in_ms=2_000)
        attached = {payload["digest"]: blob}
        client.send("registrar-" + ORG, "blob", payload, sidecars=attached)
        assert client.holders(payload["digest"]) == 4
        assert blob[:64] in validator_files(d)

        wait_until(lambda: client.holders(payload["digest"]) == 0)
        assert clock_ms() >= payload["expires_ms"]
        with pytest.raises(MarketRejected, match="sidecar_unavailable_or_expired"):
            client.sidecar(payload["digest"])
        for name in d.network.nodes:
            status = d.network.call(name, "sidecar_status")
            assert payload["digest"] not in status["missing"] and status["held"] == 0
            # An expired blob cannot be put back by hand ...
            with pytest.raises(MarketRejected, match="sidecar_unknown_or_expired"):
                d.network.call(name, "store_sidecar", payload["digest"], blob)
        # ... and not by committing the same bytes again for a later interval: they carry this
        # interval's label.
        later = finalize_without_replica(d)
        with pytest.raises(MarketRejected, match="invalid_quorum"):
            client.send("registrar-" + ORG, "blob", commitment(later, blob), sidecars=attached)
        assert client.holders(payload["digest"]) == 0
        # Gone from the validators' files, write-ahead logs included.
        files = validator_files(d)
        assert all(blob[offset : offset + 64] not in files for offset in (0, 4096, len(blob) - 64))
        # The commitment is history and stays: digest, size and expiry, nothing else.
        assert transactions(d, "blob")[-1]["payload"] == payload
        records = history(d)
    head, _ = audit_chain(d.world, d.genesis, records, digest(d.genesis))
    assert head[0] == len(records)


def test_erasure_revokes_every_replica_that_holds_a_record_of_the_attempt(tmp_path):
    approve = lambda ref, credit, debit, authorization: authorization == "ok"  # noqa: E731
    with replicated(tmp_path / "run", authorize_adjustment=approve) as d:
        audit = d.audits[ORG]
        kept, erased = work(d, count=2)
        assert audit.pipeline.drain()["error"] is None
        # A later adjustment of the same attempt lands in another interval and another replica.
        assert audit.registrar.adjust(ref_seq=1, credit=1, authorization="ok") == 2
        assert audit.pipeline.drain()["error"] is None
        rows = [audit.registrar.replica(epoch) for epoch in (0, 1)]
        assert [row["state"] for row in rows] == ["replicated", "replicated"]
        assert len(audit.pipeline.recover(0)) == 2
        assert audit.pipeline.recover(1)[0][1]["attempt"] == erased.attempt

        assert audit.registrar.erase(erased.attempt) >= 1
        # Both copies at the validators are still there, and unreadable from this moment.
        for epoch, row in enumerate(rows):
            after = audit.registrar.replica(epoch)
            assert after["state"] == "revoked" and after["key_item"] is None
            with pytest.raises(Unavailable):
                audit.vault.get(row["key_item"], purpose="replica_recovery")
            with pytest.raises(AuditError, match="replica_unavailable_or_expired"):
                audit.pipeline.recover(epoch)
            assert audit.pipeline.ledger.holders(row["digest"]) == 4
        # The record that was not erased is still in the organisation's own vault.
        assert audit.service.detail(kept.attempt)[0]["record"]["attempt"] == kept.attempt
        assert audit.service.detail(erased.attempt) == []
        assert audit.pipeline.tick()["error"] is None and audit.registrar.replica(0)["state"] == "revoked"

        # A record erased before its interval is replicated never enters a replica.
        (alone,) = work(d)
        audit.pipeline.deliver()
        audit.registrar.erase(alone.attempt)
        assert audit.pipeline.drain()["error"] is None
        assert [tx["payload"]["epoch"] for tx in transactions(d, "blob")] == [0, 1]
        assert skipped(audit, 2)


def test_a_revocation_that_fails_is_finished_before_any_replica_is_read_or_placed(tmp_path, monkeypatch):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        (job,) = work(d)
        assert audit.pipeline.drain()["error"] is None
        key_item = audit.registrar.replica(0)["key_item"]
        erase, failures = audit.vault.request_erasure, []

        def failing(**scope):
            if scope.get("group") == audit.registrar.replica_groups(0)[0] and not failures:
                failures.append(scope)
                raise VaultError("evidence_vault_unavailable")
            return erase(**scope)

        monkeypatch.setattr(audit.vault, "request_erasure", failing)
        with pytest.raises(VaultError):
            audit.registrar.erase(job.attempt)
        assert failures and audit.registrar.replica(0)["state"] == "replicated"  # the key is still there
        assert audit.vault.get(key_item, purpose="replication")
        # The erasure is remembered. Repeating the request finishes it, although the attempt
        # itself is already gone from the journal.
        assert audit.registrar.erase(job.attempt) >= 1
        assert audit.registrar.replica(0)["state"] == "revoked"
        with pytest.raises(Unavailable):
            audit.vault.get(key_item, purpose="replica_recovery")
        with pytest.raises(AuditError, match="replica_unavailable_or_expired"):
            audit.pipeline.recover(0)
        assert audit.registrar.erase(job.attempt) == 0
        assert audit.service.detail(job.attempt) == [] and audit.pipeline.tick()["error"] is None


def test_a_validator_that_missed_the_blob_gets_it_from_its_peers(tmp_path):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        d.network.stop("provincie", crash=True)
        work(d)
        assert audit.pipeline.drain()["error"] is None
        (payload,) = [tx["payload"] for tx in transactions(d, "blob")]
        assert audit.pipeline.ledger.holders(payload["digest"]) == 3
        d.network.start("provincie")
        d.network.synchronize()
        missing = d.network.call("provincie", "sidecar_status")["missing"]
        assert missing == [payload["digest"]]
        with pytest.raises(MarketRejected, match="sidecar_unavailable_or_expired"):
            d.network.call("provincie", "sidecar", payload["digest"])
        # Only the committed bytes are accepted, and only for a digest a block names. A
        # malformed request is refused and the validator keeps serving.
        for wrong in (os.urandom(payload["size"]), b"", "text", None):
            with pytest.raises(MarketRejected, match="sidecar_mismatch"):
                d.network.call("provincie", "store_sidecar", payload["digest"], wrong)
        for name in ({"a": 1}, [payload["digest"]], 2**70, None):
            with pytest.raises(MarketRejected):
                d.network.call("provincie", "store_sidecar", name, b"x")
            with pytest.raises(MarketRejected):
                d.network.call("provincie", "sidecar", name)
            assert d.network.call("provincie", "sidecar_held", name) is False
        with pytest.raises(MarketRejected, match="sidecar_unknown_or_expired"):
            d.network.call("provincie", "store_sidecar", "11" * 32, os.urandom(payload["size"]))
        assert d.network.call("provincie", "head")[0] == len(history(d))  # still alive
        # The pipeline repairs through its ledger client, under the client's lock.
        assert audit.pipeline.ledger.repair() == 1 and audit.pipeline.ledger.repair() == 0
        assert audit.pipeline.ledger.holders(payload["digest"]) == 4
        blob = d.network.call("provincie", "sidecar", payload["digest"])
        assert hashlib.sha256(blob).hexdigest() == payload["digest"]
        assert len(audit.pipeline.recover(0)) == 1


def test_a_failed_round_is_completed_with_the_same_bytes_and_never_blocks_proving(tmp_path, monkeypatch):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        send, offered = audit.pipeline.ledger.send, []

        def half_a_round(actor, kind, payload, sidecars=None):
            """Two validators vote and keep the blob; the round then fails without a certificate."""
            if kind != "blob" or offered:
                return send(actor, kind, payload, sidecars)
            offered.append((payload, sidecars))
            net = d.network
            nonce = net.state()["nonces"].get(actor, 0) + 1
            signed = [transaction(d.keys[actor], d.genesis, actor, nonce, kind, payload)]
            coordinator = net.synchronize()
            now = max(clock_ms(), net.call(coordinator, "head")[2] + 1)
            block = net.call(coordinator, "propose", signed, now)
            for name in ("ministerie", "uitvoering"):
                net.call(name, "prepare", block, sidecars)
            raise MarketRejected("invalid_quorum")

        monkeypatch.setattr(audit.pipeline.ledger, "send", half_a_round)
        work(d)
        result = audit.pipeline.drain()
        # The interval is proven and finalized although its replica was not placed.
        assert result["error"] is None and stream(d)["epoch"] == 1 and "replica_sealed" in result["stages"]
        assert audit.pipeline.status()["replica_error"] == "invalid_quorum"
        row = audit.registrar.replica(0)
        assert row["state"] == "sealed" and row["blob_item"] and transactions(d, "blob") == []
        assert audit.pipeline.unavailable() is None  # intake stays open
        # The two voters keep the bytes, but nothing counts as held before a block commits to it.
        assert audit.pipeline.ledger.holders(row["digest"]) == 0

        # The next pass offers exactly the same bytes, which completes the block two validators voted for.
        assert "replica_replicated" in audit.pipeline.tick()["stages"]
        (payload,) = [tx["payload"] for tx in transactions(d, "blob")]
        assert payload == offered[0][0] and payload["digest"] == row["digest"]
        assert len(history(d)[-1]["votes"]) == 4 and audit.pipeline.ledger.holders(row["digest"]) == 4
        assert audit.pipeline.status()["replica_error"] is None and len(audit.pipeline.recover(0)) == 1
        # The ledger serves the other organisations again.
        work(d, OTHER)
        assert d.audits[OTHER].pipeline.drain()["error"] is None and stream(d, OTHER)["epoch"] == 1


def test_a_lost_acknowledgement_a_crash_and_silent_validators_do_not_destroy_or_repeat_a_replica(
    tmp_path, monkeypatch
):
    with replicated(tmp_path / "run") as d:
        audit = d.audits[ORG]
        send, failure = audit.pipeline.ledger.send, [MarketRejected("validator_timeout")]

        def committed_then(actor, kind, payload, sidecars=None):
            result = send(actor, kind, payload, sidecars)
            if kind == "blob" and failure:
                raise failure.pop()
            return result

        monkeypatch.setattr(audit.pipeline.ledger, "send", committed_then)
        # 1. The block is certified and the acknowledgement is lost. The ledger is asked and
        #    the replica is known to be placed, in the same pass.
        work(d)
        assert audit.pipeline.drain()["error"] is None
        assert audit.registrar.replica(0)["state"] == "replicated" and len(transactions(d, "blob")) == 1

        # 2. The same, and no validator can be asked. Nothing is concluded and nothing destroyed.
        failure.append(MarketRejected("validator_timeout"))
        asked = audit.pipeline.ledger.asked
        monkeypatch.setattr(audit.pipeline.ledger, "asked", lambda digest: (0, 4))
        work(d)
        assert audit.pipeline.drain()["error"] is None
        row = audit.registrar.replica(1)
        assert (
            row["state"] == "sealed" and audit.pipeline.status()["replica_error"] == "validator_unavailable"
        )
        assert audit.vault.get(row["key_item"], purpose="replication")
        monkeypatch.setattr(audit.pipeline.ledger, "asked", asked)
        assert "replica_replicated" in audit.pipeline.tick()["stages"]
        assert len(audit.pipeline.recover(1)) == 1

        # 3. The process dies right after the block is certified. A restart finds the replica
        #    sealed, asks the ledger and neither repeats nor drops it.
        failure.append(RuntimeError("process stopped here"))
        work(d)
        with pytest.raises(RuntimeError):
            audit.pipeline.drain()
        sealed = audit.registrar.replica(2)
        assert sealed["state"] == "sealed" and stream(d)["blob_epoch"] == 3
        again = deploy.install(
            d.state, d.world, d.directory / "audit", d.network, d.keys, d.signers, d.worker, d.manifest,
            clock=d.clock,
        )[ORG]  # fmt: skip
        assert "replica_replicated" in again.pipeline.tick()["stages"]
        after = again.registrar.replica(2)
        assert after["state"] == "replicated" and after["digest"] == sealed["digest"]
        assert len(transactions(d, "blob")) == 3 and len(again.pipeline.recover(2)) == 1
        # No sealed copy is left in the vault once the validators hold the bytes.
        for epoch in range(3):
            assert again.vault.items(again.registrar.replica_groups(epoch)[1]) == [] or all(
                item.state != "retained"
                for item in again.vault.items(again.registrar.replica_groups(epoch)[1])
            )


def test_chain_retention_shorter_than_the_records_destroys_the_key_with_the_replica_row(tmp_path):
    with replicated(tmp_path / "run", {"retention_ms": 6_000, "min_lifetime_ms": 1_000}) as d:
        audit = d.audits[ORG]
        (job,) = work(d)
        assert audit.pipeline.drain()["error"] is None
        row = audit.registrar.replica(0)
        assert row["state"] == "replicated" and row["expires_ms"] <= clock_ms() + 6_000
        assert len(audit.pipeline.recover(0)) == 1
        wait_until(lambda: clock_ms() >= row["expires_ms"] + 1_000)
        audit.pipeline.retain()
        # The validators' copy is due, the row is gone and so is the key, long before the record expires.
        assert audit.registrar.replica(0) is None and audit.pipeline.ledger.holders(row["digest"]) == 0
        with pytest.raises(Unavailable):
            audit.vault.get(row["key_item"], purpose="replica_recovery")
        with pytest.raises(AuditError, match="replica_unavailable_or_expired"):
            audit.pipeline.recover(0)
        assert audit.service.detail(job.attempt)[0]["record"]["attempt"] == job.attempt
        # The interval is not taken up again, and an erasure afterwards has nothing left to miss.
        assert audit.registrar.replica_next() is None and audit.pipeline.tick()["error"] is None
        assert len(transactions(d, "blob")) == 1
        assert audit.registrar.erase(job.attempt) >= 1


def test_on_a_fixed_cadence_every_interval_gets_a_replica_whether_or_not_it_held_work(tmp_path):
    with replicated(tmp_path / "run", cadence_s=0.4) as d:
        audit = d.audits[ORG]

        def settle(epochs):
            def reached():
                assert audit.pipeline.tick()["error"] is None
                state = stream(d)
                return state["epoch"] >= epochs and state["blobs"] == state["epoch"]

            wait_until(reached, 40)

        settle(2)  # two intervals without any work
        work(d, count=2)
        settle(stream(d)["epoch"] + 1)
        state = stream(d)
        # One commitment per interval, each of the same size and with an expiry on the hour: the
        # ledger does not show which interval held the two events.
        commitments = [tx["payload"] for tx in transactions(d, "blob") if tx["payload"]["stream"] == ORG]
        assert state["blobs"] == state["blob_epoch"] == state["epoch"] == len(commitments) >= 3
        assert {item["size"] for item in commitments} == {d.genesis["blob_ledger"]["size"]}
        assert all(item["expires_ms"] % HOUR_MS == 0 for item in commitments)
        # The expiry follows from the time of sealing alone: consecutive intervals share it,
        # with or without work, apart from the turn of an hour.
        assert len({item["expires_ms"] for item in commitments}) <= 2
        sizes = [len(audit.pipeline.recover(item["epoch"])) for item in commitments]
        assert sum(sizes) == 2 and sizes.count(0) >= 2


def test_a_quota_bounds_what_one_stream_can_make_the_validators_store(tmp_path):
    with replicated(tmp_path / "run", {"max_per_retention": 1}) as d:
        audit = d.audits[ORG]
        for _ in range(2):
            work(d)
            assert audit.pipeline.drain()["error"] is None
        # The second replica is refused by the ledger. Proving went on; the refusal is reported.
        assert stream(d)["epoch"] == 2 and stream(d)["blobs"] == 1 and stream(d)["blob_window"][1] == 1
        assert skipped(audit, 1)
        assert audit.pipeline.status()["replica_error"] == "blob_quota_exceeded"
        # The quota is per stream.
        work(d, OTHER)
        assert d.audits[OTHER].pipeline.drain()["error"] is None and stream(d, OTHER)["blobs"] == 1


def test_an_interval_that_cannot_be_replicated_is_reported_and_does_not_hold_up_the_next(
    tmp_path, monkeypatch
):
    # The chain's one replica size is smaller than a single record with its receipt.
    with replicated(tmp_path / "small", {"size": 2048}) as d:
        audit = d.audits[ORG]
        work(d)
        assert audit.pipeline.drain()["error"] is None and stream(d)["epoch"] == 1
        assert skipped(audit, 0) and transactions(d, "blob") == []
        assert audit.pipeline.status()["replica_error"] == "replica_too_large"
        assert audit.pipeline.unavailable() is None

    with replicated(tmp_path / "unreadable") as d:
        audit = d.audits[ORG]
        entries, broken = audit.registrar.replica_entries, []

        def unreadable(interval):
            if interval["epoch"] == 0:
                broken.append(interval)
                raise VaultError("integrity_failure")
            return entries(interval)

        monkeypatch.setattr(audit.registrar, "replica_entries", unreadable)
        audit.pipeline.replica_patience_s = 0  # give up at the first failure
        for _ in range(2):
            work(d)
            assert audit.pipeline.drain()["error"] is None
        assert len(broken) == 1  # asked once, not on every pass
        assert skipped(audit, 0)
        assert audit.registrar.replica(1)["state"] == "replicated"
        assert [tx["payload"]["epoch"] for tx in transactions(d, "blob")] == [1]

    # A replica that no round ever takes is given up after a bounded number of offers.
    with replicated(tmp_path / "unplaced") as d:
        audit = d.audits[ORG]
        send = audit.pipeline.ledger.send

        def never(actor, kind, payload, sidecars=None):
            if kind == "blob":
                raise MarketRejected("validator_timeout")
            return send(actor, kind, payload, sidecars)

        monkeypatch.setattr(audit.pipeline.ledger, "send", never)
        work(d)
        assert audit.pipeline.drain()["error"] is None
        row = audit.registrar.replica(0)
        key_item = row["key_item"]
        # Offered again with growing pauses while there is patience left ...
        assert row["state"] == "sealed" and audit.pipeline.status()["replica_error"] == "validator_timeout"
        assert audit.pipeline.unavailable() is None
        # ... and given up when it runs out, with the key and the kept bytes destroyed.
        audit.pipeline.replica_patience_s = 0
        audit.pipeline.replica_tries.clear()
        for _ in range(3):
            assert audit.pipeline.tick()["error"] is None
        assert skipped(audit, 0)
        assert audit.pipeline.status()["replica_error"] == "replica_not_placed"
        with pytest.raises(Unavailable):
            audit.vault.get(key_item, purpose="replica_recovery")
        assert all(
            item.state != "retained" for item in audit.vault.items(audit.registrar.replica_groups(0)[1])
        )

    # A store that fails once is asked again; the interval is replicated, not given up.
    with replicated(tmp_path / "transient") as d:
        audit = d.audits[ORG]
        entries, failed = audit.registrar.replica_entries, []

        def once(interval):
            if not failed:
                failed.append(interval)
                raise VaultError("evidence_vault_unavailable")
            return entries(interval)

        monkeypatch.setattr(audit.registrar, "replica_entries", once)
        work(d)
        result = audit.pipeline.drain()
        assert result["error"] is None and "replica_waiting" in result["stages"]
        assert audit.registrar.replica(0) is None
        assert audit.pipeline.status()["replica_error"].startswith("replica_record_unreadable")
        assert "replica_replicated" in audit.pipeline.tick()["stages"]
        assert len(audit.pipeline.recover(0)) == 1 and audit.pipeline.status()["replica_error"] is None


def test_replica_format_is_labelled_bound_padded_and_fails_closed():
    key, size = os.urandom(32), 4096
    context = {"chain": "ab" * 32, "stream": ORG, "epoch": 3, "size": size, "expires_ms": 1_800_000_000_000}
    entries = [(7, b"first record"), (8, b""), (9, os.urandom(500))]
    blob = replica.seal(key, entries, **context)
    assert len(blob) == size and replica.unseal(key, blob, **context) == entries
    mine = replica.label("ab" * 32, ORG, 3)
    assert blob.startswith(mine) and len(mine) == replica.LABEL
    empty = replica.seal(key, [], **context)
    assert len(empty) == size and replica.unseal(key, empty, **context) == []
    assert replica.seal(key, entries, **context) != blob  # fresh nonce
    others = (("ab" * 32, ORG, 4), ("ab" * 32, OTHER, 3), ("cd" * 32, ORG, 3))
    assert len({mine, *(replica.label(*item) for item in others)}) == 4
    for change in ({"epoch": 4}, {"stream": OTHER}, {"chain": "cd" * 32}, {"expires_ms": 1}):
        with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
            replica.unseal(key, blob, **{**context, **change})
    flipped = (bytes([blob[0] ^ 1]) + blob[1:], blob[:-1] + bytes([blob[-1] ^ 1]))
    for bad in (blob[:-1], blob + b"\0", *flipped, None):
        with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
            replica.unseal(key, bad, **context)
    with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
        replica.unseal(os.urandom(32), blob, **context)
    with pytest.raises(replica.ReplicaError, match="replica_too_large"):
        replica.seal(key, [(1, bytes(size))], **context)
    # Padding is part of the authenticated plaintext and must be zero.
    room = size - replica.LABEL - replica.NONCE - replica.TAG
    packed = replica.pack(entries, size)
    assert replica.unpack(packed) == entries and len(packed) == room
    with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
        replica.unpack(packed[:-1] + b"\x01")
    with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
        replica.unpack(b"other" + bytes(room - 5))
    assert replica.blob_size(64) == 64 * 8192 + 4096 <= ledger.MAX_BLOB


@pytest.mark.parametrize("code", [STORAGE_UNAVAILABLE, "invalid_quorum", "validator_unavailable"])
def test_a_replica_stays_sealed_when_the_validators_could_not_take_it(code):
    """A storage refusal of a validator is temporary. The key and the bytes must survive it."""

    class Registrar:
        dropped = False

        def revoke_pending(self):
            return 0

        def replica(self, epoch):
            return {"epoch": epoch, "state": "sealed", "digest": "d" * 64, "blob_item": "b",
                    "key_item": "k", "expires_ms": 1}  # fmt: skip

        def replica_drop(self, epoch, **_):
            self.dropped = True

    class Vault:
        def get(self, item, purpose):
            return b"x" * 64

    class Ledger:
        def send(self, *_, **__):
            raise MarketRejected(code)

        def state(self):
            return {"streams": {ORG: {"blob_epoch": 0}}}

    line = object.__new__(pipeline.Pipeline)
    line.org, line.registrar, line.vault, line.ledger = ORG, Registrar(), Vault(), Ledger()
    line.replica_tries, line.replica_patience_s, line.replica_error = {}, pipeline.REPLICA_PATIENCE_S, None
    assert line.place_replica(line.registrar.replica(0)) == "sealed"
    assert not line.registrar.dropped


def test_a_proof_is_kept_and_offered_again_when_a_validator_could_not_store(tmp_path):
    """A second proof of the interval would not fit the block the validators prepared."""

    class Registrar:
        updated = finalized = False

        def available(self, interval):
            return True

        def update(self, epoch, **_):
            self.updated = True

        def finalize(self, *_):
            self.finalized = True

    class Ledger:
        def send(self, *_, **__):
            raise MarketRejected(STORAGE_UNAVAILABLE)

        def state(self):
            return {"streams": {ORG: {"epoch": 0, "acc": "0"}}}

    line = object.__new__(pipeline.Pipeline)
    line.org, line.registrar, line.ledger, line.circuit = ORG, Registrar(), Ledger(), "c"
    interval = {"epoch": 0, "proof": '{"new_acc": "1"}', "new_opening": "{}"}
    with pytest.raises(MarketRejected, match=STORAGE_UNAVAILABLE):
        line.submit(interval)
    assert not line.registrar.updated and not line.registrar.finalized


def test_a_plaintext_shorter_than_its_header_is_unreadable():
    for plain in (b"", replica.MAGIC, replica.MAGIC + b"\x00\x00\x00"):
        with pytest.raises(replica.ReplicaError, match="replica_unreadable"):
            replica.unpack(plain)


def test_a_chain_with_a_retention_under_a_minute_states_its_own_minimum_lifetime():
    def minimum(**rule):
        return ledger.blob_rules({"blob_ledger": {"size": ledger.MIN_BLOB, **rule}})["min_lifetime_ms"]

    assert minimum(retention_ms=DAY_MS) == 60_000
    assert minimum(retention_ms=120_000) == 60_000
    assert minimum(retention_ms=5_000, min_lifetime_ms=500) == 500
    # No replica could ever be committed under these, and nothing would say so.
    for retention in (5_000, 60_000, 119_999):
        with pytest.raises(MarketRejected, match="blob_min_lifetime_required"):
            minimum(retention_ms=retention)
    with pytest.raises(MarketRejected, match="invalid_integer"):
        minimum(retention_ms=5_000, min_lifetime_ms=5_000)
