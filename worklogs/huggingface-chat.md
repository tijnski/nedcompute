# Hugging Face Chat UI integration — 2026-12-09

**Current deployment:** the complete demo now runs on the Mac mini, with NEDcompute at the main hostname and chat at `/chat`. The portfolio is backed up. See the final section for the verified cutover. The initial two-host setup below is historical.

## Scope and implementation

User instruction: integrate the Hugging Face open-source chat interface at `/chat` for the OneGov hackathon demo. This explicitly authorizes deployment of this route. Work used isolated worktrees and did not merge unrelated workstreams or change repository visibility.

Initial implementation revision: `b373c1c` on `hackathon/huggingface-chat` (base `ea40bf061bc3f16018aa5c9b6638541469622967`). It includes private API-key handoff/supervision commit `5893569` and the reviewed runtime package. The initial deployment notes were committed at `9aa15e6`; subsequent functional changes are described in the final section.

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

## Portfolio replacement and complete mini deployment — 2026-12-09

The user authorized backing up the portfolio and replacing the main site with NEDcompute. The code running on the mini is source revision `53d55ff8abcea5514242b28e6ec868dcdf13d390`; later commits in this branch update deployment documentation only.

### Preserved portfolio

Backup directory: `/Users/tijnhoorneman/Sites/backups/tijnhoorneman-portfolio-20261209-220242` on the Mac mini. All 69 source files were read back from `portfolio.tar.gz` and matched their SHA-256 manifest. The archive is 5,945,328 bytes, SHA-256 `1ff2166bc6d0d38eba734e05c687a47621bc89d7e9ff693bac8665ff49de2c77`. The backup also contains the pre-switch Caddyfile, web-service plist, and source-release pointer. The original portfolio release remains in place. The backup is outside the public file-serving paths and has private permissions.

### Runtime and routing changes

- Copied the existing relocatable arm64 CPython 3.15.2 installation into a dedicated mini backend directory. Actual mini execution verified bundled OpenSSL 3.5.10 and the required `X25519MLKEM768`/`SSLSocket.group` capabilities.
- Created a fresh mini virtual environment and installed the exact ten-package runtime closure in `ops/requirements-runtime.txt`.
- Built the pinned Go prover on the MacBook for darwin/arm64 with `CGO_ENABLED=0`, copied its executable, and selected it through `ONEGOV_ZKAUDIT_BIN`. No global Python/OpenSSL/Go installation was changed on the mini.
- Archived the exact Git revision into `backend/releases/53d55ff8abce`. Source archive SHA-256: `e39d8d45b7ede857f7deea7dcc41d4b5640159e8090c49c72cfbb808530fcdc3`.
- Added local supervisor mode with private atomic API-key publication and scoped UI restart. Added `--public-portal` to leave private inference administration unmounted while the private audited API continues serving Chat UI.
- Ran an isolated mini preflight on ports 18194/18195. One chat request completed; a subsequent status read showed one registered/proven event, zero gaps/unproven/open events, and replicated validator evidence. The preflight process was then stopped gracefully.
- Unloaded and persistently disabled the old MacBook network launch agent. Its plist remains available for rollback, but must stay disabled to avoid an obsolete remote supervisor overwriting the mini's key.
- Started the mini-local `com.nedcompute.chat.network` service on loopback API8185/portal8184. Chat UI and its existing Mongo database continue on the mini. The API listener is now owned by a Python process on the mini, not an SSH forward.
- Added NEDcompute branding and prominent chat navigation to the existing portal. Validated and installed the Caddy allowlist for portal pages/data, the fixed-choice synthetic job submission, and `/chat`. The submitted public Origin is checked before its deliberate loopback translation. `www` redirects to the canonical hostname.

### Final observed acceptance

- Public `/`, `/chat/`, `/demo`, `/verkenner`, and `/api/config` returned HTTP 200. Root HTML displayed NEDcompute and its chat CTA. Public config did not advertise private inference administration.
- `/gateway`, `/api/gateway/v1/status`, and `/v1/models` returned HTTP 404 through the public host.
- `https://www.tijnhoorneman.com/chat` returned HTTP 308 to `https://tijnhoorneman.com/chat`.
- Browser homepage navigation loaded a current runtime snapshot with four gateways and the live demo/explorer links.
- A browser-submitted public synthetic job (`j-0001`) completed all nine displayed stages: routing, market reservation, execution, verified hybrid receipt, settlement, encrypted audit registration, proof, and audit-ledger finalization. The UI showed four validator copies and a verified Groth16 proof; the inference was explicitly labeled simulated.
- A new chat message after migration returned successfully, and its conversation survived reload. The earlier conversation history also remained present.
- The mini's authenticated API status after the chat showed one completed/registered/proven request, zero unproven/gap/open events, and replicated validator evidence. This API counter is separate from the interactive portal job above.
- The old MacBook agent was verified absent from loaded services and listed as `disabled` in launchd's persistent overrides.

The full demo is now independent of the MacBook runtime. Mock inference, the development trusted setup, ephemeral ledger resets, and the separate plaintext Mongo history store remain explicit limitations. This verification covers the deployed flows and changed integration; it is not a rerun of the full multi-profile qualification suite or a production-readiness claim.
