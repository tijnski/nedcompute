# Secure federation runtime

The secure profile runs the four existing OneGov organization gateways with a shared local Organization Identity Registry. Federation uses TLS 1.3 with X25519MLKEM768, mutual certificate authentication, and mandatory `onegov-ed25519-mldsa65-v1` ALPN. Every capacity exchange, federated inference request and completed receipt requires Ed25519 and ML-DSA-65. The origin returns completion only after durable receipt acceptance.

## Reproduce locally

Use a POSIX host with Python 3.15 or newer, linked against an OpenSSL build that provides X25519MLKEM768 and the Python TLS group controls. Qualification used macOS arm64, Python 3.15.3, OpenSSL 3.5.10 for TLS and the Agent 6 cryptography pin for signatures. Startup requires the TLS controls and group. [Python TLS group controls](https://docs.python.org/3.15/library/ssl.html#ssl.SSLContext.set_groups)

Run these commands from the repository root.

```sh
python3.15 -m venv .venv-secure
. .venv-secure/bin/activate
python -m pip install -e 'tooling[dev]' -r submissions/fairshare/post_quantum/requirements.txt
export PYTHONPATH="$PWD/tooling:$PWD"

python -m inferentienet.secure_runtime demo
python -m pytest -vv -rs submissions/fairshare/secure_runtime/tests
python -m pytest -q -rs tooling/tests submissions/fairshare/trust/tests
python -m inferentienet.post_quantum.benchmark --iterations 500
python -m inferentienet.post_quantum.tls_demo
```

The secure tests are a separate target so the existing Python 3.14 release qualification can still run its original scope. Secure qualification requires the 3.15+ transport tests to run without skips. The combined tooling suite also includes the standalone Agent 6 OpenSSL CLI check. Provide a compatible `openssl` on PATH for that check. The benchmark measures local key generation, signing and verification. The four demo latencies include routing, TLS, local mock inference and database commits. These single observations do not characterize throughput.

## Run a persistent local cluster

```sh
scratch=$(mktemp -d)
export ONEGOV_SECURE_STATE="$scratch/state"
python -m inferentienet.secure_runtime --state "$ONEGOV_SECURE_STATE" provision
python -m inferentienet.secure_runtime --state "$ONEGOV_SECURE_STATE" serve
```

The command prints the four local ingress URLs. Leave it running and use the same environment in a second shell. Set `ONEGOV_LOCAL_URL` to the printed gemeenten URL without a trailing slash. The following reads the generated token from the owner-only file and submits a synthetic job without printing the prompt, token or response body.

```sh
python - <<'PY'
import os
from inferentienet.secure_runtime.cluster import ClusterState
from inferentienet.secure_runtime.demo import local_request

state = ClusterState(os.environ["ONEGOV_SECURE_STATE"])
code, result, _ = local_request(os.environ["ONEGOV_LOCAL_URL"], state.clients["client"]["gemeenten"], "vertrouwelijk")
print(code, result["state"], result.get("routing", {}).get("outcome"))
PY

python -m inferentienet.secure_runtime --state "$ONEGOV_SECURE_STATE" checkpoint
python submissions/fairshare/dashboard/server.py --source runtime --runtime-url "$ONEGOV_LOCAL_URL"
```

Open the dashboard at localhost port 8033. The existing snapshot carries the profile, accepted receipt count, attested leaf count, and any pending audit or inactive identity status. The `proof LEAF_INDEX` command produces a certificate and a proof for a zero-based receipt leaf. Treat its organization and job identifiers as operator metadata. The demo prints aggregate evidence and removes its temporary state when it exits.

## Integration and operations

- The secure command selects the hybrid profile. TLS ALPN must negotiate that exact profile and the server and client check the negotiated group and registered leaf before using the connection. Secure gateways reject the legacy peer routes on local ingress.
- The existing `inferentienet.gateway --all --runtime` command remains the explicit legacy demo entry point with its configured peer bearer credentials. Run it as a separate demo profile. Its clients and peer credentials cannot authorize requests in the secure cluster.
- Client and dashboard ingress remain existing loopback HTTP interfaces. Chat requires the local organization's client or critical token. Keep the listener and host private. Use synthetic data for this demo.
- `identity-status` returns the public key IDs for operator use. To rotate, run `rotate ORG CURRENT_KEY_ID`, then restart the cluster against the same state. Rotation provisions distinct signing and TLS keys, checks proof of possession, and atomically retires the expected credential. The old instance fails closed immediately. `revoke ORG CURRENT_KEY_ID` disables the application and certificate identity together. Restore service by rotating from that revoked key ID and restarting. Starting the four-gateway cluster requires active identities for all four organizations.
- Keep the state directory and its backup owner-only. A process lock keeps a second cluster from duplicating in-memory admission limits against the same state. Preserve the database and credential directories across restarts. A lost database requires operator recovery.
- Mock is the default. The existing live provider remains an explicit local route with its fixed per-organization allocations, one-use allocation markers and public-only synthetic profile. Live use requires provider authorization, credentials and a separate budget. The secure demonstration and tests make zero paid calls.

See [architecture and threat model](THREAT_MODEL.md), [qualification evidence](../../../evidence/secure_runtime/manifest.json), and [integration worklog](../../../worklogs/agent-9.md).
