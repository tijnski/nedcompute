"""Canonical v1 envelopes, scoped signatures and genesis commitments."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ..post_quantum.signing import canonical

VERSION = "onegov-market/v1"
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
HEX32 = re.compile(r"[0-9a-f]{64}\Z")
MAX_AMOUNT = 2**53 - 1


class MarketRejected(ValueError):
    """Stable rejection reason. Submitted payloads are not included."""


def require(condition, reason):
    if not condition:
        raise MarketRejected(reason)


def fields(value, expected):
    require(type(value) is dict and value.keys() == set(expected.split()), "invalid_fields")


def ident(value):
    require(type(value) is str and IDENTIFIER.fullmatch(value), "invalid_identifier")
    return value


def integer(value, minimum=0, maximum=MAX_AMOUNT):
    require(type(value) is int and minimum <= value <= maximum, "invalid_integer")
    return value


def hex32(value):
    require(type(value) is str and HEX32.fullmatch(value), "invalid_digest")
    return value


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def world_commitment(world):
    def ordered_collection(value):
        if isinstance(value, frozenset):
            return sorted(value)
        raise TypeError("unsupported_world_value")

    raw = json.dumps(
        asdict(world),
        ensure_ascii=True,
        sort_keys=True,
        default=ordered_collection,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def read_json(raw):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "duplicate_json_key")
        return result

    return json.loads(raw, object_pairs_hook=pairs)


def signing_bytes(scope, chain, body):
    return b"OneGov/compute-market/v1\0" + scope.encode() + b"\0" + bytes.fromhex(chain) + canonical(body)


def sign(key, scope, chain, body):
    return key.sign(signing_bytes(scope, chain, body)).hex()


def verify(key, scope, chain, body, signature):
    require(type(signature) is str and len(signature) == 128, "invalid_signature")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
            bytes.fromhex(signature), signing_bytes(scope, chain, body)
        )
    except (ValueError, InvalidSignature):
        raise MarketRejected("invalid_signature") from None


def transaction(key, genesis, actor, nonce, kind, payload):
    body = {"actor": actor, "nonce": nonce, "kind": kind, "payload": payload}
    return {**body, "signature": sign(key, "transaction", digest(genesis), body)}
