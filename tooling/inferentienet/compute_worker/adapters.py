"""Bounded text streaming for private Ollama and OpenAI-compatible servers."""

from __future__ import annotations

import http.client
import json
import math
import re
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

MAX_LINE = 64 * 1024
MAX_REPLY = 256 * 1024


@dataclass(frozen=True)
class Frame:
    text: str = ""
    terminal: bool = False
    usage: tuple[int, int] | None = None
    load_ns: int | None = None
    generation_ns: int | None = None
    runtime_ns: int | None = None
    finish_reason: str | None = None


def count(value):
    return value if type(value) is int and value >= 0 else None


def counters(inputs, outputs):
    inputs, outputs = count(inputs), count(outputs)
    return (inputs, outputs) if inputs is not None and outputs is not None else None


class LocalHTTP:
    def __init__(self, base, key=None):
        url = urlsplit(base)
        if (
            url.scheme != "http"
            or url.hostname != "127.0.0.1"
            or not url.port
            or url.username
            or url.password
            or url.path
            or url.query
            or url.fragment
        ):
            raise ValueError("use a dedicated loopback listener or authenticated tunnel")
        self.port = url.port
        self.key = key

    @contextmanager
    def open(self, path, payload=None, *, timeout=4):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        try:
            conn.request(
                "GET" if payload is None else "POST",
                path,
                None if payload is None else json.dumps(payload, allow_nan=False),
                headers,
            )
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError("runtime_http_error")
                yield response
        finally:
            conn.close()

    def read(self, path, *, payload=None, decode=json.loads):
        with self.open(path, payload) as response:
            raw = response.read(MAX_REPLY + 1)
            if len(raw) > MAX_REPLY:
                raise ValueError("runtime_reply_limit")
            return decode(raw)


def lines(response, deadline):
    total = 0
    while raw := response.readline(MAX_LINE + 1):
        total += len(raw)
        if len(raw) > MAX_LINE or total > MAX_REPLY or time.monotonic() >= deadline:
            raise ValueError("runtime_stream_limit")
        yield raw


class Ollama:
    name = "ollama"
    capabilities = ("health", "discover_models", "stream", "execute", "usage", "model_placement")

    def __init__(self, transport):
        self.http = transport

    def health(self):
        return self.http.read("/api/version")["version"]

    def discover_models(self):
        return {
            x["name"]: {
                "digest": x.get("digest"),
                "quantization": x.get("details", {}).get("quantization_level"),
                "max_context_tokens": count(x.get("details", {}).get("context_length")),
            }
            for x in self.http.read("/api/tags")["models"]
        }

    def get_telemetry(self, model):
        for row in self.http.read("/api/ps")["models"]:
            if row["name"] == model:
                return {
                    "source": "ollama_api_ps",
                    "model_loaded_bytes": count(row.get("size")),
                    "model_gpu_bytes": count(row.get("size_vram")),
                    "context_tokens": count(row.get("context_length")),
                }
        return {"source": "ollama_api_ps", "model_loaded_bytes": None, "model_gpu_bytes": None}

    def stream(self, model, messages, max_tokens, timeout, context_tokens):
        deadline = time.monotonic() + timeout
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "options": {"num_predict": max_tokens, "temperature": 0, "num_ctx": context_tokens},
        }
        with self.http.open("/api/chat", payload, timeout=timeout) as response:
            for raw in lines(response, deadline):
                data = json.loads(raw)
                if data.get("error") or data["model"] != model or type(data["done"]) is not bool:
                    raise ValueError("invalid_ollama_frame")
                text = data["message"]["content"]
                if data["done"]:
                    yield Frame(
                        text,
                        True,
                        counters(data.get("prompt_eval_count"), data.get("eval_count")),
                        count(data.get("load_duration")),
                        count(data.get("eval_duration")),
                        count(data.get("total_duration")),
                        data.get("done_reason") if data.get("done_reason") in {"length", "stop"} else None,
                    )
                    return
                yield Frame(text)


class OpenAIEngine:
    """OpenAI-compatible streaming with a required terminal usage record."""

    def __init__(self, transport, name="vllm"):
        if name not in ("vllm", "llama.cpp"):
            raise ValueError("unsupported runtime")
        self.http, self.name = transport, name
        self.capabilities = ("health", "discover_models", "stream", "execute", "usage")
        if name == "vllm":
            self.capabilities += ("metrics",)

    def health(self):
        self.http.read("/health", decode=bytes)
        if self.name == "vllm":
            return self.http.read("/version")["version"]
        # llama.cpp's runtime version is an administrative provisioning observation.
        return None

    def discover_models(self):
        return {
            row["id"]: {
                "digest": None,
                "quantization": row.get("meta", {}).get("ftype") if self.name == "llama.cpp" else None,
                "max_context_tokens": count(row.get("max_model_len", row.get("meta", {}).get("n_ctx"))),
            }
            for row in self.http.read("/v1/models")["data"]
        }

    def get_telemetry(self, model):
        if self.name != "vllm":
            return {"source": "unavailable"}
        names = {
            "num_requests_running": "active_requests",
            "num_requests_waiting": "queue_depth",
            "kv_cache_usage_perc": "kv_cache_fraction",
            "gpu_cache_usage_perc": "legacy_kv_cache_fraction",
        }
        metrics = {}
        raw = self.http.read("/metrics", decode=bytes)
        for line in raw.decode().splitlines():
            match = re.fullmatch(r"vllm:(\w+)(?:\{.*\})?\s+(\S+)(?:\s+\d+)?", line)
            if match and match[1] in names:
                name, value = names[match[1]], float(match[2])
                if math.isfinite(value) and value >= 0:
                    metrics.setdefault(name, []).append(value)
        # Multiple engine series can report different pressure. Use the maximum;
        # request gauges are summed across the reporting engines.
        return {
            "source": "vllm_metrics",
            "active_requests": sum(metrics["active_requests"]) if "active_requests" in metrics else None,
            "queue_depth": sum(metrics["queue_depth"]) if "queue_depth" in metrics else None,
            "kv_cache_fraction": max(
                metrics.get("kv_cache_fraction", metrics.get("legacy_kv_cache_fraction", [None]))
            ),
        }

    def stream(self, model, messages, max_tokens, timeout, context_tokens):
        deadline = time.monotonic() + timeout
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": 0,
            "stream_options": {"include_usage": True},
        }
        usage = None
        finish_reason = None
        with self.http.open("/v1/chat/completions", payload, timeout=timeout) as response:
            for raw in lines(response, deadline):
                if not raw.startswith(b"data:"):
                    continue
                value = raw[5:].strip()
                if value == b"[DONE]":
                    if finish_reason is None:
                        raise ValueError("missing_finish_reason")
                    yield Frame(terminal=True, usage=usage, finish_reason=finish_reason)
                    return
                data = json.loads(value)
                if data.get("error") or data["model"] != model:
                    raise ValueError("invalid_chat_frame")
                if data.get("usage") is not None:
                    usage = counters(
                        data["usage"].get("prompt_tokens"), data["usage"].get("completion_tokens")
                    )
                for choice in data["choices"]:
                    if choice.get("index") != 0 or finish_reason is not None:
                        raise ValueError("unexpected_choice")
                    text = choice["delta"].get("content")
                    reason = choice.get("finish_reason")
                    if reason in {"stop", "length"}:
                        finish_reason = reason
                    if text is not None:
                        yield Frame(text)


class HeldUnavailable:
    name = "held"
    capabilities = ()

    @staticmethod
    def health():
        raise ValueError("held_authorized_inference_contract_unavailable")


def nvidia_telemetry():
    """Optional local NVML observation through NVIDIA's nvidia-smi front-end."""
    fields = {
        "name": "chip",
        "memory.total": "memory_total_mib",
        "memory.used": "memory_used_mib",
        "utilization.gpu": "utilisation_percent",
        "temperature.gpu": "temperature_c",
        "power.draw": "power_w",
    }
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"],
            capture_output=True,
            check=True,
            timeout=3,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    def numeric(value):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) and number >= 0 else None

    devices = []
    for line in result.stdout.splitlines():
        values = [value.strip() for value in line.split(",")]
        if len(values) == len(fields):
            devices.append(
                dict(zip(fields.values(), [values[0], *(numeric(v) for v in values[1:])], strict=True))
            )
    return {"source": "nvidia_smi_nvml", "devices": devices} if devices else None
