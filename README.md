# NetCompute — OneGov Inference Network

Four simulated Dutch government organisations share permitted inference capacity while each gateway protects its own local and critical work. NetCompute extends the [official OneGov starter](docs/upstream/README.md) with weighted fair-share scheduling, a Dutch-language dashboard, hybrid secure mock gateways, a permissioned compute-credit market and confidential usage auditing with Groth16 proofs. The cumulative source includes all of these modules. The ordinary federation, market and confidential-audit demonstrations remain explicit, separately launched profiles; their inclusion in one codebase does not make every feature part of every request path. A fourth, [live profile](#live-demo-one-job-through-the-whole-system) joins them into one job path for an interactive demonstration.

[Current architecture](docs/integration/CURRENT_ARCHITECTURE.md) · [Integration status](docs/integration/STATUS.md) · [Evidence index](docs/integration/EVIDENCE_INDEX.md) · [Release checklist](docs/integration/RELEASE_CHECKLIST.md)

## What is simulated and what is real

- **Organisations, capacity, demand, tariffs and credits are fictional.** The four gateways are processes on one machine; credits are internal accounting units, not money.
- **Inference is mock** in the offline demo, the market and audit demonstrations, the live profile and the OpenAI-compatible gateway. The answer is simulated text and no model is called.
- **A real model runs only in the opt-in physical profile**: one small model (SmolLM2 360M) with one fixed public synthetic prompt, on Apple Silicon machines. It is not part of the commands below. [Physical compute guide](docs/integration/PHYSICAL_COMPUTE.md)
- **Two Vast.ai vLLM workers were measured, not enrolled.** Their host is outside the EU and they are in no scheduler or ledger. An operator can let them write the answer text of the auction's chat requests as a demonstration engine (`--demo-engines`); accounting and receipts stay the mock runtime's, and without the option, or when they are unreachable, those answers are simulated. [Measurement and handoff](docs/integration/DUAL_GPU_VLLM.md)
- **The HELD adapter is a client seam with fixture tests.** It is not wired into any gateway and has never been run against a HELD service. [Adapter notes](submissions/fairshare/held-adapter/README.md)
- **GreenPT EU has one recorded, bounded request** with public synthetic content. It is not on the path of the live demo, and the demonstrations below use mock inference.
- **Validators are local processes on one machine** in every command below, with one sequencer and no view-change protocol.
- **The Groth16 trusted setup is a single-party development setup.** No ceremony has run.
- **Computed for real, on synthetic inputs:** loopback HTTP between the gateways, admission decisions, signatures and receipts, ledger blocks and Groth16 proofs.

## Quickstart

From a clean checkout of this repository, install with [uv](https://docs.astral.sh/uv/). The commands need Python 3.15. The Google Cloud workflow pins Python 3.15.3; the local macOS qualification environment uses Python 3.15.2 with OpenSSL 3.5.10. To reproduce one of those environments exactly, name its patch version in the command below. In either case Python and the OpenSSL CLI need TLS 1.3 group `X25519MLKEM768`, and the CLI needs Ed25519. Consult the [evidence index](docs/integration/EVIDENCE_INDEX.md) for results on each exact revision and environment.

The confidential-audit profile and full qualification additionally need the **Go 1.26.8 or newer toolchain**. Put `go` on `PATH`; Go's module toolchain selection can download the required version even if the global executable is older. The first audit build also downloads pinned modules. Complete those downloads before an offline rehearsal.

~~~sh
uv venv --python 3.15 .venv-secure
uv pip install --python .venv-secure/bin/python -e 'tooling[dev]' -r tooling/requirements-qualification.txt
~~~

Launch the **offline demo** and open the loopback dashboard URL it prints. Internet access and provider credentials are unnecessary after installation.

~~~sh
.venv-secure/bin/python -m submissions.fairshare.demo
~~~

The demo starts four gateways on free loopback ports. It runs local-only and peer mock inference, verifies local-only refusal, stops and restarts a peer listener, and loads the resulting snapshot and saved simulation reports. The secure stage runs mTLS, signed capacity and durable receipts for four mock completions. Three hybrid audit identities attest the checkpoint. Open **Veiligheid** for the gateway’s reported hybrid status and **Capaciteit** for the saved simulation reports. The `--legacy` option explicitly selects only the bearer-authenticated mock profile. Use `--check-only` for a non-interactive run or `--evaluation-dir PATH` for fresh reports. [Three-minute flow](docs/team/DEMO.md)

To see why one request goes where it goes, route it from the command line. The command prints the decision and each step that led to it. Change a rule in [`data/policy.yaml`](data/policy.yaml), for example `max_utilisation` or `min_gain`, and run it again.

~~~sh
.venv-secure/bin/python -m inferentienet.router --org gemeenten --data-class vertrouwelijk --task chat --load uvo-rc1=0.95
~~~

## Live demo: one job through the whole system

After the same installation, one command starts an interactive session in which a visitor submits a synthetic compute job from the portal and follows it through routing, market reservation, mock execution, signed receipt, settlement, encrypted audit registration, Groth16 proof and finalization, next to an explorer of both ledgers. It needs the Go toolchain described above.

~~~sh
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m inferentienet.netcompute
~~~

All of it is synthetic and local: a fixed prompt, mock inference, fictional credits and a development trusted setup. Without a browser, `--selftest` runs one job of each path, prints both timelines and exits non-zero on failure:

~~~sh
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m inferentienet.netcompute --selftest --rows 8
~~~

With `--api` the same command also starts the OpenAI-compatible gateway and shows its inference-audit page in the same portal, so that an SDK or OpenCode request can be followed next to the live demo. `--api` needs the gateway's requirements file:

~~~sh
export PYTHONPATH="$PWD/tooling:$PWD"
uv pip install --python .venv-secure/bin/python -r submissions/fairshare/openai-audit/requirements.txt
.venv-secure/bin/python -m inferentienet.netcompute --api
~~~

[What it shows, its limits and its options](submissions/fairshare/netcompute-live/README.md)

## Additional demo profiles

The [NEDcompute OpenAI compatibility profile](submissions/fairshare/openai-audit/README.md) runs authenticated, fully audited text completions through the secure mock federation and existing Groth16 audit pipeline. It includes a scoped Dutch receipt explorer and a documented profile for SDK and audit tests. NEDcompute is the working name of this gateway profile; it is part of NetCompute.

Choose a profile after the same installation. Both commands below run synthetic inference through the existing secure gateways and open the shared NetCompute portal. Its overview identifies the configured profile and links the available Computemarkt or Audit & privacy page; absent modules remain explicitly unavailable. Market and audit figures keep their recorded timestamps separately from the refreshed gateway snapshot. Stop one demo before starting another.

~~~sh
export PYTHONPATH="$PWD/tooling:$PWD"
# Compute offers, credit reservation, mock execution and settlement:
.venv-secure/bin/python -m inferentienet.onchain_market.demo --dashboard
# Confidential usage audit, proof verification and managed-record expiry:
.venv-secure/bin/python -m inferentienet.confidential_audit.demo --dashboard
~~~

| Profile | Demonstrates | Scope and further instructions |
|---|---|---|
| Ordinary federation | Local and peer routes, fair-share admission, recovery, hybrid receipts and dashboard | Mock inference; the separate recorded GreenPT call is live evidence. [Runtime/demo guide](docs/team/DEMO.md) |
| Compute market | Signed offers, delegated internal credits, atomic escrow and settlement against hybrid receipts | Government local/peer mock execution. [Export and independent replay](submissions/fairshare/onchain-market/README.md#start-and-verify) |
| Confidential audit | Encrypted private job records, registrar attestations, Groth16 batches, organisation-scoped lookup and expiry | Separate audit-ledger profile; confidential financial settlement is unavailable. [Export and proof verification](submissions/fairshare/zk-audit/README.md#run-and-verify) |
| Live demo | One submitted job followed across gateways, market ledger and audit ledger, with a block explorer | The only profile with one job path. Open classes settle on the market; sealed classes are proven only. [Guide](submissions/fairshare/netcompute-live/README.md) |

## Physical compute demonstration

The opt-in physical worker profile connects private Ollama and OpenAI-compatible engines to the existing secure gateway and credit market. Follow the [physical compute guide](docs/integration/PHYSICAL_COMPUTE.md) for the loopback dashboard, a two-machine rehearsal, and independent ledger and proof verification.

## Qualification

Install Gitleaks and either a local Chrome browser or the matching Playwright Chromium with `.venv-secure/bin/python -m playwright install chromium`. On Linux, Chromium also needs its system libraries. Ensure `openssl`, `uv`, `gitleaks` and the required `go` are on `PATH`. The advisory audit needs network access.

~~~sh
uv pip install --python .venv-secure/bin/python -r submissions/fairshare/openai-audit/requirements.txt
tooling/scripts/qualify.sh
~~~

The first line installs the official SDK and the JWT library with which the OpenAI-compatible gateway is tested; the gate stops if they are missing.

The command prints the executable Git revision and report directory. It runs static checks and dependency and Git history scans, requires every Python test to run, checks the dashboard in Chromium, regenerates and replays the scenarios, and exercises the integrated demonstrations. Read [integration evidence](docs/integration/EVIDENCE_INDEX.md) for the applicable exact-head results. Results recorded on the original market or audit branch apply to those revisions; they do not establish that a later combined commit passed.

## What the prototype demonstrates

- **Federated routing.** Each receiver applies the configured model, classification, hard capacity, priority and borrowing rules. Authenticated strict peers publish attributed capacity over loopback HTTP. `bijzonder` stays with its origin. `vertrouwelijk` may federate in the synthetic catalogue, subject to the receiver policy. Real sensitive data requires approved policy and controls. [Routing inputs](docs/routing-criteria.md) · [Runtime](submissions/fairshare/runtime/README.md)
- **Reproducible evaluation.** All original offered reference work counts, including unfinished or refused work. Retries preserve the denominator. On the busy-day simulation, on-time work was **53.28% naive**, **51.71% coordinated** and **49.98% fair-share**. The optional simulator planner, `deadline-spread`, reached **83.32%** on the same workload with the same critical trace. Its completed-chunk p95 delay increased from 5.88 to 9.29 simulated hours. The runtime still uses the original policy. Reference work and modeled tariffs are fictional. [Native reports](evidence/integration/aef7b9a/scenarios/comparison.json) · [Method](docs/team/EVALUATION.md) · [Paired optimisation evidence](evidence/integration/060cad5/busy-day.json)
- **Trust and settlement.** Local synthetic exercises cover enrollment, signed capacity and receipts, idempotent settlement, audit replay, hybrid signatures and quorum verification. The secure mock profile binds signed status and receipts to actual gateway dispatch over hybrid mTLS. Its identities, SQLite state and audit keys share one host. The separate settlement demo uses its legacy ledger. [Trust](submissions/fairshare/trust/README.md) · [Post-quantum work](submissions/fairshare/post_quantum/README.md) · [Secure runtime](submissions/fairshare/secure_runtime/README.md)
- **GreenPT EU.** One bounded public/synthetic request completed with `glm-5.3-flash` on the explicit EU endpoint. [Sanitised provider evidence](submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json)
- **Governance.** The proposed pilot uses a cooperation covenant, accession terms and service-level agreements. Organisations retain classification and receiver authority. The modelled settlement credits capacity supplied and debits reconciled use. [Governance proposal](docs/team/GOVERNANCE.md)

The [official Dutch challenge](resources/OneGov3_Challenge_Brief_Overheid_Inferentie_Netwerk.pdf) and [judging criteria](docs/judging-criteria.md) guide the prototype. The public source, short explanation and original pitch deck are submitted through Alkemio after release approval.

## Security and retention boundaries

Native execution receipts and registrar attestations use **Ed25519 + ML-DSA-65**. Secure peer transport uses hybrid TLS key establishment; its certificates are classical. The market/audit ledger's outer transactions and validator votes use **Ed25519** by default. A genesis can require Ed25519 + ML-DSA-65 on both, which the live profile does. The recorded market and audit demonstrations, the OpenAI-compatible gateway's own ledgers and the distributed validator profile stay classical. Groth16 is classical cryptography with a development trusted setup. This does not establish post-quantum security for the entire network. The four-validator log has a single sequencer and no view-change protocol; its single-host demo is not a production consensus qualification.

The audit profile limits access to its managed encrypted records to at most 30 days and tests expiry with an injected clock. The vault and registrar lifecycle does not erase existing native runtime ledger copies or legacy market transactions; runtime generation teardown is an operational gate. Only commitments, proofs and permitted disclosures enter the audit ledger. An opt-in [blob ledger](submissions/fairshare/zk-audit/BLOB_LEDGER.md) exists: the audit ledger commits to the digest, fixed size and expiry of an encrypted bundle per finalized interval, and the validators hold the ciphertext as a sidecar that they delete at expiry, at most 720 hours later. No ciphertext is written into a block. The live profile enables it. See the [current architecture](docs/integration/CURRENT_ARCHITECTURE.md) and [retention matrix](submissions/fairshare/zk-audit/RETENTION.md) for the exact boundaries.

## Licence and attribution

Code is [Apache 2.0](LICENSE). Data and documentation follow [CC BY 4.0](LICENSE-DATA), subject to listed exceptions. The project extends the GovTechNL starter at `c81608da3e368592b72e409346fea0f96d481634`. This is a hackathon prototype using simulated organisations, capacity and workload.
