"""Non-government demo chat contract. No production or confidential data."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace

from ..onchain_market.protocol import hex32, require
from .kr_demo import SITES, rehearsal_world

INPUT_LIMIT = 1600
OUTPUT_LIMIT = 128
MAX_TEXT_BYTES = 768
PROFILE = "kr-chat-v1"
CONSENT = "KR-NON-GOVERNMENT-V1"
AUTO_MODEL = "nedcompute-kr-auto"
MODELS = {
    AUTO_MODEL: None,
    "netcompute/qwen3-8b": SITES[0],
    "netcompute/qwen-coder-7b": SITES[1],
}
IDEMPOTENCY = re.compile(r"[A-Za-z0-9_-]{16,80}\Z")


def chat_world():
    baseline = rehearsal_world()
    classes = dict(baseline.policy.data_classes)
    classes["openbaar"] = replace(
        classes["openbaar"],
        label="Voluntary non-government demonstration text only",
    )
    return replace(baseline, policy=replace(baseline.policy, version=PROFILE, data_classes=classes))


def validate_messages(messages, output):
    require(type(messages) is list and 1 <= len(messages) <= 8, "invalid_messages")
    require(type(output) is int and 1 <= output <= OUTPUT_LIMIT, "output_limit")
    size = 0
    for i, message in enumerate(messages):
        require(
            type(message) is dict
            and set(message) == {"role", "content"}
            and message["role"] == ("user" if i % 2 == 0 else "assistant")
            and type(message["content"]) is str
            and message["content"].strip(),
            "invalid_messages",
        )
        size += len(message["content"].encode("utf-8"))
    require(messages[-1]["role"] == "user" and size <= MAX_TEXT_BYTES, "input_limit")


def prompt_commitment(salt, job, messages, output):
    hex32(salt)
    validate_messages(messages, output)
    return hashlib.sha256(
        b"NEDcompute/KR-demo/chat/v1\0"
        + bytes.fromhex(salt)
        + json.dumps(
            {"job": job, "messages": messages, "max_tokens": output},
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("ascii")
    ).hexdigest()
