"""Qualify retention, erasure, recovery and backpressure of the confidential-audit path.

Retention time is an injected clock, so thirty days pass without waiting.
"""

from __future__ import annotations

import threading
import time
import uuid

import pytest
from confidential_audit_support import ORG, call, chat, deployment, history, totals, transactions

from inferentienet.confidential_audit import deploy, ledger
from inferentienet.confidential_audit.demo import export, verify_report
from inferentienet.confidential_audit.journal import AuditError, WitnessUnavailable
from inferentienet.confidential_audit.profile import MAX_RETENTION_S
from inferentienet.confidential_audit.prover import ProverError
from inferentienet.confidential_audit.service import public_summary
from inferentienet.onchain_market.protocol import MarketRejected, digest
from inferentienet.post_quantum.signing import verify_signature


def lookup(audit, attempt, role="auditor", suffix="", body=None):
    with deploy.serve(audit.service) as api:
        return call(api, f"/audit/v1/attempts/{attempt}{suffix}", audit.tokens[role], body)


def stream(d, org=ORG):
    return d.network.state()["streams"][org]


def reinstall(d):
    """A process restart: new vault, registrar, sink and pipeline objects over the same durable state."""
    return deploy.install(
        d.state,
        d.world,
        d.directory / "audit",
        d.network,
        d.keys,
        d.signers,
        d.worker,
        d.manifest,
        clock=d.clock,
    )


# --- 8. expiry, erasure, abandoned work, zero content retention, proof backlog --------------


def test_content_retention_is_off_by_default_bounded_when_enabled_and_zero_persists_nothing(tmp_path):
    def rule(workload):
        return {"openbaar": {"purpose": "no_retention", "retention_s": 0},
                "intern": {"purpose": "short_review", "retention_s": 120}}.get(workload[0])  # fmt: skip

    with deployment(tmp_path, content={ORG: rule}) as d:
        audit = d.audits[ORG]
        zero, short, default = chat(d, ORG, "openbaar"), chat(d, ORG, "intern"), chat(d, ORG, "vertrouwelijk")
        assert audit.pipeline.drain()["error"] is None
        read = lambda job: lookup(audit, job.attempt, "content_auditor", "/content", {"purpose": "review"})  # noqa: E731
        # No explicit purpose configured, or zero retention: no content exists to read.
        assert read(default)[0] == 410 and read(zero)[0] == 410
        assert [
            lookup(audit, job.attempt)[1]["events"][0]["record"]["content"] for job in (zero, default)
        ] == [None] * 2
        status, body = read(short)
        assert status == 200 and body["retention_purpose"] == "short_review"
        kinds = [
            item.kind for job in (zero, short, default) for item in audit.vault.items(group_of(audit, job))
        ]
        assert sorted(kinds) == ["content", "content", "record", "record", "record"]

        # Content expires on its own, shorter clock. The accounting record is still inspectable.
        d.clock.advance(121)
        assert read(short)[0] == 410
        assert lookup(audit, short.attempt)[0] == 200


def group_of(audit, job):
    with audit.registrar.tx() as db:
        return db.execute("SELECT grp FROM attempts WHERE attempt=?", (job.attempt,)).fetchone()[0]


def test_expiry_is_enforced_on_read_and_abandoned_work_expires_from_its_first_persistence(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        started = d.clock()
        job = chat(d, ORG, "vertrouwelijk")
        abandoned = (str(uuid.uuid4()), str(uuid.uuid4()))
        d.state.registry.start_outgoing(
            ORG, *abandoned, d.runtime[ORG].key_id, workload=("intern", "batch", "samenvatten")
        )
        assert audit.pipeline.drain()["error"] is None
        assert audit.registrar.status()["open_attempts"] == 1 and totals(audit)["attempts"] == 1

        # An intent without a terminal state is reconciled as unknown, never dropped and never zero.
        d.clock.advance(601)
        assert audit.pipeline.drain()["error"] is None
        observed = totals(audit)
        assert (observed["attempts"], observed["unknown_outcome"], observed["unknown_usage_attempts"]) == (
            2,
            1,
            1,
        )
        assert observed["billable"] == 1 and observed["receipts"] == 1
        status, detail = lookup(audit, abandoned[1])
        record = detail["events"][0]["record"]
        assert status == 200 and record["outcome"] == "unknown" and record["usage"]["units_milli_rwu"] is None
        assert record["charge_credits"] is None and record["evidence"]["kind"] == "origin_lifecycle_record"
        # Late registration did not restart the clock: the deadline counts from the durable intent.
        assert record["retention"]["first_persisted_at"] <= started + 2
        assert record["retention"]["deadline"] <= started + 2 + MAX_RETENTION_S

        # At the deadline every read fails, before any cleanup has run.
        d.clock.advance(MAX_RETENTION_S - 601)
        assert lookup(audit, job.attempt)[0] == 410 and lookup(audit, abandoned[1])[0] == 410
        assert audit.vault.health()["states"]["retained"] == 0
        report = audit.pipeline.retain()
        assert (
            report["complete"] and report["purged"] >= 2 and audit.registrar.status()["retained_records"] == 0
        )
        with deploy.serve(audit.service) as api:
            assert call(api, "/audit/v1/attempts", audit.tokens["auditor"])[1] == {"attempts": []}


def test_proof_backlog_is_no_retention_exception_and_yields_a_visible_incomplete_interval(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        jobs = [chat(d, ORG, "intern") for _ in range(3)]
        audit.pipeline.deliver()
        assert audit.registrar.status()["unproven_events"] == 3

        # The prover never ran in time. The witnesses expire and are deleted, not kept.
        d.clock.advance(MAX_RETENTION_S + 10)
        assert audit.pipeline.drain()["error"] is None
        assert all(lookup(audit, job.attempt)[0] == 410 for job in jobs)
        observed = totals(audit)
        # Nothing is fabricated: the three events are reported as unproven, not as usage.
        assert observed["gap_records"] == 3 and observed["attempts"] == 0 and observed["charge"] == 0
        assert stream(d)["incomplete"] == 1 and stream(d)["epoch"] == 1
        (envelope,) = ledger.envelopes(d.world, d.genesis, history(d))[0]
        assert envelope["public"]["gap_flag"] == "1"
        summary = public_summary(d.world, d.genesis, history(d))
        mine = next(item for item in summary["streams"] if item["organisation"] == ORG)
        assert mine["incomplete_intervals"] == 1 and mine["proof_status"] == "verified"
        assert audit.registrar.status()["gap_events"] == 3


def test_earlier_erasure_revokes_access_at_once_and_cancels_pending_witness_use(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        first, second, third = (chat(d, ORG, "intern") for _ in range(3))
        audit.pipeline.deliver()
        status, body = lookup(audit, second.attempt, "erasure_officer", "/erase", {})
        assert status == 200 and body["access_revoked_items"] >= 1
        assert lookup(audit, second.attempt)[0] == 410  # effective immediately, before any purge
        assert audit.pipeline.drain()["error"] is None
        # The erased event and everything before it in the interval are declared unproven.
        observed = totals(audit)
        assert (observed["gap_records"], observed["attempts"]) == (2, 1)
        status, detail = lookup(audit, first.attempt)
        assert status == 200 and detail["events"][0]["status"]["declared_as_gap"] is True
        assert lookup(audit, third.attempt)[1]["events"][0]["status"]["proof_verified"] is True
        assert audit.vault.health()["states"]["retained"] >= 2 and audit.pipeline.last_purge["complete"]

        # Erasure after the source was attested: the interval is re-attested with a declared gap.
        fourth, fifth = chat(d, ORG, "intern"), chat(d, ORG, "intern")
        audit.pipeline.deliver()
        audit.registrar.close(force=True)
        audit.pipeline.attest(audit.registrar.current())
        attested = stream(d)["source"]["root"]
        assert audit.registrar.erase(fifth.attempt) >= 1
        assert audit.pipeline.drain()["error"] is None
        envelopes, _ = ledger.envelopes(d.world, d.genesis, history(d))
        assert envelopes[-1]["source_revision"] == 1 and envelopes[-1]["public"]["source_root"] != attested
        assert envelopes[-1]["public"]["gap_flag"] == "1" and totals(audit)["gap_records"] == 4

        # Erasure after proving but before submission: the finished proof is discarded.
        sixth = chat(d, ORG, "intern")
        audit.pipeline.deliver()
        audit.registrar.close(force=True)
        for _ in range(2):
            audit.pipeline.step()
        assert audit.registrar.current()["state"] == "proved"
        audit.registrar.erase(sixth.attempt)
        assert audit.pipeline.drain()["error"] is None
        envelopes, _ = ledger.envelopes(d.world, d.genesis, history(d))
        assert [item["public"]["gap_flag"] for item in envelopes] == ["1", "1", "1"]
        assert totals(audit)["attempts"] == 1 and lookup(audit, fourth.attempt)[0] == 200

        # Erasure of an attempt that is still in flight: it is not registered with its details,
        # but it does not vanish from the accounting either. It becomes a declared unproven event.
        flying = (str(uuid.uuid4()), str(uuid.uuid4()))
        d.state.registry.start_outgoing(
            ORG, *flying, d.runtime[ORG].key_id, workload=("intern", "batch", "samenvatten")
        )
        audit.pipeline.deliver()
        before = totals(audit)["gap_records"]
        assert audit.registrar.erase(flying[1]) == 0  # nothing was stored yet, so nothing to revoke
        d.clock.advance(601)
        assert audit.pipeline.drain()["error"] is None
        assert totals(audit)["gap_records"] == before + 1 and totals(audit)["attempts"] == 1
        with audit.registrar.tx() as db:
            assert (
                db.execute("SELECT COUNT(*) FROM attempts WHERE attempt=?", (flying[1],)).fetchone()[0] == 0
            )
            assert db.execute("SELECT COUNT(*) FROM jobs WHERE job=?", (flying[0],)).fetchone()[0] == 0


# --- 9. restart and partial failure at every boundary ---------------------------------------


def test_restart_between_delivery_and_acknowledgement_registers_each_event_once(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        job = chat(d, ORG, "vertrouwelijk")
        sink = audit.pipeline.sink
        for _, kind, body in sink.drain(ORG):
            audit.registrar.apply(kind, body)
        # The process dies before acknowledging. After restart the outbox is delivered again.
        audit = reinstall(d)[ORG]
        assert audit.pipeline.sink.backlog(ORG)["outbox"] == 2
        assert audit.pipeline.drain()["error"] is None
        assert audit.registrar.status()["registered_events"] == 1 and totals(audit)["attempts"] == 1
        assert audit.registrar.status()["counters"]["duplicate_deliveries"] == 2
        assert lookup(audit, job.attempt)[0] == 200 and stream(d)["epoch"] == 1


def test_crash_after_blob_upload_resumes_with_the_same_sequence_number_and_opening(tmp_path, monkeypatch):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        job = chat(d, ORG, "vertrouwelijk")
        real = audit.vault.put

        def crash_after_upload(kind, data, **options):
            item = real(kind, data, **options)
            if kind == "record":
                raise RuntimeError("synthetic crash after the upload was durable")
            return item

        monkeypatch.setattr(audit.vault, "put", crash_after_upload)
        with pytest.raises(RuntimeError):
            audit.pipeline.deliver()
        with audit.registrar.tx() as db:
            assert db.execute("SELECT state, seq FROM attempts").fetchall() == [("registering", 0)]
            assert db.execute("SELECT COUNT(*) FROM journal").fetchone()[0] == 0
        uploaded = audit.vault.items(group_of(audit, job))
        assert [item.kind for item in uploaded] == ["record"]
        # An interval cannot silently skip the sequence number that is still being registered.
        assert audit.registrar.close(force=True) == 0 and audit.registrar.current()["count"] == 0

        monkeypatch.setattr(audit.vault, "put", real)
        assert audit.pipeline.drain()["error"] is None
        with audit.registrar.tx() as db:
            assert db.execute("SELECT seq, item FROM journal").fetchall() == [(0, uploaded[0].item_id)]
        assert [
            item.item_id for item in audit.vault.items(group_of(audit, job)) if item.kind == "record"
        ] == [uploaded[0].item_id]
        assert totals(audit)["attempts"] == 1 and lookup(audit, job.attempt)[0] == 200


def test_prover_failure_and_worker_crash_are_retried_without_double_counting(tmp_path, monkeypatch):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        assert chat(d, ORG, "intern").status == 200
        real = d.worker.call
        failures = iter([ProverError("prover_timeout")])

        def flaky(operation, body=None, **options):
            if operation == "prove":
                for failure in failures:
                    raise failure
            return real(operation, body, **options)

        monkeypatch.setattr(d.worker, "call", flaky)
        result = audit.pipeline.tick(close=True)
        assert result["error"] == "prover_timeout" and audit.registrar.current()["state"] == "proving"
        assert stream(d)["epoch"] == 0 and audit.pipeline.status()["last_error"] == "prover_timeout"
        monkeypatch.setattr(d.worker, "call", real)
        # The worker process itself dies; its lease ends and a fresh one is started.
        assert real("ping")["ok"] is True
        d.worker.process.kill()
        d.worker.process.wait()
        assert audit.pipeline.drain()["error"] is None
        assert stream(d)["epoch"] == 1 and len(transactions(d, "batch")) == 1
        assert totals(audit)["attempts"] == 1 and audit.registrar.current()["tries"] == 2


def test_lost_ledger_acknowledgements_are_reconciled_instead_of_resubmitted(tmp_path, monkeypatch):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        assert chat(d, ORG, "intern").status == 200
        client = audit.pipeline.ledger
        real = client.send
        lose = {"source", "batch"}

        def lossy(actor, kind, payload):
            outcome = real(actor, kind, payload)
            if kind in lose:
                lose.discard(kind)
                raise MarketRejected("validator_timeout")
            return outcome

        monkeypatch.setattr(client, "send", lossy)
        # The source attestation was accepted, but the worker never heard about it.
        assert audit.pipeline.tick(close=True)["error"] == "validator_timeout"
        assert audit.registrar.current()["state"] == "closed" and stream(d)["source"] is not None

        # The proof is accepted, its acknowledgement is lost, and the worker dies before
        # recording the transition.
        def crash(*_):
            raise RuntimeError("synthetic crash before the transition was recorded")

        monkeypatch.setattr(audit.registrar, "finalize", crash)
        with pytest.raises(RuntimeError):
            audit.pipeline.tick()
        assert audit.registrar.current()["state"] == "proved" and stream(d)["epoch"] == 1
        assert audit.registrar.opening()["batches"] == 0 and not lose

        # A restarted pipeline reconciles against the ledger instead of submitting again.
        audit = reinstall(d)[ORG]
        assert audit.pipeline.drain()["error"] is None
        assert audit.registrar.current()["state"] == "finalized" and audit.registrar.opening()["batches"] == 1
        assert [tx["kind"] for tx in transactions(d)] == ["source", "batch"]
        assert totals(audit)["attempts"] == 1 and stream(d)["epoch"] == 1
        field = audit.registrar.field
        assert str(field.acc(audit.registrar.domain, audit.registrar.opening())) == stream(d)["acc"]


# --- 10. partial purge failure, retry, and a restore that cannot re-expose ------------------


def test_partial_purge_failure_is_visible_retried_and_restore_cannot_revive_expired_records(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        job = chat(d, ORG, "vertrouwelijk")
        assert audit.pipeline.drain()["error"] is None
        backup = audit.vault.export_backup(tmp_path / "backup")
        assert backup and (tmp_path / "backup").is_dir() and not list((tmp_path / "backup").rglob("keystore"))

        d.clock.advance(MAX_RETENTION_S + 1)

        def failing_disk(step, item):
            if step == "object":
                raise OSError("synthetic device error")

        audit.vault.fault = failing_disk
        report = audit.pipeline.retain()
        # The failure is reported, not hidden, and a receipt cannot read as complete.
        assert report["complete"] is False and report["purge_failed"] >= 1 and report["missed_bound"] >= 1
        receipt = audit.pipeline.purge_receipt()
        assert receipt["statement"]["complete"] is False and receipt["statement"]["purge_failed"] >= 1
        assert receipt["statement"]["claim"] == "actions_observed_within_managed_scope_only"
        with deploy.serve(audit.service) as api:
            status, overview = call(api, "/audit/v1/status", audit.tokens["observer"])
        assert (
            status == 200
            and overview["vault"]["purge_failed"] >= 1
            and overview["last_purge"]["complete"] is False
        )
        assert lookup(audit, job.attempt)[0] == 410  # access was revoked regardless of the failed deletion

        audit.vault.fault = None
        report = audit.pipeline.retain()
        assert report["complete"] is True and report["purge_failed"] == 0 and report["purge_pending"] == 0
        receipt = audit.pipeline.purge_receipt()
        assert receipt["statement"]["complete"] is True
        # The receipt is signed with the registrar's hybrid identity for this organisation.
        signed = verify_signature(
            receipt["signature"].encode("ascii"),
            d.signers[ORG].public_key,
            expected_kind="checkpoint",
            expected_issuer=ORG,
            expected_audience="audit-purge/" + digest(d.genesis),
        )
        assert signed["payload"] == receipt["statement"]

        # Restoring the old backup applies expiry first: nothing becomes readable again.
        restored = audit.vault.restore_backup(tmp_path / "backup")
        assert (
            restored["restored"] == 0 and restored["skipped_expired"] + restored["skipped_key_destroyed"] >= 1
        )
        assert lookup(audit, job.attempt)[0] == 410 and audit.vault.health()["states"]["retained"] == 0
        with deploy.serve(audit.service) as api:
            assert call(api, "/audit/v1/attempts", audit.tokens["auditor"])[1] == {"attempts": []}


# --- 11. accepted proofs still verify after the managed details are gone --------------------


def test_accepted_proofs_verify_after_expiry_while_details_and_new_proofs_are_unavailable(tmp_path):
    content = {ORG: lambda workload: {"purpose": "synthetic_quality_review", "retention_s": 3600}}
    with deployment(tmp_path, content=content) as d:
        audit = d.audits[ORG]
        jobs = [chat(d, ORG, "vertrouwelijk") for _ in range(3)]
        assert audit.pipeline.drain()["error"] is None and audit.pipeline.disclose() == 0
        chain = digest(d.genesis)
        before = export(d.world, d.network)
        checked = verify_report(d.world, before, chain)
        interval = audit.registrar.current()
        with deploy.serve(audit.service) as api:
            assert call(api, "/audit/v1/epochs/0", audit.tokens["auditor"])[0] == 200

        d.clock.advance(MAX_RETENTION_S + 1)
        assert audit.pipeline.retain()["complete"] is True

        # Managed job details, content, batch openings and witnesses are unavailable.
        assert all(lookup(audit, job.attempt)[0] == 410 for job in jobs)
        assert lookup(audit, jobs[0].attempt, "content_auditor", "/content", {"purpose": "review"})[0] == 410
        with deploy.serve(audit.service) as api:
            assert call(api, "/audit/v1/epochs/0", audit.tokens["auditor"])[0] == 410
        with pytest.raises(WitnessUnavailable):
            audit.registrar.witness(interval, d.manifest["circuit_id"], {"new": 1, "batch": 2})
        assert audit.registrar.available(interval) is False
        with audit.registrar.tx() as db:
            leftovers = [
                db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("journal", "attempts", "jobs")
            ]
        assert leftovers == [0, 0, 0] and audit.vault.health()["states"]["retained"] == 0

        # The previously accepted proof and the approved totals verify again, unchanged.
        after = export(d.world, d.network)
        assert after["chain"] == before["chain"] and verify_report(d.world, after, chain) == checked
        envelopes, state = ledger.envelopes(d.world, after["genesis"], after["chain"])
        for envelope in envelopes:
            ledger.verify_envelope(envelope, state["circuits"])
        assert state["streams"][ORG]["disclosure"]["totals"][0] == "3"
        # New work is still auditable afterwards; history continues from the retained aggregate.
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None and totals(audit)["attempts"] == 4


# --- backpressure: unauditable confidential work is refused, never executed silently --------


def test_gateway_refuses_work_when_durable_audit_intake_cannot_be_guaranteed(tmp_path, monkeypatch):
    with deployment(tmp_path, max_unproven=1, generation_limit_s=10 * MAX_RETENTION_S) as d:
        audit = d.audits[ORG]

        def refused(reason):
            before = audit.pipeline.sink.backlog(ORG)
            job = chat(d, ORG, "vertrouwelijk")
            assert job.status == 403 and job.response["reason_code"] == "security_rejected"
            # Nothing was fenced, dispatched or queued for the refused request.
            with d.state.registry._transaction() as db:
                row = db.execute("SELECT 1 FROM runtime_outgoing WHERE attempt=?", (job.attempt,)).fetchone()
            assert row is None and audit.pipeline.sink.backlog(ORG) == before
            assert audit.intake.refused.get(reason, 0) >= 1
            assert audit.service.status()["intake"] == {"accepting": False, "reason": reason}

        # A bounded proof queue: two unproven events exceed the limit of one.
        assert chat(d, ORG, "intern").status == 200 and chat(d, ORG, "intern").status == 200
        audit.pipeline.deliver()
        assert audit.pipeline.refresh_gate() == "proof_backlog_exceeded"
        refused("proof_backlog_exceeded")
        assert audit.pipeline.drain()["error"] is None and audit.pipeline.unavailable() is None
        assert chat(d, ORG, "vertrouwelijk").status == 200

        # A pipeline that stopped refreshing its health gate cannot guarantee anything.
        audit.pipeline.gate = (time.monotonic() - 10_000, None)
        refused("audit_pipeline_stalled")
        assert audit.pipeline.drain()["error"] is None and chat(d, ORG, "intern").status == 200

        monkeypatch.setattr(audit.vault, "health", lambda: {"intake_ok": False, "states": {}})
        assert audit.pipeline.refresh_gate() == "evidence_vault_unavailable"
        refused("evidence_vault_unavailable")
        monkeypatch.undo()
        assert audit.pipeline.drain()["error"] is None

    with deployment(tmp_path / "generation", generation_limit_s=3600) as d:
        audit = d.audits[ORG]
        assert chat(d, ORG, "intern").status == 200
        # The native runtime ledger is purged as a whole generation; past its limit, intake stops.
        d.clock.advance(3601)
        assert audit.pipeline.refresh_gate() == "runtime_generation_expired"
        assert chat(d, ORG, "intern").status == 403


# --- adjustments are explicit, authorized and never rewrite history -------------------------


def test_adjustments_need_authorization_and_are_appended_not_rewritten(tmp_path):
    with deployment(tmp_path) as d:
        audit = d.audits[ORG]
        assert chat(d, ORG, "intern").status == 200
        assert audit.pipeline.drain()["error"] is None
        with pytest.raises(AuditError, match="^adjustment_authorization_unavailable$"):
            audit.registrar.adjust(ref_seq=0, credit=1, authorization="anything")

    approve = lambda ref, credit, debit, authorization: authorization == "provider-and-administrator"  # noqa: E731
    with deployment(tmp_path / "authorized", authorize_adjustment=approve) as d:
        audit = d.audits[ORG]
        job = chat(d, ORG, "intern")
        assert audit.pipeline.drain()["error"] is None
        original = totals(audit)
        with pytest.raises(AuditError, match="^adjustment_not_authorized$"):
            audit.registrar.adjust(ref_seq=0, credit=1, authorization="administrator-only")
        with pytest.raises(AuditError, match="^invalid_adjustment$"):
            audit.registrar.adjust(ref_seq=0, credit=1, debit=1, authorization="provider-and-administrator")
        with pytest.raises(AuditError, match="^adjustment_target_unavailable$"):
            audit.registrar.adjust(ref_seq=9, credit=1, authorization="provider-and-administrator")
        assert audit.registrar.adjust(ref_seq=0, credit=1, authorization="provider-and-administrator") == 1
        assert audit.pipeline.drain()["error"] is None
        observed = totals(audit)
        # The refund is its own event. It is not new compute and the original charge stays.
        assert (observed["adjustments"], observed["adjustment_credit"]) == (1, 1)
        assert {key: observed[key] for key in ("attempts", "logical_jobs", "charge", "completed")} == {
            key: original[key] for key in ("attempts", "logical_jobs", "charge", "completed")
        }
        status, detail = lookup(audit, job.attempt)
        kinds = [event["record"]["kind"] for event in detail["events"]]
        assert status == 200 and kinds == ["attempt", "adjustment"]
        assert detail["events"][1]["record"]["adjustment"] == {"credit": 1, "debit": 0, "of_event": 0}
        assert stream(d)["epoch"] == 2
        # The adjustment copies identifiers of the attempt, so it inherits that attempt's clock.
        attempt_clock, adjustment_clock = (event["record"]["retention"] for event in detail["events"])
        assert adjustment_clock == attempt_clock
        d.clock.advance(MAX_RETENTION_S)
        assert lookup(audit, job.attempt)[0] == 410
        with pytest.raises(AuditError, match="^adjustment_target_unavailable$"):
            audit.registrar.adjust(ref_seq=0, credit=1, authorization="provider-and-administrator")


def test_scheduler_loop_finalizes_work_reaps_markers_and_logs_api_access_without_identifiers(tmp_path):
    with deployment(tmp_path, max_batch_delay_s=0) as d:
        audit = d.audits[ORG]
        ledger_view = audit.pipeline.ledger  # shares the lock with the running pipeline

        def wait_for_epoch(number):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if ledger_view.state()["streams"][ORG]["epoch"] >= number:
                    return True
                time.sleep(0.05)
            return False

        stop = threading.Event()
        worker = threading.Thread(target=audit.pipeline.run, args=(stop,), kwargs={"interval_s": 0.05})
        worker.start()
        try:
            job = chat(d, ORG, "intern")
            # Proving happens asynchronously, outside the request path.
            assert wait_for_epoch(1) and audit.pipeline.unavailable() is None
            # An intent that never reports a terminal state leaves a marker with its attempt id.
            abandoned = (str(uuid.uuid4()), str(uuid.uuid4()))
            d.state.registry.start_outgoing(
                ORG, *abandoned, d.runtime[ORG].key_id, workload=("intern", "batch", "samenvatten")
            )
            assert audit.pipeline.sink.backlog(ORG)["in_flight"] == 1
            d.clock.advance(601)
            assert wait_for_epoch(2)
        finally:
            stop.set()
            worker.join()
        assert totals(audit)["unknown_outcome"] == 1
        assert audit.pipeline.sink.backlog(ORG) == {"outbox": 0, "in_flight": 0}

        # The audit API keeps a security log of role, action and outcome only.
        assert lookup(audit, job.attempt)[0] == 200
        assert lookup(audit, job.attempt, "observer")[0] == 403
        with deploy.serve(audit.service) as api:
            assert call(api, "/audit/v1/attempts/not-a-uuid", audit.tokens["auditor"])[0] == 410
            assert call(api, f"/audit/v1/{job.job}", "wrong-token")[0] == 403
            # The listing is gated by the deadline itself, before any purge has run.
            assert len(call(api, "/audit/v1/attempts", audit.tokens["auditor"])[1]["attempts"]) == 2
            d.clock.advance(MAX_RETENTION_S)
            assert call(api, "/audit/v1/attempts", audit.tokens["auditor"])[1] == {"attempts": []}
        log = audit.registrar.access_summary()
        assert {"role": "auditor", "action": "GET attempts/*", "status": 200, "count": 1} in log
        assert {"role": "observer", "action": "GET attempts/*", "status": 403, "count": 1} in log
        assert {"role": "none", "action": "GET *", "status": 403, "count": 1} in log
        text = str(log)
        assert job.attempt not in text and job.job not in text and "not-a-uuid" not in text
        # Expired intervals leave no per-batch metadata behind; only the latest one stays.
        audit.pipeline.retain()
        with audit.registrar.tx() as db:
            assert db.execute("SELECT COUNT(*) FROM intervals").fetchone()[0] == 1
