"""Qualify hybrid Ed25519 + ML-DSA-65 block votes and transactions on both ledger profiles.

Both are opt-in through the genesis. A chain that asks for hybrid votes accepts no
classical vote, an actor registered with a post-quantum key accepts no classical
transaction, and a chain that asks for neither is unchanged.
"""

from __future__ import annotations

import hashlib

import pytest
from confidential_audit_support import ORG, chat, deployment, history, toolchain
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from inferentienet.confidential_audit import deploy, ledger
from inferentienet.model import load_world
from inferentienet.onchain_market.chain import (
    VOTES_CLASSICAL,
    VOTES_HYBRID,
    Network,
    Validator,
    audit_chain,
    clock_ms,
    hybrid_transactions,
    hybrid_votes,
    proof,
    transaction_profile,
    unsigned,
    verify_certificate,
    verify_proof,
    vote_profile,
)
from inferentienet.onchain_market.demo import Operator, provision, provision_employee
from inferentienet.onchain_market.protocol import (
    MarketRejected,
    canonical,
    digest,
    sign,
    sign_hybrid,
    transaction,
    verify_hybrid,
)
from inferentienet.onchain_market.state import apply, initial_state

VOTE = {"proposal": "p1", "org": "ministerie", "amount": 100}


@pytest.fixture
def chain():
    world = load_world()
    classical, keys, validators = provision(world)
    genesis, pairs = hybrid_votes(classical, validators)
    return world, classical, genesis, keys, validators, pairs


def test_hybrid_chain_finalizes_restarts_and_replays_with_both_signatures(chain, tmp_path):
    world, classical, genesis, keys, validators, pairs = chain
    assert vote_profile(classical) == VOTES_CLASSICAL and vote_profile(genesis) == VOTES_HYBRID
    # The post-quantum roster is covered by the chain identifier.
    assert digest(genesis) != digest(classical)
    with Network(tmp_path, world, genesis, pairs) as net:
        op = Operator(net, keys)
        net.stop("provincie", crash=True)
        record = net.finalize([op.sign("admin-ministerie", "issue_vote", VOTE)])
        assert set(record["votes"]) == {"ministerie", "uitvoering", "gemeenten"}
        for vote in record["votes"].values():
            assert set(vote) == {"ed25519", "mldsa65"}
            assert len(vote["ed25519"]) == 128 and len(vote["mldsa65"]) == 6618
        block = record["block"]
        verify_certificate(genesis, block, record["votes"])
        assert verify_proof(genesis, block["header"], record["votes"], proof(block, 0))
        net.start("provincie")
        net.synchronize()
        assert net.call("provincie", "history", 0) == [record]
        second = net.finalize([])
        assert len(second["votes"]) == 4
        history = net.call("gemeenten", "history", 0)
    head, state = audit_chain(world, genesis, history, digest(genesis))
    assert head[0] == 2 and state["issued"] == 100_000
    # A restart reads the durable log and keeps voting with both keys.
    with Network(tmp_path, world, genesis, pairs) as net:
        assert net.call("ministerie", "history", 0) == history
        assert len(net.finalize([])["votes"]) == 4


def test_hybrid_chain_refuses_classical_partial_and_foreign_votes(chain, tmp_path):
    world, classical, genesis, keys, validators, pairs = chain
    with Network(tmp_path, world, genesis, pairs) as net:
        record = net.finalize([])
    block, votes = record["block"], record["votes"]
    header, chain_id = block["header"], digest(genesis)
    verify_certificate(genesis, block, votes)

    def refused(changed, reason="invalid_signature"):
        with pytest.raises(MarketRejected, match=reason):
            verify_certificate(genesis, block, changed)

    # A valid classical signature by the same validator is not a vote on this chain.
    classical_vote = sign(validators["ministerie"], "block-vote", chain_id, header)
    refused({**votes, "ministerie": classical_vote})
    refused({name: sign(validators[name], "block-vote", chain_id, header) for name in votes})
    # Either half missing, empty, truncated or accompanied by anything else.
    good = votes["ministerie"]
    for bad in (
        {"ed25519": good["ed25519"]},
        {"mldsa65": good["mldsa65"]},
        {**good, "mldsa65": ""},
        {**good, "mldsa65": good["mldsa65"][:-2]},
        {**good, "ed25519": good["ed25519"][:-2]},
        {**good, "extra": "00"},
        [good["ed25519"], good["mldsa65"]],
        None,
    ):
        refused({**votes, "ministerie": bad})
    # Each half must be this validator's signature over this header.
    other = votes["uitvoering"]
    refused({**votes, "ministerie": {**good, "mldsa65": other["mldsa65"]}})
    refused({**votes, "ministerie": {**good, "ed25519": other["ed25519"]}})
    stranger = MLDSA65PrivateKey.generate()
    forged = sign_hybrid(validators["ministerie"], stranger, "block-vote", chain_id, header)
    refused({**votes, "ministerie": forged})
    flipped = good["mldsa65"][:-2] + ("00" if good["mldsa65"][-2:] != "00" else "01")
    refused({**votes, "ministerie": {**good, "mldsa65": flipped}})
    # One encoding only: the same signature in upper-case hexadecimal is another string and is refused.
    refused({**votes, "ministerie": {**good, "mldsa65": good["mldsa65"].upper()}})
    refused({**votes, "ministerie": {**good, "ed25519": good["ed25519"].upper()}})
    # A hybrid vote for another header, another scope or another chain does not transfer.
    later = {**header, "time_ms": header["time_ms"] + 1}
    with pytest.raises(MarketRejected, match="invalid_signature"):
        verify_certificate(genesis, {"header": later, "transactions": []}, votes)
    ministry = (genesis["validators"]["ministerie"], genesis["validators_pq"]["ministerie"])
    with pytest.raises(MarketRejected, match="invalid_signature"):
        verify_hybrid(*ministry, "transaction", chain_id, header, good)
    with pytest.raises(MarketRejected, match="invalid_signature"):
        verify_hybrid(*ministry, "block-vote", digest(classical), header, good)
    verify_hybrid(*ministry, "block-vote", chain_id, header, good)
    # Quorum rules are unchanged.
    refused(dict(list(votes.items())[:2]), "invalid_quorum")
    refused({**votes, "outsider": good}, "invalid_quorum")
    # And a classical chain accepts no hybrid vote in place of its own.
    with pytest.raises(MarketRejected):
        verify_certificate(classical, {**block, "header": {**header, "chain": digest(classical)}}, votes)


def test_validator_holds_exactly_the_keys_its_chain_votes_with(chain, tmp_path):
    world, classical, genesis, keys, validators, pairs = chain
    ed, pq = pairs["ministerie"]
    Validator(tmp_path / "ok.db", world, genesis, "ministerie", ed, pq).close()
    Validator(tmp_path / "classical.db", world, classical, "ministerie", ed).close()
    cases = (
        (genesis, ed, None),  # hybrid chain, post-quantum key missing
        (genesis, ed, pairs["uitvoering"][1]),  # another validator's post-quantum key
        (genesis, ed, MLDSA65PrivateKey.generate()),
        (genesis, Ed25519PrivateKey.generate(), pq),
        (classical, ed, pq),  # classical chain, unexpected post-quantum key
    )
    for index, (document, key, pq_key) in enumerate(cases):
        with pytest.raises(MarketRejected, match="invalid_validator_identity"):
            Validator(tmp_path / f"bad-{index}.db", world, document, "ministerie", key, pq_key)


def test_malformed_post_quantum_roster_is_refused(chain, tmp_path):
    world, classical, genesis, keys, validators, pairs = chain
    roster = genesis["validators_pq"]
    one = roster["ministerie"]
    for bad in (
        {name: key for name, key in roster.items() if name != "gemeenten"},
        {**roster, "outsider": one},
        {**roster, "gemeenten": one},  # one key for two validators
        {**roster, "gemeenten": one[:-2]},
        {**roster, "gemeenten": 5},
        [],
        None,
    ):
        document = {**genesis, "validators_pq": bad}
        with pytest.raises(MarketRejected, match="invalid_roster"):
            Validator(tmp_path / "v.db", world, document, "ministerie", *pairs["ministerie"])
        with pytest.raises(MarketRejected, match="invalid_roster"):
            verify_certificate(
                document,
                {"header": {"chain": digest(document), "version": genesis["version"]}},
                dict.fromkeys(validators, ""),
            )
    with pytest.raises(MarketRejected, match="invalid_roster"):
        hybrid_votes(genesis, validators)  # already hybrid
    with pytest.raises(MarketRejected, match="invalid_roster"):
        hybrid_votes(classical, {name: key for name, key in validators.items() if name != "gemeenten"})


def test_audit_ledger_profile_votes_hybrid_too(tmp_path):
    world = load_world()
    zk = toolchain()
    classical, _, validators, _ = deploy.provision(world, [zk.manifest], curve=zk.manifest["curve"])
    genesis, pairs = hybrid_votes(classical, validators)
    assert genesis["version"] == ledger.VERSION and vote_profile(genesis) == VOTES_HYBRID
    with Network(tmp_path, world, genesis, pairs) as net:
        record = net.finalize([])
        assert all(set(vote) == {"ed25519", "mldsa65"} for vote in record["votes"].values())
        history = net.call("gemeenten", "history", 0)
        assert net.state()["streams"].keys() == world.network.organisations.keys()
    head, _ = audit_chain(world, genesis, history, digest(genesis))
    assert head[0] == 1
    with pytest.raises(MarketRejected, match="invalid_signature"):
        signed = {name: sign(validators[name], "block-vote", digest(genesis), record["block"]["header"])
                  for name in validators}  # fmt: skip
        verify_certificate(genesis, record["block"], signed)


# --- transactions -----------------------------------------------------------------


@pytest.fixture
def signed_chain():
    world = load_world()
    classical, keys, validators = provision(world)
    genesis, actor_keys = hybrid_transactions(classical, keys)
    genesis, pairs = hybrid_votes(genesis, validators)
    return world, classical, genesis, keys, actor_keys, pairs


def test_hybrid_actors_transact_and_enrol_hybrid_actors_end_to_end(signed_chain, tmp_path):
    world, classical, genesis, keys, actor_keys, pairs = signed_chain
    assert transaction_profile(classical) == VOTES_CLASSICAL and transaction_profile(genesis) == VOTES_HYBRID
    assert all(len(row["pq"]) == 64 for row in genesis["actors"].values())
    # Only fingerprints enter the state: it grows by 64 characters per actor, not by a key.
    growth = len(canonical(initial_state(genesis))) - len(canonical(initial_state(classical)))
    assert growth == len(genesis["actors"]) * len(',"pq":""' + 64 * "0")
    with Network(tmp_path, world, genesis, pairs) as net:
        op = Operator(net, actor_keys)
        record = op.send("admin-ministerie", "issue_vote", VOTE)
        (tx,) = record["block"]["transactions"]
        assert set(tx["signature"]) == {"ed25519", "mldsa65", "pq_key"}
        assert (
            hashlib.sha256(bytes.fromhex(tx["signature"]["pq_key"])).hexdigest()
            == (genesis["actors"]["admin-ministerie"]["pq"])
        )
        assert verify_proof(genesis, record["block"]["header"], record["votes"], proof(record["block"], 0))
        # Delegation carries the requirement down: every enrolled actor signs with both keys.
        worker = provision_employee(op, "ministerie", "pq", ["interactief"])
        state = net.state()
        assert all("pq" in state["actors"][name] for name in ("dept-pq", "team-pq", worker))
        op.offer("min-rc1", 5_000, 24)
        job = op.bid(worker, "openbaar")
        assert job["state"] == "RESERVED"
        history = net.call("gemeenten", "history", 0)
        assert all(
            set(tx["signature"]) == {"ed25519", "mldsa65", "pq_key"}
            for item in history
            for tx in item["block"]["transactions"]
        )
    head, replayed = audit_chain(world, genesis, history, digest(genesis))
    assert head[0] == len(history) and replayed["jobs"][job["job"]]["state"] == "RESERVED"


def test_hybrid_actor_cannot_sign_classically_or_with_another_key(signed_chain):
    world, classical, genesis, keys, actor_keys, pairs = signed_chain
    chain_id, now = digest(genesis), genesis["time_ms"] + 1
    ed, pq = actor_keys["admin-ministerie"]
    good = transaction((ed, pq), genesis, "admin-ministerie", 1, "issue_vote", VOTE)
    body = {key: value for key, value in good.items() if key != "signature"}

    def refused(signature, reason="invalid_signature", tx=None):
        with pytest.raises(MarketRejected, match=reason):
            apply(initial_state(genesis), world, chain_id, {**(tx or body), "signature": signature}, now)

    apply(initial_state(genesis), world, chain_id, good, now)
    signature = good["signature"]
    # The actor's own valid Ed25519 signature is no longer enough.
    refused(sign(ed, "transaction", chain_id, body))
    refused(transaction(ed, genesis, "admin-ministerie", 1, "issue_vote", VOTE)["signature"])
    # Malformed pairs.
    for bad in (
        {key: value for key, value in signature.items() if key != "mldsa65"},
        {key: value for key, value in signature.items() if key != "pq_key"},
        {key: value for key, value in signature.items() if key != "ed25519"},
        {**signature, "mldsa65": ""},
        {**signature, "pq_key": signature["pq_key"][:-2]},
        {**signature, "pq_key": "zz" + signature["pq_key"][2:]},
        {**signature, "extra": "00"},
        None,
        [],
    ):
        refused(bad)
    for part in ("ed25519", "mldsa65", "pq_key"):
        refused({**signature, part: signature[part].upper()})  # one encoding only
    # A stranger's key with the stranger's valid signature does not match the fingerprint.
    stranger = MLDSA65PrivateKey.generate()
    refused(transaction((ed, stranger), genesis, "admin-ministerie", 1, "issue_vote", VOTE)["signature"])
    # Another registered actor's key pair cannot sign for this actor.
    refused(
        transaction(actor_keys["admin-uitvoering"], genesis, "admin-ministerie", 1, "issue_vote", VOTE)[
            "signature"
        ]
    )
    # The right post-quantum key with the wrong classical key.
    refused(
        transaction((Ed25519PrivateKey.generate(), pq), genesis, "admin-ministerie", 1, "issue_vote", VOTE)[
            "signature"
        ]
    )
    # A valid pair over another body, another chain or the vote scope.
    refused(signature, tx={**body, "payload": {**VOTE, "amount": 101}})
    refused(transaction((ed, pq), classical, "admin-ministerie", 1, "issue_vote", VOTE)["signature"])
    pair = sign_hybrid(ed, pq, "block-vote", chain_id, body)
    refused({**pair, "pq_key": signature["pq_key"]})
    # Enrolment under a hybrid actor needs the child's fingerprint; a classical child is refused.
    child = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
    grant = {"id": "dept-x", "key": child, "limit": 10, "daily": 10, "per_request": 10, "tiers": ["batch"]}
    for payload in (grant, {**grant, "pq": "00"}, {**grant, "pq": 5}):
        with pytest.raises(MarketRejected, match="invalid_fields|invalid_digest"):
            apply(
                initial_state(genesis), world, chain_id,
                transaction((ed, pq), genesis, "admin-ministerie", 1, "delegate", payload), now,
            )  # fmt: skip


def test_classical_chain_is_unchanged_and_accepts_no_hybrid_transaction(signed_chain):
    world, classical, genesis, keys, actor_keys, pairs = signed_chain
    chain_id, now = digest(classical), classical["time_ms"] + 1
    ed, pq = actor_keys["admin-ministerie"]
    plain = transaction(ed, classical, "admin-ministerie", 1, "issue_vote", VOTE)
    assert type(plain["signature"]) is str and len(plain["signature"]) == 128
    apply(initial_state(classical), world, chain_id, plain, now)
    with pytest.raises(MarketRejected, match="invalid_signature"):
        apply(
            initial_state(classical), world, chain_id,
            transaction((ed, pq), classical, "admin-ministerie", 1, "issue_vote", VOTE), now,
        )  # fmt: skip
    # A classical actor cannot enrol a hybrid one either: the shape of its grant is unchanged.
    child = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
    grant = {"id": "dept-x", "key": child, "pq": "00" * 32, "limit": 10, "daily": 10, "per_request": 10,
             "tiers": ["batch"]}  # fmt: skip
    with pytest.raises(MarketRejected, match="invalid_fields"):
        apply(
            initial_state(classical), world, chain_id,
            transaction(ed, classical, "admin-ministerie", 1, "delegate", grant), now,
        )  # fmt: skip
    with pytest.raises(MarketRejected, match="invalid_actors"):
        hybrid_transactions(genesis, keys)  # already hybrid
    with pytest.raises(MarketRejected, match="invalid_actors"):
        hybrid_transactions(
            classical, {name: key for name, key in keys.items() if name != "admin-ministerie"}
        )


def test_confidential_audit_runs_on_a_fully_hybrid_ledger(tmp_path):
    """Source attestation, proof and disclosure transactions are signed with both keys and replay."""
    zk = toolchain()
    with deployment(tmp_path / "run", hybrid=True) as d:
        assert vote_profile(d.genesis) == transaction_profile(d.genesis) == VOTES_HYBRID
        for _ in range(3):
            assert chat(d, ORG, "vertrouwelijk").status == 200
        done = d.audits[ORG].pipeline.drain()
        assert done["error"] is None
        assert d.audits[ORG].pipeline.disclose() is not None
        records = history(d)
        kinds = [tx["kind"] for record in records for tx in record["block"]["transactions"]]
        assert kinds == ["source", "batch", "disclose"]
        for record in records:
            assert all(set(vote) == {"ed25519", "mldsa65"} for vote in record["votes"].values())
            for tx in record["block"]["transactions"]:
                assert set(tx["signature"]) == {"ed25519", "mldsa65", "pq_key"}
        # The classical key of the same registrar is refused by every validator.
        source = records[0]["block"]["transactions"][0]
        classical = transaction(
            d.keys["registrar-" + ORG][0], d.genesis, source["actor"], 99, "source", source["payload"]
        )
        with pytest.raises(MarketRejected, match="invalid_signature"):
            d.network.finalize([classical])
        assert d.network.state()["streams"][ORG]["epoch"] == 1
    head, state = audit_chain(d.world, d.genesis, records, digest(d.genesis))
    assert head[0] == 3 and state["streams"][ORG]["disclosure"]["totals"][0] == "3"
    assert zk.manifest["circuit_id"] in state["circuits"]


def test_a_prepared_block_is_completed_although_a_hybrid_signature_never_repeats(signed_chain, tmp_path):
    """Two validators voted, the round failed. Signing the same transaction again gives other bytes."""
    world, classical, genesis, keys, actor_keys, pairs = signed_chain
    with Network(tmp_path, world, genesis, pairs) as net:
        op = Operator(net, actor_keys)
        first = op.sign("admin-ministerie", "issue_vote", VOTE)
        coordinator = net.synchronize()
        block = net.call(
            coordinator, "propose", [first], max(clock_ms(), net.call(coordinator, "head")[2] + 1)
        )
        for name in ("ministerie", "uitvoering"):
            net.call(name, "prepare", block)
        again = op.sign("admin-ministerie", "issue_vote", VOTE)
        assert again != first and unsigned(again) == unsigned(first)  # ML-DSA signing is randomized
        # Anything else is still refused until the prepared block is completed.
        other = op.sign("admin-ministerie", "issue_vote", {**VOTE, "amount": 101})
        with pytest.raises(MarketRejected, match="recover_prepared_block_first"):
            net.finalize([other])
        with pytest.raises(MarketRejected, match="recover_prepared_block_first"):
            net.finalize([])
        record = net.finalize([again])
        # The block that was voted on is the one certified, with the signature its voters checked.
        assert record["block"] == block and record["block"]["transactions"] == [first]
        assert len(record["votes"]) == 4 and net.state()["nonces"]["admin-ministerie"] == 1
        net.finalize([op.sign("admin-ministerie", "issue_vote", {**VOTE, "proposal": "p2"})])
        assert net.state()["nonces"]["admin-ministerie"] == 2


def test_a_block_that_would_exceed_the_canonical_limit_is_refused_before_any_vote(signed_chain, tmp_path):
    world, classical, genesis, keys, actor_keys, pairs = signed_chain
    with Network(tmp_path, world, genesis, pairs) as net:
        admins = [name for name in actor_keys if name.startswith("admin-")]
        providers = [name for name in actor_keys if name.startswith("provider-")]
        start = clock_ms()
        signed = (
            [
                transaction(
                    actor_keys[name], genesis, name, 1, "issue_vote", {**VOTE, "proposal": f"p-{name}"}
                )
                for name in admins
            ]
            + [
                transaction(
                    actor_keys[name],
                    genesis,
                    name,
                    1,
                    "offer",
                    {
                        "site": name.removeprefix("provider-"),
                        "capacity": 10,
                        "price": 5,
                        "start": start,
                        "expires": start + 60_000,
                    },
                )  # fmt: skip
                for name in providers[:3]
            ]
        )
        # Seven hybrid transactions do not fit the 64 KiB canonical limit of a block; six just do.
        assert len(signed) == 7 and sum(len(canonical(tx)) for tx in signed) > 65_536
        with pytest.raises(MarketRejected, match="block_too_large"):
            net.finalize(signed)
        # Nothing was voted on, so nothing is left to recover.
        assert all(net.call(name, "pending") is None for name in net.nodes)
        assert len(net.finalize(signed[:6])["votes"]) == 4
