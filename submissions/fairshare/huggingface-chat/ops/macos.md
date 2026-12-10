# macOS demo operations

This guide describes the mini-hosted layout for the approved replacement of the
portfolio at `https://tijnhoorneman.com/`, with Hugging Face Chat UI retained at `/chat`.
The API returns **simulated model answers**. Record final cutover acceptance in the
deployment worklog; the configuration described here is not acceptance evidence.

## Mini-hosted topology

All paths below are relative to `/Users/tijnhoorneman/Sites/nedcompute-chat`.

| Component | Location or listener |
|---|---|
| Network launch agent | `gui/501/com.nedcompute.chat.network` on the Mac mini |
| Backend source | `backend/current` → `backend/releases/<12-character revision>`; `readlink backend/current` names the active one |
| Copied Python installation | `backend/runtime/python`: Python 3.15.2, OpenSSL 3.5.10 |
| Backend virtual environment | `backend/venv`; interpreter `backend/venv/bin/python` |
| Prebuilt prover | `backend/bin/zkaudit`, supplied through `ONEGOV_ZKAUDIT_BIN` |
| Private network state | `backend/state` |
| Audited API / public-profile portal | Loopback `8185/v1` / `8184` |
| Block-driven market | In the network process, started with `--auction`: a block every 500 ms, its own four validator processes, state in the process's scratch directory |
| Chat UI launch agent | `gui/501/com.nedcompute.chat.ui`, loopback `18192` |
| Chat release | `current` → `releases/hf-4c3e8dbcc6af-20261209` |
| Chat launcher / artifact | `current/runtime.py` / `current/upstream` |
| Private UI configuration | `config/demo.env`; credential `config/api.key` |
| MongoDB | Container `nedcompute-chat-mongo`, loopback `18193`, DB `nedcompute_chat` |

Both mini launch agents run as presenter UID 501; their plists are under
`/Users/tijnhoorneman/Library/LaunchAgents/`. The network agent runs the release's
`ops/serve-network.py` with `--local-ui-directory /Users/tijnhoorneman/Sites/nedcompute-chat`
`--public-portal` and `--auction`. The agent's process type is `Standard` with `Nice` 5:
under `Background` macOS throttles timers and disk writes, and the 500 ms blocks arrived
between 0.4 and 1 second apart. It rotates the API credential, installs it locally with
private permissions, and restarts only the Chat UI after API readiness.
The mini-hosted setup has no MacBook runtime or SSH-forwarding dependency.
The old MacBook network agent is unloaded with `bootout` and persistently disabled
with `launchctl disable`; its plist is retained for rollback. Keep it disabled:
starting the old remote supervisor would overwrite the mini's current API key.

## Start and diagnose

Run these checks on the **Mac mini**; SSH access from another machine is optional:

```sh
CHAT_ROOT=/Users/tijnhoorneman/Sites/nedcompute-chat
/Applications/Docker.app/Contents/Resources/bin/docker ps --filter name=nedcompute-chat-mongo
launchctl print gui/501/com.nedcompute.chat.network
launchctl print gui/501/com.nedcompute.chat.ui
/opt/homebrew/bin/python3 "$CHAT_ROOT/current/runtime.py" check --source "$CHAT_ROOT/current/upstream" --env-file "$CHAT_ROOT/config/demo.env"
curl --fail --silent --max-time 60 --output /dev/null http://127.0.0.1:18192/chat/
```

If the existing Mongo container is stopped, start it with `docker start nedcompute-chat-mongo`.
Retain its volume. The launcher check validates the build, private key file and
Mongo retention index without sending inference. Inspect `backend/state/network.log`,
`logs/ui.log`, and the launch agents' configured output logs without exposing credentials.
Wait for a real `/chat/` HTTP 200: `/chat` redirects with 308, and a listening socket
does not establish first-page readiness.

To restart the network, use `launchctl kickstart -k gui/501/com.nedcompute.chat.network`.
This resets the **ephemeral demo ledger generation**, rotates the API key and
restarts Chat UI; Mongo history survives independently. If only Chat UI is stopped,
use `launchctl kickstart -k gui/501/com.nedcompute.chat.ui`.
An unloaded agent must first be bootstrapped from its retained plist.

## Public routing and acceptance

The deployed Caddy configuration is
`/Users/tijnhoorneman/Sites/tijnhoorneman-showcase/Caddyfile`; the source template is
[Caddyfile.macos](Caddyfile.macos). Caddy listens on loopback `18190` behind the existing
Cloudflare tunnel. It serves the allowlisted NEDcompute portal pages at `/`, retains
`/chat` and `/chat/*`, and redirects `www` to the canonical hostname. The read-only auction
page needs `/veiling`, `/auction.js` and `/api/auction/v1/state` in that allowlist.
The header logo needs `/nedcompute-logo.svg` there (the white logo and the two marks are
allowed as well). A static file of the portal that is not in the allowlist answers 404 on the
public address while it works on the loopback port.

The edge cache in front of the host keeps files under `/chat/chatui/` for four hours
(`max-age=14400`); portal pages, scripts and logo files are not cached. A changed chat asset
therefore gets a new file name, as the mark did (`nedcompute-mark.svg`).

### Demonstration engine

| Component | Location or listener |
|---|---|
| Tunnel launch agent | `gui/501/com.nedcompute.gpu-tunnel`: SSH to the rented instance with the mini's own key in `~/.ssh/netcompute-vast-64968904/`, log in `logs/gpu-tunnel.log` |
| Engines through the tunnel | Loopback `18200` (GPU 0, Qwen3-8B), `18201` (GPU 1, Qwen2.5-Coder-7B), `18202` (telemetry) |
| Meters through the tunnel | Loopback `18203` (meter of GPU 0), `18204` (meter of GPU 1); each passes requests on to its engine |
| Meters on the GPU host | `/workspace/nedcompute-meter-20261210`: `run.sh` starts one meter per engine on loopback `22456` and `22457`; the signing keys are in `gpu0/` and `gpu1/` and never leave that host; `gpu*.public.json` are the public records |
| Private engine file | `config/engines.json`, mode 600: addresses, model names, bearer keys, which site each engine stands in for, and per engine the public record of its meter (`meter`: issuer and two public keys) |
| Network agent arguments | `--auction --demo-engines <engine file> --auction-budget 20000` |

Since 10 December 2026 the engine file lists four engines, in this order: two RTX 3080 Ti on a rented instance in Germany (`de0` Qwen3-8B for `min-rc1` and `prov-dc1`, `de1` Qwen2.5-Coder-7B for `uvo-rc1` and `gem-shared`), then the two RTX 5070 Ti in South Korea (`gpu0`, `gpu1`) without a site of their own, as a reserve. A request goes to the engine of its site first; an engine with four requests in flight, a paused one or an unreachable one yields to the next in the file. Each engine has its own `location` in the file, and every answer and the auction page say where the engine that wrote it is.

| German instance | Location or listener |
|---|---|
| Tunnel launch agent | `gui/501/com.nedcompute.gpu-tunnel-de`: SSH to the instance with the mini's own key, host key in `~/.ssh/netcompute-vast-65070268/known_hosts`, log in `logs/gpu-tunnel-de.log` |
| Through the tunnel | Loopback `18210` and `18211` (engines), `18212` (telemetry), `18213` and `18214` (meters `meter-de0`, `meter-de1`) |
| Meters on the instance | `/workspace/nedcompute-meter-20261210`, same layout and `run.sh` as on the Korean instance; keys in `de0/` and `de1/` |

The workers on that instance are those of the [German worker profile](../../../../docs/integration/DE_DUAL_GPU_VLLM.md) (another workstream); the regular scheduler still excludes them, and they serve only the auction's synthetic demonstration requests here.

The engines write the answer text of the auction's requests. With a meter in the engine file, the address of an engine is its meter's: the meter measures the tokens and signs a receipt on the GPU host, and the auction's ledger settles the job on that count. Without one, the charge is the mock runtime's estimate. Check them with `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18200/health` (and `18201`); `/veiling` shows what the service itself found, probed every thirty seconds.

- **Engines unreachable.** Nothing to do for the site: answers are simulated and labelled so, and real ones return by themselves when a probe succeeds.
- **Tunnel down while the instance runs.** `launchctl kickstart -k gui/501/com.nedcompute.gpu-tunnel`, then read `logs/gpu-tunnel.log`.
- **Instance restarted.** Start the workers on it as the [dual-GPU runbook](../../dual-gpu-vllm/README.md) describes (the staged weights are gone after a reboot). If its address or port changed, or its `authorized_keys` was reset, update the tunnel agent's arguments and add the mini's public key again; the host key must still match `known_hosts`.
- **Meters.** `curl -s http://127.0.0.1:18203/meter` shows a meter's public record and how many receipts it signed. The market reads the meters' public keys when it starts, so a new key (after `enroll` in an empty directory on the GPU host) needs the record copied into the engine file and a restart of the network agent. After a restart of the instance, start the engines first and then `/workspace/nedcompute-meter-20261210/run.sh`. `run.sh` starts whichever meter is not running and keeps it running; `run.sh restart` stops both and starts them again after new code, `run.sh status` shows what each says about itself. Do not stop them with a `pkill -f` on the module name: that also ends the loops and the shell that runs it. A meter that is gone makes its engine unreachable for the service; to run without meters, take `meter` out of the engine file, point `base_url` back at `18200` and `18201` and restart the network agent: answers are then real with estimated accounting.
- **Switching releases.** `config/deploy-release.sh <release id>` on this host backs up the engine file and the agents, points `backend/current` at the unpacked release, restarts the network agent and waits until the chat answers (about thirty seconds). `config/deploy-release.sh --rollback <release id> <backup directory>` restores the engine file and the agent of that backup with an older release.
- **Without the engines.** Remove `--demo-engines` and its value from the network agent's arguments, `bootout` and `bootstrap` the agent, and `bootout` the tunnel agent.

### GreenPT EU

| Component | Location |
|---|---|
| API key | `config/greenpt.key`, mode 600, one line; never in the repository, a log or the agent's arguments |
| Provider file | `config/greenpt-providers.yaml`, mode 600: a copy of `data/providers.yaml` with the owner's cap (EUR 20: EUR 5 per gateway), `verified_commercial_properties: [eu_jurisdiction, zdr]` and the reference of the owner's confirmation |
| Budget journal | `data/greenpt-budget/`, mode 700: one claimed allocation per gateway and start, never removed |
| Network agent arguments | `--greenpt-config`, `--greenpt-key-file`, `--greenpt-state-dir`, `--greenpt-check` |

At every start the four gateways check the model and the price at `https://api.eu.greenpt.ai/v1` and claim a new allocation; with `--greenpt-check` the service then sends the one fixed synthetic question once and writes counts and timing to `backend/state/network.log` ("GreenPT EU check: ..."). If anything fails, the log says "EU cloud provider not configured (...)" and the site runs without the provider. To run without GreenPT, take the four options out of the agent's arguments and restart it. Changing the cap means editing the provider file; the sum of the four budgets may not exceed `account_budget_eur`.

### Replacing the Chat UI build

A change to `patch_upstream.py`, `adapter.ts` or `upstream.json` needs a new build. On this host: make a new directory under `releases/`, copy `README.md`, `adapter.ts`, `patch_upstream.py`, `runtime.py` and `upstream.json` of the backend release into it, and run `nice -n 19 python3 runtime.py build --source <directory>/upstream` there with `/opt/homebrew/bin` first in `PATH` (about five minutes; it fetches the pinned source and its dependencies). Check it with `runtime.py check`, and on a side port with a private copy of `config/demo.env` in which `PORT` and `ORIGIN` are changed. Then point `current` at the new directory and `launchctl kickstart -k gui/501/com.nedcompute.chat.ui`. The previous directory stays for a rollback the same way. The builds of 10 December are `hf-4c3e8dbcc6af-20261210` (speed and compute controls) and `hf-4c3e8dbcc6af-20261210b` (with the data-class selector, live).

### What this host leaves out

The owner asked on 10 December 2026 for a site that a new visitor can take in: short, and showing what the running backend reports. The network agent's arguments say what is left out; take an argument away and restart the agent to bring that part back.

| Argument | Leaves out |
|---|---|
| `--hide-page /organisaties`, `/capaciteit`, `/routering`, `/verrekening`, `/veiligheid` | These pages from the menu, on every page. They stay reachable by their address. The menu keeps Overzicht, Chatdemo, Live demo, Verkenner, Veiling and Over dit netwerk. |
| `--hide-section profiles`, `guide` | On the home page: the three profile cards and the guide to the other pages. |
| `--hide-section network`, `ladder` | On the home page: the route map and the ladder of fixture, simulation, mock runtime and live. |
| `--hide-section comparison` | On `/capaciteit`: the scenario comparison, a fixed copy of earlier offline simulations, with its link in that page's table of contents. |
| `--hide-section auction-providers` | On `/veiling`: the table of the four organisations' configured capacity, which is configuration and not a measurement. |
| `--hide-section auction-notice` | On `/veiling`: the notice under the heading ("Synthetische demo: …"), at the owner's instruction of 10 December. The banner on every page and the line under the chat's message field stay. |

A section is named by its id, by the heading that labels it, or by its label. It stays in the document, marked hidden, so the page's scripts keep working; it is not displayed and not read out. Labels on the data itself are not touched: an attempt that a gateway executed with the mock runtime still says so. A name that is on none of the portal's pages, or a page the menu does not have, stops the service at start.

### The site's own wording

`--wording <file>` presents the same demonstration in this deployment's own words. The file is a JSON list of `[phrase, replacement]` pairs of plain text; the portal applies them, in order, to every page, script and JSON response it sends. The table for this host is in the repository: `submissions/fairshare/huggingface-chat/ops/wording-public-demo.json`.

- **What it does.** It replaces whole phrases of the pages, such as "Een fictieve medewerker" by "Een voorbeeldmedewerker". The honesty statements stay in other words: the banner still says the site is a hackathon prototype and no official government service, and the pages still say "synthetische demo", "voorbeelden" and "rekeneenheden zonder geldwaarde".
- **What it cannot do.** Neither side of a pair may contain a quote, a backslash, an angle bracket, a line break or a tab, and the list holds at most 200 pairs. A table that breaks those rules stops the service at start. It changes text only: page structure, scripts, digests and identifiers are served as they are, unless a pair happens to name such a text.
- **The chat's own lines.** The receipt under a chat answer and the engine's brief are written by the backend (`tooling/inferentienet/netcompute/auction.py`, `engine.py`); a backend release changes those, the table does not.
- **Logo and icon.** The header logo, the chat's logo and the SVG favicon are the owner's NEDcompute mark, with a white variant in dark mode. The files live in `submissions/fairshare/dashboard/` (portal) and `submissions/fairshare/huggingface-chat/assets/` (chat); `patch_upstream.py` writes the chat's copies into `static/chatui/` at build time. The PNG app icons and `favicon.ico` of the chat are still the upstream Chat UI defaults.

To change the wording: edit the JSON file, copy it to the backend release, and restart `com.nedcompute.chat.network`. A chat UI rebuild is only needed when the chat's own component texts change.

### Sections this host shows on the home page

The network agent is started with `--home-section security`: the section "Cryptografisch bewijs" of the Veiligheid page (the reported hybrid profile and the recorded evidence) is on the home page instead, in front of the guide to the other pages. The owner asked for that on 10 December 2026. The section keeps its markup and its ids; its link in the table of contents of the Veiligheid page is left out. A section that is already on the home page, a whole page, or a name that is no section stops the service at start.

### Security evidence

The portal's security page shows recorded cryptographic test evidence only when the network agent is started with `--security-evidence-dir <directory>` (on this host `config/security-evidence`). Record the directory on a machine that can run the full gate, from a clean checkout of the deployed commit, and copy it over:

```sh
PYTHONPATH=tooling:. .venv-secure/bin/python tooling/scripts/record_security_evidence.py --out <new directory> \
    --full-suite-junit <gate reports>/tests.xml --full-suite-command "tooling/scripts/qualify.sh"
```

The portal recomputes every hash when it starts. Evidence that does not match its manifests is refused and the page says so; without the option the cards read "Niet beschikbaar". The line "Accepted receipts N, covered by 3-of-4 checkpoints N" on the same page is not recorded: it is what the running gateway reports, and the live session takes a hybrid checkpoint after every accepted receipt.

The rental is paid by the hour from a prepaid balance that this host cannot read. To stop the charges, stop the instance in the provider's console; the site then serves simulated answers.

With `--auction` the API lists five more models, `nedcompute-veiling-automatisch`, `-spoed`,
`-normaal`, `-laag` and `-batch`. Chat UI reads the model list when it starts, which the
network agent triggers after every backend start. A message to one of those models is a bid
of one synthetic employee with a weekly limit of fictional credits (20,000 on this host, 2,000
without `--auction-budget`); a backend restart resets that ledger and the limit with it.

Keep the chat prefix, HTTPS forwarding and streaming behavior from the template.
The portal's public profile leaves inference-administration routes unmounted.
Keep `/gateway`, `/api/gateway/v1/*` and the OpenAI API private. Only the documented
fixed-choice synthetic-job POST is public; preserve its original-origin check and
the template's deliberate loopback Host/Origin forwarding.

```sh
/opt/homebrew/bin/caddy validate --config /Users/tijnhoorneman/Sites/tijnhoorneman-showcase/Caddyfile --adapter caddyfile
launchctl kickstart -k gui/501/com.tijnhoorneman.showcase.web
```

After activation, record root and `/chat/` responses, canonical `www`, portal data,
one synthetic conversation and its audit receipt, history reload, the simulation
label, and rejection of private routes in the deployment worklog.

## Portfolio backup and rollback

The verified portfolio backup is
`/Users/tijnhoorneman/Sites/backups/tijnhoorneman-portfolio-20261209-220242`:
**69 files verified**. Archive SHA-256:
`1ff2166bc6d0d38eba734e05c687a47621bc89d7e9ff693bac8665ff49de2c77`.
The original portfolio release remains in place. To restore it at `/`, prepare a
validated Caddy candidate using that retained release and backed-up configuration,
while preserving the working `/chat` route. Keep the dedicated backend running if
chat remains public; do not erase network state, the backup, or the Mongo volume.

## Storage limits

Mongo chat history is **plaintext**, separate from encrypted NEDcompute audit evidence.
The conversation TTL is 30 days from `createdAt`; deletion is asynchronous.
It does not cover backups, session/settings collections, or every operational collection.
Account for those copies in retention/deletion procedures. Persistent chat history does
not imply that the ephemeral demo ledger or mock inference is a production service.
