# Agent 10 independent review handoff

## Revision and ownership

- Branch `hackathon/red-team` began at `origin/hackathon/integration` revision `25d21918ed10f6e14c1af5c9f295081b64a55ee8`.
- Deliverables are under [red-team](../submissions/fairshare/red-team/README.md), plus this worklog. Browser scripts wrote generated screenshots during tests. They were saved to local scratch and the tracked evidence was restored before committing.
- No Critical finding was established in the scoped synthetic configuration. RT-01, RT-02 and RT-03 are High for any federation or confidential-workload release. RT-06 is an observed dashboard defect for routine failure handling. Owners should submit implementation fixes for independent exact-revision retest. No RT-06 fix was available in the reviewed integration head.

## Verification commands and receipts

Setup used CPython 3.14.6 on macOS arm64, OpenSSL 4.1.0, cryptography 50.0.2 and pytest 9.2.0. Dependencies were installed in the isolated worktree. Test application traffic was limited to in-process fixtures or ephemeral loopback listeners. Package downloads, advisory lookups and read-only GitHub CI metadata retrieval were separate.

```bash
uv venv --python 3.14.6 .venv
uv pip install --python .venv/bin/python -e 'tooling[dev]' \
  -r submissions/fairshare/post_quantum/requirements.txt
export PYTHONPATH="$PWD/tooling:$PWD"
.venv/bin/python -m pytest tooling/tests submissions/fairshare/trust/tests -q -rs
.venv/bin/python -m pytest submissions/fairshare/red-team/tests -q -rx
.venv/bin/python -m pytest submissions/fairshare/red-team/tests -k degrades_site --runxfail -q
.venv/bin/ruff check tooling
.venv/bin/ruff check --config tooling/pyproject.toml submissions/fairshare/red-team/tests
```

- Existing tooling and trust suite: **292 passed and 4,367 subtests passed**, no skips. This includes the opt-in hybrid TLS test. Ruff, demand generation check, generated LiteLLM config check and inherited loopback mock federation smoke passed.
- Independent suite: **6 passed, 1 strict expected failure**. Forcing the failure reports `uvo-rc1: ready with 2 unresolved execution slots`. The finite-grid oracle evaluates 4,800 combinations. The failure test owns no implementation files.
- Browser qualification: with Playwright 1.65.3 and local headless Google Chrome 158.0.8127.108, separately ran the tooling's `test_runtime_dashboard.py` with `ONEGOV_DASHBOARD_BROWSER_PYTHON` set and all four dashboard scripts as entry points. Fixture, government UI, evaluation view and actual strict mock preflight passed. The preflight observed three completions and one policy rejection, and the producer reported policy `0.2` and the reviewed revision. The first collection-only attempt lacked the optional Playwright package. The standalone scripts with CLI arguments were rerun with their documented inputs.

```bash
run_dir=$(mktemp -d)
.venv/bin/python submissions/fairshare/evaluation/run_scenarios.py \
  --scenario all --mode all --out "$run_dir"
.venv/bin/python submissions/fairshare/evaluation/verify_reports.py "$run_dir"
```

- All **nine** evaluated reports passed artifact hashes, denominator and outcomes verification. Busy-day on-time offered reference work was 53.28% naive, 51.71% coordinated and 49.98% fair-share. Ministry-outage results were 99.19%, 98.99% and 97.10%. The normal-day model yielded 100% in all modes. These are simulation outcomes from the matching revision and source inputs.
- Gitleaks 8.30.1 reported no hits from its 44-commit scan across the integration history supplied to it. Used `gitleaks git --log-opts '25d21918ed10f6e14c1af5c9f295081b64a55ee8 --full-history' --redact=100 --no-banner .` Rule-based coverage excludes secrets hidden from the scanned Git patches, including archive contents and runtime secret-store state.
- OSV Scanner 2.7.1 reported no known advisory matches in 29 resolved tooling/PQ dependency entries or 120 entries compiled from the optional LiteLLM requirements for Python 3.11. The sources were `uv pip freeze` excluding the editable project and `uv pip compile --python-version 3.11 gateways/litellm/requirements.txt`. Both resolved lists were scanned with `osv-scanner scan source --no-resolve --all-packages -L requirements.txt:<resolved-list>`. LiteLLM was resolved and scanned without execution. This covers the resolved Python packages, with platform binaries, operating system components and future advisory updates outside the result.
- Graphify indexed the code locally, without semantic upload. Its AST graph provided navigation and was cross-checked against source for all observations. Graph outputs stay outside the Git branch.

## CI and subsequent verification

- Exact SHA `25d2191`: the trusted Google Cloud workflow passed lint, tooling and post-quantum tests, distributed trust tests, evaluation regeneration and the mock smoke check. The default `validate` run stopped before steps with the account billing/spending annotation. [Trusted workflow](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48281378269) · [Default workflow](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48281389853).
- Earlier SHA `177c79c`: the trusted runner failed the combined tests on TLS rejection evidence. OpenSSL reported an unsuccessful handshake with no negotiated group, represented as `<NULL>`. The later revision normalises this output. The exact-head local TLS test and the exact-head trusted workflow both passed after the change. [Earlier run](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48279992123).
- The trusted workflow runs on the integration branch and its listed suites do not discover the Agent 10 directory. Run the independent command explicitly at future fix revisions. Close RT-06 when the unmarked assertion returns a degraded/unavailable status with the unknown reservations still held. Retest any future identity, durability or reconciliation fix against its revised contract and exact integration SHA.

### Follow-up on aef7b9a

- Fetched `aef7b9a689f1e3a05a4d077a0f1c372442902a34` after the initial review and tested it in a second detached worktree. The review branch retained its original base and took no implementation changes.
- Retested `test_combined_runtime.py`, `test_post_quantum_receipt_bridge.py`, `test_post_quantum_semantic.py` and `test_evaluation_contract.py` together. **50 passed**. The tested scope includes discovery identity, atomic receipt rollback and idempotency, persistent checkpoint tracking and evaluation reconciliation. The original security gaps for actual inference execution and production metering remain.
- Ran the same Agent 10 file against the new worktree by passing its absolute path to pytest with the new worktree's `PYTHONPATH`. **6 passed, 1 strict expected failure**. Forcing RT-06 again returned `uvo-rc1: ready with 2 unresolved execution slots`.
- Installed `-e tooling -r tooling/requirements-qualification.txt` using Python 3.14.6 and ran `bash tooling/scripts/qualify.sh` from the clean detached worktree. It exited 0 with **302 tooling tests and 22 trust tests passed**, no tooling skips, Chromium evidence, **18 verified scenario/mode reports** and byte-identical replay of their comparison and hashed artifacts. The offline demo verified real loopback listener stop and recovery in the same process, local-only refusal, automatic mock federation, dashboard schema and separate synthetic signed ledger proofs. The qualification scan reported no known advisory matches in the installed environment and no secret hits across its 50-commit scan.
- The busy-day fair-share simulation retained 53,617 native attempt records for 7,936 original chunks. Reported cost was missing for all 53,617 attempt records in this run. The on-time share remained 49.98%. This is evidence of modelled retry activity and outcomes.
- The default exact-head workflow was again blocked before test steps by the account billing/spending gate. The updated trusted cloud workflow was queued at the close of this review. The previous trusted pass applies to `25d2191`. [Default workflow](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48282519613) · [Updated trusted workflow](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48282508736).
