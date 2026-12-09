"""Bounded OpenAI chat qualification and benchmark for the pinned GPU workers."""

import argparse
import csv
import http.client
import json
import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from deploy import MANIFEST, WORKERS, credentials, local_settings

PROMPTS = (
    "List benefits of a fictional town's public library. Use short numbered sentences.",
    "Write a short Python example of a stable sort for fictional library book records.",
)
TOOL = {
    "type": "function",
    "function": {
        "name": "lookup_fixture",
        "description": "Retrieve the code for the synthetic library fixture.",
        "parameters": {
            "type": "object",
            "properties": {"fixture": {"type": "string"}},
            "required": ["fixture"],
        },
    },
}


class Client:
    def __init__(self, base, key, model, thinking):
        url = urlsplit(base)
        if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.path:
            raise ValueError("Use a loopback base URL including a port and without a path.")
        self.port, self.key, self.model = url.port, key, model
        self.thinking = thinking

    def request(self, path, payload=None, expected=200, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=35)
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {self.key}"
        try:
            conn.request(
                "GET" if payload is None else "POST",
                path,
                None if payload is None else json.dumps(payload),
                headers,
            )
            with conn.getresponse() as response:
                if response.status != expected:
                    raise ValueError(f"{path}: HTTP {response.status}, expected {expected}")
                body = response.read(256 * 1024 + 1)
                if len(body) > 256 * 1024:
                    raise ValueError("response exceeded qualification limit")
                return json.loads(body) if expected == 200 and body else None
        finally:
            conn.close()

    def payload(self, prompt, max_tokens=96):
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0,
        }
        if self.thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        return payload

    def measure(self, prompt, max_tokens=128):
        payload = self.payload(prompt, max_tokens)
        payload.update(stream=True, stream_options={"include_usage": True})
        started = time.monotonic()
        first, last, usage, finished = None, None, None, False
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=35)
        try:
            conn.request(
                "POST",
                "/v1/chat/completions",
                json.dumps(payload),
                {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.key}",
                },
            )
            with conn.getresponse() as response:
                if response.status != 200 or not response.getheader("Content-Type", "").startswith(
                    "text/event-stream"
                ):
                    raise ValueError(f"expected SSE, received HTTP {response.status}")
                for _ in range(512):
                    raw = response.readline(65537)
                    now = time.monotonic()
                    if not raw or len(raw) > 65536 or now - started > 35:
                        break
                    if not raw.startswith(b"data:"):
                        continue
                    data = raw[5:].strip()
                    if data == b"[DONE]":
                        finished = True
                        break
                    event = json.loads(data)
                    if event.get("model") != self.model:
                        raise ValueError("unexpected streamed model")
                    if event.get("usage"):
                        usage = event["usage"]
                    for choice in event.get("choices", []):
                        if choice.get("delta", {}).get("content"):
                            first = now if first is None else first
                            last = now
        finally:
            conn.close()
        if not (
            finished
            and first
            and usage
            and 0 < usage["completion_tokens"] <= max_tokens
            and usage["prompt_tokens"] > 0
        ):
            raise ValueError("missing terminal usage, text, or done marker")
        elapsed = time.monotonic() - started
        return {
            "prompt_tokens": usage["prompt_tokens"],
            "completion_tokens": usage["completion_tokens"],
            "ttft_ms": (first - started) * 1000,
            "elapsed_ms": elapsed * 1000,
            "output_tokens_per_second": usage["completion_tokens"] / elapsed,
            "decode_window_ms": (last - first) * 1000,
        }


def require(condition):
    if not condition:
        raise ValueError("response failed semantic validation")


def complete(client, body):
    result = client.request("/v1/chat/completions", body)
    usage = result["usage"]
    require(
        result["model"] == client.model
        and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
        and usage["prompt_tokens"] > 0
        and usage["completion_tokens"] > 0
    )
    return result["choices"][0]["message"], {
        key: usage[key] for key in ("prompt_tokens", "completion_tokens")
    }


def qualify(client, prompt):
    def list_models():
        require([entry["id"] for entry in client.request("/v1/models")["data"]] == [client.model])

    def multi_turn():
        body = client.payload("The fictional library code is NECTAR. Confirm you have read it.")
        first, _ = complete(client, body)
        body["messages"] += [
            {"role": "assistant", "content": first["content"]},
            {"role": "user", "content": "What is the code? Reply with the code only."},
        ]
        answer, usage = complete(client, body)
        require("NECTAR" in answer["content"].upper())
        return usage

    def structured():
        body = client.payload("Return JSON with one field number set to the integer 42.")
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "number",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"number": {"type": "integer"}},
                    "required": ["number"],
                    "additionalProperties": False,
                },
            },
        }
        answer, usage = complete(client, body)
        require(json.loads(answer["content"]) == {"number": 42})
        return usage

    def tool_roundtrip(choice):
        body = client.payload(
            "Use lookup_fixture with fixture 'library' to retrieve its code. Then output the code."
        )
        body["tools"] = [TOOL]
        body["tool_choice"] = choice
        message, first_usage = complete(client, body)
        calls = message.get("tool_calls", [])
        require(len(calls) == 1)
        call = calls[0]
        require(
            call["function"]["name"] == "lookup_fixture"
            and json.loads(call["function"]["arguments"]) == {"fixture": "library"}
        )
        # The only tool is a deterministic lookup of a public synthetic fixture.
        body["messages"] += [
            {key: message[key] for key in ("role", "content", "tool_calls")},
            {"role": "tool", "tool_call_id": call["id"], "content": '{"code":"ORCHID-42"}'},
        ]
        if choice != "auto":
            body["tool_choice"] = "none"
            body["messages"].append(
                {
                    "role": "user",
                    "content": "Copy the exact code from the tool result into your answer.",
                }
            )
        answer, second_usage = complete(client, body)
        require("ORCHID-42" in answer["content"].upper())
        return {"call": first_usage, "result": second_usage}

    def nonstream():
        message, usage = complete(client, client.payload(prompt))
        require(isinstance(message["content"], str) and bool(message["content"].strip()))
        return usage

    tasks = {
        "health": lambda: client.request("/health"),
        "models": list_models,
        "authentication": lambda: client.request("/v1/models", expected=401, auth=False),
        "invalid_model": lambda: client.request(
            "/v1/chat/completions", client.payload(prompt) | {"model": "netcompute/nonexistent"}, expected=404
        ),
        "context_limit": lambda: client.request(
            "/v1/chat/completions",
            client.payload(" library" * (MANIFEST["context_tokens"] + 128)),
            expected=400,
        ),
        "nonstream": nonstream,
        "stream_and_usage": lambda: client.measure(prompt),
        "multi_turn": multi_turn,
        "structured": structured,
        "tool_round_trip_auto": lambda: tool_roundtrip("auto"),
        "tool_round_trip_named": lambda: tool_roundtrip(
            {
                "type": "function",
                "function": {"name": "lookup_fixture"},
            }
        ),
    }
    checks = {}
    for name, run in tasks.items():
        try:
            evidence = run()
            checks[name] = {"passed": True, **({"measurements": evidence} if evidence else {})}
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException) as exc:
            checks[name] = {"passed": False, "error_type": type(exc).__name__}
            if type(exc) is ValueError and str(exc).startswith(("/v1/", "/health", "expected SSE")):
                checks[name]["detail"] = str(exc)
    return checks


def phase(label, clients, concurrency, repetitions, rate):
    def call(item):
        index, client = item
        try:
            return {"model": client.model, **client.measure(PROMPTS[index])}
        except (ValueError, KeyError, OSError, http.client.HTTPException) as exc:
            return {"model": client.model, "error_type": type(exc).__name__}

    work = clients * concurrency
    started_ms = time.time_ns() // 1_000_000
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(work)) as pool:
        samples = []
        for _ in range(repetitions):
            samples.extend(pool.map(call, work))
    elapsed = time.monotonic() - start
    good = [sample for sample in samples if "error_type" not in sample]
    latencies = sorted(sample["elapsed_ms"] for sample in good)
    tokens = sum(sample["completion_tokens"] for sample in good)
    cost = rate * elapsed / 3600 if rate else None
    return {
        "profile": label,
        "concurrency_per_model": concurrency,
        "repetitions": repetitions,
        "started_ms": started_ms,
        "finished_ms": time.time_ns() // 1_000_000,
        "successful": len(good),
        "failed": len(samples) - len(good),
        "generated_tokens": tokens,
        "elapsed_s": elapsed,
        "aggregate_tokens_per_second": tokens / elapsed,
        "ttft_p50_ms": statistics.median(sample["ttft_ms"] for sample in good) if good else None,
        "latency_p50_ms": statistics.median(latencies) if latencies else None,
        "latency_p95_ms": latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None,
        "elapsed_rate_estimate_usd": cost,
        "estimated_usd_per_million_generated_tokens": cost * 1_000_000 / tokens if cost and tokens else None,
        "samples": samples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["acceptance", "benchmark"])
    parser.add_argument("--forwarded", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hourly-usd", type=float)
    parser.add_argument("--repetitions", type=int, choices=range(1, 4), default=2)
    args = parser.parse_args()
    settings = local_settings()
    clients = [
        Client(
            f"http://127.0.0.1:{worker['forwarded_port' if args.forwarded else 'port']}",
            key,
            worker["model"],
            bool(worker["reasoning_parser"]),
        )
        for worker, key in zip(WORKERS, credentials(settings), strict=True)
    ]
    failed = False
    if args.action == "acceptance":
        with ThreadPoolExecutor(max_workers=2) as pool:
            report = dict(
                zip([client.model for client in clients], pool.map(qualify, clients, PROMPTS), strict=True)
            )
        failed = any(not row["passed"] for checks in report.values() for row in checks.values())
    else:
        for index, client in enumerate(clients):
            client.measure(PROMPTS[index], 24)
        indexed = list(enumerate(clients))
        phases = [
            phase(label, group, level, args.repetitions, args.hourly_usd)
            for label, group in (("A", indexed[:1]), ("B", indexed[1:]), ("C", indexed))
            for level in (1, 2, 4)
        ]
        report = {
            "manifest": MANIFEST,
            "max_output_tokens": 128,
            "hourly_usd": args.hourly_usd,
            "readings": phases,
            "gateway": "pending",
            "cost_basis": "elapsed-time estimate at observed host rate",
        }
        scalar = [{key: value for key, value in row.items() if key != "samples"} for row in phases]
        with args.output.with_suffix(".csv").open("w") as out:
            writer = csv.DictWriter(out, scalar[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(scalar)
        failed = any(row["failed"] for row in phases)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
