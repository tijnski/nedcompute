# German dual-GPU worker profile

Vast.ai instance `65070268` is separate from the Korean instance. Its control plane reports Germany. Two RTX 3080 Ti accelerators each expose 12,288 MiB, compute capability 8.6, and a distinct GPU UUID. The installed vLLM 0.32.0 image uses PyTorch 2.13.0+cu130 and injected driver 620.73.04. Each GPU passed a CUDA tensor operation. Both engines selected Marlin and FlashAttention. The provider reported a running rate of $0.2355556/hour for the pair.

The [German worker manifest](../../submissions/fairshare/dual-gpu-vllm/workers.de.json) reuses the two Qwen AWQ revisions. Both services use a maximum sequence length of 8,192, four active sequences per worker, one tensor-parallel rank and one pipeline-parallel rank. Container storage had space for both pinned snapshots, so their cache is persistent across a normal Vast stop/start. The instance has no persistent volume for recycle or destruction.

## Operation

The existing [deployment instructions](../../submissions/fairshare/dual-gpu-vllm/README.md) apply with these settings.

- Copy `workers.de.json` as `workers.json` in the host deployment directory. Set `NETCOMPUTE_HF_CACHE=/workspace/netcompute-dual-gpu/hf-cache` in the protected host environment. Use the German instance's own two worker credentials.
- The supervisor service named `vllm` serves the stock image's default model. Check it after a reboot and stop it if it is using the GPUs. Its detached children must be identified before sending a signal. Then run `stage-models.sh` and `start-workers.sh`.
- Forward local ports `18300`, `18301`, and `18302` to host loopback ports `18080`, `8001`, and `18082` using the host key checked against both Vast-provisioned connection paths.
- Set `NETCOMPUTE_WORKER_MANIFEST` to the absolute path of `workers.de.json` when running the local health check or inventory adapter. Start the dashboard with `netcompute_adapter.py --dashboard-port 8175` from the integration environment. The two workers are observable without enrollment. Germany meets the location condition in the ordinary commercial policy. Zero data retention has not been verified, so the inventory reports zero schedulable slots.
- On the operator Mac, `com.nedcompute.gpu-tunnel-65070268` and `com.nedcompute.gpu-dashboard-65070268` are session-scoped launchd jobs. Stop them with `launchctl remove <label>` when finished. To stop the remote workers, run `stop-workers.sh`. Stop the instance in Vast.ai when finished with the rental.

[Live acceptance, telemetry and benchmark](../../evidence/dual-gpu-vllm/de-65070268/README.md).
