"""Mandatory capture at the existing secure runtime's transactional audit seam."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from contextvars import ContextVar

from ..confidential_audit.journal import idempotency
from ..confidential_audit.outbox import SALT, AuditSink, content_manifest, metering
from ..confidential_audit.profile import TARIFF_VERSION
from ..post_quantum.signing import Rejected, verify_signature
from .protocol import completion, frames, pack

CURRENT = ContextVar("openai_audited_work", default=None)
PURPOSE = "mandatory_inference"
PROFILE = "nedcompute-mvia-receipt-v1"
AUDIENCE = "nedcompute/mvia/"


def salted(value):
    return secrets.token_bytes(SALT) + pack(value)


def hash_blob(raw):
    return hashlib.sha256(raw).hexdigest()


def content_commitment(input_hash, output_hash):
    return content_manifest(PURPOSE, input_hash, output_hash).hex()


def verify_receipt(wire, public_key, network):
    signed = verify_signature(
        wire,
        public_key,
        expected_kind="inference_receipt",
        expected_issuer=public_key.organisation,
        expected_audience=AUDIENCE + network,
    )
    payload = signed["payload"]
    if (
        payload.get("schema") != PROFILE
        or payload.get("receipt_id") != signed["message_id"]
        or payload.get("organisation_id") != signed["issuer"]
    ):
        raise Rejected("invalid_mvia_receipt")
    return payload


class MandatorySink(AuditSink):
    discard_receiver_payloads = True
    replica_request_limit = None

    def __init__(self, registry, intakes):
        super().__init__(registry, intakes)
        self.finalization_lock = threading.Lock()
        self.credit_escrow = {}
        with registry._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mvia_jobs (
                org TEXT NOT NULL, attempt TEXT NOT NULL, replay TEXT, grp TEXT NOT NULL,
                request TEXT NOT NULL, result TEXT, result_hash TEXT, signed TEXT, state TEXT NOT NULL,
                owner_tag TEXT NOT NULL, scope_tag TEXT NOT NULL, classification TEXT NOT NULL,
                observed INTEGER NOT NULL, deadline INTEGER NOT NULL,
                PRIMARY KEY (org, attempt), UNIQUE (org, replay))""")

    def stage_request(self, origin, parsed):
        intake = self.intakes.get(origin)
        current = CURRENT.get()
        if intake is None or current is None or current[0].request_id != parsed[-1]:
            raise Rejected("mandatory_audit_context_required")
        work, _ = current
        reason = intake.unavailable() if intake.unavailable else "audit_health_unknown"
        if reason:
            intake.refuse(reason)
        group = secrets.token_hex(16)
        with self.registry._transaction() as db:
            db.execute("INSERT INTO audit_staged VALUES (?,?,?)", (group, origin, intake.clock()))
        escrow = self.credit_escrow.get(origin)
        reservation = escrow.ceiling(parsed) if escrow else None
        raw = salted(
            {
                **({"credit_reservation": reservation} if escrow else {}),
                "original_request": work.original,
                "original_json": work.original_json,
                "effective_messages": parsed[3],
                "effective_max_tokens": parsed[5],
                "effective_task": work.task,
                "routing_policy_version": work.policy_version,
                "transformations": ["developer_to_system"]
                if any(message["role"] == "developer" for message in work.original["messages"])
                else [],
                "context": work.context,
            }
        )
        if self.replica_request_limit is not None and len(raw) > self.replica_request_limit:
            raise Rejected("replica_request_too_large")
        item = intake.vault.put(
            "content", raw, group=group, aad={"part": "request"}, retention_s=work.retention_s
        )
        if item.state != "retained":
            intake.refuse("input_not_retained")
        return {
            "group": group,
            "credit_reservation": reservation,
            "content": {
                "purpose": PURPOSE,
                "request": item.item_id,
                "request_sha256": hash_blob(raw),
                "first_persisted_at": item.first_persisted_at,
                "deadline": item.deadline,
                "derived_record_deadline": item.deadline,
            },
        }

    def intent(self, db, origin, job, attempt, workload, staged):
        current = CURRENT.get()
        if origin not in self.intakes or not staged or current is None or current[0].request_id != attempt:
            raise Rejected("mandatory_audit_intent_required")
        content = staged["content"]
        work, replay = current
        try:
            db.execute(
                """INSERT INTO mvia_jobs
                (org, attempt, replay, grp, request, state, observed, deadline,
                 owner_tag, scope_tag, classification)
                VALUES (?,?,?,?,?,'pending',?,?,?,?,?)""",
                (
                    origin,
                    attempt,
                    replay,
                    staged["group"],
                    content["request"],
                    content["first_persisted_at"],
                    content["deadline"],
                    work.owner_tag,
                    work.scope_tag,
                    workload[0],
                ),
            )
        except sqlite3.IntegrityError:
            raise Rejected("duplicate_job_or_attempt") from None
        escrow = self.credit_escrow.get(origin)
        if escrow:
            escrow.reserve(db, attempt, staged["credit_reservation"], content["deadline"])
        super().intent(db, origin, job, attempt, workload, staged)

    def stage_result(self, binding, data):
        org, attempt = binding["origin"], binding["attempt"]
        current = CURRENT.get()
        row = self.lookup(org, attempt)
        if not current or current[0].request_id != attempt or not row or row["state"] != "pending":
            raise Rejected("mandatory_output_context_required")
        work, _ = current
        response = completion(data)
        raw = salted(
            {
                "provider_response": data,
                "effective_model": binding["model"],
                "provider": binding["site"],
                "provider_organisation": binding["executor"],
                "response": response,
                "sse": frames(response, work.include_usage) if work.stream else [],
                "terminated_sse": work.stream,  # planned framing; no claim that the client received it
            }
        )
        intake = self.intakes[org]
        item = intake.vault.put(
            "mvia_result",
            raw,
            group=row["grp"],
            aad={"part": "result"},
            first_persisted_at=row["observed"],
            source_deadline=row["deadline"],
        )
        if item.state != "retained":
            intake.refuse("output_not_retained")
        # Bind the observed output before accepting the native attestation. If the
        # process dies between the encrypted write and this update, recover() uses
        # the distinct object kind to restore the missing reference.
        content = {"result": item.item_id, "result_sha256": hash_blob(raw)}
        with self.registry._transaction() as db:
            db.execute(
                "UPDATE mvia_jobs SET result=?,result_hash=? WHERE org=? AND attempt=? AND state='pending'",
                (content["result"], content["result_sha256"], org, attempt),
            )
        return {"metering": metering(data), "content": content}

    def receipt(self, db, payload, leaf, accepted_at, staged):
        if not staged or not staged["content"]:
            raise Rejected("audit_result_required")
        updated = db.execute(
            "UPDATE mvia_jobs SET state='completed',observed=? "
            "WHERE org=? AND attempt=? AND state='pending' AND result=? AND result_hash=?",
            (
                accepted_at,
                payload["origin"],
                payload["attempt"],
                staged["content"]["result"],
                staged["content"]["result_sha256"],
            ),
        ).rowcount
        if updated != 1:
            raise Rejected("mvia_intent_required")
        escrow = self.credit_escrow.get(payload["origin"])
        if escrow:
            escrow.complete(db, payload, staged["metering"])
        super().receipt(db, payload, leaf, accepted_at, staged)

    def outcome(self, db, origin, attempt, state, routing=None):
        db.execute(
            "UPDATE mvia_jobs SET state=?,observed=? WHERE org=? AND attempt=? AND state='pending'",
            (state, self.intakes[origin].clock(), origin, attempt),
        )
        content = db.execute(
            "SELECT result,result_hash FROM mvia_jobs WHERE org=? AND attempt=? AND result IS NOT NULL",
            (origin, attempt),
        ).fetchone()
        escrow = self.credit_escrow.get(origin)
        if escrow:
            escrow.outcome(db, attempt, state)
        super().outcome(
            db,
            origin,
            attempt,
            state,
            routing,
            content={"result": content[0], "result_sha256": content[1]} if content else None,
        )

    def lookup(self, org, key, *, replay=False):
        column = "replay" if replay else "attempt"
        with self.registry._transaction() as db:
            row = db.execute(
                f"SELECT * FROM mvia_jobs WHERE org=? AND {column}=? AND deadline>?",
                (org, key, self.intakes[org].clock()),
            )
            data = row.fetchone()
            return dict(zip((field[0] for field in row.description), data, strict=True)) if data else None

    def recover(self, org):
        """Start under the existing exclusive runtime lock. Never redispatch an interrupted job."""
        clock = self.intakes[org].clock
        with self.registry._transaction() as db:
            attempts = db.execute(
                "SELECT attempt FROM mvia_jobs WHERE org=? AND state='pending' AND deadline>?",
                (org, clock()),
            ).fetchall()
        for (attempt,) in attempts:
            row = self.lookup(org, attempt)
            if row:
                self.interrupted(row)
        return len(attempts)

    def interrupted(self, row):
        org, attempt = row["org"], row["attempt"]
        vault = self.intakes[org].vault
        observed = None
        if row["result"] is None:
            for item in vault.items(row["grp"]):
                if item.kind == "mvia_result" and item.state == "retained":
                    observed = (item.item_id, hash_blob(vault.get(item.item_id, purpose="recovery")))
                    break
        with self.registry._transaction() as db:
            if observed:
                db.execute(
                    "UPDATE mvia_jobs SET result=?,result_hash=? "
                    "WHERE org=? AND attempt=? AND state='pending'",
                    (*observed, org, attempt),
                )
            self.outcome(db, org, attempt, "unknown")

    def prune(self, org):
        escrow = self.credit_escrow.get(org)
        if escrow:
            escrow.prune(self.intakes[org].clock())
        with self.registry._transaction() as db:
            db.execute("PRAGMA secure_delete=ON")
            return db.execute(
                "DELETE FROM mvia_jobs WHERE org=? AND deadline<=?",
                (org, self.intakes[org].clock()),
            ).rowcount

    def open(self, row, kind):
        key = row[kind]
        if key is None:
            return None, None
        raw = self.intakes[row["org"]].vault.get(key, purpose="mandatory_audit")
        return json.loads(raw[SALT:]), hash_blob(raw)

    def finalize(self, row, gateway, *, route=None):
        with self.finalization_lock:
            latest = self.lookup(row["org"], row["attempt"])
            if not latest or latest["state"] == "pending":
                raise Rejected("audit_outcome_not_recorded")
            return self._finalize(latest, gateway, route)

    def _finalize(self, row, gateway, route):
        vault = self.intakes[row["org"]].vault
        if row["signed"]:
            return vault.get(row["signed"], purpose="receipt_lookup").decode("ascii")

        source, input_hash = self.open(row, "request")
        result, output_hash = self.open(row, "result")
        native = result["provider_response"] if result and row["state"] == "completed" else {}
        usage = metering(native)
        context = source["context"]
        escrow = self.credit_escrow.get(row["org"])
        estimate = (
            escrow.charge(context["priority"], result["provider"], result["effective_model"], usage)
            if escrow and result
            else None
        )
        payload = {
            "schema": PROFILE,
            "receipt_id": "rec_" + row["attempt"],
            "attempt_id": row["attempt"],
            **context,
            "requested_model": source["original_request"]["model"],
            "selected_model": result["effective_model"] if result else None,
            "model_version": None,
            "compute_provider": result["provider"] if result else None,
            "execution_location": result["provider"] if result else None,  # logical catalogue site
            "policy_version": source["routing_policy_version"],
            "routing": route or {},
            "request_timestamp": vault.info(row["request"]).first_persisted_at,
            "completion_timestamp": row["observed"],
            "queue_latency_ms": native.get("receiver_timing", {}).get("queue_latency_ms"),
            "inference_latency_ms": native.get("receiver_timing", {}).get("inference_latency_ms"),
            "latency_source": "receiver_clock" if "receiver_timing" in native else "unavailable",
            "usage": {
                "input_tokens": usage.get("in"),
                "output_tokens": usage.get("out"),
                "provenance": usage["source"],
            },
            "credits_reserved": source.get("credit_reservation"),
            "credits_consumed": estimate,
            "tariff": TARIFF_VERSION if escrow else None,
            "settlement_amount": None,
            "status": row["state"],
            "blob_reference": row["grp"],
            "commitment": content_commitment(input_hash, output_hash),
            "encryption_profile": "AES-256-GCM-SIV",
            "key_reference": "vault-item/" + row["request"],
            "retention_expiry": row["deadline"],
            "provider_attestation": (
                "native_hybrid_mock_receipt_accepted" if row["state"] == "completed" else "unavailable"
            ),
        }
        now = int(time.time())
        wire = gateway.signer.sign(
            kind="inference_receipt",
            audience=AUDIENCE + self.registry.network,
            message_id=payload["receipt_id"],
            sequence=0,
            issued_at=now,
            expires_at=now + 90,
            payload=payload,
        )
        item = vault.put(
            "receipt",
            wire,
            group=row["grp"],
            aad={"part": "receipt"},
            first_persisted_at=payload["request_timestamp"],
            source_deadline=row["deadline"],
            idempotency_key=idempotency("mvia-receipt", row["attempt"]),
        )
        if item.state != "retained":
            raise Rejected("mvia_receipt_not_retained")
        with self.registry._transaction() as db:
            db.execute(
                "UPDATE mvia_jobs SET signed=? WHERE org=? AND attempt=?",
                (item.item_id, row["org"], row["attempt"]),
            )
        # An interrupted finalisation may return the original idempotent object.
        return vault.get(item.item_id, purpose="receipt_lookup").decode("ascii")
