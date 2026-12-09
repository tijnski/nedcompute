# Portal UI integration — 9 December 2026

Base: `69ae63f90f9913ba39a94518ae408ff47bc1d5f4`. Branch: `hackathon/portal-ui-20261209`.

## Implemented

- NetCompute branding with OneGov attribution; compact three-profile overview before the existing network view.
- Capability-driven optional native navigation to Computemarkt and Audit & privacy. The original seven SPA routes remain unchanged.
- Reads only advertised market/audit endpoints. Module values come from their actual summaries; timestamps remain tied to `as_of_ms`, independently of runtime polling. Manual refresh retries configuration and advertised modules. Failed module reads clear the previous summary values.
- Separate market credit summary on Verrekening and separate ZK audit summary on Veiligheid, with explicit record-clock/retention and cryptographic boundaries.
- Fair-share measures show active reservations, the actively borrowed subset, and completed work in the gateway accounting window independently; no addition of borrowed reservations to completed work.
- Chosen local routes no longer claim completed execution. Neutral runtime aggregate provenance distinguishes configured live attempts from completed producer-reported responses.
- Snapshot ageing/outages reach overview cards, provider-ready counts and the evidence ladder. Missing recent provider observations do not become zero capacity or confirmed readiness.
- Shared CSS supports the backend-owned `.document-portal` pages without JavaScript, including visible mobile navigation.

## Verification observed

- `node --check` passed for app.js, views.js, network.js and lib.js.
- `git diff --check` passed.
- Static HTML inspection passed: unique IDs, all seven existing page paths, optional market/audit links hidden until configuration is known.
- Browser and combined gateway qualification are owned by the CI/integrator agent and have not yet been claimed for this UI revision.

## Integration dependency

The integrator-approved `/api/config` contract is `{source, profile, capabilities: {market, audit}}`; the backend agent owns server/SSR implementation and validation. The frozen snapshot schema is unchanged. The CI agent owns regression updates and received stable DOM IDs and semantic labels. This branch changes only the six assigned frontend assets and this worklog; no live provider call, workflow, dependency or backend mutation was introduced.

## Timestamp contract follow-up

Removed the extra JavaScript Date-range restriction on capability `as_of_ms`. The existing summary contract accepts all nonnegative safe integers. Values outside the calendar range now render as their exact integer milliseconds, without a fabricated `datetime` attribute; normal timestamps keep the ISO attribute and formatted date.

Observed static source checks: epoch timestamp formats correctly, `Number.MAX_SAFE_INTEGER` renders exactly as `9007199254740991 ms (Unix-tijd)` without `datetime`, null stays unknown, and the complete configuration accepts safe-integer timestamps beyond Date's range. JavaScript syntax and diff whitespace checks passed. No server, browser, gateway or provider run was used for this follow-up.
