# Agent 2 — Federatieve runtime en GreenPT

Je werkt aan de tweedaagse OneGov-hackathon in de **private** repository https://github.com/tijnski/onegov3-inferentie-netwerk. Bouw de runtimebijdrage op branch **`hackathon/runtime-greenpt`**. GreenPT is een verplichte EU-cloudprovider in dit ontwerp. Werk door tot een reviewbare implementatie; claim alleen werkelijk geverifieerde werking.

## 1. Lees eerst de bevroren afspraken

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

Lees vervolgens `gateway.py`, de bestaande HTTP-tests, `docs/architecture.md` en `docs/integrations/greenpt-api.md`. De contracten zijn integratoreigendom. Gebruik hun exacte veldnamen, typen en gedrag; meld noodzakelijke contractwijzigingen zonder ze zelf door te voeren.

## 2. Eigen branch en worktree

Inspecteer eerst `git status`, bestaande branches en `git worktree list`. De remote taakbranch bestaat al. Voer eerst `git fetch origin` uit. Alleen als de lokale branch en doelmap nog niet bestaan:

```bash
git worktree add -b hackathon/runtime-greenpt ../onegov3-runtime origin/hackathon/runtime-greenpt
cd ../onegov3-runtime
```

Bestaat de lokale branch zonder worktree, gebruik `git worktree add ../onegov3-runtime hackathon/runtime-greenpt`. Is hij al uitgecheckt, inspecteer en hervat zijn toegewezen map. Start niet opnieuw vanaf `origin/main`; forceer niets. Controleer `origin` en gebruik bestaande authenticatie zonder credentials te printen.

## 3. Jouw eigenaarschap

Je mag uitsluitend wijzigen:

- `tooling/inferentienet/gateway.py`
- `tooling/inferentienet/providers/**`
- `tooling/inferentienet/runtime_admission.py`
- `data/providers.yaml`
- `tooling/tests/test_runtime_*.py`
- `tooling/tests/test_greenpt_*.py`
- `submissions/fairshare/runtime/**` — configuratie, voorbeeld-environment en runinstructies
- `worklogs/agent-2.md`

Wijzig geen router, modeltypen, pure admissionfunctie, simulator, policy, dashboard of gedeelde contracten. Voeg geen dependencies toe en wijzig geen `pyproject.toml` zonder integratorbesluit. Gebruik standaardbibliotheek en bestaande dependencies. Bestaande API’s blijven compatibel.

## 4. Maak uitvoering vervangbaar

Behoud één gateway per fictieve organisatie, met interne en externe API. Een ontvangende gateway toetst opnieuw zijn eigen regels; een centrale broker vervangt deze verantwoordelijkheid niet.

Maak een mockbackend en een GreenPT-backend volgens `backend.md`. Gebruik voor GreenPT de regionale APIbasis **`https://api.eu.greenpt.ai/v1`**. Credentials komen uitsluitend uit environment/secretconfiguratie. Gebruik een exact geconfigureerd model dat op deze regionale endpoint beschikbaar is; verzin geen modelnaam en gebruik geen stilzwijgende globale fallback. Leg configuratie en ontbrekende vereisten helder vast.

Tests draaien standaard zonder betaalde netwerkcalls. Mockmodus schakelt nooit automatisch naar GreenPT. Een mislukte live call wordt geen gesimuleerd succes. Gebruik uitsluitend openbare of synthetische demo-inhoud; prompts, antwoorden en sleutels horen niet in operationele logs of dashboards.

Handhaaf de bestaande classificatie: `bijzonder` uitsluitend lokaal; `vertrouwelijk` eigen organisatie/overheidsfederatie. Het eerste GreenPT-profiel accepteert uitsluitend expliciet openbare, synthetische demo-inhoud. Ontbrekende classificatie faalt gesloten. Verbind afzender en prioriteitsrechten aan gecontroleerde gateway-identiteit; accepteer geen onbewezen `X-Origin-Org` of zelfgekozen kritieke bevoegdheid.

## 5. Atomic admission en lifecycle

Agent 1 levert `check_admission(request, snapshot, policy) -> AdmissionDecision`. Jij beheert actuele toestand. Onder dezelfde ontvangende lock: maak de snapshot, controleer, reserveer of accepteer atomair. Doe daarna de netwerkcall buiten de lock. Zo kunnen gelijktijdige afnemers niet dezelfde vrije ruimte besteden.

Gebruik voor dispatch ook de pure `select_next(candidates, snapshot, policy) -> str | None` van agent 1. Selecteer een geaccepteerde wachtrijpoging en markeer haar running onder dezelfde lock. Reserveer niet opnieuw. Bewaak in-flightconcurrency afzonderlijk van het werkbudget en volg de vastgelegde fairnessvensters zonder outstanding werk te wissen.

Houd reservering, wachtrij, uitvoering en terminale toestand apart volgens het contract. Registreer extern verbruik per serviceklasse en verbruikte kritieke reserve. De reserve ligt binnen de hardcap. Een verlopen reservering mag alleen nog niet gestart werk vrijgeven; een timeout bewijst niet dat een lopende provideropdracht is gestopt.

Gebruik de afgesproken request- en attempt-ID’s. Een onzekere timeout mag **nooit automatisch een dubbele inferenceaanvraag** veroorzaken. Markeer de uitkomst als onzeker en volg het contract voor herstel en boekhouding. Ook annulering of gateway-disconnect geeft geen bewijs dat een externe provider niets heeft uitgevoerd.

Behoud bestaande request-/responsevormen waar mogelijk. Bouw geen streaming, nieuwe lease-API of automatisch herstartprotocol buiten het afgesproken MVP. Je kunt provider-unit tests en runtimeadministratie parallel ontwikkelen tegen contractgetrouwe fixtures. Volledige integratie met agent 1 blijft zichtbaar als pending totdat die werkelijk getest is.

## 6. Afzonderlijke EURbudgetten en usage

Iedere fictieve organisatiegateway krijgt een eigen expliciet, vast EURbudget, ook wanneer dezelfde GreenPT-key wordt gebruikt. De som past binnen het gereserveerde accountbudget. Providercredits zijn geen organisatiebudget. Reserveer vóór dispatch conservatief volgens het contract. Ontbrekende benodigde prijsinformatie blokkeert live dispatch. Een herstart mag verbruikt budget niet aanvullen: persisteer/reconcilieer of blokkeer live gebruik tot een expliciete veilige herstartallocatie.

Houd geschatte en werkelijk gerapporteerde input-/outputtokens apart. `max_tokens` is een limiet, geen werkelijk verbruik. Verreken na bekende completion; geef bij een onzekere timeout niet automatisch het hele gereserveerde bedrag terug. Toon het onderscheid tussen demonstratietarieven en verifieerbare providerkosten. Koop geen credits en wijzig geen abonnement.

## 7. Read-only dashboardendpoint

Implementeer **`GET /demo/v1/snapshot`** exact volgens `snapshot.schema.json`. Agent 3 moet vanaf fixtures naar deze endpoint kunnen overschakelen zonder schemawijziging. Lever herkomst, modus, recente beslissingen, capaciteitseenheden, lifecycle en usage. Onbekende waarden blijven herkenbaar onbekend. Geen prompts, secrets, volledige antwoorden of beheeracties in deze read-only interface.

## 8. Acceptatie en bewijs

Test ten minste:

1. Gelijktijdige requests kunnen hardcap, externe limiet en EURbudget niet overschrijden.
2. Kritieke reserveconsumptie telt mee; lokale bescherming blijft geldig.
3. Ontbrekende/verboden classificatie veroorzaakt geen GreenPT-call.
4. Ontbrekende key, ongeldige regionale modelconfiguratie en providerweigering falen expliciet.
5. Timeout na mogelijke acceptatie veroorzaakt geen automatische retry of dubbele afrekening.
6. Successen, fouten en annuleringen volgen de afgesproken lifecycle.
7. Usage is werkelijk of als schatting gelabeld; onbekende kosten worden niet nul.
8. Snapshot voldoet aan het schema en bevat geen secrets of promptinhoud.

Voer relevante bestaande en nieuwe tests plus lint uit. Een live smoke-test mag uitsluitend binnen beschikbare toestemming, geconfigureerde budgetten en bestaande credits; geen credentials zoeken buiten toegestane configuratie. Ontbreekt dit, lever een volledig geteste adapter en vermeld **live connectivity not verified**.

Werk alleen je eigen werklog bij. Commit en push naar `hackathon/runtime-greenpt`; een draft PR is optioneel. Merge niets, verander geen zichtbaarheid en publiceer niets. Rapporteer commit, gewijzigde bestanden, exacte testcommando’s/resultaten, runtimehandleiding, schema-compatibiliteit, live/mockstatus en resterende integratiepunten.
