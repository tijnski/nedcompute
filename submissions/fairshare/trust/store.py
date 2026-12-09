"""Permissioned trust state machine backed by one transactional event log.

Only local trusted operators call register/revoke/settle; the transport and
administrator authentication are outside this module. Receipts are *claims*,
even after countersignature or checkpoint attestation.
"""
import json
from hashlib import sha256

from .crypto import (
    MAX_INT, canonical, fields, hex_bytes, identifier, integer, require, verify,
)

ORGANIZATIONS = frozenset({"ministerie", "uitvoering", "provincie", "gemeenten"})
MODES = ("mock", "live")
DISPUTE_REASONS = frozenset({
    "usage_mismatch", "cost_mismatch", "duplicate_attempt", "policy_mismatch", "other_review",
})
REVOCATION_REASONS = frozenset({"key_compromised", "membership_ended", "operator_review"})
RECEIPT_FIELDS = (
    "kind network_id ledger_id request_id attempt_id origin_org executor_org "
    "provider_id model_id execution_mode state input_tokens_actual output_tokens_actual "
    "usage_source cost_eur_micros cost_source tariff_version policy_version completed_at"
)


def envelope_hash(envelope):
    return sha256(b"onegov-receipt/v1\x00" + canonical(envelope)).hexdigest()


def _project(entries):
    """Rebuild projections from locally validated, canonical events.

    This is not a validator for an arbitrary untrusted database. Verify an
    externally retained checkpoint before trusting a restored log.
    """
    state = {"registry": {}, "capacity": {}, "receipts": {}, "batches": {},
             "net": {mode: {} for mode in MODES}}
    for body in entries:
        event = json.loads(body)
        kind = event["kind"]
        if kind == "registration":
            env = event["envelope"]
            org = env["signer"]
            state["registry"][org] = {"public_key": env["payload"]["public_key"],
                                      "registered_at": event["recorded_at"], "active": True}
        elif kind == "revocation":
            state["registry"][event["organization"]]["active"] = False
        elif kind == "capacity":
            env = event["envelope"]
            state["capacity"][env["signer"]] = env["payload"]
        elif kind == "receipt":
            env = event["envelope"]
            state["receipts"][env["payload"]["attempt_id"]] = {
                "envelope": env, "hash": envelope_hash(env), "state": "pending", "version": 1}
        elif kind in ("confirm", "dispute", "resolve"):
            action = event["envelopes"][0]["payload"]
            state["receipts"][action["attempt_id"]]["state"] = (
                "disputed" if kind == "dispute" else "confirmed")
            state["receipts"][action["attempt_id"]]["version"] += 1
        elif kind == "settlement":
            batch = event["batch"]
            state["batches"][batch["batch_id"]] = batch
            for attempt in batch["attempt_ids"]:
                state["receipts"][attempt]["state"] = "settled"
                state["receipts"][attempt]["version"] += 1
            net = state["net"][batch["execution_mode"]]
            for org, amount in batch["net_eur_micros"].items():
                net[org] = net.get(org, 0) + amount
        else:
            raise ValueError("unrecognized trust event")
    return state


class TrustStore:
    def __init__(self, ledger):
        require(ledger.role == "primary", "trust writes require primary ledger")
        self.ledger = ledger

    def context(self, kind):
        return {"kind": kind, "network_id": self.ledger.network_id,
                "ledger_id": self.ledger.ledger_id}

    def _context(self, payload, kind):
        require(all(payload.get(k) == v for k, v in self.context(kind).items()),
                "wrong signed message context")

    @staticmethod
    def _org(org):
        identifier(org)
        require(org in ORGANIZATIONS, "unknown organization")
        return org

    @staticmethod
    def _active(state, org):
        TrustStore._org(org)
        entry = state["registry"].get(org)
        require(entry is not None and entry["active"], "organization not active")
        return entry

    def _verify(self, state, envelope, kind, names):
        fields(envelope, "signer payload signature")
        payload = envelope["payload"]
        fields(payload, names)
        self._context(payload, kind)
        entry = self._active(state, envelope["signer"])
        require(verify(envelope, entry["public_key"]), "invalid signature")
        return payload

    def register(self, envelope, *, now):
        """Operator-approved enrollment plus proof of possession; no self-enrollment API."""
        integer(now)
        envelope = json.loads(canonical(envelope))
        fields(envelope, "signer payload signature")
        p = envelope["payload"]
        fields(p, "kind network_id ledger_id organization public_key")
        self._context(p, "register")
        org = self._org(p["organization"])
        require(envelope["signer"] == org, "registration signer mismatch")
        hex_bytes(p["public_key"], 32)
        require(verify(envelope, p["public_key"]), "invalid proof of possession")
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            require(org not in state["registry"], "identity already registered or revoked")
            require(all(x["public_key"] != p["public_key"] for x in state["registry"].values()),
                    "public key already registered")
            self.ledger._append(db, entries, {"kind": "registration", "envelope": envelope,
                                             "recorded_at": now})

    def revoke(self, org, reason, *, now):
        integer(now)
        require(type(reason) is str and reason in REVOCATION_REASONS, "invalid revocation reason")
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            entry = self._active(state, org)
            require(now >= entry["registered_at"], "revocation predates registration")
            self.ledger._append(db, entries, {"kind": "revocation", "organization": org,
                                             "reason_code": reason, "recorded_at": now})

    def publish_capacity(self, envelope, *, now):
        """Strictly increasing durable sequence; 120-second maximum validity."""
        integer(now)
        envelope = json.loads(canonical(envelope))
        names = ("kind network_id ledger_id organization sequence issued_at expires_at "
                 "available_ref_work total_ref_work model_ids policy_version")
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            p = self._verify(state, envelope, "capacity", names)
            org = envelope["signer"]
            require(p["organization"] == org, "capacity signer mismatch")
            integer(p["sequence"], minimum=1)
            issued, expires = integer(p["issued_at"]), integer(p["expires_at"])
            require(issued <= now + 5 and now < expires and 0 < expires-issued <= 120,
                    "capacity timestamp stale, future or invalid")
            require(issued >= state["registry"][org]["registered_at"], "capacity predates enrollment")
            integer(p["total_ref_work"])
            integer(p["available_ref_work"], maximum=p["total_ref_work"])
            identifier(p["policy_version"])
            models = p["model_ids"]
            require(type(models) is list and 0 < len(models) <= 64, "invalid model list")
            for model in models:
                identifier(model)
            require(models == sorted(set(models)), "model IDs must be unique and sorted")
            old = state["capacity"].get(org)
            require(old is None or (p["sequence"] > old["sequence"] and issued >= old["issued_at"]),
                    "replayed or out-of-order capacity")
            self.ledger._append(db, entries, {"kind": "capacity", "envelope": envelope,
                                             "recorded_at": now})
            return p["sequence"]

    def current_capacity(self, org, *, now):
        integer(now)
        self._org(org)
        state = _project(self.ledger.entries())
        entry = state["registry"].get(org)
        p = state["capacity"].get(org)
        if entry and entry["active"] and p and p["issued_at"] <= now+5 and now < p["expires_at"]:
            return p
        return None

    def submit_receipt(self, envelope, *, now):
        integer(now)
        envelope = json.loads(canonical(envelope))
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            p = self._verify(state, envelope, "receipt", RECEIPT_FIELDS)
            origin, executor = self._org(p["origin_org"]), self._org(p["executor_org"])
            origin_entry = self._active(state, origin)
            executor_entry = self._active(state, executor)
            require(envelope["signer"] == executor, "receipt signer is not executor gateway")
            require(p["provider_id"] in (executor, "greenpt-eu"), "provider/executor mismatch")
            for name in ("request_id", "attempt_id", "model_id", "policy_version"):
                identifier(p[name])
            require(p["execution_mode"] in MODES and p["state"] == "completed",
                    "only completed mock/live claims")
            completed = integer(p["completed_at"])
            require(max(origin_entry["registered_at"], executor_entry["registered_at"])
                    <= completed <= now+5, "invalid receipt completion time")
            counts = [p["input_tokens_actual"], p["output_tokens_actual"]]
            for value in counts:
                if value is not None:
                    integer(value)
            usage = p["usage_source"]
            require(usage in ("estimated", "provider_reported", "unavailable"), "invalid usage source")
            require((usage == "unavailable") == all(x is None for x in counts), "usage/null mismatch")
            cost, source = p["cost_eur_micros"], p["cost_source"]
            require(source in ("estimated", "provider_reported", "tariff_calculated", "unavailable"),
                    "invalid cost source")
            require((source == "unavailable") == (cost is None), "cost/null mismatch")
            if p["tariff_version"] is not None:
                identifier(p["tariff_version"])
            if cost is not None:
                integer(cost)
                require(p["tariff_version"] is not None, "known cost needs tariff version")
            digest = envelope_hash(envelope)
            old = state["receipts"].get(p["attempt_id"])
            if old:
                require(old["hash"] == digest, "conflicting declaration for attempt")
                return {"receipt_hash": digest, "state": old["state"], "duplicate": True}
            self.ledger._append(db, entries, {"kind": "receipt", "envelope": envelope,
                                             "recorded_at": now})
            return {"receipt_hash": digest, "state": "pending", "duplicate": False}

    def _action(self, state, envelope, expected_action):
        p = self._verify(state, envelope, "receipt_action",
                         "kind network_id ledger_id action attempt_id receipt_hash receipt_version reason_code")
        identifier(p["attempt_id"])
        hex_bytes(p["receipt_hash"], 32)
        require(p["action"] == expected_action, "wrong receipt action")
        rec = state["receipts"].get(p["attempt_id"])
        require(rec is not None and rec["hash"] == p["receipt_hash"], "receipt/hash mismatch")
        integer(p["receipt_version"], minimum=1)
        require(rec["version"] == p["receipt_version"], "replayed receipt action/version mismatch")
        return rec, p, rec["envelope"]["payload"]

    @staticmethod
    def _check_job(state, p):
        for other in state["receipts"].values():
            q = other["envelope"]["payload"]
            if q["attempt_id"] != p["attempt_id"] and (
                    q["origin_org"], q["request_id"]) == (p["origin_org"], p["request_id"]):
                require(other["state"] not in ("confirmed", "settled", "disputed"),
                        "logical request already confirmed, settled or disputed")

    def confirm(self, envelope):
        """Payer countersigns exactly the original claim; not execution verification."""
        envelope = json.loads(canonical(envelope))
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            rec, a, p = self._action(state, envelope, "confirm")
            require(rec["state"] == "pending" and envelope["signer"] == p["origin_org"]
                    and a["reason_code"] == "accepted_claim", "invalid confirmation")
            self._active(state, p["executor_org"])
            self._check_job(state, p)
            self.ledger._append(db, entries, {"kind": "confirm", "envelopes": [envelope]})

    def dispute(self, envelope):
        envelope = json.loads(canonical(envelope))
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            rec, a, p = self._action(state, envelope, "dispute")
            require(rec["state"] in ("pending", "confirmed")
                    and envelope["signer"] in (p["origin_org"], p["executor_org"])
                    and type(a["reason_code"]) is str and a["reason_code"] in DISPUTE_REASONS,
                    "invalid dispute")
            self.ledger._append(db, entries, {"kind": "dispute", "envelopes": [envelope]})

    def resolve(self, envelopes):
        """Only both counterparties can resolve a dispute back to confirmed."""
        require(type(envelopes) is list and 1 <= len(envelopes) <= 2, "invalid resolution")
        envelopes = json.loads(canonical(envelopes))
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            checked = [self._action(state, env, "resolve") for env in envelopes]
            rec, a, p = checked[0]
            require(rec["state"] == "disputed" and a["reason_code"] == "resolved_claim",
                    "invalid resolution state or reason")
            require(all(x[1] == a for x in checked), "resolution does not cover one exact claim")
            signers = {env["signer"] for env in envelopes}
            require(len(signers) == len(envelopes) and signers == {p["origin_org"], p["executor_org"]},
                    "resolution requires counterparties")
            self._check_job(state, p)
            self.ledger._append(db, entries, {"kind": "resolve",
                                             "envelopes": sorted(envelopes, key=lambda x: x["signer"])})

    def settle(self, attempt_ids, *, execution_mode):
        """Atomic calculation only; no transfers, estimated/unknown money or double payment."""
        require(execution_mode in MODES, "invalid settlement mode")
        require(type(attempt_ids) is list and 0 < len(attempt_ids) <= 1000, "invalid batch size")
        for attempt in attempt_ids:
            identifier(attempt)
        require(len(set(attempt_ids)) == len(attempt_ids), "duplicate attempt in settlement")
        attempts = sorted(attempt_ids)
        with self.ledger.transaction() as db:
            entries = self.ledger._entries(db)
            state = _project(entries)
            net = {org: 0 for org in sorted(ORGANIZATIONS)}
            total = 0
            jobs = set()
            for attempt in attempts:
                rec = state["receipts"].get(attempt)
                require(rec is not None and rec["state"] == "confirmed", "receipt not confirmed")
                p = rec["envelope"]["payload"]
                origin, executor = p["origin_org"], p["executor_org"]
                self._active(state, origin)
                self._active(state, executor)
                require(origin != executor, "local work is not inter-organization settlement")
                require(p["execution_mode"] == execution_mode, "cannot mix mock and live settlement")
                amount = p["cost_eur_micros"]
                require(amount is not None and p["cost_source"] in ("provider_reported", "tariff_calculated"),
                        "unknown or estimated cost is not payable")
                if execution_mode == "live":
                    require(p["usage_source"] == "provider_reported" and
                            p["input_tokens_actual"] is not None and
                            p["output_tokens_actual"] is not None,
                            "live settlement requires reported usage")
                self._check_job(state, p)
                job = (origin, p["request_id"])
                require(job not in jobs, "duplicate logical request in settlement")
                jobs.add(job)
                net[origin] -= amount
                net[executor] += amount
                total += amount
            integer(total)
            require(sum(net.values()) == 0, "unbalanced settlement")
            for org, amount in net.items():
                integer(amount + state["net"][execution_mode].get(org, 0), minimum=-MAX_INT)
            batch = {"execution_mode": execution_mode, "currency": "EUR",
                     "unit": "micro_eur", "attempt_ids": attempts,
                     "gross_eur_micros": total, "net_eur_micros": net}
            batch["batch_id"] = sha256(b"onegov-settlement/v1\x00" +
                                        canonical({"context": self.context("settlement"),
                                                   "batch": batch})).hexdigest()
            self.ledger._append(db, entries, {"kind": "settlement", "batch": batch})
            return batch

    def receipt_status(self, attempt_id):
        identifier(attempt_id)
        rec = _project(self.ledger.entries())["receipts"].get(attempt_id)
        if rec is None:
            return None
        p = rec["envelope"]["payload"]
        return {"state": rec["state"], "receipt_hash": rec["hash"],
                "execution_mode": p["execution_mode"], "receipt_version": rec["version"],
                "claim_not_execution_proof": True,
                "local_claim": p["origin_org"] == p["executor_org"]}

    def summary(self):
        """Read-only aggregate sidecar DTO; not an addition to frozen snapshot schema."""
        entries = self.ledger.entries()
        state = _project(entries)
        result = {"schema_version": "0.1.0", "synthetic": True,
                  "checkpoint": self.ledger.checkpoint_for(entries),
                  "execution_independently_verified": False, "by_mode": {}}
        for mode in MODES:
            counts = dict.fromkeys(("pending", "confirmed", "disputed", "settled"), 0)
            for rec in state["receipts"].values():
                if rec["envelope"]["payload"]["execution_mode"] == mode:
                    counts[rec["state"]] += 1
            result["by_mode"][mode] = {
                "receipt_counts": counts,
                "net_eur_micros": {org: state["net"][mode].get(org, 0)
                                   for org in sorted(ORGANIZATIONS)}}
        return result
