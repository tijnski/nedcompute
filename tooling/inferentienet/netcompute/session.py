"""One live session that joins the three profiles into a single job path.

A synthetic request submitted here travels through the existing parts, unchanged:

* an **open** class (``openbaar``, ``intern``) is reserved on the compute-market ledger,
  dispatched through the secure gateways, receipted with a hybrid signature and settled
  per job on that ledger;
* a **sealed** class (``vertrouwelijk``, ``bijzonder``) never becomes a per-job
  transaction: the gateway routes it under its own policy;
* every attempt of either kind is registered in the confidential audit, proven in a
  zero-knowledge batch and finalized on the audit ledger.

The session records, for the person who submitted the job, which step happened when and
where it is anchored. That timeline is local to this process. What the ledgers hold is
exactly what ``explorer()`` returns, so the difference between the two views is the
privacy boundary made visible.

Everything is synthetic: mock inference, a fixed prompt, fictional credits, a development
trusted setup, and every process on one host.
"""

from __future__ import annotations

import base64
import hashlib
import os
import queue
import re
import secrets
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack
from datetime import UTC, datetime

from ..confidential_audit import deploy, prover, records
from ..confidential_audit import fieldhash as fh
from ..confidential_audit.journal import FINAL
from ..confidential_audit.profile import MAX_RETENTION_S, SEALED_CLASSES, base_price
from ..httpjson import request_json
from ..model import load_world
from ..onchain_market import demo as market_demo
from ..onchain_market.chain import (
    QUORUM,
    Network,
    clock_ms,
    hybrid_transactions,
    hybrid_votes,
    transaction_profile,
    vote_profile,
)
from ..onchain_market.protocol import MarketRejected, canonical, digest
from ..onchain_market.runtime import execute, seal_settlement
from ..secure_runtime.cluster import ClusterState, cluster

SCHEMA = "netcompute-live/v1"
STEPS = (
    "intake",
    "routing",
    "reservation",
    "execution",
    "receipt",
    "settlement",
    "registration",
    "proof",
    "finalized",
)
TIERS = ("interactief", "batch")
TASKS = ("chat", "samenvatten", "classificeren", "analyse")
CAPACITY = {"min-rc1": 10_000, "uvo-rc1": 12_000, "prov-dc1": 8_000, "gem-shared": 4_000}
MAX_QUEUE = 8
REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")
MAX_JOBS = 500
BLOCKS = 30
PROMPT_NOTE = f"{len(market_demo.MESSAGE)} tekens; de tekst staat op de server en wordt hier niet getoond."
AUDIT_DEADLINE_S = 120
REPLICA_WAIT_S = 5
# The market ledger keeps every job in its canonical state, which is capped at 64 KiB.
MARKET_STATE_BUDGET = 63_000
MARKET_FIELDS = (
    "job",
    "class",
    "tier",
    "task",
    "input",
    "output",
    "max_price",
    "site",
    "capacity",
    "price",
    "units",
    "input_tokens",
    "output_tokens",
    "source",
    "native_receipt",
    "attempt",
    "id",
    "limit",
    "proposal",
    "action",
    "subject",
)
AUDIT_FIELDS = (
    "stream",
    "epoch",
    "revision",
    "root",
    "policy",
    "verification",
    "circuit",
    "gap",
    "new_acc",
    "batch_commitment",
    "proposal",
    "action",
    "subject",
    "digest",
    "size",
)


def text(value):
    return value if type(value) is str else str(value)


class Job:
    """The submitter's local timeline of one job. Never written to a ledger."""

    def __init__(self, handle, request, path):
        self.handle, self.path = handle, path
        self.organisation, self.classification = request["organisation"], request["class"]
        self.tier, self.task = request["tier"], request["task"]
        self.state = "running"
        self.submitted_ms = self.updated_ms = clock_ms()
        self.steps = {
            name: {"id": name, "status": "pending", "at_ms": None, "facts": {}, "ledger": None}
            for name in STEPS
        }
        self.attempt = self.market = self.seq = self.proved_at = None
        self.refused = False
        self.deadline = time.monotonic() + AUDIT_DEADLINE_S
        self.lock = threading.Lock()

    def step(self, name, status, facts=None, ledger=None):
        with self.lock:
            entry = self.steps[name]
            entry["status"] = status
            entry["at_ms"] = self.updated_ms = clock_ms()
            entry["facts"].update(
                {key: text(value) for key, value in (facts or {}).items() if value is not None}
            )
            if ledger is not None:
                entry["ledger"] = ledger

    def note(self, name, facts):
        """Add facts to a step without changing its status or time."""
        with self.lock:
            self.steps[name]["facts"].update(
                {key: text(value) for key, value in facts.items() if value is not None}
            )

    def skip(self, name, reason=None):
        with self.lock:
            self.steps[name]["status"] = "skipped"
            if reason:
                self.steps[name]["facts"]["skipped_reason"] = reason

    def rest(self, status, after):
        """Mark every step after ``after`` that is still pending."""
        with self.lock:
            for name in STEPS[STEPS.index(after) + 1 :]:
                if self.steps[name]["status"] == "pending":
                    self.steps[name]["status"] = status

    def stop(self, name, status, reason, state, ledger=None, **facts):
        """End the job at one step: that step fails or is refused, later steps are skipped."""
        self.step(name, status, {**facts, "reason": reason}, ledger)
        self.rest("skipped", name)
        self.finish(state)

    def current(self):
        with self.lock:
            return next((n for n in STEPS if self.steps[n]["status"] in ("pending", "active")), STEPS[-1])

    def finish(self, state):
        with self.lock:
            self.state, self.updated_ms = state, clock_ms()

    def summary(self):
        return {
            "handle": self.handle,
            "organisation": self.organisation,
            "class": self.classification,
            "tier": self.tier,
            "task": self.task,
            "path": self.path,
            "state": self.state,
            "submitted_ms": self.submitted_ms,
        }

    def view(self):
        with self.lock:
            return {
                **self.summary(),
                "updated_ms": self.updated_ms,
                "steps": [{**self.steps[name], "facts": dict(self.steps[name]["facts"])} for name in STEPS],
            }


class LiveSession:
    """Four gateways, two ledgers with four validators each, one prover, one job queue."""

    def __init__(self, directory, binary, artifact_dir, *, curve="bls12-381", rows=64, log=None, cloud=None):
        """``cloud`` configures the EU cloud provider of the gateways, or leaves it out.

        It names the operator's private provider file (``config``: fixed budgets and the
        verified commercial assurances), the provider's API key (``key``) and a private
        directory for the budget journal (``state``). Without it, or when the provider
        cannot be set up, the gateways run exactly as before, without a cloud provider.
        """
        self.directory, self.binary, self.artifact_dir = directory, binary, artifact_dir
        self.curve, self.rows, self.log = curve, rows, log or (lambda message: None)
        self.cloud_options, self.cloud = cloud, None
        self.stack = ExitStack()
        self.stop = threading.Event()
        self.lock = threading.RLock()  # jobs and indexes
        self.market_lock = threading.RLock()  # the market sequencer connection
        self.queue = queue.Queue(maxsize=MAX_QUEUE)
        self.jobs, self.order, self.watching = {}, [], []
        # Mirrors of both ledgers, refreshed by the scheduler. Request handlers read only these.
        self.blocks = {"market": deque(maxlen=BLOCKS), "audit": deque(maxlen=BLOCKS)}
        self.seen = {"market": 0, "audit": 0}
        self.batches = {}  # (organisation, epoch) -> (audit height, proof bytes)
        self.credits, self.streams, self.min_cohort = {"issued": 0, "balances": {}}, [], 0
        self.offers_until = 0
        self.threads = []

    # --- lifecycle -----------------------------------------------------------------
    def __enter__(self):
        try:
            self._start()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_):
        self.close()

    def _start(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.world = load_world()
        self.organisations = list(self.world.network.organisations)
        self.log(f"Preparing circuit {self.curve} n={self.rows} (development setup, not a ceremony) ...")
        self.manifest = deploy.artifacts(self.binary, self.artifact_dir, self.curve, self.rows)
        # Validators verify proofs with the same pinned binary.
        os.environ[prover.BINARY_ENV] = str(self.binary)
        self.runtime_state = ClusterState.provision(self.directory / "runtime")
        receipt_keys = {org: self.runtime_state.identity(org)[0].public_key for org in self.organisations}
        # Sealed classes are refused by the market ledger itself, not only by this session.
        market_genesis, self.market_keys, market_validators = market_demo.provision(
            self.world, None, receipt_keys, sealed_classes=SEALED_CLASSES
        )
        # The audit ledger also commits to one encrypted, expiring replica per finalized interval,
        # which the validators hold as a sidecar.
        audit_genesis, audit_keys, audit_validators, signers = deploy.provision(
            self.world, [self.manifest], curve=self.curve, blob_ledger=deploy.blob_ledger(self.manifest)
        )
        # Every validator vote and every transaction on both ledgers carries an Ed25519 and an
        # ML-DSA-65 signature. Neither ledger accepts a classical one.
        market_genesis, self.market_keys = hybrid_transactions(market_genesis, self.market_keys)
        market_genesis, market_validators = hybrid_votes(market_genesis, market_validators)
        audit_genesis, audit_keys = hybrid_transactions(audit_genesis, audit_keys)
        audit_genesis, audit_validators = hybrid_votes(audit_genesis, audit_validators)
        for name in ("market", "audit-chain"):
            (self.directory / name).mkdir(mode=0o700)
        self.market = self.stack.enter_context(
            Network(self.directory / "market", self.world, market_genesis, market_validators)
        )
        self.audit_chain = self.stack.enter_context(
            Network(self.directory / "audit-chain", self.world, audit_genesis, audit_validators)
        )
        self.urls, self.runtime = self._gateways()
        self.worker = self.stack.enter_context(prover.Worker(self.binary, self.artifact_dir))
        self.worker.call("load", circuit=self.manifest["circuit_id"], timeout_s=600)
        self.audits = deploy.install(
            self.runtime_state,
            self.world,
            self.directory / "audit",
            self.audit_chain,
            audit_keys,
            signers,
            self.worker,
            self.manifest,
            max_batch_delay_s=1,
        )
        self.audit_client = next(iter(self.audits.values())).pipeline.ledger
        self.runtime_audit = self.runtime_state.audit()
        self.operator = market_demo.Operator(self.market, self.market_keys)
        self.employees = {}
        for org in self.organisations:
            budget = market_genesis["allocations"][org]
            tiers = list(TIERS)
            self.operator.enroll(f"admin-{org}", f"dept-{org}", budget // 2, tiers)
            self.operator.enroll(f"dept-{org}", f"team-{org}", budget // 4, tiers)
            self.operator.enroll(f"team-{org}", f"worker-{org}", budget // 8, tiers)
            self.employees[org] = f"worker-{org}"
        self._offers()
        self._mirror(wait=True)
        for target in (self._schedule, self._work):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self.threads.append(thread)
        self.log("Live session ready.")

    def _gateways(self):
        """The four gateways, with the EU cloud provider when it is configured and can be set up.

        Each start claims a new allocation of the fixed budgets in the operator's file: the
        runtime refuses to reuse one, so that an old liability is never spent twice. The key
        is in this process's environment only while the gateways read it. Whatever goes
        wrong, the gateways still start, without the provider, and the log says why.
        """
        options = self.cloud_options
        if options is not None:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            allocation = f"nedcompute-{stamp}-{secrets.token_hex(2)}"
            environment = {
                "GREENPT_API_KEY": options["key"],
                "ONEGOV_BUDGET_STATE_DIR": str(options["state"]),
                "ONEGOV_ALLOCATION_ID": allocation,
            }
            os.environ.update(environment)
            try:
                gateways = self.stack.enter_context(
                    cluster(
                        self.world,
                        self.runtime_state,
                        execution_mode="live",
                        provider_config=options["config"],
                    )
                )
                model = next(gateway.live.model_id for gateway in gateways[1].values() if gateway.live)
                self.cloud = {"allocation": allocation, "model": model}
                self.log(f"EU cloud provider configured: {model}, allocation {allocation}.")
                return gateways
            except (ValueError, OSError, KeyError, TypeError) as error:
                reason = str(error) if isinstance(error, ValueError) else type(error).__name__
                self.log(f"EU cloud provider not configured ({reason[:96]}); the gateways run without it.")
            finally:
                for name in environment:
                    os.environ.pop(name, None)
        return self.stack.enter_context(cluster(self.world, self.runtime_state))

    def cloud_check(self, organisation="gemeenten"):
        """Send the one fixed synthetic question to the EU cloud provider through a gateway.

        The request is the only one the provider adapter permits, is never repeated, and its
        outcome is read from the gateway's own record of the attempt. Returns counts and
        timing, never the question or the answer.
        """
        from ..providers.backends import DEMO_MESSAGES

        gateway = self.runtime[organisation]
        request, attempt = str(uuid.uuid4()), str(uuid.uuid4())
        try:
            request_json(
                self.urls[organisation] + "/v1/chat/completions",
                {"model": gateway.live.model_id, "messages": DEMO_MESSAGES, "max_tokens": 64},
                {
                    "Authorization": "Bearer " + self.runtime_state.workload_token(organisation, "openbaar"),
                    "X-Data-Class": "openbaar",
                    "X-Demo-Profile": "greenpt-public",
                    "X-Request-Id": request,
                    "X-Attempt-Id": attempt,
                },
                timeout=40,
            )
        except (OSError, ValueError):
            pass  # never sent again; the gateway's record of the attempt decides
        with gateway.cloud.cv:
            record = gateway.cloud.attempts.get(attempt)
            result = record.result if record else None
        self._checkpoint()
        if result is None:
            return {"state": "not_dispatched"}
        return {
            "state": result.state,
            "reason": result.reason_code,
            "http_status": result.http_status,
            "model": gateway.live.model_id,
            "input_tokens": result.input_tokens_actual,
            "output_tokens": result.output_tokens_actual,
            "usage_source": result.usage_source,
            "elapsed_ms": round(result.elapsed_s * 1000),
        }

    def _checkpoint(self):
        """Have the four audit nodes attest the runtime's receipt log up to this receipt.

        Each node replicates the log, verifies every receipt in it and signs the log root
        with its hybrid key (Ed25519 and ML-DSA-65); three matching votes make a checkpoint.
        The runtime's snapshot then counts the receipt as covered. A checkpoint that cannot
        be taken does not fail the job: the snapshot keeps saying that the receipt waits.
        """
        try:
            if not self.runtime_audit.primary.entries():
                return  # a refused job leaves no receipt: nothing to attest yet
            self.runtime_audit.checkpoint()
        except Exception:  # noqa: BLE001 - the job is done; the open attestation stays visible
            self.log("runtime checkpoint not taken; the receipt stays reported as awaiting attestation")

    def close(self):
        self.stop.set()
        for thread in self.threads:
            thread.join(timeout=30)
        self.threads = []
        self.stack.close()

    # --- background loops ------------------------------------------------------------
    def _schedule(self):
        """Drive every organisation's audit pipeline and follow the jobs that wait for a proof."""
        rounds = 0
        while not self.stop.is_set():
            for task in (self._tick, self._mirror, self._follow):
                try:
                    task()
                except Exception:  # noqa: BLE001, S112 - the scheduler must outlive one bad pass
                    continue
            rounds += 1
            if rounds % 8 == 0:
                for audit in self.audits.values():
                    try:
                        audit.pipeline.disclose()
                    except Exception:  # noqa: BLE001, S112 - a refused disclosure is retried later
                        continue
            self.stop.wait(0.2)

    def _tick(self):
        for audit in self.audits.values():
            audit.pipeline.tick()

    def _work(self):
        while not self.stop.is_set():
            try:
                job = self.queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._run(job)
            except Exception as error:  # noqa: BLE001 - report as a failed step, never as a trace
                code = (
                    str(error)
                    if isinstance(error, ValueError) and REASON.fullmatch(str(error))
                    else "internal_error"
                )
                job.stop(job.current(), "failed", code, "failed")
            # Whichever path the job took, its receipt is in the runtime's log by now.
            self._checkpoint()

    def _mirror(self, wait=False):
        """Copy new certified blocks of both ledgers and the public figures derived from them."""
        # Market: skipped while a job holds the sequencer, picked up on the next pass.
        if self.market_lock.acquire(blocking=wait):
            try:
                node = next(iter(self.market.nodes))
                records = self.market.call(node, "history", self.seen["market"])
                state = self.market.state() if records or not self.credits["balances"] else None
            finally:
                self.market_lock.release()
            self._append("market", records, MARKET_FIELDS)
            if state is not None:
                with self.lock:
                    self.credits = {
                        "issued": state["issued"],
                        "balances": {org: state["balances"][org] for org in self.organisations},
                    }
        with self.audit_client.lock:
            node = next(iter(self.audit_chain.nodes))
            records = self.audit_chain.call(node, "history", self.seen["audit"])
            state = self.audit_client.state() if records or not self.streams else None
        for record in records:
            for tx in record["block"]["transactions"]:
                if tx["kind"] == "batch":
                    key = (tx["payload"]["stream"], tx["payload"]["epoch"])
                    self.batches[key] = (
                        record["block"]["header"]["height"],
                        len(base64.b64decode(tx["payload"]["proof"])),
                    )
        self._append("audit", records, AUDIT_FIELDS)
        if state is not None:
            streams = []
            for org in self.organisations:
                stream = state["streams"][org]
                disclosure = stream["disclosure"]
                streams.append(
                    {
                        "organisation": org,
                        "epochs_finalized": stream["epoch"],
                        "incomplete_intervals": stream["incomplete"],
                        "proof_status": "pending"
                        if stream["source"] is not None
                        else "verified"
                        if stream["epoch"]
                        else "none",
                        "disclosed_attempts": disclosure["totals"][fh.T["attempts"]] if disclosure else None,
                        "replicated_intervals": stream.get("blobs"),
                    }
                )
            with self.lock:
                self.streams, self.min_cohort = streams, state["min_cohort"]

    def _append(self, name, records, allowed):
        views = [block_view(record, allowed) for record in records]
        with self.lock:
            self.blocks[name].extend(views)
            if views:
                self.seen[name] = views[-1]["height"]

    # --- market helpers -------------------------------------------------------------
    def _market(self, actor, kind, payload):
        with self.market_lock:
            record = self.market.finalize([self.operator.sign(actor, kind, payload)])
        return record["block"]["header"]["height"]

    def _offers(self):
        """Publish capacity offers for the government sites at the audit tariff's prices.

        Using one price list means the charge proven by the audit equals the cost settled on
        the market for the same job.
        """
        with self.market_lock:
            start = clock_ms()
            for site, capacity in CAPACITY.items():
                price = base_price(self.world.network.sites[site])
                try:
                    self._market(
                        f"provider-{site}",
                        "offer",
                        {
                            "site": site,
                            "capacity": capacity,
                            "price": price,
                            "start": start,
                            "expires": start + 300_000,
                        },
                    )
                except MarketRejected:
                    # A site with a reservation still open keeps its current offer until that ends.
                    continue
            self.offers_until = start + 300_000

    def _market_full(self):
        return len(canonical(self.market.state())) > MARKET_STATE_BUDGET

    # --- one job ---------------------------------------------------------------------
    def submit(self, request):
        """Queue one synthetic job. Returns an HTTP status and a body."""
        options = self.options()
        if (
            type(request) is not dict
            or set(request) != {"organisation", "class", "tier", "task"}
            or request["organisation"] not in options["organisations"]
            or request["class"] not in fh.CLASSES
            or request["tier"] not in TIERS
            or request["task"] not in TASKS
        ):
            return 400, {"error": {"code": "invalid_request"}}
        if self.stop.is_set():
            return 503, {"error": {"code": "not_accepting"}}
        with self.lock:
            if len(self.order) >= MAX_JOBS:
                return 503, {"error": {"code": "not_accepting"}}
            handle = f"j-{len(self.order) + 1:04d}"
            path = "audit_only" if request["class"] in SEALED_CLASSES else "market"
            job = Job(handle, request, path)
            try:
                self.queue.put_nowait(job)
            except queue.Full:
                return 429, {"error": {"code": "queue_full"}}
            self.jobs[handle] = job
            self.order.append(handle)
        return 202, {"handle": handle}

    def _run(self, job):
        estimate = len(market_demo.MESSAGE.encode()) // 4
        job.step(
            "intake", "done", {"input_tokens_estimate": estimate, "max_output_tokens": market_demo.OUTPUT}
        )
        if job.path == "market":
            self._run_market(job)
        else:
            self._run_sealed(job)

    def _run_market(self, job):
        org, reference = job.organisation, str(uuid.uuid4())
        body = {"model": "auto", "messages": market_demo.SYNTHETIC_MESSAGES, "max_tokens": market_demo.OUTPUT}
        basis = {"route_basis": "market_offers"}
        with self.market_lock:
            job.step("routing", "active")
            if self._market_full():
                # This ledger profile keeps every job in its state; a fresh session starts a new ledger.
                return job.stop("routing", "refused", "market_ledger_capacity_reached", "refused", **basis)
            if clock_ms() > self.offers_until - 60_000:
                self._offers()
            try:
                height = self._market(
                    self.employees[org],
                    "bid",
                    {
                        "job": reference,
                        "class": job.classification,
                        "tier": job.tier,
                        "task": job.task,
                        "input": len(market_demo.MESSAGE.encode()) // 4,
                        "output": market_demo.OUTPUT,
                        "max_price": 100,
                        "policy": self.market.state()["policy"],
                        "expires": clock_ms() + 45_000,
                    },
                )
            except MarketRejected as error:
                return job.stop("routing", "refused", reason(error), "refused", **basis)
            anchor = {"chain": "market", "height": height, "kind": "bid"}
            placed = self.market.state()["jobs"][reference]
            basis["eligible"] = ", ".join(placed.get("eligible", []))
            if placed["state"] != "RESERVED":
                # Rejected or deferred by the market rules. The bid itself is on the ledger.
                return job.stop(
                    "routing", "refused", placed.get("reason", "not_reserved"), "refused", anchor, **basis
                )
            site = self.world.network.sites[placed["site"]]
            job.step(
                "routing",
                "done",
                {
                    **basis,
                    "destination": site.id,
                    "relation": placed["reason"],
                    "model": placed["model_id"],
                    "estimated_delay_ms": placed.get("estimated_delay_ms"),
                },
            )
            job.step(
                "reservation",
                "done",
                {
                    "reference": reference,
                    "escrow_credits": placed["escrow"],
                    "unit_price": placed["unit_price"],
                },
                anchor,
            )
            job.step("execution", "active")
            self._market(self.employees[org], "dispatch", {"job": reference})
            token = self.runtime_state.workload_token(org, job.classification)
            job.attempt = reference
            usage, _ = execute(self.market, self.runtime[org], self.runtime_audit, token, reference, body)
            job.step(
                "execution",
                "done",
                {
                    "execution_mode": "mock",
                    "measurement_source": usage["source"],
                    "input_tokens": usage["input_tokens"],
                    "output_tokens": usage["output_tokens"],
                    "units_milli_rwu": usage["units"],
                },
            )
            # ``execute`` checked the native receipt against the runtime's signed ledger.
            job.step("receipt", "done", {"receipt_profile": "ed25519+mldsa65", "receipt_verified": "true"})
            settlement = seal_settlement(self.market.genesis, self.runtime[site.owner], placed, usage)
            height = self._market(f"provider-{site.id}", "settle", settlement)
            settled = self.market.state()["jobs"][reference]
            job.market = {"cost": settled["cost"], "native_receipt": usage["native_receipt"]}
            job.step(
                "settlement",
                "done",
                {
                    "cost_credits": settled["cost"],
                    "refund_credits": settled["escrow"] - settled["cost"],
                    "provider": site.id,
                },
                {"chain": "market", "height": height, "kind": "settle"},
            )
        with self.lock:
            self.watching.append(job)

    def _run_sealed(self, job):
        org, attempt = job.organisation, str(uuid.uuid4())
        job.step("routing", "active")
        headers = {
            "Authorization": "Bearer " + self.runtime_state.workload_token(org, job.classification),
            "X-Data-Class": job.classification,
            "X-Tier": job.tier,
            "X-Task": job.task,
            "X-Request-Id": str(uuid.uuid4()),
            "X-Attempt-Id": attempt,
        }
        body = {"model": "auto", "messages": market_demo.SYNTHETIC_MESSAGES, "max_tokens": market_demo.OUTPUT}
        status, response, _ = request_json(self.urls[org] + "/v1/chat/completions", body, headers, timeout=60)
        response = response if type(response) is dict else {}
        job.attempt = attempt
        basis = {"route_basis": "gateway_policy"}
        if status == 200 and response.get("state") == "completed":
            routing = response.get("routing") or {}
            site = self.world.network.sites.get(routing.get("site"))
            job.step(
                "routing",
                "done",
                {
                    **basis,
                    "destination": routing.get("site"),
                    "model": routing.get("model"),
                    "relation": self.world.network.relation(org, site) if site else None,
                },
            )
            job.skip("reservation", "sealed_class_no_per_job_transaction")
            job.step("execution", "done", {"execution_mode": response.get("execution_mode")})
            job.skip("settlement", "confidential_settlement_unavailable")
        else:
            code = response.get("reason_code")
            job.step(
                "routing", "refused", {**basis, "reason": code if type(code) is str else "outcome_unknown"}
            )
            job.skip("reservation", "sealed_class_no_per_job_transaction")
            for name in ("execution", "receipt", "settlement"):
                job.skip(name)
            job.refused = True
        # A refused attempt is still an attempt: it is registered and proven like any other.
        with self.lock:
            self.watching.append(job)

    # --- following the audit ---------------------------------------------------------
    def _follow(self):
        with self.lock:
            watching = list(self.watching)
        for job in watching:
            if self._follow_one(job):
                with self.lock:
                    self.watching.remove(job)

    def _follow_one(self, job):
        """Advance one job along registration, proof and finalization. True when it is finished."""
        audit = self.audits[job.organisation]
        late = time.monotonic() > job.deadline
        if job.seq is None:
            events = [
                event for event in audit.service.detail(job.attempt) if event["record"]["kind"] == "attempt"
            ]
            if not events:
                if late:
                    job.stop("registration", "failed", "audit_registration_timeout", "failed")
                return late
            event = events[0]
            record = event["record"]
            facts = {
                "record_encrypted": "true",
                "retention_hours": MAX_RETENTION_S // 3600,
                "outcome": record["outcome"],
                "charge_credits": record["charge_credits"],
            }
            if job.market:
                # The same job, seen by two ledgers: the proven charge and the settled cost agree,
                # and the receipt in the private record is the one the settlement names.
                facts["charge_matches_market"] = str(record["charge_credits"] == job.market["cost"]).lower()
                match = self._receipt_digest(audit, job.attempt) == job.market["native_receipt"]
                job.note("receipt", {"matches_market_settlement": str(match).lower()})
            elif not job.refused:
                verified = event["evidence_check"]["receipt"]["verified"]
                job.step(
                    "receipt",
                    "done" if verified else "failed",
                    {"receipt_profile": "ed25519+mldsa65", "receipt_verified": str(bool(verified)).lower()},
                )
                usage = record["usage"]
                job.note(
                    "execution",
                    {
                        "measurement_source": usage["measurement_source"],
                        "input_tokens": usage["input_tokens"],
                        "output_tokens": usage["output_tokens"],
                        "units_milli_rwu": usage["units_milli_rwu"],
                    },
                )
            job.seq = event["sequence"]
            job.step("registration", "done", facts)
            job.step("proof", "active")
        interval = audit.service.interval_of(job.seq)
        if interval is not None and job.seq < interval["first_seq"] + interval["gap"]:
            job.stop("proof", "failed", "declared_unproven", "failed")
            return True
        key = (job.organisation, interval["epoch"]) if interval else None
        if interval is not None and interval["state"] == FINAL and key in self.batches:
            replica = self._replica(audit, interval["epoch"], job)
            if replica is None and not late:
                return False
            height, size = self.batches[key]
            timing = next((t for t in audit.pipeline.timings if t["epoch"] == interval["epoch"]), None)
            job.step(
                "proof",
                "done",
                {
                    "circuit": self.manifest["circuit_id"],
                    "proof_bytes": size,
                    "proof_ms": round(timing["solve_and_prove"]) if timing else None,
                },
            )
            job.step(
                "finalized",
                "done",
                {
                    "epoch": interval["epoch"],
                    "gap": interval["gap"],
                    "validators": len(self.audit_chain.genesis["validators"]),
                    **(replica or {}),
                },
                {"chain": "audit", "height": height, "kind": "batch"},
            )
            job.finish("refused" if job.refused else "completed")
            return True
        if late:
            job.stop("proof", "failed", "proof_timeout", "failed")
        return late

    @staticmethod
    def _replica(audit, epoch, job):
        """Facts about the encrypted replica of a job's interval at the validators.

        ``None`` while the pipeline is still placing it, for at most a few seconds: a replica
        never holds a job back. An empty result means this interval has no replica.
        """
        if audit.pipeline.blob_rule is None:
            return {}
        if job.proved_at is None:
            job.proved_at = time.monotonic()
        status = audit.pipeline.replica_status(epoch)
        if status is None or status["state"] == "sealed":
            return None if time.monotonic() - job.proved_at < REPLICA_WAIT_S else {}
        if status["state"] != "replicated":
            return {"replica_validators": 0}
        remaining = max(0, status["expires_ms"] - clock_ms())
        return {
            "replica_validators": status["validators_holding"],
            "replica_bytes": status["size"],
            "replica_expires_hours": remaining // 3_600_000,
        }

    @staticmethod
    def _receipt_digest(audit, attempt):
        """Digest of the receipt inside the private audit record, as the market transaction states it.

        The stored bytes are the canonical envelope, so their SHA-256 is the market's ``native_receipt``.
        """
        with audit.registrar.tx() as db:
            row = db.execute(
                "SELECT item FROM journal WHERE attempt=? AND item IS NOT NULL ORDER BY seq LIMIT 1",
                (attempt,),
            ).fetchone()
        if row is None:
            return None
        record, _ = records.unseal(audit.vault.get(row[0], purpose="live_demo_crosscheck"))
        return hashlib.sha256(record["receipt"]).hexdigest() if record["receipt"] else None

    # --- views -----------------------------------------------------------------------
    def options(self):
        return {
            "organisations": list(self.organisations),
            "classes": [
                {"id": name, "path": "audit_only" if name in SEALED_CLASSES else "market"}
                for name in fh.CLASSES
            ],
            "tiers": list(TIERS),
            "tasks": list(TASKS),
            # The repository rule is that no prompt body reaches a dashboard, synthetic or not.
            "prompt": PROMPT_NOTE,
        }

    def job(self, handle):
        with self.lock:
            job = self.jobs.get(handle)
            return job.view() if job else None

    def state(self):
        with self.lock:
            jobs = [self.jobs[handle].summary() for handle in reversed(self.order[-20:])]
            credits, streams, min_cohort = self.credits, self.streams, self.min_cohort
            heights = dict(self.seen)
            accepting = not self.stop.is_set() and len(self.order) < MAX_JOBS
        chains = {
            name: {
                "profile": network.genesis["version"],
                "chain": digest(network.genesis),
                "height": heights[name],
                "validators": len(network.genesis["validators"]),
            }
            for name, network in (("market", self.market), ("audit", self.audit_chain))
        }
        return {
            "schema_version": SCHEMA,
            "execution": "secure_loopback_mock",
            "trusted_setup": deploy.DEV_SETUP,
            "as_of_ms": clock_ms(),
            "accepting": accepting,
            "options": self.options(),
            "credits": credits,
            "chains": chains,
            "audit": {"circuit": self.manifest["circuit_id"], "min_cohort": min_cohort, "streams": streams},
            "jobs": jobs,
        }

    def explorer(self):
        """Exactly what the two ledgers hold: the consortium's view of this session."""
        with self.lock:
            blocks = {name: list(reversed(self.blocks[name])) for name in self.blocks}
            heights = dict(self.seen)
        return {
            "schema_version": SCHEMA,
            "as_of_ms": clock_ms(),
            "chains": [
                {
                    "id": name,
                    "profile": network.genesis["version"],
                    "chain": digest(network.genesis),
                    "height": heights[name],
                    "quorum": QUORUM,
                    "validators": sorted(network.genesis["validators"]),
                    "vote_signatures": vote_profile(network.genesis),
                    "transaction_signatures": transaction_profile(network.genesis),
                    "blocks": blocks[name],
                }
                for name, network in (("market", self.market), ("audit", self.audit_chain))
            ],
        }


def reason(error):
    """A rejection code is shown as is; anything else is not echoed."""
    return str(error) if REASON.fullmatch(str(error)) else "rejected"


def block_view(record, allowed):
    header = record["block"]["header"]
    transactions = []
    for index, tx in enumerate(record["block"]["transactions"]):
        payload = tx["payload"]
        fields = {
            key: text(payload[key])[:80]
            for key in allowed
            if key in payload and type(payload[key]) in (str, int)
        }
        if type(payload.get("proof")) is str:
            fields["proof_bytes"] = str(len(base64.b64decode(payload["proof"])))
        if type(payload.get("attestation")) is str:
            fields["attestation_bytes"] = str(len(payload["attestation"]))
        if type(payload.get("expires_ms")) is int:
            expires = datetime.fromtimestamp(payload["expires_ms"] / 1000, UTC)
            fields["expires"] = expires.strftime("%Y-%m-%dT%H:%M:%SZ")
        opening = payload.get("opening")
        if type(opening) is dict:
            fields["events"] = text(opening.get("next_seq"))
            fields["attempts"] = text(opening.get("totals", [None])[0])
        transactions.append(
            {
                "index": index,
                "kind": tx["kind"],
                "actor": tx["actor"],
                "bytes": len(canonical(tx)),
                "fields": fields,
            }
        )
    return {
        "height": header["height"],
        "time_ms": header["time_ms"],
        "hash": digest(header),
        "parent": header["parent"],
        "tx_root": header["tx_root"],
        "state_root": header["state_root"],
        "signers": sorted(record["votes"]),
        "transactions": transactions,
    }
