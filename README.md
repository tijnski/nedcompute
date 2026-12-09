# OneGov Inference Network

Four simulated Dutch government organisations share inference capacity. Each gateway applies its own admission policy and protects capacity for local and critical work. The prototype combines the [official OneGov starter](docs/upstream/README.md) with weighted fair-share scheduling, a strict runtime, native evaluation, a Dutch-language dashboard, a hybrid secure mock runtime and a separate trust/settlement prototype.

[Integration status](docs/integration/STATUS.md) · [Evidence index](docs/integration/EVIDENCE_INDEX.md) · [Release checklist](docs/integration/RELEASE_CHECKLIST.md) · [Draft integration PR](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/1)

## Quickstart

From a clean checkout of `hackathon/integration`, install with [uv](https://docs.astral.sh/uv/). The release environment uses Python 3.15.3 linked to OpenSSL with TLS 1.3 group `X25519MLKEM768`. The OpenSSL CLI on `PATH` also needs that group and Ed25519.

~~~sh
uv venv --python 3.15.3 .venv-secure
uv pip install --python .venv-secure/bin/python -e 'tooling[dev]' -r tooling/requirements-qualification.txt
~~~

Launch the **offline demo** and open the loopback dashboard URL it prints. Internet access and provider credentials are unnecessary after installation.

~~~sh
.venv-secure/bin/python -m submissions.fairshare.demo
~~~

The demo starts four gateways on free loopback ports. It runs local-only and peer mock inference, verifies local-only refusal, stops and restarts a peer listener, and loads the resulting snapshot and saved simulation reports. The secure stage runs mTLS, signed capacity and durable receipts for four mock completions. Three hybrid audit identities attest the checkpoint. Open **Veiligheid** for the gateway’s reported hybrid status and **Capaciteit** for the saved simulation reports. The `--legacy` option explicitly selects only the bearer-authenticated mock profile. Use `--check-only` for a non-interactive run or `--evaluation-dir PATH` for fresh reports. [Three-minute flow](docs/team/DEMO.md)

## Qualification

Install Gitleaks and either a local Chrome browser or the matching Playwright Chromium with `.venv-secure/bin/python -m playwright install chromium`. On Linux, Chromium also needs its system libraries. Ensure `openssl`, `uv` and `gitleaks` are on `PATH`. The advisory audit needs network access.

~~~sh
tooling/scripts/qualify.sh
~~~

The command prints the executable Git revision and report directory. It runs static checks and dependency and Git history scans, requires every Python test to run, checks the dashboard in Chromium, regenerates and replays the scenarios, and runs the canonical demo. Read [integration evidence](docs/integration/EVIDENCE_INDEX.md) for the applicable exact-head results.

## What the prototype demonstrates

- **Federated routing.** Each receiver applies the configured model, classification, hard capacity, priority and borrowing rules. Authenticated strict peers publish attributed capacity over loopback HTTP. `bijzonder` stays with its origin. `vertrouwelijk` may federate in the synthetic catalogue, subject to the receiver policy. Real sensitive data requires approved policy and controls. [Routing inputs](docs/routing-criteria.md) · [Runtime](submissions/fairshare/runtime/README.md)
- **Reproducible evaluation.** All original offered reference work counts, including unfinished or refused work. Retries preserve the denominator. On the busy-day simulation, on-time work was **53.28% naive**, **51.71% coordinated** and **49.98% fair-share**. The optional simulator planner, `deadline-spread`, reached **83.32%** on the same workload with the same critical trace. Its completed-chunk p95 delay increased from 5.88 to 9.29 simulated hours. The runtime still uses the original policy. Reference work and modeled tariffs are fictional. [Native reports](evidence/integration/aef7b9a/scenarios/comparison.json) · [Method](docs/team/EVALUATION.md) · [Paired optimisation evidence](evidence/integration/060cad5/busy-day.json)
- **Trust and settlement.** Local synthetic exercises cover enrollment, signed capacity and receipts, idempotent settlement, audit replay, hybrid signatures and quorum verification. The secure mock profile binds signed status and receipts to actual gateway dispatch over hybrid mTLS. Its identities, SQLite state and audit keys share one host. The separate settlement demo uses its legacy ledger. [Trust](submissions/fairshare/trust/README.md) · [Post-quantum work](submissions/fairshare/post_quantum/README.md) · [Secure runtime](submissions/fairshare/secure_runtime/README.md)
- **GreenPT EU.** The explicit public/synthetic adapter authenticated for EU model discovery. One bounded generation request returned HTTP 402. Successful live inference remains unverified. [Sanitised provider evidence](submissions/fairshare/runtime/evidence/424edb91-d8b7-4479-895d-43590949159f.json)
- **Governance.** The proposed pilot uses a cooperation covenant, accession terms and service-level agreements. Organisations retain classification and receiver authority. The modelled settlement credits capacity supplied and debits reconciled use. [Governance proposal](docs/team/GOVERNANCE.md)

The [official Dutch challenge](resources/OneGov3_Challenge_Brief_Overheid_Inferentie_Netwerk.pdf) and [judging criteria](docs/judging-criteria.md) guide the prototype. The public source, short explanation and original pitch deck are submitted through Alkemio after release approval.

## Licence and attribution

Code is [Apache 2.0](LICENSE). Data and documentation follow [CC BY 4.0](LICENSE-DATA), subject to listed exceptions. The project extends the GovTechNL starter at `c81608da3e368592b72e409346fea0f96d481634`. This is a hackathon prototype using simulated organisations, capacity and workload.

The [permissioned compute-market demo](submissions/fairshare/onchain-market/README.md) runs separately with signed credit reservations, hybrid mocked inference receipts and a read-only market view.

The [confidential compute audit](submissions/fairshare/zk-audit/README.md) is a separate synthetic profile. Authorized auditors can inspect jobs while encrypted evidence exists, for at most 30 days. Afterwards only approved totals and the zero-knowledge proofs accepted on the ledger remain verifiable. It uses a development trusted setup and mock inference, and makes no legal or production claim.
