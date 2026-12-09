"""A certified cohort settles fictional credits on the existing market ledger."""

import secrets
from copy import deepcopy

import pytest
from confidential_audit_support import ORG, OTHER, deployment
from inferentienet.onchain_market.chain import Network, audit_chain, clock_ms
from inferentienet.onchain_market.demo import Operator
from inferentienet.onchain_market.protocol import MarketRejected, digest
from inferentienet.openai_audit.audit import MandatorySink
from inferentienet.openai_audit.clearing import CreditClearing, market_for_audit
from inferentienet.openai_audit.gateway import Gateway, serve
from inferentienet.openai_audit.identity import Identity
from openai import OpenAI
from test_openai_audit import MESSAGES, api_key, grant
from test_openai_audit import digest as key_digest


@pytest.mark.parametrize("interrupt_prepare", [False, True])
def test_audited_cohort_settles_once_without_individual_market_records(
    tmp_path, monkeypatch, interrupt_prepare
):
    token = api_key()
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={key_digest(token): grant(roles=("inference", "finops"))},
    )
    with deployment(
        tmp_path,
        min_cohort=5,
        genesis_options={"credit_invoices": True},
        sink_factory=MandatorySink,
    ) as d:
        market_home = tmp_path / "market"
        market_home.mkdir()
        genesis, keys, validators = market_for_audit(d.world, d.genesis, OTHER)
        with Network(market_home, d.world, genesis, validators) as market:
            clearing = CreditClearing(d.audits[ORG].pipeline, market, keys)
            initial = market.state()["balances"].copy()
            gateway = Gateway(identity, d.runtime[ORG], d.state, d.audits[ORG])
            gateway.clearing = clearing
            with (
                serve(gateway) as base,
                OpenAI(base_url=base + "/v1", api_key=token) as client,
            ):
                assert (
                    client.get("/network/credits", cast_to=dict)["state"]
                    == "awaiting_cohort"
                )
                for _ in range(4):
                    client.chat.completions.create(
                        model="nedcompute-auto", messages=MESSAGES
                    )
                assert clearing.sync() is None
                assert market.state()["balances"] == initial
                completion = client.chat.completions.create(
                    model="nedcompute-auto", messages=MESSAGES
                )
            assert d.audits[ORG].pipeline.drain()["error"] is None
            if interrupt_prepare:

                def lose_quorum(transactions):
                    node = market.synchronize()
                    now = max(clock_ms(), market.call(node, "head")[2] + 1)
                    block = market.call(node, "propose", transactions, now)
                    market.call(node, "prepare", block)
                    raise MarketRejected("validator_unavailable")

                with monkeypatch.context() as patch:
                    patch.setattr(market, "finalize", lose_quorum)
                    with pytest.raises(MarketRejected, match="validator_unavailable"):
                        clearing.sync()
                    assert market.state()["balances"] == initial
                clearing.sync()
                credits = clearing.status["cumulative"]
            else:
                credits = clearing.sync()["credits"]
            assert credits > 0
            after = market.state()
            assert after["balances"][ORG] == initial[ORG] - credits
            assert after["balances"][OTHER] == initial[OTHER] + credits
            assert sum(after["balances"].values()) == sum(initial.values())
            assert after["jobs"] == {}
            assert clearing.sync() is None
            with (
                serve(gateway) as base,
                OpenAI(base_url=base + "/v1", api_key=token) as client,
            ):
                credits = client.get("/network/credits", cast_to=dict)
                assert credits["state"] == "settled"
                assert credits["balance"] == after["balances"][ORG]
            blocks = market.call(next(iter(market.nodes)), "history", 0)
            evidence = blocks[-1]["block"]["transactions"][0]["payload"]
            operator = Operator(market, keys)
            with pytest.raises(MarketRejected, match="invoice_already_settled"):
                operator.send(f"admin-{ORG}", "audit_settle", evidence)
            with pytest.raises(MarketRejected, match="invoice_settlement_forbidden"):
                operator.send(f"admin-{OTHER}", "audit_settle", evidence)
            tampered = deepcopy(evidence)
            tampered["inclusion"]["transaction"]["payload"]["cumulative"] += 1
            with pytest.raises(MarketRejected, match="invoice_inclusion_failed"):
                operator.send(f"admin-{ORG}", "audit_settle", tampered)
            assert market.state() == after
            assert completion.id not in str(blocks)
            assert MESSAGES[-1]["content"] not in str(blocks)
            assert audit_chain(d.world, genesis, blocks, digest(genesis))[1] == after
