"""Versioned private audit record and its canonical serialization.

``onegov-audit-record/v1`` is a positional, typed binary encoding. Field order
is fixed, every integer has a fixed big-endian width, every enum is range
checked, text is a restricted ASCII token with a length prefix, and an optional
value is one presence byte followed by the value. "Unknown" is encoded as
*absent*: an absent usage counter is not a zero counter. Because the layout is
positional there is no way to express a duplicate or an unknown field; the
dictionary form must have exactly the schema's keys. Decoding rejects trailing
bytes and any input that does not re-encode to itself. There is no floating
point anywhere in the accounting.

The record holds only what an authorized auditor needs: who (organisation and
an optional requester reference), which job and attempt, where and with which
model, under which policy and tariff, the outcome, the usage with its
measurement source, the charge or adjustment, the native authenticated evidence
with its verification context, and the retention clock. Prompts and outputs are
not part of the record. An optional content reference is a commitment to a
separately encrypted, separately expiring manifest.
"""

from __future__ import annotations

import hashlib
import re
import struct
import uuid

from . import fieldhash as fh
from .profile import RECORD_SCHEMA

MAGIC = b"OGAR\x01"
EVIDENCE_DOMAIN = b"OneGov/confidential-audit/evidence/v1\0"
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
MAX_RECEIPT = 16384
MAX_RECORD = 32768

# How a row is supported: an executor's hybrid-signed receipt, the origin
# gateway's own durable lifecycle record, or an authorization of an adjustment.
EVIDENCE = ("executor_hybrid_receipt", "origin_lifecycle_record", "adjustment_authorization")

SCHEMA = (
    ("network", "str"),
    ("origin", "str"),
    ("requester", "opt_str"),
    ("job", "uuid"),
    ("attempt", "uuid"),
    ("kind", "u8"),
    ("first_attempt", "u8"),
    ("executor", "opt_str"),
    ("site", "opt_str"),
    ("model", "opt_str"),
    ("classification", "u8"),
    ("tier", "u8"),
    ("task", "str"),
    ("relation", "u8"),
    ("policy_version", "str"),
    ("tariff_version", "str"),
    ("outcome", "u8"),
    ("source", "u8"),
    ("in_tokens", "opt_u32"),
    ("out_tokens", "opt_u32"),
    ("units", "opt_u64"),
    ("charge", "opt_u64"),
    ("adj_credit", "u64"),
    ("adj_debit", "u64"),
    ("ref_seq", "opt_u64"),
    ("evidence_kind", "u8"),
    ("receipt", "opt_bytes"),
    ("receipt_key", "opt_str"),
    ("accepted_at", "opt_u64"),
    ("first_persisted_at", "u64"),
    ("deadline", "u64"),
    ("content_manifest", "opt_bytes32"),
    ("content_purpose", "opt_str"),
    ("content_blinding", "opt_bytes32"),
)
FIELDS = frozenset(name for name, _ in SCHEMA)
LIMITS = {
    "kind": 2,
    "first_attempt": 2,
    "classification": len(fh.CLASSES),
    "tier": len(fh.TIERS),
    "relation": len(fh.RELATIONS),
    "outcome": len(fh.OUTCOMES),
    "source": len(fh.SOURCES),
    "evidence_kind": len(EVIDENCE),
}
WIDTH = {"u8": (">B", 1), "u32": (">I", 4), "u64": (">Q", 8)}


class RecordError(ValueError):
    """Stable rejection code. Field values are never included."""


def require(condition, code):
    if not condition:
        raise RecordError(code)


def _encode(kind, value):
    if kind.startswith("opt_"):
        return b"\x00" if value is None else b"\x01" + _encode(kind[4:], value)
    if kind in WIDTH:
        code, size = WIDTH[kind]
        require(type(value) is int and 0 <= value < 1 << (8 * size), "invalid_record_integer")
        return struct.pack(code, value)
    if kind == "str":
        require(type(value) is str and TOKEN.fullmatch(value), "invalid_record_text")
        raw = value.encode("ascii")
        return struct.pack(">H", len(raw)) + raw
    if kind == "uuid":
        try:
            require(type(value) is str and str(uuid.UUID(value)) == value, "invalid_record_identifier")
        except ValueError:
            raise RecordError("invalid_record_identifier") from None
        return uuid.UUID(value).bytes
    if kind == "bytes32":
        require(type(value) is bytes and len(value) == 32, "invalid_record_bytes")
        return value
    require(kind == "bytes" and type(value) is bytes and len(value) <= MAX_RECEIPT, "invalid_record_bytes")
    return struct.pack(">I", len(value)) + value


def _decode(kind, raw, offset):
    def take(size):
        require(offset + size <= len(raw), "truncated_record")
        return raw[offset : offset + size], offset + size

    if kind.startswith("opt_"):
        flag, offset = take(1)
        require(flag in (b"\x00", b"\x01"), "noncanonical_record")
        return (None, offset) if flag == b"\x00" else _decode(kind[4:], raw, offset)
    if kind in WIDTH:
        code, size = WIDTH[kind]
        data, offset = take(size)
        return struct.unpack(code, data)[0], offset
    if kind == "str":
        data, offset = take(2)
        data, offset = take(struct.unpack(">H", data)[0])
        try:
            text = data.decode("ascii")
        except UnicodeError:
            raise RecordError("invalid_record_text") from None
        require(TOKEN.fullmatch(text), "invalid_record_text")
        return text, offset
    if kind == "uuid":
        data, offset = take(16)
        return str(uuid.UUID(bytes=data)), offset
    if kind == "bytes32":
        return take(32)
    data, offset = take(4)
    size = struct.unpack(">I", data)[0]
    require(size <= MAX_RECEIPT, "invalid_record_bytes")
    return take(size)


def validate(record):
    """Semantic rules of the schema, independent of any tariff."""
    require(type(record) is dict and record.keys() == FIELDS, "invalid_record_fields")
    for name, limit in LIMITS.items():
        require(type(record[name]) is int and 0 <= record[name] < limit, "invalid_record_enum")
    usage = [record[name] for name in ("in_tokens", "out_tokens", "units")]
    known = record["source"] != 0
    # Unknown usage is absent, never zero; known usage is fully present.
    require(
        all(value is not None for value in usage) if known else all(v is None for v in usage),
        "usage_presence",
    )
    adjustment = record["kind"] == 1
    require(adjustment == (record["outcome"] == 0), "kind_outcome_mismatch")
    require(adjustment or not (record["adj_credit"] or record["adj_debit"] or record["ref_seq"] is not None),
            "attempt_carries_adjustment")  # fmt: skip
    require(not adjustment or (not known and not record["first_attempt"]), "adjustment_carries_usage")
    require(record["charge"] is None or known, "charge_without_usage")
    receipt = record["evidence_kind"] == 0
    require(receipt == (record["receipt"] is not None), "evidence_presence")
    require(receipt == (record["receipt_key"] is not None) == (record["accepted_at"] is not None),
            "evidence_presence")  # fmt: skip
    content = [
        record[name] is not None for name in ("content_manifest", "content_purpose", "content_blinding")
    ]
    require(all(content) or not any(content), "content_presence")
    require(record["deadline"] >= record["first_persisted_at"], "invalid_retention")
    return record


def encode(record):
    """Canonical bytes of a validated record."""
    validate(record)
    raw = MAGIC + b"".join(_encode(kind, record[name]) for name, kind in SCHEMA)
    require(len(raw) <= MAX_RECORD, "record_too_large")
    return raw


def decode(raw):
    """Strict inverse of ``encode``: no trailing bytes, no alternative encodings."""
    require(
        type(raw) is bytes and len(raw) <= MAX_RECORD and raw[: len(MAGIC)] == MAGIC, "unsupported_record"
    )
    record, offset = {}, len(MAGIC)
    for name, kind in SCHEMA:
        record[name], offset = _decode(kind, raw, offset)
    require(offset == len(raw), "trailing_record_bytes")
    require(encode(record) == raw, "noncanonical_record")
    return record


def evidence_digest(raw):
    """Integrity hash of the full canonical record. It detects change; it hides nothing."""
    return hashlib.sha256(EVIDENCE_DOMAIN + raw).digest()


def project(record, codes):
    """The circuit-visible projection of a record, without evidence or blinding."""
    validate(record)

    def code(table, name):
        if name is None:
            return 0
        require(name in table, "unknown_catalogue_entry")
        return table[name]

    return {
        "is_adj": record["kind"],
        "first_attempt": record["first_attempt"],
        "has_receipt": int(record["evidence_kind"] == 0),
        "has_content": int(record["content_manifest"] is not None),
        "outcome": record["outcome"],
        "source": record["source"],
        "class": record["classification"],
        "relation": record["relation"],
        "tier": record["tier"],
        "site": code(codes["sites"], record["site"]),
        "model": code(codes["models"], record["model"]),
        "in_tokens": record["in_tokens"] or 0,
        "out_tokens": record["out_tokens"] or 0,
        "units": record["units"] or 0,
        "charge": record["charge"] or 0,
        "adj_credit": record["adj_credit"],
        "adj_debit": record["adj_debit"],
        "ref_plus1": 0 if record["ref_seq"] is None else record["ref_seq"] + 1,
    }


def circuit_record(record, codes, curve, domain, blinding):
    """Bind the private evidence, the normalized fields and the content reference consistently."""
    field = fh.field(curve)
    hi, lo = fh.limbs(evidence_digest(encode(record)))
    content = 0
    if record["content_manifest"] is not None:
        content = field.content_commitment(
            domain,
            record["content_manifest"],
            field.element(int.from_bytes(record["content_blinding"], "big")),
        )
    return {
        **project(record, codes),
        "evidence_hi": str(hi),
        "evidence_lo": str(lo),
        "content_c": str(content),
        "blinding": str(field.element(blinding)),
    }


def seal(record, blinding):
    """The private opening stored in the vault: canonical record followed by its blinding."""
    raw = encode(record)
    return struct.pack(">I", len(raw)) + raw + blinding.to_bytes(32, "big")


def unseal(blob):
    require(type(blob) is bytes and len(blob) >= 36, "invalid_opening")
    size = struct.unpack(">I", blob[:4])[0]
    require(len(blob) == 4 + size + 32, "invalid_opening")
    return decode(blob[4 : 4 + size]), int.from_bytes(blob[4 + size :], "big")


SCHEMA_ID = RECORD_SCHEMA
