"""Strict demo gateway adapter: authenticated loopback peers, explicit GreenPT profile."""

from __future__ import annotations

import hmac
import http.client
import json
import math
import os
import re
import time
import uuid
from decimal import Decimal
from urllib.parse import urlparse

from ..router import Request, RoutingError, SiteSnapshot, hard_exclusions, route
from ..runtime_admission import CLASSES, TIERS, ReceiverRuntime, utc
from .backends import DEMO_MESSAGES, SUPPORTED_GREENPT_MODELS, BackendRequest, MockBackend
from .config import ORGS


def request_json(url, payload=None, headers=None, timeout=5):
    p = urlparse(url)
    if p.scheme != "http" or p.hostname != "127.0.0.1" or p.username or p.password:
        raise ValueError("strict peer must be loopback HTTP")
    conn = http.client.HTTPConnection(p.hostname, p.port, timeout=timeout)
    try:
        conn.request(
            "POST" if payload is not None else "GET",
            p.path,
            json.dumps(payload) if payload is not None else None,
            {"Content-Type": "application/json", **(headers or {})},
        )
        response = conn.getresponse()
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000 or 300 <= response.status < 400:
            raise ValueError("invalid peer response")
        return response.status, json.loads(raw), {}
    finally:
        conn.close()


def error(status, reason):
    return (
        status,
        {"error": {"message": reason, "type": reason}, "state": "rejected", "reason_code": reason},
        {},
    )


def token_matches(headers, token):
    supplied = headers.get("Authorization", "")
    return bool(token and hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()))


def ids(headers):
    # Opaque canonical UUIDs prevent accidental inclusion of user data in snapshots.
    result = []
    for key in ("X-Request-Id", "X-Attempt-Id"):
        value = headers.get(key)
        if value is None:
            value = str(uuid.uuid4())
        elif str(uuid.UUID(value)) != value:
            raise ValueError("canonical UUIDs required")
        result.append(value)
    return result


def credentials(environ=os.environ):
    client = {o: environ.get("ONEGOV_CLIENT_" + o.upper(), "") for o in ORGS}
    peer = {o: environ.get("ONEGOV_PEER_" + o.upper(), "") for o in ORGS}
    critical = {o: environ.get("ONEGOV_CRITICAL_" + o.upper(), "") for o in ORGS}
    values = [*client.values(), *peer.values(), *(v for v in critical.values() if v)]
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", v) for v in values) or len(set(values)) != len(values):
        raise ValueError("configure distinct server/client demo tokens (32-128 ASCII characters)")
    return client, peer, critical


def is_greenpt_request(body, headers):
    return headers.get("X-Demo-Profile") == "greenpt-public" or body.get("model") in SUPPORTED_GREENPT_MODELS


class StrictGateway:
    legacy_peer_status = True
    return_cached_attempt = True

    def __init__(
        self,
        gateway,
        api,
        creds,
        *,
        mode="fair-share",
        live=None,
        budget=Decimal(0),
        run_id=None,
        commit_sha=None,
        admission_policy=None,
    ):
        self.gw, self.api, self.mode = gateway, api, mode
        self.client, self.peer, self.critical = creds
        self.live, self.run_id, self.commit_sha = live, run_id or str(uuid.uuid4()), commit_sha
        self.group = [self]
        self.outgoing = {}
        self.logical_requests = {}
        self.origin_rows = {}
        self.local = {}
        self.mock = MockBackend()
        shared_policy = gateway.world.policy
        fair_share = getattr(shared_policy, "fair_share", None)
        self.policy_version = getattr(shared_policy, "version", "runtime-demo-0.1")
        for site_id, st in gateway.own.items():
            capacity = st.rate * st.slot_seconds
            if capacity <= 0:
                continue
            # Production uses the same absolute policy as Agent 1's planner.
            policy = (
                admission_policy(site_id, capacity)
                if admission_policy
                else fair_share.admission_policy(capacity, self.policy_version, st.site)
                if fair_share is not None
                else api.AdmissionPolicy(
                    version=self.policy_version,
                    max_queue_requests=32,
                    max_request_work_units=capacity,
                    local_reserved_work_units=capacity * (1 - st.site.max_external_share),
                    critical_reserved_work_units=capacity * 0.1,
                    org_weights={o: 1.0 for o in ORGS},
                    tier_order=TIERS,
                    borrow_idle=True,
                    window_seconds=900,
                )
            )
            self.local[site_id] = ReceiverRuntime(
                org=gateway.org, admission=api, policy=policy, capacity=capacity
            )
        self.cloud = None
        if live:
            policy = api.AdmissionPolicy(
                version=self.policy_version,
                max_queue_requests=8,
                max_request_work_units=100,
                local_reserved_work_units=0,
                critical_reserved_work_units=0,
                org_weights=dict(fair_share.org_weights) if fair_share else {o: 1.0 for o in ORGS},
                tier_order=TIERS,
                borrow_idle=fair_share.borrow_idle if fair_share else True,
                window_seconds=fair_share.window_seconds if fair_share else 900,
            )
            # This is a gateway-side reference work limit, never a cloud GPU claim.
            self.cloud = ReceiverRuntime(
                org=gateway.org, admission=api, policy=policy, capacity=100, concurrency=1, budget=budget
            )

    def parse(self, body, headers, *, federation=False):
        if not isinstance(body, dict) or set(body) - {"model", "messages", "max_tokens", "stream"}:
            raise ValueError("unsupported request fields")
        if body.get("stream", False) is not False:
            raise ValueError("streaming unsupported")
        classification = headers.get("X-Data-Class")
        tier = headers.get("X-Tier", "interactief")
        task = headers.get("X-Task", "chat")
        tasks = {r.task for r in self.gw.world.policy.task_models}
        if classification not in CLASSES or tier not in TIERS or task not in tasks:
            raise ValueError("invalid classification, task or tier")
        messages = body.get("messages")
        if not isinstance(messages, list) or not 1 <= len(messages) <= 16:
            raise ValueError("invalid messages")
        if any(
            not isinstance(m, dict)
            or set(m) != {"role", "content"}
            or m["role"] not in ("user", "assistant", "system")
            or not isinstance(m["content"], str)
            for m in messages
        ):
            raise ValueError("invalid text-only messages")
        size = sum(len(m["content"].encode("utf-8")) for m in messages)
        if not 1 <= size <= 16000:
            raise ValueError("input bound exceeded")
        output = body.get("max_tokens", 256)
        if type(output) is not int or not 1 <= output <= 256:
            raise ValueError("output bound exceeded")
        deadline = float(headers.get("X-Deadline", time.time() + 30))
        if not math.isfinite(deadline) or deadline > time.time() + 300:
            raise ValueError("invalid deadline")
        if federation and (not headers.get("X-Request-Id") or not headers.get("X-Attempt-Id")):
            raise ValueError("federation requires request/attempt IDs")
        request_id, attempt_id = ids(headers)
        return (
            classification,
            tier,
            task,
            messages,
            max(1, size // 4),
            output,
            deadline,
            request_id,
            attempt_id,
        )

    def status(self):
        sites = {}
        for sid, rt in self.local.items():
            with rt.cv:
                snap = rt._snapshot()
                external = {
                    tier: sum(
                        v.get(tier, 0) for org, v in snap.reserved_by_org_tier.items() if org != self.gw.org
                    )
                    for tier in TIERS
                }
                loads = {
                    self.gw.world.policy.tiers[t].priority: sum(
                        v.get(t, 0) for v in snap.reserved_by_org_tier.values()
                    )
                    for t in TIERS
                }
                sites[sid] = dict(
                    capacity_s=rt.capacity,
                    load_s=snap.outstanding_work_units,
                    external_load_s=sum(external.values()),
                    external_by_tier=external,
                    critical_reserved_work_units=rt.policy.critical_reserved_work_units,
                    critical_reserve_consumed_work_units=max(
                        0.0,
                        snap.outstanding_work_units - (rt.capacity - rt.policy.critical_reserved_work_units),
                    ),
                    load_by_priority=loads,
                    reserved_by_org_tier=snap.reserved_by_org_tier,
                    served_by_org_tier=snap.served_by_org_tier,
                    pending_by_org_tier=snap.pending_by_org_tier,
                    queued_requests=snap.queued_requests,
                    now=snap.now,
                    window_started_at=snap.window_started_at,
                    utilisation=snap.outstanding_work_units / rt.capacity,
                )
        return {
            "org": self.gw.org,
            "simulated": True,
            "runtime": True,
            "policy_version": self.policy_version,
            "sites": sites,
        }

    def snapshots(self):
        result = {}
        # Local state is read directly; peer state comes from authenticated loopback HTTP.
        for sid, st in self.status()["sites"].items():
            result[sid] = self.site_snapshot(st)
        for org, url in self.gw.peers.items():
            if not self.loopback(url):
                continue
            try:
                status, body, _ = self.peer_status(org, url)
                if (
                    status != 200
                    or body.get("org") != org
                    or body.get("runtime") is not True
                    or body.get("policy_version") != self.policy_version
                ):
                    continue
                for sid, st in body["sites"].items():
                    site = self.gw.world.network.sites.get(sid)
                    if site and site.owner == org:
                        result[sid] = self.site_snapshot(st)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
        return result

    def peer_status(self, org, url):
        headers = {"X-Origin-Org": self.gw.org, "Authorization": "Bearer " + self.peer[self.gw.org]}
        return request_json(url + "/federation/v1/status", headers=headers, timeout=self.gw.timeout)

    @staticmethod
    def site_snapshot(st):
        # The frozen starter still supports the old constructor in isolated tests.
        fields = SiteSnapshot.__dataclass_fields__
        attributed = {
            name: st[name]
            for name in (
                "reserved_by_org_tier",
                "served_by_org_tier",
                "pending_by_org_tier",
                "queued_requests",
                "now",
                "window_started_at",
            )
            if name in fields
        }
        return SiteSnapshot(
            capacity_s=st["capacity_s"],
            load_by_priority={int(k): v for k, v in st["load_by_priority"].items()},
            external_load_s=st["external_load_s"],
            external_by_tier=st["external_by_tier"],
            **attributed,
        )

    @staticmethod
    def loopback(url):
        p = urlparse(url)
        return p.scheme == "http" and p.hostname == "127.0.0.1" and not p.username and not p.password

    def receive(self, parsed, origin, provider_id, model_id, rt, backend, work, eligible):
        dc, tier, task, messages, estimate, output, deadline, reqid, aid = parsed
        request = self.api.AdmissionRequest(
            request_id=reqid,
            attempt_id=aid,
            origin_org=origin,
            receiver_org=self.gw.org,
            tier=tier,
            data_class=dc,
            model_profile=task,
            reserved_work_units=work,
            deadline=deadline,
            authorized=True,
            policy_eligible=eligible,
        )
        b = BackendRequest(reqid, aid, origin, provider_id, model_id, messages, output)
        a = rt.submit(request, b, backend, estimate)
        if a is None:
            return error(409, "duplicate_attempt")
        a = rt.wait(a)
        r = a.result
        response = {
            "request_id": reqid,
            "attempt_id": aid,
            "state": a.state,
            "reason_code": a.reason,
            "execution_mode": backend.execution_mode,
        }
        if a.state == "completed":
            response.update(
                id="chatcmpl-" + aid,
                object="chat.completion",
                created=int(time.time()),
                model=r.model_id,
                simulated=r.execution_mode == "mock",
                choices=[
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": r.content},
                        "finish_reason": r.finish_reason,
                    }
                ],
                usage={
                    "prompt_tokens": r.input_tokens_actual,
                    "completion_tokens": r.output_tokens_actual,
                    "total_tokens": (r.input_tokens_actual + r.output_tokens_actual)
                    if r.input_tokens_actual is not None and r.output_tokens_actual is not None
                    else None,
                    "usage_source": r.usage_source,
                    "input_tokens_estimate": a.estimate,
                    "max_output_tokens": a.backend_request.max_output_tokens,
                },
            )
            if r.measurements is not None:
                response["measurements"] = r.measurements
            return 200, response, {"X-Simulated": str(r.execution_mode == "mock").lower()}
        response["error"] = {"message": a.reason, "type": a.reason}
        status = (
            503
            if a.state == "unknown"
            else 502
            if a.state == "failed"
            else 403
            if a.reason in ("policy_denied", "unauthorized")
            else 429
        )
        return status, response, {}

    def peer_authorized(self, headers):
        origin = headers.get("X-Origin-Org")
        return origin in ORGS and origin != self.gw.org and token_matches(headers, self.peer.get(origin))

    def federation(self, body, headers):
        origin, target = headers.get("X-Origin-Org"), headers.get("X-Target-Site")
        if not self.peer_authorized(headers):
            return error(403, "unauthorized")
        return self.receive_federated(body, headers, origin, target)

    def receive_federated(self, body, headers, origin, target):
        try:
            parsed = self.parse(body, headers, federation=True)
        except (ValueError, TypeError):
            return error(400, "invalid_request")
        dc, tier, task, _, est, output, _, _, _ = parsed
        if tier == "kritiek" and not self.peer_critical_allowed(origin):
            return error(403, "unauthorized")
        if target not in self.local:
            return error(404, "policy_denied")
        site = self.gw.world.network.sites[target]
        model_id = body.get("model")
        if model_id not in site.models:
            return error(400, "invalid_request")
        model = self.gw.world.network.models[model_id]
        req = Request(origin, tier, dc, task, est, output, model_class=model.model_class)
        eligible = not hard_exclusions(req, site, "federatie", self.gw.world)
        return self.receive(
            parsed,
            origin,
            target,
            model_id,
            self.local[target],
            self.mock,
            model.ref_gpu_seconds(est, output),
            eligible,
        )

    def authenticate_client(self, headers):
        org = self.gw.org
        if token_matches(headers, self.critical.get(org)):
            return True
        if token_matches(headers, self.client.get(org)):
            return False
        return None

    def peer_critical_allowed(self, origin):
        return bool(self.critical.get(origin))

    def chat(self, body, headers):
        org = self.gw.org
        critical = self.authenticate_client(headers)
        if critical is None:
            return error(403, "unauthorized")
        try:
            parsed = self.parse(body, headers)
        except (ValueError, TypeError):
            return error(400, "invalid_request")
        dc, tier, task, messages, est, output, deadline, reqid, aid = parsed
        if tier == "kritiek" and not critical:
            return error(403, "unauthorized")
        # Origin-side claim prevents a repeated attempt from being routed to a different receiver.
        with self.gw.lock:
            if aid in self.outgoing:
                old_id, old_critical, response = self.outgoing[aid]
                if not self.return_cached_attempt or old_id != reqid or old_critical != critical:
                    return error(409, "duplicate_attempt")
                return response
            previous = self.logical_requests.get(reqid)
            if previous is not None:
                _, old_critical, previous_response = self.outgoing[previous]
                if old_critical != critical or previous_response[1].get("state") != "rejected":
                    return error(409, "duplicate_attempt")
            if len(self.outgoing) >= 10000:
                return error(429, "queue_full")
            self.logical_requests[reqid] = aid
            self.outgoing[aid] = (
                reqid,
                critical,
                (202, {"request_id": reqid, "attempt_id": aid, "state": "running"}, {}),
            )
        try:
            response = self.dispatch(parsed, body, headers)
        except Exception:
            # Once dispatch starts, never retry on another provider. Preserve ambiguous state.
            response = (
                503,
                {
                    "request_id": reqid,
                    "attempt_id": aid,
                    "state": "unknown",
                    "reason_code": "outcome_unknown",
                },
                {},
            )
        status, payload, _ = response
        payload.setdefault("request_id", reqid)
        payload.setdefault("attempt_id", aid)
        cloud = is_greenpt_request(body, headers)
        with self.gw.lock:
            self.outgoing[aid] = (reqid, critical, response)
            route_record = self.gw.decisions.get(reqid) or {}
            selected = route_record.get("site") or ("greenpt-eu" if cloud else None)
            state = payload.get("state", "unknown")
            reason = payload.get("reason_code", "outcome_unknown")
            excluded = [
                c["site"]
                for c in route_record.get("candidates", [])
                if c.get("excluded") or c.get("protected")
            ]
            usage = payload.get("usage", {}) if state == "completed" else {}
            row = dict(
                request_id=reqid,
                attempt_id=aid,
                origin_org=org,
                provider_id=selected,
                policy_version=self.policy_version,
                data_class=dc,
                tier=tier,
                model_profile=task,
                model_id=route_record.get("model")
                or (body["model"] if cloud and body.get("model") in SUPPORTED_GREENPT_MODELS else None),
                input_tokens_estimate=est,
                max_output_tokens=output,
                reserved_work_units=None,
                deadline=utc(deadline),
                state=state,
                reason_code=reason,
                reserved_at=None,
                started_at=None,
                finished_at=utc() if state in {"completed", "failed", "cancelled"} else None,
                execution_mode="live" if cloud else "mock",
                measurement_source="gateway_clock",
                usage=dict(
                    input_tokens_actual=usage.get("prompt_tokens"),
                    output_tokens_actual=usage.get("completion_tokens"),
                    usage_source=usage.get("usage_source", "unavailable"),
                    cost_eur=None,
                    tariff_version=None,
                ),
            )
            decision = dict(
                request_id=reqid,
                attempt_id=aid,
                origin_org=org,
                selected_provider_id=selected,
                allowed=state == "completed",
                reason_code=reason,
                explanation="; ".join(route_record.get("steps", [])) or reason,
                excluded_provider_ids=excluded,
            )
            self.origin_rows[aid] = (row, decision)
        return response

    def dispatch(self, parsed, body, headers):
        dc, tier, task, messages, est, output, deadline, reqid, aid = parsed
        org = self.gw.org
        if is_greenpt_request(body, headers):
            if dc != "openbaar" or tier == "kritiek" or messages != DEMO_MESSAGES or task != "chat":
                return error(403, "policy_denied")
            if (
                headers.get("X-Demo-Profile") != "greenpt-public"
                or body.get("model") not in SUPPORTED_GREENPT_MODELS
            ):
                return error(400, "invalid_request")
            if self.cloud is None:
                return error(503, "provider_unavailable")
            if body["model"] != self.live.model_id:
                return error(400, "invalid_request")
            # Conservative reference-work estimate using the starter's medium model; not GPU telemetry.
            model = self.gw.world.network.default_model("middel")
            return self.receive(
                parsed,
                org,
                "greenpt-eu",
                self.live.model_id,
                self.cloud,
                self.live,
                model.ref_gpu_seconds(est, output),
                True,
            )
        try:
            _, _, _, model_class = self.gw._parse(body, headers)
            req = Request(org, tier, dc, task, est, output, model_class=model_class, id=reqid)
            decision = route(req, self.snapshots(), self.gw.world, mode=self.mode)
        except (ValueError, RoutingError):
            return error(400, "invalid_request")
        self.gw._remember(reqid, decision.to_dict())
        if decision.outcome == "uitgesteld":
            return error(429, "capacity_exhausted")
        if decision.outcome not in ("lokaal", "federatie"):
            return error(403, "policy_denied")
        site = self.gw.world.network.sites[decision.site]
        routing = {
            "decision_id": reqid,
            "outcome": decision.outcome,
            "site": site.id,
            "model": decision.model,
            "explain": "/decisions/" + reqid,
        }
        if decision.outcome == "lokaal":
            eligible = not hard_exclusions(req, site, "eigen", self.gw.world)
            status, resp, out = self.receive(
                parsed,
                org,
                site.id,
                decision.model,
                self.local[site.id],
                self.mock,
                decision.work_s,
                eligible,
            )
        else:
            url = self.gw.peers.get(site.owner)
            if not url or not self.loopback(url):
                return error(503, "provider_unavailable")
            # The receiver owns the admission. No blind retry on HTTP 503 or disconnect.
            status, resp, out = self.peer_chat(
                site.owner,
                url,
                {"model": decision.model, "messages": messages, "max_tokens": output},
                {
                    "X-Origin-Org": org,
                    "X-Target-Site": site.id,
                    "X-Data-Class": dc,
                    "X-Tier": tier,
                    "X-Task": task,
                    "X-Request-Id": reqid,
                    "X-Attempt-Id": aid,
                    "X-Deadline": str(deadline),
                },
            )
            known_states = {"completed", "rejected", "failed", "cancelled", "unknown"}
            if (
                not isinstance(resp, dict)
                or resp.get("state") not in known_states
                or status >= 500
                and resp.get("state") != "failed"
            ):
                status, resp = 503, {"state": "unknown", "reason_code": "outcome_unknown"}
            out = {}  # never forward peer transport headers
        resp.update(routing=routing, request_id=reqid, attempt_id=aid)
        out.update({"X-Route-Outcome": decision.outcome, "X-Route-Site": site.id, "X-Route-Decision": reqid})
        return status, resp, out

    def peer_chat(self, org, url, body, headers):
        headers = {**headers, "Authorization": "Bearer " + self.peer[self.gw.org]}
        return request_json(url + "/federation/v1/chat/completions", body, headers, timeout=40)

    def snapshot(self):
        rows, decisions, shares, providers, errors = [], [], {}, [], []
        groups = {g.gw.org: g for g in self.group}
        now = utc()
        orgs = []
        cloud_budget, cloud_count, cloud_running = Decimal(0), 0, 0
        cloud_model = None
        degraded_cloud = False
        for org, obj in self.gw.world.network.organisations.items():
            site_ids = [
                s.id for s in self.gw.world.network.sites.values() if s.kind == "overheid" and s.owner == org
            ]
            orgs.append(dict(id=org, label=obj.name, local_provider_ids=site_ids))
            gw = groups.get(org)
            for sid in site_ids:
                rt = gw.local.get(sid) if gw else None
                counts = {}
                if rt:
                    r, d, sh, c, _ = rt.metadata()
                    rows.extend(r)
                    decisions.extend(d)
                    counts = c.get(sid, {})
                    for entry in sh:
                        key = (entry["org_id"], entry["tier"])
                        if key not in shares:
                            shares[key] = entry
                        else:
                            for field in ("reserved_work_units", "served_work_units", "borrowed_work_units"):
                                shares[key][field] += entry[field]
                degraded = rt is not None and counts.get("unknown", 0) >= rt.concurrency
                if degraded:
                    errors.append(
                        dict(
                            provider_id=sid,
                            code="unresolved_execution_slots",
                            message="All slots unresolved. Reservations remain protected.",
                        )
                    )
                providers.append(
                    dict(
                        id=sid,
                        owner_org=org,
                        kind="organisation",
                        region="NL (demo)",
                        status="degraded" if degraded else "ready" if rt else "unknown",
                        observed_at=now if rt else None,
                        execution_mode="mock",
                        model_id=None,
                        capacity=dict(
                            limit_work_units=rt.capacity if rt else None,
                            outstanding_work_units=counts.get("outstanding", 0) if rt else None,
                            unit="reference_work_units",
                            measurement_source="simulator" if rt else None,
                            physical_gpu_count=None,
                        ),
                        queued_requests=counts.get("queued", 0) if rt else None,
                        in_flight_requests=counts.get("running", 0) if rt else None,
                        budget_remaining_eur=None,
                    )
                )
            if gw and gw.cloud:
                cloud_model = gw.live.model_id
                r, d, _, c, budget = gw.cloud.metadata()
                rows.extend(r)
                decisions.extend(d)
                cloud_budget += Decimal(str(budget))
                cloud_count += c.get("greenpt-eu", {}).get("queued", 0)
                cloud_running += c.get("greenpt-eu", {}).get("running", 0)
                degraded_cloud |= gw.cloud.live_blocked or any(row["state"] == "unknown" for row in r)
        providers.append(
            dict(
                id="greenpt-eu",
                owner_org=None,
                kind="commercial",
                region="EU",
                status="degraded" if degraded_cloud else "ready" if cloud_model else "unconfigured",
                observed_at=now if cloud_model else None,
                execution_mode="live",
                model_id=cloud_model,
                capacity=dict(
                    limit_work_units=None,
                    outstanding_work_units=None,
                    unit="reference_work_units",
                    measurement_source=None,
                    physical_gpu_count=None,
                ),
                queued_requests=cloud_count if cloud_model else None,
                in_flight_requests=cloud_running if cloud_model else None,
                budget_remaining_eur=float(cloud_budget)
                if cloud_model and len(groups) == len(ORGS)
                else None,
            )
        )
        # Prefer receiving records; use origin observations only for missing records.
        observed = {(row["origin_org"], row["attempt_id"]) for row in rows}
        decisions_by_id = {(d["origin_org"], d["attempt_id"]): d for d in decisions}
        for g in groups.values():
            with g.gw.lock:
                origins = list(g.origin_rows.values())[-500:]
            for row, decision in origins:
                key = (row["origin_org"], row["attempt_id"])
                if key not in observed:
                    rows.append(row)
                    decisions.append(decision)
                    observed.add(key)
                else:
                    receiver_decision = decisions_by_id[key]
                    receiver_decision["explanation"] = decision["explanation"]
                    receiver_decision["excluded_provider_ids"] = decision["excluded_provider_ids"]
        if degraded_cloud:
            errors.append(
                dict(
                    provider_id="greenpt-eu",
                    code="unresolved_liability",
                    message="Unknown or inconsistent live usage; reservations remain protected.",
                )
            )
        if not cloud_model:
            errors.append(
                dict(
                    provider_id="greenpt-eu", code="not_configured", message="live connectivity not verified"
                )
            )
        if len(groups) != len(ORGS):
            errors.append(
                dict(
                    provider_id=None, code="partial_snapshot", message="Other gateways are not observed here."
                )
            )
        return dict(
            schema_version="0.1.0",
            fixture=False,
            generated_at=now,
            stale_after_s=10,
            run_id=self.run_id,
            commit_sha=self.commit_sha,
            policy_version=self.policy_version,
            routing_mode=self.mode,
            organisations=orgs,
            providers=providers,
            requests=rows[-500:],
            decisions=decisions[-500:],
            shares=list(shares.values()),
            errors=errors,
        )

    def close(self):
        for rt in [*self.local.values(), self.cloud]:
            if rt:
                rt.close()
