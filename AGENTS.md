# OneGov fair-share prototype — agent instructions

## Goal and current status

Build a two-day, reviewable hackathon prototype on the official OneGov starter. Four organisation gateways share permitted inference work, protect their own service, and can call **GreenPT EU**. HELD is a future provider adapter, not an implemented integration.

The cumulative source now includes fair-share scheduling, the GreenPT adapter, the dashboard, hybrid secure mock gateways, the permissioned compute-market demo and the confidential-audit profile. The profiles have separate entry points and evidence; combined qualification is recorded against an exact revision in the [evidence index](docs/integration/EVIDENCE_INDEX.md). Read the [current architecture](docs/integration/CURRENT_ARCHITECTURE.md); the initial architecture remains a historical design. Never turn a plan or synthetic fixture into a verified feature claim.

Repository: https://github.com/tijnski/onegov3-inferentie-netwerk (private).

Upstream baseline: `govtechnl/onegov3-inferentie-netwerk@c81608da3e368592b72e409346fea0f96d481634`. Preserve its history, `LICENSE`, `LICENSE-DATA` and attribution. Original README is retained in `docs/upstream/README.md`.

## Read first

1. Your task in `prompts/01_scheduler.md` through `prompts/04_evaluation_docs.md`.
2. `docs/team/ARCHITECTURE.md` and the official `CHALLENGE.md`.
3. `submissions/fairshare/OWNERSHIP.md` and `INTEGRATION.md`.
4. `submissions/fairshare/contracts/README.md` and the contract relevant to your task.
5. Relevant upstream code and tests. Existing behaviour is not automatically a new team contribution.

## Parallel work rules

- Use your assigned branch in a **separate worktree or clone**. Never switch branches in another agent's directory. Inspect an existing directory before using it; do not overwrite or reset existing work.
- Edit only your owned paths. You may read all other files and run relevant existing tests. The integrator owns shared contracts, dependencies and workflow files.
- Shared contract changes require an integrator decision. Record a concrete request in your own `worklogs/agent-N.md`; continue independent work with fixtures when possible. Do not silently change a shared field or enum.
- Do not merge or cherry-pick another workstream into your branch. Final combined validation belongs to the integrator. Work tested on separate branches is not proof of combined behaviour.
- Commit your own reviewed changes and push your assigned branch. A draft PR is allowed. Do not merge it, change repository visibility, deploy a public service or submit to Alkemio.
- Do not send messages or notifications to external people. Handoffs belong in your own worklog and final report.

## Fixed technical boundaries

- Keep the existing public router interfaces compatible. Added dataclass fields have defaults. Keep existing scenario modes `naive` and `coordinated`; the new mode is `fair-share`.
- `naive` is the starter's performance/cost choice without its coordinated protections; it is **not round-robin**.
- Gateway admission is authoritative at the receiving organisation. Policy check, attempt registration and capacity reservation must be atomic. Never hold the receiving lock while doing provider HTTP I/O.
- Critical reserve is **inside** the hard capacity budget. Running or ambiguous work still consumes its reservation. Idle shares can be borrowed; reclaim only on future dispatches, without promising preemption of running work.
- Preserve the starter's classification mapping: `bijzonder` stays at its owner; `vertrouwelijk` may use own organisation/federation. Any tighter policy must be explicit and used identically in all comparisons.
- The first GreenPT live profile accepts only public/synthetic demo content. Use `https://api.eu.greenpt.ai/v1`, pin a model actually returned by that host, and keep the API key in the server environment. No hidden mock-to-live or EU-to-US fallback.
- Default all tests to mock. No purchase of credits or account/subscription change. One bounded, explicitly configured live smoke test may run if credentials and its preallocated budget are available; otherwise report live verification as blocked. Agent 2 coordinates live calls.
- Each gateway has a **fixed** GreenPT money sub-budget; their sum must fit the account budget reserved for this demo. Independent process counters cannot safely implement a dynamic shared account budget. Do not confuse borrowing compute shares with borrowing money budgets.
- A timeout with uncertain acceptance must not cause automatic duplicate execution elsewhere. Keep the attempt `unknown` and its possible liability reserved until reconciliation or an explicit restart decision.
- No prompt bodies, full answers, secrets or personal data in dashboards, logs or evidence. Public fixture IDs and sanitised technical metadata are sufficient.

## Evidence and scope

- Every claim needs a source file or actual test/evaluation output on an identified revision. Report `planned`, `implemented`, `mock-tested`, `live-verified`, `blocked` or `not evaluated` accurately.
- The existing day simulator uses fictional reference work and 15-minute slots. Its delay is relative to the end of the arrival slot, not TTFT. It does not measure continuous batching, KV cache, physical GPU savings or real energy.
- A successful GreenPT call proves provider integration. Its physical GPU inventory/utilisation remains unknown.
- Unknown usage or cost is `null`, not zero. Distinguish reservations, completed work and settled work.
- Existing `within_norm_share` counts placed work. The new primary evaluation must account for **all originally offered work**, including refusals and remaining work; retries do not enlarge its denominator.
- Use existing Python dependencies and the standard library. Request shared dependency/workflow changes from the integrator. The dashboard may own a self-contained manifest within its own directory if needed.
- Finish the smallest coherent implementation and meaningful failure tests before optional vLLM experiments, extra providers, blockchain, production identity federation or advanced GPU scheduling.

## Handoff

Update only your own worklog. Report branch and commit, changed files, implemented behaviour, remaining mocks/unknowns, exact commands and observed results, evidence paths, dependencies and contract requests. Never write a test result you did not observe.
