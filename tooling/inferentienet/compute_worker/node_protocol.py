"""Shared public wire primitives for an independently enrolled worker."""

from __future__ import annotations

import hashlib
import json

from ..onchain_market.chain import clock_ms
from ..onchain_market.market import WORKER_USAGE, accounting_units
from ..onchain_market.protocol import digest, require
from ..post_quantum.signing import HybridPublicKey, verify_signature

ORIGIN = "gemeenten"
COMMAND_TTL = 15
STATE_TTL_MS = 15_000


def key_record(public):
    return {"ed25519": public.ed25519.hex(), "mldsa65": public.mldsa65.hex()}


def public_key(organisation, row):
    return HybridPublicKey(organisation, bytes.fromhex(row["ed25519"]), bytes.fromhex(row["mldsa65"]))


def node_audience(chain, site):
    return f"worker/{chain}/{site}"


def signed(signer, kind, audience, challenge, payload):
    now = clock_ms() // 1000
    return signer.sign(
        kind=kind,
        audience=audience,
        message_id=challenge,
        sequence=0,
        issued_at=now,
        expires_at=now + COMMAND_TTL,
        payload=payload,
    ).decode("ascii")


def accept(wire, public, kind, audience, challenge):
    envelope = verify_signature(
        wire.encode("ascii"),
        public,
        expected_kind=kind,
        expected_issuer=public.organisation,
        expected_audience=audience,
    )
    now = clock_ms() // 1000
    require(
        envelope["message_id"] == challenge
        and envelope["sequence"] == 0
        and envelope["issued_at"] - 2 <= now < envelope["expires_at"]
        and envelope["expires_at"] - envelope["issued_at"] == COMMAND_TTL,
        "worker_envelope_expired_or_mismatched",
    )
    return envelope["payload"]


def command_claim(action, job, snapshot):
    return {"action": action, "job": job, "snapshot": digest(snapshot["certificate"]["header"])}


def observation_digest(value):
    # Measurements include fractions. Their JSON is hashed as data, outside
    # the integer-only signing envelope used on the ledger.
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def metered_usage(world, job, result, text):
    return {
        "job": job["job"],
        "attempt": job["job"],
        "units": accounting_units(world.network.models[job["model_id"]], result["input"], result["output"]),
        "input_tokens": result["input"],
        "output_tokens": result["output"],
        "source": WORKER_USAGE,
        "native_receipt": observation_digest({"job": job["job"], "result": result, "text": text}),
    }


def binding(worker):
    return {
        "runtime": worker.adapter.name,
        "model": worker.model,
        "model_digest": worker.digest,
        "context": worker.context,
        "hardware": worker.hardware,
        "version": worker.version,
        "observe_local_nvidia": worker.observe_local_nvidia,
    }
