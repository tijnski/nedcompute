"""Explicit one-call smoke test; requires real credentials, scheduler and fresh allocation.

No network call is performed by importing this module. No prompts, answers or keys
are written to the evidence file. Run from the repository root after integration.
"""

from __future__ import annotations

import argparse
import json
import threading
import uuid
from pathlib import Path

from inferentienet.gateway import Gateway, enable_runtime, make_server
from inferentienet.httpjson import request_json
from inferentienet.model import load_world
from inferentienet.providers.backends import DEMO_MESSAGES, EU_BASE
from inferentienet.providers.config import ORGS
from inferentienet.runtime_admission import utc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org", required=True, choices=ORGS)
    parser.add_argument("--provider-config", required=True, type=Path)
    parser.add_argument("--confirm-one-call", action="store_true", required=True)
    args = parser.parse_args()
    gateway = Gateway(load_world(), args.org)
    enable_runtime(
        [gateway], execution_mode="live", provider_config=args.provider_config
    )
    runtime = gateway.runtime
    model_id = runtime.live.model_id
    server = make_server(gateway, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    reqid, aid = str(uuid.uuid4()), str(uuid.uuid4())
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"
        try:
            request_json(
                url,
                {"model": model_id, "messages": DEMO_MESSAGES, "max_tokens": 64},
                {
                    "Authorization": "Bearer " + runtime.client[args.org],
                    "X-Data-Class": "openbaar",
                    "X-Demo-Profile": "greenpt-public",
                    "X-Request-Id": reqid,
                    "X-Attempt-Id": aid,
                },
                timeout=40,
            )
        except (OSError, ValueError):
            pass  # never resend; inspect the authoritative attempt instead
        with runtime.cloud.cv:
            attempt = runtime.cloud.attempts.get(aid)
            result = attempt.result if attempt else None
            if not result or result.reason_code == "policy_denied":
                print(
                    "No completed provider observation; live connectivity not verified."
                )
                return 1
            evidence = dict(
                schema_version="0.1.0",
                run_id=runtime.run_id,
                commit_sha=runtime.commit_sha,
                observed_at=utc(),
                origin_org=args.org,
                provider_id=result.provider_id,
                base_url=EU_BASE,
                configured_model_id=model_id,
                returned_model_id=result.model_id
                if result.state == "completed"
                else None,
                request_id=reqid,
                attempt_id=aid,
                execution_mode=result.execution_mode,
                state=result.state,
                reason_code=result.reason_code,
                provider_request_id=result.provider_request_id,
                http_status=result.http_status,
                elapsed_s=result.elapsed_s,
                clock_source="monotonic",
                input_tokens_actual=result.input_tokens_actual,
                output_tokens_actual=result.output_tokens_actual,
                usage_source=result.usage_source,
                cost_eur=result.cost_eur,
                estimated_liability_eur=str(attempt.liability),
                tariff_version=result.tariff_version,
                policy_version=runtime.cloud.policy.version,
            )
        directory = Path(__file__).parent / "evidence"
        directory.mkdir(exist_ok=True)
        target = directory / (runtime.run_id + ".json")
        with target.open("x", encoding="utf-8") as stream:
            json.dump(evidence, stream, indent=2)
            stream.write("\n")
        print(f"Sanitised evidence: {target}; state={result.state}")
        return 0 if result.state == "completed" else 1
    finally:
        server.shutdown()
        server.server_close()
        runtime.close()


if __name__ == "__main__":
    raise SystemExit(main())
