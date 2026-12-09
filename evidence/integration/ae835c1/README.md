# Combined integration qualification

Executed revision: `ae835c1ea2da00fd853b18f494ed64e673b9b638` (9 December 2026). Local macOS ARM64, Python 3.14 environment, cryptography 49.0.0; Agent 6 separately qualified 50.0.2. No GitHub-hosted CI success claimed.

## Observed commands and results

- From repository root with `PYTHONPATH=$PWD/tooling:$PWD`: `python -m pytest tooling/tests -q --tb=short -p no:cacheprovider`: **225 passed, no skips, 42.12s**.
- `python3 -m unittest discover -s submissions/fairshare/trust/tests -q`: **17 tests, OK, 5.788s**.
- From tooling: `ruff check .`: all checks passed.
- `python submissions/fairshare/evaluation/run_scenarios.py --scenario all --mode all --out /tmp/onegov-integrator.A00UNZ-results`: exit 0. `python submissions/fairshare/evaluation/verify_reports.py /tmp/onegov-integrator.A00UNZ-results`: **9 evaluated reports verified**, exit 0. Output copied without changes into [scenarios](scenarios). The adapter still reconstructs final observations from records, not the native full attempt history.
- `python -m inferentienet.demand --check`: 3466 rows up to date; `python -m inferentienet.litellm_config --check`: configs up to date.
- Agent 3 browser preflight executed using a disposable copy of dashboard and frozen contracts, with `--source-tree` pointing at the clean combined checkout. The script's generic source-export heading is historical wording; actual snapshot reported the exact combined commit above. Four real strict mock gateways, local and automatic peer routing, allowed direct peer and forbidden peer request; 3 completed/1 rejected, policy 0.2 throughout, validated snapshot and Chromium desktop/mobile with no browser errors. See [log](browser/preflight.log) and screenshots.

## Boundaries

No actual paid GreenPT calls. No GreenPT key available in accessible server environment, checked-in allocations zero. Trust and PQ modules are present and tested on the same checkout but are not yet wired into runtime settlement or gateway transport. No production security or physical GPU savings claimed. Government UI and later runtime/trust branch updates were not included in this pinned run. Native simulator attempt-history adapter needs follow-up.

## CI runner status

The user authorised using the existing Google Cloud CI VPS. The current GitHub workflow still selects hosted Ubuntu. The OneGov repository runner inventory returned zero registered runners. The MacBook lacks gcloud and its local Google Cloud config; SSH to the existing Mac mini controller timed out. No cloud instance, registration, billing change, capacity increase or production runner reassignment performed. Preserve the existing one-worker cap and use a repository-scoped ephemeral runner with a dedicated label once the existing controller can be reached. Do not expose credentials or public-deploy the repository.
