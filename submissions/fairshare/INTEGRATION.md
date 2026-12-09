# Integration plan

## Starting point

All four remote branches start at the same team bootstrap commit. The official starter history is preserved, with upstream baseline `c81608da3e368592b72e409346fea0f96d481634`.

Use a separate working directory per agent. Example from a clone whose working tree is clean:

```bash
git fetch origin
git worktree add ../onegov-agent-1 hackathon/scheduler
git worktree add ../onegov-agent-2 hackathon/runtime-greenpt
git worktree add ../onegov-agent-3 hackathon/dashboard
git worktree add ../onegov-agent-4 hackathon/evaluation-docs
```

Inspect `git worktree list` and `git branch --list` first. If only the remote branch exists, use `git worktree add -b <branch> <path> origin/<branch>`. If the branch is already checked out, use its existing designated directory after inspection. Do not reset another checkout. A separate clone is equally valid for independent cloud agents.

## Stable seams

| Producer | Consumer | Contract | Initial parallel path |
|---|---|---|---|
| Agent 1 | Agent 2 | `contracts/admission.md` | Agent 2 uses contract-shaped test doubles until the real pure module is integrated |
| Agent 2 | Agent 3 | `GET /demo/v1/snapshot`, `snapshot.schema.json` | Agent 3 uses `fixtures/snapshot.mock.json` |
| Agent 1 | Agent 4 | `contracts/evaluation.md` | Agent 4 measures existing baseline honestly and marks unavailable terminal data |
| Agent 2 | Agent 4 | Sanitised provider evidence from `contracts/backend.md` | Agent 4 prepares the evidence reader; live proof arrives only after a real call |

Tests with stubs establish the consumer contract, not full integration. Label that distinction in each handoff.

## Merge and verification order for the integrator

1. Review each branch's changed paths and worklog; reject cross-owner edits or invented evidence.
2. Integrate agent 1, then agent 2 into a temporary integration branch. Check pure admission and runtime check/reserve use exactly the same state and policy.
3. Integrate agent 3 and agent 4. Remove any temporary production-facing test stubs; fixture mode remains explicit and useful.
4. Run the existing starter gates plus focused added tests. Validate the real snapshot against the frozen schema. Run the agreed scenarios on this **combined commit**.
5. If credentials and a bounded demo budget are available, agent 2/integrator performs one live EU smoke test and records sanitised evidence. Missing credentials remain an explicit unverified item.
6. Agent 4 updates README evidence to the combined revision, actual commands and results. Links to planned/nonexistent evidence are not proof.
7. Keep this development repository private. Public release and official submission are later user decisions.

## Two-day scope order

P0: deterministic policy + fair-share admission; bounded gateway lifecycle; mock path; required GreenPT EU adapter; read-only demo dashboard; reproducible evaluation and clear README.

P1 only after P0 works: extra runtime tuning or a separate physical GPU experiment. HELD remains a documented future backend. Do not put blockchain, dynamic money settlement or a new central broker in the critical path.

Before the official 10 December 2026 14:00 Europe/Amsterdam submission cutoff, reserve time for combined checks, a 3-minute demo and the explicit public-release/submission decision. Read `EVENT.md` and the official brief for authoritative event requirements.
