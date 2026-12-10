# Agent 14 · Vast.ai dual physical inference

- Base `b413677dfaa3b2603b299a272a729a66f7b68adb` and branch `hackathon/dual-gpu-vllm`. Worktree is independent from the integration, physical runtime, OpenAI audit and unified lifecycle branches.
- Implemented and exercised two GPU-pinned vLLM services, an authenticated loopback tunnel, NVIDIA SMI and vLLM telemetry, bounded API and concurrency qualification, and a read-only inventory in the Dutch portal. Pinned checkpoints, runtime flags and commands are in [the deployment directory](../submissions/fairshare/dual-gpu-vllm).
- Integrator and lifecycle-agent handoff is in [DUAL_GPU_VLLM.md](../docs/integration/DUAL_GPU_VLLM.md). NetCompute policy 0.2 refused the actual KR commercial site for all four classifications. Keep the candidate inventory disabled for scheduling pending an authorized, explicitly synthetic-only admission contract. Preserve the receiver's strict fixture test and the existing job/attempt, idempotency and audit boundaries during any authorized integration.
- The OpenCode template passed schema and local OpenCode 2.4.2 config loading. The gateway path and ledger proof for physical requests remain open.

## 10 December German instance

Provisioned Vast.ai 65070268 with independent AWQ workers, persistent on-container snapshots and separate authenticated forwards. See [the German profile guide](../docs/integration/DE_DUAL_GPU_VLLM.md) and [live evidence](../evidence/dual-gpu-vllm/de-65070268/README.md). Two private synthetic auction jobs used the existing demonstration-engine configuration and reached settlement with estimated accounting. Ordinary scheduling remains denied pending verified zero data retention. The existing public deployment and Korean instance were outside the German cutover.
