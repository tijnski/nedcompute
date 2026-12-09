"""Payload compatibility; optional actual Agent 5 checkout test, no merge."""

import json
from hashlib import sha256
from types import SimpleNamespace

import pytest

pytest.importorskip(
    "cryptography.hazmat.primitives.asymmetric.mldsa", reason="optional PQ demo dependencies not installed"
)

from inferentienet.post_quantum import HybridRegistry, HybridSigner, Rejected  # noqa: E402
from inferentienet.post_quantum.agent5_adapter import RECEIPT_FIELDS, Agent5Context  # noqa: E402
from inferentienet.post_quantum.signing import canonical  # noqa: E402

NOW = 1_800_000_000
CTX = Agent5Context("synthetic-onegov", "demo-ledger", "ministerie")


@pytest.fixture
def env(tmp_path):
    signer = HybridSigner.generate("uitvoering")
    registry = HybridRegistry(tmp_path / "registry.sqlite")
    identity = CTX.sign(
        signer,
        CTX.identity_payload(signer.public_key),
        sequence=1,
        message_id="enrolment",
        issued_at=NOW,
        expires_at=NOW + 60,
    )
    CTX.approve_identity(registry, identity, signer.public_key, now=NOW)
    return signer, registry


def result():
    return SimpleNamespace(
        request_id="job-01",
        attempt_id="attempt-01",
        provider_id="greenpt-eu",
        model_id="synthetic-model",
        execution_mode="mock",
        state="completed",
        input_tokens_actual=20,
        output_tokens_actual=10,
        usage_source="estimated",
        tariff_version="demo-tariff-v1",
    )


def receipt(ctx=CTX):
    return ctx.completed_claim(
        result(),
        origin_org="ministerie",
        executor_org="uitvoering",
        policy_version="demo-policy",
        completed_at=NOW,
        cost_eur_micros=25,
        cost_source="estimated",
    )


def sign(ctx, signer, p, *, sequence=1, message_id="attempt-01"):
    return ctx.sign(signer, p, sequence=sequence, message_id=message_id, issued_at=NOW, expires_at=NOW + 60)


def test_receipt_fields_and_attempt_binding(env):
    signer, registry = env
    p = receipt()
    assert set(p) == RECEIPT_FIELDS
    wire = sign(CTX, signer, p)
    assert CTX.accept(registry, wire, kind="receipt", issuer="uitvoering", now=NOW)["payload"] == p
    with pytest.raises(Rejected):
        CTX.accept(registry, sign(CTX, signer, p, sequence=2), kind="receipt", issuer="uitvoering", now=NOW)
    with pytest.raises(Rejected):
        sign(CTX, signer, p, sequence=2, message_id="different-attempt")


def test_semantically_invalid_but_correctly_signed_receipt_rejected(env):
    signer, registry = env
    p = receipt()
    p["state"] = "unknown"
    wire = signer.sign(
        kind="inference_receipt",
        audience=CTX.audience,
        message_id="attempt-01",
        sequence=1,
        issued_at=NOW,
        expires_at=NOW + 60,
        payload=p,
    )
    with pytest.raises(Rejected, match="only_completed"):
        CTX.accept(registry, wire, kind="receipt", issuer="uitvoering", now=NOW)
    assert (
        CTX.accept(registry, sign(CTX, signer, receipt()), kind="receipt", issuer="uitvoering", now=NOW)[
            "payload"
        ]["state"]
        == "completed"
    )


def test_wrong_network_or_ledger(env):
    signer, registry = env
    for other in (
        Agent5Context("other", CTX.ledger_id, CTX.audience),
        Agent5Context(CTX.network_id, "other-ledger", CTX.audience),
    ):
        wire = sign(other, signer, receipt(other))
        with pytest.raises(Rejected, match="context_mismatch"):
            CTX.accept(registry, wire, kind="receipt", issuer="uitvoering", now=NOW)
    assert (
        CTX.accept(registry, sign(CTX, signer, receipt()), kind="receipt", issuer="uitvoering", now=NOW)[
            "payload"
        ]
        == receipt()
    )


def test_completed_result_only():
    r = result()
    r.state = "unknown"
    assert (
        CTX.completed_claim(
            r,
            origin_org="ministerie",
            executor_org="uitvoering",
            policy_version="demo-policy",
            completed_at=NOW,
            cost_eur_micros=None,
            cost_source="unavailable",
        )
        is None
    )


def test_capacity_fields_and_expiry(env):
    signer, registry = env
    p = {
        **CTX.metadata("capacity"),
        "organization": "uitvoering",
        "sequence": 1,
        "issued_at": NOW,
        "expires_at": NOW + 60,
        "available_ref_work": 5,
        "total_ref_work": 10,
        "model_ids": ["synthetic-model"],
        "policy_version": "demo-policy",
    }
    wire = sign(CTX, signer, p, message_id="capacity-1")
    assert CTX.accept(registry, wire, kind="capacity", issuer="uitvoering", now=NOW)["payload"] == p
    p["available_ref_work"] = 11
    with pytest.raises(Rejected):
        sign(CTX, signer, p, message_id="capacity-invalid")


def test_wrong_identity_proof(env, tmp_path):
    signer, _ = env
    other = HybridSigner.generate("uitvoering")
    registry = HybridRegistry(tmp_path / "unregistered.sqlite")
    wire = sign(CTX, signer, CTX.identity_payload(signer.public_key), message_id="enrolment")
    with pytest.raises(Rejected):
        CTX.approve_identity(registry, wire, other.public_key, now=NOW)
    with pytest.raises(Rejected):
        CTX.approve_identity(registry, wire, signer.public_key, now=NOW + 60)


class LedgerDouble:
    """Only a test double; the actual Agent 5 algorithm is tested separately."""

    network_id = CTX.network_id
    ledger_id = CTX.ledger_id

    def entries(self):
        return [b"synthetic-event"]

    def checkpoint_for(self, entries):
        assert len(entries) == 1
        return {
            **CTX.metadata("checkpoint"),
            "size": len(entries),
            "root": sha256(b"\x00" + entries[0]).hexdigest(),
        }


def test_bridge_and_signed_forged_root(env):
    signer, registry = env
    ledger = LedgerDouble()
    p = CTX.bridge_from_ledger(ledger)
    assert p["legacy"]["root"] == ledger.checkpoint_for(ledger.entries())["root"]
    forged = dict(p, root="a" * 96)
    wire = sign(CTX, signer, forged, message_id="checkpoint-1")
    with pytest.raises(Rejected, match="differs_from_local"):
        CTX.accept(registry, wire, kind="checkpoint", issuer="uitvoering", now=NOW, ledger=ledger)
    genuine = sign(CTX, signer, p, message_id="checkpoint-1")
    with pytest.raises(Rejected, match="requires_local"):
        CTX.accept(registry, genuine, kind="checkpoint", issuer="uitvoering", now=NOW)
    assert (
        CTX.accept(registry, genuine, kind="checkpoint", issuer="uitvoering", now=NOW, ledger=ledger)[
            "payload"
        ]
        == p
    )


def test_actual_agent5_branch_payload_and_legacy_root(env, tmp_path):
    """Run with Agent 5's tree on PYTHONPATH; no legacy envelope downgrade."""
    pytest.importorskip("submissions.fairshare.trust.store", reason="Agent 5 checkout not on PYTHONPATH")
    from submissions.fairshare.trust import crypto, merkle
    from submissions.fairshare.trust.adapter import signed_completed_claim
    from submissions.fairshare.trust.ledger import AuditLedger
    from submissions.fairshare.trust.store import TrustStore

    signer, registry = env
    ledger = AuditLedger(tmp_path / "legacy.sqlite", CTX.network_id, CTX.ledger_id)
    store = TrustStore(ledger)
    key_path = tmp_path / "legacy-ed25519.pem"
    public = crypto.generate_key(key_path)
    store.register(
        crypto.sign(
            key_path,
            "uitvoering",
            {
                **store.context("register"),
                "organization": "uitvoering",
                "public_key": public,
            },
        ),
        now=NOW,
    )
    r = result()
    legacy = signed_completed_claim(
        store,
        r,
        private_path=key_path,
        origin_org="ministerie",
        executor_org="uitvoering",
        policy_version="demo-policy",
        completed_at=NOW,
        cost_eur_micros=25,
        cost_source="estimated",
    )
    assert legacy["payload"] == receipt()
    assert crypto.verify(legacy, public)
    hybrid = sign(CTX, signer, legacy["payload"])
    assert not crypto.verify(json.loads(hybrid), public)
    with pytest.raises(Rejected):
        CTX.accept(registry, canonical(legacy), kind="receipt", issuer="uitvoering", now=NOW)
    assert (
        CTX.accept(registry, hybrid, kind="receipt", issuer="uitvoering", now=NOW)["payload"]
        == legacy["payload"]
    )
    p = CTX.bridge_from_ledger(ledger)
    original = ledger.checkpoint()
    assert p["legacy"]["root"] == merkle.root(ledger.entries()) == original["root"]
    assert original == ledger.checkpoint()  # No mutation or new legacy root.
    wire = sign(CTX, signer, p, message_id="checkpoint-1")
    assert (
        CTX.accept(registry, wire, kind="checkpoint", issuer="uitvoering", now=NOW, ledger=ledger)["payload"]
        == p
    )
