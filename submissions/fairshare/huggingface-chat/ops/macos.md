# macOS demo operations

This is a supervised two-host OneGov demo using pinned Hugging Face Chat UI.
The audited API currently returns **simulated model answers**. It is not a production service.
Keep the MacBook awake, online, and connected to the Mac mini for the presentation.

## Topology

| Component | Host and location |
|---|---|
| Network supervisor | MacBook: `gui/501/com.nedcompute.chat.network` |
| Repository | `/Users/tijnhoorneman/Developer/onegov3-huggingface-chat` |
| Supervisor script | Repository `submissions/fairshare/huggingface-chat/ops/serve-network.py` |
| Secure interpreter | `/Users/tijnhoorneman/Developer/onegov3-openai-audit-gateway/.venv-secure/bin/python` |
| Private network state | `/Users/tijnhoorneman/Library/Application Support/NEDcompute/chat-demo` |
| Audited API / private portal | MacBook loopback `8185/v1` / `8184` |
| SSH reverse forwarding | Mini loopback `8185` → MacBook loopback `8185` |
| Chat UI service | Mini: `gui/501/com.nedcompute.chat.ui`, loopback `18192` |
| Chat installation | Mini: `/Users/tijnhoorneman/Sites/nedcompute-chat` |
| Current release | `current` → `releases/hf-4c3e8dbcc6af-20261209` |
| Chat runtime / artifact | `current/runtime.py` / `current/upstream` |
| Private configuration | `config/demo.env`; credential in `config/api.key` |
| MongoDB | Mini container `nedcompute-chat-mongo`, loopback `18193`, DB `nedcompute_chat` |
| Public route | `https://tijnhoorneman.com/chat` through the existing showcase Caddy service |

Both launch agents use the presenter account, UID 501. Their plists live in
`/Users/tijnhoorneman/Library/LaunchAgents/`, named after their service labels.
The network supervisor rotates the API key, transfers it privately, restores the
SSH connection, and restarts only the Chat UI service after the connection is ready.
An API restart starts a fresh ephemeral ledger generation; Mongo conversations survive separately.

## Start and diagnose

On the **Mac mini**, accessed using `ssh mac-mini`, check Mongo first:

```sh
/Applications/Docker.app/Contents/Resources/bin/docker ps --filter name=nedcompute-chat-mongo
```

If this existing container is stopped, start it with `docker start nedcompute-chat-mongo`.
Do not create a replacement database or remove its volume during recovery.

On the **MacBook**, inspect or restart the loaded supervisor:

```sh
launchctl print gui/501/com.nedcompute.chat.network
launchctl kickstart -k gui/501/com.nedcompute.chat.network
```

Restarting the network resets its ephemeral demo state and rotates the key.
If the agent is unloaded, bootstrap its existing plist before using `kickstart`.
Inspect `supervisor.log` and `network.log` in the private network-state directory.
Do not paste credential files, environment contents, or unreviewed logs into tickets.

On the **mini**, inspect Chat UI and run its configuration/build/retention check:

```sh
launchctl print gui/501/com.nedcompute.chat.ui
cd /Users/tijnhoorneman/Sites/nedcompute-chat
/opt/homebrew/bin/python3 current/runtime.py check --source current/upstream --env-file config/demo.env
curl --fail --silent --max-time 60 --output /dev/null http://127.0.0.1:18192/chat/
```

The check does not send an inference request. UI diagnostics are in `logs/ui.log`.
Wait for an actual `/chat/` HTTP 200 after startup; `/chat` redirects with 308.
The first cold render took longer than 20 seconds in deployment, while warmed requests
completed in about 35 ms internally. A listening socket alone is not page readiness.
If the tunnel is healthy but the UI has stopped, use
`launchctl kickstart -k gui/501/com.nedcompute.chat.ui`.
A supervisor readiness message alone is insufficient: verify the remote API with its
credential kept inside the process, then verify the UI and one synthetic conversation.
Check browser reload/history, the simulation label, and the corresponding audit receipt.

## Public routing and rollback

The existing mini Caddy file is
`/Users/tijnhoorneman/Sites/tijnhoorneman-showcase/Caddyfile`.
Its site listens on loopback `18190`; the existing Cloudflare tunnel forwards the public host.
The chat matcher must cover exactly `/chat` and `/chat/*`, preserve that prefix,
proxy to `127.0.0.1:18192`, forward `X-Forwarded-Proto https`, and use `flush_interval -1`.
Retain the existing static root and fallback file server. Validate any candidate before activation.

```sh
/opt/homebrew/bin/caddy validate --config /Users/tijnhoorneman/Sites/tijnhoorneman-showcase/Caddyfile --adapter caddyfile
launchctl kickstart -k gui/501/com.tijnhoorneman.showcase.web
```

The Caddy admin API is disabled, so use the named launch agent after validation.
For rollback, remove only the chat matcher/proxy handle, validate, and restart that service.
Do not replace the entire file with a stale backup or change the showcase `current` symlink.
The pre-chat public root was 30,531 bytes, SHA-256
`8e10e38eced972f473e49b78858ed15c414e88e5543cd74fddc59859584fac7b`.
Confirm the public root remains identical and the chat route behaves as intended after activation or rollback.
After removing the route, the two dedicated chat launch agents may be unloaded;
retain their state and Mongo data unless deletion is explicitly intended.

## Storage limits

Mongo conversation history is **plaintext**, separate from encrypted NEDcompute audit evidence.
The dedicated database enforces a 30-day `createdAt` TTL; Mongo deletion is asynchronous.
The TTL does not cover backups, session/settings collections, or all upstream operational collections.
Protect the private data directory and account for those copies in any deletion procedure.
