"""Synthetic test doubles; no Agent 5 files or live provider access."""

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip(
    "cryptography.hazmat.primitives.asymmetric.mldsa", reason="optional PQ demo dependencies not installed"
)

from inferentienet.post_quantum import HybridRegistry, HybridSigner, Rejected, verify_signature  # noqa: E402
from inferentienet.post_quantum.merkle import ROOT_PROFILE, checkpoint, root  # noqa: E402
from inferentienet.post_quantum.signing import KINDS, canonical  # noqa: E402
from inferentienet.post_quantum.tls_demo import HYBRID_GROUP, run_tls_demo  # noqa: E402

NOW = 1_800_000_000
ISSUER = "uitvoering"
AUDIENCE = "ministerie"
RECEIPT = {
    "request_id": "job-01",
    "attempt_id": "attempt-01",
    "origin_org": AUDIENCE,
    "provider_id": ISSUER,
    "model_id": "synthetic-model",
    "input_tokens_actual": 20,
    "output_tokens_actual": 10,
    "cost_micro_eur": 25,
    "policy_version": "demo-v1",
    "execution_mode": "mock",
    "usage_source": "estimated",
}
EXAMPLES = {
    "organisation_identity": {"organisation": ISSUER, "registry_version": 1},
    "capacity_query": {"policy": "demo-v1"},
    "inference_request": {"job": "job-01", "attempt": "attempt-01", "policy": "demo-v1"},
    "capacity_announcement": {"available_work_units": 15, "policy_version": "demo-v1"},
    "inference_receipt": RECEIPT,
    "checkpoint": {
        "ledger_id": "synthetic-ledger",
        "tree_size": 0,
        "root": root([]).hex(),
        "root_profile": ROOT_PROFILE,
    },
}


@pytest.fixture
def environment(tmp_path):
    signer = HybridSigner.generate(ISSUER)
    registry = HybridRegistry(tmp_path / "registry.sqlite")
    registry.register(signer.public_key, now=NOW)
    return signer, registry


def sign(signer, *, kind="inference_receipt", message_id="msg-1", sequence=1, **overrides):
    args = dict(
        kind=kind,
        audience=AUDIENCE,
        message_id=message_id,
        sequence=sequence,
        issued_at=NOW,
        expires_at=NOW + 60,
        payload=EXAMPLES[kind],
    )
    args.update(overrides)
    return signer.sign(**args)


def accept(registry, wire, *, kind="inference_receipt", now=NOW + 1, **overrides):
    args = dict(expected_kind=kind, expected_issuer=ISSUER, expected_audience=AUDIENCE, now=now)
    args.update(overrides)
    return registry.verify_and_accept(wire, **args)


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_supported_message_types(environment, kind):
    signer, registry = environment
    result = accept(registry, sign(signer, kind=kind), kind=kind)
    assert result["payload"] == EXAMPLES[kind]


@pytest.mark.parametrize(
    "mutation",
    [
        "payload",
        "wrong_profile",
        "wrong_schema",
        "wrong_kind",
        "wrong_audience",
        "wrong_issuer",
        "key_id",
        "missing_ed",
        "missing_pq",
        "algorithm_substitution",
        "extra_algorithm",
        "bad_ed",
        "bad_pq",
        "bad_base64",
        "missing_signatures",
        "extra_field",
        "expires",
        "sequence",
        "message_id",
        "non_integer_sequence",
        "wrong_payload_type",
    ],
)
def test_tampering_and_downgrade(environment, mutation):
    signer, registry = environment
    original = sign(signer)
    msg = json.loads(original)
    if mutation == "payload":
        msg["payload"]["output_tokens_actual"] = 999
    elif mutation == "wrong_profile":
        msg["profile"] = "onegov-ed25519-v1"
    elif mutation == "wrong_schema":
        msg["schema"] = "onegov-signing-envelope-v0"
    elif mutation == "wrong_kind":
        msg["kind"] = "capacity_announcement"
    elif mutation == "wrong_audience":
        msg["audience"] = "provincie"
    elif mutation == "wrong_issuer":
        msg["issuer"] = "provincie"
    elif mutation == "key_id":
        msg["key_id"] = "a" * 96
    elif mutation == "missing_ed":
        del msg["signatures"]["ed25519"]
    elif mutation == "missing_pq":
        del msg["signatures"]["mldsa65"]
    elif mutation == "algorithm_substitution":
        msg["signatures"]["ed448"] = msg["signatures"].pop("mldsa65")
    elif mutation == "extra_algorithm":
        msg["signatures"]["extra"] = "X"
    elif mutation in ("bad_ed", "bad_pq"):
        alg = "ed25519" if mutation == "bad_ed" else "mldsa65"
        old = msg["signatures"][alg]
        msg["signatures"][alg] = ("A" if old[0] != "A" else "B") + old[1:]
    elif mutation == "bad_base64":
        msg["signatures"]["mldsa65"] = "!" + msg["signatures"]["mldsa65"][1:]
    elif mutation == "missing_signatures":
        del msg["signatures"]
    elif mutation == "extra_field":
        msg["algorithm"] = "ed25519"
    elif mutation == "expires":
        msg["expires_at"] += 1
    elif mutation == "sequence":
        msg["sequence"] += 1
    elif mutation == "message_id":
        msg["message_id"] = "changed"
    elif mutation == "non_integer_sequence":
        msg["sequence"] = True
    elif mutation == "wrong_payload_type":
        msg["payload"] = []
    with pytest.raises(Rejected):
        accept(registry, canonical(msg))
    # Rejection cannot consume the valid original's replay slot.
    assert accept(registry, original)["message_id"] == "msg-1"


def test_wrong_key_and_mixed_key(environment):
    signer, registry = environment
    other = HybridSigner.generate(ISSUER)
    with pytest.raises(Rejected):
        accept(registry, sign(other))
    genuine = json.loads(sign(signer))
    forged = json.loads(sign(other))
    genuine["signatures"]["mldsa65"] = forged["signatures"]["mldsa65"]
    with pytest.raises(Rejected):
        accept(registry, canonical(genuine))
    with pytest.raises(Rejected):
        verify_signature(
            sign(signer),
            other.public_key,
            expected_kind="inference_receipt",
            expected_issuer=ISSUER,
            expected_audience=AUDIENCE,
        )


@pytest.mark.parametrize(
    "wire",
    [
        b"",
        b"not-json",
        b"[]",
        b'{"a":1,"a":2}',
        b'{"x":1.5}',
        b'{"x":NaN}',
        b'{"x":"\\ud800"}',
        b'{"x":1} ',
        b"\xff",
        b"a" * 65537,
        b"[" * 5000 + b"]" * 5000,
    ],
)
def test_malformed_wire(environment, wire):
    _, registry = environment
    with pytest.raises(Rejected):
        accept(registry, wire)


def test_wrong_expected_domain(environment):
    signer, registry = environment
    wire = sign(signer)
    with pytest.raises(Rejected):
        accept(registry, wire, kind="checkpoint")
    with pytest.raises(Rejected):
        accept(registry, wire, expected_audience="gemeenten")
    with pytest.raises(Rejected):
        accept(registry, wire, expected_issuer="provincie")


def test_replay_survives_restart(environment):
    signer, registry = environment
    wire = sign(signer)
    accept(registry, wire)
    reopened = HybridRegistry(registry.path)
    for replay in (wire, sign(signer, sequence=2), sign(signer, sequence=0, message_id="new")):
        with pytest.raises(Rejected):
            accept(reopened, replay)
    assert accept(reopened, sign(signer, sequence=2, message_id="new"))["sequence"] == 2


def test_concurrent_replay(environment):
    signer, registry = environment
    wire = sign(signer)

    def try_accept():
        try:
            accept(registry, wire)
            return True
        except Rejected:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _: try_accept(), range(16))) == 1


def test_stale_future_pre_activation(environment):
    signer, registry = environment
    for wire, now in (
        (sign(signer), NOW + 60),
        (sign(signer, issued_at=NOW + 20, expires_at=NOW + 50), NOW),
        (sign(signer, issued_at=NOW - 1, expires_at=NOW + 50), NOW),
    ):
        with pytest.raises(Rejected):
            accept(registry, wire, now=now)


def test_key_rotation_revocation_and_sequence(environment):
    signer, registry = environment
    accept(registry, sign(signer))
    replacement = HybridSigner.generate(ISSUER)
    registry.rotate(ISSUER, signer.public_key.key_id, replacement.public_key, now=NOW + 2)
    with pytest.raises(Rejected):
        accept(registry, sign(signer, sequence=2, message_id="old"), now=NOW + 3)
    with pytest.raises(Rejected):
        accept(registry, sign(replacement, issued_at=NOW + 2, expires_at=NOW + 60), now=NOW + 3)
    good = sign(replacement, issued_at=NOW + 2, expires_at=NOW + 60, sequence=2, message_id="rotated")
    assert accept(registry, good, now=NOW + 3)["key_id"] == replacement.public_key.key_id
    registry.revoke(ISSUER, replacement.public_key.key_id, now=NOW + 4)
    with pytest.raises(Rejected):
        accept(
            registry,
            sign(replacement, issued_at=NOW + 4, expires_at=NOW + 60, sequence=3, message_id="revoked"),
            now=NOW + 5,
        )
    with pytest.raises(Rejected):
        registry.register(replacement.public_key, now=NOW + 5)


def test_failed_rotation_is_atomic(environment):
    signer, registry = environment
    with pytest.raises(Rejected):
        registry.rotate(ISSUER, signer.public_key.key_id, signer.public_key, now=NOW + 1)
    assert accept(registry, sign(signer))["key_id"] == signer.public_key.key_id


def test_merkle_version_bridge(environment):
    signer, registry = environment
    leaves = [b"a", b"b", b"c"]
    old = "a" * 64  # synthetic legacy reference; not a verified legacy root
    data = checkpoint(
        leaves, ledger_id="test-ledger", legacy_profile="legacy-v1", legacy_root=old, legacy_size=3
    )
    assert data["legacy"]["root"] == old
    assert data["root"] == root(leaves).hex()
    assert len(root(leaves)) == 48
    assert root([b"ab", b"c"]) != root(leaves)
    assert root(leaves[::-1]) != root(leaves)
    assert root(leaves + [b"c"]) != root(leaves)
    assert root([]) != root([b""])
    wire = sign(signer, kind="checkpoint", payload=data)
    assert accept(registry, wire, kind="checkpoint")["payload"] == data
    with pytest.raises(Rejected):
        checkpoint(
            leaves, ledger_id="test-ledger", legacy_profile="legacy-v1", legacy_root=old, legacy_size=2
        )


def test_no_key_reuse_across_organisations(environment):
    signer, registry = environment
    from inferentienet.post_quantum import HybridPublicKey

    key = signer.public_key
    duplicate = HybridPublicKey("provincie", key.ed25519, key.mldsa65)
    with pytest.raises(Rejected):
        registry.register(duplicate, now=NOW)


def test_loopback_hybrid_tls_and_downgrade():
    binary = shutil.which("openssl")
    if binary is None:
        pytest.skip("OpenSSL CLI absent: TLS proof not available")
    listed = subprocess.run([binary, "list", "-tls1_3", "-tls-groups"], capture_output=True, text=True)
    if listed.returncode or HYBRID_GROUP not in listed.stdout:
        pytest.skip("OpenSSL CLI has no required hybrid group: TLS proof not available")
    report = run_tls_demo(binary)
    assert report["hybrid"]["negotiated_group"] == HYBRID_GROUP
    assert report["hybrid"]["certificate_verified"]
    assert report["extra_handshake_bytes"] > 0
    for case in ("classical_client_rejected_by_hybrid_server", "hybrid_client_rejected_by_classical_server"):
        assert not report[case]["handshake_completed"]
        assert not report[case]["certificate_verified"]
        assert report[case]["handshake_failure_alert"]
