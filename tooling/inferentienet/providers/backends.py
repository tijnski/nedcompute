"""Non-streaming execution seam. Never log provider bodies or credentials."""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from decimal import Decimal

EU_BASE = "https://api.eu.greenpt.ai/v1"
GLM_FLASH_MODEL = "glm-5.3-flash"
CONTEXT_CEILINGS = {"gemma4": 262_144, GLM_FLASH_MODEL: 1_000_000}
SUPPORTED_GREENPT_MODELS = tuple(CONTEXT_CEILINGS)
# Fixed synthetic text, not an assertion made by an untrusted client.
DEMO_MESSAGES = [{"role": "user", "content": "Noem twee fictieve voordelen van gedeelde rekencapaciteit."}]


@dataclass(frozen=True)
class BackendRequest:
    request_id: str
    attempt_id: str
    origin_org: str
    provider_id: str
    model_id: str
    messages: list[dict]
    max_output_tokens: int


@dataclass(frozen=True)
class BackendResult:
    request_id: str
    attempt_id: str
    provider_id: str
    model_id: str
    execution_mode: str
    state: str
    reason_code: str
    content: str | None = None
    input_tokens_actual: int | None = None
    output_tokens_actual: int | None = None
    usage_source: str = "unavailable"
    provider_request_id: str | None = None
    elapsed_s: float = 0.0
    cost_eur: float | None = None
    tariff_version: str | None = None
    http_status: int | None = None
    measurements: dict | None = None
    finish_reason: str | None = "stop"


class MockBackend:
    execution_mode = "mock"

    def generate(self, request: BackendRequest, timeout_s: float) -> BackendResult:
        return BackendResult(
            request.request_id,
            request.attempt_id,
            request.provider_id,
            request.model_id,
            "mock",
            "completed",
            "completed",
            content=f"[gesimuleerd] Antwoord van {request.provider_id} ({request.model_id}).",
            usage_source="estimated",
        )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _transport(url, key, payload, timeout):
    # No redirect and no ambient proxy: keep the key on the pinned EU host.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with opener.open(req, timeout=timeout) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("oversized response")
            return response.status, json.loads(raw)
    except urllib.error.HTTPError as error:
        # Do not read or retain error bodies.
        return error.code, None


class GreenPTBackend:
    execution_mode = "live"

    def __init__(
        self,
        *,
        key,
        model_id,
        input_eur_per_million,
        output_eur_per_million,
        tariff_version,
        base_url=EU_BASE,
        transport=_transport,
        timeout_s=10.0,
    ):
        if base_url != EU_BASE or model_id not in SUPPORTED_GREENPT_MODELS or not key or not tariff_version:
            raise ValueError("missing key, tariff or invalid EU/model configuration")
        if not 0 < timeout_s <= 60:
            raise ValueError("invalid timeout")
        self._key = key
        self.model_id = model_id
        self.context_ceiling = CONTEXT_CEILINGS[model_id]
        self.tariff_version = tariff_version
        self.input_rate = Decimal(str(input_eur_per_million))
        self.output_rate = Decimal(str(output_eur_per_million))
        if not all(v.is_finite() and v > 0 for v in (self.input_rate, self.output_rate)):
            raise ValueError("positive EUR tariff ceilings required")
        self._transport = transport
        self.live_journal = None
        try:
            status, body = transport(EU_BASE + "/models", key, None, timeout_s)
            ids = {x["id"] for x in body["data"]} if status == 200 else set()
        except Exception:
            raise ValueError("GreenPT EU model discovery failed") from None
        if model_id not in ids:
            raise ValueError("pinned model not returned by GreenPT EU /models")
        try:
            status, quote = transport(EU_BASE + "/pricing/" + model_id, key, None, timeout_s)
            if status != 200 or quote["id"] != model_id or quote["type"] != "LLM":
                raise ValueError("invalid quote")
            inp = Decimal(str(quote["pricing"]["promptToken"]))
            out = Decimal(str(quote["pricing"]["completionToken"]))
            if not (0 < inp <= self.input_rate and 0 < out <= self.output_rate):
                raise ValueError("price above configured ceiling")
            context, output_limit = quote["contextWindowTokens"], quote["maxOutputTokens"]
            if type(context) is not int or not 0 < context <= self.context_ceiling:
                raise ValueError("unexpected context limit")
            # GreenPT's GLM Flash quote currently leaves the provider output
            # limit unspecified. The gateway still enforces its own token cap.
            if not (model_id == GLM_FLASH_MODEL and output_limit is None):
                if type(output_limit) is not int or output_limit < 256:
                    raise ValueError("unexpected output limit")
        except Exception:
            raise ValueError("GreenPT EU pricing unavailable or exceeds configured ceilings") from None

    def reserve_cost(self, request):
        # Reserve at the configured model’s full approved context ceiling.
        # The demo input is a single fixed fixture.
        if request.messages != DEMO_MESSAGES or not 1 <= request.max_output_tokens <= 256:
            raise ValueError("only bounded synthetic GreenPT demo fixture is permitted")
        return (
            Decimal(self.context_ceiling) * self.input_rate
            + Decimal(request.max_output_tokens) * self.output_rate
        ) / Decimal(1_000_000)

    def reconcile_cost(self, request, result):
        # Reported usage at conservative EUR ceilings, not an invoice amount.
        if result.usage_source != "provider_reported":
            return self.reserve_cost(request)
        a, b = result.input_tokens_actual, result.output_tokens_actual
        if not (0 <= a <= self.context_ceiling and 0 <= b <= request.max_output_tokens):
            return None
        return (Decimal(a) * self.input_rate + Decimal(b) * self.output_rate) / Decimal(1_000_000)

    def generate(self, request: BackendRequest, timeout_s: float) -> BackendResult:
        if self.live_journal is None:
            return self._generate(request, timeout_s)
        journal, org, allocation = self.live_journal
        try:
            reserved = self.reserve_cost(request)
        except ValueError:
            return self._generate(request, timeout_s)
        try:
            if request.origin_org != org:
                raise ValueError("GreenPT allocation belongs to another organization")
            journal.start(org, allocation, request, reserved)
        except (ValueError, sqlite3.Error):
            return BackendResult(
                request.request_id,
                request.attempt_id,
                request.provider_id,
                self.model_id,
                "live",
                "failed",
                "provider_unavailable",
            )
        result = self._generate(request, timeout_s)
        charge = None
        if result.state == "completed" and result.usage_source == "provider_reported":
            amount = self.reconcile_cost(request, result)
            charge = str(amount) if amount is not None and 0 <= amount <= reserved else None
        elif result.http_status in (400, 401, 402, 403, 404, 422):
            charge = "0"
        journal.record(org, allocation, request, result, charge)
        return result

    def _generate(self, request: BackendRequest, timeout_s: float) -> BackendResult:
        start = time.monotonic()
        status = None

        def result(state, reason, **kwargs):
            return BackendResult(
                request.request_id,
                request.attempt_id,
                request.provider_id,
                self.model_id,
                "live",
                state,
                reason,
                elapsed_s=time.monotonic() - start,
                tariff_version=self.tariff_version,
                http_status=status,
                **kwargs,
            )

        try:
            self.reserve_cost(request)
            if request.provider_id != "greenpt-eu" or request.model_id != self.model_id:
                raise ValueError("provider/model mismatch")
            if not 0 < timeout_s <= 60:
                raise ValueError("invalid timeout")
        except ValueError:
            return result("failed", "policy_denied")
        try:
            payload = {
                "model": self.model_id,
                "messages": request.messages,
                "max_tokens": request.max_output_tokens,
                "stream": False,
            }
            if self.model_id == GLM_FLASH_MODEL:
                payload["reasoning_effort"] = "none"
            status, body = self._transport(EU_BASE + "/chat/completions", self._key, payload, timeout_s)
            # 5xx, rate limits and unrecognised responses are ambiguous; never retry.
            if status in (400, 401, 402, 403, 404, 422):
                return result("failed", "provider_error")
            if status != 200 or body.get("model") != self.model_id:
                return result("unknown", "outcome_unknown")
            content = body["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                return result("unknown", "outcome_unknown")
            usage = body.get("usage") or {}
            a, b = usage.get("prompt_tokens"), usage.get("completion_tokens")
            valid = all(type(x) is int and x >= 0 for x in (a, b))
            return result(
                "completed",
                "completed",
                content=content,
                input_tokens_actual=a if valid else None,
                output_tokens_actual=b if valid else None,
                usage_source="provider_reported" if valid else "unavailable",
                provider_request_id=body.get("id") if isinstance(body.get("id"), str) else None,
            )
        except Exception:
            # A timeout, reset, invalid response, etc. may follow provider acceptance.
            return result("unknown", "outcome_unknown")
