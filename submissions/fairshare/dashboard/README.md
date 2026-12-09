# NetCompute | Overheid Inferentie Netwerk

**Independent Dutch-language hackathon prototype; not an official government service.**

A local portal on the frozen snapshot contract 0.1.0. Four independent organisational gateways keep their own policy and capacity. The seven gateway pages are read-only and receive only sanitised operational metadata; they never schedule, submit requests or call GreenPT. Pages that a launcher mounts can accept one bounded POST each, as described below.

The portal has seven gateway pages: Overzicht, Organisaties, Capaciteit, Routering, Verrekening, Veiligheid and Over dit netwerk. Depending on the launcher the portal additionally exposes Computemarkt, Audit & privacy, Rekeninfrastructuur, Live demo, Verkenner and Inference-audit with the same navigation and identity. Three routes accept one bounded POST each, only when their backend is mounted: the live job request, the content request of the inference-audit page and the local compute run. The overview discovers the market, audit and live capabilities through `/api/config` and reads the separate recorded summaries. [Discovery and interpretation contract](../contracts/portal.md)

The screenshots and measured UI checks below record the earlier seven-page presentation; new qualification records identify the revision they exercised.

![Earlier overview, synthetic fixture](evidence/portal/desktop-overzicht.png)

## Start

From the repository root, Python 3.10+ and no other runtime dependency:

~~~bash
python3 submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 --source fixture
~~~

Open http://127.0.0.1:8033/. The fixture is loaded from the shared contract directory with its original timestamp and a permanent synthetic label. It is not a recorded run.

Runtime (Agent 2 documented the snapshot GET; the ministry gateway port is 8101 from data/network.yaml when all four gateways start with default ports):

~~~bash
python3 submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 --source runtime --runtime-url http://127.0.0.1:8101
~~~

Two optional local evidence sources can be added to either command. Both are read once at start, checked, and served as a bounded summary on their own read-only GET. Neither is merged into the snapshot.

~~~bash
python3 submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 --source fixture \
  --evaluation-dir evidence/integration/aef7b9a/scenarios \
  --security-evidence-dir evidence/post_quantum
~~~

Without these options the portal says "niet ingeladen" in the matching sections. It never substitutes other data.

## Backend profiles and current presentation

Use the root [profile commands](../../../README.md#additional-demo-profiles) to start the real mock market or audit demonstration and its portal. The standalone fixture command above does not create either ledger. The main navigation adds only capabilities actually mounted by the server; Overview, Verrekening and Veiligheid use their recorded data rather than inferring it from gateway token/cost fields.

Market figures are internal credits, and audit figures are approved aggregates/proof metadata. Their fixed observation times do not become current when runtime polling refreshes. An unavailable source has an explicit status; missing balances, proofs and usage remain unknown. The audit demo labels its injected retention clock and the managed vault scope.

The Security page labels the four existing synthetic validator organisation IDs with the organisations from the [challenge brief](../../../CHALLENGE.md): Provincie Zuid-Holland (provincie), MinBZK (ministerie), VNG (gemeenten) and Belastingdienst (uitvoering). These mock organisation labels are presentation-only, not a claim of actual participation or endorsement. The market page displays labels only for validator IDs present in its summary, retaining the technical IDs. Audit and market links lead to the illustrative roster. The validator count, quorum, receipts and operational API payloads remain unchanged. No individual names are displayed.

The capacity view separates outstanding reservations, the borrowed part of those reservations, and completed work in the accounting window. The network view labels chosen routes rather than implying completed execution. Aggregate runtime provenance is neutral; individual attempts distinguish mock execution, live configuration and completed provider-reported results. Source age also updates the status cards and evidence ladder.

### Live demonstration pages

A launcher that owns a running session can mount it with `make_handler(..., live=session)`; the root [live demo command](../../../README.md#live-demo-one-job-through-the-whole-system) does so. Only then the navigation gains **Live demo** (`/demo`) and **Verkenner** (`/verkenner`), served from `live_view.py` and filled by `live.js`. `/demo` submits one synthetic job with four fixed choices through the live session's writable route and follows its nine steps; `/verkenner` lists the certified blocks and transactions of the session's market and audit ledgers. Every backend answer is reduced to the closed `netcompute-live/v1` names before it is served. The two pages are labelled "Live demonstratie" instead of "Alleen lezen"; the seven gateway pages and the recorded market and audit pages stay read-only, and without a session these pages and routes do not exist. The inference-audit and compute pages have one writable route each when their own backend is mounted. [Contract](../contracts/portal.md#live-demonstration-profile) · `python test_live_view.py` checks both pages with a synthetic backend.

A launcher can also mount a read-only auction view with `make_handler(..., auction=AuctionView(backend))`: the navigation gains **Veiling** (`/veiling`), served from `auction_view.py` and filled by `auction.js`, which polls `GET /api/auction/v1/state` once per second. Every answer is rebuilt from the closed `netcompute-auction/v1` allowlist, a failing backend gives a fixed 503 and the page then clears its numbers. The page shows synthetic demo data, has no writable route, and without the backend it does not exist. `python test_auction_view.py` checks it with a synthetic backend.

## Preserved gateway behaviour

The portal originated as a presentation layer on Agent 3's dashboard (`0e766d3`). The following gateway and evidence boundaries remain in place:

- The loopback server forwards only `GET /demo/v1/snapshot` of the configured origin, without redirects, credentials or environment proxy, with a three-second inactivity timeout. It validates against the frozen schema, fails closed on unknown schema keywords, and rejects additional fields, runtime fixtures, duplicate JSON keys, malformed UTC timestamps, invalid Unicode and integers outside the browser's safe range. The Host header must be the local origin. Non-GET methods return 405, except the three writable routes named above when their backend is mounted.
- No silent fallback. A failed refresh keeps the last snapshot and labels it stale; a first-load failure shows "Onbekend", never zeros or fixture data.
- Runtime snapshots refresh every five seconds; polling can be paused; manual refresh and freshness ageing keep working.
- Origin and mode filters affect attempt records, routing decisions and token/cost rows, not the network counts. The route matrix groups chosen, excluded and refused decision records by destination owner; an unreported cell implies no policy judgement.
- The optional `--evaluation-dir` adapter (`evaluation_view.py`) and `GET /api/evaluation` are Agent 3's, unchanged.
- The response headers, including `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'`, are unchanged. The portal has no inline script or style, loads nothing from another origin and ships no font or image files apart from its own SVG favicon.

`server.py` serves the seven gateway page paths from the static shell and a fixed asset allow-list. Configured market/audit views and their summary APIs are separate, validated read-only routes; the live, inference-audit and compute pages are mounted only by their launchers. `/api/config` advertises their availability, profile and recorded observation time. Unknown routes and unconfigured module routes remain 404.

## Design

### Research

Before designing, ten Dutch public-sector sites were opened in Chrome (headless, 1440 px and 390 px) and studied from screenshots and computed styles: rijksoverheid.nl, rijkshuisstijl.nl, nldesignsystem.nl, rijksfinancien.nl, dashboardklimaatbeleid.nl, cbs.nl, ncsc.nl, digitaleoverheid.nl, rijkswaterstaat.nl and logius.nl. rijkshuisstijl.nl sits behind a login, so only its public sign-in page was seen.

| Observed | Where | Used here as |
| --- | --- | --- |
| A full-width institutional colour bar carries navigation; surfaces are flat and square-cornered | Rijksoverheid, Rijksfinanciën, Digitale Overheid | Navy navigation bar, 2 px radius at most, no shadows or gradients |
| Site name with an italic serif payoff | Digitale Overheid | The OneGov lockup: name plus "Gedeelde rekenkracht, eigen zeggenschap" in an italic serif |
| Hairline tables, right-aligned figures, light-blue filter panels | Rijksfinanciën | Tables with a 2 px navy top rule and hairlines; filter panel on a pale blue field |
| Chart panel = title, unit line, plot, source line; hatching for values that are not measured | Dashboard Klimaatbeleid | Every chart has a unit line and a source line; fill texture names the evidence class |
| Chevron link lists as wayfinding | Rijksoverheid | "Verder in dit portaal" |
| Large body text, underlined links, explicit focus rings | NL Design System | 17 px body, links always underlined, 3 px focus ring on every stop |
| A status panel that states what is and is not wrong | Logius | The persistent source bar and the "Wel / Niet" boundary on Veiligheid |

The OneGov identity is original. It uses no Rijkswapen, no government logo, no ribbon, and none of the restricted Rijksoverheid typefaces. Every page carries a "Prototype" strip.

### Tokens

All colour, type and spacing values are custom properties on `:root` in `style.css`.

- **Colour.** Ink `#16202c`, muted `#4a5868`, navy `#0c2340`, blue `#174a86`, paper `#f2f5f9`, soft `#e3ecf5`, lines `#c9d5e2` / `#6f8499`. Status: good `#1c6238`, warning `#754a00`, bad `#981b23`, each with a tint. Focus `#a84300` on light surfaces, `#ffcf66` on navy.
- **Data marks.** Route kinds: local `#1d4f91`, federation `#2f7fd1`, EU cloud `#008f6b`. Routing modes: naive `#c27a12`, coordinated `#2f7fd1`, fair-share `#1d4f91`. Both sets pass an automated colour-vision check (adjacent-pair separation for protan, deutan and normal vision, 3:1 against white). Refused and excluded use the status red with a dashed line and a stop mark, never colour alone.
- **Type.** Interface in a humanist sans stack (`Seravek, "Gill Sans Nova", Ubuntu, Calibri, …`), editorial lines in a transitional serif stack (`Charter, "Bitstream Charter", "Sitka Text", Cambria, …`). These are system faces: no font files, no licence question, no extra request. On macOS that is Seravek and Charter; on Windows, Calibri and Cambria. A six-step scale from 14 px to 38 px.
- **Space.** A 4 px base in eight steps; one 76 rem page column; one easing curve and two durations.
- **Icons.** One set of 20 line icons on a 20 px grid with a 1.6 px stroke, defined once as SVG symbols.

### Evidence classes

The portal never mixes kinds of evidence. Each has a label and a fill texture that repeats in every chart:

| Class | Texture | Meaning |
| --- | --- | --- |
| Fixture | diagonal hatch | Synthetic example data; nothing was executed |
| Simulatie | slotted (15-minute slots) | Saved offline simulation with fictional reference work |
| Mock-runtime | solid mid blue | Real gateways and admission; model execution is mocked |
| Live gemeld | solid navy | A completed attempt with a producer-reported provider response; not independently verified |
| Opgenomen testbewijs | solid slate | Locally run security tests on synthetic data; hashes re-checked by the portal |

The overview shows these as a ladder with the current state of each. "Over dit netwerk" explains what each class does not prove.

### Network view

Four organisation blocks sit inside a federation zone, each with its own gateway bar and local capacity. The EU cloud sits below a dashed boundary. There is no hub: routes run from gateway to gateway through one central channel, as orthogonal lines.

- Routes are drawn only from decision records in the snapshot: chosen (solid, arrowhead), excluded (thin dashed red, stop mark) and refused (red, stop mark). Records with the same origin, destination and kind are one line with a count. What is not reported is not drawn.
- A gateway bar grows with the number of routes that use it.
- Selecting an organisation or a route dims the rest and explains it in the side panel, down to the decision records. A segmented control filters by kind. The same data is available as a table.
- "Speel route af" replays one chosen route once (900 ms). It is started by the reader, labelled as an illustration, and disabled under reduced motion. Nothing moves on its own.
- Below 832 px the blocks stack and the routes run in a rail on the right.

### Motion

- Page change: a 200 ms cross-fade of the content area only (View Transitions, where supported).
- Capacity bars move from their previous width to the new one (600 ms) when a refreshed snapshot reports a different value.
- Disclosure chevrons, selection and hover use 180 ms transitions.
- `prefers-reduced-motion: reduce` turns all of this off, including when the preference changes during use.

## Security evidence source

`security_view.py` reads a local copy of Agent 6's `evidence/post_quantum` directory, named by the operator with `--security-evidence-dir`, and serves an allow-listed summary on `GET /api/security`.

- It recomputes the SHA-256 of every file the two manifests list and refuses the whole set on any mismatch, missing file or unlisted file.
- It also refuses evidence that is internally consistent but would make the page say something untrue: a "hybrid" handshake that did not negotiate `X25519MLKEM768` on TLS 1.3, a downgrade pairing that completed, a tampered receipt that was accepted, an impossible quorum, an unknown case name, a non-finite number, or free text that is not short printable ASCII.
- Paths, commands and unlisted keys never reach the browser. The audit continuation (`audit_v2`) is optional.
- A refusal returns 502 with a fixed message; the page then shows "Beveiligingsbewijs geweigerd" and the three sections stay "Niet beschikbaar".

Matching hashes show that the files belong to the manifest. They do not authenticate the manifest, replay the tests, or say anything about a running gateway, GreenPT or production cryptography. The page states this, keeps "Geen quantumveilige status toegekend" visible in every state, and renders the secure mock gateway’s receipt and checkpoint summary in a separate runtime card when the snapshot supplies it.

## Historical before / after

| | Before | After |
| --- | --- | --- |
| Desktop | [Agent 3 baseline](evidence/fixture-wide.png), [first UI layer](evidence/government-ui/desktop.png) | [Portal overview](evidence/portal/desktop-overzicht.png) |
| Mobile | [Agent 3 baseline](evidence/fixture-narrow.png), [first UI layer](evidence/government-ui/mobile.png) | [390 px](evidence/portal/mobile-overzicht.png), [network rail](evidence/portal/mobile-network-rail.png), [320 px](evidence/portal/mobile-320-overzicht.png) |
| Security | [Three times "Niet beschikbaar"](evidence/government-ui/security-evidence.png) | [Recorded evidence, hashes checked](evidence/portal/evidence-security.png) |

Side by side: [desktop](evidence/portal/before-after-desktop.png), [mobile](evidence/portal/before-after-mobile.png), [security](evidence/portal/before-after-security.png).

![Before and after, desktop](evidence/portal/before-after-desktop.png)

The original Agent 3 screenshots in `evidence/` and the first UI layer's in `evidence/government-ui/` are unchanged. Everything from this layer is in `evidence/portal/`.

### Screenshots

Desktop, 1440 px, synthetic fixture: [Overzicht](evidence/portal/desktop-overzicht-full.png) · [Organisaties](evidence/portal/desktop-organisaties-full.png) · [Capaciteit](evidence/portal/desktop-capaciteit-full.png) · [Routering](evidence/portal/desktop-routering-full.png) · [Verrekening](evidence/portal/desktop-verrekening-full.png) · [Veiligheid](evidence/portal/desktop-veiligheid-full.png) · [Over dit netwerk](evidence/portal/desktop-over-full.png)

Mobile, 390 px: [Overzicht](evidence/portal/mobile-overzicht-full.png) · [Capaciteit](evidence/portal/mobile-capaciteit-full.png) · [Routering](evidence/portal/mobile-routering-full.png) · [Veiligheid](evidence/portal/mobile-veiligheid-full.png). Tablet, 768 px: [Overzicht](evidence/portal/tablet-overzicht.png) · [Capaciteit](evidence/portal/tablet-capaciteit.png)

Interaction: [organisation selected](evidence/portal/network-organisation-selected.png) · [route replay in progress](evidence/portal/network-route-replay.png)

With the two evidence sources loaded: [overview with ladder](evidence/portal/evidence-overview-full.png) · [scenario comparison](evidence/portal/evidence-scenario-comparison.png) · [per organisation](evidence/portal/evidence-scenario-by-organisation.png) · [security](evidence/portal/evidence-security-full.png) · [settlement steps](evidence/portal/evidence-settlement-full.png)

Runtime: [actual mock gateways, desktop](evidence/portal/runtime-real-mock-wide.png) · [routes](evidence/portal/runtime-real-mock-routes.png) · [mobile](evidence/portal/runtime-real-mock-mobile.png). Files named `runtime-controlled-*`, `runtime-mock-overview`, `runtime-empty`, `runtime-stale` and `runtime-outage-retained` show a controlled loopback test payload, not a provider run: [dense network](evidence/portal/runtime-controlled-dense-network.png) · [dense capacity](evidence/portal/runtime-controlled-dense-capacity.png) · [stale](evidence/portal/runtime-stale.png) · [outage, snapshot retained](evidence/portal/runtime-outage-retained.png) · [unreachable](evidence/portal/runtime-unreachable.png)

## Tests

Set up once (isolated; uses Google Chrome on macOS if installed, otherwise `python -m playwright install chromium`):

~~~bash
python3 -m venv /tmp/onegov-dashboard-tests
/tmp/onegov-dashboard-tests/bin/python -m pip install playwright jsonschema axe-playwright-python pyyaml
cd submissions/fairshare/dashboard
export PYTHONDONTWRITEBYTECODE=1 py=/tmp/onegov-dashboard-tests/bin/python
~~~

| Suite | Command | Observed |
| --- | --- | --- |
| Inherited regression (Agent 3's assertions, adapted to page navigation) | `$py -u test_dashboard.py` | [24 checks passed](evidence/portal/regression-results.txt) |
| Portal UI, interaction, accessibility | `$py -u test_government_ui.py --evaluation-dir … --security-evidence-dir …` | [20 checks passed](evidence/portal/ui-test-results.txt) |
| Security-evidence adapter | `$py -u test_security_view.py --security-evidence-dir …` | [7 checks passed](evidence/portal/security-view-results.txt) |
| Saved simulation adapter (inherited) | `$py -u test_evaluation_view.py --evaluation-dir … --evidence-revision ce12e018…` | [13 checks passed](evidence/portal/evaluation-view-results.txt) |
| Actual mock runtime consumer preflight (inherited) | see below | [passed](evidence/portal/runtime-preflight.txt) |

Observed on macOS, headless Chromium 158.0.8127.108, 9 December 2026. The evidence directories were the exports shown under Start; the inherited evaluation test used `evidence/evaluation/scenarios` from the same integration export.

What the regression suite still proves against the new interface: fixture and runtime rendering, null and empty data, injected markup rendered as text, stale and future timestamps, missing and extra fields, malformed JSON and encoding, redirects, upstream 503 with the previous snapshot kept and labelled, automatic recovery by polling with the filter kept, timeout, unreachable runtime on first load, read-only routes and foreign Host. The `live`-shaped record in it is synthetic test data, not a provider response.

The preflight is a source-export check, not a merge:

~~~bash
git fetch origin hackathon/runtime-greenpt hackathon/scheduler
runtime=39ab2cc932ad3d3b0eb414c74b5be98167d97722
scheduler=3141166ff4871338838253005315163ee4e43cf1
tree=$(mktemp -d)
git archive "$runtime" | tar -xf - -C "$tree"
git archive "$scheduler" data/policy.yaml data/schemas/policy.schema.json \
  tooling/inferentienet/admission.py tooling/inferentienet/model.py \
  tooling/inferentienet/router.py tooling/inferentienet/simulate.py | tar -xf - -C "$tree"
$py -u test_runtime_preflight.py --source-tree "$tree" --scheduler-revision "$scheduler" --runtime-revision "$runtime"
~~~

It starts the four actual strict mock gateways with the real admission module on loopback, makes four synthetic requests, validates the producer's snapshot and renders it in the portal. Observed: 3 completed and 1 rejected attempt, 4 organisations, 5 providers, GreenPT unconfigured, no provider call. The runtime advertises `runtime-demo-0.1` although the catalogue is policy 0.2; the portal shows the producer's value.

### Accessibility

Target: WCAG 2.2 level AA. Checked automatically:

- axe-core (WCAG 2.0, 2.1 and 2.2 A and AA rules plus best practices): 0 violations on all seven pages at 1440 px and 390 px with every disclosure open, and on the pages with loaded evidence.
- Keyboard: skip link, visible focus ring on every stop, page change, disclosures and route replay by keyboard; focus moves to the new page's heading.
- Structure: one visible `h1` per page, landmarks, table row and column headers, labelled meters, text alternative for every chart, table view for the network and the charts.
- Contrast: 30 token pairs; lowest text pair 6.09:1, lowest non-text pair 3.45:1.
- Reflow: no horizontal page scroll at 320, 390, 768, 1024, 1440 and 1920 px on every page; targets at least 24 px, primary controls 44 px.
- Text at 200%, forced colours, and reduced motion.

Not done: a manual audit, screen-reader testing (VoiceOver, NVDA), Firefox and Safari, and real browser zoom at 400%. Keyboard use of the native select popup could not be exercised in headless Chromium. The system typefaces differ per operating system; only macOS rendering was inspected. Treat the result as "automated checks pass", not as a conformance claim.

### Size

Seven static files, 176 kB uncompressed in total (HTML 33, CSS 43, JavaScript 99, favicon 0.3). No framework, no build step, no third-party code in the browser.

## Three-minute jury demonstration

Start with both evidence sources loaded (command under Start). Fixture mode is enough; if a real mock runtime is running, use `--source runtime` and say so.

| Time | Page | Show and say |
| --- | --- | --- |
| 0:00–0:25 | Overzicht | Point at the "Prototype" strip and the source bar: "Dit is voorbeelddata, en het portaal zegt dat op elke pagina." Read the headline: shared capacity, own control, no central party that sees prompts. |
| 0:25–1:05 | Overzicht, network | Four organisations, each inside its own boundary with its own gateway; the EU cloud outside the dashed line. Click **Ministerie**: its routes light up. Click **Ministerie → Provincie**, then **Speel route af** once: "Een illustratie van één beslisrecord, geen live verkeer." Click the refused route: the policy stopped it before it left. |
| 1:05–1:35 | Capaciteit | Hatched bars mean fixture. Fair share: weights divide free room, an unused share can be borrowed. Scroll to **Scenariovergelijking**: three routing modes on the same workload. Choose **Drukke dag** per organisation: with fair-share three of four organisations keep 100% while the overloaded one drops. Say plainly that fair-share scores lower overall on the busy day; it protects the others. |
| 1:35–2:00 | Routering | Open one decision: route, reason code, excluded providers. Filter on one organisation; switch to **Verrekening** and show that the filter is kept. Unknown is shown as unknown, never zero; settlement is not available. |
| 2:00–2:40 | Veiligheid | "Wel / Niet": what the portal receives. Receipts: genuine accepted, tampered, replayed and PQ-less refused. Audit: three of four signatures. TLS: hybrid `X25519MLKEM768`, and no fallback to classical. Then the hash table: "Het portaal heeft de bestanden zelf nagerekend." Point at "Geen quantumveilige status toegekend." |
| 2:40–3:00 | Overzicht, ladder | Close on "Wat is aangetoond, en hoe sterk": fixture, simulation, mock runtime, live. State which rungs are on and that live provider evidence is not there yet. |

The jury portal uses mock execution and saved simulation reports. The separate [GreenPT EU smoke receipt](../runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json) records one live public synthetic request on GLM-5.3 Flash.

## Interpretation and limitations

- Records state mock or live independently of the fixture flag. Only a non-fixture, completed, live attempt with a `provider_response` measurement is shown as a producer-reported live response; the portal trusts the producer's sanitised metadata.
- Capacity is reference work units, not measured GPU occupancy; the physical GPU count stays unknown unless supplied. No TTFT or GPU saving is inferred.
- Attempt-state counts are counts of visible records; unique request IDs are counted separately. Neither is total offered workload. Shares show reported weights, reserved, served and borrowed RWU only; the lender is not in the contract.
- The snapshot has no measurement interval, comparable runs, complete workload accounting or independent cost source. Saved simulation reports are a separate source. Token source and tariff version are shown separately; no total is derived.
- Without `--evaluation-dir` the scenario section shows a fixed transcription of six values from `evidence/evaluation/scenarios/comparison.json` (evidence commit `ce12e018b65af00d8385934ef72288c251676358`, executed code `80ee24b789155c30e5b6216ab25bdc68afb38303`), labelled as such, with fair-share unavailable. If reports are loaded and refused, that transcription is hidden as well.
- The "Leeswijzer" under the per-organisation table is computed from the loaded reports: how many organisations do at least as well with fair-share as with naive, and which is lowest. It is a reading aid, not a conclusion about a real network.
- The security evidence is recorded test output on synthetic data from a separate module. The secure mock gateways independently issue hybrid receipts and checkpoint data. Cross-host custody and GreenPT post-quantum transport remain unqualified.
- HELD is not connected: a client adapter with fixture tests exists, is not wired into any gateway and has never been run against a HELD service. No real GreenPT connection, hardware or user data was involved in anything shown here.
