"""Receiver-owned lifecycle; pure scheduling is injected only in isolated tests."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from types import ModuleType

from .providers import BackendRequest, BackendResult

ACTIVE = {"queued", "running", "unknown", "reserved"}
TIERS = ("kritiek", "interactief", "batch")
CLASSES = ("openbaar", "intern", "vertrouwelijk", "bijzonder")


def utc(value=None):
    return (
        datetime.fromtimestamp(time.time() if value is None else value, timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def add(mapping, org, tier, value):
    row = mapping.setdefault(org, {})
    row[tier] = row.get(tier, 0.0) + value


@dataclass
class Attempt:
    admission: object
    backend_request: BackendRequest
    backend: object
    estimate: int
    state: str = "rejected"
    reason: str = "invalid_request"
    reserved_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    work: float = 0.0
    borrowed: bool = False
    liability: Decimal = Decimal(0)
    result: BackendResult | None = None


class ReceiverRuntime:
    """One receiver, one authoritative lock, one fixed monetary allocation.

    Unknown attempts retain both work and an execution slot, conservatively.
    Records are never evicted during a run; a finite ledger cap fails closed.
    """

    def __init__(
        self,
        *,
        org,
        admission: ModuleType,
        policy,
        capacity,
        concurrency=2,
        budget=Decimal(0),
        timeout=10.0,
        ledger_limit=10000,
        clock=time.time,
    ):
        if not math.isfinite(capacity) or capacity <= 0 or concurrency < 1 or ledger_limit < 1:
            raise ValueError("invalid receiver limits")
        self.org, self.api, self.policy = org, admission, policy
        self.capacity, self.concurrency, self.timeout = capacity, concurrency, timeout
        self.budget = Decimal(str(budget))
        if not self.budget.is_finite() or self.budget < 0:
            raise ValueError("invalid budget")
        self.clock, self.ledger_limit = clock, ledger_limit
        self.cv = threading.Condition(threading.RLock())
        self.attempts = {}
        self.by_request = {}
        self.served = {}
        self.window = clock()
        self.closed = False
        self.live_blocked = False
        self.workers = []
        for _ in range(concurrency):
            worker = threading.Thread(target=self._worker, daemon=True)
            worker.start()
            self.workers.append(worker)

    def widen(self, concurrency, timeout=None):
        """Run up to ``concurrency`` executions at once. A runtime is never narrowed.

        The default of two suits a backend that answers at once. A backend that takes
        seconds per answer needs as many executions as its site offers to the market, or
        work that was dispatched waits here behind its own site. ``timeout`` gives one
        execution that many seconds; the time an execution gets is never shortened.
        """
        with self.cv:
            if self.closed:
                return
            if timeout is not None and math.isfinite(timeout) and timeout > self.timeout:
                self.timeout = timeout
            extra = concurrency - self.concurrency
            if extra <= 0:
                return
            self.concurrency = concurrency
            for _ in range(extra):
                worker = threading.Thread(target=self._worker, daemon=True)
                worker.start()
                self.workers.append(worker)
            self.cv.notify_all()

    def _roll(self):
        now = self.clock()
        if now >= self.window + self.policy.window_seconds:
            self.window += int((now - self.window) / self.policy.window_seconds) * self.policy.window_seconds
            self.served = {}  # never discard outstanding reservations
        for attempt in self.attempts.values():
            deadline = attempt.admission.deadline
            if attempt.state == "queued" and deadline is not None and deadline <= now:
                attempt.state, attempt.reason = "cancelled", "deadline_expired"
                attempt.finished_at = utc(now)
                attempt.liability = Decimal(0)
                self.cv.notify_all()

    def _snapshot(self):
        self._roll()
        reserved, pending = {}, {}
        for a in self.attempts.values():
            if a.state in ACTIVE:
                add(reserved, a.admission.origin_org, a.admission.tier, a.work)
            if a.state == "queued":
                add(pending, a.admission.origin_org, a.admission.tier, a.work)
        return self.api.AdmissionSnapshot(
            now=self.clock(),
            window_started_at=self.window,
            capacity_work_units=self.capacity,
            outstanding_work_units=sum(sum(row.values()) for row in reserved.values()),
            queued_requests=sum(a.state == "queued" for a in self.attempts.values()),
            reserved_by_org_tier=reserved,
            served_by_org_tier={k: dict(v) for k, v in self.served.items()},
            pending_by_org_tier=pending,
            seen_attempt_ids=frozenset(self.attempts),
        )

    def remaining(self):
        with self.cv:
            return self.budget - sum((a.liability for a in self.attempts.values()), Decimal(0))

    def submit(self, request, backend_request, backend, estimate):
        """Register an authoritative attempt. Return None for ledger-full/foreign IDs."""
        with self.cv:
            old = self.attempts.get(request.attempt_id)
            if old:
                if (
                    old.admission.origin_org != request.origin_org
                    or old.admission.request_id != request.request_id
                ):
                    return None
                return old
            if self.closed or len(self.attempts) >= self.ledger_limit:
                return None
            logical = (request.origin_org, request.request_id)
            previous = self.by_request.get(logical)
            if previous is not None and previous.state not in {"rejected", "cancelled"}:
                return None  # no new attempt while a previous execution may exist
            a = Attempt(request, backend_request, backend, estimate)
            self.by_request[logical] = a
            if not request.authorized or not request.policy_eligible:
                a.reason = "unauthorized" if not request.authorized else "policy_denied"
                self.attempts[request.attempt_id] = a
                return a
            snap = self._snapshot()
            decision = self.api.check_admission(request, snap, self.policy)
            # Never trust a malformed pure result or allow it to exceed hard limits.
            if decision.allowed:
                cost = Decimal(0)
                if backend.execution_mode == "live":
                    try:
                        cost = backend.reserve_cost(backend_request)
                    except ValueError:
                        a.reason = "policy_denied"
                        self.attempts[request.attempt_id] = a
                        return a
                valid = (
                    math.isfinite(decision.reserved_work_units)
                    and 0 < decision.reserved_work_units == request.reserved_work_units
                    and decision.reserved_work_units <= self.capacity - snap.outstanding_work_units
                    and snap.queued_requests < self.policy.max_queue_requests
                )
                if not valid:
                    a.reason = "invalid_request"
                elif backend.execution_mode == "live" and self.live_blocked:
                    a.reason = "provider_unavailable"
                elif cost > self.remaining():
                    a.reason = "budget_exhausted"
                else:
                    a.state, a.reason = "queued", "accepted"
                    a.work, a.borrowed = decision.reserved_work_units, decision.borrowed
                    a.liability, a.reserved_at = cost, utc(self.clock())
            else:
                a.reason = decision.reason_code
            self.attempts[request.attempt_id] = a
            self.cv.notify_all()
            return a

    def wait(self, attempt):
        with self.cv:
            while attempt.state in {"queued", "running"}:
                self._roll()
                if attempt.state not in {"queued", "running"}:
                    break
                self.cv.wait(timeout=0.1)
            return attempt

    def cancel(self, attempt_id, origin):
        with self.cv:
            a = self.attempts.get(attempt_id)
            if not a or a.admission.origin_org != origin or a.state != "queued":
                return False
            a.state, a.reason = "cancelled", "cancelled"
            a.finished_at, a.liability = utc(self.clock()), Decimal(0)
            self.cv.notify_all()
            return True

    def discard_payload(self, attempt_id, origin):
        """Keep metering and admission state while releasing receiver-side content."""
        with self.cv:
            attempt = self.attempts.get(attempt_id)
            if (
                not attempt
                or attempt.admission.origin_org != origin
                or attempt.state in {"queued", "running"}
            ):
                return None
            attempt.backend_request = replace(attempt.backend_request, messages=[])
            if attempt.result is not None:
                attempt.result = replace(attempt.result, content=None)

            def elapsed(start, end):
                if start is None or end is None:
                    return None
                duration = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
                return int(duration * 1000) if duration >= 0 else None

            return {
                "queue_latency_ms": elapsed(attempt.reserved_at, attempt.started_at),
                "inference_latency_ms": elapsed(attempt.started_at, attempt.finished_at),
            }

    def _worker(self):
        while True:
            with self.cv:
                if self.closed:
                    return
                snap = self._snapshot()
                busy = sum(a.state in {"running", "unknown"} for a in self.attempts.values())
                candidates = [a.admission for a in self.attempts.values() if a.state == "queued"]
                chosen = (
                    self.api.select_next(candidates, snap, self.policy)
                    if candidates and busy < self.concurrency
                    else None
                )
                a = self.attempts.get(chosen)
                if not a or a.state != "queued":
                    self.cv.wait(timeout=0.1)
                    continue
                a.state, a.started_at = "running", utc(self.clock())
            try:
                result = a.backend.generate(a.backend_request, self.timeout)
                if (
                    result.state not in {"completed", "failed", "unknown"}
                    or result.attempt_id != a.admission.attempt_id
                    or result.request_id != a.admission.request_id
                    or result.provider_id != a.backend_request.provider_id
                    or result.model_id != a.backend_request.model_id
                    or result.execution_mode != a.backend.execution_mode
                ):
                    raise ValueError("inconsistent backend result")
            except Exception:
                result = BackendResult(
                    a.backend_request.request_id,
                    a.backend_request.attempt_id,
                    a.backend_request.provider_id,
                    a.backend_request.model_id,
                    a.backend.execution_mode,
                    "unknown",
                    "outcome_unknown",
                )
            with self.cv:
                self._roll()
                a.result, a.state, a.reason = result, result.state, result.reason_code
                if result.state != "unknown":
                    a.finished_at = utc(self.clock())
                    if result.state == "completed":
                        add(self.served, a.admission.origin_org, a.admission.tier, a.work)
                    if result.state == "completed" and a.backend.execution_mode == "live":
                        try:
                            settled = a.backend.reconcile_cost(a.backend_request, result)
                            valid = settled is not None and 0 <= settled <= a.liability
                        except Exception:
                            valid = False
                        if not valid:
                            self.live_blocked = True
                            for queued in self.attempts.values():
                                if queued.state == "queued" and queued.backend.execution_mode == "live":
                                    queued.state, queued.reason = "cancelled", "provider_unavailable"
                                    queued.finished_at, queued.liability = utc(self.clock()), Decimal(0)
                        else:
                            a.liability = settled
                    # Failed live dispatches retain conservative liability; no invoice in MVP.
                self.cv.notify_all()
            del result  # the worker is otherwise idle with its last response in scope

    def close(self):
        with self.cv:
            self.closed = True
            for a in self.attempts.values():
                if a.state == "queued":
                    a.state, a.reason = "cancelled", "cancelled"
                    a.finished_at, a.liability = utc(self.clock()), Decimal(0)
            self.cv.notify_all()

    def metadata(self):
        with self.cv:
            snap = self._snapshot()
            rows, decisions = [], []
            for a in list(self.attempts.values())[-500:]:
                q, b, r = a.admission, a.backend_request, a.result
                rows.append(
                    dict(
                        request_id=q.request_id,
                        attempt_id=q.attempt_id,
                        origin_org=q.origin_org,
                        provider_id=b.provider_id,
                        policy_version=self.policy.version,
                        data_class=q.data_class,
                        tier=q.tier,
                        model_profile=q.model_profile,
                        model_id=b.model_id,
                        input_tokens_estimate=a.estimate,
                        max_output_tokens=b.max_output_tokens,
                        reserved_work_units=a.work,
                        deadline=utc(q.deadline) if q.deadline is not None else None,
                        state=a.state,
                        reason_code=a.reason,
                        reserved_at=a.reserved_at,
                        started_at=a.started_at,
                        finished_at=a.finished_at,
                        execution_mode=a.backend.execution_mode,
                        measurement_source="provider_response"
                        if r and r.execution_mode == "live" and r.state == "completed"
                        else "gateway_clock",
                        usage=dict(
                            input_tokens_actual=r.input_tokens_actual if r else None,
                            output_tokens_actual=r.output_tokens_actual if r else None,
                            usage_source=r.usage_source if r else "unavailable",
                            cost_eur=r.cost_eur if r else None,
                            tariff_version=r.tariff_version if r else None,
                        ),
                    )
                )
                decisions.append(
                    dict(
                        request_id=q.request_id,
                        attempt_id=q.attempt_id,
                        origin_org=q.origin_org,
                        selected_provider_id=b.provider_id,
                        allowed=a.reserved_at is not None,
                        reason_code=a.reason,
                        explanation=a.reason,
                        excluded_provider_ids=[],
                    )
                )
            shares = []
            for org, weight in self.policy.org_weights.items():
                for tier in TIERS:
                    shares.append(
                        dict(
                            org_id=org,
                            tier=tier,
                            weight=weight,
                            reserved_work_units=snap.reserved_by_org_tier.get(org, {}).get(tier, 0),
                            served_work_units=snap.served_by_org_tier.get(org, {}).get(tier, 0),
                            borrowed_work_units=sum(
                                a.work
                                for a in self.attempts.values()
                                if a.borrowed
                                and a.state in ACTIVE
                                and a.admission.origin_org == org
                                and a.admission.tier == tier
                            ),
                            unit="reference_work_units",
                            measurement_source="gateway_clock",
                        )
                    )
            counts = {
                p: dict(
                    outstanding=sum(
                        a.work
                        for a in self.attempts.values()
                        if a.state in ACTIVE and a.backend_request.provider_id == p
                    ),
                    queued=sum(
                        a.state == "queued" and a.backend_request.provider_id == p
                        for a in self.attempts.values()
                    ),
                    running=sum(
                        a.state in {"running", "unknown"} and a.backend_request.provider_id == p
                        for a in self.attempts.values()
                    ),
                    unknown=sum(
                        a.state == "unknown" and a.backend_request.provider_id == p
                        for a in self.attempts.values()
                    ),
                )
                for p in {a.backend_request.provider_id for a in self.attempts.values()}
            }
            return rows, decisions, shares, counts, float(self.remaining())
