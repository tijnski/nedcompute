"""Strict, versioned dual signatures. No classical fallback."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey, MLDSA65PublicKey

HYBRID_V1 = "onegov-ed25519-mldsa65-v1"
SCHEMA = "onegov-signing-envelope-v1"
KINDS = frozenset(
    {
        "organisation_identity",
        "capacity_query",
        "capacity_announcement",
        "inference_request",
        "inference_receipt",
        "checkpoint",
    }
)
DOMAIN = b"OneGov/federation/signing/v1\x00"
KEY_DOMAIN = b"OneGov/federation/key-id/v1\x00"
MAX_WIRE = 65536
MAX_TTL = 300
MAX_SKEW = 5
MAX_INTEGER = 2**53 - 1
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
KEY_ID = re.compile(r"[0-9a-f]{96}\Z")
FIELDS = frozenset(
    {
        "schema",
        "profile",
        "issuer",
        "audience",
        "kind",
        "message_id",
        "sequence",
        "issued_at",
        "expires_at",
        "key_id",
        "payload",
        "signatures",
    }
)


class Rejected(ValueError):
    """Untrusted input was rejected. Messages contain no submitted content."""


def _token(value: Any) -> str:
    if type(value) is not str or not TOKEN.fullmatch(value):
        raise Rejected("invalid_identifier")
    return value


def _integer(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MAX_INTEGER:
        raise Rejected("invalid_integer")
    return value


def _now(now: int | None) -> int:
    return _integer(int(time.time()) if now is None else now)


def _tree(value: Any, depth: int = 0) -> None:
    # Integers only (safe across JS/Python); money must be integer micro-EUR
    # or a schema-defined decimal string. No implicit float conversion.
    if depth > 12:
        raise Rejected("payload_depth")
    if type(value) is dict:
        for key, child in value.items():
            _token(key)
            _tree(child, depth + 1)
    elif type(value) is list:
        for child in value:
            _tree(child, depth + 1)
    elif type(value) is str:
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeError:
            raise Rejected("invalid_unicode") from None
    elif type(value) is int:
        if not -MAX_INTEGER <= value <= MAX_INTEGER:
            raise Rejected("invalid_integer")
    elif value is not None and type(value) is not bool:
        raise Rejected("unsupported_json_type")


def canonical(value: Any, *, max_bytes: int = MAX_WIRE) -> bytes:
    _tree(value)
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(encoded) > max_bytes:
        raise Rejected("wire_too_large")
    return encoded


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise Rejected("duplicate_json_key")
        result[key] = value
    return result


def _decode(raw: bytes) -> dict[str, Any]:
    if type(raw) is not bytes or len(raw) > MAX_WIRE:
        raise Rejected("invalid_wire")
    try:
        envelope = json.loads(raw.decode("ascii"), object_pairs_hook=_unique_pairs)
        if type(envelope) is not dict or canonical(envelope) != raw:
            raise Rejected("noncanonical_wire")
    except (UnicodeError, RecursionError, ValueError):
        raise Rejected("malformed_or_noncanonical_wire") from None
    if set(envelope) != FIELDS:
        raise Rejected("invalid_envelope_fields")
    return envelope


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(value: Any, size: int) -> bytes:
    if type(value) is not str or len(value) != 4 * ((size + 2) // 3):
        raise Rejected("invalid_signature_size")
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        raise Rejected("invalid_base64") from None
    if len(raw) != size or _b64(raw) != value:
        raise Rejected("invalid_base64_or_size")
    return raw


def _validate_header(body: dict[str, Any]) -> None:
    if body["schema"] != SCHEMA or body["profile"] != HYBRID_V1:
        raise Rejected("unsupported_profile_or_schema")
    if type(body["kind"]) is not str or body["kind"] not in KINDS:
        raise Rejected("invalid_kind")
    for field_name in ("issuer", "audience", "message_id"):
        _token(body[field_name])
    if type(body["key_id"]) is not str or not KEY_ID.fullmatch(body["key_id"]):
        raise Rejected("invalid_key_id")
    _integer(body["sequence"])
    issued = _integer(body["issued_at"])
    expires = _integer(body["expires_at"])
    if not 0 < expires - issued <= MAX_TTL:
        raise Rejected("invalid_validity_interval")
    if type(body["payload"]) is not dict:
        raise Rejected("invalid_payload")


def _signed_bytes(body: dict[str, Any]) -> bytes:
    _validate_header(body)
    return DOMAIN + canonical(body)


@dataclass(frozen=True)
class HybridPublicKey:
    organisation: str
    ed25519: bytes
    mldsa65: bytes

    def __post_init__(self) -> None:
        _token(self.organisation)
        if type(self.ed25519) is not bytes or len(self.ed25519) != 32:
            raise Rejected("invalid_ed25519_public_key")
        if type(self.mldsa65) is not bytes or len(self.mldsa65) != 1952:
            raise Rejected("invalid_mldsa65_public_key")
        # Use the library's raw key import, never user-supplied algorithm labels.
        Ed25519PublicKey.from_public_bytes(self.ed25519)
        MLDSA65PublicKey.from_public_bytes(self.mldsa65)

    @property
    def key_id(self) -> str:
        return hashlib.sha384(
            KEY_DOMAIN
            + HYBRID_V1.encode("ascii")
            + b"\x00"
            + self.organisation.encode("ascii")
            + b"\x00"
            + self.ed25519
            + self.mldsa65
        ).hexdigest()


@dataclass(frozen=True, repr=False)
class HybridSigner:
    organisation: str
    _ed: Ed25519PrivateKey = field(repr=False)
    _pq: MLDSA65PrivateKey = field(repr=False)

    def __post_init__(self) -> None:
        _token(self.organisation)
        if not isinstance(self._ed, Ed25519PrivateKey) or not isinstance(self._pq, MLDSA65PrivateKey):
            raise Rejected("incorrect_private_key_types")

    @classmethod
    def generate(cls, organisation: str) -> HybridSigner:
        _token(organisation)
        # Raises if the installed backend cannot provide ML-DSA.
        return cls(organisation, Ed25519PrivateKey.generate(), MLDSA65PrivateKey.generate())

    @property
    def public_key(self) -> HybridPublicKey:
        return HybridPublicKey(
            self.organisation,
            self._ed.public_key().public_bytes_raw(),
            self._pq.public_key().public_bytes_raw(),
        )

    def sign(
        self,
        *,
        kind: str,
        audience: str,
        message_id: str,
        sequence: int,
        payload: dict[str, Any],
        issued_at: int,
        expires_at: int,
    ) -> bytes:
        body = {
            "schema": SCHEMA,
            "profile": HYBRID_V1,
            "issuer": self.organisation,
            "audience": audience,
            "kind": kind,
            "message_id": message_id,
            "sequence": sequence,
            "issued_at": issued_at,
            "expires_at": expires_at,
            "key_id": self.public_key.key_id,
            "payload": payload,
        }
        data = _signed_bytes(body)
        body["signatures"] = {"ed25519": _b64(self._ed.sign(data)), "mldsa65": _b64(self._pq.sign(data))}
        return canonical(body)


def verify_signature(
    wire: bytes,
    public_key: HybridPublicKey,
    *,
    expected_kind: str,
    expected_issuer: str,
    expected_audience: str,
) -> dict[str, Any]:
    """Cryptographic verification only. NOT sufficient for live acceptance."""
    envelope = _decode(wire)
    sigs = envelope.pop("signatures")
    data = _signed_bytes(envelope)
    if (
        envelope["issuer"] != expected_issuer
        or envelope["issuer"] != public_key.organisation
        or envelope["kind"] != expected_kind
        or envelope["audience"] != expected_audience
        or envelope["key_id"] != public_key.key_id
    ):
        raise Rejected("unexpected_signing_context")
    if type(sigs) is not dict or set(sigs) != {"ed25519", "mldsa65"}:
        raise Rejected("missing_or_unexpected_signature")
    ed, pq = _unb64(sigs["ed25519"], 64), _unb64(sigs["mldsa65"], 3309)
    try:
        Ed25519PublicKey.from_public_bytes(public_key.ed25519).verify(ed, data)
        MLDSA65PublicKey.from_public_bytes(public_key.mldsa65).verify(pq, data)
    except (InvalidSignature, ValueError):
        raise Rejected("invalid_dual_signature") from None
    return envelope


class HybridRegistry:
    """Trusted local operator registry + durable per-receiver replay state.

    SQLite transactions serialize key changes and live message acceptance.
    This is not a distributed consensus registry; replicas need an integration policy.
    """

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path == ":memory:":
            raise ValueError("use a durable database path")
        path_obj = Path(self.path)
        if path_obj.is_symlink():
            raise ValueError("registry cannot be a symlink")
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        if not path_obj.is_file() or (os.name == "posix" and path_obj.stat().st_mode & 0o077):
            raise ValueError("registry must be an owner-only regular file")
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS key_records (
                key_id TEXT PRIMARY KEY, org TEXT NOT NULL, ed BLOB NOT NULL UNIQUE, pq BLOB NOT NULL UNIQUE,
                active_from INTEGER NOT NULL, status TEXT NOT NULL,
                retired_at INTEGER, revoked_at INTEGER, CHECK(status IN ('active','retired','revoked')))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS active_org
                ON key_records(org) WHERE status = 'active'""")
            db.execute("""CREATE TABLE IF NOT EXISTS sequences (
                org TEXT, kind TEXT, audience TEXT, highest INTEGER NOT NULL,
                PRIMARY KEY(org, kind, audience))""")
            db.execute("""CREATE TABLE IF NOT EXISTS messages (
                org TEXT, kind TEXT, audience TEXT, message_id TEXT,
                PRIMARY KEY(org, kind, audience, message_id))""")

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _insert(db: sqlite3.Connection, public_key: HybridPublicKey, now: int) -> None:
        try:
            db.execute(
                "INSERT INTO key_records VALUES (?,?,?,?,?,'active',NULL,NULL)",
                (
                    public_key.key_id,
                    public_key.organisation,
                    public_key.ed25519,
                    public_key.mldsa65,
                    now,
                ),
            )
        except sqlite3.IntegrityError:
            raise Rejected("key_already_registered_or_active_org") from None

    def register(self, public_key: HybridPublicKey, *, now: int | None = None) -> None:
        """Trusted operator bootstrap only; never auto-enrol from a signed message."""
        with self._transaction() as db:
            if db.execute("SELECT 1 FROM key_records WHERE org=?", (public_key.organisation,)).fetchone():
                raise Rejected("organisation_already_enrolled_use_rotation")
            self._insert(db, public_key, _now(now))

    def rotate(
        self, organisation: str, expected_old_key_id: str, new_key: HybridPublicKey, *, now: int | None = None
    ) -> None:
        now = _now(now)
        if organisation != new_key.organisation:
            raise Rejected("rotation_wrong_organisation")
        with self._transaction() as db:
            row = db.execute(
                "SELECT active_from, status FROM key_records WHERE org=? AND key_id=?",
                (organisation, expected_old_key_id),
            ).fetchone()
            if row is None or row[1] != "active" or now < row[0]:
                raise Rejected("rotation_requires_current_key")
            db.execute(
                "UPDATE key_records SET status='retired',retired_at=? WHERE key_id=?",
                (now, expected_old_key_id),
            )
            self._insert(db, new_key, now)

    def revoke(self, organisation: str, key_id: str, *, now: int | None = None) -> None:
        now = _now(now)
        with self._transaction() as db:
            changed = db.execute(
                """UPDATE key_records SET status='revoked',revoked_at=?
                WHERE org=? AND key_id=? AND status != 'revoked' AND active_from<=?""",
                (now, organisation, key_id, now),
            ).rowcount
            if changed != 1:
                raise Rejected("unknown_or_already_revoked_key")

    def verify_and_accept(
        self,
        wire: bytes,
        *,
        expected_kind: str,
        expected_issuer: str,
        expected_audience: str,
        now: int | None = None,
        validate_payload: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Accept exactly once in this registry, after both signatures and freshness."""
        with self._transaction() as db:
            return self._accept_in_transaction(
                db,
                wire,
                expected_kind=expected_kind,
                expected_issuer=expected_issuer,
                expected_audience=expected_audience,
                now=now,
                validate_payload=validate_payload,
            )

    def _accept_in_transaction(
        self,
        db: sqlite3.Connection,
        wire: bytes,
        *,
        expected_kind: str,
        expected_issuer: str,
        expected_audience: str,
        now: int | None = None,
        validate_payload: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Internal seam: caller owns the immediate transaction on this registry DB."""
        if not db.in_transaction:
            raise RuntimeError("active registry transaction required")
        now = _now(now)
        header = _decode(wire)
        _validate_header(header)
        if header["issuer"] != expected_issuer:
            raise Rejected("unexpected_issuer")
        row = db.execute(
            "SELECT ed,pq,active_from,status FROM key_records WHERE key_id=? AND org=?",
            (header["key_id"], expected_issuer),
        ).fetchone()
        if row is None or row[3] != "active":
            raise Rejected("unknown_retired_or_revoked_key")
        body = verify_signature(
            wire,
            HybridPublicKey(expected_issuer, row[0], row[1]),
            expected_kind=expected_kind,
            expected_issuer=expected_issuer,
            expected_audience=expected_audience,
        )
        if (
            now < row[2]
            or body["issued_at"] < row[2]
            or body["issued_at"] > now + MAX_SKEW
            or body["expires_at"] <= now
        ):
            raise Rejected("stale_future_or_pre_activation")
        if validate_payload is not None:
            validate_payload(body)
        scope = (expected_issuer, expected_kind, expected_audience)
        highest = db.execute(
            "SELECT highest FROM sequences WHERE org=? AND kind=? AND audience=?", scope
        ).fetchone()
        if highest is not None and body["sequence"] <= highest[0]:
            raise Rejected("replayed_or_out_of_order_sequence")
        try:
            db.execute("INSERT INTO messages VALUES (?,?,?,?)", (*scope, body["message_id"]))
        except sqlite3.IntegrityError:
            raise Rejected("duplicate_message_id") from None
        db.execute(
            """INSERT INTO sequences VALUES (?,?,?,?)
            ON CONFLICT(org,kind,audience) DO UPDATE SET highest=excluded.highest""",
            (*scope, body["sequence"]),
        )
        return body
