# Physical compute profile

The physical profile runs one approved public synthetic chat workload with a fixed model, a single admitted slot per site and 64 output tokens. It uses the existing fair-share algorithm, receiver admission, hybrid gateway identities and certified credit ledger. It starts only on loopback. The ordinary federation, GreenPT EU and confidential-audit entry points remain separately configured.

## Execution and trust

1. An administrator maps a known government catalogue site to a private inference endpoint and pins the exact model and artifact. The catalogue still controls organisation ownership and policy. A catalogue ID such as `nl-middel-32b` identifies the existing reference tariff and routing class. The physical result carries the separately named, actual model and artifact.
2. The origin verifies the receiving gateway's mTLS certificate and challenge-bound Ed25519 + ML-DSA-65 capacity announcement. The signed status includes runtime health, model identity, provisioned hardware, observation and expiry times, and slot state. The sequence in the existing challenge protocol is zero for each unique challenge. Expired and replayed responses are rejected.
3. The existing market selects an eligible offer and freezes credits before dispatch. The explicit `onegov-market-worker/v1` genesis adds one hold per registered physical site and a maximum 15-second offer lifetime. Validators replay the original market profile unchanged. The receiving gateway checks certified dispatch, origin, site, approved workload, policy, output budget and expiry before handing the attempt to the worker. The existing SQLite receipt registry and market state fence duplicates.
4. The worker consumes bounded NDJSON or SSE from a dedicated runtime. Text deltas reach the submitting client immediately. If the browser disconnects, the worker finishes the bounded request so the gateway can account for usage. A missing terminal frame or missing/out-of-bounds usage leaves the result unknown and the slot and escrow held.
5. The native hybrid receipt binds the request and signed result digest to the executor, attempt and reservation. The result digest includes runtime identity, model artifact, timestamps and usage. Settlement uses integer credits and the actual runtime counters. Validators verify the hybrid settlement envelope, tariff, charge and refund. Public evidence contains commitments and counters without prompt or response bodies.

The tested controller, validators, organisation keys and receiver gateways ran on one control host. The second execution engine ran on a separate physical Mac through a host-authenticated SSH tunnel. The execution backend and receiver are trusted together, so raw runtime access must stay exclusive to the deployment operator. This qualifies two-machine inference and routing, with independently hosted gateway keys and a worker-side autonomous verification service still pending. Native hybrid receipts authenticate the executor's signed claim. Runtime placement logs are separate physical acceleration evidence.

The control path keeps durable dispatched attempts and staged completed settlements in owner-only storage. Restart reapplies a staged settlement only while its job is dispatched. If a completion was lost before staging, or a request might still have executed, the operator must use the existing dispute and receiver reconciliation procedures after examining the evidence. A subsequent process never resubmits that job. Organisation identity expiry and revocation use the existing secure gateway registry. Changing physical enrollment or rotating a ledger-pinned receipt key requires a new worker genesis for this prototype. The separate audit profile retains its own proof ledger and retention rules. The temporary encrypted on-chain blobledger remains open.

## Rehearse on macOS

Install the root README qualification dependencies and set the module path. Use a private scratch directory for state, keys and exports.

~~~sh
export PYTHONPATH="$PWD/tooling:$PWD"
umask 077
export NETCOMPUTE_STATE="$(mktemp -d)"
export NETCOMPUTE_DEMO_TOKEN="$(openssl rand -hex 32)"
export NETCOMPUTE_MINI_KEY="$(openssl rand -hex 32)"
~~~

Run the installed Ollama in a dedicated loopback terminal. Run the pull in a second terminal, or select an installed, approved model and record its digest from `/api/tags`.

~~~sh
OLLAMA_HOST=127.0.0.1:21434 OLLAMA_NO_CLOUD=1 OLLAMA_NUM_PARALLEL=1 OLLAMA_CONTEXT_LENGTH=2048 ollama serve
OLLAMA_HOST=127.0.0.1:21434 ollama pull smollm2:360m-instruct-q4_K_M
OLLAMA_HOST=127.0.0.1:21434 ollama ps
~~~

For the second site, run the installed Ollama on its own loopback or use the official [llama.cpp arm64 build](https://github.com/ggml-org/llama.cpp/releases/tag/b13101) with the same GGUF. Independently compare `shasum -a 256` on both hosts before enrolling that artifact. Install the same key into an owner-only file on the second host through the preexisting authenticated channel. Run llama.cpp on that host.

~~~sh
llama-server -m /path/to/smollm2-q4_k_m.gguf --alias smollm2:360m-instruct-q4_K_M \
  --host 127.0.0.1 --port 21434 -ngl 99 -c 2048 -np 1 -lv 4 --api-key-file /path/to/private-key
~~~

Open the forwarded port on the control host with `ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:21435:127.0.0.1:21434 mac-mini`. Use the example [worker configuration](../../submissions/fairshare/compute-workers.example.json), adjusting hardware and versions from `system_profiler SPDisplaysDataType` and `sysctl hw.model hw.memsize`. Remove the second entry for a single-host rehearsal. The configured digest for Ollama is its manifest. The llama.cpp value is the checked GGUF digest. The llama.cpp HTTP API does not independently supply that digest.

~~~sh
cp submissions/fairshare/compute-workers.example.json "$NETCOMPUTE_STATE/workers.json"
.venv-secure/bin/python -m inferentienet.compute_worker.demo \
  --workers "$NETCOMPUTE_STATE/workers.json" --state "$NETCOMPUTE_STATE/market" \
  --output "$NETCOMPUTE_STATE/market.json" --samples 3 --dashboard
~~~

Open the printed **Rekeninfrastructuur** URL. Enter the local democode in the password field and select **Voer oefenvraag uit**. Read the selected site and finalized dispatch height, then watch the answer and check the hybrid receipt and credit refund. The control process prints sanitized status only. The generated synthetic answer is sent only over the submitting request's SSE stream and does not enter the dashboard API or receipt export. The normal portal stays read-only, with an explicit authorized loopback demo endpoint.

For the jury, spend about 40 seconds on worker identity and live status, one minute on the authorized streamed job, and the remaining time on the hybrid receipt, settlement, and both machines' placement evidence. The benchmark routine makes real market holds to exhaust one registered slot and exercise the other route. To demonstrate recovery, stop only the second demo-owned runtime, wait for the worker status and bounded offer expiry, submit on the reachable worker, then restore the second runtime and wait for its signed heartbeat.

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
