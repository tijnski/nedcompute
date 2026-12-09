"""Canonical v1 envelopes, scoped signatures and genesis commitments."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PublicKey

from ..post_quantum.signing import canonical

VERSION = "onegov-market/v1"
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
HEX32 = re.compile(r"[0-9a-f]{64}\Z")
MAX_AMOUNT = 2**53 - 1
LOWER_HEX = re.compile(r"[0-9a-f]*\Z")
ED25519_SIGNATURE = 64
MLDSA65_PUBLIC_KEY = 1952
MLDSA65_SIGNATURE = 3309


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


def sign_hybrid(key, pq_key, scope, chain, body):
    """Ed25519 and ML-DSA-65 over the same domain-separated bytes. Neither half is valid alone."""
    data = signing_bytes(scope, chain, body)
    return {"ed25519": key.sign(data).hex(), "mldsa65": pq_key.sign(data).hex()}


def verify_hybrid(key, pq_key, scope, chain, body, signature):
    """Both signatures must verify. A classical signature is not accepted in place of the pair."""
    require(
        type(signature) is dict
        and signature.keys() == {"ed25519", "mldsa65"}
        and type(signature["ed25519"]) is str
        and len(signature["ed25519"]) == 2 * ED25519_SIGNATURE
        and type(signature["mldsa65"]) is str
        and len(signature["mldsa65"]) == 2 * MLDSA65_SIGNATURE
        # One encoding per signature: lower-case hexadecimal only.
        and LOWER_HEX.fullmatch(signature["ed25519"])
        and LOWER_HEX.fullmatch(signature["mldsa65"]),
        "invalid_signature",
    )
    data = signing_bytes(scope, chain, body)
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
            bytes.fromhex(signature["ed25519"]), data
        )
        MLDSA65PublicKey.from_public_bytes(bytes.fromhex(pq_key)).verify(
            bytes.fromhex(signature["mldsa65"]), data
        )
    except (ValueError, InvalidSignature):
        raise MarketRejected("invalid_signature") from None


def pq_fingerprint(pq_key):
    """What an actor record stores of an ML-DSA-65 key: its SHA-256, so that the state stays small."""
    return hashlib.sha256(pq_key.public_key().public_bytes_raw()).hexdigest()


def transaction(key, genesis, actor, nonce, kind, payload):
    """Sign one transaction. An (Ed25519, ML-DSA-65) key pair signs with both and carries the public key."""
    body = {"actor": actor, "nonce": nonce, "kind": kind, "payload": payload}
    chain = digest(genesis)
    if type(key) is not tuple:
        return {**body, "signature": sign(key, "transaction", chain, body)}
    classical, pq_key = key
    signature = sign_hybrid(classical, pq_key, "transaction", chain, body)
    return {**body, "signature": {**signature, "pq_key": pq_key.public_key().public_bytes_raw().hex()}}


def verify_transaction(actor, chain, body, signature):
    """Verify a transaction under the keys registered for its actor.

    An actor registered with a post-quantum key fingerprint (``pq``) signs with both keys,
    always: a classical signature of that actor is refused. The ML-DSA-65 public key travels
    with the transaction and must match the fingerprint.
    """
    if "pq" not in actor:
        verify(actor["key"], "transaction", chain, body, signature)
        return
    require(
        type(signature) is dict
        and signature.keys() == {"ed25519", "mldsa65", "pq_key"}
        and type(signature["pq_key"]) is str
        and len(signature["pq_key"]) == 2 * MLDSA65_PUBLIC_KEY
        and LOWER_HEX.fullmatch(signature["pq_key"]),
        "invalid_signature",
    )
    try:
        fingerprint = hashlib.sha256(bytes.fromhex(signature["pq_key"])).hexdigest()
    except ValueError:
        raise MarketRejected("invalid_signature") from None
    require(fingerprint == actor["pq"], "invalid_signature")
    pair = {"ed25519": signature["ed25519"], "mldsa65": signature["mldsa65"]}
    verify_hybrid(actor["key"], signature["pq_key"], "transaction", chain, body, pair)
