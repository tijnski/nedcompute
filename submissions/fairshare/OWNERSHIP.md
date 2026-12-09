# File ownership for four parallel agents

All paths are relative to the repository root. Read access is shared; write ownership is exclusive.

| Agent | Branch | Owned paths |
|---|---|---|
| 1 — Scheduler | `hackathon/scheduler` | `tooling/inferentienet/router.py`, `model.py`, new `admission.py`, `simulate.py`; `data/policy.yaml`, `data/schemas/policy.schema.json`; `tooling/tests/test_fairshare_*.py`; `worklogs/agent-1.md` |
| 2 — Runtime and GreenPT | `hackathon/runtime-greenpt` | `tooling/inferentienet/gateway.py`, new `runtime_admission.py`, `tooling/inferentienet/providers/**`; `data/providers.yaml`; `tooling/tests/test_runtime_*.py`, `test_greenpt_*.py`; `submissions/fairshare/runtime/**`; `worklogs/agent-2.md` |
| 3 — Dashboard | `hackathon/dashboard` | `submissions/fairshare/dashboard/**`; `worklogs/agent-3.md` |
| 4 — Evaluation and docs | `hackathon/evaluation-docs` | `README.md`; `docs/team/EVALUATION.md`, `GOVERNANCE.md`, `EVIDENCE.md`, `DEMO.md`; `submissions/fairshare/evaluation/**`; `evidence/evaluation/**`; `tooling/tests/test_evaluation_*.py`; `worklogs/agent-4.md` |
| Integrator | `main` and a temporary integration branch | Everything else, especially `AGENTS.md`, `prompts/**`, shared contracts, `INTEGRATION.md`, this table, architecture and diagram, dependency manifests, original tests, generated shared files and CI |

For short paths in the table, `model.py`, `admission.py`, `simulate.py` and `runtime_admission.py` are under `tooling/inferentienet/`. Test patterns are under `tooling/tests/`.

Do not take ownership of an unlisted shared file. Report the needed change and reason. A schema or policy change may require regeneration of LiteLLM configuration: agent 1 records the exact generated diff needed; the integrator applies it. Do not silently overwrite the generated files or relax the original tests.

The fourth agent is not a general repair agent for other workstreams. It can identify an integration fault and supply a reproducer; the source owner fixes it.
