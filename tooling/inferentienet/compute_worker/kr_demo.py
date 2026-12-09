"""Private, synthetic-only Korean GPU enrollment on a separate certified ledger."""

from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from dataclasses import replace
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..model import Site, load_world
from ..onchain_market.chain import NODE_VERSION, Network, audit_chain, clock_ms
from ..onchain_market.demo import Operator, provision
from ..onchain_market.market import WORKER_USAGE
from ..onchain_market.protocol import digest, require, world_commitment
from ..providers.backends import BackendRequest
from ..secure_runtime.cluster import load_signer, read_private, write_signer
from .adapters import LocalHTTP, OpenAIEngine
from .gateway import INPUT_BUDGET, MESSAGES, OUTPUT
from .node import Node, enroll, serve
from .node_client import NodeClient, await_receipt_clock
from .node_protocol import ORIGIN, key_record
from .profile import atomic_json, key_data, load_keys
from .worker import Worker

ROOT = Path(__file__).resolve().parents[3]
MANIFEST_PATH = ROOT / "submissions/fairshare/dual-gpu-vllm/workers.json"
SITES = ("vast-64968904-gpu0", "vast-64968904-gpu1")


def manifest():
    data = json.loads(MANIFEST_PATH.read_text())
    require(
        data["jurisdiction"] == "KR" and tuple(w["id"] for w in data["workers"]) == SITES,
        "unexpected_demo_manifest",
    )
    return data


def rehearsal_world():
    baseline = load_world()
    # Do not change data/policy.yaml or advertise EU/ZDR assurances. No government
    # workload API is served by this profile. Nodes themselves construct MESSAGES.
    sites = {
        site: Site(
            site,
            "Vast.ai KR synthetic rehearsal",
            "commercieel",
            None,
            1,
            1.0,
            ("nl-middel-32b",),
            0.0,
            0.0,
            ("openbaar",),
            ("interactief",),
            1.0,
            frozenset(),
            (),
        )
        for site in SITES
    }
    classes = dict(baseline.policy.data_classes)
    for label, item in classes.items():
        classes[label] = replace(
            item,
            label="Fixed synthetic fixture only" if label == "openbaar" else item.label,
            allowed_relations=("commercieel",) if label == "openbaar" else (),
            commercial_requires=() if label == "openbaar" else item.commercial_requires,
        )
    policy = replace(baseline.policy, version="kr-synthetic-v1", data_classes=classes)
    return replace(baseline, network=replace(baseline.network, sites=sites), policy=policy)


class FixedTransport(LocalHTTP):
    """Only permit the fixed fixture to reach these model engines."""

    def open(self, path, payload=None, **kwargs):
        if path == "/v1/chat/completions":
            require(
                payload is not None
                and payload.get("messages") == MESSAGES
                and payload.get("max_tokens") == OUTPUT,
                "synthetic_fixture_required",
            )
            if payload["model"] == "netcompute/qwen3-8b":
                payload = {**payload, "chat_template_kwargs": {"enable_thinking": False}}
        return super().open(path, payload, **kwargs)


def make_worker(site):
    data = manifest()
    i = SITES.index(site)
    row = data["workers"][i]
    transport = FixedTransport(f"http://127.0.0.1:{row['port']}", os.environ[f"NETCOMPUTE_GPU{i}_BEARER"])
    return Worker(
        site,
        OpenAIEngine(transport),
        row["model"],
        row["revision"],
        hardware={
            "accelerator": row["gpu_name"],
            "physical_host_id": data["host_id"],
            "gpu_uuid": row["gpu_uuid"],
            "vram_bytes": row["vram_mib"] * 1024**2,
            "jurisdiction": "KR",
            "source": data["jurisdiction_source"],
        },
        version=data["runtime_version"],
        context=data["context_tokens"],
    )


def prepare(directory, enrollments, *, world=None):
    directory.mkdir(mode=0o700)
    authority_dir = directory / "authority"
    authority_dir.mkdir(mode=0o700)
    authority = write_signer(authority_dir, ORIGIN)
    rows = json.loads(enrollments.read_text())
    require(set(rows) == set(SITES), "missing_worker_enrollment")
    for site, row in rows.items():
        expected = manifest()["workers"][SITES.index(site)]
        registration = row["worker_registration"]
        hardware = registration["hardware"]
        require(
            row["site"] == site
            and registration["runtime"] == "vllm"
            and registration["model"] == expected["model"]
            and registration["model_digest"] == expected["revision"]
            and registration["context"] == manifest()["context_tokens"]
            and hardware["jurisdiction"] == "KR"
            and hardware["gpu_uuid"] == expected["gpu_uuid"]
            and hardware["physical_host_id"] == manifest()["host_id"],
            "wrong_enrollment",
        )
    all_keys = [
        value
        for row in rows.values()
        for value in (row["key"], row["receipt_key"]["ed25519"], row["receipt_key"]["mldsa65"])
    ]
    require(len(set(all_keys)) == len(all_keys), "shared_worker_keys")
    world = world or rehearsal_world()
    genesis, keys, validators = provision(
        world, workers={site: {**row, "execution_profile": WORKER_USAGE} for site, row in rows.items()}
    )
    for site in SITES:
        genesis["actors"][f"provider-{site}"]["org"] = site
    genesis["version"] = NODE_VERSION
    genesis["policy"] = world_commitment(world)
    genesis["worker_authority"] = key_record(authority.public_key)
    atomic_json(directory / "private.json", {"keys": key_data(keys), "validators": key_data(validators)})
    atomic_json(directory / "enrollments.json", rows)
    atomic_json(directory / "genesis.json", genesis)
    print(digest(genesis), flush=True)


def qualify(directory, *, status_only=False):
    world = rehearsal_world()
    genesis = json.loads((directory / "genesis.json").read_text())
    config = json.loads(read_private(directory / "private.json"))
    rows = json.loads((directory / "enrollments.json").read_text())
    authority = load_signer(directory / "authority", ORIGIN)
    with Network(directory, world, genesis, load_keys(config["validators"])) as net:
        op = Operator(net, load_keys(config["keys"]))
        nodes = {
            site: NodeClient(site, f"http://127.0.0.1:{22436 + i}", rows[site], receipt_wait_ms=2000)
            for i, site in enumerate(SITES)
        }
        net.finalize([])
        for site, node in nodes.items():
            node.bind(net, authority)
            inv = node.signed_inventory()
            require(inv["online"] and inv["available_slots"] == 1, "worker_not_ready")
            print(
                json.dumps(
                    {
                        "worker": site,
                        "model": node.model,
                        "signed_inventory": True,
                        "available_slots": inv["available_slots"],
                    }
                ),
                flush=True,
            )
        if status_only:
            return
        # Recover completed worker journals without ever dispatching the same job twice.
        require(
            not any(job["state"] in ("RESERVED", "DISPUTED") for job in net.state()["jobs"].values()),
            "operator_reconciliation_required",
        )
        for job in net.state()["jobs"].values():
            if job["state"] == "DISPATCHED":
                tx = nodes[job["site"]].sign_transaction("settle", job["job"])
                await_receipt_clock(tx["payload"]["wire"], 2000)
                net.finalize([tx])
                print(
                    json.dumps({"worker": job["site"], "job": job["job"], "recovered_settlement": True}),
                    flush=True,
                )
        if (directory / "qualification.json").exists():
            require(False, "qualification_already_completed")
        actor = f"admin-{ORIGIN}"
        suffix = uuid.uuid4().hex[:8]
        for role, cap in (("department", 100), ("team", 80), ("employee", 60)):
            name = f"kr-demo-{role}-{suffix}"
            op.enroll(actor, name, cap, ["interactief"], key=Ed25519PrivateKey.generate())
            actor = name
        results = []
        for site, node in nodes.items():
            prior = [
                j for j in net.state()["jobs"].values() if j.get("site") == site and j["state"] == "SETTLED"
            ]
            require(len(prior) <= 1, "unexpected_prior_jobs")
            if prior:
                job = prior[0]
                row = {
                    "worker": site,
                    "job": job["job"],
                    "state": "SETTLED",
                    "input_tokens": job["receipt"]["input_tokens"],
                    "output_tokens": job["receipt"]["output_tokens"],
                    "visible_output": None,
                    "cost": job["cost"],
                    "model": node.model,
                    "receipt_verified": True,
                    "recovered_settlement": True,
                }
                results.append(row)
                print(json.dumps(row), flush=True)
                continue
            # A prior offer from another site may still be active, even after settlement.
            expiry = max(
                (o["expires"] for other, o in net.state()["offers"].items() if other != site), default=0
            )
            delay = (expiry - clock_ms()) / 1000
            if delay > 0:
                time.sleep(delay + 0.05)
            net.finalize([node.sign_transaction("offer")])
            # Remote clock may lead the controller by a bounded amount. Do not bid
            # before the signed offer actually starts. Never alter the signed time.
            start = net.state()["offers"][site]["start"]
            delay = (start - clock_ms()) / 1000
            require(delay <= 2, "worker_clock_skew")
            if delay > 0:
                time.sleep(delay + 0.05)
            job_id = str(uuid.uuid4())
            op.send(
                actor,
                "bid",
                {
                    "job": job_id,
                    "class": "openbaar",
                    "tier": "interactief",
                    "task": "chat",
                    "input": INPUT_BUDGET,
                    "output": OUTPUT,
                    "max_price": 100,
                    "policy": genesis["policy"],
                    "expires": clock_ms() + 45000,
                },
            )
            job = net.state()["jobs"][job_id]
            require(
                job["state"] == "RESERVED" and job["site"] == site,
                "unexpected_market_route:" + str(job.get("reason")),
            )
            op.send(actor, "dispatch", {"job": job_id})
            job = net.state()["jobs"][job_id]
            print(json.dumps({"worker": site, "job": job_id, "state": "DISPATCHED"}), flush=True)
            result = node.execution(job, lambda _: None).generate(
                BackendRequest(job_id, job_id, ORIGIN, site, job["model_id"], MESSAGES, OUTPUT), 35
            )
            require(result.state == "completed", "execution_not_completed")
            tx = node.sign_transaction("settle", job_id)
            await_receipt_clock(tx["payload"]["wire"], 2000)
            net.finalize([tx])
            settled = net.state()["jobs"][job_id]
            require(settled["state"] == "SETTLED", "settlement_failed")
            row = {
                "worker": site,
                "job": job_id,
                "state": settled["state"],
                "input_tokens": result.input_tokens_actual,
                "output_tokens": result.output_tokens_actual,
                "visible_output": bool(result.content),
                "cost": settled["cost"],
                "model": node.model,
                "receipt_verified": True,
            }
            results.append(row)
            print(json.dumps(row), flush=True)
            # Do not offer both sites at once in this bounded qualification; wait
            # for the first offer to expire before exercising the next GPU.
            if site == SITES[0]:
                delay = (net.state()["offers"][site]["expires"] - clock_ms()) / 1000
                if delay > 0:
                    time.sleep(delay + 0.05)
        tip = net.synchronize()
        history = net.call(tip, "history", 0)
        head, state = audit_chain(world, genesis, history, digest(genesis))
        require(state == net.state(), "replay_state_mismatch")
        report = {
            "scope": "KR fixed synthetic fixture; separate private chain",
            "genesis": digest(genesis),
            "height": head[0],
            "issued": state["issued"],
            "balances": state["balances"],
            "jobs": results,
            "validators": "4 local processes, quorum 3",
            "replay_verified": True,
        }
        atomic_json(directory / "qualification.json", report)
        print(json.dumps(report), flush=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enroll", "serve", "prepare", "qualify", "status"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--site", choices=SITES)
    parser.add_argument("--enrollments", type=Path)
    parser.add_argument("--genesis", type=Path)
    parser.add_argument("--genesis-hash")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.state, args.enrollments)
    elif args.action in ("qualify", "status"):
        qualify(args.state, status_only=args.action == "status")
    else:
        require(args.site is not None, "site_required")
        worker, world = make_worker(args.site), rehearsal_world()
        if args.action == "enroll":
            print(json.dumps(enroll(args.state, worker, world, external=True)))
        else:
            require(args.genesis and args.genesis_hash, "pinned_genesis_required")
            node = Node(
                args.state,
                worker,
                world,
                json.loads(args.genesis.read_text()),
                args.genesis_hash,
                external=True,
            )
            with serve(node, 22436 + SITES.index(args.site)) as server:
                print(f"{args.site} listening on loopback", flush=True)
                server.serve_forever()


if __name__ == "__main__":
    main()
