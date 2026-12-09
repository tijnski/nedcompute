"""HELD realtime backend tests use a local fixture of the wire contract. No HELD service, no provider."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from inferentienet.providers import BackendRequest
from inferentienet.providers.backends import DEMO_MESSAGES
from inferentienet.providers.held import CONTEXT_FIELDS, PROVIDER_ID, HeldRealtimeBackend, validate_context

TOKEN = "fixture-capability-not-a-real-credential-0001"
MODEL = "qwen2.5:3b"
ORIGIN = "http://127.0.0.1:4173"
CONTEXT = {
    "version": 1,
    "issuer": "fixture-issuer",
    "audience": "held-realtime",
    "owner": "0x" + "1a" * 20,
    "chainId": "31337",
    "genesisHash": "0x" + "2b" * 32,
    "dataRegistry": "0x" + "3c" * 20,
    "appRegistry": "0x" + "4d" * 20,
    "registryDeploymentHash": "0x" + "5e" * 32,
    "appId": "7",
    "manifestHash": "0x" + "6f" * 32,
    "requestOrigin": ORIGIN,
    "granteeKeyHash": "0x" + "70" * 32,
    "granteeKeyVersion": "1",
}
USAGE = {"inputTokens": 11, "outputTokens": 5, "source": "provider-reported"}
STREAM = [
    b"\n",
    b'{"type":"delta","text":"Gedeelde "}\n',
    b"\n",
    b'{"type":"delta","text":"capaciteit."}\n',
    json.dumps({"type": "completed", "usage": USAGE, "outputBytes": 20}).encode() + b"\n",
]


class Fixture:
    """A loopback stand-in for ``POST /v1/command`` that records what it was sent."""

    def __init__(self, status=200, chunks=STREAM, location=None):
        self.status, self.chunks, self.location, self.requests = status, chunks, location, []


@contextmanager
def serving(fixture):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):  # noqa: N802 - name required by BaseHTTPRequestHandler
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fixture.requests.append((self.path, dict(self.headers), body))
            self.send_response(fixture.status)
            if fixture.location:
                self.send_header("Location", fixture.location)
            kind = "application/x-ndjson" if fixture.status == 200 else "application/json"
            self.send_header("Content-Type", kind)
            self.end_headers()
            if fixture.status == 200:
                for chunk in fixture.chunks:
                    self.wfile.write(chunk)
                    self.wfile.flush()
            else:
                self.wfile.write(b'{"code":"FIXTURE_REFUSAL"}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()


def backend(base_url="http://127.0.0.1:9", **changes):
    options = {
        "token": TOKEN,
        "base_url": base_url,
        "context": dict(CONTEXT),
        "provider_id": "ollama-local",
        "model_id": MODEL,
        "disclosure_id": "held-test-ollama-v1",
        "revision": 0,
        "key_epoch": 1,
        "consent_approved": True,
    }
    return HeldRealtimeBackend(**{**options, **changes})


def request(**changes):
    values = {
        "request_id": "request-1",
        "attempt_id": "5d7e3a0c-8a3f-4a55-9a59-0e7b1c1f2a11",
        "origin_org": "gemeenten",
        "provider_id": PROVIDER_ID,
        "model_id": MODEL,
        "messages": DEMO_MESSAGES,
        "max_output_tokens": 128,
    }
    return BackendRequest(**{**values, **changes})


def run(fixture, **changes):
    with serving(fixture) as url:
        return backend(url).generate(request(**changes), 5)


def test_one_command_in_the_contract_shape_and_a_completed_stream():
    fixture = Fixture()
    result = run(fixture)
    assert (result.state, result.reason_code, result.execution_mode) == ("completed", "completed", "live")
    assert result.content == "Gedeelde capaciteit." and result.http_status == 200
    assert (result.input_tokens_actual, result.output_tokens_actual) == (11, 5)
    assert result.usage_source == "provider_reported"
    # HELD has no billing record: the adapter reports no cost and no tariff.
    assert result.cost_eur is None and result.tariff_version is None
    assert result.provider_id == PROVIDER_ID and result.model_id == MODEL

    ((path, headers, body),) = fixture.requests  # exactly one request, never repeated
    assert path == "/v1/command"
    assert headers["Authorization"] == "Bearer " + TOKEN and headers["Origin"] == ORIGIN
    assert headers["Content-Type"] == "application/json"
    assert body == {
        "version": 1,
        "requestId": "5d7e3a0c-8a3f-4a55-9a59-0e7b1c1f2a11",
        "context": CONTEXT,
        "action": "gpt:infer",
        "target": "ollama-local",
        "revision": 0,
        "keyEpoch": 1,
        "payload": {
            "providerId": "ollama-local",
            "model": MODEL,
            "maxTokens": 128,
            "messages": DEMO_MESSAGES,
            "consent": {
                "approved": True,
                "providerId": "ollama-local",
                "model": MODEL,
                "disclosureId": "held-test-ollama-v1",
            },
        },
    }
    assert list(body["context"]) == list(CONTEXT_FIELDS)
    # The capability is in no field of the result.
    assert TOKEN not in repr(result)


def test_usage_is_unknown_unless_the_service_reports_it():
    for usage in (
        None,
        {},
        {**USAGE, "source": "estimated"},
        {**USAGE, "inputTokens": -1},
        {**USAGE, "outputTokens": "5"},
    ):
        stream = [
            *STREAM[:-1],
            json.dumps({"type": "completed", "usage": usage, "outputBytes": 20}).encode() + b"\n",
        ]
        result = run(Fixture(chunks=stream))
        assert result.state == "completed" and result.usage_source == "unavailable"
        # Unknown stays unknown. It is never reported as zero.
        assert result.input_tokens_actual is None and result.output_tokens_actual is None


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413])
def test_a_refusal_before_egress_is_a_failure(status):
    fixture = Fixture(status=status)
    result = run(fixture)
    assert (result.state, result.reason_code, result.http_status) == ("failed", "provider_error", status)
    assert result.content is None and len(fixture.requests) == 1


@pytest.mark.parametrize("status", [409, 429, 500, 502, 503, 504])
def test_a_conflict_or_service_failure_leaves_the_outcome_unknown_and_is_not_retried(status):
    fixture = Fixture(status=status)
    result = run(fixture)
    assert (result.state, result.reason_code, result.http_status) == ("unknown", "outcome_unknown", status)
    assert len(fixture.requests) == 1


def test_a_redirect_is_not_followed():
    fixture = Fixture(status=307, location="http://127.0.0.1:9/elsewhere")
    result = run(fixture)
    assert result.state == "unknown" and len(fixture.requests) == 1


@pytest.mark.parametrize(
    "chunks",
    [
        STREAM[:-1],  # the stream ends without a completion
        [b'{"type":"delta","text":"half"}\n', b'{"type":"error","code":"PROVIDER_FAILED"}\n'],
        [b'{"type":"error","code":"TIMEOUT"}\n'],
        [json.dumps({"type": "completed", "usage": USAGE, "outputBytes": 0}).encode() + b"\n"],  # no text
        [b'{"type":"delta","text":"   "}\n', STREAM[-1]],
        [b"not json\n", STREAM[-1]],
        [b'{"type":"delta","text":5}\n', STREAM[-1]],
        [b'{"type":"note","text":"x"}\n', STREAM[-1]],
        [b"[1,2]\n", STREAM[-1]],
        [*STREAM, b'{"type":"delta","text":"after the end"}\n'],
        [b"\xff\xfe\n", STREAM[-1]],
        [b'{"type":"delta","text":"' + b"a" * 70_000 + b'"}\n', STREAM[-1]],  # one line over the bound
        [*[b'{"type":"delta","text":"' + b"b" * 60_000 + b'"}\n'] * 5, STREAM[-1]],  # output over the bound
    ],
)
def test_a_broken_incomplete_or_oversized_stream_leaves_the_outcome_unknown(chunks):
    fixture = Fixture(chunks=chunks)
    result = run(fixture)
    assert (result.state, result.reason_code) == ("unknown", "outcome_unknown")
    assert result.content is None and len(fixture.requests) == 1


def test_only_the_synthetic_fixture_for_the_configured_provider_and_model_leaves_the_host():
    calls = []

    def transport(*arguments):
        calls.append(arguments)
        raise AssertionError("no request may be sent")

    held = backend(transport=transport)
    for changes in (
        {"messages": [{"role": "user", "content": "een eigen vraag"}]},
        {"messages": [*DEMO_MESSAGES, {"role": "assistant", "content": "x"}]},
        {"max_output_tokens": 257},
        {"max_output_tokens": 0},
        {"max_output_tokens": "128"},
        {"model_id": "another-model"},
        {"provider_id": "greenpt-eu"},
        {"attempt_id": "not a valid identifier"},
    ):
        result = held.generate(request(**changes), 5)
        assert (result.state, result.reason_code) == ("failed", "policy_denied")
    assert held.generate(request(), 0).reason_code == "policy_denied"
    assert calls == []


def test_configuration_is_refused_before_anything_is_sent():
    backend()  # the reference configuration is valid
    for changes in (
        {"base_url": "https://held.example.test"},  # not loopback
        {"base_url": "http://192.0.2.10:8080"},
        {"base_url": "http://localhost:8080"},  # a name can resolve elsewhere
        {"base_url": "http://127.0.0.1"},  # no port
        {"base_url": "http://127.0.0.1:8080/v1"},
        {"base_url": "http://user:pw@127.0.0.1:8080"},
        {"base_url": "http://127.0.0.1:8080?x=1"},
        {"base_url": None},
        {"token": ""},
        {"token": "short"},
        {"token": TOKEN + "="},
        {"token": None},
        {"consent_approved": False},
        {"consent_approved": "yes"},
        {"consent_approved": 1},
        {"provider_id": "bad id"},
        {"disclosure_id": ""},
        {"model_id": "bad model"},
        {"revision": -1},
        {"revision": "0"},
        {"key_epoch": 0},
        {"key_epoch": 2**32},
        {"timeout_s": 0},
        {"timeout_s": 121},
    ):
        with pytest.raises(ValueError):
            backend(**changes)
    assert backend(base_url="http://[::1]:8080")._url == "http://[::1]:8080/v1/command"


def test_context_follows_the_shape_rules_of_the_service():
    assert validate_context(dict(CONTEXT)) == CONTEXT
    assert validate_context({**CONTEXT, "requestOrigin": "https://app.example.test"})[
        "requestOrigin"
    ].startswith("https")
    for name, value in (
        ("version", 2),
        ("version", True),
        ("issuer", "bad issuer"),
        ("audience", ""),
        ("owner", "0x" + "00" * 20),  # zero address
        ("owner", "0x" + "1A" * 20),  # not lower case
        ("dataRegistry", "0x1234"),
        ("chainId", "0"),
        ("chainId", 31337),
        ("chainId", str(2**256)),
        ("appId", "07"),
        ("granteeKeyVersion", str(2**64)),
        ("genesisHash", "0x" + "00" * 32),
        ("manifestHash", "2b" * 32),
        ("granteeKeyHash", None),
        ("requestOrigin", "http://example.test"),  # plain http only on loopback
        ("requestOrigin", "https://example.test/path"),
        ("requestOrigin", "https://user@example.test"),
        ("requestOrigin", "https://example.test:443"),  # an origin carries no default port
        ("requestOrigin", "ftp://example.test"),
        ("requestOrigin", "https://example.test:0"),
        ("requestOrigin", 5),
    ):
        with pytest.raises(ValueError, match="invalid HELD context"):
            validate_context({**CONTEXT, name: value})
    for bad in ({k: v for k, v in CONTEXT.items() if k != "appId"}, {**CONTEXT, "extra": 1}, None, []):
        with pytest.raises(ValueError, match="invalid HELD context"):
            validate_context(bad)
    with pytest.raises(ValueError, match="invalid HELD context"):
        backend(context={**CONTEXT, "owner": "0x0"})
