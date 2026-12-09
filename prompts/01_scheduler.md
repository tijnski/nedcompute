# Agent 1 — Routering, fair share en simulatie

Je werkt aan de tweedaagse OneGov-hackathon in de **private** repository https://github.com/tijnski/onegov3-inferentie-netwerk. Bouw de schedulerbijdrage op branch **`hackathon/scheduler`**. Werk zelfstandig door tot een reviewbare implementatie met bewijs. Implementeer uitsluitend jouw werkstroom; andere agents bouwen de runtime, het dashboard en de evaluatiedocumentatie.

## 1. Lees eerst het gezamenlijke ontwerp

Lees vóór wijzigingen:

- `AGENTS.md`
- `docs/team/ARCHITECTURE.md`
- `submissions/fairshare/OWNERSHIP.md`
- `submissions/fairshare/INTEGRATION.md`
- `submissions/fairshare/contracts/README.md`
- `submissions/fairshare/contracts/admission.md`
- `submissions/fairshare/contracts/backend.md`
- `submissions/fairshare/contracts/snapshot.schema.json`
- `submissions/fairshare/contracts/evaluation.md`

Deze contracten zijn bevroren en worden beheerd door de integrator. Lees daarnaast de bestaande router, modellen, simulator, policy, schemas en relevante tests. Behoud herkomst en licenties van de GovTechNL-starter. Bestaande functionaliteit is geen nieuwe teamprestatie.

## 2. Gebruik een eigen worktree

Inspecteer eerst `git status`, bestaande branches en `git worktree list`. Bescherm bestaande wijzigingen. De remote taakbranch bestaat al. Voer eerst `git fetch origin` uit. Alleen als de lokale branch en doelmap nog niet bestaan:

```bash
git worktree add -b hackathon/scheduler ../onegov3-scheduler origin/hackathon/scheduler
cd ../onegov3-scheduler
```

Bestaat de lokale branch al zonder worktree, gebruik `git worktree add ../onegov3-scheduler hackathon/scheduler`. Is hij al uitgecheckt, inspecteer en hervat zijn toegewezen map; forceer niets. Start niet opnieuw vanaf `origin/main`. Controleer `origin` en gebruik bestaande authenticatie zonder tokens te printen.

## 3. Jouw bestandseigenaarschap

Je mag uitsluitend wijzigen:

- `tooling/inferentienet/router.py`
- `tooling/inferentienet/model.py`
- `tooling/inferentienet/admission.py` — nieuw
- `tooling/inferentienet/simulate.py`
- `data/policy.yaml`
- `data/schemas/policy.schema.json`
- `tooling/tests/test_fairshare_*.py`
- `worklogs/agent-1.md`

Wijzig geen gateway, providers, runtimeadministratie, dashboard, gedeelde contracten, README of bestanden van andere agents. Voeg geen dependencies toe en wijzig geen `pyproject.toml` zonder integratorbesluit. Gebruik de bestaande Python-runtime, standaardbibliotheek en projectdependencies. Een noodzakelijke wijziging buiten jouw scope beschrijf je concreet in je eigen werklog.

## 4. Bouw expliciete, deterministische capaciteitsregels

Behoud de federatieve architectuur: iedere organisatie beslist lokaal en iedere ontvanger houdt zijn eigen toelatingsrecht. De scheduler beslist met code en configuratie. Een LLM bepaalt geen route, prioriteit, budget of verrekening.

Implementeer beide bevroren interfaces:

```python
check_admission(request, snapshot, policy) -> AdmissionDecision
select_next(candidates, snapshot, policy) -> str | None
```

Gebruik exact de typen, veldnamen, eenheden en redenencodes uit `admission.md`. Beide functies zijn puur: geen netwerkverzoeken, kloklezingen, verborgen globale toestand of mutaties. `check_admission` beoordeelt een nieuwe poging; `select_next` kiest een al geaccepteerde wachtrijpoging en reserveert niets opnieuw. Agent 2 verricht respectievelijk check/reservering en selectie/overgang naar running atomair. Jij bouwt de beslisregels, niet die lock of runtimeboekhouding.

Ondersteun een harde totale capaciteitsgrens, bescherming van lokale gebruikers, een extern werkbudget en de geautoriseerde reserve voor `kritiek`. De kritieke reserve is onderdeel van de bestaande capaciteit en creëert geen extra capaciteit. Verbruik van die reserve moet meetellen. Behoud de klassen `kritiek`, `interactief` en `batch`; volg voor fairness en wachtrijvolgorde het contract. Ontwerp geen concurrerend algoritme buiten dat contract.

Behandel werk in expliciete eenheden. De starter bevat al tokengewogen referentie-GPU-seconden. Presenteer die fictieve schatting niet als gemeten GPUtijd. Kosten, tokenwerk, aantallen aanvragen en geheugen zijn niet uitwisselbaar. Houd hard policyfilteren gescheiden van prestatie- of kostenafwegingen.

Behoud de bestaande classificatie: `bijzonder` blijft binnen de eigen organisatie; `vertrouwelijk` mag volgens de starter binnen eigen organisatie en overheidsfederatie. Verander dit niet stilzwijgend. Ontbrekende of onbekende classificatie faalt gesloten. Een hogere prioriteit geeft nooit toestemming om een verboden provider te gebruiken.

## 5. Integreer zonder APIbreuk

Behoud `route(req, snapshots, world, mode=None, exclude=())`, bestaande dataclasses en `Decision.to_dict()`. Nieuwe velden krijgen compatibele defaults. Leg elke uitsluiting en capaciteitsbeslissing uitlegbaar vast, zonder prompts te loggen.

Voeg de modus `fair-share` toe via de afgesproken simulatiehaak. Houd bestaande `naive`- en `coordinated`-runs reproduceerbaar; `naive` is geen round-robin. Gebruik dezelfde vraag, netwerkgegevens en seeds. Exporteer oorspronkelijke aangeboden workloads en cumulatieve attemptrecords volgens `evaluation.md`. Weigeringen en resterend werk blijven in de noemer; retries tellen aanbod niet dubbel. Presenteer plaatsing niet als voltooiing. Verwar slotvertraging niet met echte tijd tot eerste token. Claim geen hardwarebesparing uit fictieve gegevens.

Wijzig policy en schema samen. Meld eventuele gevolgen voor gegenereerde LiteLLM-configs of demandbestanden aan de integrator; wijzig geen bestanden buiten jouw eigenaarschap. Vermijd modelmigratie, blockchain, tokenrewards en brede herbouw.

## 6. Acceptatiegevallen

Voeg betekenisvolle tests toe voor:

1. Dezelfde inputs geven dezelfde beslissing; inputs blijven ongewijzigd.
2. Een verboden dataroute blijft verboden bij overbelasting en kritieke prioriteit.
3. Extern werk gebruikt alleen zijn toegestane budget; lokaal beschermde ruimte blijft beschermd.
4. Kritiek werk kan een toegestane reserve benutten, maar nooit de hardcap overschrijden.
5. Eerdere kritieke consumptie telt mee; herhaalde kleine aanvragen omzeilen de reserve niet.
6. Volle capaciteit geeft een expliciete weigering/uitstelreden volgens het contract.
7. Ontbrekende, negatieve of ongeldige waarden volgen de afgesproken validatie.
8. `select_next` kiest deterministisch binnen de eerste geschikte prioriteitsklasse, rekent lopend werk mee en reserveert niet opnieuw; lege kandidaten geven `None`.
9. Bestaande routeruitkomsten en simulatiemodi blijven compatibel waar het teambeleid niets verandert; aangeboden werk en einduitkomsten reconciliëren.

Toon daarnaast een kleine scenariovergelijking waarin ook nadelige effecten zichtbaar mogen zijn. Meer bescherming van een ontvangende organisatie hoeft geen lagere gemiddelde vertraging op te leveren.

## 7. Verificatie en overdracht

Voer de relevante bestaande tests plus jouw nieuwe tests uit, evenals de vereiste lint- en schemacontroles. Begin bijvoorbeeld vanuit `tooling/` met de projectinstructies voor `pytest` en `ruff`; rapporteer de exacte werkelijk gebruikte commando’s. Gebruik geen gefingeerde PASS-statussen. Een ontbrekende runtime-integratie blijft als afhankelijkheid zichtbaar.

Werk alleen je eigen werklog bij met wijzigingen, ontwerpbeslissingen, uitgevoerde controles, resultaten en contractvragen. Commit en push naar `hackathon/scheduler`; open desgewenst een draft PR naar `main`. Merge niets. Verander geen repositoryzichtbaarheid en publiceer geen website of Alkemio-inzending.

Lever een eindrapport met commit, gewijzigde bestanden, tests en exitstatussen, verschil met upstream, beperkingen en overdracht aan agent 2. Benoem expliciet wat geïmplementeerd, gesimuleerd en nog niet geïntegreerd is.
