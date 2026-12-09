"""The portal advertises only the recorded summaries it can actually serve."""

import copy
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

MARKET = {
    "schema_version": "onegov-market/v1",
    "execution": "secure_loopback_mock",
    "as_of_ms": 1796821200123,
    "issued": 1499,
    "balances": {"gemeenten": 600, "ministerie": 899},
    "jobs": [],
    "height": 9,
    "validators": ["gemeenten", "ministerie", "provincie", "uitvoering"],
    "finalized_by": ["gemeenten", "ministerie", "provincie"],
    "tx_root": "12" * 48,
    "state_root": "34" * 32,
    "pressure": {
        "borrowing_observed": True,
        "borrowed_from": "provincie",
        "concurrent_ordinary_market_result": "ACCEPTED",
        "overloaded_local_job": "DEFERRED",
        "critical_local_job": "RESERVED",
        "source": "synthetic_capacity_reservation",
    },
    "mean_interval_ms": 31.5,
    "median_finality_ms": 12.5,
    "observed_transactions_per_second": 8.25,
}
AUDIT = {
    "schema_version": "onegov-confidential-audit/v1",
    "audience": "public",
    "execution": "secure_loopback_mock",
    "as_of_ms": 1796734800456,
    "ledger": {
        "profile": "onegov-audit/v1",
        "chain": "56" * 32,
        "height": 17,
        "validators": 4,
        "finalized_by": ["gemeenten", "ministerie", "provincie"],
    },
    "circuit": {
        "id": "usage-batch-v1.bls12-381.groth16.n64.t64",
        "curve": "bls12-381",
        "scheme": "groth16",
        "status": "active",
        "setup": "dev-local-single-party",
        "vk_sha256": "78" * 32,
    },
    "min_cohort": 5,
    "streams": [],
    "envelopes": [],
    "retention": None,
}


@pytest.fixture
def portal(monkeypatch):
    dashboard = Path(__file__).resolve().parents[2] / "submissions/fairshare/dashboard"
    monkeypatch.syspath_prepend(str(dashboard))
    from server import make_handler

    @contextmanager
    def serve(source, **summaries):
        with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(source, None, **summaries)) as httpd:
            thread = Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                yield f"http://127.0.0.1:{httpd.server_port}"
            finally:
                httpd.shutdown()
                thread.join(timeout=3)

    return serve


def get(url):
    try:
        with urlopen(url, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def capability(name, status, summary):
    """Independent expected values for the published discovery contract."""
    available = status == "available"
    value = {
        "available": available,
        "status": status,
        "page": "/markt" if name == "market" else "/audit",
        "endpoint": f"/api/{name}/v1",
        "data_mode": "recorded_demo",
        "as_of_ms": summary["as_of_ms"] if available else None,
        "execution": "secure_loopback_mock" if available else None,
    }
    if name == "audit":
        value["retention_clock"] = "injected_demo" if available else None
    return value


@pytest.mark.parametrize(
    ("source", "market_status", "audit_status", "profile"),
    [
        ("fixture", "not_configured", "not_configured", "federation"),
        ("runtime", "not_configured", "not_configured", "federation"),
        ("runtime", "available", "not_configured", "market"),
        ("runtime", "not_configured", "available", "confidential_audit"),
        ("runtime", "available", "available", "combined"),
        ("runtime", "error", "not_configured", "market"),
        ("runtime", "not_configured", "error", "confidential_audit"),
        ("runtime", "error", "available", "combined"),
        ("runtime", "available", "error", "combined"),
    ],
)
def test_discovery_matches_served_sources(portal, source, market_status, audit_status, profile):
    expected = {"market": MARKET, "audit": AUDIT}
    statuses = {"market": market_status, "audit": audit_status}
    supplied = {
        name: copy.deepcopy(expected[name]) if status == "available" else {}
        for name, status in statuses.items()
        if status != "not_configured"
    }
    before = copy.deepcopy(supplied)
    with portal(source, **supplied) as base:
        status, body = get(base + "/api/config")
        assert status == 200
        config = json.loads(body)
        assert config == {
            "source": source,
            "profile": profile,
            "capabilities": {
                name: capability(name, status, expected[name]) for name, status in statuses.items()
            },
        }
        for name, state in statuses.items():
            advertised = config["capabilities"][name]
            expected_code = {"available": 200, "not_configured": 404, "error": 502}[state]
            api_code, api_body = get(base + advertised["endpoint"])
            page_code, _ = get(base + advertised["page"])
            assert api_code == page_code == expected_code, (name, state)
            if state == "available":
                # Discovery metadata must not be inserted into either frozen source schema.
                assert json.loads(api_body) == expected[name]
            else:
                assert set(json.loads(api_body)) == {"error"}
        assert supplied == before, "Serving a summary must not mutate its recorded source data"


class RecordedTimes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "time" and "recorded-at" in attrs.get("class", "").split():
            self.values.append(attrs.get("datetime"))


def test_detail_pages_keep_their_own_recorded_timestamp(portal):
    with portal("fixture", market=copy.deepcopy(MARKET), audit=copy.deepcopy(AUDIT)) as base:
        for path, summary in (("/markt", MARKET), ("/audit", AUDIT)):
            status, body = get(base + path)
            assert status == 200
            html = body.decode()
            rendered = RecordedTimes()
            rendered.feed(html)
            seconds, milliseconds = divmod(summary["as_of_ms"], 1000)
            recorded = datetime.fromtimestamp(seconds, timezone.utc) + timedelta(milliseconds=milliseconds)
            assert rendered.values == [recorded.isoformat(timespec="milliseconds").replace("+00:00", "Z")]
            assert "Vastgelegd demomoment" in html
            assert "NEDcompute" in html


def test_recorded_sources_are_frozen_together_with_discovery(portal):
    market, audit = copy.deepcopy(MARKET), copy.deepcopy(AUDIT)
    with portal("runtime", market=market, audit=audit) as base:
        before = {path: get(base + path) for path in (
            "/api/config", "/api/market/v1", "/api/audit/v1", "/markt", "/audit",
        )}
        # A caller reusing its dictionaries must not silently replace recorded evidence.
        market.update(issued=999, as_of_ms=market["as_of_ms"] + 1000)
        market["balances"]["gemeenten"] = 0
        audit["as_of_ms"] += 2000
        audit["ledger"]["height"] = 0
        assert {path: get(base + path) for path in before} == before


def test_safe_integer_timestamp_outside_calendar_range_remains_available(portal):
    audit = copy.deepcopy(AUDIT)
    audit["as_of_ms"] = 2**53 - 1
    with portal("fixture", audit=audit) as base:
        status, body = get(base + "/api/config")
        assert status == 200
        advertised = json.loads(body)["capabilities"]["audit"]
        assert advertised["available"] and advertised["as_of_ms"] == audit["as_of_ms"]
        status, body = get(base + "/api/audit/v1")
        assert status == 200 and json.loads(body) == audit
        status, body = get(base + "/audit")
        assert status == 200 and str(audit["as_of_ms"]) in body.decode()
        rendered = RecordedTimes()
        rendered.feed(body.decode())
        assert not any(rendered.values), "A raw millisecond fallback must not claim a calendar timestamp"


@pytest.mark.parametrize(
    ("transaction_root", "state_root", "expected_status"),
    [
        ("12" * 48, "34" * 32, 200),  # SHA-384 Merkle root; SHA-256 state commitment
        ("12" * 32, "34" * 32, 502),
        ("12" * 48, "34" * 48, 502),
    ],
)
def test_market_commitments_keep_their_distinct_widths(portal, transaction_root, state_root, expected_status):
    market = copy.deepcopy(MARKET)
    market.update(tx_root=transaction_root, state_root=state_root)
    with portal("fixture", market=market) as base:
        _, body = get(base + "/api/config")
        advertised = json.loads(body)["capabilities"]["market"]
        assert advertised["available"] is (expected_status == 200)
        assert advertised["status"] == ("available" if expected_status == 200 else "error")
        status, body = get(base + "/api/market/v1")
        assert status == get(base + "/markt")[0] == expected_status
        expected = market if expected_status == 200 else {"error": "Marktsamenvatting geweigerd"}
        assert json.loads(body) == expected
