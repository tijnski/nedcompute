# Jury acceptance rehearsal — NEDcompute

**Scope:** review of integration snapshot `ea40bf061bc3f16018aa5c9b6638541469622967` on 9 December 2026 against the Dutch challenge brief and [official criteria](../judging-criteria.md). This is an independent documentation/checklist change, not a new test run. The user's separate /chat work and open market PR #14 are not included in this snapshot. Do not equate historical test evidence with the next submitted revision.

## Acceptance matrix

| Criterion | Source/evidence available | Before submission |
|---|---|---|
| M1: internal and external routing, at least two of four government roles, explicit simulation labels | [Demo](../../submissions/fairshare/demo.py), [runtime test](../../tooling/tests/test_combined_runtime.py), [live session](../../submissions/fairshare/netcompute-live/README.md) | Rehearse a local and a peer route, then a refusal. Identify each logical organisation as a mock role and each backend as mock, separately live-verified, or not connected. |
| M2: routing criteria, consumer and provider inputs | [Policy](../../data/policy.yaml), [router](../../tooling/inferentienet/router.py), [routing criteria](../routing-criteria.md), [audited API](../../submissions/fairshare/openai-audit/openapi.yaml) | Show effective policy, compatible model, available capacity, receiver protection, priority and cost with the actual route decision. |
| M3: legal vehicle and rationale | [Governance](../team/GOVERNANCE.md) | Present a proposed temporary GDI cooperation covenant with accession terms and SLAs; explicitly state that legal basis and approvals are not established. Ask the on-site jurists to record feedback. |
| M4: scarcity and two-sided settlement | [Admission](../../tooling/inferentienet/admission.py), [market profile](../../submissions/fairshare/onchain-market/README.md), [gateway credit clearing](../../submissions/fairshare/openai-audit/SETTLEMENT-REPLICAS.md) | Show who gets priority, local reserve, admission/refusal, reservation versus consumed credit, and consumer debit/provider credit. Distinguish the live profile's per-job open-class settlement from the API profile's cohort-based clearing. Do not present a reservation as a completed payout. |
| M5: open source and readable explanation | [README](../../README.md), [code licence](../../LICENSE), [data licence](../../LICENSE-DATA), [evidence index](EVIDENCE_INDEX.md) | **Open:** repository is private; owner must approve a reviewed public export or safe publication before Alkemio submission. |
| S1: configurable auditable decisions | [Policy](../../data/policy.yaml), [receipt specification](../../submissions/fairshare/openai-audit/RECEIPT.md) | Demonstrate a policy-driven route and its explanation. Do not invent excluded providers when the receipt does not expose them. |
| S2: governance and conflict escalation | [Governance](../team/GOVERNANCE.md) | Explain local owner/operator → federation coordination → board/SLA dispute process. |
| S3: deploy, join, manage simply | [Quickstart](../../README.md#quickstart), [qualification](../../tooling/scripts/qualify.sh), [release checklist](RELEASE_CHECKLIST.md) | Run exact final clean checkout and rehearse a peer outage/recovery. Be explicit about Python/OpenSSL/Go prerequisites. |
| C1: EIF interoperability | [Governance](../team/GOVERNANCE.md#interoperability-and-scale-c1-c3) | Explain legal, organisational, semantic and technical layers. |
| C2: concrete token-use settlement | [Credit clearing](../../submissions/fairshare/openai-audit/SETTLEMENT-REPLICAS.md), [receipt specification](../../submissions/fairshare/openai-audit/RECEIPT.md) | Show input/output token estimates versus measured token counts, tariff version, fictional credits and both settlement sides. Mock OpenAI responses omit actual usage. |
| C3: scaling beyond four organisations | [Governance](../team/GOVERNANCE.md#interoperability-and-scale-c1-c3) | Describe fifth-member onboarding, identity, model catalogue, capacity commitment and directory; not a claim of large-scale performance. |

Bonus/related challenge goals: show simulated capacity/backlog and the local-only refusal. The documented `deadline-spread` optimisation is a simulator, not the live runtime. Avoid claiming GPU savings from fictional work or one provider call.

## /chat integration handoff (no UI files changed)

Use the existing OpenAI-compatible API, not a second classification contract. The Dutch challenge mentions tags as an example; it does not prescribe a classification enumeration. The starter explicitly calls its own taxonomy a hackathon simplification.

| Display label | Request metadata value | Existing synthetic placement policy |
|---|---|---|
| Openbaar | `openbaar` | Own, federation, research, commercial subject to provider constraints |
| Intern | `intern` | Own, federation, research, commercial subject to additional provider constraints |
| Vertrouwelijk | `vertrouwelijk` | Own/federation, not commercial |
| Bijzonder — blijft binnen eigen organisatie | `bijzonder` | Own only |

Use `nedcompute.classification` in the request's `metadata` object. The API also accepts public/internal/confidential/restricted aliases. Display Dutch labels, send the native values. The demo policy is not a BIO2/AVG certification. For any future real confidential workload, use local-only until the origin has an approved mapping and legal/security basis; do not silently change the existing synthetic comparison policy. GreenPT's separate live profile only permits explicitly authorised public/synthetic demo data.

Priority: display Interactief / Batch / Kritiek; send `nedcompute.priority` = `normal` / `batch` / `critical`. The current parser maps these to interactief / batch / kritiek. The application grant defines available classifications and priority; the client cannot override the minimum classification or obtain critical service without authorisation. An organisation switch in the demo requires an appropriate server-side enrolled identity. Never trust a browser-supplied organisation identifier or expose a service credential in client code.

Example (synthetic content only):
```json
{
  "model": "nedcompute-auto",
  "messages": [{"role":"user","content":"Vat dit fictieve beleidsdocument samen."}],
  "metadata": {
    "nedcompute.classification": "bijzonder",
    "nedcompute.priority": "normal"
  }
}
```

[Protocol implementation](../../tooling/inferentienet/openai_audit/protocol.py) · [API contract](../../submissions/fairshare/openai-audit/openapi.yaml) · [Identity and receipt documentation](../../submissions/fairshare/openai-audit/README.md)

After a response, retain its `x-nedcompute-receipt` value where authorised. The restricted receipt can show effective class, tier, model, logical provider site, policy version, route explanation where available, and credit/usage state. Preserve its signed bytes; render authorised fields using a validated parser. Do not infer settlement, proof status or a routing reason from the generated answer. Missing values are unknown, not zero. No raw prompt/output in a shared dashboard or public proof explorer; use the existing scoped disclosure route and grant if applicable. Keep the synthetic-data notice persistent. The API's mock SSE is buffered and its answers are simulated.

### Rehearsal cases — pending execution on final candidate

- [ ] J1: An authorised local-only synthetic request stays at origin. Show actual effective class and provider.
- [ ] J2: A permitted synthetic request with unavailable local capacity or model uses a different eligible government mock role. Show both logical organisations and the actual explanation.
- [ ] J3: Force lack of eligible local capacity for a bijzonder request: reject or defer, never dispatch to external capacity. Use a fixture or the canonical federation demo if the chat profile lacks a capacity control.
- [ ] J4: Request a class below the enrolled minimum or unauthorised critical priority: permission denied before admission. [Existing gateway tests](../../submissions/fairshare/openai-audit/tests/test_openai_audit.py) cover relevant denial paths; repeat against the integrated UI/API.
- [ ] J5: Compare authorised priority tiers under scarcity. Use the actual market profile or simulator; protect local and critical reserve; distinguish current 15-minute synthetic scheduling windows from any new 500 ms market-block mechanism.
- [ ] J6: Show a reservation and a verified receipt, then an observed two-sided settlement. For cohort clearing, run sufficient permitted synthetic jobs or use the explicitly labelled separate market profile; do not assert a payout from a single job.
- [ ] J7: Open receipt/proof view, distinguish signed mock execution evidence from proof of physical computation. Report exact scope of any encryption/retention claim.
- [ ] J8: Start clean checkout and complete qualification, then manually rehearse /chat if mounted. Record exact commit, command, status, date and observed route/receipt IDs; keep all evidence synthetic/sanitised.

## Simulation legend for the portal and pitch

| Component | Accurate label on the reviewed snapshot |
|---|---|
| Government roles/validators | Illustrative/mock organisations; no official participation claimed |
| Default gateways, market and API inference | Working local software; mock inference; fictional capacities and credits |
| GreenPT EU | Separate recorded HTTP 200 on public synthetic content; not a live connection in the default integrated chat path |
| HELD | Fixture-tested adapter seam; not a connected scheduler provider |
| Physical worker profile | Separate operator-configured real model path; not evidence of physical execution in the audited API |
| Audit and signatures | Real cryptographic verification over synthetic records; development setup, single-host scope; Groth16 classical |
| Encrypted blobs | Opt-in commitment with prunable validator sidecar, not ciphertext inside blocks; expiry does not establish deletion of all other copies |

Source: [integration status](STATUS.md), [release candidate](RELEASE_CANDIDATE.md), [evidence index](EVIDENCE_INDEX.md). The release candidate record reports a clean local qualification on `38257951ed12d2d911f8dace09833c444d4e3970` (552 Python, 14 gateway and 22 trust tests), not on the head reviewed here. A fresh qualification is required for subsequent changes. Hosted CI was blocked by the account spending/payment restriction; no exact final candidate Linux run is established here.

## Proposed Alkemio explanation (subject to jurist/owner review)

NEDcompute laat zien hoe zelfstandig beheerde overheids-gateways toegestane AI-opdrachten kunnen delen, terwijl de bronorganisatie de dataclassificatie en de ontvanger de capaciteit beheert. De router filtert op classificatie en model, en weegt vervolgens onder meer prioriteit, beschikbare capaciteit en kosten. Bijzonder werk blijft binnen de eigen kolom; de ontvangende gateway toetst nieuwe opdrachten aan de eigen capaciteitsgrenzen. Verrekening maakt zowel geleverde als afgenomen capaciteit zichtbaar. Ontvangstbewijzen en auditbewijzen ondersteunen controleerbaarheid. De standaarddemo gebruikt synthetische gegevens, fictieve capaciteit en credits en gesimuleerde inferentie. GreenPT EU is afzonderlijk met openbare synthetische data getest; dit is geen aansluiting van de genoemde overheidsorganisaties.

Voor een beperkte pilot stellen wij een tijdelijk samenwerkingsconvenant onder de bestaande GDI-governance voor, aangevuld met toetredingsafspraken en dienstverleningsovereenkomsten. Dit legt verantwoordelijkheden, capaciteit, prioriteit, tarieven, incidenten en geschillen vast zonder een bestaand wettelijk kader te veronderstellen. Deelnemers houden hun eigen beslisbevoegdheid; een gezamenlijke raad beheert afgesproken federatieregels. Juristen moeten onder meer fiscale geheimhouding, privacyrollen, aanbestedingsrecht, BIO2 en AI Act-verplichtingen toetsen voordat echte gegevens of capaciteit worden ingezet. Er is nog geen bestuurlijke of juridische goedkeuring.

## Final submission gate

- [ ] Jurist feedback recorded and governance claim checked.
- [ ] Final integration commit selected; release checklist reviewed. Open market PR and separate /chat work reconciled by integrator.
- [ ] Clean reproducibility/qualification on the selected commit; all jury rehearsal cases recorded.
- [ ] Public export reviewed for private history, credentials, identifiers, worklogs and licence/attribution. Existing private source must not simply be made public without approval.
- [ ] Public code URL opens for unauthenticated jury; README points to runnable demo and exact evidence.
- [ ] Deck no more than 10 slides and spoken pitch no more than 3 minutes; choose a measured rehearsal rather than asserting duration.
- [ ] Alkemio submission by 10 December 2026 14:00 CET, per existing [event instructions](../../EVENT.md); owner submits and checks receipt.

This file records review and proposed actions only. No new runtime tests, legal verification, publication, deployment, merge or submission was performed for this change.
