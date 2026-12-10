# Dual-GPU qualification and integration handoff

The physical service uses Vast.ai instance 64968904, host 154620 and machine 39891. The instance control plane reports South Korea (KR). Hardware, VRAM and runtime counters were observed from the container using NVIDIA SMI and vLLM. Host identity and location have different evidence sources.

The [operator runbook](../../submissions/fairshare/dual-gpu-vllm/README.md) records the deployment and restart steps. The [manifest](../../submissions/fairshare/dual-gpu-vllm/workers.json) pins both official AWQ revisions, vLLM 0.32.0, PyTorch 2.13.0+cu130, driver 620.73.04, CUDA 13.0 and GPU compute capability 12.0. vLLM reported TP=1 and PP=1 for both engines. The reported driver ceiling was CUDA 13.5. Both engines stayed online across an operator SSH connection loss.

## Use as a demonstration engine

Since 10 December 2026 the two workers can write the answer text of the auction's chat requests on the demo host (`--demo-engines`, see `tooling/inferentienet/netcompute/engine.py`). That is the separately permitted synthetic profile and nothing more: the workers remain outside every scheduler and ledger, the policy that excludes this host for all four classes is unchanged, receipts and settlement stay the mock runtime's, and the chat tells its visitors where an answer came from and not to enter personal or confidential data. The demo host reaches the workers through its own SSH tunnel with its own key; the bearer keys are in a private file there.

## Recorded commercial boundary

The running rate was $0.300/hour for both GPUs together. The billing console showed $2.34 at about 19:36 CET on December 9, 2026 and projected 7 hours 48 minutes remaining at the displayed rate, to 03:24 CET on December 10. Transfers can move the depletion time forward. The operator indicated they would refill later. If the balance remains at this level, stop before 03:00 CET to leave a margin. The account balance declined from $2.64 during provisioning and qualification, including host uptime and bandwidth. This difference is an account-level observation. No credits or billing changes were made.

## Contract decisions for lifecycle integration

The three pull requests named below are now part of the cumulative source; the two Vast.ai workers are still not enrolled.

- [Physical runtime PR #6](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/6) provides the adapter and the signed offer path. It binds a worker to an enrolled government catalogue site and accepts a fixed workload at the receiver. The two Vast observations are associated with one external host and carry no signed capacity offer. The dashboard identifies them as observed candidates with zero schedulable slots.
- Policy 0.2 requires both EU jurisdiction and zero data retention for commercial routes carrying `openbaar`. The adapter ran the existing `hard_exclusions` checks against the physical service's actual properties. All four classes were excluded. The candidate records stay out of the scheduler catalogue, and there is no request endpoint on the added dashboard view.
- [OpenAI ingress PR #8](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/8) uses a bounded text-only protocol and does not discover these physical IDs. Its identifier validation and message contract need to support slash-qualified model IDs, OpenAI tool definitions, tool-call results, and OpenCode request fields before the physical OpenCode flow can be qualified.
- [Unified lifecycle PR #7](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/7) demonstrates the market and audit path with mock receivers. A follow-on needs an approved, synthetic-only purpose and receiving admission rule that preserves the commercial restrictions for other workloads. It also needs enrollment of an authorized external provider identity, model-pinned offers and explicit usage mapping from `runtime_reported_v1` to the audited provider-reported counters. Pair the verified dispatch and signed native receipt with one job ID, then make the market settlement and audit intake idempotent on that ID. A pending transfer or proof must remain pending in the response and dashboard.
- The NetCompute endpoint and profile D, physical OpenCode inference, request-inspector events, signed physical receipts, actual market settlement and confidential proofs are pending the contract decisions above. The direct host tests return measured token counters under vLLM. Provider observations and CUDA placement are separate evidence from cryptographic computation proof.

## Evidence

Live counters, benchmarking and placement outputs are under [the dual-GPU evidence directory](../../evidence/dual-gpu-vllm). Evidence contains synthetic fixture results and technical measurements. Production, protected workloads, external client admission, billing reconciliation per request and blockchain finality are outside the verified scope of this run.
