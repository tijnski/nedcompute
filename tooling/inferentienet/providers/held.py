"""Client seam for the inference command of a HELD realtime service. Loopback only, never retried.

Written against the wire contract of HELD Labs ``services/held-realtime`` (service
transport v1, action ``gpt:infer``) as it was read on 9 December 2026. It has been
exercised only against a local fixture that speaks that contract, never against a running
HELD service. HELD states that its service is not production approved and that it listens
on loopback only; this adapter refuses any other address.

What the adapter does not decide:

* **Authority.** The fourteen context fields, the bearer capability and the provider
  consent come from the operator's HELD configuration. The adapter forwards them and
  never invents a value. Without an explicit ``consent_approved=True`` it does not start.
* **Cost.** HELD has no billing record for inference. A result carries no cost and no
  tariff, and the usage is whatever the HELD service reports from its provider.

Like every backend here it sends only the fixed synthetic demonstration messages, it
never logs a body or a credential, and it never repeats a request: HELD answers a repeated
request identifier with ``INFERENCE_ALREADY_SUBMITTED`` and the outcome stays unknown.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .backends import DEMO_MESSAGES, BackendRequest, BackendResult

PROVIDER_ID = "held-realtime"
CONTEXT_FIELDS = (
    "version", "issuer", "audience", "owner", "chainId", "genesisHash", "dataRegistry", "appRegistry",
    "registryDeploymentHash", "appId", "manifestHash", "requestOrigin", "granteeKeyHash", "granteeKeyVersion",
)  # fmt: skip
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,256}\Z")
HASH = re.compile(r"0x[0-9a-f]{64}\Z")
ADDRESS = re.compile(r"0x[0-9a-f]{40}\Z")
DECIMAL = re.compile(r"[1-9][0-9]{0,77}\Z")
LOOPBACK = ("127.0.0.1", "::1")
MAX_STREAM = 1_048_576
MAX_LINE = 65_536
MAX_OUTPUT = 262_144
# The request did not reach a provider: the HELD service refused it before egress.
REFUSED = (400, 401, 403, 404, 413)


def _match(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def _nonzero(pattern, value):
    return _match(pattern, value) and set(value[2:]) != {"0"}


def _decimal(value, bits):
    return _match(DECIMAL, value) and int(value) < 1 << bits


def validate_context(context):
    """The same shape rules as the HELD service, so a bad configuration fails here and not on the wire."""
    ok = (
        type(context) is dict
        and tuple(sorted(context)) == tuple(sorted(CONTEXT_FIELDS))
        and context["version"] == 1
        and type(context["version"]) is int
        and _match(IDENT, context["issuer"])
        and _match(IDENT, context["audience"])
        and all(_nonzero(ADDRESS, context[name]) for name in ("owner", "dataRegistry", "appRegistry"))
        and _decimal(context["chainId"], 256)
        and _decimal(context["appId"], 256)
        and _decimal(context["granteeKeyVersion"], 64)
        and all(
            _nonzero(HASH, context[name])
            for name in ("genesisHash", "registryDeploymentHash", "manifestHash", "granteeKeyHash")
        )
    )
    if not ok:
        raise ValueError("invalid HELD context")
    try:
        origin = urlsplit(context["requestOrigin"])
        port = origin.port
    except (ValueError, TypeError, AttributeError):
        raise ValueError("invalid HELD context") from None
    host = origin.hostname or ""
    rebuilt = f"{origin.scheme}://{origin.netloc}"
    if (
        rebuilt != context["requestOrigin"]
        or origin.username
        or origin.password
        or port == 0
        # A web origin never carries its scheme's default port.
        or (origin.scheme, port) in (("https", 443), ("http", 80))
        or not (origin.scheme == "https" or (origin.scheme == "http" and host in (*LOOPBACK, "localhost")))
    ):
        raise ValueError("invalid HELD context")
    return {name: context[name] for name in CONTEXT_FIELDS}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _stream(url, headers, payload, timeout):
    """POST and yield the response as bounded lines. No redirect, no ambient proxy, no error body."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        error.close()
        return error.code, None

    def lines():
        total = 0
        with response:
            while True:
                line = response.readline(MAX_LINE + 1)
                if not line:
                    return
                total += len(line)
                if len(line) > MAX_LINE or total > MAX_STREAM:
                    raise ValueError("oversized response")
                yield line

    return response.status, lines()


class HeldRealtimeBackend:
    """One HELD provider and model, reached through one HELD realtime service on this host."""

    execution_mode = "live"

    def __init__(
        self,
        *,
        token,
        base_url,
        context,
        provider_id,
        model_id,
        disclosure_id,
        revision,
        key_epoch,
        consent_approved=False,
        transport=_stream,
        timeout_s=30.0,
    ):
        try:
            address = urlsplit(base_url)
            port = address.port
        except (ValueError, TypeError, AttributeError):
            raise ValueError("HELD realtime address must be a loopback origin") from None
        if (
            address.scheme != "http"
            or address.hostname not in LOOPBACK
            or not port
            or address.path not in ("", "/")
            or address.query
            or address.fragment
            or address.username
            or address.password
        ):
            # The HELD service is not exposed beyond its host. Neither is the capability.
            raise ValueError("HELD realtime address must be a loopback origin")
        if not _match(TOKEN, token):
            raise ValueError("missing or malformed HELD capability")
        if consent_approved is not True:
            raise ValueError("explicit provider consent required")
        if not (_match(IDENT, provider_id) and _match(IDENT, disclosure_id) and _match(MODEL, model_id)):
            raise ValueError("invalid HELD provider, model or disclosure")
        if (
            type(revision) is not int
            or revision < 0
            or type(key_epoch) is not int
            or not 1 <= key_epoch <= 0xFFFFFFFF
        ):
            raise ValueError("invalid HELD service scope")
        if not 0 < timeout_s <= 120:
            raise ValueError("invalid timeout")
        self._token = token
        self._url = f"http://{address.netloc}/v1/command"
        self._context = validate_context(context)
        self.held_provider, self.model_id, self.disclosure_id = provider_id, model_id, disclosure_id
        self._revision, self._key_epoch = revision, key_epoch
        self._transport = transport
        self.timeout_s = timeout_s

    def command(self, request):
        """The request body of service transport v1 for ``gpt:infer``. Exactly these names."""
        return {
            "version": 1,
            "requestId": request.attempt_id,
            "context": self._context,
            "action": "gpt:infer",
            "target": self.held_provider,
            "revision": self._revision,
            "keyEpoch": self._key_epoch,
            "payload": {
                "providerId": self.held_provider,
                "model": self.model_id,
                "maxTokens": request.max_output_tokens,
                "messages": [{"role": m["role"], "content": m["content"]} for m in request.messages],
                "consent": {
                    "approved": True,
                    "providerId": self.held_provider,
                    "model": self.model_id,
                    "disclosureId": self.disclosure_id,
                },
            },
        }

    def generate(self, request: BackendRequest, timeout_s: float) -> BackendResult:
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
                http_status=status,
                **kwargs,
            )

        if (
            request.provider_id != PROVIDER_ID
            or request.model_id != self.model_id
            or request.messages != DEMO_MESSAGES
            or type(request.max_output_tokens) is not int
            or not 1 <= request.max_output_tokens <= 256
            or not _match(IDENT, request.attempt_id)
            or not 0 < timeout_s <= 120
        ):
            # Only the bounded synthetic fixture leaves this host, to the provider it was configured for.
            return result("failed", "policy_denied")
        headers = {
            "Authorization": "Bearer " + self._token,
            "Content-Type": "application/json",
            "Origin": self._context["requestOrigin"],
            "Accept": "application/x-ndjson",
        }
        try:
            status, lines = self._transport(
                self._url, headers, self.command(request), min(timeout_s, self.timeout_s)
            )
            if status in REFUSED:
                return result("failed", "provider_error")
            if status != 200 or lines is None:
                # A conflict, a busy or failing service, a timeout: the request may have been accepted.
                return result("unknown", "outcome_unknown")
            text, size, usage, completed = [], 0, None, False
            for raw in lines:
                line = raw.decode("utf-8").strip()
                if not line:
                    continue  # heartbeat
                if completed:
                    raise ValueError("data after completion")
                event = json.loads(line)
                kind = event.get("type") if type(event) is dict else None
                if kind == "delta" and type(event.get("text")) is str:
                    size += len(event["text"].encode("utf-8"))
                    if size > MAX_OUTPUT:
                        raise ValueError("oversized output")
                    text.append(event["text"])
                elif kind == "completed":
                    usage, completed = event.get("usage"), True
                else:
                    # An error event or anything unknown after the provider was contacted.
                    raise ValueError("stream failed")
            content = "".join(text)
            if not completed or not content.strip():
                return result("unknown", "outcome_unknown")
            reported = (
                type(usage) is dict
                and usage.get("source") == "provider-reported"
                and all(
                    type(usage.get(k)) is int and 0 <= usage[k] <= 10_000_000
                    for k in ("inputTokens", "outputTokens")
                )
            )
            return result(
                "completed",
                "completed",
                content=content,
                input_tokens_actual=usage["inputTokens"] if reported else None,
                output_tokens_actual=usage["outputTokens"] if reported else None,
                usage_source="provider_reported" if reported else "unavailable",
            )
        except Exception:
            # A timeout, a reset or a malformed stream may follow acceptance by the provider. Never retry.
            return result("unknown", "outcome_unknown")
