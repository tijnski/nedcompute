# Isolated South Korea GPU rehearsal

On 9 December 2026 CET (qualification finished around midnight), the two existing Vast.ai RTX 5070 Ti vLLM engines were enrolled as independent external workers in a **new private, fixed-fixture-only market ledger**. This is not enrollment in the ordinary government market or the public chat service. The ordinary policy and catalogue are unmodified. No real government, arbitrary user or confidential prompts are sent.

- Instance: Vast.ai 64968904, KR; both engines are on the same rented physical host.
- Model identities: `netcompute/qwen3-8b` and `netcompute/qwen-coder-7b`, pinned to the checked-in manifest revisions.
- Worker keys: distinct Ed25519 provider transaction keys and independent Ed25519 + ML-DSA-65 receipt keys, generated inside separate private directories on the GPU host. Only public enrollment records leave that host.
- Controller: MacBook Pro; four local validator processes, 3-of-4 notarization; not independent government operators.
- Transport: local runtime endpoints, private worker listeners, authenticated SSH forwarding. Worker daemons construct the fixed fictional-library-and-garden fixture locally; the transport independently rejects other prompts or output caps. No public ingress.
- Admission: one slot per engine. Offers are signed and expire. The isolated world uses the commercial relation and no EU/ZDR assurances. All three non-public classes are denied. The ordinary public commercial policy still excludes these sites.

## Recorded qualification

See [sanitized live evidence](../../evidence/dual-gpu-vllm/kr-enrollment-qualification.json).

Both signed inventories reported one available slot. Both real model calls settled. GPU0 reported 51 input and 32 output tokens, charged 4 fictitious credits. GPU1 reported 68 input and 24 output tokens, charged 3 credits. GPU0 settlement was recovered from the node's durable completed journal; it was not re-executed. GPU1 streamed visible text and the controller verified its hybrid receipt. Replay verified height 23 and conserved 100,000 credits. A prior bid deferred because the worker clock led the controller by approximately half a second; the subsequent GPU0 receipt was initially rejected for clock timing. The controller now waits for signed start/receipt times (maximum two seconds) without changing the verifier or accepting future-dated receipts. Failed/deferred records remain in the chain.

No ZK/audit-ledger clearing, public chat routing, continuous offers, or main-government market integration was qualified. The qualification controller stopped after recording the report; the independent GPU daemons are separate processes. The rented-host costs and balance remain the operator's responsibility.

## Reproduce privately

Use the existing host-authenticated Vast connection and the pinned model manifest. Copy the reviewed source, data schemas, policy/catalogue and trust package to a new private directory on the GPU host. Do not copy controller private keys or write worker credentials into the repository. Source the existing owner-only runtime environment on the GPU host, set `PYTHONPATH=tooling:.`, and use its approved Python environment.

1. For each of the two manifest site IDs, run `python -m inferentienet.compute_worker.kr_demo enroll --site SITE --state PRIVATE_NODE_DIR` on the GPU host. Transfer only the two public JSON records, combined in an object keyed by site ID, to the controller.
2. On the controller run `python -m inferentienet.compute_worker.kr_demo prepare --state PRIVATE_MARKET_DIR --enrollments PUBLIC_RECORDS.json`. Confirm the printed genesis hash through the authenticated administrative channel.
3. Transfer only the public genesis JSON to the GPU host. For each worker, run `python -m inferentienet.compute_worker.kr_demo serve --site SITE --state PRIVATE_NODE_DIR --genesis GENESIS.json --genesis-hash TRUSTED_HASH`. Ports are loopback 22436 and 22437. Forward those ports through the existing verified SSH connection. Do not expose raw inference or worker ports publicly.
4. On the controller run `python -m inferentienet.compute_worker.kr_demo qualify --state PRIVATE_MARKET_DIR`. The command runs at most one successful synthetic inference per worker on this ledger. If a node has unresolved execution, preserve both journals and reconcile; do not reset or automatically retry.
5. The controller writes a sanitized qualification report and replays the certified history. The `status` action checks signed inventory against this enrollment.

Use only existing allocated rental resources; do not purchase or refill credits in this procedure. The original government profile remains unchanged.
