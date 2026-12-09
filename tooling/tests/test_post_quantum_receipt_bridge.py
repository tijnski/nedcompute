"""Atomic hybrid/legacy receipt acceptance against the real Agent 5 source."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip(
    "cryptography.hazmat.primitives.asymmetric.mldsa", reason="optional PQ demo dependencies not installed"
)

from inferentienet.post_quantum import HybridSigner, Rejected  # noqa: E402
from inferentienet.post_quantum.agent5_adapter import Agent5Context  # noqa: E402
from inferentienet.post_quantum.receipt_bridge import HybridReceiptBridge  # noqa: E402
from inferentienet.post_quantum.signing import canonical  # noqa: E402

NOW = 1_800_000_000


@pytest.fixture
def env(tmp_path):
    pytest.importorskip("submissions.fairshare.trust.store", reason="Agent 5 checkout unavailable")
    from submissions.fairshare.trust import crypto
    from submissions.fairshare.trust.ledger import AuditLedger
    from submissions.fairshare.trust.store import TrustStore

    context = Agent5Context("receipt-bridge-test", "ledger-1", "trust-primary")
    ledger = AuditLedger(tmp_path / "primary.sqlite", context.network_id, context.ledger_id)
    store = TrustStore(ledger)
    keys = {}
    for org in ("ministerie", "uitvoering", "provincie"):
        path = tmp_path / (org + ".pem")
        pub = crypto.generate_key(path)
        keys[org] = path
        store.register(
            crypto.sign(
                path,
                org,
                {
                    **store.context("register"),
                    "organization": org,
                    "public_key": pub,
                },
            ),
            now=NOW,
        )
    bridge = HybridReceiptBridge(ledger, context)
    signers = {org: HybridSigner.generate(org) for org in keys}
    for signer in signers.values():
        bridge.registry.register(signer.public_key, now=NOW)
    return context, ledger, store, keys, bridge, signers


def _payload(env, *, attempt="attempt-1", executor="uitvoering", origin="ministerie", **overrides):
    context, _, _, _, _, _ = env
    payload = {
        **context.metadata("receipt"),
        "request_id": "job-1",
        "attempt_id": attempt,
        "origin_org": origin,
        "executor_org": executor,
        "provider_id": executor,
        "model_id": "synthetic-model",
        "execution_mode": "mock",
        "state": "completed",
        "input_tokens_actual": 20,
        "output_tokens_actual": 10,
        "usage_source": "estimated",
        "cost_eur_micros": 25,
        "cost_source": "estimated",
        "tariff_version": "demo-v1",
        "policy_version": "demo-policy",
        "completed_at": NOW,
    }
    payload.update(overrides)
    return payload


def _pair(env, payload=None, *, sequence=1, now=NOW + 1):
    from submissions.fairshare.trust import crypto

    context, _, _, keys, _, signers = env
    payload = _payload(env) if payload is None else payload
    issuer = payload["executor_org"]
    hybrid = context.sign(
        signers[issuer],
        payload,
        sequence=sequence,
        message_id=payload["attempt_id"],
        issued_at=now,
        expires_at=now + 60,
    )
    legacy = crypto.canonical(crypto.sign(keys[issuer], issuer, payload))
    return hybrid, legacy


def _counts(env):
    _, ledger, _, _, _, _ = env
    with sqlite3.connect(ledger.path) as db:
        return tuple(
            db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
            for name in ("events", "messages", "sequences", "pq_receipt_evidence")
        )


def test_atomic_success_exact_retry_and_reopen(env):
    context, ledger, store, _, bridge, _ = env
    before = _counts(env)
    pair = _pair(env)
    result = bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 1)
    assert result["new_live_acceptance"] and result["hybrid_evidence_retained"]
    assert store.receipt_status("attempt-1")["receipt_hash"] == result["receipt_hash"]
    assert _counts(env) == tuple(n + 1 for n in before)
    reopened = HybridReceiptBridge(ledger, context)
    repeat = reopened.submit(*pair, expected_issuer="uitvoering", now=NOW + 1000)
    assert repeat["duplicate"] and not repeat["new_live_acceptance"]
    assert repeat["receipt_hash"] == result["receipt_hash"]
    assert _counts(env) == tuple(n + 1 for n in before)


@pytest.mark.parametrize(
    "attack",
    [
        "missing_pq",
        "legacy_only",
        "legacy_signature",
        "different_payload",
        "wrong_issuer",
        "expired",
        "revoked",
    ],
)
def test_failed_signature_context_and_downgrade_do_not_commit(env, attack):
    from submissions.fairshare.trust import crypto

    _, _, _, keys, bridge, signers = env
    hybrid, legacy = _pair(env)
    issuer = "uitvoering"
    now = NOW + 1
    if attack == "missing_pq":
        altered = json.loads(hybrid)
        del altered["signatures"]["mldsa65"]
        hybrid = canonical(altered)
    elif attack == "legacy_only":
        hybrid = legacy
    elif attack == "legacy_signature":
        altered = json.loads(legacy)
        altered["signature"] = "00" * 64
        legacy = crypto.canonical(altered)
    elif attack == "different_payload":
        legacy = crypto.canonical(crypto.sign(keys[issuer], issuer, _payload(env, output_tokens_actual=99)))
    elif attack == "wrong_issuer":
        issuer = "provincie"
    elif attack == "expired":
        now += 60
    elif attack == "revoked":
        bridge.registry.revoke(issuer, signers[issuer].public_key.key_id, now=NOW + 1)
    before = _counts(env)
    with pytest.raises(Rejected):
        bridge.submit(hybrid, legacy, expected_issuer=issuer, now=now)
    assert _counts(env) == before


def test_agent5_membership_validation_rolls_back_replay_state(env):
    _, _, _, _, bridge, _ = env
    bad = _pair(env, _payload(env, origin="gemeenten"))  # no active legacy membership
    before = _counts(env)
    with pytest.raises(Rejected, match="business_validation"):
        bridge.submit(*bad, expected_issuer="uitvoering", now=NOW + 1)
    assert _counts(env) == before
    # The same sequence and attempt can be used after the rejected transaction.
    result = bridge.submit(*_pair(env), expected_issuer="uitvoering", now=NOW + 1)
    assert result["new_live_acceptance"]


def test_failure_after_legacy_append_is_atomic(env):
    _, ledger, store, _, bridge, _ = env
    before = _counts(env)
    pair = _pair(env)
    with sqlite3.connect(ledger.path) as db:
        db.execute("""CREATE TRIGGER test_fail_pq BEFORE INSERT ON pq_receipt_evidence
            BEGIN SELECT RAISE(ABORT, 'synthetic injection after legacy append'); END""")
    with pytest.raises(Rejected, match="transaction_failed"):
        bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 1)
    assert _counts(env) == before
    assert store.receipt_status("attempt-1") is None
    with sqlite3.connect(ledger.path) as db:
        db.execute("DROP TRIGGER test_fail_pq")
    assert bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 1)["new_live_acceptance"]


def test_global_attempt_uniqueness_and_no_retroactive_upgrade(env):
    _, _, store, _, bridge, _ = env
    pair = _pair(env)
    store.submit_receipt(json.loads(pair[1]), now=NOW + 1)
    before = _counts(env)
    with pytest.raises(Rejected, match="existing_legacy_receipt"):
        bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 1)
    assert _counts(env) == before
    first = _pair(env, _payload(env, attempt="attempt-2"))
    bridge.submit(*first, expected_issuer="uitvoering", now=NOW + 1)
    before = _counts(env)
    other = _pair(env, _payload(env, attempt="attempt-2", executor="provincie"))
    with pytest.raises(Rejected, match="conflicting_hybrid_attempt"):
        bridge.submit(*other, expected_issuer="provincie", now=NOW + 1)
    assert _counts(env) == before


def test_concurrent_exact_retry_commits_once(env):
    _, _, _, _, bridge, _ = env
    pair = _pair(env)
    before = _counts(env)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 1), range(8))
        )
    assert sum(r["new_live_acceptance"] for r in results) == 1
    assert sum(r["duplicate"] for r in results) == 7
    assert _counts(env) == tuple(n + 1 for n in before)


def test_historical_duplicate_is_not_new_authorization_after_revocation(env):
    _, _, _, _, bridge, signers = env
    pair = _pair(env)
    bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 1)
    bridge.registry.revoke("uitvoering", signers["uitvoering"].public_key.key_id, now=NOW + 2)
    result = bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 3)
    assert result["duplicate"] and not result["new_live_acceptance"]
    with pytest.raises(Rejected):
        bridge.submit(
            *_pair(env, _payload(env, attempt="attempt-2"), sequence=2, now=NOW + 3),
            expected_issuer="uitvoering",
            now=NOW + 3,
        )


def test_bridge_context_pinned_and_evidence_immutable(env):
    context, ledger, _, _, bridge, _ = env
    pair = _pair(env)
    bridge.submit(*pair, expected_issuer="uitvoering", now=NOW + 1)
    with pytest.raises(Rejected, match="policy_changed"):
        HybridReceiptBridge(
            ledger, Agent5Context(context.network_id, context.ledger_id, "different-audience")
        )
    with sqlite3.connect(ledger.path) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM pq_receipt_evidence")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE pq_receipt_evidence SET accepted_at=0")
