"""Exercise the actual combined scheduler and runtime over loopback HTTP."""

import json
import secrets
import uuid
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from inferentienet.gateway import start_all
from inferentienet.httpjson import request_json


def test_real_policy_federation_and_snapshot(world):
    orgs = world.network.organisations
    client = {o: secrets.token_urlsafe(32) for o in orgs}
    peer = {o: secrets.token_urlsafe(32) for o in orgs}
    started = start_all(
        world,
        use_default_ports=False,
        runtime_options=dict(creds=(client, peer, {o: "" for o in orgs})),
    )
    try:
        gateways = {gw.org: gw for gw, _, _ in started}
        urls = {gw.org: f"http://127.0.0.1:{srv.server_address[1]}" for gw, srv, _ in started}
        for g in gateways.values():
            for sid, rt in g.runtime.local.items():
                assert rt.policy == world.policy.fair_share.admission_policy(
                    rt.capacity, world.policy.version, world.network.sites[sid]
                )

        def headers(origin, dc):
            return {
                "Authorization": "Bearer " + client[origin],
                "X-Data-Class": dc,
                "X-Request-Id": str(uuid.uuid4()),
                "X-Attempt-Id": str(uuid.uuid4()),
            }

        body = {"model": "auto", "messages": [{"role": "user", "content": "synthetic-only"}]}
        status, response, _ = request_json(
            urls["uitvoering"] + "/v1/chat/completions", body, headers("uitvoering", "bijzonder")
        )
        assert status == 200 and response["routing"]["outcome"] == "lokaal"
        provider = next(iter(gateways["uitvoering"].runtime.local))
        federated = {
            **headers("gemeenten", "vertrouwelijk"),
            "Authorization": "Bearer " + peer["gemeenten"],
            "X-Origin-Org": "gemeenten",
            "X-Target-Site": provider,
        }
        b = {**body, "model": "nl-middel-32b"}
        status, response, _ = request_json(
            urls["uitvoering"] + "/federation/v1/chat/completions", b, federated
        )
        assert status == 200 and response["state"] == "completed"
        status_url = urls["uitvoering"] + "/federation/v1/status"
        assert request_json(status_url)[0] == 403
        assert request_json(
            status_url, headers={"X-Origin-Org": "gemeenten", "Authorization": "Bearer " + peer["provincie"]}
        )[0] == 403
        peer_snapshot = gateways["gemeenten"].runtime.snapshots()[provider]
        assert peer_snapshot.served_by_org_tier["gemeenten"]["interactief"] > 0
        assert peer_snapshot.now >= peer_snapshot.window_started_at > 0
        _, snap, _ = request_json(urls["gemeenten"] + "/demo/v1/snapshot")
        schema = json.loads(
            (
                Path(__file__).resolve().parents[2] / "submissions/fairshare/contracts/snapshot.schema.json"
            ).read_text()
        )
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(snap)
        assert snap["policy_version"] == world.policy.version
        assert len(snap["organisations"]) == 4 and not snap["fixture"]
        assert {r["policy_version"] for r in snap["requests"]} == {world.policy.version}
        assert "synthetic-only" not in json.dumps(snap)
    finally:
        for g, server, _ in started:
            server.shutdown()
            server.server_close()
            g.runtime.close()
