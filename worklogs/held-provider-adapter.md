# Worklog: HELD provider adapter

Branch `hackathon/held-provider-adapter`, based on `hackathon/integration` at `b413677`. Draft PR against `hackathon/integration`. Not merged, not deployed. No request was sent to any HELD service or provider.

## Assignment

Owner's priority list of 9 December 2026, P1: "HELD-provideradapter".

## Finding before building

HELD inference is not reachable by an outside client today. In a local checkout of the HELD repositories:

- HELD Labs `services/held-realtime` has `POST /v1/command` with action `gpt:infer`. It streams JSON lines, needs a wallet-bound context of fourteen fields, a bearer capability and a recorded provider consent, listens on loopback only and is described as not production approved.
- The HELD protocol gateway dispatches inference as an internal compute job. Its client interface has no compute route and rejects every authentication.
- HELD's shared to-do list has "Inference API integration", "Compute billing + settlement" and the decision on eligible inference hardware open.

So the only honest adapter is a client for the realtime command, usable when the same operator runs that service on the same host.

## What was added

| Path | Content |
|---|---|
| `tooling/inferentienet/providers/held.py` | `HeldRealtimeBackend`, `validate_context` |
| `tooling/tests/test_held_backend.py` | 30 tests with a loopback fixture of the wire contract |
| `submissions/fairshare/held-adapter/README.md` | Status, contract, behaviour, what is missing |

Nothing existing was changed. The class is not exported from `providers/__init__.py` and nothing imports it.

## For the integrator and owners

- `tooling/inferentienet/providers/**` belongs to the runtime workstream. This adds one new file there and edits none.
- Wiring it into `gateway_runtime.py`, `data/network.yaml` or `data/providers.yaml` was deliberately not done: it needs the owner's HELD authority and a decision on accounting, see the README.

## Observed results

`tooling/scripts/qualify.sh` from a clean detached worktree of `37780e3`, exit status 0, on 9 December 2026 on an Apple M3 Pro with Python 3.15.2: Ruff and the curated static checks passed, Gitleaks found no leaks in 104 commits, `pip-audit` found no known vulnerabilities, 505 Python tests passed with 0 skipped (475 on the base plus 30 in `test_held_backend.py`), 22 trust tests passed, the scenario replay reproduced byte for byte, every browser check passed and the confidential-audit demonstration verified. That commit holds all code and documents; the commit after it only adds this record.

Not run: anything against a HELD service, a model server or a provider. The hosted workflows were not run.
