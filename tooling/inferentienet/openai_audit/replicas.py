"""Publish the full encrypted MVIA evidence of finalized audit intervals."""

from __future__ import annotations

import json
import secrets

from ..confidential_audit import records, replica
from ..confidential_audit.journal import FINAL, AuditError, idempotency
from ..confidential_audit.outbox import SALT
from ..confidential_audit.vault import Unavailable
from ..onchain_market.chain import clock_ms
from ..onchain_market.protocol import MarketRejected
from .audit import content_commitment, hash_blob, verify_receipt

PARTS = ("record", "request", "result", "receipt")


def blob_ledger(rows, retention_ms=30 * 24 * 3600 * 1000):
    if rows != 8:
        raise ValueError("full_content_replicas_require_eight_row_circuit")
    return {"size": 1 << 20, "retention_ms": retention_ms}


class BlobPublisher:
    def __init__(self, gateway):
        self.gateway, self.audit, self.org = gateway, gateway.audit, gateway.org
        self.sink, self.vault = gateway.sink, self.audit.vault
        self.registrar, self.ledger = self.audit.registrar, self.audit.pipeline.ledger
        if self.registrar.replicating:
            # The pipeline already publishes this chain's replicas. Two publishers would race
            # for the same intervals with different contents.
            raise AuditError("replica_publisher_conflict")
        self.rule = self.ledger.network.genesis["blob_ledger"]
        if self.rule["size"] != blob_ledger(self.registrar.rows)["size"]:
            raise AuditError("invalid_mvia_replica_size")
        # Leave room for the native and MVIA receipts, output frames, tags and replica framing.
        self.sink.replica_request_limit = 96 << 10
        with self.registrar.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mvia_replicas (
                epoch INTEGER PRIMARY KEY, first_seq INTEGER NOT NULL, last_seq INTEGER NOT NULL,
                expires_ms INTEGER, digest TEXT, key_item TEXT, ciphertext_item TEXT, state TEXT NOT NULL
            )""")
        self.registrar.revoke_replica = self.revoke
        self.status = {"state": "awaiting_batch"}

    def interval(self, epoch):
        with self.registrar.tx() as db:
            row = db.execute(
                "SELECT epoch,first_seq,gap,count,deadline FROM intervals WHERE epoch=? AND state=?",
                (epoch, FINAL),
            ).fetchone()
        return (
            dict(zip(("epoch", "first_seq", "gap", "count", "deadline"), row, strict=True)) if row else None
        )

    def locator(self, epoch):
        with self.registrar.tx() as db:
            result = db.execute("SELECT * FROM mvia_replicas WHERE epoch=?", (epoch,))
            row = result.fetchone()
        return dict(zip((column[0] for column in result.description), row, strict=True)) if row else None

    def group(self, epoch):
        return idempotency("mvia-replica", self.org, str(epoch))

    def revoke(self, sequence):
        with self.registrar.replica_lock:
            with self.registrar.tx() as db:
                epochs = db.execute(
                    "SELECT epoch FROM mvia_replicas WHERE first_seq<=? AND last_seq>=? AND state!='revoked'",
                    (sequence, sequence),
                ).fetchall()
            for (epoch,) in epochs:
                self.vault.request_erasure(group=self.group(epoch))
                with self.registrar.tx() as db:
                    db.execute("UPDATE mvia_replicas SET state='revoked' WHERE epoch=?", (epoch,))

    def next_epoch(self, chain):
        # Retain staged entries even if the commit acknowledgement did not arrive.
        with self.registrar.tx() as db:
            row = db.execute(
                "SELECT epoch FROM mvia_replicas WHERE state='staged' ORDER BY epoch LIMIT 1"
            ).fetchone()
            if row is None:
                row = db.execute(
                    "SELECT i.epoch FROM intervals i LEFT JOIN mvia_replicas r ON r.epoch=i.epoch "
                    "WHERE i.state=? AND i.count>0 AND i.epoch>=? AND r.epoch IS NULL "
                    "ORDER BY i.epoch LIMIT 1",
                    (FINAL, chain["blob_epoch"]),
                ).fetchone()
        return row[0] if row else None

    def evidence(self, interval):
        rows = self.registrar.rows_of(interval)
        if len(rows) != interval["count"] or any(not item for _, _, item, _ in rows):
            raise Unavailable("replica_evidence_unavailable")
        entries = []
        for sequence, _, journal_item, attempt in rows:
            job = self.sink.lookup(self.org, attempt)
            if job is None:
                raise Unavailable("replica_evidence_unavailable")
            # A crash can leave final signed receipt generation until recovery.
            wire = self.sink.finalize(job, self.gateway.runtime).encode("ascii")
            request = self.vault.get(job["request"], purpose="replication")
            result = self.vault.get(job["result"], purpose="replication") if job["result"] else None
            record = self.vault.get(journal_item, purpose="replication")
            parts = (record, request, result, wire)
            entries.extend(
                (sequence * len(PARTS) + slot, data) for slot, data in enumerate(parts) if data is not None
            )
        return entries

    def stage(self, interval):
        epoch, first = interval["epoch"], interval["first_seq"]
        last = first + interval["gap"] + interval["count"] - 1
        group = self.group(epoch)
        # A prior death before indexing may leave a private stage that was never sent.
        self.vault.request_erasure(group=group)
        deadline = min(interval["deadline"] or 0, (clock_ms() + self.rule["retention_ms"]) // 1000)
        try:
            if interval["gap"] or deadline <= self.registrar.clock():
                raise Unavailable("replica_evidence_unavailable")
            entries = self.evidence(interval)
            key = secrets.token_bytes(replica.KEY)
            key_item = self.vault.put("replica_key", key, group=group, source_deadline=deadline)
            if key_item.state != "retained":
                raise Unavailable("replica_key_unavailable")
            expiration = key_item.deadline * 1000
            blob = replica.seal(
                key,
                entries,
                chain=self.ledger.chain,
                stream=self.org,
                epoch=epoch,
                size=self.rule["size"],
                expires_ms=expiration,
            )
            staged = self.vault.put("replica_blob", blob, group=group, source_deadline=key_item.deadline)
            if staged.state != "retained":
                raise Unavailable("replica_ciphertext_unavailable")
            row = (
                epoch,
                first,
                last,
                expiration,
                replica.digest(blob),
                key_item.item_id,
                staged.item_id,
                "staged",
            )
        except (Unavailable, replica.ReplicaError):
            self.vault.request_erasure(group=group)
            row = (epoch, first, last, deadline * 1000, None, None, None, "unavailable")
        with self.registrar.tx() as db:
            db.execute("INSERT INTO mvia_replicas VALUES (?,?,?,?,?,?,?,?)", row)
        return self.locator(epoch)

    def sync(self):
        with self.registrar.replica_lock, self.ledger.lock:
            chain = self.ledger.state()["streams"][self.org]
            epoch = self.next_epoch(chain)
            if epoch is None:
                self.ledger.network.repair_sidecars()
                if "digest" in self.status:
                    row = self.locator(self.status["epoch"])
                    self.status = self.replica_status(row)
                return None
            row = self.locator(epoch) or self.stage(self.interval(epoch))
            if row["state"] != "staged":
                self.status = {"state": row["state"], "epoch": epoch}
                return None
            if epoch >= chain["blob_epoch"]:
                if clock_ms() >= row["expires_ms"] or self.registrar.clock() * 1000 >= row["expires_ms"]:
                    self.revoke(row["first_seq"])
                    self.status = {"state": "expired", "epoch": epoch}
                    return None
                blob = self.vault.get(row["ciphertext_item"], purpose="replication")
                digest_ = row["digest"]
                payload = {
                    "stream": self.org,
                    "epoch": epoch,
                    "digest": digest_,
                    "size": len(blob),
                    "expires_ms": row["expires_ms"],
                }
                self.ledger.send(f"registrar-{self.org}", "blob", payload, sidecars={digest_: blob})
            self.confirm_commit(row)
            self.status = self.replica_status(row)
            return self.status

    def confirm_commit(self, row):
        network = self.ledger.network
        node = network.synchronize()
        found = any(
            tx["kind"] == "blob"
            and tx["payload"]
            == {
                "stream": self.org,
                "epoch": row["epoch"],
                "digest": row["digest"],
                "size": self.rule["size"],
                "expires_ms": row["expires_ms"],
            }
            for record in network.call(node, "history", 0)
            for tx in record["block"]["transactions"]
        )
        if not found:
            raise AuditError("replica_commit_missing")
        self.vault.request_erasure(item_ids=[row["ciphertext_item"]])
        with self.registrar.tx() as db:
            db.execute(
                "UPDATE mvia_replicas SET state='replicated', ciphertext_item=NULL WHERE epoch=?",
                (row["epoch"],),
            )

    def replica_status(self, row):
        expires_ms = row["expires_ms"]
        expired = max(clock_ms(), self.registrar.clock() * 1000) >= expires_ms
        network = self.ledger.network
        holders, reachable, pending = 0, 0, False
        for node in network.nodes:
            try:
                holders += network.call(node, "sidecar_held", row["digest"])
                if expired:
                    status = network.call(node, "sidecar_status")
                    pending |= status["checkpoint_pending"] or bool(status["expired_pending"])
                reachable += 1
            except MarketRejected:
                continue
        state = row["state"]
        if expired:
            state = (
                "prune_pending" if pending or reachable < len(network.genesis["validators"]) else "expired"
            )
            if row["key_item"]:
                self.vault.request_erasure(group=self.group(row["epoch"]))
                with self.registrar.tx() as db:
                    db.execute(
                        "UPDATE mvia_replicas SET state='expired', key_item=NULL, ciphertext_item=NULL "
                        "WHERE epoch=?",
                        (row["epoch"],),
                    )
        return {
            "state": state,
            "epoch": row["epoch"],
            "digest": row["digest"],
            "expires_ms": expires_ms,
            "validators_holding": holders,
            "validators_reachable": reachable,
        }

    def recover(self, epoch):
        with self.registrar.replica_lock, self.ledger.lock:
            row = self.locator(epoch)
            if not row or row["state"] != "replicated":
                raise Unavailable("replica_unavailable_or_expired")
            key = self.vault.get(row["key_item"], purpose="replica_recovery")
            network = self.ledger.network
            for node in network.nodes:
                try:
                    blob = network.call(node, "sidecar", row["digest"])
                    break
                except MarketRejected:
                    continue
            else:
                raise Unavailable("replica_unavailable_or_expired")
            if replica.digest(blob) != row["digest"]:
                raise AuditError("replica_digest_mismatch")
            entries = replica.unseal(
                key,
                blob,
                chain=self.ledger.chain,
                stream=self.org,
                epoch=epoch,
                size=self.rule["size"],
                expires_ms=row["expires_ms"],
            )
            return self.verify_entries(epoch, entries)

    def verify_entries(self, epoch, entries):
        grouped = {}
        for tag, data in entries:
            sequence, slot = divmod(tag, len(PARTS))
            row = grouped.setdefault(sequence, {})
            if PARTS[slot] in row:
                raise AuditError("duplicate_replica_part")
            row[PARTS[slot]] = data
        expected = self.registrar.rows_of(self.interval(epoch))
        if set(grouped) != {sequence for sequence, *_ in expected}:
            raise AuditError("replica_interval_mismatch")
        checks = []
        for sequence, leaf, _, _ in expected:
            parts = grouped[sequence]
            record, blinding = records.unseal(parts["record"])
            projection = records.circuit_record(
                record, self.registrar.codes, self.registrar.curve, self.registrar.domain, blinding
            )
            actual_leaf = self.registrar.field.leaf(self.registrar.domain, projection, sequence)
            public = self.gateway.runtime.signer.public_key
            receipt = verify_receipt(parts["receipt"], public, self.sink.registry.network)
            result = parts.get("result")
            commitment = content_commitment(
                hash_blob(parts["request"]), hash_blob(result) if result else None
            )
            if (
                str(actual_leaf) != leaf
                or commitment != receipt["commitment"]
                or (record["content_manifest"] is None or commitment != record["content_manifest"].hex())
            ):
                raise AuditError("replica_evidence_mismatch")
            checks.append(
                {
                    "request": json.loads(parts["request"][SALT:]),
                    "result": json.loads(result[SALT:]) if result else None,
                    "receipt": receipt,
                }
            )
        return checks
