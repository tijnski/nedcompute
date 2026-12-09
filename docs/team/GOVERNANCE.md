# Governance proposal for a bounded OneGov pilot

**Status:** proposal to discuss with challenge owners and jurists, 9 December 2026. Not an agreement, legal advice, procurement decision or production authorisation. No government organisation has confirmed participation or approved a data-sharing or tariff arrangement through this prototype.

## Legal and administrative vehicle (M3)

Propose a time-limited **cooperation covenant under existing GDI governance**, with an accession schedule per independent participant and bilateral/multilateral service-level agreements (SLAs). The covenant establishes purpose, shared decision rights and a pilot board; the SLA makes local capacity commitments, service classes, acceptance, incident escalation, tariff and exit enforceable where appropriate. This avoids assuming a new legal entity or a central controller. A common arrangement may be an alternative if a durable delegated structure proves necessary; the [official Dutch brief](../../resources/OneGov3_Challenge_Brief_Overheid_Inferentie_Netwerk.pdf) flags a Royal Decree for central-government participation and unresolved legal questions. Jurists must determine the suitable instrument, privacy roles, fiscal secrecy, procurement treatment, security and AI obligations. No exemption or lawful basis is claimed.

Start with public or synthetic test data only. The origin remains responsible for task and data. A receiving member controls its own infrastructure and may decline. Real sensitive data, including confidential records pending legal/security approval, must stay in the originating organisation. The starter's synthetic `vertrouwelijk` federation policy is retained for comparable experiments, not production authority. `bijzonder` is never routable outside the origin. GreenPT is restricted to public/synthetic demo work under explicit permission, pinned EU endpoint, and an independent external-provider agreement before real use.

## Decision rights and escalation (S2)

| Domain | Proposed accountable owner | Operating procedure and escalation |
|---|---|---|
| Classification and data rights | Origin data owner, supported by privacy/security officer | Register allowed task/model/data profile; default deny unknown class; flag sensitive data local-only; origin may revoke access immediately |
| Identity and admission | Origin authorises application; receiving gateway operator decides final acceptance | Server maps identity to origin/tier; receiver verifies membership, class, compatible model, queue and work limit; never trusts client tier alone |
| Capacity commitment | Receiver infrastructure owner | Publish versioned non-sensitive capacity and protected local headroom; declare maintenance; receiver sets hard cap and may lower new admissions when degraded |
| Allocation and priority | Pilot board approves weights/tiers; receiver enforces | Authorised critical first, interactive next, batch last; initial equal weights (1 per participating organisation) proposed, not agreed; critical/local reserves within hard cap; borrowing reclaim only on future dispatch |
| External budget | Each gateway's financial owner; account custodian sets total | Fixed non-overlapping EUR sub-budgets; sum ≤ approved account allocation; unknown pricing blocks live dispatch; no shared dynamic money lending |
| Tariffs | Board + financial controllers | Versioned rate schedule approved before a run; estimate on reservation, reconcile on verified execution; publish both supplied and consumed work |
| Incident/security | Local incident lead with federation incident coordinator | Suspend affected peer or profile; retain attempts with unknown execution/liability; notify participating operators; investigate and document corrective action; do not blindly retry |
| Joining | Board approves on application; each receiver independently grants access | Verify authority/identity, security controls, compatible schema/policy, capacity and settlement commitments; use mock conformance first; add to peer directory and versioned weights only after approval |
| Leaving | Member's authorised representative and board | Stop new admissions at effective date, revoke access; drain confirmed accepted work or cancel unstarted work; reconcile unknown liabilities and disputed receipts; remove membership/weights only after cutover |
| Disputed charge | Consumer and provider financial controllers; neutral board reviewer | Freeze disputed line, retain sanitised attempt IDs, version and usage evidence; compare provider/consumer records; settle undisputed balance; if unresolved escalate under SLA dispute clause; no unilateral automatic debit |

The proposed pilot board has one authorised representative per member. Routine configuration changes require a majority of participating members, with affected providers affirmatively accepting new capacity or tariff obligations; changes affecting data boundaries require explicit approval of every affected origin and its security/privacy officers. An operator can stop admissions immediately for a local incident without board permission; recovery requires receiver sign-off. Board records version, approver, effective time, reason, and rollback plan for every shared policy change. These thresholds are proposals, not confirmed voting rules.

## Capacity and allocation mechanism (M4)

1. Reserve a configured outstanding work budget at each receiver. Protect own work and authorised critical work inside that hard budget. External and noncritical limits may overlap; never create extra capacity. Queue and request bounds apply.
2. Within the first nonempty priority class, dispatch by least charged reference work divided by approved organisation weight. Already reserved/running work counts; idle shares may be borrowed if enabled. A returning member regains priority for future dispatches, not preemption of an executing task.
3. Accept, reserve and register an attempt atomically. Release receiver lock for I/O. Confirmed terminal state releases liability; ambiguous timeout retains it until reconciliation or explicitly authorised restart. A failed admission does not allocate capacity.
4. Record original offered work independently of placement; compare all original demand and own-user outcomes as in [evaluation](EVALUATION.md). Publish per-member/tier service and re-evaluate weights at pilot review; a network-wide mean is not a fairness guarantee.

These rules follow the [team's admission contract](../../submissions/fairshare/contracts/admission.md). They are implemented in [`admission.py`](../../tooling/inferentienet/admission.py) and configured under `fair_share` in [`data/policy.yaml`](../../data/policy.yaml). The actual pilot would set weights, budget window, numerical reserves and escalation thresholds jointly; the starter's existing configured priority/receiving protection remains the baseline.

## Settlement (M4, C2)

The inherited [ledger source](../../tooling/inferentienet/settlement.py) estimates charges at placement: destination reference work divided by speed factor and 3,600 gives modeled GPU-hours; multiply by the configured provider tariff and tier multiplier. Per organisation debit consumed federation capacity, credit supplied capacity, and show external placement estimates separately. It does not establish performed or settled work. The [busy-day ledger](../../evidence/evaluation/baseline/drukke-dag/coordinated/ledger.csv) is synthetic.

Proposed SLA billing events:

- A reservation creates a maximum liability/hold, not delivered work or invoice. Cancelling unstarted work releases the hold.
- A completed attempt produces a receipt with attempt ID, model, execution state, usage source, policy and tariff version, time and amount. Reconcile only confirmed usage; unknown remains unresolved, not free.
- Use internal netting per settlement period: receivable for verified capacity supplied minus payable for verified capacity consumed. External charges are separate per provider and tenant. Duplicate executions are investigated; actual incurred costs remain visible but useful original work is counted once. No fabricated token, energy or cost values.
- Example **proposed illustrative** token tariff (not an actual provider price): EUR 0.001 per 1,000 input tokens and EUR 0.004 per 1,000 output tokens. 2,000 input plus 1,000 output tokens -> EUR 0.006 at this schedule, debited to consumer and credited to provider if covered by verified receipt. Real rates require documented model/version, tier, pricing source and budget. If the provider does not report tokens or price, actual settlement is null/pending; never assume zero. A local-only task that fails policy is not charged for external execution.

No cryptotokens, blockchain or automatic production settlement are required for P0. The prototype also demonstrates this settlement on a permissioned four-validator ledger with fictional internal credits ([market profile](../../submissions/fairshare/onchain-market/README.md)); that profile is optional, not a crypto asset and not a requirement of the covenant. Signatures can establish receipt attribution/integrity but not by themselves prove computation.

## Interoperability and scale (C1, C3)

| European Interoperability Framework layer | Pilot design |
|---|---|
| Legal | Covenant, accession, SLA, privacy/security and procurement review before real data |
| Organisational | Independent capacity owner, origin authority, escalation board and financial controllers |
| Semantic | Versioned shared IDs, state/reason codes, data-class/tier definitions, work units and usage sources |
| Technical | OpenAI-compatible internal gateway, federated routes, additive read-only snapshot, provider adapter |

A fifth member needs an authorised identity, peer endpoint, accepted model/policy version, compatible schema, capacity and billing schedule. At 50 members avoid full-mesh status polling via a signed metadata directory or regional aggregation (future design); receiver admission remains authoritative, no central prompt collection. Test compatibility, stale status and capacity invariants before joining. HELD could later implement the same provider interface; no HELD connection or fifty-member deployment has been tested.

## Confirmed vs open

Confirmed **team design instructions**: preserve starter policy for comparison, local-only bijzonder, GreenPT EU public/synthetic profile, fixed sub-budgets, development in a private repository until release, explicit unknown status and no fake measurements. Confirmed **technical observations**: mock routing with fair-share admission, the credit-market and confidential-audit demonstrations on synthetic data, and one bounded GreenPT EU request; see the [evidence index](../integration/EVIDENCE_INDEX.md). Proposed and unconfirmed: covenant, SLA, weights, voting, real tariff and legal basis, real federation identity, security certification and production rollout. Questions for jurists: classification mapping (especially tax/fiscal secrecy), purpose and controller roles, procurement/competition, BIO2, AI Act obligations, retention/deletion, governing body and dispute process. Record any subsequently confirmed answer with date and source; none is recorded here.
