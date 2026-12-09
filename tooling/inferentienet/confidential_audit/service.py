"""Authorized private audit API of one organisation, and its public summaries.

Access reuses the runtime's grant scheme: an organisation-scoped bearer token is
compared, as a digest, against grants held by that organisation's gateway. The
audit roles are separate from workload clients, providers and validators:

* ``observer``         aggregate status of this organisation's audit pipeline;
* ``auditor``          inspect jobs, attempts, evidence and batch statements;
* ``content_auditor``  read retained prompt/output content, with a stated purpose;
* ``erasure_officer``  request earlier erasure.

A token of another organisation matches no grant here, so it is refused. An
object identifier is never an authorization: every lookup needs a role.

During retention an auditor can answer: which job and attempt, which model and
destination, which policy and tariff, what outcome, how much usage from which
measurement source, which charge or adjustment, and which evidence supports it.
After expiry the answer is an explicit ``unavailable_or_expired``. Nothing is
reconstructed from logs, backups or ledger transactions, and no lookup table
survives to tell an expired job from one that never existed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import uuid

from ..post_quantum.signing import HybridPublicKey, verify_signature
from ..secure_runtime.registry import digest as grant_digest
from . import fieldhash as fh
from . import records
from .journal import FINAL
from .outbox import SALT
from .profile import MAX_RETENTION_S, MIN_COHORT, PROFILE

ROLES = ("observer", "auditor", "content_auditor", "erasure_officer")
PURPOSE = re.compile(r"[a-z0-9_]{1,48}\Z")
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
GONE = (410, {"error": {"code": "unavailable_or_expired"}})
ENDPOINT_WORDS = frozenset({"status", "attempts", "epochs", "content", "erase"})


def provision_grants():
    """Fresh auditor tokens and the digests the gateway keeps. Tokens are shown once."""
    tokens = {role: secrets.token_urlsafe(32) for role in ROLES}
    return tokens, {role: grant_digest(token) for role, token in tokens.items()}


def names(record):
    """Human-readable view of a decoded private record. Evidence bytes are summarized."""
    usage_known = record["source"] != 0
    view = {
        "organisation": record["origin"],
        "requester": record["requester"],
        "job": record["job"],
        "attempt": record["attempt"],
        "kind": "adjustment" if record["kind"] else "attempt",
        "first_attempt_of_job": bool(record["first_attempt"]),
        "executor": record["executor"],
        "destination": record["site"],
        "model": record["model"],
        "classification": fh.CLASSES[record["classification"]],
        "tier": fh.TIERS[record["tier"]],
        "task": record["task"],
        "relation": fh.RELATIONS[record["relation"]],
        "policy_version": record["policy_version"],
        "tariff_version": record["tariff_version"],
        "outcome": fh.OUTCOMES[record["outcome"]],
        "usage": {
            "measurement_source": fh.SOURCES[record["source"]],
            # Unknown stays null. It is never reported as zero.
            "input_tokens": record["in_tokens"] if usage_known else None,
            "output_tokens": record["out_tokens"] if usage_known else None,
            "units_milli_rwu": record["units"] if usage_known else None,
        },
        "charge_credits": record["charge"],
        "adjustment": {
            "credit": record["adj_credit"],
            "debit": record["adj_debit"],
            "of_event": record["ref_seq"],
        }
        if record["kind"]
        else None,
        "evidence": {
            "kind": records.EVIDENCE[record["evidence_kind"]],
            "receipt_key_id": record["receipt_key"],
            "accepted_at": record["accepted_at"],
            "receipt_bytes": len(record["receipt"]) if record["receipt"] is not None else None,
        },
        "retention": {"first_persisted_at": record["first_persisted_at"], "deadline": record["deadline"]},
        "content": None
        if record["content_manifest"] is None
        else {"purpose": record["content_purpose"], "manifest_sha256": record["content_manifest"].hex()},
    }
    return view


class AuditService:
    def __init__(self, *, org, registrar, pipeline, vault, registry, grants):
        self.org, self.registrar, self.pipeline, self.vault = org, registrar, pipeline, vault
        self.registry, self.grants = registry, grants

    def role(self, headers):
        value = headers.get("Authorization", "")
        if not value.startswith("Bearer ") or len(value) > 1024 or not value.isascii():
            return None
        claim = grant_digest(value.removeprefix("Bearer "))
        for role in ROLES:
            expected = self.grants.get(role)
            if expected and hmac.compare_digest(claim, expected):
                return role
        return None

    # --- evidence ----------------------------------------------------------------
    def receipt_check(self, record):
        """Re-verify the native receipt with the historical issuer key."""
        if record["receipt"] is None:
            return {"verified": None, "basis": "origin gateway lifecycle record; no executor receipt exists"}
        with self.registry._transaction() as db:
            key = db.execute(
                "SELECT ed, pq FROM key_records WHERE org=? AND key_id=?",
                (record["executor"], record["receipt_key"]),
            ).fetchone()
        if key is None:
            return {"verified": False, "basis": "issuer key is no longer available"}
        try:
            verify_signature(
                record["receipt"],
                HybridPublicKey(record["executor"], key[0], key[1]),
                expected_kind="inference_receipt",
                expected_issuer=record["executor"],
                expected_audience=self.registry.audience(self.org, record["attempt"]),
            )
        except ValueError:
            return {"verified": False, "basis": "hybrid signature check failed"}
        return {
            "verified": True,
            "basis": "Ed25519 and ML-DSA-65 signatures of the executor verify under its historical key. "
            "A valid signature authenticates the executor's statement, not the physical execution.",
        }

    def interval_of(self, seq):
        with self.registrar.tx() as db:
            row = db.execute(
                "SELECT epoch, revision, first_seq, gap, count, root, state, blinding_item FROM intervals "
                "WHERE first_seq <= ? AND ? < first_seq + gap + count ORDER BY epoch DESC LIMIT 1",
                (seq, seq),
            ).fetchone()
        if row is None:
            return None
        keys = ("epoch", "revision", "first_seq", "gap", "count", "root", "state", "blinding_item")
        return dict(zip(keys, row, strict=True))

    def batch_status(self, seq, leaf):
        """The separate lifecycle states of one registered event."""
        interval = self.interval_of(seq)
        states = {
            "receipt_registered": True,
            "proof_pending": False,
            "proof_verified": False,
            "audit_transition_finalized": False,
            # Confidential financial settlement is deliberately unavailable in this profile.
            "financial_settlement_finalized": False,
            "epoch": None,
            "declared_as_gap": False,
            "inclusion": "not_yet_in_a_closed_interval",
        }
        if interval is None:
            return states
        states["epoch"] = interval["epoch"]
        if seq < interval["first_seq"] + interval["gap"]:
            states.update(declared_as_gap=True, inclusion="declared_unproven")
            return states
        final = interval["state"] == FINAL
        states.update(proof_pending=not final, proof_verified=final, audit_transition_finalized=final)
        rows = self.registrar.rows_of(interval)
        try:
            blinding = int.from_bytes(
                self.vault.get(interval["blinding_item"], purpose="audit_lookup"), "big"
            )
        except (ValueError, TypeError):
            states["inclusion"] = "not_recomputable_after_expiry"
            return states
        if len(rows) != interval["count"] or any(row[1] is None for row in rows):
            states["inclusion"] = "not_recomputable_after_expiry"
            return states
        root = self.registrar.field.source_root(
            self.registrar.domain, interval["first_seq"], interval["gap"], [int(row[1]) for row in rows],
            blinding, self.registrar.rows,
        )  # fmt: skip
        included = str(root) == interval["root"] and any(row[0] == seq and row[1] == leaf for row in rows)
        states["inclusion"] = "recomputed_source_commitment_matches" if included else "mismatch"
        states["source_root"] = interval["root"]
        return states

    def detail(self, attempt):
        with self.registrar.tx() as db:
            rows = db.execute(
                "SELECT seq, leaf, item FROM journal WHERE attempt=? ORDER BY seq", (attempt,)
            ).fetchall()
        events = []
        for seq, leaf, item in rows:
            if leaf is None or item is None:
                continue
            try:
                record, blinding = records.unseal(self.vault.get(item, purpose="audit_lookup"))
            except ValueError:
                continue
            projection = records.circuit_record(
                record, self.registrar.codes, self.registrar.curve, self.registrar.domain, blinding
            )
            commitment = str(self.registrar.field.leaf(self.registrar.domain, projection, seq))
            events.append(
                {
                    "sequence": seq,
                    "record": names(record),
                    "evidence_check": {
                        "commitment_matches_journal": commitment == leaf,
                        "receipt": self.receipt_check(record),
                    },
                    "status": self.batch_status(seq, leaf),
                }
            )
        return events

    def content(self, attempt, purpose):
        with self.registrar.tx() as db:
            row = db.execute("SELECT content FROM attempts WHERE attempt=?", (attempt,)).fetchone()
        if row is None or not row[0]:
            return None
        reference = json.loads(row[0])
        out = {"retention_purpose": reference["purpose"], "access_purpose": purpose, "digests_match": True}
        for part in ("request", "result"):
            if part in reference:
                blob = self.vault.get(reference[part], purpose=purpose)
                # The first bytes are the digest salt, which expires together with the content.
                out["digests_match"] &= hashlib.sha256(blob).hexdigest() == reference[part + "_sha256"]
                out[part] = blob[SALT:].decode("utf-8")
        return out

    def batch_opening(self, epoch):
        """The private opening of one batch statement, for independent recomputation."""
        with self.registrar.tx() as db:
            row = db.execute(
                "SELECT batch_item, state, gap, count, root, revision FROM intervals WHERE epoch=?", (epoch,)
            ).fetchone()
        if row is None or row[0] is None:
            return None
        opening = json.loads(self.vault.get(row[0], purpose="audit_lookup"))
        field, domain = self.registrar.field, self.registrar.domain
        commitment = field.batch_commitment(
            domain, opening["first_seq"], opening["gap"], opening["count"],
            [int(value) for value in opening["totals"]], int(opening["blinding"]),
        )  # fmt: skip
        return {
            "epoch": epoch,
            "state": row[1],
            "source_root": row[4],
            "source_revision": row[5],
            "domain": str(domain),
            "curve": self.registrar.curve,
            "opening": opening,
            "totals": dict(zip(fh.TOTALS, opening["totals"], strict=True)),
            "batch_commitment": str(commitment),
        }

    # --- HTTP --------------------------------------------------------------------
    def route(self, method, path, body, headers):
        """Versioned, role-scoped endpoints. Returns (status, payload). Every call is logged."""
        role = self.role(headers)
        status, payload = self._route(role, method, path, body)
        parts = path.strip("/").split("/")
        # Only fixed endpoint words are logged. Identifiers and unknown segments become "*".
        action = "/".join(part if part in ENDPOINT_WORDS else "*" for part in parts[2:5])
        self.registrar.log_access(role, f"{method} {action}"[:64], status)
        return status, payload

    def _route(self, role, method, path, body):
        if role is None:
            return 403, {"error": {"code": "unauthorized"}}
        parts = path.strip("/").split("/")
        if parts[:2] != ["audit", "v1"]:
            return 404, {"error": {"code": "unknown_endpoint"}}
        parts = parts[2:]
        try:
            if method == "GET" and parts == ["status"]:
                return 200, self.status()
            if role == "observer":
                return 403, {"error": {"code": "role_forbidden"}}
            if method == "GET" and parts == ["attempts"] and role == "auditor":
                return 200, {"attempts": self.listing()}
            if method == "GET" and len(parts) == 2 and parts[0] == "epochs" and role == "auditor":
                opening = self.batch_opening(int(parts[1])) if parts[1].isdigit() else None
                return (200, opening) if opening else GONE
            if len(parts) >= 2 and parts[0] == "attempts":
                attempt = str(uuid.UUID(parts[1]))
                if attempt != parts[1]:
                    return 400, {"error": {"code": "invalid_identifier"}}
                if method == "GET" and len(parts) == 2 and role == "auditor":
                    events = self.detail(attempt)
                    return (200, {"attempt": attempt, "events": events}) if events else GONE
                if method == "POST" and parts[2:] == ["content"] and role == "content_auditor":
                    purpose = body.get("purpose") if type(body) is dict else None
                    if type(purpose) is not str or not PURPOSE.fullmatch(purpose):
                        return 400, {"error": {"code": "purpose_required"}}
                    content = self.content(attempt, purpose)
                    return (200, content) if content else GONE
                if method == "POST" and parts[2:] == ["erase"] and role == "erasure_officer":
                    # The answer is the same whether or not the attempt existed.
                    self.registrar.erase(attempt)
                    return 200, {"state": "erasure_requested"}
        except ValueError:
            # Expired, erased and purged material all answer the same way.
            return GONE
        return 403, {"error": {"code": "role_forbidden"}}

    def listing(self):
        with self.registrar.tx() as db:
            rows = db.execute(
                "SELECT j.seq, j.attempt, a.job, j.deadline FROM journal j "
                "LEFT JOIN attempts a USING(attempt) "
                "WHERE j.item IS NOT NULL AND j.deadline>? ORDER BY j.seq",
                (self.registrar.clock(),),
            ).fetchall()
        return [
            {"sequence": seq, "attempt": attempt, "job": job, "available_until": deadline}
            for seq, attempt, job, deadline in rows
        ]

    def status(self):
        status = self.pipeline.status()
        vault = status["vault"]
        states = vault.get("states", {})
        with self.registrar.tx() as db:
            content = db.execute(
                "SELECT COUNT(*) FROM attempts WHERE content IS NOT NULL AND state='registered'"
            ).fetchone()[0]
        return {
            "organisation": self.org,
            "max_retention_hours": MAX_RETENTION_S // 3600,
            "registered_events": status["registered_events"],
            "proven_events": status["proven_events"],
            "unproven_events": status["unproven_events"],
            "gap_events": status["gap_events"],
            "retained_records": status["retained_records"],
            "open_attempts": status["open_attempts"],
            "content_items_retained": content,
            "vault": {
                "retained": states.get("retained", 0),
                "expired": states.get("expired", 0) + states.get("access_revoked", 0),
                "purge_pending": states.get("purge_pending", 0),
                "purge_failed": vault.get("purge_failed", 0),
                "missed_bound": vault.get("missed_bound", 0),
            },
            "last_purge": None
            if status["last_purge"] is None
            else {
                key: status["last_purge"].get(key)
                for key in ("observed_at", "purged", "purge_pending", "purge_failed", "complete")
            },  # fmt: skip
            "intake": status["intake"],
        }


def public_summary(world, genesis, history, *, retention=None, execution="secure_loopback_mock"):
    """Approved aggregates and proof envelopes only: the public and consortium view.

    Built from certified ledger history alone. It contains no job, attempt,
    requester, blob or key material, because none of that is on the ledger.
    ``retention`` is an organisation's own aggregate status and is only passed
    for that organisation's local operator view.
    """
    from ..onchain_market.protocol import digest
    from . import ledger

    envelopes, state = ledger.envelopes(world, genesis, history)
    tip = history[-1] if history else None
    circuits = state["circuits"]
    # The summary names the key that admits proofs now: the newest active identifier.
    name = ([key for key in sorted(circuits) if circuits[key]["status"] == "active"] or sorted(circuits))[-1]
    spec = circuits[name]
    streams = []
    for org, stream in sorted(state["streams"].items()):
        disclosure = stream["disclosure"]
        streams.append(
            {
                "organisation": org,
                "epochs_finalized": stream["epoch"],
                "incomplete_intervals": stream["incomplete"],
                "source_pending": stream["source"] is not None,
                "proof_status": "pending" if stream["source"] is not None
                else "verified" if stream["epoch"] else "none",
                "disclosures": stream["disclosures"],
                "disclosure": None
                if disclosure is None
                else {
                    "epoch": disclosure["epoch"],
                    "events": disclosure["events"],
                    "totals": dict(zip(fh.TOTALS, disclosure["totals"], strict=True)),
                },
            }
        )  # fmt: skip
    return {
        "schema_version": PROFILE,
        "audience": "organisation" if retention is not None else "public",
        "execution": execution,
        "as_of_ms": tip["block"]["header"]["time_ms"] if tip else genesis["time_ms"],
        "ledger": {
            "profile": genesis["version"],
            "chain": digest(genesis),
            "height": tip["block"]["header"]["height"] if tip else 0,
            "validators": len(genesis["validators"]),
            "finalized_by": sorted(tip["votes"]) if tip else [],
        },
        "circuit": {
            "id": name,
            "curve": spec["curve"],
            "scheme": spec["scheme"],
            "status": spec["status"],
            "setup": spec["setup"],
            "vk_sha256": spec["vk_sha256"],
        },
        "min_cohort": state.get("min_cohort", MIN_COHORT),
        "streams": streams,
        "envelopes": [
            {
                "stream": item["stream"],
                "epoch": item["epoch"],
                "height": item["height"],
                "circuit": item["circuit"],
                "gap": int(item["public"]["gap_flag"]),
                "source_revision": item["source_revision"],
                "proof_bytes": len(base64.b64decode(item["proof"])),
                "verified": True,
            }
            for item in envelopes
        ],
        "retention": retention,
    }
