# Vast.ai dual-GPU deployment

These two rented GPUs are on a host outside the EU and are not enrolled in any NetCompute scheduler or ledger. Their only use beyond measurement is as a demonstration engine for the answer text of the auction's synthetic chat profile. Instance 64968904 runs two isolated vLLM 0.32.0 services on RTX 5070 Ti GPUs. Each engine has a separate process group, physical GPU UUID, model checkpoint, API key, queue and KV cache. Tensor, pipeline and data parallel sizes are 1. Both checkpoints are the Qwen team's Apache-2.0 AWQ release. The installed vLLM selects AutoAWQ with the Marlin kernel on both devices.

- [Worker and runtime manifest](workers.json)
- [Live evidence and integration handoff](../../../docs/integration/DUAL_GPU_VLLM.md)
- [OpenCode provider and synthetic fixture](opencode-demo)

## Restart on Vast.ai

Use the instance's authenticated console to verify the current connection details, instance status, credit and price. Read `/etc/vast-agents-guide.md`. This deployment uses the image's existing `/venv/main` and Supervisor. Copy the files in this directory to `/workspace/netcompute-dual-gpu`. Keep the `environment` file owner-only with distinct worker keys. Create it from `environment.example` for a new deployment. Store the same worker keys in protected local operator configuration for the forwarded checks.

After a container reboot, verify the default `vllm` Supervisor service and any associated engine children. Stop that service if it holds the two GPUs. If the stock wrapper detaches its child, verify the original API process group and its engine children before signalling that group with SIGTERM. Check the GPUs are free using `nvidia-smi`. The NetCompute scripts manage only their own three Supervisor processes. Vast's existing Caddy listener remains on container port 8000, so GPU 0 uses container loopback port 18080.

~~~sh
cd /workspace/netcompute-dual-gpu
./stage-models.sh
./start-workers.sh
./status-workers.sh
./healthcheck.sh
~~~

Both approved snapshots occupy about 11.70 GB. The original model cache occupies about 18 GiB of the 24 GiB allocation, so the pinned weights stage on the 15 GiB `/dev/shm` tmpfs. The launcher checks free cache space and serves offline from the pinned snapshots. Allow roughly three minutes for cold downloads and another three for vLLM initialization. Free tmpfs capacity and container memory must be checked after any instance change. The tmpfs and its snapshots disappear after reboot. Vast can also wipe the container filesystem on recycle or destroy. Keep deployment source and any needed evidence off-host.

## Private connectivity

Both vLLM workers bind to `127.0.0.1` and their inference routes require independent bearer keys. The telemetry service binds to loopback port 18082 and is available through the same authenticated SSH connection. Use a known-hosts file pinned to a verified host key and the console's direct or proxy SSH details. The operator originally cross-checked the presented ED25519 fingerprint through both independently provisioned routes. Treat a changed fingerprint as a new provisioning check.

~~~sh
ssh -N -T -p "$VAST_SSH_PORT" -i "$VAST_SSH_IDENTITY" \
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$VAST_KNOWN_HOSTS" \
  -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
  -L 127.0.0.1:8000:127.0.0.1:18080 \
  -L 127.0.0.1:8001:127.0.0.1:8001 \
  -L 127.0.0.1:18082:127.0.0.1:18082 "root@$VAST_SSH_HOST"
~~~

The forwarded bases are `http://127.0.0.1:8000/v1` and `http://127.0.0.1:8001/v1`. Run `./healthcheck.sh --forwarded` on the operator computer. The regular telemetry service samples NVIDIA SMI and native vLLM Prometheus metrics every five seconds and expires readings after 15 seconds. The collector reports active versus queued requests, prompt/generated token counters and interval rates, KV cache usage, and cumulative latency means where exported. GPU memory allocation is the whole-device measurement, including preallocated KV cache. All default qualification prompts and tool data are synthetic.

## Qualification

Use the provisioned host and its Python venv for on-host measurement. Ensure neither worker is running another request when starting the benchmark and set an explicit budget and wall-time limit for any rerun. The benchmark warms both engines and runs A (GPU 0), B (GPU 1), and C (both GPUs) at one, two, and four requests per worker. The output cap is 128 tokens per request. Short runs yield few samples per percentile. Estimated USD cost uses the observed host-wide rental rate once per profile and divides by measured generated tokens. Vast's usage ledger does not attribute costs to individual requests or phases.

~~~sh
cd /workspace/netcompute-dual-gpu
umask 077
mkdir -p evidence
timeout 240 /venv/main/bin/python qualify.py acceptance --output evidence/acceptance.json
NETCOMPUTE_PYTHON=/venv/main/bin/python timeout 175 \
  ./benchmark.sh --hourly-usd "$OBSERVED_USD_PER_HOUR" --output evidence/benchmark.json
~~~

For physical overlap evidence, sample both GPUs during the benchmark using `telemetry.py --interval 0.5 --samples 370`, with stdout directed to an owner-only file. Run `placement.py evidence/benchmark.json evidence/nvidia-samples.jsonl evidence/placement.json` to match simultaneous running requests and GPU utilization to benchmark windows. The local synthetic fixture validates the presence and arguments of a model-directed tool call and uses only a deterministic in-memory result. An OpenCode tool is a separate gateway qualification.

## NetCompute portal and OpenCode

The candidate inventory uses the `OpenAIEngine` and `Worker` interfaces from [physical runtime PR #6](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/6), which is now part of this repository. Run it with this repository's `tooling` and `submissions/fairshare/dashboard` on `PYTHONPATH` using the project's qualification environment. It queries both forwarded endpoints and joins fresh host telemetry by physical GPU UUID. On the operator's computer, run `python netcompute_adapter.py --dashboard-port 8174` and visit `http://127.0.0.1:8174/rekeninfrastructuur`. Workers report zero schedulable slots as long as enrollment is blocked. The application preserves NetCompute's commercial route restrictions and exposes a read-only candidate inventory.

The OpenCode 2.4.2 template uses `@opencode/ai/providers/openai-compatible`. Copy the demo directory to a private scratch workspace, set `NETCOMPUTE_BASE_URL` to the approved NetCompute gateway's `/v1` URL and load `NETCOMPUTE_API_KEY` from the operator's credential store. Select `netcompute/qwen3-8b` or `netcompute/qwen-coder-7b` with `opencode --standalone run --model <selection>` or the interactive model picker. The gateway must enroll these model IDs before either selection can run. Both OpenCode entries advertise text only until the NetCompute tool contract is qualified. The file permissions in the template limit the demo to a synthetic fixture. Launch with a private OpenCode configuration and an isolated working directory so unrelated user configuration or plugins cannot expand the demo scope.

## Shutdown

Run `./stop-workers.sh` on the instance to stop both engines and telemetry gracefully. Check `./status-workers.sh` and `nvidia-smi`. Close the local forwarding process. To end GPU rental charges, use **Stop instance** in the authenticated Vast.ai console. Stopping only the workers leaves the host rental active. Instance stop preserves container disk and continues to incur storage charges. Recheck both the balance and the projected cutoff before leaving the instance running.
