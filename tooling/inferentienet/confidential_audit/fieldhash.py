"""Native field hashing and commitments for UsageBatchV1.

This is the Python reference for the layout in
``submissions/fairshare/zk-audit/circuit/layout.go``. The Poseidon2 instance is
loaded from the parameter files exported by the pinned Go prover, and agreement
with the Go native code and the circuit is checked by committed vectors.

Three notions are kept apart on purpose:

* an integrity hash (SHA-256 over canonical bytes) only detects modification;
* a hiding record commitment is ``TH(TAG_RECORD; domain, fields, blinding)``
  with a fresh uniformly random field element as blinding. It is binding under
  collision resistance and only *computationally* hiding, under the assumption
  that Poseidon2 with a secret uniform input behaves like a pseudorandom
  function. It is not a perfectly hiding commitment;
* the Groth16 proof has its own zero-knowledge property and randomness.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from functools import cache
from pathlib import Path

ARTIFACTS = Path(__file__).resolve().parents[3] / "submissions" / "fairshare" / "zk-audit"
PROFILE = "usage-batch-v1"
CURVES = ("bls12-381", "bn254")

TAG_RECORD, TAG_SOURCE, TAG_POLICY, TAG_ACC, TAG_BATCH, TAG_CONTENT = 1, 2, 3, 4, 5, 6

BITS_SEQ, BITS_TOKENS, BITS_UNITS, BITS_AMOUNT = 64, 32, 40, 60
BITS_SITE, BITS_MODEL, BITS_COEF, BITS_PRICE, BITS_GAP, BITS_TOTAL = 8, 8, 24, 24, 32, 80
UNIT_SCALE, PRICE_UNIT = 1_000_000, 100
NUM_PUBLIC = 7
PUBLIC_NAMES = ("domain", "policy_root", "source_root", "prev_acc", "new_acc", "batch_commitment", "gap_flag")

OUTCOMES = ("none", "completed", "partial", "failed", "cancelled", "rejected", "unknown")
SOURCES = ("unknown", "mock_token_estimate", "provider_reported", "independently_measured")
CLASSES = ("openbaar", "intern", "vertrouwelijk", "bijzonder")
RELATIONS = ("eigen", "federatie", "onderzoek", "commercieel")
TIERS = ("kritiek", "interactief", "batch")
TOTALS = (
    "attempts", "logical_jobs", "receipts", "completed", "partial", "failed", "cancelled", "rejected",
    "unknown_outcome", "billable", "unknown_usage_attempts", "units_mock_token_estimate",
    "units_provider_reported", "units_independently_measured", "input_tokens", "output_tokens",
    "charge", "adjustments", "adjustment_credit", "adjustment_debit", "policy_exceptions", "gap_records",
)  # fmt: skip
T = {name: index for index, name in enumerate(TOTALS)}

_OFFSETS = (
    ("is_adj", 1), ("first_attempt", 1), ("has_receipt", 1), ("billable", 1), ("has_content", 1),
    ("outcome", 3), ("source", 2), ("class", 2), ("relation", 2), ("tier", 2), ("site", BITS_SITE),
    ("model", BITS_MODEL), ("in_tokens", BITS_TOKENS), ("out_tokens", BITS_TOKENS), ("units", BITS_UNITS),
)  # fmt: skip
_LIMITS = {"outcome": len(OUTCOMES), "tier": len(TIERS)}
RECORD_FIELDS = frozenset(
    "is_adj first_attempt has_receipt has_content outcome source class relation tier site model "
    "in_tokens out_tokens units charge adj_credit adj_debit ref_plus1 "
    "evidence_hi evidence_lo content_c blinding".split()
)


class FieldError(ValueError):
    """Stable rejection code. Values are never included."""


def require(condition, code):
    if not condition:
        raise FieldError(code)


def uint(value, bits, code="record_field_out_of_range"):
    require(type(value) is int and 0 <= value < 1 << bits, code)
    return value


class Field:
    def __init__(self, curve):
        require(curve in CURVES, "unsupported_curve")
        params = json.loads((ARTIFACTS / "params" / f"poseidon2-{curve}.json").read_text())
        require(
            params["curve"] == curve
            and (params["width"], params["full_rounds"], params["partial_rounds"]) == (2, 6, 50)
            and params["sbox_degree"] == 5,
            "unsupported_hash_parameters",
        )
        self.curve = curve
        self.modulus = int(params["modulus"])
        keys = [[int(value) for value in row] for row in params["round_keys"]]
        require([len(row) for row in keys] == [2] * 3 + [1] * 50 + [2] * 3, "unsupported_hash_parameters")
        self._first, self._partial, self._last = keys[:3], [row[0] for row in keys[3:53]], keys[53:]

    def compress(self, left, right):
        """Poseidon2 width-2 feed-forward compression: right + P(left, right)[1]."""
        p = self.modulus
        total = left + right
        a, b = (total + left) % p, (total + right) % p
        for ka, kb in self._first:
            a, b = pow(a + ka, 5, p), pow(b + kb, 5, p)
            total = a + b
            a, b = (total + a) % p, (total + b) % p
        for key in self._partial:
            a = pow(a + key, 5, p)
            total = a + b
            a, b = (a + total) % p, (2 * b + total) % p
        for ka, kb in self._last:
            a, b = pow(a + ka, 5, p), pow(b + kb, 5, p)
            total = a + b
            a, b = (total + a) % p, (total + b) % p
        return (right + b) % p

    def element(self, value):
        """A canonical field element. Out-of-range integers are rejected, never reduced."""
        require(type(value) is int and 0 <= value < self.modulus, "invalid_field_element")
        return value

    def parse(self, text):
        require(
            type(text) is str and text.isascii() and text.isdigit() and len(text) <= 78
            and (text == "0" or text[0] != "0"),
            "invalid_field_element",
        )  # fmt: skip
        return self.element(int(text))

    def random(self):
        """Fresh uniform blinding from the operating system CSPRNG."""
        return secrets.randbelow(self.modulus)

    def tagged(self, tag, items):
        state = self.compress(0, tag)
        state = self.compress(state, len(items))
        for item in items:
            state = self.compress(state, self.element(item))
        return state

    # --- policy -----------------------------------------------------------------
    def policy_root(self, policy, capacity):
        rows = policy["rows"]
        require(
            type(policy["relations"]) is int and 0 <= policy["relations"] < 1 << 16
            and 0 < len(rows) <= capacity,
            "invalid_policy",
        )  # fmt: skip
        keys = [(row["site"], row["model"], row["tier"]) for row in rows]
        require(len(set(keys)) == len(keys), "duplicate_tariff_key")
        table = [pack_tariff(rows[min(index, len(rows) - 1)]) for index in range(capacity)]
        return self.tagged(TAG_POLICY, [self.parse(policy["version"]), policy["relations"], *table])

    # --- records ----------------------------------------------------------------
    def leaf(self, domain, record, seq):
        first, second = pack_record(record, seq)
        content = self.parse(record["content_c"])
        require(record["has_content"] or content == 0, "content_commitment_without_content")
        return self.tagged(
            TAG_RECORD,
            [domain, first, second, self.parse(record["evidence_hi"]), self.parse(record["evidence_lo"]),
             content, self.parse(record["blinding"])],
        )  # fmt: skip

    def source_root(self, domain, first_seq, gap, leaves, blinding, capacity):
        require(len(leaves) <= capacity, "batch_exceeds_capacity")
        padded = [*leaves, *([0] * (capacity - len(leaves)))]
        return self.tagged(
            TAG_SOURCE,
            [domain, uint(first_seq, BITS_SEQ), uint(gap, BITS_GAP), len(leaves), *padded, blinding],
        )

    def acc(self, domain, opening):
        totals = opening["totals"]
        require(len(totals) == len(TOTALS), "invalid_totals_length")
        return self.tagged(
            TAG_ACC,
            [domain, uint(opening["next_seq"], BITS_SEQ), uint(opening["batches"], BITS_SEQ),
             *(uint(value, BITS_TOTAL, "total_out_of_range") for value in totals), opening["blinding"]],
        )  # fmt: skip

    def batch_commitment(self, domain, first_seq, gap, count, totals, blinding):
        require(len(totals) == len(TOTALS), "invalid_totals_length")
        return self.tagged(TAG_BATCH, [domain, first_seq, gap, count, *totals, blinding])

    def content_commitment(self, domain, manifest_digest, blinding):
        """Commit to an authenticated job-manifest/content-reference digest (32 bytes)."""
        hi, lo = limbs(manifest_digest)
        return self.tagged(TAG_CONTENT, [domain, hi, lo, blinding])


@cache
def field(curve):
    return Field(curve)


def limbs(digest):
    """Explicit, lossless byte-to-field encoding of a 32-byte digest: two 128-bit limbs."""
    require(type(digest) is bytes and len(digest) == 32, "invalid_digest")
    return int.from_bytes(digest[:16], "big"), int.from_bytes(digest[16:], "big")


def domain_element(context):
    """The public domain separator: 248 bits of SHA-256 over the canonical context.

    The truncation to 31 bytes is explicit and part of the specification; it keeps
    the value below both supported moduli without any modular reduction.
    """
    raw = json.dumps(context, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return int.from_bytes(hashlib.sha256(b"OneGov/confidential-audit/domain/v1\0" + raw).digest()[:31], "big")


def billable(record):
    return int(not record["is_adj"] and record["outcome"] in (1, 2) and record["source"] != 0)


def pack_tariff(row):
    require(set(row) == {"site", "model", "tier", "coef_in", "coef_out", "price"}, "invalid_tariff_entry")
    require(type(row["tier"]) is int and 0 <= row["tier"] < len(TIERS), "invalid_tariff_entry")
    code = "invalid_tariff_entry"
    return (
        uint(row["site"], BITS_SITE, code)
        | uint(row["model"], BITS_MODEL, code) << 8
        | row["tier"] << 16
        | uint(row["coef_in"], BITS_COEF, code) << 18
        | uint(row["coef_out"], BITS_COEF, code) << 42
        | uint(row["price"], BITS_PRICE, code) << 66
    )


def pack_record(record, seq):
    """Injective packing of the committed integer fields into two words."""
    require(type(record) is dict and record.keys() == RECORD_FIELDS, "invalid_record_fields")
    first, offset = uint(seq, BITS_SEQ), BITS_SEQ
    values = {**record, "billable": billable(record)}
    for name, bits in _OFFSETS:
        value = uint(values[name], bits)
        require(value < _LIMITS.get(name, 1 << bits), "record_field_out_of_range")
        first |= value << offset
        offset += bits
    second = (
        uint(record["charge"], BITS_AMOUNT)
        | uint(record["adj_credit"], BITS_AMOUNT) << BITS_AMOUNT
        | uint(record["adj_debit"], BITS_AMOUNT) << 2 * BITS_AMOUNT
        | uint(record["ref_plus1"], BITS_SEQ) << 3 * BITS_AMOUNT
    )
    return first, second


def tariff_entry(policy, record):
    for row in policy["rows"]:
        if (row["site"], row["model"], row["tier"]) == (record["site"], record["model"], record["tier"]):
            return row
    raise FieldError("tariff_entry_missing")


def accounting_units(entry, in_tokens, out_tokens):
    """Integer form of onchain_market.market.accounting_units."""
    return (entry["coef_in"] * in_tokens + entry["coef_out"] * out_tokens + UNIT_SCALE - 1) // UNIT_SCALE


def charge(entry, units):
    """Same rounding as onchain_market.market.credits."""
    return (units * entry["price"] + PRICE_UNIT - 1) // PRICE_UNIT


def check_record(policy, record):
    """Every rule here is also a circuit constraint. Raises a stable code when violated."""
    pack_record(record, 0)
    adjustment, known = bool(record["is_adj"]), record["source"] != 0
    if adjustment:
        require(
            record["outcome"] == 0 and not known
            and not (record["first_attempt"] or record["has_receipt"] or record["has_content"])
            and not (record["adj_credit"] and record["adj_debit"]),
            "invalid_adjustment",
        )  # fmt: skip
    else:
        require(
            record["outcome"] != 0
            and not (record["adj_credit"] or record["adj_debit"] or record["ref_plus1"]),
            "invalid_attempt",
        )
    if not known:
        require(
            not (record["in_tokens"] or record["out_tokens"] or record["units"]), "unknown_usage_has_value"
        )
    else:
        entry = tariff_entry(policy, record)
        require(
            record["units"] == accounting_units(entry, record["in_tokens"], record["out_tokens"]),
            "units_do_not_follow_tariff",
        )
        if billable(record):
            require(record["charge"] == charge(entry, record["units"]), "charge_does_not_follow_tariff")
    require(billable(record) or record["charge"] == 0, "charge_without_billable_event")


def batch_totals(policy, records, gap=0):
    """The documented job/attempt accounting semantics over one ordered batch."""
    totals = [0] * len(TOTALS)
    totals[T["gap_records"]] = gap
    for record in records:
        check_record(policy, record)
        if record["is_adj"]:
            totals[T["adjustments"]] += 1
            totals[T["adjustment_credit"]] += record["adj_credit"]
            totals[T["adjustment_debit"]] += record["adj_debit"]
            continue
        totals[T["attempts"]] += 1
        totals[T["logical_jobs"]] += record["first_attempt"]
        totals[T["receipts"]] += record["has_receipt"]
        totals[T["completed"] + record["outcome"] - 1] += 1
        totals[T["billable"]] += billable(record)
        if record["source"] == 0:
            totals[T["unknown_usage_attempts"]] += 1
        else:
            totals[T["units_mock_token_estimate"] + record["source"] - 1] += record["units"]
        totals[T["input_tokens"]] += record["in_tokens"]
        totals[T["output_tokens"]] += record["out_tokens"]
        totals[T["charge"]] += record["charge"]
        allowed = policy["relations"] >> (record["class"] * 4 + record["relation"]) & 1
        if record["outcome"] != OUTCOMES.index("rejected") and not allowed:
            totals[T["policy_exceptions"]] += 1
    return totals


def zero_opening():
    """The public opening of a stream's genesis accumulator: all zero, blinding zero."""
    return {"next_seq": 0, "batches": 0, "totals": [0] * len(TOTALS), "blinding": 0}


def circuit_id(curve, rows, tariff_rows, label=None):
    """The circuit's shape, optionally followed by ``_<setup label>``."""
    base = f"{PROFILE}.{curve}.groth16.n{rows}.t{tariff_rows}"
    return base if label is None else f"{base}_{label}"
