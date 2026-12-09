# Hugging Face Chat UI integration — 2026-12-09

## Scope and implementation

User instruction: integrate the Hugging Face open-source chat interface at `/chat` for the OneGov hackathon demo. This explicitly authorizes deployment of this route. Work used isolated worktrees and did not merge unrelated workstreams or change repository visibility.

Implementation revision: `b373c1c` on `hackathon/huggingface-chat` (base `ea40bf061bc3f16018aa5c9b6638541469622967`). It includes private API-key handoff/supervision commit `5893569` and the reviewed runtime package. Later changes in this branch document deployment only.

Upstream: Hugging Face Chat UI `4c3e8dbcc6af77dea2f6703c0140349f194f4e61`, version 0.20.0, Apache-2.0. Build metadata records `/chat`, Node v25.8.2, and patch SHA-256 `071d251a3a15a8aa01ef589943ce9b40584985dcc03665baf620a1800ca42931`.

The integration pins and builds actual upstream Chat UI, forwards server-derived browser/conversation attribution to the audited gateway, keeps the gateway credential private, disables SDK retries and unsupported media/tools, and creates a 30-day conversation `createdAt` TTL in a dedicated Mongo database. The source/API contract does not enable live-model execution.

## Observed verification

- Upstream Vite/Svelte build and Node adapter completed successfully on macOS arm64.
- `python3 -m unittest -v test_runtime.py`: 3 passed, no skips with the pinned source cache present. The first combined-worktree run skipped the cache-dependent test; linking the existing pinned cache and rerunning resolved that skip.
- `node --test test_adapter.mjs`: 3 passed, no failures or skips.
- Ruff check passed for the changed NetCompute launcher and the network supervisor; `git diff --check` passed.
- Private key handoff helper checked for mode 0600, atomic replacement, newline content, and replacement of a symlink without modifying its target.
- Runtime preflight on the mini verified build metadata, private credential configuration, and the actual MongoDB retention index before starting Node.
- The mini reached the supervised MacBook API through the private same-port SSH tunnel. Authenticated `/v1/models` returned four configured models; one synthetic chat completion returned HTTP 200.
- Public `https://tijnhoorneman.com/chat` redirected to `/chat/` and loaded the branded interface and correctly prefixed assets. The HTML contained the simulation caveat and did not contain the gateway key.
- Browser smoke test on the public URL sent one synthetic message and a follow-up. Both completed and displayed simulated responses. Reloading the conversation preserved both exchanges. No real personal/user workload was used.
- Afterwards, authenticated gateway status showed `completed: 3`, `registered_events: 3`, `proven_events: 3`, `unproven_events: 0`, `gap_events: 0`, and `open_attempts: 0`. This accounts for one direct smoke request and two browser messages. Validator status was `replicated`, with four validators holding/reachable; financial settlement mode was `audit_cohort`.
- The public homepage remained 30,531 bytes with SHA-256 `8e10e38eced972f473e49b78858ed15c414e88e5543cd74fddc59859584fac7b`, identical to the pre-deployment body.
- The prefix-preserving Caddy candidate was validated before activation. Only the existing showcase web service was restarted for the new route; its static fallback and Cloudflare tunnel were retained.

## Deployment and limits

The public route is deployed. The mini runs native Chat UI, its dedicated MongoDB container, and the existing Caddy/tunnel. The MacBook runs the audited demo API and private forwarding supervisor. See [operations](../submissions/fairshare/huggingface-chat/ops/macos.md) for exact locations, service names, diagnostics, and route rollback.

This is **live-verified UI integration with mock-tested inference**. The audited backend reports `secure_mock`; it returns synthetic model answers. It does not demonstrate GPU inference or a live provider. The API's development ledger state is ephemeral across restart, and its trusted setup is for demonstration.

Keep the MacBook awake and connected while presenting. Automatic service supervision is installed; reboot, sleep/wake recovery, load, and broad production readiness were not qualified. The first cold SSR request exceeded 20 seconds; warmed internal requests measured about 35 ms. Readiness must check an actual `/chat/` HTTP 200.

Mongo stores separate plaintext chat history. Its 30-day TTL does not encrypt that store and is asynchronously enforced; backups and other collections need separate lifecycle policies. Public chat uses a shared service grant with pseudonymous browser/session attribution, not individual human authentication.

The complete existing multi-profile `qualify.sh` suite was not rerun for this UI deployment. Evidence above is scoped to the changed integration, key handoff, actual build, public browser flow, and corresponding audited synthetic requests.
