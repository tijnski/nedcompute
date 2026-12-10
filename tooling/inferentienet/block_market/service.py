"""Authenticated profile intake and a durable, fenced execution bridge."""

import hmac
import sqlite3
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from types import SimpleNamespace

from ..confidential_audit.vault import VaultError
from ..onchain_market.chain import clock_ms, transaction_profile, vote_profile
from ..onchain_market.demo import SYNTHETIC_MESSAGES
from ..onchain_market.market import accounting_units
from ..onchain_market.protocol import MarketRejected, canonical, digest, integer, read_json, require
from ..onchain_market.runtime import execute
from .allocation import HOLDING, choices
from .policy import MAX_BID, MAX_CREDITS, SERVICES, TARIFF, priority
from .state import (
    METER_RECEIPT,
    METERED,
    budget,
    dispatch_allowed,
    job_identity,
    meter_digest,
    metered,
    prompt_commitment,
    receipt_claim,
)

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def utc_ms(stamp):
    elapsed = datetime.fromisoformat(stamp.replace("Z", "+00:00")) - EPOCH
    return elapsed // timedelta(milliseconds=1)


@dataclass(frozen=True)
class Profile:
    actor: str
    classification: str
    task: str = "chat"
    max_bid: int = 4500
    max_spend: int = 200
    priorities: tuple[str, ...] = ("batch", "laag", "interactief", "automatic")
    # A chat profile of the public class may send its own bounded text. Every other
    # profile, and every other class, keeps the fixed corpus.
    free_text: bool = False
    # Classes this profile may declare per request (``X-Data-Class``) next to its own. The
    # declared class is part of the bid, and the allocation holds every site to it.
    classes: tuple[str, ...] = ()


class MarketService:
    def __init__(self, sequencer, gateways, runtime_state, vaults, profiles):
        self.seq, self.gateways, self.runtime_state = sequencer, gateways, runtime_state
        self.vaults, self.profiles = vaults, profiles
        self.world = self.seq.network.world
        self.audit = runtime_state.audit()
        self.stop = Event()
        self.seq.db.executescript("""
            CREATE TABLE IF NOT EXISTS requests (
                id TEXT PRIMARY KEY, actor TEXT, idem TEXT, fingerprint TEXT,
                body TEXT, bid TEXT, deadline INTEGER, dispatch TEXT, claimed INTEGER DEFAULT 0,
                settlement TEXT, result TEXT, failure TEXT, outcome BLOB, intake_ms INTEGER,
                UNIQUE (actor, idem)
            );
        """)
        if "intake_ms" not in {row[1] for row in self.seq.db.execute("PRAGMA table_info(requests)")}:
            self.seq.db.execute("ALTER TABLE requests ADD COLUMN intake_ms INTEGER")

    def __enter__(self):
        self.executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="market-execution")
        self.thread = Thread(target=self.run, name="market-dispatch")
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
        self.executor.shutdown()

    def authenticate(self, headers):
        secret = headers.get("Authorization", "")
        for key, profile in self.profiles.items():
            if hmac.compare_digest(secret.encode(), ("Bearer " + key).encode()):
                return profile
        raise MarketRejected("unauthorized")

    def parameters(self, profile, body, headers, now):
        for name in ("X-Origin-Org", "X-Target-Site", "X-Application-Profile"):
            require(not headers.get(name), "routing_override_forbidden")
        classification = headers.get("X-Data-Class", profile.classification)
        require(
            classification == profile.classification or classification in profile.classes,
            "classification_forbidden",
        )
        requested = priority(headers.get("X-Priority", headers.get("X-Tier", "interactief")))
        actor = self.seq.state["actors"].get(profile.actor)
        require(
            actor
            and requested in profile.priorities
            and (requested == "automatic" or requested in actor["tiers"]),
            "tier_forbidden",
        )
        require(
            not any(a in self.seq.state["revoked"] for a in self.lineage(self.seq.state, actor["account"])),
            "actor_revoked",
        )
        org = actor["org"]
        require(type(body) is dict, "invalid_body")
        # This demo accepts a fixed corpus even on the special-category path. Only a profile
        # that was given free text, in the public class, may send its own; the gateway's
        # parser below bounds it to plain text of at most 16 messages and 16,000 bytes.
        own_text = profile.free_text and (classification == "openbaar" or classification in profile.classes)
        require(own_text or body.get("messages") == SYNTHETIC_MESSAGES, "only_approved_synthetic_body")
        service = SERVICES["batch" if requested == "automatic" else requested]
        deadline = int(headers.get("X-Deadline-Ms", now + service.objective_ms))
        integer(deadline, now + 1, now + service.objective_ms)
        bid = integer(int(headers.get("X-Max-Unit-Bid", profile.max_bid)), 1, min(profile.max_bid, MAX_BID))
        spend = integer(
            int(headers.get("X-Max-Credits", profile.max_spend)), 1, min(profile.max_spend, MAX_CREDITS)
        )
        parsed = self.gateways[org].parse(body, {"X-Data-Class": classification, "X-Task": profile.task})
        model = body.get("model", "auto")
        require(
            type(model) is str and (model == "auto" or model in self.world.network.models),
            "incompatible_model",
        )
        # In a market with meters a bid commits to its request, so that a meter's receipt can
        # be held against what the employee asked. Without meters a bid is what it was.
        commitment = {"prompt": prompt_commitment(parsed[3])} if self.seq.state.get("meters") else {}
        return org, {
            **commitment,
            "class": classification,
            "priority": requested,
            "task": profile.task,
            "allowed_tiers": sorted(set(actor["tiers"]) & set(profile.priorities) & SERVICES.keys()),
            "model": model,
            "input": parsed[4],
            "output": parsed[5],
            "max_bid": bid,
            "max_spend": spend,
            "expires": deadline,
            "policy": self.seq.state["policy"],
        }

    def quote(self, profile, body, headers):
        from ..router import Request, resolve_model_class

        with self.seq.lock:
            now = clock_ms()
            org, args = self.parameters(profile, body, headers, now)
            model, _ = resolve_model_class(
                Request(org, "interactief", args["class"], args["task"], args["input"], args["output"]),
                self.world,
            )
            held = {}
            for job in self.seq.state["jobs"].values():
                if job["state"] in HOLDING:
                    held.setdefault(job["site"], []).append(job)
            job = {
                **args,
                "model": model,
                "model_pin": args["model"],
                "account": profile.actor,
                "org": org,
                "requested": args["priority"],
                "submitted_ms": now,
            }
            options = list(choices(self.seq.state, self.world, job, held, now))
            return {
                "estimated_credits": min(options)[2]["escrow"] if options else None,
                "tariff": TARIFF,
                "maximum_commitment": args["max_spend"],
                "classification": args["class"],
                "priority": args["priority"],
            }

    def submit(self, profile, body, headers):
        supplied = headers.get("Idempotency-Key", headers.get("X-Request-Id"))
        if supplied is not None:
            require(1 <= len(supplied) <= 128 and supplied.isascii(), "invalid_idempotency_key")
        idem = digest([profile.actor, supplied or uuid.uuid4().hex])
        fingerprint = digest(
            [
                body,
                {
                    key.lower(): headers[key]
                    for key in headers
                    if key.lower()
                    in {
                        "x-origin-org",
                        "x-target-site",
                        "x-application-profile",
                        "x-priority",
                        "x-tier",
                        "x-deadline-ms",
                        "x-max-unit-bid",
                        "x-max-credits",
                        "x-data-class",
                    }
                },
            ]
        )
        with self.seq.lock, self.seq.db:
            row = self.seq.db.execute(
                "SELECT id, fingerprint FROM requests WHERE actor=? AND idem=?", (profile.actor, idem)
            ).fetchone()
            if row:
                require(hmac.compare_digest(row[1], fingerprint), "idempotency_conflict")
                return row[0]
            now = clock_ms()
            org, payload = self.parameters(profile, body, headers, now)
            # Replay in-flight bids by this identity for contiguous logical IDs.
            transactions = [read_json(raw) for _, raw in self.seq.queued()]
            existing = [tx for tx in transactions if tx["actor"] == profile.actor and tx["kind"] == "bid"]
            logical = self.seq.state["logical_seq"].get(profile.actor, 0) + len(existing) + 1
            name = job_identity(profile.actor, logical)
            item = self.vaults[org].put(
                "market_request",
                canonical(body),
                group=name[:32],
                source_deadline=(payload["expires"] + 999) // 1000,
            )
            # A pre-certification rejection does not consume a consensus logical
            # sequence. Keep the externally returned ID separate in that case.
            handle = uuid.uuid4().hex
            bid = self.seq.enqueue(
                profile.actor,
                "bid",
                {
                    **payload,
                    "job": name,
                    "sequence": logical,
                    "submission": digest(handle),
                },
            )
            self.seq.db.execute(
                "INSERT INTO requests(id,actor,idem,fingerprint,body,bid,deadline,intake_ms)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (handle, profile.actor, idem, fingerprint, item.item_id, bid, payload["expires"], now),
            )
            return handle

    def request_rows(self):
        return list(
            self.seq.db.execute("""
            SELECT r.id, r.actor, r.body, r.dispatch, r.claimed, r.settlement, r.result,
                   b.tx, r.deadline
            FROM requests r JOIN outbox b ON b.id = r.bid
            WHERE b.status = 'certified' AND r.outcome IS NULL
            ORDER BY b.height, r.id
        """)
        )

    def run(self):
        maintenance = time.monotonic() + 30
        while not self.stop.wait(0.06):
            try:
                self.pump()
                if time.monotonic() >= maintenance:
                    self.maintain()
                    maintenance = time.monotonic() + 30
            except (OSError, sqlite3.Error, VaultError):
                with self.seq.changed:
                    self.seq.view["execution_bridge"] = "unavailable"
                    self.seq.changed.notify_all()
                return

    def maintain(self):
        for vault in self.vaults.values():
            vault.sweep(limit=100)
        with self.seq.lock, self.seq.db:
            if self.seq.view["status"] != "ready":
                return
            now = clock_ms()
            for site, offer in self.seq.state["offers"].items():
                if offer["status"] == "available" and offer["expires"] < now + 60_000:
                    actor = "provider-" + site
                    if not self.seq.db.execute(
                        "SELECT 1 FROM outbox WHERE actor=? AND status='queued'", (actor,)
                    ).fetchone():
                        self.seq.enqueue(
                            actor,
                            "offer",
                            {
                                **offer,
                                "version": offer["version"] + 1,
                                "start": now,
                                "expires": now + 3_600_000,
                            },
                        )

    def pump(self):
        with self.seq.lock, self.seq.db:
            state = self.seq.state
            for (
                handle,
                actor,
                body,
                dispatch,
                claimed,
                settlement,
                result,
                raw,
                deadline,
            ) in self.request_rows():
                name = read_json(raw)["payload"]["job"]
                job = state["jobs"].get(name)
                if job is None:
                    continue
                status = job["state"]
                if status in {"SETTLED", "CANCELLED", "EXPIRED", "REFUNDED"}:
                    self.seq.db.execute("UPDATE requests SET outcome=? WHERE id=?", (canonical(job), handle))
                elif status == "RESERVED" and (
                    not dispatch or self.seq.status(dispatch)[0] == "invalid_nonce"
                ):
                    if self.seq.view["status"] == "ready" and clock_ms() < deadline:
                        tag = self.seq.enqueue(actor, "dispatch", {"job": name})
                        self.seq.db.execute("UPDATE requests SET dispatch=? WHERE id=?", (tag, handle))
                elif status == "DISPATCHED" and not claimed and self.seq.view["status"] == "ready":
                    # Durable fence before the worker gets the prompt. Recovery
                    # never repeats a claimed execution after a possible crash.
                    self.seq.db.execute("UPDATE requests SET claimed=1 WHERE id=?", (handle,))
                    self.seq.db.commit()
                    self.executor.submit(self.execute_job, handle, job, body, actor)
                elif status in {"DISPATCHED", "UNKNOWN", "DISPUTED"} and result:
                    result_status, _ = self.seq.status(settlement)
                    if result_status in {
                        None,
                        "invalid_nonce",
                        "invalid_receipt_binding",
                        "invalid_protocol_input",
                    }:
                        self.resubmit_receipt(handle, job, result)

    def execute_job(self, handle, job, body, actor):
        org = job["org"]
        try:
            with self.seq.lock:
                snapshot = self.seq.state
                current = snapshot["jobs"].get(job["job"])
                require(current and current["state"] == "DISPATCHED", "dispatch_not_authorized")
                require(self.seq.view["status"] == "ready", "certified_state_stale")
                dispatch_allowed(snapshot, self.world, current, clock_ms())
                account = current["account"]
                require(
                    not any(a in snapshot["revoked"] for a in self.lineage(snapshot, account)),
                    "actor_revoked",
                )
            request = read_json(self.vaults[org].get(body, purpose="market_execution"))
            tier = SERVICES[job["tier"]].runtime_tier
            token = self.runtime_state.workload_token(org, job["class"], critical=tier == "kritiek")
            # Use a deterministic runtime UUID while the signed market claim
            # stays bound to the full 256-bit chain job ID.
            runtime_id = str(uuid.UUID(hex=job["job"][:32]))
            mapped = {**current, "tier": tier}
            runtime_snapshot = {**snapshot, "jobs": {**snapshot["jobs"], job["job"]: mapped}}
            usage, response = execute(
                SimpleNamespace(state=lambda: runtime_snapshot, genesis=self.seq.network.genesis),
                self.gateways[org],
                self.audit,
                token,
                job["job"],
                request,
                runtime_ref=runtime_id,
            )
            usage = self.measured(job, usage, response)
            site = self.world.network.sites[job["site"]]
            receiver = self.gateways[site.owner].local[site.id]
            with receiver.cv:
                observation = receiver.attempts[runtime_id]
                usage.update(
                    admitted_ms=utc_ms(observation.reserved_at),
                    started_ms=utc_ms(observation.started_at),
                    completed_ms=utc_ms(observation.finished_at),
                    receipt_observed_ms=clock_ms(),
                )
            item = self.vaults[org].put(
                "market_result",
                canonical({"usage": usage, "completion": response}),
                group=job["job"][:32],
                retention_s=86_400,
            )
            with self.seq.lock, self.seq.db:
                self.seq.db.execute("UPDATE requests SET result=? WHERE id=?", (item.item_id, handle))
                self.submit_receipt(handle, job, usage)
        except (ValueError, StopIteration, KeyError, TypeError, OSError, sqlite3.Error):
            with self.seq.lock, self.seq.db:
                self.seq.db.execute(
                    "UPDATE requests SET failure='execution_unconfirmed' WHERE id=?", (handle,)
                )
                try:
                    self.seq.enqueue(actor, "dispute", {"job": job["job"]})
                except MarketRejected:
                    # Deadline transition preserves the same liability even if
                    # the outbox is full or the employee has been revoked.
                    pass

    def measured(self, job, usage, response):
        """The meter's count in the place of the estimate, when an enrolled meter signed for this job.

        Without such a receipt, or when its count does not fit the work this job reserved,
        the estimate stands: the job is settled either way, and its receipt says which.
        """
        measurements = response.get("measurements")
        wire = measurements.get(METER_RECEIPT) if type(measurements) is dict else None
        if type(wire) is not str:
            return usage
        try:
            with self.seq.lock:
                state = self.seq.state
                current = state["jobs"][job["job"]]
                inputs, outputs = metered(state, self.seq.chain, current, wire, clock_ms())
                units = accounting_units(self.world.network.models[current["model_id"]], inputs, outputs)
                integer(units, 1, current["work"])
        except (ValueError, KeyError):
            return usage
        return {
            **usage,
            "units": units,
            "input_tokens": inputs,
            "output_tokens": outputs,
            "source": METERED,
            "meter": meter_digest(wire),
            "meter_wire": wire,
        }

    @staticmethod
    def lineage(state, account):
        while account:
            yield account
            account = state["accounts"][account]["parent"]

    def submit_receipt(self, handle, job, usage):
        site = self.world.network.sites[job["site"]]
        now = int(time.time())
        wire = self.gateways[site.owner].signer.sign(
            kind="inference_receipt",
            audience="market/" + self.seq.chain,
            message_id=job["job"],
            sequence=0,
            issued_at=now,
            expires_at=now + 90,
            # The provider signs for the usage and for the digest of its meter's receipt.
            payload=receipt_claim(job, {key: value for key, value in usage.items() if key != "meter_wire"}),
        )
        tag = self.seq.enqueue("provider-" + site.id, "settle", {**usage, "wire": wire.decode("ascii")})
        self.seq.db.execute("UPDATE requests SET settlement=? WHERE id=?", (tag, handle))

    def resubmit_receipt(self, handle, job, item):
        try:
            result = read_json(self.vaults[job["org"]].get(item, purpose="market_reconcile"))
        except ValueError:
            return
        self.submit_receipt(handle, job, result["usage"])

    def status(self, profile, handle, *, completion=False):
        with self.seq.lock:
            row = self.seq.db.execute(
                """
                SELECT b.status, b.tx, r.result, r.outcome, r.failure, s.height, r.intake_ms, s.id, s.status
                FROM requests r JOIN outbox b ON b.id=r.bid LEFT JOIN outbox s ON s.id=r.settlement
                WHERE r.id=? AND r.actor=?
            """,
                (handle, profile.actor),
            ).fetchone()
            require(row, "job_not_found")
            bid_status, raw, result, archived, failure, receipt_height, intake_ms = row[:7]
            settlement_id, settlement_status = row[7:]
            name = read_json(raw)["payload"]["job"]
            job = read_json(archived) if archived else self.seq.state["jobs"].get(name)
            if job is None or bid_status != "certified":
                return {
                    "id": handle,
                    "state": "SUBMITTED" if bid_status == "queued" else "REJECTED",
                    "reason": bid_status,
                    "priority": read_json(raw)["payload"]["priority"],
                }
            view = {
                key: job[key]
                for key in (
                    "requested",
                    "tier",
                    "effective_reason",
                    "state",
                    "reason",
                    "submitted_ms",
                    "allocated_ms",
                    "allocation_height",
                    "dispatched_ms",
                    "estimated_completion_ms",
                    "terminal_ms",
                    "escrow",
                    "pending_hold",
                    "expires",
                    "cost",
                    "refund",
                    "site",
                    "model_id",
                )
                if key in job
            }
            view.update(
                id=handle, job_id=name, classification=job["class"], failure=failure, intake_ms=intake_ms
            )
            if result and job["state"] in {"DISPATCHED", "UNKNOWN", "DISPUTED"}:
                view["execution_stage"] = "completed_waiting_for_receipt"
            if job["state"] == "SETTLED":
                view.update(
                    receipt=job["receipt"]["native_receipt"],
                    receipt_height=receipt_height,
                    settlement_tx_id=settlement_id if settlement_status == "certified" else None,
                    admitted_ms=job["receipt"]["admitted_ms"],
                    started_ms=job["receipt"]["started_ms"],
                    completed_ms=job["receipt"]["completed_ms"],
                    receipt_observed_ms=job["receipt"]["receipt_observed_ms"],
                    first_token_ms=None,
                    audit="native_hybrid_receipt_registered",
                    # How the charged usage was established: the estimate or a meter's count.
                    usage={
                        key: job["receipt"][key]
                        for key in ("source", "input_tokens", "output_tokens", "units", "meter")
                        if key in job["receipt"]
                    },
                )
                if completion and result:
                    try:
                        view["completion"] = read_json(
                            self.vaults[job["org"]].get(result, purpose="market_completion")
                        )["completion"]
                    except ValueError:
                        view["result_status"] = "retention_expired_or_unavailable"
            return view

    def summary(self, profile):
        with self.seq.lock:
            state = self.seq.state
            head = {
                **self.seq.view,
                "vote_profile": vote_profile(self.seq.network.genesis),
                "transaction_profile": transaction_profile(self.seq.network.genesis),
            }
            if head.get("as_of_ms") and clock_ms() - head["as_of_ms"] > max(1500, self.seq.interval_ms * 3):
                head["status"] = "stale"
            jobs = list(state["jobs"].values())
            states = Counter(job["state"] for job in jobs)
            actor = state["actors"][profile.actor]
            account = budget(state, actor["account"], state["time_ms"])
            recent = [
                {"id": name, "state": tx_status, "height": height, "kind": read_json(raw)["kind"]}
                for name, tx_status, height, raw in self.seq.db.execute("""
                    SELECT id,status,height,tx FROM outbox WHERE status='certified'
                    ORDER BY height DESC,id LIMIT 12
                """)
            ]
            return {
                "block": head,
                "clearing": state["last_clearing"],
                "pending": states["PENDING"],
                "reservations": sum(states[k] for k in HOLDING),
                "reserved_credits": sum(job["escrow"] for job in jobs if job["state"] in HOLDING),
                "totals": state["totals"],
                "account": account,
                "transactions": recent,
                "providers": [
                    {
                        "site": site,
                        "capacity": offer["capacity"],
                        "status": offer["status"]
                        if offer["start"] <= state["time_ms"] < offer["expires"]
                        else "stale",
                        "measurement_source": offer["measurement_source"],
                        "reserved": sum(
                            job["work"] for job in jobs if job.get("site") == site and job["state"] in HOLDING
                        ),
                    }
                    for site, offer in sorted(state["offers"].items())
                ],
                "classification": profile.classification,
                "priorities": list(profile.priorities),
            }
