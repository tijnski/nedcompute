"""Non-downgrading Agent 5 payload seam, based on c09a243.

Never convert a dual-signature envelope into an Ed25519-only envelope.
TrustStore integration must preserve both signatures and atomic business acceptance.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .merkle import ROOT_PROFILE, checkpoint
from .signing import (
    HybridPublicKey,
    HybridRegistry,
    HybridSigner,
    Rejected,
    _integer,
    _token,
    verify_signature,
)

ORGS = frozenset({"ministerie", "uitvoering", "provincie", "gemeenten"})
LEGACY_ROOT_PROFILE = "onegov-agent5-merkle-sha256-v1"
RECEIPT_FIELDS = frozenset(
    "kind network_id ledger_id request_id attempt_id origin_org executor_org "
    "provider_id model_id execution_mode state input_tokens_actual output_tokens_actual "
    "usage_source cost_eur_micros cost_source tariff_version policy_version completed_at".split()
)
CAPACITY_FIELDS = frozenset(
    "kind network_id ledger_id organization sequence issued_at expires_at "
    "available_ref_work total_ref_work model_ids policy_version".split()
)
IDENTITY_FIELDS = frozenset(
    "kind network_id ledger_id organization public_key mldsa65_public_key hybrid_key_id".split()
)
CHECKPOINT_FIELDS = frozenset("kind network_id ledger_id size root root_profile legacy".split())
KINDS_BY_PAYLOAD = {
    "register": "organisation_identity",
    "capacity": "capacity_announcement",
    "receipt": "inference_receipt",
    "checkpoint": "checkpoint",
}


def _require(condition, code):
    if not condition:
        raise Rejected(code)


def _hex(value, size):
    _require(
        type(value) is str and re.fullmatch(rf"[a-f0-9]{{{size * 2}}}", value),
        "invalid_public_key_or_root_encoding",
    )
    return bytes.fromhex(value)


@dataclass(frozen=True)
class Agent5Context:
    network_id: str
    ledger_id: str
    audience: str

    def __post_init__(self):
        for value in (self.network_id, self.ledger_id, self.audience):
            _token(value)

    def metadata(self, kind):
        return {"kind": kind, "network_id": self.network_id, "ledger_id": self.ledger_id}

    def validate(self, body):
        p = body["payload"]
        kind = p.get("kind")
        _require(
            type(kind) is str and KINDS_BY_PAYLOAD.get(kind) == body["kind"], "agent5_payload_kind_mismatch"
        )
        _require(
            p.get("network_id") == self.network_id
            and p.get("ledger_id") == self.ledger_id
            and body["audience"] == self.audience,
            "agent5_context_mismatch",
        )
        issuer = body["issuer"]
        if kind == "register":
            _require(
                set(p) == IDENTITY_FIELDS and p["organization"] == issuer and issuer in ORGS,
                "agent5_identity_fields_or_issuer",
            )
            candidate = HybridPublicKey(
                issuer, _hex(p["public_key"], 32), _hex(p["mldsa65_public_key"], 1952)
            )
            _require(p["hybrid_key_id"] == candidate.key_id == body["key_id"], "agent5_identity_key_mismatch")
        elif kind == "capacity":
            _require(
                set(p) == CAPACITY_FIELDS and p["organization"] == issuer and issuer in ORGS,
                "agent5_capacity_fields_or_issuer",
            )
            _require(
                p["sequence"] == body["sequence"]
                and _integer(p["sequence"]) > 0
                and _integer(p["issued_at"]) == body["issued_at"]
                and _integer(p["expires_at"]) == body["expires_at"]
                and p["expires_at"] - p["issued_at"] <= 120,
                "agent5_capacity_validity",
            )
            _require(
                _integer(p["available_ref_work"]) <= _integer(p["total_ref_work"]),
                "agent5_capacity_exceeds_total",
            )
            models = p["model_ids"]
            _require(type(models) is list and 0 < len(models) <= 64, "agent5_model_list")
            for model in models:
                _token(model)
            _require(models == sorted(set(models)), "agent5_model_order")
            _token(p["policy_version"])
        elif kind == "receipt":
            _require(
                set(p) == RECEIPT_FIELDS and p["executor_org"] == issuer and issuer in ORGS,
                "agent5_receipt_fields_or_issuer",
            )
            _require(type(p["origin_org"]) is str and p["origin_org"] in ORGS, "agent5_origin_org")
            _require(p["provider_id"] in (issuer, "greenpt-eu"), "agent5_provider_mismatch")
            for name in ("request_id", "attempt_id", "model_id", "policy_version"):
                _token(p[name])
            _require(body["message_id"] == p["attempt_id"], "agent5_attempt_id_mismatch")
            _require(
                p["state"] == "completed" and p["execution_mode"] in ("mock", "live"),
                "agent5_only_completed_claims",
            )
            _require(_integer(p["completed_at"]) <= body["issued_at"] + 5, "agent5_completion_time")
            counts = [p["input_tokens_actual"], p["output_tokens_actual"]]
            for count in counts:
                if count is not None:
                    _integer(count)
            usage = p["usage_source"]
            _require(
                usage in ("estimated", "provider_reported", "unavailable")
                and ((usage == "unavailable") == all(x is None for x in counts)),
                "agent5_usage_source_mismatch",
            )
            cost, source = p["cost_eur_micros"], p["cost_source"]
            _require(
                source in ("estimated", "provider_reported", "tariff_calculated", "unavailable")
                and ((source == "unavailable") == (cost is None)),
                "agent5_cost_source_mismatch",
            )
            if p["tariff_version"] is not None:
                _token(p["tariff_version"])
            if cost is not None:
                _integer(cost)
                _require(p["tariff_version"] is not None, "agent5_missing_tariff_version")
        else:
            _require(
                set(p) == CHECKPOINT_FIELDS and p["root_profile"] == ROOT_PROFILE, "agent5_checkpoint_fields"
            )
            _integer(p["size"])
            _hex(p["root"], 48)
            legacy = p["legacy"]
            _require(
                type(legacy) is dict
                and set(legacy) == {"root_profile", "root", "tree_size"}
                and legacy["root_profile"] == LEGACY_ROOT_PROFILE
                and _integer(legacy["tree_size"]) == p["size"],
                "agent5_legacy_root_context",
            )
            _hex(legacy["root"], 32)

    def sign(
        self,
        signer: HybridSigner,
        payload: dict,
        *,
        sequence: int,
        message_id: str,
        issued_at: int,
        expires_at: int,
    ) -> bytes:
        kind = payload.get("kind")
        if type(kind) is not str or kind not in KINDS_BY_PAYLOAD:
            raise Rejected("unknown_agent5_payload_kind")
        # Validate before signing using exactly the metadata that will be covered.
        self.validate(
            {
                "payload": payload,
                "kind": KINDS_BY_PAYLOAD[kind],
                "issuer": signer.organisation,
                "audience": self.audience,
                "sequence": sequence,
                "message_id": message_id,
                "issued_at": issued_at,
                "expires_at": expires_at,
                "key_id": signer.public_key.key_id,
            }
        )
        return signer.sign(
            kind=KINDS_BY_PAYLOAD[kind],
            audience=self.audience,
            message_id=message_id,
            sequence=sequence,
            issued_at=issued_at,
            expires_at=expires_at,
            payload=payload,
        )

    def accept(self, registry: HybridRegistry, wire: bytes, *, kind: str, issuer: str, now: int, ledger=None):
        """Validate signed payload and consume replay state atomically in the hybrid registry only."""
        if kind not in KINDS_BY_PAYLOAD or kind == "register":
            raise Rejected("unsupported_accept_operation")
        # A checkpoint is accepted as an attestation only against locally held bytes.
        expected = self.bridge_from_ledger(ledger) if kind == "checkpoint" and ledger is not None else None
        if kind == "checkpoint" and expected is None:
            raise Rejected("checkpoint_requires_local_ledger")

        def validate(body):
            self.validate(body)
            if expected is not None and body["payload"] != expected:
                raise Rejected("checkpoint_differs_from_local_ledger")

        return registry.verify_and_accept(
            wire,
            expected_kind=KINDS_BY_PAYLOAD[kind],
            expected_issuer=issuer,
            expected_audience=self.audience,
            now=now,
            validate_payload=validate,
        )

    def identity_payload(self, public: HybridPublicKey):
        return {
            **self.metadata("register"),
            "organization": public.organisation,
            "public_key": public.ed25519.hex(),
            "mldsa65_public_key": public.mldsa65.hex(),
            "hybrid_key_id": public.key_id,
        }

    def approve_identity(
        self, registry: HybridRegistry, wire: bytes, candidate: HybridPublicKey, *, now: int
    ):
        """Trusted operator invocation only, after out-of-band membership/key authorization."""
        _integer(now)
        body = verify_signature(
            wire,
            candidate,
            expected_kind="organisation_identity",
            expected_issuer=candidate.organisation,
            expected_audience=self.audience,
        )
        self.validate(body)
        _require(body["issued_at"] <= now + 5 and now < body["expires_at"], "stale_identity_proof")
        registry.register(candidate, now=now)

    def completed_claim(
        self, result, *, origin_org, executor_org, policy_version, completed_at, cost_eur_micros, cost_source
    ):
        """Only named Agent 5 metadata; never access prompt, content or credentials."""
        if result.state != "completed":
            return None
        return {
            **self.metadata("receipt"),
            "request_id": result.request_id,
            "attempt_id": result.attempt_id,
            "origin_org": origin_org,
            "executor_org": executor_org,
            "provider_id": result.provider_id,
            "model_id": result.model_id,
            "execution_mode": result.execution_mode,
            "state": "completed",
            "input_tokens_actual": result.input_tokens_actual,
            "output_tokens_actual": result.output_tokens_actual,
            "usage_source": result.usage_source,
            "cost_eur_micros": cost_eur_micros,
            "cost_source": cost_source,
            "tariff_version": result.tariff_version,
            "policy_version": policy_version,
            "completed_at": completed_at,
        }

    def bridge_from_ledger(self, ledger):
        """Use Agent 5's actual legacy checkpoint algorithm, not a guessed old root."""
        _require(
            (ledger.network_id, ledger.ledger_id) == (self.network_id, self.ledger_id), "agent5_wrong_ledger"
        )
        return self.bridge_from_entries(ledger, ledger.entries())

    def bridge_from_entries(self, ledger, entries):
        """Bridge a single immutable local snapshot or its prefix."""
        _require(
            (ledger.network_id, ledger.ledger_id) == (self.network_id, self.ledger_id), "agent5_wrong_ledger"
        )
        legacy = ledger.checkpoint_for(entries)
        _require(
            set(legacy) == {"kind", "network_id", "ledger_id", "size", "root"}
            and all(legacy[k] == v for k, v in self.metadata("checkpoint").items())
            and legacy["size"] == len(entries),
            "agent5_invalid_legacy_checkpoint",
        )
        _hex(legacy["root"], 32)
        new = checkpoint(
            entries,
            ledger_id=self.ledger_id,
            legacy_profile=LEGACY_ROOT_PROFILE,
            legacy_root=legacy["root"],
            legacy_size=legacy["size"],
        )
        return {
            **self.metadata("checkpoint"),
            "size": new["tree_size"],
            "root": new["root"],
            "root_profile": new["root_profile"],
            "legacy": new["legacy"],
        }
