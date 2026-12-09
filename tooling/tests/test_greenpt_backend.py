"""GreenPT tests use only a transport double; no paid or live calls."""

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from inferentienet.providers import BackendRequest, GreenPTBackend, MockBackend
from inferentienet.providers.backends import DEMO_MESSAGES, EU_BASE, GLM_FLASH_MODEL
from inferentienet.providers.config import claim_allocation, load_config

GEMMA_MODEL = "gemma4"


class Transport:
    def __init__(self, status=200, usage=True, model=GEMMA_MODEL, error=None, price=0.5):
        self.status, self.usage, self.model, self.error, self.price = status, usage, model, error, price
        self.calls = []

    def __call__(self, url, key, payload, timeout):
        assert key == "test-key-not-real"
        self.calls.append((url, payload))
        if url.endswith("/models"):
            return 200, {"data": [{"id": self.model}]}
        if url == EU_BASE + "/pricing/" + self.model:
            flash = self.model == GLM_FLASH_MODEL
            return 200, {
                "id": self.model,
                "type": "LLM",
                "contextWindowTokens": 1_000_000 if flash else 256000,
                "maxOutputTokens": None if flash else 32000,
                "pricing": {"promptToken": self.price, "completionToken": 0.44 if flash else 1.5},
            }
        assert url == EU_BASE + "/chat/completions"
        if self.error:
            raise self.error
        return self.status, {
            "id": "test-provider-id",
            "model": self.model,
            "choices": [{"message": {"content": "synthetic answer"}}],
            **({"usage": {"prompt_tokens": 16, "completion_tokens": 4}} if self.usage else {}),
        }


def backend(transport, **overrides):
    cfg = dict(
        key="test-key-not-real",
        model_id=GEMMA_MODEL,
        input_eur_per_million="0.5",
        output_eur_per_million="1.5",
        tariff_version="test-tariff",
        transport=transport,
    )
    cfg.update(overrides)
    return GreenPTBackend(**cfg)


def request(aid="a", messages=None):
    return BackendRequest(
        "r", aid, "gemeenten", "greenpt-eu", GEMMA_MODEL, DEMO_MESSAGES if messages is None else messages, 64
    )


@pytest.mark.parametrize(
    "cfg",
    [
        {"key": ""},
        {"base_url": "https://api.us.greenpt.ai/v1"},
        {"model_id": "auto"},
        {"input_eur_per_million": "0"},
        {"tariff_version": ""},
    ],
)
def test_invalid_config(cfg):
    t = Transport()
    with pytest.raises(ValueError):
        backend(t, **cfg)
    assert t.calls == []


def test_model_and_pricing_discovery():
    for t in (Transport(model="wrong"), Transport(price=0.6)):
        with pytest.raises(ValueError):
            backend(t)
        assert not any("/chat/completions" in url for url, _ in t.calls)


def test_reported_usage_is_not_estimate_or_invoice():
    t = Transport()
    b = backend(t)
    q = request()
    r = b.generate(q, 1)
    assert (r.state, r.execution_mode, r.usage_source, r.input_tokens_actual, r.output_tokens_actual) == (
        "completed",
        "live",
        "provider_reported",
        16,
        4,
    )
    assert r.cost_eur is None and r.tariff_version == "test-tariff"
    assert b.reconcile_cost(q, r) == Decimal("0.000014")
    assert b.reserve_cost(q) > b.reconcile_cost(q, r)
    assert t.calls[-1][1]["max_tokens"] == 64
    assert t.calls[-1][1]["stream"] is False


def test_missing_usage_remains_unknown():
    b = backend(Transport(usage=False))
    q = request()
    r = b.generate(q, 1)
    assert r.state == "completed" and r.usage_source == "unavailable"
    assert r.input_tokens_actual is None and r.output_tokens_actual is None and r.cost_eur is None
    assert b.reconcile_cost(q, r) == b.reserve_cost(q)


@pytest.mark.parametrize(
    "status,state",
    [(400, "failed"), (401, "failed"), (402, "failed"), (429, "unknown"), (503, "unknown"), (302, "unknown")],
)
def test_provider_status_no_retry(status, state):
    t = Transport(status=status)
    r = backend(t).generate(request(), 1)
    assert r.state == state and r.http_status == status
    assert sum(payload is not None for _, payload in t.calls) == 1


def test_timeout_never_retries():
    t = Transport(error=TimeoutError())
    r = backend(t).generate(request(), 1)
    assert r.state == "unknown" and r.reason_code == "outcome_unknown"
    assert len(t.calls) == 3


def test_mock_and_live_policy_never_switch():
    t = Transport()
    b = backend(t)
    q = request(messages=[{"role": "user", "content": "not the fixed demo"}])
    assert b.generate(q, 1).state == "failed" and len(t.calls) == 2
    r = MockBackend().generate(q, 1)
    assert r.execution_mode == "mock" and r.input_tokens_actual is None


def test_allocation_cannot_be_reused(tmp_path):
    state = tmp_path / "state"
    claim_allocation(str(state), "demo", "gemeenten")
    with pytest.raises(ValueError, match="restart blocked"):
        claim_allocation(str(state), "demo", "gemeenten")
    claim_allocation(str(state), "demo", "ministerie")


def test_account_sum_and_defaults(tmp_path):
    path = Path(__file__).resolve().parents[2] / "data/providers.yaml"
    cfg, budgets = load_config(path)
    assert sum(budgets.values()) == 0
    cfg["org_budgets_eur"]["gemeenten"] = "1"
    path = tmp_path / "invalid.yaml"
    path.write_text(yaml.safe_dump(cfg))
    with pytest.raises(ValueError, match="exceed"):
        load_config(path)


def test_greenpt_dispatch_hold_survives_reopen_and_allocation_change(tmp_path):
    from inferentienet.providers.journal import LiveJournal

    provider = backend(Transport(error=TimeoutError()))
    org = "gemeenten"
    journal = LiveJournal(tmp_path)
    journal.activate(org, "first", lambda: None)
    provider.live_journal = journal, org, "first"
    assert provider.generate(request(), 10).state == "unknown"

    reopened = LiveJournal(tmp_path)
    assert reopened.pending(org)[0]["reserved_eur"] == str(provider.reserve_cost(request()))
    with pytest.raises(ValueError, match="requires operator reconciliation"):
        reopened.activate(org, "replacement", lambda: None)

    reopened.reconcile(org, "a", "0.001", "provider-confirmation-5")
    assert reopened.pending(org) == []
    replacement = backend(Transport(status=402))
    reopened.activate(org, "replacement", lambda: None)
    replacement.live_journal = reopened, org, "replacement"
    assert replacement.generate(request(aid="another"), 10).reason_code == "provider_unavailable"
    fresh = BackendRequest("fresh", "unique", org, "greenpt-eu", GEMMA_MODEL, DEMO_MESSAGES, 64)
    assert replacement.generate(fresh, 10).http_status == 402
    assert reopened.pending(org) == []


def test_greenpt_assurance_uses_upstream_class_policy():
    from inferentienet.model import load_world
    from inferentienet.providers.config import require_commercial_assurance

    classes = load_world().policy.data_classes
    cfg = {
        "verified_commercial_properties": ["eu_jurisdiction", "zdr"],
        "commercial_assurance_reference": "synthetic-acceptance-test",
    }
    require_commercial_assurance(cfg, classes["openbaar"])
    for classification in ("intern", "vertrouwelijk", "bijzonder"):
        with pytest.raises(ValueError, match="verified GreenPT commercial assurances"):
            require_commercial_assurance(cfg, classes[classification])
    require_commercial_assurance(
        {**cfg, "verified_commercial_properties": [*cfg["verified_commercial_properties"], "no_training"]},
        classes["intern"],
    )
    with pytest.raises(ValueError, match="verified GreenPT commercial assurances"):
        require_commercial_assurance({}, classes["openbaar"])


def test_glm_flash_uses_eu_quote_and_its_own_context_ceiling():
    transport = Transport(model=GLM_FLASH_MODEL, price=0.11)
    provider = backend(
        transport, model_id=GLM_FLASH_MODEL, input_eur_per_million="0.11", output_eur_per_million="0.44"
    )
    query = BackendRequest("r", "flash", "gemeenten", "greenpt-eu", GLM_FLASH_MODEL, DEMO_MESSAGES, 64)
    assert provider.reserve_cost(query) == Decimal("0.11002816")
    result = provider.generate(query, 1)
    assert result.state == "completed" and result.model_id == GLM_FLASH_MODEL
    assert provider.reconcile_cost(query, result) == Decimal("0.00000352")
    assert transport.calls[-1] == (
        EU_BASE + "/chat/completions",
        {
            "model": GLM_FLASH_MODEL,
            "messages": DEMO_MESSAGES,
            "max_tokens": 64,
            "stream": False,
            "reasoning_effort": "none",
        },
    )
    assert provider.generate(request(), 1).reason_code == "policy_denied"
    assert sum(payload is not None for _, payload in transport.calls) == 1
