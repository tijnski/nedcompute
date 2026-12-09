# NEDcompute block-driven compute market

This opt-in profile runs the OneGov 3-of-4 notarized log continuously, including empty blocks, and executes certified allocations through the existing hybrid secure mock gateways. It uses four local validator processes and a single sequencer. Treat the results as single-host synthetic qualification.

## Run locally

Use the repository's Python 3.15 and hybrid TLS qualification environment. Fresh v2 enrollments require dual Ed25519 and ML-DSA-65 signatures on transactions and validator votes. Existing v2 pilot state retains its genesis and signature scheme.

```sh
export PYTHONPATH="$PWD/tooling:$PWD"
state_dir=$(mktemp -d)
.venv-secure/bin/python -m inferentienet.block_market --state-dir "$state_dir"
```

Open the printed loopback address. Select a token from the private `profiles` mapping in `enrollment.json` and enter it in the portal. The profile named `worker-gemeenten-local` demonstrates local handling of synthetic special-category workload. The ministry profiles also permit Spoed. Restart with the same state directory to recover validator blocks, signed pending transactions, private requests, outcome records and encrypted content. Keep the directory owner-only. Configure `--interval-ms` to change the sequencer target from 500 ms. Each restart uses the existing genesis, enrollment and validator keys. The service holds an exclusive state-directory lock.

## Block and job flow

1. Authenticated intake validates the application grant, content and deadline. It stores the prompt in the origin-scoped encrypted vault and atomically stages a signed bid with its private idempotency mapping. Submission returns a private handle. The canonical chain job binds the pseudonymous employee account and a monotonic original-work sequence. Actor transaction nonces and logical job sequences serve different purposes.
2. On each monotonic scheduling opportunity, the sequencer resumes a durably prepared block or collects up to 12 signed transactions in actor, nonce and transaction digest order. Each validator expires eligibilities using the block timestamp, applies the transactions, clears the pending queue and recomputes transaction and state roots. A 3-of-4 certificate is required before the new state becomes visible. Overshot scheduling opportunities are skipped. The existing increasing timestamp and five-second first-vote drift bound apply. An unrecoverable prepared lock can halt the protocol. Leader replacement and Byzantine liveness are outside this profile.
3. A certified bid funds its maximum spending hold from the organisation balance. Department, team and employee limits are checked atomically across the lineage. An allocation commits provider capacity and converts the bid hold into pay-as-ask escrow, immediately releasing the unused portion of the bid hold. Pending jobs retry in subsequent certified blocks. Expiry or cancellation before dispatch releases the hold.
4. A separate certified dispatch authorizes the worker to claim the attempt once. Receiver-local runtime admission remains authoritative. Local special-category work checks ownership in market clearing, dispatch and legacy runtime admission. Receiver start and completion observations come from the mock runtime's attempt records. First-token latency is unavailable on this non-streaming route.
5. The provider signs a tariff- and policy-bound usage receipt in both Ed25519 and ML-DSA-65. The origin verifies the native receipt through the existing registry before the bridge submits settlement. Validators verify the hybrid envelope, site, attempt, model, input/output bounds, usage source and charge before paying the supplying organisation and refunding the difference. Native receipt registration and financial settlement are separate events. The test suite also verifies a signed native audit checkpoint and an inclusion proof.
6. Execution with uncertain outcome remains a physical and financial reservation. A confirmed late receipt can settle. A matched provider and origin-administrator reference can authorize a refund for an active signer. Recovery never reissues a durably claimed execution. The secure runtime requires operator reconciliation before restarting a receiver with a persisted unresolved execution.

## Service and clearing policy

[The v2 policy configuration](../../../data/block-market-policy.yaml) defines Batch at 8 hours and 25/100, Laag at 15 minutes and 60/100, Normaal at 60 seconds and 100/100, and Spoed at 5 seconds and 150/100. These are service objectives. `interactief` and `kritiek` retain their existing IDs. Laag uses the receiver's Batch admission class with its own market deadline and tariff. Each request can set a tighter absolute deadline. An explicit service never automatically escalates.

Automatic is a preference. It evaluates permitted classes and signed offers, conservatively treating current capacity reservations as work ahead of the job. A less urgent class competes when its service objective is at most twice the remaining deadline and its estimated completion fits. Spoed additionally requires the actor and application grants. A strictly cheaper future signed offer may defer an otherwise allocatable automatic job. Its estimate uses current reservations and the offer's start time. If nothing feasible remains, the job stays pending until expiry. The ledger records the effective class and reason at award. Expected hardware availability outside signed offers is unknown.

Only policy-compatible offers may compete. A provider signs version, validity dates, model and class scope, concurrency, capacity, estimated service rate, base ask, local and critical reserves, an external limit, status, and capacity measurement source. For the demo the source is `configured_mock`. The external limit is bounded by the catalogue, all reserves are inside the hard total, and the provider cannot replace capacity or tariff terms underneath outstanding work. Capacity is kept reserved through execution and settlement. Once existing holds drain, returning organisations compete again for their protected or weighted share.

Clearing gives eligible work within the local reserve first access, then gives under-entitlement work access before borrowers. The weighted share incorporates outstanding work and work settled during the current fairness window. Idle shares can be borrowed and reclaim affects later allocations only. Within a band, a job that has waited at least one block and is nearing its estimated latest feasible start receives an ageing preference. The next sort keys are descending maximum unit bid, submission height and stable job ID. Service class changes the deadline, adjusted ask and eligibility for critical capacity. It does not add a separate rank ahead of bids. Among otherwise equal provider choices, the algorithm prefers cheaper completion, then local execution, lower estimated delay and stable provider and model IDs. Entitlement and ageing are bounded protections. Continuous protected local load, sub-minimum offers and incompatible capacity can still prevent a class from running.

## Money and retention

Work is integral milli-reference-work units derived from the catalogue token coefficients with decimal arithmetic and rounded up once. A base ask of `p` credits per 100 milli-RWU becomes an exact adjusted unit ask of `p × numerator` hundredths of a credit per 100 milli-RWU. Bids use that same unit. A charge is `ceil(milli-RWU × adjusted ask / 10,000)` once per estimate or verified receipt. The smallest positive charge is one credit. The provider base ask is at most 100,000, work per offer is at most 100,000 milli-RWU and the maximum unit bid is 15,000,000. The multiplication stays below the JSON safe-integer limit. Credits are administrative allocations.

Credit conservation checks root balances plus all live holds against genesis issuance. Delegation creates caps rather than a second balance. It cannot exceed its parent, and ancestor limits constrain siblings collectively. Settled usage is charged to the UTC epoch-aligned daily and configured-period windows containing settlement. Obligations count across window boundaries. Authority is tied to hierarchy, including revocation of a department or a team. Restrictive policy changes are signed and audited in block history. V2 issuance is fixed at genesis. A v1 issuance vote is not accepted on v2.

The active queue is capped at 256 live jobs, including unresolved liabilities, and enrollment is capped at 1,024 actors. The v2 ledger stores canonical state and certified blocks with a 4 MiB local codec bound. Individual signed envelopes keep the existing 64 KiB limit. Terminal records stay in active state for 64 subsequent blocks and are then folded into a deterministic archive commitment. Settlement aggregates and per-identity logical high-water marks survive compaction. Full transaction and certificate history persists in validator databases and reconstructs the archived results on replay. The coordinator keeps private job status and its idempotency index. Full history, native audit state and that private index grow independently of consensus active state. A long-running production rollover and operational history-retention plan remain open. The encrypted vault bounds prompt access by the requested deadline and completion access to 24 hours. Native receipts and immutable chain history have separate retention. Encrypted storage and scoped access do not establish statutory compliance or distributed erasure.

## API

Every private request requires `Authorization: Bearer <profile token>`. The token maps server-side to a principal, classification, task, credits and eligible priorities. Client origin, site and application-profile overrides are rejected. The synthetic profile accepts the fixed exercise corpus, a catalogue model or `auto`, and bounded text-only, non-streaming OpenAI chat inputs. No provider credentials are needed.

- `POST /v1/chat/completions` returns the OpenAI-shaped completion after a real mock execution and certified settlement. It waits up to 20 seconds, then returns HTTP 202 and a job status URL. `Prefer: respond-async` returns HTTP 202 immediately.
- `POST /v1/market/jobs` is the explicit asynchronous path. Use the returned `Location` and handle to poll `GET /v1/market/jobs/{id}`. Only the submitting account can read private job details. Settled jobs expose receipt and block identifiers, timing, actual credits and refund. Completion content can only be loaded during its vault retention period.
- `POST /v1/market/quote` estimates credits against current eligible offers. The estimate can be unavailable or change before allocation. The signed maximum always bounds payment.
- `GET /v1/market/summary` serves the authenticated employee's budget figures alongside aggregate ledger metadata, recent transaction hashes and configured provider capacities. The browser polls this backend and marks stale or unavailable data.

Extensions use `X-Priority`, `X-Deadline-Ms` (absolute Unix milliseconds), `X-Max-Credits` (whole credits), `X-Max-Unit-Bid` (adjusted hundredths per 100 milli-RWU), and `Idempotency-Key`. `X-Tier` and `X-Request-Id` are accepted aliases. A supplied `X-Data-Class` must match the authenticated profile. A repeated key returns its original job, while changed input under an existing key returns 409. An omitted idempotency key starts new logical work. Clients using large deadlines should use the asynchronous endpoint.

Job states include a private `SUBMITTED` state, certified `PENDING`, `RESERVED` and `DISPATCHED`, and terminal/uncertain states for expiry, cancellation, refund, settlement, dispute and unknown execution. The bridge exposes completion awaiting settlement based on a retained result, plus separate observed admission, actual execution start, finish, receipt observation and certified settlement timestamps. Provider admission may refuse a certified reservation if physical availability or receiving policy changed. Such execution uncertainty remains visible and fenced.

## Integration, compatibility and qualification

This is a new genesis profile and key domain. The v1 market, the older three-tier policy, the legacy simulator contracts and the confidential-audit ledger keep their previous semantics and replay. Do not copy v1 balances directly into a v2 genesis while commitments remain unresolved. Reconcile and authorize the opening distribution first. The v2 portal reuses the established government portal’s visual system and uses separate routes on the v2 loopback listener.

The confidential-audit Groth16 profile stays available independently. V2 can seal classes out of per-job bids through genesis and uses the existing encrypted vault and native hybrid receipt registry. End-to-end Groth16 settlement through this priority API and external provider clearing require separate integration. GreenPT, HELD and physical GPU providers are excluded from demo offers until their authorization, capacity measurement, usage and settlement adapters are qualified. No hidden mock fallback or paid calls are configured.

```sh
uv pip install --python .venv-secure/bin/python -e 'tooling[dev]' \
  -r tooling/requirements-qualification.txt \
  -r submissions/fairshare/openai-audit/requirements.txt
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m pytest tooling/tests/test_block_market.py -q
.venv-secure/bin/python -m inferentienet.block_market.benchmark --stage-seconds 20 --out /tmp/market-benchmark.json
.venv-secure/bin/python submissions/fairshare/block-market/evaluate.py --out /tmp/market-comparison.json
tooling/scripts/qualify.sh
```

The benchmark uses actual certified blocks and the mock inference path. The paired evaluation reuses sampled OneGov catalogue demand, router baselines and the original-work evaluator. Its completions are virtual receiver events, with the same modeled offers and horizon across all six modes. The comparison excludes paid models, uses a 24-second virtual horizon, and retains outstanding long-deadline work in the denominator. The provider and validator outage scenarios test distinct failure models. These scenarios and the measured local benchmark are separate forms of evidence.

[Qualification results and evidence matrix](../../../evidence/block-market/README.md)

[Reproduceerbare juryrepetitie, bewijs en pitchdeck](jury/README.md)
