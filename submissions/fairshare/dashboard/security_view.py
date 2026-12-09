"""Read-only adapter for recorded post-quantum and audit evidence (not snapshot fields).

The operator explicitly selects a local copy of Agent 6's ``evidence/post_quantum``
directory. The adapter recomputes the SHA-256 of every file the manifests list and
exposes a bounded, allow-listed summary. Nothing else from the directory, no paths
and no unlisted keys reach a browser.

Matching hashes show that the files are the ones the manifest describes. They do
not authenticate the manifest, replay the tests or say anything about a running
gateway, GreenPT or production cryptography.
"""
import hashlib
import json
import math
from pathlib import Path
import re

MAX_BYTES = 2 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{40}")
TEXT = re.compile(r"[\x20-\x7e]{1,240}")
PQ_FILES = ("benchmark.json", "focused-tests.txt", "lint.txt", "starter-and-pq-tests.txt",
            "tampered-receipt.json", "tls.json")
AUDIT_FILES = ("focused-tests.txt", "full-tooling-tests.txt", "lint.txt", "quorum-demo.json")
HANDSHAKES = ("classical_control", "hybrid", "classical_client_rejected_by_hybrid_server",
              "hybrid_client_rejected_by_classical_server")
RECEIPT_CASES = ("genuine_receipt", "tampered_receipt", "replayed_receipt", "missing_pq_signature")
SIZES = ("ed25519_public_key", "ed25519_signature", "mldsa65_public_key", "mldsa65_signature",
         "hybrid_public_keys_total", "hybrid_raw_signatures", "hybrid_json_envelope")
OPERATIONS = ("ed25519_sign", "ed25519_verify", "mldsa65_sign", "mldsa65_verify",
              "hybrid_envelope_sign", "hybrid_envelope_verify")
QUORUM_CASES = ("hybrid_three_of_four_valid", "two_votes_rejected", "duplicate_votes_rejected",
                "missing_pq_rejected", "expired_votes_rejected", "old_vote_rejected",
                "clock_rollback_rejected", "tampered_leaf_rejected", "invalid_prefix_proof_rejected",
                "v2_inclusion_verified", "durable_vote_reused_after_restart", "fourth_replica_offline",
                "hybrid_anchor_certificate_valid", "legacy_anchor_preserved",
                "legacy_certificate_still_valid", "legacy_semantic_replay_checked_separately")
MESSAGE = "Bewijs onvolledig, gewijzigd of in een onbekend formaat"


class InvalidSecurityEvidence(ValueError):
    """Evidence cannot be shown without risking a wrong security impression."""


def require(condition):
    if not condition:
        raise InvalidSecurityEvidence(MESSAGE)


def read_bytes(root, relative):
    file = root / relative
    # Names are fixed constants in this module, never supplied by a browser or a manifest.
    require(file.resolve().is_relative_to(root))
    with file.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES)
    return raw


def decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result)
            result[key] = value
        return result

    def bad_constant(_):
        require(False)
    value = json.loads(raw, object_pairs_hook=unique, parse_constant=bad_constant)
    require(isinstance(value, dict))
    return value


def text(value):
    require(isinstance(value, str) and TEXT.fullmatch(value))
    return value


def texts(value, limit=8):
    require(isinstance(value, list) and len(value) <= limit)
    return [text(item) for item in value]


def number(value, integer=False):
    require(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 2**53 - 1)
    if integer:
        require(value == int(value))
        return int(value)
    return value


def boolean(value):
    require(type(value) is bool)
    return value


def verified_files(root, prefix, manifest_hashes, expected):
    """Return raw bytes and a per-file verification record; any mismatch fails closed."""
    require(isinstance(manifest_hashes, dict) and set(manifest_hashes) == set(expected))
    blobs, records = {}, []
    for name in expected:
        recorded = manifest_hashes[name]
        require(isinstance(recorded, str) and SHA.fullmatch(recorded))
        raw = read_bytes(root, prefix / name)
        require(hashlib.sha256(raw).hexdigest() == recorded)
        blobs[name] = raw
        records.append({"name": name, "sha256": recorded, "verified": True})
    return blobs, records


def handshake(value):
    require(isinstance(value, dict))
    group = value["negotiated_group"]
    return {
        "handshake_completed": boolean(value["handshake_completed"]),
        "certificate_verified": boolean(value["certificate_verified"]),
        "handshake_failure_alert": boolean(value["handshake_failure_alert"]),
        "tls_1_3": boolean(value["tls_1_3"]),
        "negotiated_group": None if group is None else text(group),
        "bytes_read": number(value["handshake_bytes_read"], integer=True),
        "bytes_written": number(value["handshake_bytes_written"], integer=True),
    }


def pq_view(root):
    manifest = decode(read_bytes(root, "manifest.json"))
    require(manifest["schema_version"] == "1.0" and manifest["status"] == "verified_local_synthetic")
    require(REVISION.fullmatch(manifest["executed_code_commit"]))
    blobs, files = verified_files(root, Path(""), manifest["file_sha256"], PQ_FILES)
    results = manifest["results"]
    require(isinstance(results, dict))

    tls = decode(blobs["tls.json"])
    require(tls["status"] == "verified_loopback")
    tls_view = {name: handshake(tls[name]) for name in HANDSHAKES}
    # A displayed "hybrid" result must really be the hybrid group on TLS 1.3, and both
    # mixed pairings must have failed; otherwise the evidence does not say what the UI says.
    require(tls_view["hybrid"]["handshake_completed"] and tls_view["hybrid"]["tls_1_3"])
    require(tls_view["hybrid"]["negotiated_group"] == "X25519MLKEM768")
    require(tls_view["classical_control"]["handshake_completed"])
    for name in HANDSHAKES[2:]:
        require(not tls_view[name]["handshake_completed"] and tls_view[name]["negotiated_group"] is None)
    tls_view.update(status="verified_loopback", authentication=text(tls["authentication"]),
                    openssl=text(tls["openssl"]),
                    extra_handshake_bytes=number(tls["extra_handshake_bytes"], integer=True))

    receipts = decode(blobs["tampered-receipt.json"])
    require(receipts["synthetic"] is True and set(receipts) == set(RECEIPT_CASES) | {"synthetic"})
    cases = []
    for name in RECEIPT_CASES:
        case = receipts[name]
        require(isinstance(case, dict))
        accepted = boolean(case["accepted"])
        require(accepted == (name == "genuine_receipt"))
        cases.append({"id": name, "accepted": accepted,
                      "reason": None if accepted else text(case["reason"])})

    bench = decode(blobs["benchmark.json"])
    require(bench["status"] == "measured_local_synthetic")
    benchmark = {
        "status": "measured_local_synthetic",
        "iterations": number(bench["iterations_per_operation"], integer=True),
        "message_bytes": number(bench["message_bytes"], integer=True),
        "sizes_bytes": {key: number(bench["sizes_bytes"][key], integer=True) for key in SIZES},
        "operations": {key: {"median_us": number(bench["operations"][key]["median_us"]),
                             "p95_us": number(bench["operations"][key]["p95_us"])}
                       for key in OPERATIONS},
        "limitations": texts(bench["limitations"]),
    }
    return {
        "status": "verified_local_synthetic",
        "executed_code_commit": manifest["executed_code_commit"],
        "recorded_at": text(manifest["utc"]),
        "files": files,
        "results": {
            "focused_tests_passed": number(results["focused_tests_passed"], integer=True),
            "full_tooling_tests_passed": number(results["full_tooling_tests_passed"], integer=True),
            "skipped": number(results["skipped"], integer=True),
            "lint": text(results["lint"]),
            "greenpt_live_test": boolean(results["greenpt_live_test"]),
            "production_qualification": boolean(results["production_qualification"]),
        },
        "tls": tls_view,
        "receipts": {"synthetic": True, "cases": cases},
        "benchmark": benchmark,
    }


def audit_view(root):
    prefix = Path("audit_v2")
    manifest = decode(read_bytes(root, prefix / "manifest.json"))
    require(manifest["schema_version"] == "1.0" and manifest["status"] == "verified_local_synthetic")
    require(REVISION.fullmatch(manifest["executed_code_commit"]))
    blobs, files = verified_files(root, prefix, manifest["files_sha256"], AUDIT_FILES)
    results = manifest["results"]
    require(isinstance(results, dict))
    demo = decode(blobs["quorum-demo.json"])
    require(demo["status"] == "verified_local_synthetic")
    require(isinstance(demo["cases"], dict) and set(demo["cases"]) == set(QUORUM_CASES))
    configured = number(demo["configured_audit_nodes"], integer=True)
    participating = number(demo["participating_audit_nodes"], integer=True)
    require(0 < participating <= configured)
    return {
        "status": "verified_local_synthetic",
        "executed_code_commit": manifest["executed_code_commit"],
        "recorded_at": text(manifest["utc"]),
        "files": files,
        "results": {
            "audit_demo_cases_passed": number(results["audit_demo_cases_passed"], integer=True),
            "inclusion_proof_cases": number(results["inclusion_proof_cases"], integer=True),
            "consistency_proof_cases": number(results["consistency_proof_cases"], integer=True),
            "focused_tests_passed": number(results["focused_tests_passed"], integer=True),
            "full_tooling_tests_passed": number(results["full_tooling_tests_passed"], integer=True),
            "skipped": number(results["skipped"], integer=True),
            "lint": text(results["lint"]),
        },
        "quorum": {
            "configured_audit_nodes": configured,
            "participating_audit_nodes": participating,
            "cases": [{"id": name, "passed": boolean(demo["cases"][name])} for name in QUORUM_CASES],
            "root_profile": text(demo["root_profile"]),
            "vote_profile": text(demo["vote_profile"]),
            "new_checkpoint_size": number(demo["new_checkpoint_size"], integer=True),
            "quorum_verification_ms": number(demo["quorum_verification_ms"]),
            "total_vote_wire_bytes": number(demo["total_vote_wire_bytes"], integer=True),
            "limitations": texts(demo["limitations"]),
        },
    }


def load_security_evidence(directory):
    """Return the allow-listed summary, or raise without leaking file contents or paths.

    The hybrid audit continuation (``audit_v2``) is optional: an evidence copy taken
    before it existed is shown without an audit section rather than refused.
    """
    try:
        root = Path(directory).resolve(strict=True)
        view = {"source": "recorded_local_evidence", "schema_version": "0.1.0", "synthetic": True,
                "pq": pq_view(root), "audit": None}
        if (root / "audit_v2" / "manifest.json").is_file():
            view["audit"] = audit_view(root)
        return view
    except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            RecursionError) as exc:
        raise InvalidSecurityEvidence(MESSAGE) from exc
