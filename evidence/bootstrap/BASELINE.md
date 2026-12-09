# Observed inherited-starter validation

This evidence applies to the **unchanged upstream code**, commit `c81608da3e368592b72e409346fea0f96d481634`, before the team documentation/contracts bootstrap was committed.

Client work date: 9 December 2026. Environment: macOS, Python 3.14.7, isolated virtual environment. Installed pytest 9.2.0 and Ruff 0.17.6 using the existing project development dependencies. The existing CI specifies Python 3.11; this local observation is not a claim about a new remote CI run.

Working directory: `tooling/`. Commands actually executed with that environment's Python:

```text
python -m pip install -e '.[dev]'
exit 0

python -m pytest -q
........................................................                 [100%]
56 passed in 15.09s
exit 0

python -m ruff check .
All checks passed!
exit 0
```

The shared target dashboard JSON schema and its explicitly synthetic fixture were also checked using JSON Schema Draft 2020-12 with format validation. This is structural contract validation, not a runtime endpoint test.

## Limits

- No new fair-share, GreenPT or dashboard implementation exists at this bootstrap.
- No real GreenPT inference call or paid API benchmark was executed.
- No physical GPU throughput, latency, energy or cost saving was measured.
- Standalone scenario comparisons and final combined agent integration remain future work.
- Four separate agent branch checks must not be presented as a combined-system test.

## Hosted CI status

The initial GitHub Actions run for team bootstrap `af4169d433af14ef0241244613c067c27865204e` completed with a failure annotation **before any job steps started**. GitHub reported an account billing/spending restriction. This is separate from the observed local validation above. No billing settings were changed.

[Run and annotation](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48269245943).
