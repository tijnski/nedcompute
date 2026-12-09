# Release qualification on aef7b9a

Executed source revision `aef7b9a689f1e3a05a4d077a0f1c372442902a34` on 9 December 2026 in an isolated clean worktree on the MacBook Pro M3 Pro (arm64). The environment was installed from [the pinned qualification requirements](../../../tooling/requirements-qualification.txt) with Python 3.14.6. Loopback hybrid TLS used OpenSSL 3.6.4.

| Check | Observed result |
|---|---|
| Tooling, runtime, scheduler, PQ, evaluation | 302 passed, 0 skipped |
| Distributed trust | 22 passed |
| Chromium | Actual mock runtime and dashboard proxy, fixture/contract validation, government UI accessibility checks and native evaluation view passed |
| Static analysis | Tooling Ruff and curated Python static checks passed |
| Dependency audit | The installed third-party version set returned no known vulnerabilities |
| Secret scan | Gitleaks reported no leaks across the 50 commits reachable from this revision |
| Evaluation | Six scenarios, three modes, eighteen reports verified and regenerated with byte-identical comparison scores and evaluation artifacts |
| Demo | Four gateways, local and remote mock execution, local-only refusal, authenticated capacity lookup, gateway failure/restart, dashboard schema and report validation, synthetic signed receipts and hybrid checkpoint quorum passed |
| Offline confirmation | The demo passed with a macOS sandbox denying non-loopback connections. A non-loopback connection probe confirmed the denial. |

Run `tooling/scripts/qualify.sh` from the exact clean revision to reproduce the local suite. Run `.venv/bin/python -m submissions.fairshare.demo --check-only` for the demo. This evidence applies to simulated and synthetic capabilities. [Generated reports](scenarios/comparison.json) · [Google Cloud job for this revision](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48282508736)
