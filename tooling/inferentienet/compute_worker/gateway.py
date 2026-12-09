"""Market-only secure receivers. The canonical ledger owns every GPU slot."""

from __future__ import annotations

from ..onchain_market.chain import clock_ms
from ..onchain_market.market import check_dispatch
from ..providers.gateway_runtime import error
from ..secure_runtime.registry import require
from ..secure_runtime.runtime import SecureGateway
from .worker import MODE

MODEL_MESSAGES = (
    "For an exercise, consider a fictional town with a public library and a community garden. "
    "Write one short sentence for each service explaining how it helps residents. "
    "Use simple language. Begin with the library."
)
MESSAGES = [{"role": "user", "content": MODEL_MESSAGES}]
OUTPUT = 64
INPUT_BUDGET = 160
BODY = {"model": "auto", "messages": MESSAGES, "max_tokens": OUTPUT}


class MarketGateway(SecureGateway):
    def __init__(self, *args, workers, network, streams, **kwargs):
        self.workers, self.network, self.streams = workers, network, streams
        super().__init__(*args, **kwargs)

    def chat(self, body, headers):
        # The profile's independently authorized demo endpoint finalizes escrow first.
        return error(403, "market_dispatch_required")

    def peer_execution_mode(self, site):
        return MODE if site in self.workers else super().peer_execution_mode(site)

    def receive_federated(self, body, headers, origin, target):
        try:
            return self.receive_market(
                self.parse(body, headers, federation=True), origin, target, body["model"]
            )
        except (ValueError, KeyError, TypeError):
            return error(403, "market_dispatch_required")

    def receive_market(self, parsed, origin, site, model):
        dc, tier, task, messages, _, output, deadline, job, attempt = parsed
        worker = self.workers.get(site)
        reservation_state = self.network.state()
        grant = reservation_state["jobs"].get(job)
        require(
            worker
            and site in self.local
            and grant
            and grant["state"] == "DISPATCHED"
            and grant["site"] == site
            and grant["org"] == origin
            and grant["model_id"] == model
            and grant["class"] == dc == "openbaar"
            and grant["tier"] == tier
            and grant["task"] == task == "chat"
            and grant["output"] == output
            and job == attempt
            and messages == MESSAGES
            and output == OUTPUT
            and int(deadline * 1000) <= grant["expires"]
            and attempt in self.streams,
            "reservation_binding_mismatch",
        )
        check_dispatch(reservation_state, self.gw.world, grant, clock_ms())
        execution = worker.execution(
            {**grant, "attempt": attempt, "messages": MESSAGES}, self.streams[attempt]
        )
        return self.receive(
            parsed, origin, site, model, self.local[site], execution, grant["work"] / 1000, True
        )

    def status(self):
        # The envelope signs the entire status digest including worker inventory and freshness.
        data = super().status()
        data["sites"] = {site: status for site, status in data["sites"].items() if site in self.workers}
        data["compute_workers"] = {
            site: worker.inventory() for site, worker in self.workers.items() if site in self.local
        }
        data["simulated"] = False
        return data
