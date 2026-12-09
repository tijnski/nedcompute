"""Qualify the unified launcher: the live session and the OpenAI-compatible API in one portal.

The API profile needs the SDK-side dependencies of ``submissions/fairshare/openai-audit``.
"""

from __future__ import annotations

import time
from threading import Thread

from confidential_audit_support import toolchain

from inferentienet.httpjson import request_json
from inferentienet.netcompute import session as live
from inferentienet.netcompute.__main__ import serve
from inferentienet.netcompute.api import api_profile
from inferentienet.providers.backends import DEMO_MESSAGES

SEALED = {"organisation": "provincie", "class": "vertrouwelijk", "tier": "interactief", "task": "chat"}


def test_one_portal_shows_the_live_session_and_the_audited_api(tmp_path):
    zk = toolchain()
    with (
        live.LiveSession(
            tmp_path / "run", zk.binary, zk.artifacts, curve=zk.manifest["curve"], rows=8
        ) as session,
        api_profile(tmp_path / "api", zk.binary, zk.artifacts, escrow=1_000) as (gateway, api, key),
    ):
        server, portal = serve(session, gateway=gateway)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # One configuration names every mounted capability; one navigation reaches them.
            status, config, _ = request_json(portal + "/api/config")
            assert status == 200 and config["profile"] == "live_demo"
            available = {name for name, row in config["capabilities"].items() if row.get("available")}
            assert available == {"live", "explorer", "inference"}
            for page in ("/demo", "/verkenner", "/gateway"):
                with __import__("urllib.request").request.urlopen(portal + page, timeout=10) as response:
                    html = response.read().decode()
                assert response.status == 200
                assert all(link in html for link in ('href="/demo"', 'href="/verkenner"', 'href="/gateway"'))

            # The API answers an OpenAI-style request, audited and with credits held for it.
            auth = {"Authorization": "Bearer " + key}
            assert request_json(api + "/v1/models")[0] == 401
            status, models, _ = request_json(api + "/v1/models", headers=auth)
            assert status == 200 and "nedcompute-auto" in [row["id"] for row in models["data"]]
            body = {"model": "nedcompute-auto", "messages": DEMO_MESSAGES, "max_tokens": 64}
            status, completion, _ = request_json(api + "/v1/chat/completions", body, auth, timeout=60)
            assert status == 200 and completion["object"] == "chat.completion"
            assert completion["choices"][0]["message"]["content"].startswith("[gesimuleerd]")
            status, credits, _ = request_json(api + "/v1/network/credits", headers=auth)
            assert status == 200 and credits["mode"] == "provider_escrow"
            assert credits["funded"] == 1_000 and credits["reserved"] + credits["available"] <= 1_000
            assert credits["reserved"] > 0 or credits["cumulative"] > 0
            # Registration follows through the outbox, within the gateway's maintenance pass.
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                status, state, _ = request_json(api + "/v1/network/status", headers=auth)
                if status == 200 and state["audit"]["registered_events"] == 1:
                    break
                time.sleep(0.2)
            assert status == 200 and state["audit"]["registered_events"] == 1
            assert state["audit"]["intake"] == {"accepting": True, "reason": None}
            # Its page in the portal reads the same gateway, with the same key and not without one.
            assert request_json(portal + "/api/gateway/v1/status")[0] == 401
            status, shown, _ = request_json(portal + "/api/gateway/v1/status", headers=auth)
            assert status == 200 and shown["audit"]["registered_events"] == 1

            # The live session next to it is untouched by the API's own sink and ledgers.
            status, submitted, _ = request_json(portal + "/api/live/v1/jobs", SEALED, {"Origin": portal})
            assert status == 202
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                view = request_json(f"{portal}/api/live/v1/jobs/{submitted['handle']}")[1]
                if view["state"] != "running":
                    break
                time.sleep(0.1)
            assert view["state"] == "completed" and view["steps"][-1]["facts"]["replica_validators"] == "4"
            assert session.audit_chain.genesis != gateway.audit.pipeline.ledger.network.genesis
        finally:
            server.shutdown()
            server.server_close()
