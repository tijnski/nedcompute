# Physical qualification and benchmark

This run used SmolLM2 360M Instruct Q4_K_M on two separate Apple Silicon hosts, one admitted request per site, a fixed synthetic public prompt and a 64-token output limit.

## Verified milestones

- Physical inference and receipt acceptance passed on the 18 GiB M3 Pro with Ollama 0.40.6 and on the 16 GiB Apple M4 with llama.cpp b13101. Each runtime reported 33 of 33 layers offloaded and Ollama reported 100% GPU placement. [Placement observations](gpu-placement.txt)
- Six workloads produced real streaming output and verified hybrid receipts. Each job reserved 8 credits, used 69 input and 64 output tokens, charged 7 credits and refunded 1. Independent replay agreed at height 41, conserving 100,000 credits. Genesis `c84cb21d4ca66504148d1e952f55d0de93bec87fa09740e677f960e46daec235`. [Market summary and export digest](market-summary.json)
- Cross-machine routing sent work to the M4 while a certified hold consumed the M3 slot. The M4 runtime was stopped and rediscovered after restart. A fresh request settled on the reachable M3 during the outage. [Outage and rediscovery](mini-outage.json)
- A separate real M3 workload produced an accepted native receipt, an authorised auditor lookup and a Groth16 BLS12-381 usage proof. A separate process verified 1 proof at height 2. Genesis `3f60a87917d2b763d655fc80b3d139351910fe7876acea2f60ff376784b889c4`. [Audit summary and export digest](audit-summary.json)
- Chromium displayed both providers, real streamed text, verified receipt and settlement. Unauthorized demo access and write access to the ordinary dashboard were denied. [Desktop](netcompute-desktop.png) · [Mobile](netcompute-mobile.png)

The full replay exports are retained under the local `netcompute-physical-receipts` sibling directory with SHA-256 digests in the committed summaries. The repository qualification scan identifies the existing serialized public keys as generic API-key candidates, so the review branch carries the summaries and verification receipts. A new complete export can be reproduced with the operating guide.

## Measured latency

Three direct and three mediated requests per site alternated in pairs. Direct requests used the same private transport, prompt and token settings. The secure-execution interval includes worker admission, runtime discovery, streaming and the existing gateway receipt path. The full interval also includes verifying offers, credit reservation, dispatch and settlement. Medians are descriptive for these samples only.

- **M3 Pro.** 297.0 ms direct, 311.5 ms secure execution and receipt, 471.6 ms full lifecycle. Full-lifecycle median difference +174.5 ms. Worker time to first fragment 7.9 ms. 221.6 tokens/s measured with the runtime generation clock. Reservation and dispatch 23.7 ms. Settlement 20.4 ms.
- **M4.** 438.5 ms direct, 549.0 ms secure execution and receipt, 745.4 ms full lifecycle. Full-lifecycle median difference +306.9 ms. Worker time to first fragment 122.8 ms. 162.0 tokens/s measured with the gateway clock after the first fragment. Reservation and dispatch 31.2 ms. Settlement 28.4 ms.

The reference-work figures and credit tariff are catalogue values. The reported tokens are engine counters, and the latency is observed on the control host. No p95, energy, independent system GPU utilization, isolated signature cost or production throughput is inferred from this run. Both sites used one admitted slot, so higher concurrency remains unevaluated. Ollama recorded a 2.16 s initial load in a separate smoke call. The benchmark captured steady-state traffic with the model already loaded.

See the [operations guide](../../docs/integration/PHYSICAL_COMPUTE.md) for reproduction, chain verification and the deployment boundaries.
