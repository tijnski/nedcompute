"""Ledger profiles must be explicit so unsupported versions cannot use market rules."""

import pytest

from inferentienet.confidential_audit import ledger
from inferentienet.onchain_market.chain import AUDIT_VERSION, MARKET, rules
from inferentienet.onchain_market.protocol import VERSION, MarketRejected


def test_ledger_profile_requires_supported_genesis_version():
    assert rules({"version": VERSION}) is MARKET
    audit = rules({"version": AUDIT_VERSION})
    assert audit.version == ledger.VERSION
    assert audit.initial_state is ledger.initial_state
    assert audit.apply is ledger.apply
    assert audit.expire is ledger.expire

    for genesis in (
        {},
        {"version": None},
        {"version": ""},
        {"version": "onegov-market/v2"},
        {"version": "onegov-audit/v2"},
    ):
        with pytest.raises(MarketRejected, match="^unsupported_ledger_profile$"):
            rules(genesis)
