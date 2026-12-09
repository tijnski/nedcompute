"""Safe demo: accept one synthetic receipt; reject tampering and replay."""

import json
import tempfile
import time
from pathlib import Path

from .agent5_adapter import Agent5Context
from .benchmark import synthetic_receipt
from .signing import HybridRegistry, HybridSigner, Rejected, canonical


def run_demo() -> dict:
    with tempfile.TemporaryDirectory(prefix="onegov-pq-") as directory:
        now = int(time.time())
        signer = HybridSigner.generate("uitvoering")
        registry = HybridRegistry(Path(directory) / "registry.sqlite")
        context = Agent5Context("synthetic-onegov", "demo-ledger", "ministerie")
        identity = context.sign(
            signer,
            context.identity_payload(signer.public_key),
            message_id="enrolment",
            sequence=1,
            issued_at=now,
            expires_at=now + 60,
        )
        context.approve_identity(registry, identity, signer.public_key, now=now)
        wire = context.sign(
            signer,
            synthetic_receipt(now),
            message_id="attempt-demo-1",
            sequence=1,
            issued_at=now,
            expires_at=now + 60,
        )
        mutated = json.loads(wire)
        mutated["payload"]["output_tokens_actual"] = 999
        no_pq = json.loads(wire)
        del no_pq["signatures"]["mldsa65"]

        def accept(wire):
            return context.accept(registry, wire, kind="receipt", issuer="uitvoering", now=now)

        def reject(wire):
            try:
                accept(wire)
            except Rejected as exc:
                return {"accepted": False, "reason": str(exc)}
            raise RuntimeError("invalid receipt accepted")

        report = {
            "synthetic": True,
            "tampered_receipt": reject(canonical(mutated)),
            "missing_pq_signature": reject(canonical(no_pq)),
        }
        report["genuine_receipt"] = {"accepted": accept(wire)["message_id"] == "attempt-demo-1"}
        report["replayed_receipt"] = reject(wire)
        return report


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2, sort_keys=True))
