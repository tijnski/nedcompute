# Agent 7 — Government UI

Coordination claim: stacked on Agent 3 dashboard 8a121b1; Agent 3 owns the base dashboard and has pushed a reviewable implementation. Agent 7 edits dashboard presentation only on this separate branch; snapshot/schema/proxy and runtime logic remain intact. Agent 3/integrator: please review this stack separately; no changes to Agent 3 branch. No shared contract changes or unagreed security/evaluation feeds. A direct acknowledgement is not available; this worklog is the repository-defined coordination channel.

## Delivered UI stack

- Rebased the independent government-ui stack on the latest observed Agent 3 commit `dd63eaa15223626c89d33458b7f988b99a915f22`; original Agent 3 branch untouched. Preserved server, schema, filters, route matrix and sanitised read-only snapshot flow.
- Original OneGov identity, Dutch native navigation and semantic responsive layout; reusable design tokens, explicit prototype and data-source labels. Added source-qualified route preview and user-triggered 620 ms animation, reduced-motion support, pauseable runtime polling and separate evidence sections.
- Agent 4 comparison data: static transcription of six evaluated values at evidence commit `ce12e018b65af00d8385934ef72288c251676358`, executed code `80ee24b789155c30e5b6216ab25bdc68afb38303`; fair-share unavailable in that report. No new schema or independent security claims.
- All 24 inherited Chromium regression checks passed; all focused UI checks passed. Agent 7 screenshots and logs are separate from inherited evidence; desktop/mobile screenshots visually reviewed via RDC. Read the dashboard README for the three-minute jury flow, before/after links, test instructions, and limitations.

Outstanding: no direct Agent 3 acknowledgement available (coordination worklog recorded before modifications); Agents 5/6 sanitised receipt, audit and PQ evidence interface not received. Agent 2 real GreenPT/runtime evidence and fully integrated scheduler evaluation not tested here. Native select popup keyboard selection was inconclusive in headless macOS Chromium; label/focus and programmatic selection passed. No manual screen-reader, cross-browser or full WCAG 2.2 AA audit. No merge or publication.

## Portal redesign (9 December 2026)

Branch `hackathon/government-ui`. Restacked on Agent 3's latest commit by merging `origin/hackathon/dashboard` at `0e766d3` (the stack base, no other workstream) so the evaluation adapter and preflight test are present; conflicted presentation files were then replaced. No shared contract, schema, fixture or other agent's path was edited. Agent 3/integrator: please review as a stack on `0e766d3`.

- Research: opened the ten reference sites in headless Chrome at 1440 and 390 px (screenshots plus computed type and colour). The Claude-in-Chrome extension was not connected, so Playwright with the local Chrome was used. rijkshuisstijl.nl is behind a login; only its public sign-in page was seen. Findings and what each led to are in the dashboard README.
- Rebuilt the presentation as a seven-page portal with real paths, client-side page changes, one shared filter state and a persistent source bar. New files: `lib.js`, `network.js`, `views.js`, `favicon.svg`; `app.js`, `index.html` and `style.css` replaced. Vanilla ES modules, no build step, no third-party code in the browser, 176 kB uncompressed.
- Network view built from decision records only: organisation blocks with gateway bars, orthogonal routes through one channel, EU cloud below a boundary, selection, filter, table alternative and one user-started 900 ms replay. No autoplay.
- Evidence classes (fixture, simulation, mock runtime, live reported, recorded test evidence) with a fill texture each, an evidence ladder on the overview and an explanation page.
- `server.py`: fixed allow-lists for seven page paths and six assets; new optional `--security-evidence-dir` and `GET /api/security` via `security_view.py`, which re-hashes Agent 6's recorded evidence against its manifests and fails closed on mismatch or on self-consistent but misleading content. Response headers and the snapshot path are unchanged. This consumes Agent 6's evidence files as they are; it is not an agreed shared contract. Integrator: decide whether to keep it.
- Honest reading of the integrated evaluation (`evidence/integration/8afb969/scenarios`, exported, not merged): on drukke-dag fair-share scores 49.98% overall against 53.28% naive, while three of four organisations reach 100% and uitvoering drops from 36.02% to 29.18%. The portal shows both views and does not call fair-share a winner.

Observed, macOS, headless Chromium 158.0.8127.108, scratch virtualenv with playwright, jsonschema, axe-playwright-python and pyyaml:

- `test_dashboard.py`: 24 inherited checks passed (assertions kept; navigation adapted).
- `test_government_ui.py` with both evidence directories: 20 checks passed, including axe-core with 0 violations on seven pages at two widths, reflow at six widths, 200% text, forced colours, reduced motion, polling pause, animated capacity change and a dense controlled payload.
- `test_security_view.py`: 7 checks passed (5 integrity and 7 semantic refusal cases, endpoint and page states).
- `test_evaluation_view.py` on `evidence/evaluation/scenarios` (executed code 80ee24b): 13 checks passed.
- `test_runtime_preflight.py` on exported runtime 39ab2cc and scheduler 3141166: passed; 3 completed, 1 rejected, no provider call.

Outputs and screenshots are in `submissions/fairshare/dashboard/evidence/portal/`; earlier evidence directories are untouched. Before/after images, the three-minute jury flow and limits are in the dashboard README.

Not done or not verified: manual accessibility audit, screen readers, Firefox/Safari, real 400% browser zoom, native select popup by keyboard. Typography uses system faces (Seravek/Charter on macOS, Calibri/Cambria on Windows); only macOS rendering was inspected and no font files were added. No live GreenPT evidence exists in this portal. The security evidence is recorded synthetic test output, not gateway integration. The exported evidence was taken from the remote branches as fetched during this session; both branches have moved since, so re-export before a demo. No merge, no publication, no pull request.
