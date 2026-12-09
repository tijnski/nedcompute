"""Bounded OpenAI-compatible text contract and deterministic response projection."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass

from .identity import CLASSES, IDENTIFIER

AUTO = "nedcompute-auto"
MAX_BODY = 24 * 1024
MAX_OUTPUT = 256
CLASS_NAMES = dict(zip(("public", "internal", "confidential", "restricted"), CLASSES, strict=True))
PRIORITIES = {"normal": "interactief", "batch": "batch", "critical": "kritiek"}
FIELDS = {"model", "messages", "stream", "stream_options", "max_tokens", "max_completion_tokens", "metadata"}
EXTENSIONS = {"nedcompute.classification", "nedcompute.priority", "nedcompute.purpose", "nedcompute.session"}
CLIENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,127}\Z")


class APIError(ValueError):
    def __init__(self, status, code, param=None, *, receipt_id=None):
        self.status, self.code, self.param, self.receipt_id = status, code, param, receipt_id


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def pack(value):
    return json.dumps(
        value, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()


def unpack(raw):
    try:
        # Valid UTF-8 only. Canonicalizing once also rejects nonfinite JSON values.
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
        pack(value)
        return value
    except (ValueError, RecursionError):
        raise APIError(400, "invalid_json") from None


@dataclass
class Work:
    original: dict
    original_json: str
    body: dict
    context: dict
    request_id: str
    stream: bool
    include_usage: bool
    task: str
    retention_s: int
    policy_version: str
    owner_tag: str
    scope_tag: str


def prepare(value, raw, grant, principal, identity, policy_version):
    if type(value) is not dict:
        raise APIError(400, "invalid_request")
    if set(value) - FIELDS:
        # Keep attacker-controlled parameter names out of responses and logs.
        raise APIError(400, "unsupported_parameter")
    model = value.get("model")
    if not isinstance(model, str) or not IDENTIFIER.fullmatch(model):
        raise APIError(400, "invalid_model", "model")
    messages = value.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 16:
        raise APIError(400, "invalid_messages", "messages")
    for msg in messages:
        if (
            type(msg) is not dict
            or set(msg) != {"role", "content"}
            or msg["role"] not in ("system", "developer", "user", "assistant")
            or type(msg["content"]) is not str
        ):
            raise APIError(400, "unsupported_message", "messages")
    try:
        size = sum(len(msg["content"].encode()) for msg in messages)
    except UnicodeError:
        raise APIError(400, "invalid_messages", "messages") from None
    if not 1 <= size <= 16000:
        raise APIError(400, "input_limit", "messages")
    stream = value.get("stream", False)
    options = value.get("stream_options", {})
    if type(stream) is not bool:
        raise APIError(400, "invalid_stream", "stream")
    if (
        type(options) is not dict
        or set(options) - {"include_usage"}
        or ("stream_options" in value and not stream)
        or type(options.get("include_usage", False)) is not bool
    ):
        raise APIError(400, "invalid_stream_options", "stream_options")
    if {"max_tokens", "max_completion_tokens"} <= value.keys():
        raise APIError(400, "conflicting_token_limits")
    output = value.get("max_completion_tokens", value.get("max_tokens", MAX_OUTPUT))
    if type(output) is not int or not 1 <= output <= MAX_OUTPUT:
        raise APIError(400, "output_limit")
    metadata = value.get("metadata", {})
    if (
        type(metadata) is not dict
        or len(metadata) > 16
        or any(len(key) > 64 or type(item) is not str or len(item) > 512 for key, item in metadata.items())
    ):
        raise APIError(400, "invalid_metadata", "metadata")
    if any(key.startswith("nedcompute.") and key not in EXTENSIONS for key in metadata):
        raise APIError(400, "unsupported_network_metadata", "metadata")

    # An application has an operator-assigned minimum. Self-classification can only raise it.
    minimum = min(grant.classifications, key=CLASSES.index)
    desired = metadata.get("nedcompute.classification", minimum)
    classification = CLASS_NAMES.get(desired, desired)
    tier = PRIORITIES.get(metadata.get("nedcompute.priority", "normal"))
    purpose = metadata.get("nedcompute.purpose", grant.default_purpose)
    if (
        classification not in grant.classifications
        or tier not in grant.tiers
        or purpose not in grant.purposes
    ):
        raise APIError(403, "workload_policy_denied")
    session = metadata.get("nedcompute.session")
    if session is not None and not CLIENT_ID.fullmatch(session):
        raise APIError(400, "invalid_session", "metadata")
    uid = str(uuid.uuid4())
    context = {
        "organisation_id": grant.org,
        "department_id": grant.department,
        "cost_center": grant.cost_center,
        "application_id": grant.application,
        "principal_type": grant.principal_type,
        "principal_id": principal,
        "agent_id": grant.agent_id,
        "request_id": uid,
        "session_id": identity.tag("session-v1", grant.application, principal, session)[:32]
        if session
        else None,
        "data_classification": classification,
        "purpose": purpose,
        "priority": tier,
        "legal_basis_reference": grant.legal_basis,
        "retention_seconds": grant.retention_s,
    }
    effective = [
        {"role": "system" if msg["role"] == "developer" else msg["role"], "content": msg["content"]}
        for msg in messages
    ]
    body = {"model": "auto" if model == AUTO else model, "messages": effective, "max_tokens": output}
    return Work(
        value,
        raw.decode("utf-8"),
        body,
        context,
        uid,
        stream,
        options.get("include_usage", False),
        grant.purposes[purpose],
        grant.retention_s,
        policy_version,
        identity.tag("receipt-owner-v1", grant.application, principal),
        identity.tag("receipt-scope-v1", grant.department, grant.application),
    )


def completion(data):
    response = {key: data[key] for key in ("id", "object", "created", "model", "choices")}
    usage = data["usage"]
    if all(
        type(usage.get(key)) is int and usage[key] >= 0
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    ):
        response["usage"] = {
            key: usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        }
    return response


def frames(response, include_usage):
    base = {key: response[key] for key in ("id", "created", "model")}
    base["object"] = "chat.completion.chunk"
    base["choices"] = []
    option = {"usage": None} if include_usage else {}
    choice = {"index": 0, "finish_reason": None}
    result = [
        {**base, **option, "choices": [{**choice, "delta": {"role": "assistant"}}]},
        {
            **base,
            **option,
            "choices": [{**choice, "delta": {"content": response["choices"][0]["message"]["content"]}}],
        },
        {
            **base,
            **option,
            "choices": [{**choice, "delta": {}, "finish_reason": response["choices"][0]["finish_reason"]}],
        },
    ]
    if include_usage and "usage" in response:
        result.append({**base, "usage": response["usage"]})
    return result
