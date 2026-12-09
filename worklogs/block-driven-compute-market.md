# Block-driven compute market handoff

The assignment uses isolated clone `Developer/onegov3-block-driven-compute-market` and branch `hackathon/block-driven-compute-market`. The repository was verified private. No publication, deployment, merge or official submission is part of this branch.

## Base and ownership

Selected `origin/hackathon/integration@b413677dfaa3b2603b299a272a729a66f7b68adb`. It includes the v1 market from `70e8460`, the confidential-audit profile, secure mock runtime and portal qualification changes. The release candidate `9f0fe4b` diverged by 45 commits from this tip. The live demo `dd24106` adds five commits in draft PR #7. The OpenAI audit gateway (#8), PQ votes (#11), encrypted blob ledger (#12), physical runtime (#6), dual vLLM (#10) and HELD (#9) are draft integrations with overlapping ledger/runtime surfaces. The standalone v2 profile needs none of those branches to run and imports none of their changes.

New owned code is under `tooling/inferentienet/block_market`, with its policy, tests, portal and evaluation in dedicated paths. The shared ledger change adds an opt-in post-transaction clearing callback and canonical ordering for its one consumer. The existing market runtime adapter accepts an optional deterministic native UUID while retaining the v1 identifier by default. Existing v1 and audit profiles keep their state transitions and wire format. Review the small shared ledger and runtime extension with the integrator before combining #7, #8 or #11; their versions of `chain.py` / runtime binding need explicit reconciliation.

## Observed issues and repairs

- The stock uv discovery did not locate the custom Python 3.15.2 executable. Pointing uv at the existing interpreter by path created the private qualification environment.
- Initial authenticated submissions returned 400 because the vault expects a 128-bit group tag. The bridge now derives the vault group from the chain job ID and retains the full 256-bit chain ID for settlement. Low, urgent and automatic local-only smoke requests then settled.
- Two early regression fixtures did not exercise the intended paths. The revoked-account fixture accidentally obtained eligible capacity; it now uses owner-only demand without a local offer. The competing returning-member fixture now leaves the high bidder above its entitlement instead of making both candidates under-entitlement.
- The first sustained run reused an offer's original start timestamp after the freshness bound. Outage and recovery now sign a fresh start time for each new offer version.
- The sustained reproduction stalled at height 58 when a state with 20 settled jobs and five queued transactions crossed the inherited 64 KiB signing-envelope limit. Replaying the exact candidate independently raised `wire_too_large` when committing the state root. V2 now uses a separate bounded canonical persistence codec for state and blocks; validator votes and individual transactions keep the wire limit. A regression builds a candidate with a state larger than 64 KiB.
