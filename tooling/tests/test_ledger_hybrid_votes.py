"""Qualify hybrid Ed25519 + ML-DSA-65 block votes on both ledger profiles.

Hybrid votes are opt-in through the genesis. A chain that asks for them accepts no
classical vote, and a chain that does not ask for them is unchanged.
"""

from __future__ import annotations

import pytest
from confidential_audit_support import toolchain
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
    hybrid_votes,
    proof,
    verify_certificate,
    verify_proof,
    vote_profile,
)
from inferentienet.onchain_market.demo import Operator, provision
from inferentienet.onchain_market.protocol import (
    MarketRejected,
    digest,
    sign,
    sign_hybrid,
    verify_hybrid,
)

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
