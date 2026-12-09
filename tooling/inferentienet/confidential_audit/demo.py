"""One-command synthetic demonstration of confidential compute auditing.

    python -m inferentienet.confidential_audit.demo --output report.json
    python -m inferentienet.confidential_audit.demo --verify report.json --genesis <trusted hash>

The run uses four secure loopback mock gateways, four local validator processes,
synthetic requests and a development trusted setup. It makes no paid call.
Retention time is an injected clock so that 30 days pass in seconds; the ledger
keeps real time. The exported report holds only public material: the genesis,
the certified chain and the approved summary. What an authorized auditor saw
during the run is private, even though it is synthetic here, so it goes to a
separate transcript (standard error, or ``--transcript``), never into the report.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from ..catalog import DATA_DIR
from ..httpjson import request_json
from ..model import load_world
from ..onchain_market.chain import Network, audit_chain
from ..onchain_market.protocol import MarketRejected, digest, require
from ..secure_runtime.cluster import ClusterState, cluster
from . import deploy, ledger, prover
from .journal import WitnessUnavailable
from .profile import MAX_RETENTION_S, PROFILE, SEALED_CLASSES
from .service import public_summary

MESSAGE = "OneGov openbare oefenvraag over openbare dienstverlening."
CONTENT_PURPOSE = "synthetic_quality_review"
ORG, OTHER = "gemeenten", "ministerie"


class Clock:
    """Trusted retention time for the demonstration: real UTC seconds plus an explicit offset."""

    def __init__(self):
        self.offset = 0

    def __call__(self):
        return int(time.time()) + self.offset

    def advance(self, seconds):
        self.offset += seconds


def chat(url, token, classification, task, *, job=None, attempt=None, tier="interactief"):
    """Send one synthetic request through the real authenticated gateway ingress."""
    job, attempt = job or str(uuid.uuid4()), attempt or str(uuid.uuid4())
    headers = {
        "Authorization": "Bearer " + token,
        "X-Data-Class": classification,
        "X-Tier": tier,
        "X-Task": task,
        "X-Request-Id": job,
        "X-Attempt-Id": attempt,
    }
    body = {"model": "auto", "messages": [{"role": "user", "content": MESSAGE}], "max_tokens": 64}
    status, response, _ = request_json(url + "/v1/chat/completions", body, headers, timeout=30)
    return job, attempt, status, response


def export(world, network, *, execution="secure_loopback_mock", **extra):
    history = network.call(next(iter(network.nodes)), "history", 0)
    return {
        "profile": PROFILE,
        "genesis_hash": digest(network.genesis),
        "genesis": network.genesis,
        "chain": history,
        "summary": public_summary(world, network.genesis, history, execution=execution),
        **extra,
    }


def verify_report(world, report, trusted_genesis, *, execution="secure_loopback_mock"):
    """Independent replay: certificates, state roots, every proof, and the summary."""
    head, state = audit_chain(world, report["genesis"], report["chain"], trusted_genesis)
    envelopes, replayed = ledger.envelopes(world, report["genesis"], report["chain"])
    require(replayed == state, "replay_mismatch")
    for envelope in envelopes:
        ledger.verify_envelope(envelope, state["circuits"])
    require(
        public_summary(world, report["genesis"], report["chain"], execution=execution) == report["summary"],
        "summary_mismatch",
    )
    return {
        "height": head[0],
        "proofs_verified": len(envelopes),
        "streams": {org: stream["epoch"] for org, stream in state["streams"].items()},
        "disclosed": sorted(org for org, stream in state["streams"].items() if stream["disclosure"]),
    }


def demonstrate(directory, binary, artifact_dir, *, curve="bls12-381", rows=64, observe=None, log=print):
    world = load_world()
    clock = Clock()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    log(f"Preparing circuit {curve} n={rows} (development setup, not a ceremony) ...")
    started = time.perf_counter()
    manifest = deploy.artifacts(binary, artifact_dir, curve, rows)
    log(f"  {manifest['constraints']} constraints, artifacts ready in {time.perf_counter() - started:.1f} s")
    os.environ[prover.BINARY_ENV] = str(binary)
    genesis, keys, validators, signers = deploy.provision(world, [manifest], curve=curve)
    runtime_state = ClusterState.provision(directory / "runtime")
    steps = {}
    with (
        Network(directory, world, genesis, validators) as network,
        cluster(world, runtime_state) as (urls, runtime),
        prover.Worker(binary, artifact_dir) as worker,
    ):
        worker.call("load", circuit=manifest["circuit_id"], timeout_s=300)
        audits = deploy.install(
            runtime_state, world, directory / "audit", network, keys, signers, worker, manifest,
            clock=clock,
            # Content retention is off unless an explicit audit purpose enables it.
            content={ORG: lambda workload: {"purpose": CONTENT_PURPOSE, "retention_s": 3600}
                     if workload[0] == "openbaar" else None},
            abandon_after_s=600,
        )  # fmt: skip
        audit, other = audits[ORG], audits[OTHER]

        def token(org, classification):
            return runtime_state.workload_token(org, classification)

        # 1. Synthetic jobs through the existing gateway path, with native hybrid receipts.
        public = chat(urls[ORG], token(ORG, "openbaar"), "openbaar", "chat")
        confidential = chat(urls[ORG], token(ORG, "vertrouwelijk"), "vertrouwelijk", "chat")
        special = chat(urls[ORG], token(ORG, "bijzonder"), "bijzonder", "classificeren")
        refused = chat(urls[ORG], token(ORG, "bijzonder"), "bijzonder", "analyse")
        retry = chat(urls[ORG], token(ORG, "bijzonder"), "bijzonder", "classificeren", job=refused[0])
        internal = chat(urls[ORG], token(ORG, "intern"), "intern", "samenvatten")
        completed = (public, confidential, special, retry, internal)
        require(all(item[2] == 200 for item in completed), "demo_job_failed")
        require(refused[3].get("state") == "rejected", "demo_expected_refusal")
        # A durable intent whose gateway never reported a terminal state.
        abandoned = (str(uuid.uuid4()), str(uuid.uuid4()))
        runtime_state.registry.start_outgoing(
            ORG, *abandoned, runtime[ORG].key_id, workload=("intern", "batch", "samenvatten")
        )
        for _ in range(2):
            require(chat(urls[OTHER], token(OTHER, "intern"), "intern", "chat")[2] == 200, "demo_job_failed")

        # 2. Register, close, attest, prove and finalize on the audit ledger.
        first = audit.pipeline.drain()
        other.pipeline.drain()
        require(first["error"] is None, "demo_pipeline_failed")
        clock.advance(601)
        second = audit.pipeline.drain()
        require(second["error"] is None, "demo_pipeline_failed")
        steps["pipeline"] = {
            "registered_events": audit.registrar.status()["registered_events"],
            "proving": audit.pipeline.timings,
        }

        # 3. Approved aggregates: enough attempts for one organisation, protected for the other.
        disclosed = audit.pipeline.disclose()
        protected = other.pipeline.disclose()
        require(disclosed is not None and protected is None, "demo_disclosure_policy")

        # 4. Authorized inspection during retention, and denial across roles and tenants.
        with deploy.serve(audit.service) as api:

            def call(path, role="auditor", body=None, tokens=audit.tokens, raw=None):
                headers = {"Authorization": "Bearer " + (raw or tokens[role])}
                return request_json(api + path, body, headers)[:2]

            status, detail = call(f"/audit/v1/attempts/{confidential[1]}")
            require(status == 200 and detail["events"][0]["status"]["proof_verified"], "demo_lookup_failed")
            event = detail["events"][0]
            require(
                event["evidence_check"]["commitment_matches_journal"]
                and event["evidence_check"]["receipt"]["verified"]
                and event["status"]["inclusion"] == "recomputed_source_commitment_matches",
                "demo_evidence_check_failed",
            )
            status, batch = call(f"/audit/v1/epochs/{event['status']['epoch']}")
            require(status == 200, "demo_batch_opening_unavailable")
            denied = {
                "other_organisation_auditor": call(
                    f"/audit/v1/attempts/{confidential[1]}", tokens=other.tokens
                )[0],
                "workload_client": call("/audit/v1/status", raw=token(ORG, "vertrouwelijk"))[0],
                "observer_reads_job": call(f"/audit/v1/attempts/{confidential[1]}", "observer")[0],
                "auditor_reads_content": call(
                    f"/audit/v1/attempts/{public[1]}/content", body={"purpose": "x"}
                )[0],
            }
            require(set(denied.values()) == {403}, "demo_access_control_failed")
            status, content = call(
                f"/audit/v1/attempts/{public[1]}/content", "content_auditor", {"purpose": "synthetic_review"}
            )
            require(status == 200 and MESSAGE in content["request"], "demo_content_unavailable")
            steps["inspection"] = {
                "outcome": event["record"]["outcome"],
                "destination": event["record"]["destination"],
                "model": event["record"]["model"],
                "policy_version": event["record"]["policy_version"],
                "tariff_version": event["record"]["tariff_version"],
                "measurement_source": event["record"]["usage"]["measurement_source"],
                "units_milli_rwu": event["record"]["usage"]["units_milli_rwu"],
                "charge_credits": event["record"]["charge_credits"],
                "evidence": event["record"]["evidence"]["kind"],
                "receipt_verified": True,
                "batch_totals_recomputed": batch["totals"],
                "denied": denied,
                "optional_content_retained_for": content["retention_purpose"],
            }

            # 5. Earlier erasure: access is revoked immediately.
            status, _ = call(f"/audit/v1/attempts/{special[1]}/erase", "erasure_officer", {})
            require(status == 200, "demo_erasure_failed")
            require(call(f"/audit/v1/attempts/{special[1]}")[0] == 410, "demo_erasure_not_effective")

            before = export(world, network)
            checked = verify_report(world, before, before["genesis_hash"])
            steps["verified_before_expiry"] = checked

            # 6. Thirty days pass. Managed private evidence is gone; lookups answer "expired".
            clock.advance(MAX_RETENTION_S)
            purge = audit.pipeline.retain()
            other.pipeline.retain()
            receipt = audit.pipeline.purge_receipt()
            require(call(f"/audit/v1/attempts/{confidential[1]}")[0] == 410, "demo_expiry_not_effective")
            require(call(f"/audit/v1/attempts/{public[1]}/content", "content_auditor",
                         {"purpose": "synthetic_review"})[0] == 410, "demo_expiry_not_effective")  # fmt: skip
            require(
                call(f"/audit/v1/epochs/{event['status']['epoch']}")[0] == 410, "demo_expiry_not_effective"
            )
            interval = audit.registrar.current()
            try:
                audit.registrar.witness(interval, manifest["circuit_id"], {"new": 1, "batch": 2})
                raise MarketRejected("demo_witness_still_available")
            except WitnessUnavailable:
                pass
            retention = audit.service.status()
            steps["expiry"] = {
                "purge": {key: purge[key] for key in ("purged", "purge_pending", "purge_failed", "complete")},
                "purge_receipt_complete": receipt["statement"].get("complete", True),
                "retained_records_after": retention["retained_records"],
                "new_proof_possible": False,
            }

        # 7. The proofs accepted before expiry still verify, from public artifacts alone.
        after = export(world, network)
        steps["verified_after_expiry"] = verify_report(world, after, after["genesis_hash"])
        require(after["chain"][: len(before["chain"])] == before["chain"], "demo_history_changed")
        report = {
            **after,
            "execution": "secure_loopback_mock",
            "trusted_setup": "development_only_not_a_ceremony",
            "retention_clock": "injected_for_demonstration",
            "sealed_classes_for_legacy_market": list(SEALED_CLASSES),
        }
        if observe:
            history = after["chain"]
            observe(urls[ORG], public_summary(world, genesis, history, retention=retention))
        return report, steps


def portal_handler(runtime_url, summary):
    dashboard = DATA_DIR.parent / "submissions" / "fairshare" / "dashboard"
    sys.path.insert(0, str(dashboard))
    from server import make_handler, runtime_endpoint  # noqa: I001

    return make_handler("runtime", runtime_endpoint(runtime_url), audit=summary)


def show_portal(runtime_url, summary):
    with ThreadingHTTPServer(("127.0.0.1", 0), portal_handler(runtime_url, summary)) as server:
        print(f"Audit & privacy · http://127.0.0.1:{server.server_port}/audit", file=sys.stderr, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--output", type=Path, help="write the public report JSON")
    parser.add_argument("--verify", type=Path, help="replay an exported report")
    parser.add_argument("--genesis", help="independently trusted genesis hash for --verify")
    parser.add_argument("--curve", default="bls12-381", choices=["bls12-381", "bn254"])
    parser.add_argument("--rows", type=int, default=64, help="batch capacity of the circuit")
    parser.add_argument("--artifacts", type=Path, help="reuse a directory of development setup artifacts")
    parser.add_argument("--dashboard", action="store_true", help="keep the local portal open after the run")
    parser.add_argument("--transcript", type=Path, help="write the private demonstration transcript here")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="onegov-audit-") as scratch:
        scratch = Path(scratch)
        binary = Path(os.environ.get(prover.BINARY_ENV) or prover.build_binary(scratch))
        os.environ[prover.BINARY_ENV] = str(binary)
        if args.verify:
            if not args.genesis:
                parser.error("--verify requires --genesis")
            result = verify_report(load_world(), json.loads(args.verify.read_text()), args.genesis)
            print(
                f"Verified {result['height']} certified blocks and {result['proofs_verified']} proofs; "
                f"disclosed totals: {', '.join(result['disclosed']) or 'none'}."
            )
            return
        report, steps = demonstrate(
            scratch / "run",
            binary,
            args.artifacts or scratch / "artifacts",
            curve=args.curve,
            rows=args.rows,
            observe=show_portal if args.dashboard else None,
            log=lambda text: print(text, file=sys.stderr, flush=True),
        )
    transcript = json.dumps(steps, indent=2, sort_keys=True) + "\n"
    if args.transcript:
        args.transcript.write_text(transcript)
    else:
        print(transcript, file=sys.stderr)
    raw = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(raw)
        print(f"Report written to {args.output}; genesis {report['genesis_hash']}", file=sys.stderr)
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
