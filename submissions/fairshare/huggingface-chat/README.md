# Hugging Face Chat UI for the OneGov demo

This package builds the real [Hugging Face Chat UI](https://github.com/huggingface/chat-ui) at `/chat` and connects its server to NEDcompute's mandatory audited OpenAI gateway. It is a separate Node process with a dedicated MongoDB database; the existing portal reverse-proxies `/chat` without stripping that prefix.

Upstream is pinned to [`4c3e8dbcc6af77dea2f6703c0140349f194f4e61`](https://github.com/huggingface/chat-ui/tree/4c3e8dbcc6af77dea2f6703c0140349f194f4e61), package version 0.20.0, Apache-2.0. The source and dependencies stay in ignored `.runtime/chat-ui/`. The bootstrap uses the pinned upstream npm lockfile. Our explicit source modifications live in `patch_upstream.py` and `adapter.ts`; the patcher refuses unknown local edits and is idempotent.

The deployed portal is at [tijnhoorneman.com](https://tijnhoorneman.com/), with chat at [tijnhoorneman.com/chat/](https://tijnhoorneman.com/chat/). The complete demo runs on the Mac mini. See [macOS operations](ops/macos.md) for the supervised deployment, verified portfolio backup, diagnosis, and rollback.

## Build and start

Requirements: Git, Python 3.9+, Node 22.19+ (tested with Node 25.8.2 on macOS arm64), npm, and an isolated MongoDB deployment. No Hugging Face token or account is required.

From this directory:

```sh
python3 runtime.py build
python3 -m unittest -v test_runtime.py
node --test test_adapter.mjs
```

Copy `demo.env.example` to an operator-owned configuration directory. Set `OPENAI_API_KEY_FILE` to a mode-600 file containing the audited gateway credential. The launcher reads the file only on the server and never prints the credential. Set `ORIGIN` to the external scheme and host, without `/chat`. For the demo, defaults are loopback gateway port 8185, Mongo port 18193, chat port 18192, database `nedcompute_chat`, and origin `https://tijnhoorneman.com`.

```sh
python3 runtime.py check --env-file /absolute/private/demo.env
python3 runtime.py run --env-file /absolute/private/demo.env
```

`check` verifies the compiled build metadata, private credential file, gateway URL configuration, and actual MongoDB retention index. It does not send an inference request. `run` performs those checks before starting Node. Keep both database and chat listener private; the runtime requires the chat listener and audited gateway URL to use loopback.

`APP_BASE=/chat` is compiled into the build. The reverse proxy must preserve the complete path, support streaming responses, and send the public host/origin consistently. Preserve `/chat/_app/` assets and route `/chat`, `/chat/`, and all descendants to the service.

### Moving the native artifact

Build on the same OS/architecture as the deployment target. Copy these items from `.runtime/chat-ui/` together:

- `build/`
- `node_modules/`
- `package.json` and `package-lock.json`
- `nedcompute-build.json`
- Upstream `LICENSE`

Copy this integration package's `runtime.py`, `patch_upstream.py`, `adapter.ts`, and `upstream.json` together into a sibling operator-owned directory. Run with `--source /absolute/artifact/path`. The source Git checkout is not needed to run a built artifact. A native dependency installation cannot be reused across OS/CPU architectures.

## Demo behavior and limits

The UI identifies itself as **NEDcompute** and shows **“OneGov hackathon-demo · synthetische demo · voer geen persoonsgegevens in · antwoorden gesimuleerd of van een gehuurde GPU in of buiten de EU”**. The audited model `nedcompute-auto` runs the `secure_mock` backend: its conversation demonstrates the integration and audit flow, not a live model inference. The auction models answer with a demonstration engine when the operator configured one (`--demo-engines`): real model text from a rented GPU outside the EU, with the mock runtime's accounting and receipts unchanged; without it, or when it is unreachable, their answers are simulated too and say so.

The patch maintains the gateway's narrow contract:

- Requests contain only model, plain text messages, stream, max_tokens, and metadata. A chip at the bottom of the composer shows the current choice (for example "Auto · Gemiddeld") and opens a small upward panel with two sliders. The panel stays open while it is used and closes on a press outside it, on Escape and when the message is sent; it does not close when focus moves, because Safari moves focus to the form when a slider is pressed. **Speed** is the auction priority: Auto (the auction chooses the cheapest class that fits), Batch, Laag, Normaal or Spoed, at the price factors 0,25×, 0,6×, 1× and 1,5×. Only the automatic model takes this choice; it is sent as the narrowly validated `nedcompute.auction_speed` metadata, and not at all for Auto. A model that is named after a priority keeps that priority: its slider is locked and links to the automatic chat, the adapter sends no speed for it, and the API refuses a speed that contradicts it. **Length** is the output limit (`max_tokens` 64, 128 default, or 256): the demonstration engine is asked for one or two sentences, at most four sentences, or a few paragraphs, and writes no more than the limit; at Spoed the answer is always one short sentence and the length slider is locked. The market's existing permissions, credit ceilings and admission policy remain authoritative. Neither slider guarantees latency or sets provider reasoning effort. Preferences are session cookies shared across tabs. The side menu has no Models entry: the default model with the speed slider covers every priority, and a model's own page stays reachable by its address. Requests are limited to 16 messages, 16,000 UTF-8 bytes of message text, and 24 KiB of serialized JSON.
- `metadata.userID` is derived from Chat UI's authenticated database user ID, or its already-hashed anonymous session ID. `nedcompute.session` uses the conversation ID. The raw session cookie is never forwarded.
- The gateway credential remains server-side. The service credential is the authenticated gateway principal; browser metadata provides attribution, not proof of a separately authenticated human identity. Anonymous identity changes when that browser's session is cleared.
- OpenAI SDK retries are disabled. The non-HuggingChat profile disables the upstream provider fallback. An ambiguous failure is shown to the user rather than automatically reissuing a possibly executed request.
- No default system prompt is added; title generation is disabled, so starting a conversation does not trigger a second summarization request.
- MCP/tool execution is skipped at the server entry point. Uploads are rejected before file processing, and upload, MCP, sharing, model tuning, and transcription controls are hidden or disabled. Web-fetch and public sharing routes are blocked. The demo uses a fixed plain-text model profile.
- The gateway's SSE interface works with Chat UI. The current simulation backend buffers its answer; streaming UI behavior should not be described as proof of token-by-token live inference.

For a new deployment, use the dedicated MongoDB database. The launcher creates and awaits a **30-day TTL on conversation createdAt**, and refuses to start if a conflicting index prevents enforcement. Reading or updating a conversation does not extend its maximum age. MongoDB expires records asynchronously, so the TTL is not an exact wall-clock deletion guarantee.

**Chat UI adds its own MongoDB history store. That history is not encrypted by NEDcompute's audit-ledger encryption.** The conversation TTL does not make claims about gateway retention, MongoDB snapshots/backups, session and settings collections, or upstream operational event collections. Upload and sharing features are disabled to avoid creating their extra content stores. Protect the Mongo volume, document backup retention separately, and include it in any deletion procedure.

## Verification

The focused tests cover the allowed request envelope, the independent bounded speed and compute preferences, identity/session metadata, byte and message limits, blocked feature routes, private key-file handling, pin/base/patch metadata, patch idempotence, and preservation of unexpected local edits. `runtime.py build` writes source pin and patch digest metadata only after the actual Svelte/Vite Node build succeeds.

A complete deployment smoke test should open `/chat`, send a synthetic prompt, observe the answer and demo caveat, verify a corresponding gateway audit record, reload history, and confirm the gateway credential does not appear in client responses. Keep smoke-test prompts synthetic.

Auction chat answers carry one compact receipt and link to `/veiling/tx/<certified settlement digest>` when the auction has certified the corresponding settlement. The public detail page contains only the digest, block height, and transaction type of that synthetic demo profile. Audited (non-auction) jobs do not imply a public per-job market transaction. The new patch requires a clean pinned upstream checkout; do not overwrite an existing differently patched checkout. Rebuild Chat UI and reload the approved Caddy allowlist together with the gateway/portal changes.

### Challenge data classification

The composer exposes the four simplified classes from `data/policy.yaml`: Openbaar, Intern, Vertrouwelijk, Bijzonder. They are declarations, not automated inspection or official BIO2 ratings. The browser sends the chosen class as `nedcompute.classification`. The public auction accepts only Openbaar; the existing audited mock profile accepts only Intern. The other classes are visible but denied in free-text chat before reading the prompt body; use the existing `/demo` fixed synthetic scenario for the policy-routing demonstration. Start a new conversation and select a compatible model to change class: a MongoDB compare-and-set pins the accepted class per conversation to prevent replay under a different class. The gateway independently rejects an incompatible classification; the public chat cannot grant new routing privileges. Existing warnings and the prohibition on real sensitive/personal data remain. No claims of legal or production compliance are made.
