"""One administratively provisioned execution slot backed by a dedicated runtime."""

from __future__ import annotations

import http.client
import threading
import time
from contextlib import closing
from dataclasses import dataclass, field

from ..providers.backends import BackendResult
from .adapters import MAX_REPLY, nvidia_telemetry

MODE = "compute_worker_v1"
USAGE = "runtime_reported_v1"


@dataclass
class Worker:
    site: str
    adapter: object
    model: str
    digest: str | None = None
    hardware: dict = field(default_factory=dict)
    version: str | None = None
    context: int = 2048
    observe_local_nvidia: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    uncertain: bool = field(default=False, init=False)

    def inventory(self):
        observed = int(time.time() * 1000)
        data = {
            "worker_id": self.site,
            "runtime": self.adapter.name,
            "model": self.model,
            "runtime_version": self.version,
            "hardware": dict(self.hardware),
            "model_digest": self.digest,
            "context_limit": self.context,
            "operations": self.adapter.capabilities,
            "observed_ms": observed,
            "expires_ms": observed + 15_000,
            "online": False,
            "admitted_limit": 1,
            "active_requests": int(self.lock.locked()),
            "available_slots": 0,
            "queue_depth": None,
            "telemetry": {"source": "unavailable"},
        }
        try:
            data["runtime_version"] = self.adapter.health() or self.version
            entry = self.adapter.discover_models()[self.model]
            if entry["digest"] is not None and self.digest != entry["digest"]:
                return data
            limit = entry["max_context_tokens"]
            if limit is not None and limit < self.context:
                return data
            data["online"] = True
            data["available_slots"] = int(not self.lock.locked() and not self.uncertain)
            data["quantization"] = entry["quantization"]
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            return data
        try:
            data["telemetry"] = self.adapter.get_telemetry(self.model)
            data["queue_depth"] = data["telemetry"].get("queue_depth")
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            pass
        if self.observe_local_nvidia and self.adapter.name == "vllm":
            data["nvidia"] = nvidia_telemetry()
        return data

    def execution(self, grant, emit):
        return Execution(self, grant, emit)


@dataclass
class Execution:
    worker: Worker
    grant: dict
    emit: object
    execution_mode = MODE

    def generate(self, request, timeout_s):
        worker, grant = self.worker, self.grant
        start = time.monotonic()
        started_at = int(time.time() * 1000)

        def result(state, reason, **kwargs):
            return BackendResult(
                request.request_id,
                request.attempt_id,
                request.provider_id,
                request.model_id,
                MODE,
                state,
                reason,
                elapsed_s=time.monotonic() - start,
                **kwargs,
            )

        if (
            request.request_id != grant["job"]
            or request.attempt_id != grant["attempt"]
            or request.provider_id != worker.site
            or request.model_id != grant["model_id"]
            or request.origin_org != grant["org"]
            or request.max_output_tokens != grant["output"]
            or request.messages != grant["messages"]
            or grant["input"] + grant["output"] > worker.context
        ):
            return result("failed", "workload_binding_mismatch")
        if not worker.lock.acquire(blocking=False):
            return result("failed", "worker_capacity_exhausted")
        try:
            inventory = worker.inventory()
            remaining = (grant["expires"] - int(time.time() * 1000)) / 1000
            if worker.uncertain or not inventory["online"] or remaining <= 0:
                return result("failed", "worker_not_admitting")
            parts = []
            size = 0
            first_ms = None
            try:
                with closing(
                    worker.adapter.stream(
                        worker.model,
                        request.messages,
                        request.max_output_tokens,
                        min(remaining, timeout_s),
                        worker.context,
                    )
                ) as stream:
                    for frame in stream:
                        if frame.text:
                            size += len(frame.text.encode("utf-8"))
                            if size > MAX_REPLY:
                                raise ValueError("output_limit")
                            if first_ms is None:
                                first_ms = round((time.monotonic() - start) * 1000, 3)
                            parts.append(frame.text)
                            self.emit(frame.text)
                        if frame.terminal:
                            if frame.usage is None:
                                raise ValueError("missing_usage")
                            inputs, outputs = frame.usage
                            if not 1 <= inputs <= grant["input"] or not 0 <= outputs <= grant["output"]:
                                raise ValueError("usage_outside_reservation")
                            elapsed = time.monotonic() - start
                            return result(
                                "completed",
                                "completed",
                                content="".join(parts),
                                input_tokens_actual=inputs,
                                output_tokens_actual=outputs,
                                usage_source="provider_reported",
                                finish_reason=frame.finish_reason,
                                measurements={
                                    "model": worker.model,
                                    "model_digest": worker.digest,
                                    "runtime": worker.adapter.name,
                                    "runtime_version": inventory["runtime_version"],
                                    "started_ms": started_at,
                                    "finished_ms": int(time.time() * 1000),
                                    "ttft_ms": first_ms,
                                    "elapsed_ms": round(elapsed * 1000, 3),
                                    "runtime_ns": frame.runtime_ns,
                                    "load_ns": frame.load_ns,
                                    "generation_ns": frame.generation_ns,
                                    "tokens_per_second": round(outputs * 1e9 / frame.generation_ns, 3)
                                    if frame.generation_ns
                                    else (
                                        round(outputs / (elapsed - first_ms / 1000), 3)
                                        if first_ms is not None and elapsed > first_ms / 1000
                                        else None
                                    ),
                                    "throughput_source": "runtime_generation_clock"
                                    if frame.generation_ns
                                    else "gateway_after_first_fragment"
                                    if first_ms is not None
                                    else None,
                                },
                            )
                raise ValueError("missing_end_of_stream")
            except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
                worker.uncertain = True
                return result("unknown", "outcome_unknown")
        finally:
            worker.lock.release()
