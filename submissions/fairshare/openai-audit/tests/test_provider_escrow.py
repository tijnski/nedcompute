"""A funded pool fences individual requests and pays certified compute suppliers."""

import secrets
from contextlib import contextmanager

import pytest
from confidential_audit_support import ORG, deployment
from inferentienet.onchain_market.chain import Network, audit_chain
from inferentienet.onchain_market.protocol import MarketRejected, digest
from inferentienet.openai_audit.audit import MandatorySink, verify_receipt
from inferentienet.openai_audit.clearing import market_for_audit
from inferentienet.openai_audit.gateway import Gateway, serve
from inferentienet.openai_audit.identity import Identity
from inferentienet.openai_audit.provider_clearing import ProviderClearing
from inferentienet.post_quantum.signing import Rejected
from openai import APIStatusError, OpenAI, RateLimitError
from test_openai_audit import MESSAGES, api_key, grant
from test_openai_audit import digest as key_digest

BODY = {"model": "nedcompute-auto", "messages": MESSAGES, "max_completion_tokens": 1}


@contextmanager
def funded_gateway(tmp_path, monkeypatch, funding):
    token = api_key()
    identity = Identity(
        org=ORG,
        pseudonym_key=secrets.token_bytes(32),
        api_keys={
            key_digest(token): grant(roles=("inference", "finops")),
        },
    )
    with deployment(
        tmp_path,
        min_cohort=5,
        sink_factory=MandatorySink,
        genesis_options={"credit_invoices": True, "provider_payouts": True},
    ) as d:
        path = tmp_path / "market"
        path.mkdir()
        genesis, keys, validators = market_for_audit(
            d.world, d.genesis, provider_escrow=True
        )
        with Network(path, d.world, genesis, validators) as market:
            gateway = Gateway(identity, d.runtime[ORG], d.state, d.audits[ORG])
            snapshots = gateway.runtime.snapshots
            route = {"site": "uvo-rc1"}
            monkeypatch.setattr(
                gateway.runtime,
                "snapshots",
                lambda: {site: state for site, state in snapshots().items() if site == route["site"]},
            )
            clearing = ProviderClearing(gateway, market, keys, funding=funding)
            with (
                serve(gateway) as base,
                OpenAI(base_url=base + "/v1", api_key=token, max_retries=0) as client,
            ):
                yield d, market, keys, gateway, clearing, client, route


def test_private_holds_limit_admission_and_pay_actual_provider(tmp_path, monkeypatch):
    with funded_gateway(tmp_path, monkeypatch, funding=10) as (d, market, _, gateway, clearing, client, _):
        before = market.state()
        headers = {"Idempotency-Key": "repeat"}
        first = client.chat.completions.with_raw_response.create(**BODY, extra_headers=headers)
        receipt_id = first.headers["x-nedcompute-receipt"]
        wire = client.get(f"/network/receipts/{receipt_id}", cast_to=dict)["receipt"]
        receipt = verify_receipt(wire.encode(), gateway.runtime.signer.public_key, d.state.network)
        assert 0 < receipt["credits_consumed"] <= receipt["credits_reserved"]
        assert client.chat.completions.create(**BODY, extra_headers=headers).id == first.parse().id
        for _ in range(10 // receipt["credits_reserved"] - 1):
            client.chat.completions.create(**BODY)
        with pytest.raises(RateLimitError) as failure:
            client.chat.completions.create(**BODY)
        assert failure.value.code == "insufficient_credits"
        assert market.state() == before
        assert gateway.audit.pipeline.drain()["error"] is None
        with monkeypatch.context() as patch:
            patch.setattr(type(clearing.pipeline.signer), "sign", lambda *_, **__: b"invalid")
            with pytest.raises(MarketRejected, match="invalid_payout_attestation"):
                clearing.sync()
        assert market.state() == before
        paid = clearing.sync()
        assert paid["payouts"] == {"uitvoering": paid["credits"]}
        assert clearing.sync() is None
        after = market.state()
        assert after["balances"]["uitvoering"] == before["balances"]["uitvoering"] + paid["credits"]
        assert after["balances"]["ministerie"] == before["balances"]["ministerie"]
        assert after["audit_escrow"][ORG]["remaining"] == 10 - paid["credits"]
        assert client.get("/network/credits", cast_to=dict)["reserved"] == 0
        blocks = market.call(next(iter(market.nodes)), "history", 0)
        assert receipt["request_id"] not in str(blocks)
        assert after["jobs"] == {}
        assert audit_chain(d.world, market.genesis, blocks, digest(market.genesis))[1] == after


def test_provider_cohorts_and_lost_payout_acknowledgment(tmp_path, monkeypatch):
    with funded_gateway(tmp_path, monkeypatch, funding=40) as (_, market, keys, gateway, clearing, client, route):
        before = market.state()
        for index in range(10):
            route["site"] = "uvo-rc1" if index % 2 == 0 else "min-rc1"
            client.chat.completions.create(**BODY)
            if index == 7:
                assert gateway.audit.pipeline.drain()["error"] is None
                assert clearing.sync() is None
                assert clearing.view()["state"] == "awaiting_provider_cohort"
                assert market.state() == before
        assert gateway.audit.pipeline.drain()["error"] is None
        send = clearing.operator.send

        def lose_acknowledgment(*args):
            send(*args)
            raise OSError("market acknowledgment lost")

        monkeypatch.setattr(clearing.operator, "send", lose_acknowledgment)
        with pytest.raises(OSError, match="acknowledgment lost"):
            clearing.sync()
        after = market.state()
        assert clearing.view()["reserved"] > 0
        restarted = ProviderClearing(gateway, market, keys, funding=40)
        assert restarted.sync() is None
        status = restarted.view()
        assert status["reserved"] == status["stranded"] == 0
        assert set(status["payouts"]) == {"uitvoering", "ministerie"}
        for provider, amount in status["payouts"].items():
            assert after["balances"][provider] - before["balances"][provider] == amount
        assert sum(status["payouts"].values()) == status["cumulative"] == 40 - status["available"]
        assert market.state() == after


def test_unknown_hold_remains_reserved_after_retry_and_is_aggregated_at_expiry(tmp_path, monkeypatch):
    with funded_gateway(tmp_path, monkeypatch, funding=40) as (d, market, _, gateway, clearing, client, _):
        before = market.state()

        def unavailable(*_):
            raise Rejected("test_output_store_unavailable")

        monkeypatch.setattr(gateway.sink, "stage_result", unavailable)
        headers = {"Idempotency-Key": "ambiguous"}
        with pytest.raises(APIStatusError) as failure:
            client.chat.completions.create(**BODY, extra_headers=headers)
        assert failure.value.status_code == 503
        gateway.sink.recover(ORG)
        held = clearing.view()["reserved"]
        assert held > 0
        with pytest.raises(APIStatusError):
            client.chat.completions.create(**BODY, extra_headers=headers)
        assert clearing.view()["reserved"] == held
        assert market.state() == before
        d.clock.advance(601)
        gateway.sink.prune(ORG)
        status = clearing.view()
        assert status["reserved"] == 0
        assert status["stranded"] == held
        assert status["available"] == status["funded"] - held
