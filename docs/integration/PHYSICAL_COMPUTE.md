# Physical compute profile

The physical profile runs one approved public synthetic chat workload with a fixed model, a single admitted slot per site and 64 output tokens. It uses the existing fair-share algorithm, receiver admission, hybrid gateway identities and certified credit ledger. It starts only on loopback. The ordinary federation, GreenPT EU and confidential-audit entry points remain separately configured.

## Execution and trust

1. An administrator maps a government catalogue site to an approved private engine and pins its actual model and artifact. The catalogue's model ID still supplies the reference tariff and routing class. The signed result commitment separately binds the runtime model and artifact.
2. Each worker generates an Ed25519 provider transaction key and an independent Ed25519 + ML-DSA-65 key pair on its own host. It exports only a public enrollment. The controller pins those public keys, the worker registration and the origin gateway public key in `onegov-market-worker-node/v1` genesis. The worker operator confirms and pins the same genesis hash through a trusted channel. The controller verifies the worker's challenge-bound signed inventory before it offers capacity.
3. The existing market selects an eligible offer and freezes credits before dispatch. The receiving gateway checks policy and admission, then the worker independently verifies the origin's short-lived hybrid command, the quorum certificate and the state root. It checks site, revocation, requester, classification, task, admitted slot, budget and expiry against the certified state and local policy. The daemon constructs the fixed prompt itself. It commits the local attempt fence before contacting the engine.
4. The worker records the last certified height and state hash, refuses conflicting or older tips, and accepts a certified state no older than 15 seconds. The local SQLite journal survives a process restart and blocks repeat execution of a recorded job. An unresolved execution keeps the node unavailable for new work. The market keeps escrow until its normal reconciliation flow completes.
5. The worker streams bounded text and signs the result and metered usage on the worker host. The controller verifies the result commitment against the stream and validates the node signature. The worker creates the offer and settlement transactions with its local provider key. Validators verify the node's hybrid settlement envelope, integer tariff, charge and refund. Public records carry commitments and counters.

The worker-only profile runs the controller, market validators and organisation gateways together. The distributed profile places the four validators on separate hosts. Workers run on separate hosts reached over host-authenticated SSH. [Distributed validator enrollment](DISTRIBUTED_VALIDATORS.md) If a worker and controller share a host, use separate service users or equivalent OS confinement. Restrict raw engine access to the worker. In the macOS rehearsal the controller was confined from the M3 key directory and raw Ollama port, and only the Mini worker port was forwarded. The Mini runtime API key was generated and used there. The validators retain their existing trust model and the workers trust the pinned quorum. Validator independence, device-backed custody, automatic key rotation and the separate on-chain encrypted retention extension are outside this prototype. Runtime placement logs supply the GPU evidence.

A client disconnect does not authorize a retry. The worker continues bounded execution, keeps only usage and the result commitment in its journal, and can re-sign settlement from completed journal data. If the controller staged usage before stopping, restart can obtain the settlement again for a still-dispatched job. If it lost the result before staging, review the ledger and both journals before reconciliation. Never reset a worker journal to recover an in-flight job. Rotate or replace a registered worker by provisioning a new genesis and key directory. Existing ledgers retain their original verifier. The older in-process demo is available with explicit `--in-process --workers` and uses controller-owned keys.

## Rehearse on macOS

Install the root README qualification dependencies on the controller. The worker CLI needs the repository code and data plus PyYAML, jsonschema and the pinned cryptography dependency with ML-DSA-65 support. On each host set `PYTHONPATH="$PWD/tooling:$PWD"` from its checkout. Keep the two worker directories private to their assigned OS identities.

Run the installed Ollama in a dedicated loopback terminal or use an already approved model. On a shared host, deny raw engine access to the controller at the OS boundary.

~~~sh
OLLAMA_HOST=127.0.0.1:21434 OLLAMA_NO_CLOUD=1 OLLAMA_NUM_PARALLEL=1 OLLAMA_CONTEXT_LENGTH=2048 ollama serve
OLLAMA_HOST=127.0.0.1:21434 ollama pull smollm2:360m-instruct-q4_K_M
OLLAMA_HOST=127.0.0.1:21434 ollama ps
~~~

For the second site, the rehearsal used the [llama.cpp arm64 build](https://github.com/ggml-org/llama.cpp/releases/tag/b13101) with the same GGUF. Independently compare `shasum -a 256` on both hosts. Generate the runtime key on the engine host and keep its file owner-only. Configure the worker there using the environment variable named in its local config.

~~~sh
umask 077
openssl rand -hex 32 > runtime.key
export NETCOMPUTE_MINI_KEY="$(cat runtime.key)"
llama-server -m /path/to/smollm2-q4_k_m.gguf --alias smollm2:360m-instruct-q4_K_M   --host 127.0.0.1 --port 21434 -ngl 99 -c 2048 -np 1 -lv 4 --api-key-file runtime.key
~~~

Adapt the [example worker configuration](../../submissions/fairshare/compute-workers.example.json) on each worker. For the Mini worker use its local engine URL `http://127.0.0.1:21434`. Use `system_profiler SPDisplaysDataType` and `sysctl hw.model hw.memsize` to validate hardware. Ollama's digest identifies the manifest. The llama.cpp digest identifies the GGUF, verified separately before enrollment. In a second terminal on each worker, set `SITE` to its site, `NODE_DIR` to its private key directory and run enrollment once. Keep the runtime key environment variable set on the Mini worker.

~~~sh
.venv-secure/bin/python -m inferentienet.compute_worker.node enroll   --workers workers.json --site "$SITE" --state "$NODE_DIR" > enrollment.json
~~~

Transfer only the two public enrollment files to the controller as `m3-public.json` and `m4-public.json` through the administrative channel. Provision the controller and record the printed hash on each worker through the trusted channel. The two URLs below address the M3 daemon and the forwarded Mini daemon.

~~~sh
umask 077
export NETCOMPUTE_DEMO_TOKEN="$(openssl rand -hex 32)"
export NETCOMPUTE_STATE="$(mktemp -d)"
jq -n --slurpfile m3 m3-public.json --slurpfile m4 m4-public.json   '{"min-rc1":{"url":"http://127.0.0.1:21436","enrollment":$m3[0]},
    "uvo-rc1":{"url":"http://127.0.0.1:21437","enrollment":$m4[0]}}' > "$NETCOMPUTE_STATE/nodes.json"
.venv-secure/bin/python -m inferentienet.compute_worker.demo   --nodes "$NETCOMPUTE_STATE/nodes.json" --state "$NETCOMPUTE_STATE/market"   --prepare "$NETCOMPUTE_STATE/genesis.json"
~~~

Copy the public `genesis.json` to both workers and start each one with the independently confirmed hash. Forward the worker port only. The forward can be omitted for a controller-local worker.

~~~sh
.venv-secure/bin/python -m inferentienet.compute_worker.node serve   --workers workers.json --site "$SITE" --state "$NODE_DIR"   --genesis genesis.json --genesis-hash "$TRUSTED_MARKET_GENESIS" --port 21436
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:21437:127.0.0.1:21436 mac-mini
~~~

For a controller on the M3 alongside Ollama, the physical rehearsal used this per-process macOS confinement, with the private worker directory expanded before launch. On production hosts put the controller and worker under separate service identities and isolate the engine socket or port.

~~~sh
# M3_NODE_DIR is the absolute physical path of the M3 worker's private directory.
cat > "$NETCOMPUTE_STATE/controller.sb" <<EOF
(version 1)
(allow default)
(deny file-read* file-write* (subpath "$M3_NODE_DIR"))
(deny network-outbound (remote tcp "localhost:21434"))
EOF
sandbox-exec -f "$NETCOMPUTE_STATE/controller.sb"   .venv-secure/bin/python -m inferentienet.compute_worker.demo   --nodes "$NETCOMPUTE_STATE/nodes.json" --state "$NETCOMPUTE_STATE/market"   --output "$NETCOMPUTE_STATE/market.json" --samples 3 --dashboard
~~~

Open the printed **Rekeninfrastructuur** URL. Enter the local democode in the password field and select **Voer oefenvraag uit**. Read the selected site and finalized dispatch height, then watch the answer and check the hybrid receipt and credit refund. The submitting request's SSE stream carries the generated synthetic output. The dashboard API and ledger exports retain metadata and commitments. The benchmark holds one registered slot to exercise the other route through the same market. The independent profile measures mediated latency without opening a bypass to benchmark the raw engine from the controller. To show recovery, stop only a demo-owned node, allow the signed offer to expire, submit on the reachable node and restart the first daemon with its existing journal and keys.

## Verify the ledgers

Use the trusted genesis hash pinned by the operator at the time of the run. The report's copy is helpful for identifying the export.

~~~sh
.venv-secure/bin/python -m inferentienet.compute_worker.demo \
  --verify "$NETCOMPUTE_STATE/market.json" --genesis "$TRUSTED_MARKET_GENESIS"
.venv-secure/bin/python -m inferentienet.compute_worker.audit \
  --workers "$NETCOMPUTE_STATE/workers.json" --site min-rc1 \
  --state "$NETCOMPUTE_STATE/audit" --output "$NETCOMPUTE_STATE/audit.json"
ONEGOV_ZKAUDIT_BIN="$NETCOMPUTE_STATE/audit/zkaudit" \
  .venv-secure/bin/python -m inferentienet.compute_worker.audit \
  --verify "$NETCOMPUTE_STATE/audit.json" --genesis "$TRUSTED_AUDIT_GENESIS"
bash tooling/scripts/qualify.sh
~~~

The audit command starts its own secure gateway and ledger, consumes runtime-reported counters through the existing outbox, verifies the native receipt through the scoped auditor role, and generates a Groth16 proof with the development setup. The market and audit demonstrations are separate executions.

## Government Linux and vLLM

Use an approved CUDA-enabled host, NVIDIA driver, pinned vLLM build and an administrator-staged inference model. Read the detected version before choosing CLI flags. Run under an unprivileged service account with the engine bound to loopback, and configure the control host through an authenticated private tunnel if needed.

~~~sh
nvidia-smi
vllm --version
vllm serve /path/to/approved-model --served-model-name approved-chat \
  --host 127.0.0.1 --port 8000 --max-model-len 2048 --max-num-seqs 1 \
  --api-key "$NETCOMPUTE_VLLM_KEY"
~~~

Register `runtime: "vllm"`, the loopback URL, `model: "approved-chat"` and `key_env: "NETCOMPUTE_VLLM_KEY"`. Use the existing site and classification policy. The adapter queries `/health`, `/version`, `/v1/models` and `/metrics`, requests SSE terminal usage, and limits the full job to one admitted slot and the reserved token budget. The metrics parser keeps unsupported gauges unknown and supports current and legacy KV-cache names. Set `observe_local_nvidia: true` only when the controller and engine share the same NVIDIA host. That enables the optional local NVIDIA SMI/NVML data path for memory, utilization, temperature and power. Energy and confirmed runtime cancellation are unavailable. This adapter was tested against a controlled HTTP fixture. Physical CUDA qualification requires an authorised GPU host.

Sources for the runtime contracts are the [Ollama chat API](https://docs.ollama.com/api/chat), [Ollama processor inventory API](https://docs.ollama.com/api/ps), [vLLM serving API](https://docs.vllm.ai/en/stable/serving/openai_compatible_server/), [vLLM metrics](https://docs.vllm.ai/en/stable/design/metrics/) and [NVIDIA SMI](https://docs.nvidia.com/deploy/nvidia-smi/).

## External providers

GreenPT keeps its separate managed-service trust boundary, explicit EU endpoint, selected models and budget controls. No new paid call ran for this change. Its hardware placement and utilization remain unknown. HELDprotocol contains outbound provider calls and inference lifecycle code, including OpenAI-compatible client code. An authorised external NetCompute provider contract, deployment endpoint, capacity/pricing semantics and receipt mapping remain unavailable. The adapter advertises no executable capabilities. The worker profile never substitutes a mock or external provider when the configured physical routes are unavailable.
