"""Asynchronous audit pipeline: delivery, interval closing, proving and ledger admission.

Every stage is an idempotent step over durable state, so the pipeline can be
stopped at any point and resumed:

    outbox event -> registered -> interval closed -> source attested on ledger
                 -> proved -> audit transition finalized

These are separate states on purpose. A registered receipt is not a proof, a
verified proof is not a finalized transition, and none of them is financial
settlement. Proof verification never releases escrow.

Proving runs outside the request path and outside every admission lock. The
queue is bounded: when the number of registered but unproven events exceeds its
limit, or the pipeline stops refreshing its health gate, the gateway refuses new
work instead of executing it without a guaranteed audit trail. A proof backlog
is never a reason to keep private evidence longer: an opening that expires
before its proof is deleted and the interval is re-attested with a declared gap.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

from ..onchain_market.chain import STORAGE_UNAVAILABLE, clock_ms
from ..onchain_market.protocol import MarketRejected, digest, transaction
from . import fieldhash as fh
from . import records, replica
from .journal import FINAL, AuditError, WitnessUnavailable, idempotency
from .ledger import blob_rules, cohort_allows
from .outbox import compact
from .profile import MAX_RETENTION_S, PROFILE
from .prover import ProverError
from .records import RecordError
from .vault import VaultError

# The ledger could not decide. The same statement or the same bytes are offered again; a proof
# is not thrown away, because a second proof of the interval would not fit a prepared block.
RECOVERABLE = {
    "validator_unavailable",
    "validator_timeout",
    "quorum_unavailable",
    "verifier_unavailable",
    STORAGE_UNAVAILABLE,
}
# A replica stays sealed and the same bytes are offered again after any of these.
RETRY_REPLICA = RECOVERABLE | {"invalid_quorum", "recover_prepared_block_first"}
# A replica that cannot be sealed or placed is tried again with growing pauses, this long.
REPLICA_PATIENCE_S = 600
REPAIR_EVERY = 50
# Replica expiries are whole hours, or whole cadence periods when those are longer.
EXPIRY_BUCKET_MS = 3_600_000
EXPIRY_MARGIN_MS = 30_000


class LedgerClient:
    """Signs and submits the audit transactions of one organisation's actors.

    The local sequencer connection is not safe for concurrent use, so every client of
    one network shares a lock. Pipelines of several organisations may run in threads.
    """

    def __init__(self, network, keys):
        self.network, self.keys = network, keys
        self.chain = digest(network.genesis)
        self.lock = network.__dict__.setdefault("audit_client_lock", threading.RLock())

    def state(self):
        with self.lock:
            return self.network.state()

    def send(self, actor, kind, payload, sidecars=None):
        with self.lock:
            nonce = self.network.state()["nonces"].get(actor, 0) + 1
            signed = [transaction(self.keys[actor], self.network.genesis, actor, nonce, kind, payload)]
            if sidecars is None:
                return self.network.finalize(signed)
            return self.network.finalize(signed, sidecars=sidecars)

    def sidecar(self, digest):
        """Fetch one sidecar from any validator that still holds it."""
        with self.lock:
            for name in self.network.nodes:
                try:
                    return self.network.call(name, "sidecar", digest)
                except MarketRejected:
                    continue
        raise MarketRejected("sidecar_unavailable_or_expired")

    def repair(self):
        """Let validators that lack a committed, unexpired sidecar fetch it from one that holds it."""
        with self.lock:
            try:
                return self.network.repair_sidecars()
            except MarketRejected:
                return 0

    def holders(self, digest):
        """How many validators hold the sidecar right now."""
        return self.asked(digest)[0]

    def asked(self, digest):
        """How many validators hold the sidecar, and how many could not be asked."""
        held = failed = 0
        with self.lock:
            for name in self.network.nodes:
                try:
                    held += bool(self.network.call(name, "sidecar_held", digest))
                except MarketRejected:
                    failed += 1
        return held, failed


class Pipeline:
    def __init__(
        self,
        *,
        org,
        registrar,
        sink,
        vault,
        ledger,
        worker,
        signer,
        circuit,
        tariff_rows,
        max_unproven=None,
        gate_ttl_s=120.0,
        generation_started_at=None,
        generation_limit_s=MAX_RETENTION_S,
        staged_grace_s=900,
        cadence_s=None,
        replicate=True,
    ):
        self.org, self.registrar, self.sink, self.vault = org, registrar, sink, vault
        self.ledger, self.worker, self.signer, self.circuit = ledger, worker, signer, circuit
        self.field, self.domain, self.clock = registrar.field, registrar.domain, registrar.clock
        self.policy_root = self.field.policy_root(registrar.policy, tariff_rows)
        self.policy_key = f"{registrar.curve}/{tariff_rows}"
        self.policy_current = True
        self.max_unproven = max_unproven if max_unproven is not None else 4 * registrar.rows
        self.gate_ttl_s, self.staged_grace_s = gate_ttl_s, staged_grace_s
        self.generation_started_at = generation_started_at
        self.generation_limit_s = generation_limit_s
        # With a cadence, an interval is closed every ``cadence_s`` seconds whether or not it
        # holds anything, and never earlier. Without one, intervals close on activity, which
        # lets observers of the ledger see when work arrived.
        self.cadence_s = cadence_s
        self.next_close = time.monotonic() + cadence_s if cadence_s is not None else None
        self.gate = (None, "audit_pipeline_not_started")
        # Set by the chain's genesis: one fixed replica size and a retention of at most 720 hours.
        genesis = ledger.network.genesis
        # One publisher per chain: this pipeline, unless a profile brings its own.
        self.blob_rule = blob_rules(genesis) if replicate and "blob_ledger" in genesis else None
        # A finalized interval is kept in the journal until its replica has been decided.
        registrar.replicating = self.blob_rule is not None
        # A replica that could not be placed is reported here. It never blocks proving or intake:
        # the vault holds the records either way.
        self.replica_error = None
        self.replica_tries = {}
        self.replica_patience_s = REPLICA_PATIENCE_S
        self.passes = 0
        self.last_purge = None
        self.last_report = None
        self.last_error = None
        self.timings = []

    # --- health gate consulted by the gateway at intent ---------------------------
    def unavailable(self):
        """A stable reason while durable audit intake cannot be guaranteed. No I/O."""
        refreshed, reason = self.gate
        if refreshed is None or time.monotonic() - refreshed > self.gate_ttl_s:
            return reason or "audit_pipeline_stalled"
        return reason

    def refresh_gate(self):
        reason = None
        health = self.vault.health()
        status = self.registrar.status()
        if not health.get("intake_ok", False):
            reason = "evidence_vault_unavailable"
        elif status["unproven_events"] > self.max_unproven:
            reason = "proof_backlog_exceeded"
        elif not self.policy_current:
            # Governance adopted another tariff. Work normalized under the old one could
            # not be proven, so nothing new is accepted until the registrar is reloaded.
            reason = "audit_policy_out_of_date"
        elif (
            self.generation_started_at is not None
            and self.clock() >= self.generation_started_at + self.generation_limit_s
        ):
            # The native runtime ledger can only be purged as a whole generation.
            reason = "runtime_generation_expired"
        self.gate = (time.monotonic(), reason)
        return reason

    # --- stages ------------------------------------------------------------------
    def deliver(self, limit=256):
        """At-least-once delivery; the registrar applies each event exactly once."""
        applied = {}
        while True:
            events = self.sink.drain(self.org, limit)
            if not events:
                return applied
            done = []
            for identifier, kind, body in events:
                disposition = self.registrar.apply(kind, body)
                applied[disposition] = applied.get(disposition, 0) + 1
                done.append(identifier)
            self.sink.acknowledge(done)

    def retain(self):
        """Enforce expiry everywhere this pipeline manages private material."""
        self.registrar.revoke_pending()
        self.registrar.purge()
        self.sink.reap_staged(self.org, self.vault, self.clock(), self.staged_grace_s)
        self.sink.reap_open(self.org, self.clock(), self.registrar.abandon_after_s)
        self.last_report = self.vault.sweep()
        complete = not (
            self.last_report.get("purge_pending")
            or self.last_report.get("purge_failed")
            or self.last_report.get("missed_bound")
        )
        self.last_purge = {**self.last_report, "complete": complete}
        return self.last_purge

    def purge_receipt(self):
        """A hybrid-signed statement of the last observed purge run.

        It describes actions observed within the managed scope. It is not a
        universal proof of deletion and reads as incomplete while anything is pending.
        """
        if self.last_report is None:
            raise AuditError("no_purge_observed")

        def sign(statement):
            now = int(time.time())
            return self.signer.sign(
                kind="checkpoint",
                audience="audit-purge/" + self.ledger.chain,
                message_id=f"{self.org}.purge.{statement['observed_at']}",
                sequence=0,
                payload=statement,
                issued_at=now,
                expires_at=now + 300,
            ).decode("ascii")

        return self.vault.signed_purge_receipt(self.last_report, sign)

    def attest(self, interval):
        stream = self.ledger.state()["streams"][self.org]
        epoch = interval["epoch"]
        if stream["epoch"] != epoch:
            raise AuditError("ledger_epoch_mismatch")
        source = stream["source"]
        if source and source["root"] == interval["root"]:
            # Accepted earlier; only the acknowledgement was lost.
            self.registrar.update(epoch, state="registered", revision=source["revision"])
            return "registered"
        revision = source["revision"] + 1 if source else 0
        now = int(time.time())  # ledger freshness uses the validators' wall clock
        claim = {
            "profile": PROFILE,
            "stream": self.org,
            "epoch": epoch,
            "revision": revision,
            "source_root": interval["root"],
            "policy_root": str(self.policy_root),
            "verification": interval["verification"],
        }
        wire = self.signer.sign(
            kind="checkpoint",
            audience="audit/" + self.ledger.chain,
            message_id=f"{self.org}.{epoch}.{revision}",
            sequence=0,
            payload=claim,
            issued_at=now,
            expires_at=now + 90,
        ).decode("ascii")
        self.ledger.send(
            f"registrar-{self.org}",
            "source",
            {"stream": self.org, "epoch": epoch, "revision": revision, "root": interval["root"],
             "policy": str(self.policy_root), "verification": interval["verification"],
             "attestation": wire},
        )  # fmt: skip
        self.registrar.update(epoch, state="registered", revision=revision)
        return "registered"

    def prove(self, interval):
        epoch = interval["epoch"]
        if not self.registrar.available(interval):
            self.registrar.reclose(epoch)
            return "reclosed"
        blindings = {"new": self.field.random(), "batch": self.field.random()}
        try:
            witness, projected = self.registrar.witness(interval, self.circuit, blindings)
        except WitnessUnavailable:
            self.registrar.reclose(epoch)
            return "reclosed"
        previous = self.registrar.opening()
        first, gap, count = interval["first_seq"], interval["gap"], interval["count"]
        totals = fh.batch_totals(self.registrar.policy, projected, gap)
        opening = {
            "next_seq": first + gap + count,
            "batches": previous["batches"] + 1,
            "totals": [a + b for a, b in zip(previous["totals"], totals, strict=True)],
            "blinding": blindings["new"],
        }
        expected = [
            self.domain,
            self.policy_root,
            int(interval["root"]),
            self.field.acc(self.domain, previous),
            self.field.acc(self.domain, opening),
            self.field.batch_commitment(self.domain, first, gap, count, totals, blindings["batch"]),
            int(gap > 0),
        ]
        # Write ahead: the candidate opening is durable before any external effect, so a
        # lost acknowledgement can always be reconciled against the ledger.
        self.registrar.update(
            epoch, state="proving", new_opening=compact(opening), tries=interval["tries"] + 1, error=None
        )
        started = time.perf_counter()
        result = self.worker.call("prove", witness, circuit=self.circuit)["result"]
        elapsed = (time.perf_counter() - started) * 1000
        del witness
        if [int(value) for value in result["public"]] != expected:
            raise AuditError("prover_statement_mismatch")
        self.timings.append(
            {"epoch": epoch, "records": count, "round_trip_ms": elapsed, **result["timings_ms"]}
        )
        # The batch opening is private evidence of one interval and expires with its records.
        batch = {"first_seq": first, "gap": gap, "count": count, "totals": [str(value) for value in totals],
                 "blinding": str(blindings["batch"])}  # fmt: skip
        item = self.vault.put(
            "opening",
            compact(batch).encode(),
            group=self.registrar_group(epoch),
            aad={"stream": self.org, "epoch": epoch, "part": "batch"},
            source_deadline=interval["deadline"],
        )
        statement = {"proof": result["proof"], "new_acc": result["public"][4],
                     "batch_commitment": result["public"][5], "gap": int(result["public"][6])}  # fmt: skip
        self.registrar.update(
            epoch,
            state="proved",
            proof=compact(statement),
            batch_item=item.item_id if item.state == "retained" else None,
        )
        return "proved"

    def registrar_group(self, epoch):
        return idempotency("batch", self.org, str(epoch))

    def accepted(self, epoch, statement):
        stream = self.ledger.state()["streams"][self.org]
        return stream["epoch"] == epoch + 1 and stream["acc"] == statement["new_acc"]

    def submit(self, interval):
        epoch = interval["epoch"]
        statement = json.loads(interval["proof"])
        opening = json.loads(interval["new_opening"])
        if not self.accepted(epoch, statement):
            if not self.registrar.available(interval):
                # Erased or expired after proving: the pending witness use is cancelled.
                self.registrar.reclose(epoch)
                return "reclosed"
            try:
                self.ledger.send(
                    f"prover-{self.org}",
                    "batch",
                    {"stream": self.org, "epoch": epoch, "circuit": self.circuit, **statement},
                )
            except MarketRejected as error:
                if not self.accepted(epoch, statement):
                    if str(error) in RECOVERABLE:
                        raise
                    # The statement no longer matches authenticated state: prove again.
                    self.registrar.update(epoch, state="registered", error=str(error), proof=None)
                    return "rejected"
        self.registrar.finalize(epoch, opening, self.clock())
        return FINAL

    # --- encrypted replicas at the validators --------------------------------------
    def replicate(self):
        """Replicate the oldest finalized interval that has no replica yet. Returns its state or None.

        Two durable steps. **Seal**: the key is stored and registered for erasure before any
        record is read, then the sealed blob is kept with it. **Place**: exactly those bytes
        are offered to the validators, however often that takes, so a round that failed half
        way is completed and never contradicted. Erasure can interrupt at any point: what it
        revokes stays revoked.
        """
        if self.blob_rule is None:
            return None
        self.registrar.revoke_pending()
        interval = self.registrar.replica_next()
        if interval is None:
            return None
        row = self.registrar.replica(interval["epoch"])
        if row is None or row["digest"] is None:
            row = self.seal_replica(interval, row)
            if row is None:
                after = self.registrar.replica(interval["epoch"])
                return "waiting" if after is None or after["state"] == "sealed" else "skipped"
        return self.place_replica(row)

    def skip_replica(self, interval, reason=None):
        """No replica for this interval. The reason, if any, is reported; nothing else waits for it."""
        if self.registrar.replica(interval["epoch"]) is None:
            self.registrar.replica_put(interval, state="skipped", expires_ms=clock_ms())
        else:
            self.registrar.replica_drop(interval["epoch"])
        self.replica_error = reason

    def patient(self, epoch, reason):
        """Whether to try this replica again. Records the reason; pauses grow up to a minute."""
        now = time.monotonic()
        first, _, tries = self.replica_tries.get(epoch, (now, now, 0))
        self.replica_tries[epoch] = (first, now + min(60, 2**tries - 1), tries + 1)
        self.replica_error = reason
        return now - first < self.replica_patience_s

    def waiting(self, epoch):
        return time.monotonic() < self.replica_tries.get(epoch, (0, 0, 0))[1]

    def seal_replica(self, interval, row):
        epoch, rule = interval["epoch"], self.blob_rule
        if self.waiting(epoch):
            return None
        try:
            entries, deadline = self.registrar.replica_entries(interval)
        except VaultError as error:
            # A store that fails now may answer later. One record that stays unreadable must
            # not hold up the replicas of every later interval for good.
            if not self.patient(epoch, "replica_record_unreadable:" + str(error)):
                self.skip_replica(interval, "replica_record_unreadable")
            return None
        if not entries:
            if self.cadence_s is None:
                # Every record of the interval expired or was erased, or it never held any.
                return self.skip_replica(interval)
            # On a fixed cadence an empty interval gets a replica like any other, so the
            # ledger does not show which intervals held work.
            deadline = self.clock() + self.registrar.retention_s
        now_ms = clock_ms()
        key_group, blob_group = self.registrar.replica_groups(epoch)
        if row is None:
            item = self.vault.put(
                "replica_key",
                os.urandom(replica.KEY),
                group=key_group,
                aad={"stream": self.org, "epoch": epoch},
                source_deadline=deadline,
                idempotency_key=idempotency("replica-key", self.org, str(epoch)),
            )
            # Never later than the earliest record and never past the ledger's bound, rounded
            # down so that the expiry does not date the interval's first event to the second.
            bucket = max(EXPIRY_BUCKET_MS, int((self.cadence_s or 0) * 1000))
            bucket = min(bucket, max(1, rule["retention_ms"] // 24))  # a short retention keeps a step
            expires_ms = min(item.deadline * 1000, now_ms + rule["retention_ms"])
            if self.cadence_s is not None:
                # On a cadence the expiry follows from the time of sealing alone, two periods
                # early, so that it is the same for an interval with and without work. Only an
                # interval whose oldest record is older than that falls back to its own deadline.
                expires_ms = min(expires_ms, now_ms + rule["retention_ms"] - 2 * bucket)
            expires_ms = expires_ms // bucket * bucket
            # Room for the time between sealing a replica and the block that commits to it.
            margin = min(EXPIRY_MARGIN_MS, rule["min_lifetime_ms"])
            short = expires_ms < now_ms + rule["min_lifetime_ms"] + margin
            if item.state != "retained" or short:
                self.registrar.replica_forget(epoch, reason="replica_dropped")
                # Said aloud when the chain's own rule leaves no room, so that a retention
                # and minimum lifetime that cannot be met do not pass for an empty interval.
                reason = "replica_lifetime_too_short" if item.state == "retained" else None
                return self.skip_replica(interval, reason)
            self.registrar.replica_put(interval, state="sealed", key_item=item.item_id, expires_ms=expires_ms)
            # The records that go into the replica are read now, when an erasure can find and
            # revoke it.
            try:
                entries, _ = self.registrar.replica_entries(interval)
            except VaultError:
                return None  # the row is sealed without bytes; the next pass seals again
            row = self.registrar.replica(epoch)
        try:
            key = self.vault.get(row["key_item"], purpose="replication")
            blob = replica.seal(
                key, entries, chain=self.ledger.chain, stream=self.org, epoch=epoch, size=rule["size"],
                expires_ms=row["expires_ms"],
            )  # fmt: skip
        except replica.ReplicaError as error:
            # The records of this interval do not fit the chain's one replica size.
            return self.skip_replica(interval, str(error))
        except (VaultError, TypeError):
            return self.skip_replica(interval)  # revoked in the meantime
        kept = self.vault.put(
            "replica_blob",
            blob,
            group=blob_group,
            aad={"stream": self.org, "epoch": epoch},
            source_deadline=row["expires_ms"] // 1000,
            idempotency_key=idempotency("replica-blob", self.org, str(epoch), replica.digest(blob)),
        )
        if kept.state != "retained" or not self.registrar.replica_seal(
            epoch, replica.digest(blob), kept.item_id
        ):
            # Not kept, or revoked while it was sealed: no copy of these bytes stays behind.
            self.registrar.replica_forget(epoch, reason="replica_dropped", key=False)
            if (self.registrar.replica(epoch) or {}).get("state") == "sealed":
                self.registrar.replica_drop(epoch)
            return None
        self.replica_tries.pop(epoch, None)
        return self.registrar.replica(epoch)

    def place_replica(self, row):
        epoch, digest_ = row["epoch"], row["digest"]
        interval = {"epoch": epoch}
        if self.waiting(epoch):
            return "sealed"
        decided = self.decided(row)
        if decided is not None:
            return decided
        try:
            blob = self.vault.get(row["blob_item"], purpose="replication")
        except (VaultError, TypeError):
            self.skip_replica(interval)
            return "skipped"
        # Last look before the bytes leave: an erasure that landed since the seal has revoked the row.
        self.registrar.revoke_pending()
        if (self.registrar.replica(epoch) or {}).get("state") != "sealed":
            return "revoked"
        payload = {"stream": self.org, "epoch": epoch, "digest": digest_, "size": len(blob),
                   "expires_ms": row["expires_ms"]}  # fmt: skip
        try:
            self.ledger.send(f"registrar-{self.org}", "blob", payload, sidecars={digest_: blob})
        except MarketRejected as error:
            # Whatever went wrong, the block may have been certified. The ledger decides.
            decided = self.decided(row)
            if decided is not None:
                return decided
            if str(error) in RETRY_REPLICA and self.patient(epoch, str(error)):
                # Not enough validators took the blob. The same bytes are offered again.
                return "sealed"
            self.skip_replica(
                interval, str(error) if str(error) not in RETRY_REPLICA else "replica_not_placed"
            )
            return "skipped"
        return self.placed(row)

    def decided(self, row):
        """What the ledger already settled about this replica, or None while it is still open.

        Once the stream's replica cursor has passed the interval, these bytes are either the
        committed ones, and then validators hold them, or they never will be. A validator
        that cannot be asked settles nothing.
        """
        epoch = row["epoch"]
        if self.ledger.state()["streams"][self.org]["blob_epoch"] <= epoch:
            return None
        held, failed = self.ledger.asked(row["digest"])
        if held:
            return self.placed(row)
        if failed:
            self.replica_error = "validator_unavailable"
            return "sealed"
        self.skip_replica({"epoch": epoch}, "replica_not_committed")
        return "skipped"

    def placed(self, row):
        """The validators hold the bytes. The copies kept for placing are not needed any more."""
        self.replica_error = None
        self.replica_tries.pop(row["epoch"], None)
        self.registrar.replica_forget(row["epoch"], reason="replica_placed", key=False)
        return "replicated" if self.registrar.replica_update(row["epoch"], state="replicated") else "revoked"

    def recover(self, epoch):
        """Read an interval's records back from a validator's copy.

        Works while the replica key exists and the registrar's journal knows the replica.
        Afterwards the copies at the validators are unreadable, and at their expiry they are gone.
        """
        try:
            self.registrar.revoke_pending()
        except VaultError:
            raise AuditError("replica_unavailable_or_expired") from None
        row = self.registrar.replica(epoch)
        if row is None or row["state"] != "replicated" or row["key_item"] is None:
            raise AuditError("replica_unavailable_or_expired")
        try:
            key = self.vault.get(row["key_item"], purpose="replica_recovery")
            blob = self.ledger.sidecar(row["digest"])
        except (VaultError, MarketRejected):
            raise AuditError("replica_unavailable_or_expired") from None
        if replica.digest(blob) != row["digest"]:
            raise AuditError("replica_digest_mismatch")
        try:
            entries = replica.unseal(
                key, blob, chain=self.ledger.chain, stream=self.org, epoch=epoch, size=len(blob),
                expires_ms=row["expires_ms"],
            )  # fmt: skip
        except replica.ReplicaError as error:
            raise AuditError(str(error)) from None
        return [(sequence, *records.unseal(sealed)) for sequence, sealed in entries]

    def replica_status(self, epoch):
        """Public facts of one replica plus how many validators hold it. No record data."""
        row = self.registrar.replica(epoch)
        if row is None:
            return None
        held = self.ledger.holders(row["digest"]) if row["digest"] else 0
        return {
            "epoch": epoch,
            "state": row["state"],
            "digest": row["digest"],
            "expires_ms": row["expires_ms"],
            "size": self.blob_rule["size"] if self.blob_rule else None,
            "validators_holding": held,
        }

    def step(self, *, close=False):
        """Advance the current interval by one stage. Returns the stage reached, or None."""
        interval = self.registrar.current()
        if interval is None or interval["state"] == FINAL:
            closed = self.registrar.close(force=close, auto=self.cadence_s is None)
            return "closed" if closed is not None else None
        state = interval["state"]
        if state == "closed":
            return self.attest(interval)
        if state in ("registered", "proving"):
            return self.prove(interval)
        if state == "proved":
            return self.submit(interval)
        raise AuditError("unknown_interval_state")

    def tick(self, *, close=False, budget=16):
        """One bounded pass over every stage. Safe to repeat and to interrupt."""
        delivered, stages, recloses = {}, [], 0
        try:
            # First of all: an erasure whose replica keys could not be destroyed at once.
            self.registrar.revoke_pending()
            delivered = self.deliver()
            self.registrar.sweep_abandoned()
            self.retain()
            governed = self.ledger.state()["policy_roots"].get(self.policy_key)
            self.policy_current = governed == str(self.policy_root)
            # After a tariff change, everything registered so far is closed at once, so it can
            # still be attested under the tariff it was normalized with, inside the grace window.
            if self.cadence_s is not None and time.monotonic() >= self.next_close:
                self.next_close = time.monotonic() + self.cadence_s
                close = True
            close = close or (not self.policy_current and self.registrar.status()["unproven_events"] > 0)
            self.last_error = None
            for _ in range(budget):
                stage = self.step(close=close)
                if stage is None:
                    break
                stages.append(stage)
                close = False
                if stage == "rejected":
                    # The ledger refused the statement. Do not spin: report and retry next tick.
                    self.last_error = self.registrar.current()["error"]
                    break
                recloses += stage == "reclosed"
                if recloses > 1:
                    # One re-attestation per pass. A witness that keeps changing is reported,
                    # not answered with a stream of on-chain revisions.
                    self.last_error = "witness_unstable"
                    break
            if self.blob_rule is not None and self.last_error is None:
                # At most one replica per pass, after the proofs: replication never delays them.
                outcome = self.replicate()
                if outcome is not None:
                    stages.append("replica_" + outcome)
                self.passes += 1
                if self.passes % REPAIR_EVERY == 0:
                    # A validator that was away when a replica was placed gets it from its peers.
                    self.ledger.repair()
        except (ValueError, sqlite3.Error, OSError) as error:
            # Stable codes only. The next tick resumes from durable state.
            known = (AuditError, ProverError, MarketRejected, VaultError, fh.FieldError, RecordError)
            self.last_error = str(error) if isinstance(error, known) else type(error).__name__
        self.refresh_gate()
        return {"delivered": delivered, "stages": stages, "error": self.last_error}

    def run(self, stop, *, interval_s=1.0):
        """Drive the pipeline until ``stop`` is set. This is the scheduler a deployment runs.

        Expiry on read never depends on it, but physical deletion, proving and the health
        gate do. The loop survives any failure of a single pass and reports it; if it stops
        refreshing the gate, the gateway starts refusing work after ``gate_ttl_s``.
        """
        while not stop.is_set():
            try:
                self.tick()
            except Exception as error:  # noqa: BLE001 - the scheduler must outlive one bad pass
                self.last_error = "pipeline_pass_failed:" + type(error).__name__
            stop.wait(interval_s)

    def pending(self):
        """Work that still has to reach a finalized transition."""
        interval = self.registrar.current()
        backlog = self.sink.backlog(self.org)
        return bool(
            backlog["outbox"]
            or self.registrar.status()["unproven_events"]
            or (interval is not None and interval["state"] != FINAL)
        )

    def drain(self, *, limit=64):
        """Run until every registered event is finalized. Used by demonstrations and tests."""
        result = self.tick(close=False)
        for _ in range(limit):
            if result["error"] is not None or not self.pending():
                break
            result = self.tick(close=True)
        return result

    # --- disclosure --------------------------------------------------------------
    def disclose(self):
        """Publish cumulative totals when the cohort policy allows it. Returns the epoch or None."""
        state = self.ledger.state()
        stream = state["streams"][self.org]
        opening = self.registrar.opening()
        if stream["epoch"] == 0 or stream["source"] is not None or opening["batches"] != stream["epoch"]:
            return None
        last = stream["disclosure"]
        previous = [int(value) for value in last["totals"]] if last else [0] * len(fh.TOTALS)
        if not cohort_allows(opening["totals"], previous, state["min_cohort"]):
            # Small cohorts stay protected: the totals remain committed, not published.
            return None
        epoch = stream["epoch"] - 1
        self.ledger.send(
            f"auditor-{self.org}",
            "disclose",
            {"stream": self.org, "epoch": epoch,
             "opening": {"next_seq": str(opening["next_seq"]), "batches": str(opening["batches"]),
                         "totals": [str(value) for value in opening["totals"]],
                         "blinding": str(opening["blinding"])}},
        )  # fmt: skip
        return epoch

    def status(self):
        refreshed, reason = self.gate
        interval = self.registrar.current()
        return {
            **self.registrar.status(),
            "current_interval": None
            if interval is None
            else {
                key: interval[key] for key in ("epoch", "revision", "gap", "count", "state", "tries", "error")
            },
            "vault": self.vault.health(),
            "last_purge": self.last_purge,
            "intake": {"accepting": self.unavailable() is None, "reason": self.unavailable()},
            "backlog": self.sink.backlog(self.org),
            "last_error": self.last_error,
            "replica_error": self.replica_error,
        }
