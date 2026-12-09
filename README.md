# OneGov Inference Network — Fair Capacity Sharing with GreenPT

> **Private development bootstrap, 9 December 2026.** The official starter and its history are preserved. Its 56 existing tests and Ruff checks passed during bootstrap; see [baseline evidence](evidence/bootstrap/BASELINE.md). The planned team fair-share implementation, GreenPT live connectivity, dashboard and GPU benchmarks have not yet been completed or verified.

**Hosted CI:** the initial GitHub Actions job did not start because GitHub reported an account billing/spending restriction. Local test results above remain valid; no successful hosted CI run is claimed. See [the recorded run](https://github.com/tijnski/onegov3-inferentie-netwerk/actions/runs/48269245943).

## Start the four workstreams

Read [AGENTS.md](AGENTS.md), the [architecture](docs/team/ARCHITECTURE.md), [ownership](submissions/fairshare/OWNERSHIP.md) and [integration plan](submissions/fairshare/INTEGRATION.md). Each agent uses a separate branch and worktree or clone.

| Agent | Assigned branch | Complete implementation prompt |
|---|---|---|
| 1 — Scheduling and fair share | `hackathon/scheduler` | [01_scheduler.md](prompts/01_scheduler.md) |
| 2 — Runtime and GreenPT EU | `hackathon/runtime-greenpt` | [02_runtime_greenpt.md](prompts/02_runtime_greenpt.md) |
| 3 — Read-only dashboard | `hackathon/dashboard` | [03_dashboard.md](prompts/03_dashboard.md) |
| 4 — Evaluation and jury evidence | `hackathon/evaluation-docs` | [04_evaluation_docs.md](prompts/04_evaluation_docs.md) |

The [shared target contracts and synthetic fixture](submissions/fairshare/contracts/README.md) let these workstreams start in parallel. They do not claim that the new API or modules are already implemented.

[Download the architecture PDF](docs/team/onegov_bouwplaat_v0_1.pdf) · [Original upstream README](docs/upstream/README.md)

![Proposed OneGov architecture](docs/team/onegov_bouwplaat_v0_1.png)

**Visibility:** this repository is private by user instruction. Any later public release or hackathon submission is a separate decision; public-access criteria are not marked satisfied by this bootstrap.

## Project summary

We propose a federated inference network in which government organisations keep their own gateways and decide which work they accept. Permitted requests can use spare capacity at another member or the **GreenPT EU cloud provider**. Requests restricted to their originating organisation remain local.

Our planned contribution is a fair-share allocation mode, bounded receiving admission, separate reservation and completion accounting, and a dashboard that includes all offered work. Unused capacity shares can be borrowed temporarily, while each member retains control over its own service commitments.

We reuse the official OneGov starter's deterministic router, model-selection rules, four fictitious organisations, simulated scenarios and settlement model. GreenPT will provide real model responses for permitted public or synthetic demo tasks. Local infrastructure remains simulated unless a separately labelled GPU experiment is added.

The outcome to evaluate is timely useful work with explicit distribution and cost trade-offs. A live GreenPT call demonstrates inference connectivity; it does not establish a physical GPU saving.

## Status and contribution inventory

| Component | Origin | Status at this document version | Planned team contribution |
|---|---|---|---|
| Four organisation gateways | Upstream gateway.py | Inherited mock implementation; existing test suite passed at bootstrap | Retain internal and federation interfaces |
| Deterministic routing and decision explanation | Upstream router.py | Existing source inspected | Add one fair-share mode |
| Token-based work estimate and task/model rules | Upstream model.py and policy.yaml | Existing fictitious model | Reuse; identify estimated versus measured values |
| Receiver-side acceptance lock and protection | Upstream gateway.py | Existing source inspected | Complete per-organisation/per-tier accounting and bounded queues |
| Day simulator | Upstream simulate.py | Inherited 15-minute model; existing test suite passed; scenario comparison not yet rerun | Compare three policies and account for all offered work |
| Capacity settlement | Upstream settlement.py | Existing simulated ledger | Distinguish reservations from completed service |
| GreenPT EU backend | Team addition | **Required in this design; integration planned** | Real permitted demo calls, quotas, errors and usage |
| Dashboard | Team addition | Planned | Decisions, service by organisation/tier, usage and mode labels |
| Local vLLM experiment | Optional team addition | Planned; hardware availability unknown | Separate physical-GPU evaluation |
| HELD provider integration | Future extension | Not connected; no implementation claimed | Reuse the open provider contract after the hackathon |

Update a status only when the corresponding code and evidence exist. Record the team commit and verification time with every test or evaluation result.

## Upstream baseline and attribution

This proposal is based on [govtechnl/onegov3-inferentie-netwerk](https://github.com/govtechnl/onegov3-inferentie-netwerk), inspected at commit **c81608da3e368592b72e409346fea0f96d481634**.

The inherited gateway, routing, synthetic scenario and settlement functionality is not a new team contribution. Team additions should remain identifiable in the contribution table and commit history.

The starter code is Apache-2.0. Its documentation, rules and data use CC BY 4.0. This bootstrap retains [LICENSE](LICENSE), [LICENSE-DATA](LICENSE-DATA), attribution and upstream history. New code follows Apache-2.0; team documentation and data follow CC BY 4.0 unless a file explicitly states otherwise.

## Architecture

Each organisation runs its own gateway process with two logical interfaces:

- Internal: POST /v1/chat/completions.
- Federation: POST /federation/v1/chat/completions.
- Provider status: GET /federation/v1/status.
- Decision explanation: GET /decisions/<id>.

The shared routing library runs at each organisation. The receiver rechecks its own rules before accepting external work. A shared dashboard receives operational metadata, not request or answer bodies.

~~~mermaid
flowchart TB
    subgraph A["Organisation A"]
        APP_A["Local application"] --> G_A["Gateway: policy, routing, admission"]
        G_A --> B_A["Local backend: mock by default"]
    end
    subgraph B["Organisation B"]
        APP_B["Local application"] --> G_B["Gateway: policy, routing, admission"]
        G_B --> B_B["Local backend: mock by default"]
    end
    G_A <-->|"Permitted work; receiver rechecks"| G_B
    PEERS["Other member gateways"] <--> G_A
    G_A --> EU["Local EU provider adapter"]
    EU --> GREENPT["GreenPT EU API"]
    G_A -. "Operational metadata" .-> DASH["Dashboard and settlement"]
    G_B -. "Operational metadata" .-> DASH
    EU -. "Future adapter contract" .-> HELD["HELD: not connected"]
~~~

The two detailed boundaries illustrate a pattern used by the four starter roles: ministry, executive agency, province and municipalities. A valid demo must show internal and external routing between at least two roles.

The EU adapter is a library instantiated within a member gateway. It does not require a shared prompt proxy. Local and remote execution use the same policy and accounting boundaries.

## Routing inputs and explicit rules — M2, S1

| Input | Authoritative source in the proposed demo | Decision use |
|---|---|---|
| Origin organisation | Server-side identity configuration | Access, accounting, fair-share weight |
| Effective data class | Validated application profile and declared task | Hard destination filter |
| Tier: critical / interactive / batch | Allowed application profile | Dispatch priority; bounded critical reserve |
| Task and requested model | Request plus configured task/model policy | Model selection and compatibility |
| Input/output token budget | Token estimate; exact tokenizer when a real local backend exists | Work estimate and admission budget |
| Site models and accepted classes | Managed provider configuration | Eligibility |
| Published capacity/status | Provider, with timestamp and expiry | Candidate estimate |
| Current accepted work | Receiver's authoritative local state | Final acceptance or rejection |
| Tariff and spending limit | Versioned configuration | Cost estimate and organisation budget |
| Backend mode | Explicit configuration | Label simulated versus real execution |

Rules are deterministic. No language model decides the route, priority or settlement.

The router applies hard policy and compatibility filters first. It then uses service commitments, priority, fair-share budget, estimated delay and cost. A faster provider cannot override a data restriction.

A free-form client header is not authentication. The planned demo binds each key/application to allowed origin and priority claims. Full production identity federation is outside this hackathon.

## Data classes and privacy boundaries

All demo content is public or synthetic. The labels model constraints; they do not certify legal permission.

The upstream policy permits:

| Starter data class | Relations |
|---|---|
| openbaar | Own organisation, federation, research and commercial, with provider conditions |
| intern | Similar scope, with additional provider conditions |
| vertrouwelijk | Own organisation and government federation |
| bijzonder | Own organisation only |

The local-only demonstration uses **bijzonder**. GreenPT receives only an explicitly allowed public demo profile in the first implementation.

The challenge brief's wording on sensitive data is stricter than the starter's treatment of vertrouwelijk. Ask the challenge owners to resolve that mapping. Any tightened team policy must be recorded as a deliberate change and applied consistently to all comparison modes. Do not claim that the unmodified starter already implements a stricter mapping.

Operational evidence excludes API keys, personal data and confidential prompt text. A deployment with multiple logical gateways on one laptop is a protocol demonstration, not production isolation.

## GreenPT EU integration — required team feature

**Current status: planned; no successful live call has yet been recorded.**

| Field | Intended configuration |
|---|---|
| Provider ID | greenpt-eu |
| Role | EU commercial inference provider behind each member's outbound policy |
| Base URL | https://api.eu.greenpt.ai/v1 |
| Model | Select from GET /v1/models on this host and pin the selected ID |
| Authentication | GREENPT_API_KEY in the server environment |
| Permitted content | Public/synthetic content in the allowed public demo profile |
| Limits | Per-organisation token/spending limit plus shared account budget |
| Runtime signals | Observed latency, concurrency, 429/503 and Retry-After where provided |
| Usage | Provider-reported prompt/completion tokens and request identifier |
| Unknowns | Physical GPU count, GPU utilisation and internal scheduling |
| Region behaviour | No automatic fallback to a US endpoint |

GreenPT's documentation states that the base URL selects the inference region and provides an explicit EU host. The models available on that host are authoritative for that region. See [regional endpoints](https://docs.greenpt.ai/regions), [Models API](https://docs.greenpt.ai/models) and [chat completions](https://docs.greenpt.ai/chat-completion).

The upstream starter offers participant credits but no built-in per-organisation quotas. For P0, assign a fixed GreenPT sub-budget to each gateway; their sum stays below the account budget reserved for this demo. Reserve the estimated maximum request cost before dispatch, then reconcile reported usage. Independent local counters cannot enforce a dynamically shared account limit. Dynamic redistribution of this money budget requires shared transactional accounting later and is separate from lending local compute shares.

Required evidence after implementation:

- A permitted public request reaches GreenPT and returns a real model response.
- A local-only request never reaches the GreenPT adapter.
- Missing credentials, exhausted budget and provider errors produce explicit results.
- The evidence records model, EU base URL, execution mode, timestamp and sanitised usage.
- The API key is absent from source, client bundles and evidence.

The fictitious eu-cloud site in the day simulator remains a model. Its invented GPU inventory must not be presented as GreenPT's infrastructure.

## Capacity allocation and settlement — M4, C2

### Allocation

The proposed fair-share mode adds:

1. Protected local capacity configured by each receiving organisation.
2. Explicit work shares per member within an authorised priority class.
3. Temporary borrowing of unused shares.
4. Bounded queue and outstanding-work budgets.
5. Correct accounting of critical reserve consumption.
6. Reallocation of **new dispatches** when demand returns.

A weighted work-credit scheduler is sufficient for the prototype. Credits represent estimated reference work, not cryptocurrency.

Shares are a policy over a configured window. They are not hard instantaneous guarantees when long, non-preemptible requests are running. Task-size bounds and queue limits make this limitation manageable.

### Acceptance

Extend the existing receiver-side lock rather than introducing a new central broker. Policy recheck, budget check, request/attempt registration and reservation happen atomically.

Release active work budget after completion or confirmed cancellation. An expired timer alone must not free capacity that a running inference request still occupies.

A separate reserve/commit lease API is a later option for advance reservations, not necessary for the first immediate-dispatch flow.

After an explicit rejection before execution, another permitted destination may be tried. If acceptance is ambiguous, do not automatically start another execution attempt. Query the existing attempt ID where possible; otherwise keep its state unknown until reconciliation or an explicit restart decision. A timeout does not establish that the original work stopped.

### Settlement

Reuse fixed fictitious tariffs for the simulated federation. Record supplied capacity, consumed capacity and net position for each participant.

Keep these states separate:

- Accepted/reserved.
- Executed, with a final status and usage source.
- Settled under a stated tariff version.

An illustrative settlement example is: A consumes 2 simulated GPU-hours from B at EUR 3 per GPU-hour and an interactive multiplier of 1.0; A has a EUR 6 simulated debit and B a EUR 6 simulated credit. These are invented demonstration values, not GreenPT prices.

GreenPT usage is a separate external-service record. A provider-reported token count can support accounting; it is not proof of model correctness or independently verified physical GPU time.

## Governance and legal arrangement — M3, S2, C1

The proposed pilot arrangement is a cooperation covenant with a technical accession agreement and service-level agreement. This is a design for discussion with the challenge lawyers, not a finding that a legal basis already exists.

| Responsibility | Proposed owner |
|---|---|
| Data and task classification | Originating organisation |
| Local acceptance and protected capacity | Receiving organisation |
| Shared priorities, tariffs and policy changes | Participant governance group |
| Technical incidents | Affected gateway operators |
| Disputed allocation or settlement | Operational review, then designated governance representatives |

The pilot documentation should state participating parties, responsibilities, budget rules, incident handling, exit arrangements and unresolved legal questions.

Interoperability is addressed at four levels:

- Legal: cooperation and service agreements to be reviewed.
- Organisational: responsibilities and escalation.
- Semantic: common definitions of task, model, data class, tier, accepted work and completed work.
- Technical: versioned gateway/backend contracts and reproducible configuration.

## Reproduction — inherited starter commands

During bootstrap, an isolated virtual environment installed `tooling/` with `.[dev]`; `python -m pytest -q` passed 56 tests and `python -m ruff check .` passed. See the [actual baseline record](evidence/bootstrap/BASELINE.md). The standalone federation demo, scenario comparison and gateway launch commands below are inherited commands, not newly verified team-feature runs.

From a checkout of the starter:

~~~bash
cd tooling
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
pytest -v
python examples/federation_demo.py
python -m inferentienet.simulate --scenario drukke-dag --compare
~~~

To start the existing four mock gateways separately:

~~~bash
python -m inferentienet.gateway --all
~~~

Before submission, replace this section with the exact tested team setup, mock-demo command, GreenPT-demo command and evaluation command. Do not document a proposed command as working before it exists.

API credentials must be provided through the documented local environment. A scanner without credits should still be able to run the visibly labelled mock scenario and inspect sanitised evidence of a separate live GreenPT run.

## Evaluation and evidence

Compare:

| Mode | Meaning |
|---|---|
| naive | Existing routing without the extra coordination constraints; not round-robin |
| coordinated | Existing local preference and receiving protection |
| fair-share | Proposed work-share and borrowing extension |

Keep inputs, model rules, tariffs and the data-policy variant identical across modes. Start with werkdag, drukke-dag and storing-ministerie.

Report by organisation and service class:

- Offered requests and offered reference work.
- Completed within norm, completed late, refused, failed, cancelled and remaining.
- Capacity supplied/consumed and external cost.
- Effects on local users at receiving organisations.
- Predicted versus completed work.

The main simulator success share should use **all offered reference work** as its denominator. Preserve the original amount across deferrals and retries.

### Measurement limits

The starter uses fictitious reference-GPU-seconds in 15-minute slots. Its delay is relative to the end of the arrival slot. It does not model batching, KV memory, cold starts or real hardware. It does not measure user TTFT.

A physical-GPU experiment, if added, must be separate, with fixed model/configuration, identical offered workload and measured end-to-end latency. To claim fewer GPUs for the same service, run the same workload with fewer physical GPUs and demonstrate the same service limits.

**No measured performance result is claimed in this README version.**

### Planned evidence artifacts

These are proposed artifacts, not links to files that already exist:

| Planned artifact | Purpose |
|---|---|
| evidence/run-manifest.json | Team commit, time, modes, dependency versions, policy/data identifiers and model/provider setup |
| evidence/test-results.txt | Actual test command, output and exit status |
| evidence/decisions.jsonl | Sanitised route, exclusions, policy version and decision ID |
| evidence/usage.jsonl | Request/attempt, provider, end status, usage and source |
| evidence/results.csv | Comparable results across scenarios and modes |
| docs/team/GOVERNANCE.md | Chosen pilot arrangement, roles and unresolved questions |

These names are a project convention, not a claimed scanner standard. Link each artifact from this README only after it exists on the submitted commit.

## Assessment evidence map

The criterion IDs below come from the starter's judging-criteria document. They are navigation aids, not a claimed technical specification of the AI scanner.

| ID | What the submission must make discoverable | Existing anchor | Planned team evidence |
|---|---|---|---|
| M1 | Internal and external routing across at least two roles; simulation labels | gateway.py and federation_demo.py | Local, peer and GreenPT routes with decision IDs |
| M2 | Routing criteria plus consumer/provider information | policy.yaml, network.yaml, router.py | Input table, validation and route explanation |
| M3 | Named legal/administrative arrangement and rationale | docs/legal-context.md | Pilot arrangement and lawyer-discussion outcome |
| M4 | Scarcity allocation and both sides of settlement | settlement.py and policy.yaml | Shares, reserves, borrowing and supplied/consumed ledger |
| M5 | Open source and readable explanation | LICENSE, LICENSE-DATA, CONTRIBUTING.md | Public team repo, attribution, licences and README |
| S1 | Configurable and auditable decisions | Decision.steps and /decisions/<id> | Same request under two documented policy versions |
| S2 | Governance and escalation | docs/coordination.md | Decision-rights table and escalation path |
| S3 | Simple setup, joining and failure handling | tooling/README.md and HTTP mocks | Tested install/run procedure and failure demo |
| C1 | Interoperability across four layers | This governance/contract design | Legal, organisational, semantic and technical mapping |
| C2 | Concrete token-aware settlement | Model.ref_gpu_seconds and ledger | Input/output usage with tariff version and measurement source |
| C3 | Scale beyond four members | Peer/status interfaces | Fifth-member configuration and scaling limitations |

The table is a work plan. No row is marked verified until its evidence is available.

## Limits and failure behaviour

- The four organisations and local capacity figures are fictitious.
- The inherited mock gateways have no production identity/trust system.
- Proposed team admission, dashboard and GreenPT code are not yet implemented in this version.
- Restricted demand can exceed local capacity; sharing cannot remove a local-only constraint.
- Higher overall throughput can coexist with worse outcomes for one member; show both.
- A stale peer status can lead to rejection. The receiver remains authoritative.
- Failed or unknown attempts remain visible in accounting.
- If streaming is added, do not concatenate a retry's response onto an already started stream.
- API inference does not reveal the provider's physical GPU efficiency.
- HELD is a future integration, not a live network participant.

## Scaling and HELD follow-up — C3

A fifth member needs an agreed identity, accepted policy version, peer endpoint, model catalogue, capacity/budget contract and settlement rules.

With many members, pairwise status polling becomes expensive. A metadata directory or regional aggregation can reduce polling while receivers keep local admission control. This is a future design option.

HELD could later expose the same capabilities, status, acceptance, execution and usage contract. It receives no special routing preference. Blockchain settlement and proof-of-inference are outside the hackathon request path and outside the current implementation claim.

## Submission checklist

The official submission is through Alkemio by **10 December 2026, 14:00 Europe/Amsterdam**. The official brief permits a simulated prototype, requires explicit allocation/settlement and a named governance/legal vehicle, and asks for a pitch of at most 3 minutes with at most 10 slides.

Before submission, record:

- Public team repository URL and exact submitted commit.
- Tested run commands and actual evidence links.
- Architecture, governance and limitations.
- Pitch deck and optional demo recording.
- GreenPT live/mock status.
- Attribution and licence files.

The exact AI-techscan contract has not been supplied. This README is organised for factual discovery and verification by both readers and tools.

## Sources

- [Official starter README](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/README.md)
- [Dutch challenge brief](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/resources/OneGov3_Challenge_Brief_Overheid_Inferentie_Netwerk.pdf)
- [Architecture](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/architecture.md)
- [Criteria](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/judging-criteria.md)
- [Simulation](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/simulation.md)
- [Coordination](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/coordination.md)
- [GreenPT starter integration](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/integrations/greenpt-api.md)
- [Event and deadline](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/EVENT.md)
