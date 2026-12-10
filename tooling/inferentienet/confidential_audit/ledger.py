"""State machine of the confidential-audit ledger profile ``onegov-audit/v1``.

This profile runs on the existing permissioned quorum log, under its own
genesis and therefore its own chain identifier. It has no per-job transaction.
A broadly replicated record carries only: an organisation-level stream, an
epoch number, a hiding source commitment with its registrar attestation, hiding
accumulator and batch commitments, one public gap bit, and a proof. Counts,
totals, identifiers, timestamps of individual jobs, blob locations and
commitment openings never enter a transaction. Aggregate totals become public
only through an explicit disclosure that meets the cohort policy.

Invariant ownership:

* native receipt verification, normalization, idempotent registration and
  logical job/attempt identity belong to the registrar (``journal.py``);
* accounting arithmetic, ranges, padding, ordering and exact interval coverage
  belong to the circuit;
* this state machine binds the public statement to authenticated state: the
  governed key, the governed policy root, the attested source commitment, the
  stream domain and the previous accumulator, and it advances each epoch once.
"""

from __future__ import annotations

import base64
import hashlib
import re
from copy import deepcopy

from ..onchain_market.protocol import (
    MarketRejected,
    canonical,
    digest,
    fields,
    ident,
    integer,
    require,
    verify_transaction,
)
from ..post_quantum.signing import HybridPublicKey, verify_signature
from . import fieldhash as fh
from . import prover
from .profile import LEDGER, MIN_COHORT, PROFILE, circuit_policy, stream_domain
from .replica import label

VERSION = LEDGER
ROLES = ("registrar", "prover", "auditor", "governor")
APPROVALS = 3
MAX_CIRCUITS = 8
MAX_OPEN_PROPOSALS = 16
PROPOSAL_TTL_MS = 7 * 24 * 3600 * 1000
POLICY_GRACE_MS = 3_600_000
MAX_VK_TEXT = 4096
PROPOSALS_PER_ORGANISATION = 4
MAX_POLICY_SOURCE = 4096
MAX_REVISION = 2**31 - 1
# Encrypted replicas: at most 720 hours, the retention bound of the private records themselves.
MAX_BLOB_RETENTION_MS = 30 * 24 * 3600 * 1000
MIN_BLOB_LIFETIME_MS = 60_000
MAX_BLOBS_PER_RETENTION = 4096
BLOB_RULE_FIELDS = {"size", "retention_ms", "min_lifetime_ms", "max_per_retention"}
MIN_BLOB = 1024
MAX_BLOB = 1 << 20
# Soft limit on the canonical state, well below the quorum log's hard 65,536 bytes, so that
# no accepted transaction can leave the ledger unable to accept a corrective one.
STATE_LIMIT = 56_000
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
LABEL = re.compile(r"[a-z0-9-]{1,32}\Z")
CIRCUIT_FIELDS = "curve scheme rows tariff_rows vk vk_sha256 cs_sha256 setup active_from_ms"
MAX_DECIMAL = 78


def element(curve, text):
    """A canonical decimal field element from a transaction. Reduction is never implicit."""
    require(type(text) is str and len(text) <= MAX_DECIMAL, "invalid_field_element")
    try:
        return fh.field(curve).parse(text)
    except fh.FieldError:
        raise MarketRejected("invalid_field_element") from None


def check_circuit(spec):
    fields(spec, CIRCUIT_FIELDS)
    require(spec["curve"] in fh.CURVES and spec["scheme"] == "groth16", "unsupported_circuit")
    integer(spec["rows"], 1, 4096)
    integer(spec["tariff_rows"], 1, 256)
    integer(spec["active_from_ms"])
    require(
        type(spec["vk"]) is str
        and 0 < len(spec["vk"]) <= MAX_VK_TEXT
        and type(spec["setup"]) is str
        and 0 < len(spec["setup"]) <= 64,
        "invalid_circuit",
    )
    for name in ("vk_sha256", "cs_sha256"):
        require(type(spec[name]) is str and HEX64.fullmatch(spec[name]), "invalid_circuit")
    # The declared key digest is the digest of the key bytes in this entry, checked here.
    # The constraint-system digest is setup provenance; the ledger cannot recompute it.
    try:
        key = base64.b64decode(spec["vk"], validate=True)
    except ValueError:
        raise MarketRejected("invalid_circuit") from None
    require(hashlib.sha256(key).hexdigest() == spec["vk_sha256"], "invalid_circuit")
    return spec


def circuit_name(name, spec):
    """A circuit identifier is its shape, optionally followed by ``_<setup label>``.

    The label lets a new setup for the same shape, for example a ceremony replacing a
    development setup, be registered next to the key it supersedes.
    """
    base = fh.circuit_id(spec["curve"], spec["rows"], spec["tariff_rows"])
    return type(name) is str and (
        name == base or (name.startswith(base + "_") and bool(LABEL.fullmatch(name[len(base) + 1 :])))
    )


def check_policy(policy):
    """A governed policy document has exactly the committed parts plus a bounded provenance note."""
    fields(policy, "version relations rows source")
    require(type(policy["rows"]) is list and 0 < len(policy["rows"]) <= 256, "invalid_policy")
    try:
        require(len(canonical(policy["source"])) <= MAX_POLICY_SOURCE, "invalid_policy")
    except ValueError:
        raise MarketRejected("invalid_policy") from None
    return policy


def active_capacities(circuits):
    """Tariff capacities of the keys that can still admit proofs."""
    return {(spec["curve"], spec["tariff_rows"]) for spec in circuits.values() if spec["status"] == "active"}


def policy_roots(policy, capacities):
    """The governed policy commitment for every (curve, tariff capacity) in use."""
    roots = {}
    for curve, capacity in sorted(capacities):
        try:
            roots[f"{curve}/{capacity}"] = str(fh.field(curve).policy_root(circuit_policy(policy), capacity))
        except (fh.FieldError, KeyError, TypeError):
            raise MarketRejected("invalid_policy") from None
    return roots


def initial_state(genesis):
    chain = digest(genesis)
    circuits = {}
    for name, spec in genesis["circuits"].items():
        require(circuit_name(name, spec), "circuit_id_mismatch")
        circuits[name] = {**check_circuit(spec), "status": "active"}
    require(circuits, "circuit_required")
    for record in genesis["actors"].values():
        require(record["role"] in ROLES, "invalid_role")
    streams = {}
    for stream, curve in genesis["streams"].items():
        ident(stream)
        require(curve in fh.CURVES, "unsupported_curve")
        domain = stream_domain(chain, stream, curve)
        streams[stream] = {
            "curve": curve,
            "domain": str(domain),
            "epoch": 0,
            # Publicly checkable: the zero opening with blinding zero.
            "acc": str(fh.field(curve).acc(domain, fh.zero_opening())),
            "source": None,
            "incomplete": 0,
            "last": None,
            "disclosure": None,
            "disclosures": 0,
        }
    require(len(circuits) <= MAX_CIRCUITS, "too_many_circuits")
    # Optional and absent in existing genesis documents, so their state roots are unchanged.
    features = {}
    if "blob_ledger" in genesis:
        features["blob_ledger"] = blob_rules(genesis)
        for stream in streams.values():
            stream.update(blobs=0, blob_epoch=0, blob_window=[0, 0])
    require("provider_payouts" not in genesis or genesis.get("credit_invoices") is True,
            "provider_payouts_require_credit_invoices")
    if "credit_invoices" in genesis:
        require(genesis["credit_invoices"] is True, "invalid_credit_invoices")
        cohort = integer(genesis.get("min_cohort", MIN_COHORT), 1, 1_000_000)
        require(cohort >= MIN_COHORT, "credit_invoice_cohort_too_small")
        if "provider_payouts" in genesis:
            require(genesis["provider_payouts"] is True, "invalid_provider_payouts")
            features["provider_payouts"] = True
        features["credit_invoices"] = True
        for stream in streams.values():
            stream["invoice"] = None
    return {
        **features,
        "profile": PROFILE,
        "actors": deepcopy(genesis["actors"]),
        "nonces": {},
        "circuits": circuits,
        "policy": deepcopy(check_policy(genesis["policy"])),
        "policy_roots": policy_roots(genesis["policy"], active_capacities(circuits)),
        # Roots of the tariff that was replaced last, still valid for intervals normalized under it.
        "policy_previous": None,
        "policy_grace_ms": integer(genesis.get("policy_grace_ms", POLICY_GRACE_MS), 0, 30 * 24 * 3600 * 1000),
        "policy_changes": 0,
        "proposal_ttl_ms": integer(genesis.get("proposal_ttl_ms", PROPOSAL_TTL_MS), 1, 30 * 24 * 3600 * 1000),
        "min_cohort": integer(genesis.get("min_cohort", MIN_COHORT), 1, 1_000_000),
        "streams": streams,
        "approvals": {},
    }


def blob_rules(genesis):
    """The optional replica rule of a chain.

    One fixed blob size, a retention of at most 720 hours, the shortest lifetime a replica
    may be committed with, and how many replicas one stream may commit per retention period.
    """
    rule = genesis["blob_ledger"]
    require(
        type(rule) is dict and {"size", "retention_ms"} <= rule.keys() <= BLOB_RULE_FIELDS, "invalid_fields"
    )
    retention = integer(rule["retention_ms"], 1, MAX_BLOB_RETENTION_MS)
    minimum = rule.get("min_lifetime_ms")
    if minimum is None:
        # The default needs room below the retention. A shorter retention has to state its
        # own minimum, or no replica could ever be committed and nothing would say so.
        require(retention >= 2 * MIN_BLOB_LIFETIME_MS, "blob_min_lifetime_required")
        minimum = MIN_BLOB_LIFETIME_MS
    return {
        "size": integer(rule["size"], MIN_BLOB, MAX_BLOB),
        "retention_ms": retention,
        # By default longer than the tolerated difference between block time and a validator's
        # clock, so that a certified block cannot name a blob that was already due for
        # deletion. Always below the retention, so that some expiry satisfies both bounds.
        "min_lifetime_ms": integer(minimum, 1, retention - 1),
        "max_per_retention": integer(rule.get("max_per_retention", MAX_BLOBS_PER_RETENTION), 1, 1_000_000),
    }


def register_blob(state, actor, data, now):
    """Commit to one encrypted replica of a finalized interval's private records.

    The ledger holds the digest, the size and the expiry. The ciphertext is a sidecar that
    every voting validator stores and deletes at the expiry. It never enters a block or
    the state, because neither can be deleted.

    The size is one constant per chain, so a replica does not reveal how many events its
    interval holds. The expiry may not lie more than the governed retention, at most 720
    hours, after the block that commits to it, and not so close to it that the blob could
    be gone before the block is certified.
    """
    rule = state.get("blob_ledger")
    require(rule is not None, "unsupported_transaction")
    fields(data, "stream epoch digest size expires_ms")
    stream = scoped(state, actor, "registrar", data)
    epoch = integer(data["epoch"])
    # Only a finalized interval, each at most once, in order. A skipped one stays without replica.
    require(stream["blob_epoch"] <= epoch < stream["epoch"], "wrong_blob_epoch")
    require(type(data["digest"]) is str and HEX64.fullmatch(data["digest"]) is not None, "invalid_digest")
    require(integer(data["size"]) == rule["size"], "wrong_blob_size")
    expires = integer(data["expires_ms"])
    require(
        now + rule["min_lifetime_ms"] <= expires <= now + rule["retention_ms"], "blob_retention_out_of_bounds"
    )
    # A bound on what one organisation can make every validator store: at most twice this
    # many replicas of one stream are alive at any time.
    started, used = stream["blob_window"]
    if now >= started + rule["retention_ms"]:
        started, used = now, 0
    require(used < rule["max_per_retention"], "blob_quota_exceeded")
    stream["blob_window"] = [started, used + 1]
    stream["blob_epoch"] = epoch + 1
    stream["blobs"] += 1


def sidecars(block):
    """The blobs a validator must hold before it votes for ``block``.

    ``prefix`` binds the bytes to the chain, stream and interval of the transaction, so the
    ciphertext of one interval cannot be committed again under another.
    """
    chain = block["header"]["chain"]
    return [
        {
            "digest": tx["payload"]["digest"],
            "size": tx["payload"]["size"],
            "expires_ms": tx["payload"]["expires_ms"],
            "prefix": label(chain, tx["payload"]["stream"], tx["payload"]["epoch"]).hex(),
        }
        for tx in block["transactions"]
        if tx["kind"] == "blob"
    ]


def expire(state, now):
    """Drop governance proposals that never reached their quorum, so state stays bounded."""
    stale = [name for name, record in state["approvals"].items() if record["expires_ms"] <= now]
    for name in stale:
        del state["approvals"][name]


def governed_policy(state, curve, root, now=None):
    """True when ``root`` is the current tariff commitment, or the previous one.

    ``now`` is given when a new source interval is attested: the previous tariff is
    then only acceptable inside the governed grace window.
    """
    prefix = curve + "/"
    if any(key.startswith(prefix) and value == root for key, value in state["policy_roots"].items()):
        return True
    previous = state["policy_previous"]
    return bool(
        previous
        and (now is None or now < previous["until_ms"])
        and any(key.startswith(prefix) and value == root for key, value in previous["roots"].items())
    )


def scoped(state, actor, role, data):
    require(actor["role"] == role, role + "_required")
    stream = state["streams"].get(ident(data["stream"]))
    require(stream is not None and actor["org"] == data["stream"], "stream_forbidden")
    return stream


def register_source(state, chain, actor, data, now):
    """Accept a registrar-attested commitment to one closed, ordered source interval.

    Validators see only the commitment. They trust the registrar's receipt
    verification and normalization; they do not see or verify hidden receipts.
    """
    fields(data, "stream epoch revision root policy verification attestation")
    stream = scoped(state, actor, "registrar", data)
    epoch = integer(data["epoch"])
    require(epoch == stream["epoch"], "wrong_epoch")
    previous = stream["source"]
    revision = integer(data["revision"], 0, MAX_REVISION)
    require(revision == (previous["revision"] + 1 if previous else 0), "wrong_source_revision")
    root = element(stream["curve"], data["root"])
    policy = str(element(stream["curve"], data["policy"]))
    # The interval names the governed tariff it was normalized under. It cannot name another.
    require(governed_policy(state, stream["curve"], policy, now), "ungoverned_policy")
    require(type(data["verification"]) is str and len(data["verification"]) == 64, "invalid_digest")
    key = actor.get("attest_key")
    wire = data["attestation"]
    require(key and type(wire) is str and len(wire) <= 8192, "hybrid_attestation_required")
    try:
        public = HybridPublicKey(actor["org"], bytes.fromhex(key["ed25519"]), bytes.fromhex(key["mldsa65"]))
        envelope = verify_signature(
            wire.encode("ascii"),
            public,
            expected_kind="checkpoint",
            expected_issuer=actor["org"],
            expected_audience="audit/" + chain,
        )
    except ValueError:
        raise MarketRejected("invalid_source_attestation") from None
    claim = {
        "profile": PROFILE,
        "stream": data["stream"],
        "epoch": epoch,
        "revision": revision,
        "source_root": str(root),
        "policy_root": policy,
        "verification": data["verification"],
    }
    require(
        envelope["payload"] == claim
        and envelope["message_id"] == f"{data['stream']}.{epoch}.{revision}"
        and envelope["sequence"] == 0
        and envelope["issued_at"] <= now // 1000 < envelope["expires_at"],
        "invalid_source_attestation",
    )
    stream["source"] = {
        "root": str(root),
        "revision": revision,
        "policy_root": policy,
        "verification": data["verification"],
    }


def accept_batch(state, actor, data, now):
    """Verify one proof against authenticated state and advance the stream once."""
    fields(data, "stream epoch circuit proof new_acc batch_commitment gap")
    stream = scoped(state, actor, "prover", data)
    require(integer(data["epoch"]) == stream["epoch"], "wrong_epoch")
    source = stream["source"]
    require(source is not None, "source_not_registered")
    # The submission names a governed circuit. It cannot supply a key of its own.
    spec = state["circuits"].get(data["circuit"]) if type(data["circuit"]) is str else None
    require(spec is not None, "ungoverned_circuit")
    require(spec["status"] == "active" and spec["active_from_ms"] <= now, "circuit_not_active")
    curve = stream["curve"]
    require(spec["curve"] == curve, "circuit_curve_mismatch")
    gap = integer(data["gap"], 0, 1)
    new_acc = element(curve, data["new_acc"])
    commitment = element(curve, data["batch_commitment"])
    key = f"{curve}/{spec['tariff_rows']}"
    previous = state["policy_previous"]
    require(
        source["policy_root"]
        in (state["policy_roots"].get(key), previous["roots"].get(key) if previous else None),
        "policy_circuit_mismatch",
    )
    public = [
        int(stream["domain"]),
        # The tariff the registrar attested for this interval, never one the prover picks.
        int(source["policy_root"]),
        int(source["root"]),
        int(stream["acc"]),
        new_acc,
        commitment,
        gap,
    ]
    try:
        prover.verify(curve, spec["vk"], data["proof"], public)
    except prover.ProverError as error:
        code = str(error)
        known = {
            "invalid_proof", "malformed_proof", "invalid_public_input", "invalid_public_input_length",
            "invalid_verification_key",
        }  # fmt: skip
        raise MarketRejected(code if code in known else "verifier_unavailable") from None
    # State stays compact: the full statement of every epoch lives in the certified
    # transaction history and is rebuilt by ``envelopes``.
    stream["last"] = {
        "epoch": stream["epoch"],
        "circuit": data["circuit"],
        "source_revision": source["revision"],
        "gap": gap,
        "time_ms": now,
    }
    stream["incomplete"] += gap
    stream["acc"] = str(new_acc)
    stream["epoch"] += 1
    stream["source"] = None


def decimal(text, bits):
    require(
        type(text) is str and text.isascii() and text.isdigit() and len(text) <= MAX_DECIMAL
        and (text == "0" or text[0] != "0") and int(text) < 1 << bits,
        "invalid_opening",
    )  # fmt: skip
    return int(text)


def cohort_allows(totals, previous, minimum):
    """The disclosure rule, on the difference with the previous disclosure.

    The new attempts must form a full cohort. The categories that carry values of
    individual events, billable completions and adjustments, must each cover a full
    cohort or nothing at all. Splits inside a cohort, such as usage per measurement
    source or a single outcome count, can still describe fewer events.
    """

    def new(name):
        return int(totals[fh.T[name]]) - int(previous[fh.T[name]])

    return new("attempts") >= minimum and all(
        new(name) == 0 or new(name) >= minimum for name in ("billable", "adjustments")
    )


def disclose(state, actor, data):
    """Publish approved institution-level totals by opening the current accumulator.

    Disclosure is cumulative only and always of the latest finalized epoch. The
    cohort rule applies to the difference with the previous disclosure, so two
    reports cannot be subtracted to isolate fewer than ``min_cohort`` attempts,
    billable completions or adjustments. Per-batch totals are never published
    here. All values are decimal strings.
    """
    fields(data, "stream epoch opening")
    stream = scoped(state, actor, "auditor", data)
    epoch = integer(data["epoch"])
    require(stream["epoch"] > 0 and epoch == stream["epoch"] - 1, "only_latest_epoch_disclosable")
    opening = data["opening"]
    fields(opening, "next_seq batches totals blinding")
    totals = opening["totals"]
    require(type(totals) is list and len(totals) == len(fh.TOTALS), "invalid_totals_length")
    curve = stream["curve"]
    value = {
        "next_seq": decimal(opening["next_seq"], fh.BITS_SEQ),
        "batches": decimal(opening["batches"], fh.BITS_SEQ),
        "totals": [decimal(item, fh.BITS_TOTAL) for item in totals],
        "blinding": element(curve, opening["blinding"]),
    }
    require(str(fh.field(curve).acc(int(stream["domain"]), value)) == stream["acc"], "opening_mismatch")
    last = stream["disclosure"]
    require(last is None or epoch > last["epoch"], "disclosure_not_newer")
    previous = last["totals"] if last else ["0"] * len(fh.TOTALS)
    require(cohort_allows(value["totals"], previous, state["min_cohort"]), "disclosure_below_cohort_minimum")
    stream["disclosure"] = {
        "epoch": epoch,
        "events": opening["next_seq"],
        "batches": opening["batches"],
        "totals": list(totals),
    }
    stream["disclosures"] += 1


def credit_invoice(state, actor, data, world, chain, now, *, providers=False):
    """Certify the aggregate charge already opened by the organisation's audit disclosure."""
    require(state.get("credit_invoices") is True and bool(state.get("provider_payouts")) == providers,
            "unsupported_transaction")
    invoice_fields = "stream epoch cumulative"
    if providers:
        invoice_fields += " previous payouts attestation"
    fields(data, invoice_fields)
    stream = scoped(state, actor, "auditor", data)
    epoch, charge = integer(data["epoch"]), integer(data["cumulative"], 1)
    disclosure = stream["disclosure"]
    require(disclosure and epoch == disclosure["epoch"] and (providers or epoch == stream["epoch"] - 1),
            "invoice_requires_current_disclosure")
    require(stream["incomplete"] == 0 and int(disclosure["totals"][fh.T["adjustments"]]) == 0,
            "invoice_requires_complete_unadjusted_stream")
    require(charge == int(disclosure["totals"][fh.T["charge"]]), "invoice_charge_mismatch")
    previous = stream["invoice"]
    require(previous is None or (epoch > previous["epoch"] and charge > previous["cumulative"]),
            "invoice_already_certified")
    if providers:
        check_provider_allocation(state, world, chain, data, previous, now)
    stream["invoice"] = {"epoch": epoch, "cumulative": charge}


def check_provider_allocation(state, world, chain, data, previous, now):
    prior = previous["cumulative"] if previous else 0
    require(integer(data["previous"]) == prior, "invoice_predecessor_mismatch")
    payouts = data["payouts"]
    eligible = {site.owner for site in world.network.sites.values() if site.owner}
    require(type(payouts) is dict and payouts and payouts.keys() <= eligible, "invalid_provider_payouts")
    require(sum(integer(value, 1) for value in payouts.values()) == data["cumulative"] - prior,
            "payout_total_mismatch")
    org, epoch = data["stream"], data["epoch"]
    registrar = state["actors"].get(f"registrar-{org}")
    require(registrar and registrar["org"] == org and registrar["role"] == "registrar",
            "payout_registrar_required")
    key = registrar["attest_key"]
    public = HybridPublicKey(org, bytes.fromhex(key["ed25519"]), bytes.fromhex(key["mldsa65"]))
    wire = data["attestation"]
    require(type(wire) is str and wire.isascii() and len(wire) <= 8192, "invalid_payout_attestation")
    try:
        envelope = verify_signature(wire.encode("ascii"), public, expected_kind="checkpoint",
                                    expected_issuer=org, expected_audience="audit-payout/" + chain)
    except ValueError:
        raise MarketRejected("invalid_payout_attestation") from None
    claim = {key: value for key, value in data.items() if key != "attestation"}
    require(
        envelope["message_id"] == f"{org}.{epoch}" and envelope["sequence"] == 0
        and envelope["issued_at"] <= now // 1000 < envelope["expires_at"] and envelope["payload"] == claim,
        "invalid_payout_attestation",
    )


def govern(state, actor, data, now):
    """Three distinct organisations change the key registry or the policy."""
    fields(data, "proposal action subject value")
    require(actor["role"] == "governor", "governor_required")
    proposal = ident(data["proposal"])
    action = data["action"]
    require(
        action in ("register_circuit", "disable_circuit", "retire_circuit", "set_policy"), "invalid_action"
    )
    if proposal not in state["approvals"]:
        # Proposals are capped in total and per organisation, so no single governor can
        # occupy every slot and block an emergency decision of the others.
        opened = sum(record["by"] == actor["org"] for record in state["approvals"].values())
        require(
            len(state["approvals"]) < MAX_OPEN_PROPOSALS and opened < PROPOSALS_PER_ORGANISATION,
            "too_many_open_proposals",
        )
    record = state["approvals"].setdefault(
        proposal,
        {
            "action": action,
            "body": digest([data["subject"], data["value"]]),
            "voters": [],
            "by": actor["org"],
            "expires_ms": now + state["proposal_ttl_ms"],
        },
    )
    require(
        record["action"] == action and record["body"] == digest([data["subject"], data["value"]]),
        "proposal_mismatch",
    )
    require(len(record["voters"]) < APPROVALS and actor["org"] not in record["voters"], "duplicate_approval")
    record["voters"].append(actor["org"])
    if len(record["voters"]) < APPROVALS:
        return
    # A decided proposal leaves state. Deciding the same thing again needs three new approvals.
    del state["approvals"][proposal]
    if action == "set_policy":
        require(data["subject"] == "policy", "invalid_subject")
        replaced = state["policy_roots"]
        state["policy_roots"] = policy_roots(
            check_policy(data["value"]), active_capacities(state["circuits"])
        )
        state["policy_previous"] = {"roots": replaced, "until_ms": now + state["policy_grace_ms"]}
        state["policy"] = data["value"]
        state["policy_changes"] += 1
        return
    name = data["subject"]
    if action == "register_circuit":
        spec = check_circuit(data["value"])
        require(circuit_name(name, spec) and name not in state["circuits"], "circuit_id_mismatch")
        require(len(state["circuits"]) < MAX_CIRCUITS, "too_many_circuits")
        state["circuits"][name] = {**spec, "status": "active"}
        state["policy_roots"] = policy_roots(state["policy"], active_capacities(state["circuits"]))
        return
    spec = state["circuits"].get(name) if type(name) is str else None
    require(spec is not None and data["value"] is None, "unknown_circuit")
    # A disabled or retired key admits nothing new. Its key and every accepted
    # statement stay in place, so archival verification keeps working and the
    # status labels the historical evidence.
    require(spec["status"] == "active" or action == "retire_circuit", "circuit_not_active")
    spec["status"] = "disabled" if action == "disable_circuit" else "retired"
    spec["status_changed_ms"] = now


def apply(state, world, chain, signed, now):
    """Apply one signed transaction to an unpublished working copy."""
    fields(signed, "actor nonce kind payload signature")
    name = ident(signed["actor"])
    actor = state["actors"].get(name)
    require(actor is not None, "unknown_actor")
    body = {key: value for key, value in signed.items() if key != "signature"}
    verify_transaction(actor, chain, body, signed["signature"])
    nonce = integer(body["nonce"], 1)
    require(nonce == state["nonces"].get(name, 0) + 1, "invalid_nonce")
    kind, data = body["kind"], body["payload"]
    # A strict allowlist: nothing but these record shapes can be replicated. ``blob`` exists
    # only on a chain whose genesis enables it and carries a commitment, never the blob. The
    # two invoice kinds exist only on a chain whose genesis enables credit invoices.
    require(type(kind) is str and type(data) is dict, "unsupported_transaction")
    before = len(canonical(state))
    if kind == "source":
        register_source(state, chain, actor, data, now)
    elif kind == "batch":
        accept_batch(state, actor, data, now)
    elif kind == "disclose":
        disclose(state, actor, data)
    elif kind == "govern":
        govern(state, actor, data, now)
    elif kind in {"credit_invoice", "provider_invoice"}:
        credit_invoice(state, actor, data, world, chain, now, providers=kind == "provider_invoice")
    elif kind == "blob":
        register_blob(state, actor, data, now)
    else:
        raise MarketRejected("unsupported_transaction")
    state["nonces"][name] = nonce
    try:
        after = len(canonical(state))
    except ValueError as error:
        too_large = str(error) == "wire_too_large"
        raise MarketRejected("ledger_state_limit" if too_large else "invalid_ledger_state") from None
    # A transaction may not grow the state past the soft limit. One that shrinks it, or
    # leaves it as it was, is always admissible, so the ledger can be corrected.
    require(after <= max(before, STATE_LIMIT), "ledger_state_limit")


def envelopes(world, genesis, records):
    """Rebuild the durable batch envelope of every finalized epoch from certified history.

    Each envelope is the complete public statement plus its proof and the
    governed key identifier, which is everything an archival verifier needs.
    """
    chain, state, found = digest(genesis), initial_state(genesis), []
    for record in records:
        block = record["block"]
        expire(state, block["header"]["time_ms"])
        for tx in block["transactions"]:
            data = tx["payload"]
            if tx["kind"] == "batch":
                stream = state["streams"][data["stream"]]
                spec = state["circuits"][data["circuit"]]
                found.append(
                    {
                        "profile": PROFILE,
                        "chain": chain,
                        "height": block["header"]["height"],
                        "stream": data["stream"],
                        "epoch": data["epoch"],
                        "circuit": data["circuit"],
                        "vk_sha256": spec["vk_sha256"],
                        "curve": stream["curve"],
                        "source_revision": stream["source"]["revision"],
                        "verification": stream["source"]["verification"],
                        "public": {
                            "domain": stream["domain"],
                            "policy_root": stream["source"]["policy_root"],
                            "source_root": stream["source"]["root"],
                            "prev_acc": stream["acc"],
                            "new_acc": data["new_acc"],
                            "batch_commitment": data["batch_commitment"],
                            "gap_flag": str(data["gap"]),
                        },
                        "proof": data["proof"],
                    }
                )
            apply(state, world, chain, tx, block["header"]["time_ms"])
    return found, state


def verify_envelope(envelope, circuits):
    """Archival check of one envelope against a governed key registry. Raises on failure."""
    spec = circuits.get(envelope["circuit"])
    require(spec is not None and spec["vk_sha256"] == envelope["vk_sha256"], "ungoverned_circuit")
    public = [int(envelope["public"][name]) for name in fh.PUBLIC_NAMES]
    try:
        prover.verify(envelope["curve"], spec["vk"], envelope["proof"], public)
    except prover.ProverError as error:
        raise MarketRejected(str(error)) from None
    # The key's present status labels the historical evidence: active, disabled or retired.
    return spec["status"]
