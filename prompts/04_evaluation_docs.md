# Agent 4 — Evaluatie, governance en controleerbaar bewijs

Je werkt aan de **private** repository https://github.com/tijnski/onegov3-inferentie-netwerk. Bouw de evaluatie en documentatie voor de tweedaagse OneGov-hackathon. Maak controleerbaar wat geërfd, gepland, geïmplementeerd en daadwerkelijk geverifieerd is. Start zelfstandig met de bestaande baseline; wacht niet op andere agents.

## 1. Werkplek en eigenaarschap

Lees eerst `AGENTS.md`, `docs/team/ARCHITECTURE.md`, `submissions/fairshare/OWNERSHIP.md`, `submissions/fairshare/INTEGRATION.md`, `submissions/fairshare/contracts/README.md`, `submissions/fairshare/contracts/evaluation.md`, `submissions/fairshare/contracts/backend.md`, `submissions/fairshare/contracts/admission.md` en `submissions/fairshare/contracts/snapshot.schema.json`. Lees daarnaast de officiële challengebrief, `docs/judging-criteria.md`, `docs/scenarios.md`, `docs/simulation.md` en `EVENT.md`.

Gebruik een eigen worktree en uitsluitend branch **`hackathon/evaluation-docs`**. De remote branch bestaat al: start vanaf **`origin/hackathon/evaluation-docs`**, niet vanaf `origin/main`. Fetch eerst en controleer bestaande branches, worktrees en wijzigingen. Bestaat de lokale branch al, gebruik die zonder `-b`; bestaat alleen de remote branch, maak de lokale branch daarvan. Is hij al uitgecheckt, inspecteer en gebruik uitsluitend jouw aangewezen directory. Verwijder of reset geen bestaand werk.

Jouw schrijfrechten binnen deze opdracht:

- `README.md`
- `docs/team/EVALUATION.md`
- `docs/team/GOVERNANCE.md`
- `docs/team/EVIDENCE.md`
- `docs/team/DEMO.md`
- `submissions/fairshare/evaluation/**`
- `evidence/evaluation/**`
- `tooling/tests/test_evaluation_*.py`
- `worklogs/agent-4.md`

De gedeelde contracten zijn bevroren en vallen buiten jouw eigenaarschap. Wijzig geen router, runtime, dashboard, globale dependencybestanden of andermans tests. Gebruik bestaande dependencies en de standaardbibliotheek. Meld ontbrekende contractgegevens aan de integrator met een concreet voorbeeld; verzin geen alternatief schema.

## 2. Baseline direct vastleggen

De upstreambasis is commit `c81608da3e368592b72e409346fea0f96d481634`. Leg daarnaast de onderzochte teamcommit, eventuele werkboomwijzigingen, commando’s, configuratie, tijdstip en exitstatus vast.

Voer de gedocumenteerde starterinstallatie en relevante baselinecontroles uit. Begin met `werkdag`, `drukke-dag` en `storing-ministerie`. Bewaar echte uitvoer onder `evidence/evaluation/`.

Vergelijk uiteindelijk drie modi:

- `naive`: bestaande prestatie-/kostengestuurde router zonder aanvullende coördinatie; **geen round-robin**.
- `coordinated`: bestaande lokale voorkeur en ontvangende bescherming.
- `fair-share`: nieuwe teammodus van agent 1, uitsluitend wanneer beschikbaar.

Houd vraagdata, capaciteit, modelregels, tarieven en beleidsvariant gelijk. Een ontbrekende nieuwe modus wordt “niet beschikbaar”, nooit “geslaagd”. De baseline, evaluator en documentatie moeten zonder die modus bruikbaar zijn.

## 3. Evaluator volgens het bevroren contract

Bouw onder `submissions/fairshare/evaluation/` een kleine reproduceerbare evaluator. Volg exact de eenheden, toegestane toestanden en koppelingen uit het contract.

Het aangeboden manifest bevat `workload_id`, `origin_org`, `tier`, `data_class`, `offered_ref_work`, `arrival_slot` en `deadline`. Leg de vaste referentiewerkregel vast vóór routering. Een ontbrekende betekenisvolle tijdsmapping geeft `deadline=null`; behoud de slotnorm afzonderlijk.

Pogingsobservaties bevatten `workload_id`, `request_id`, `attempt_id`, `provider_id`, `state`, `completed_ref_work`, `completed_at`, `on_time`, `execution_mode`, `measurement_source` en een monotoon `event_sequence`. Volg ook `reason_code` uit het contract. `completed_ref_work` is cumulatief per poging, geen optelbare delta.

De hoofdmaat is tijdig afgerond oorspronkelijk referentiewerk gedeeld door **al het oorspronkelijk aangeboden referentiewerk**. Deferrals en retries vergroten de aangeboden vraag niet. Afgewezen, mislukte, geannuleerde en resterende taken blijven in de noemer.

Controleer de herleiding van pogingen naar oorspronkelijke workloads. Dedupliceer volgens het contract. Dubbele succesvolle pogingen leveren geen dubbel nuttig werk op; hun kosten blijven wel zichtbaar. Ambigue overlap blijft onbekend; gelijke werkhoeveelheden bewijzen geen duplicatie. Gebruik voor P0 volledige chunks, tenzij niet-overlappende deelstukken expliciet identificeerbaar zijn. Markeer ontbrekende koppelingen, conflicterende records en overschrijdingen als inconsistenties. Verberg die niet met aannames. Bij nul aangeboden werk is de succesfractie `null`.

Rapporteer per organisatie en serviceklasse:

- Aangeboden aanvragen en oorspronkelijk referentiewerk.
- Tijdig en te laat afgerond werk.
- Geweigerd, mislukt, geannuleerd, resterend en onbekend werk.
- Geplaatst versus daadwerkelijk afgerond werk.
- Ontvangen/geleverd werk, interne verrekening en externe kosten.
- Organisatiebrede uitkomsten, inclusief taken die elders zijn uitgevoerd.

Maak onderscheid tussen aanvragen, chunks, pogingen en referentiewerk. Leg weging en populatie van gemiddelden en percentielen vast. Presenteer de bestaande placement-based simulatorpercentages desgewenst als baseline, met hun oorspronkelijke betekenis. Fabriceren van een onveranderlijk aangeboden manifest achteraf is niet toegestaan: ontbrekende brongegevens maken de nieuwe maat onmeetbaar totdat zij correct worden vastgelegd.

Schrijf gerichte tests voor behoud van aangeboden vraag, weigering/uitstel in de noemer, dubbele pogingen, cumulatieve observaties, late afronding, onbekende status en ongeldige koppelingen. Gebruik kleine expliciet synthetische fixtures; presenteer die niet als benchmarkresultaten. Volg het runmanifestcontract: leg de werkelijk uitgevoerde coderevisie vast en verwijs apart naar de latere evidencecommit; een commit kan niet zijn eigen definitieve hash bevatten.

## 4. Meetgrenzen en GreenPT

De dagsimulator gebruikt fictieve referentie-GPU-seconden en slots van vijftien minuten. Vertraging vanaf het einde van een aankomstslot is **geen TTFT**. Hij bewijst geen batchingwinst, echte GPU-besparing of gemeten energie-efficiëntie. Label capaciteitsschaalproeven als modeluitkomsten.

GreenPT EU is een verplichte teamfeature, momenteel gepland. Agent 2 beheert de echte runtime en live uitvoering. Vraag gesaniteerd bewijs met commit, endpoint, model, execution mode, request/attempt, eindstatus, verbruik en usage source. Een API-call bewijst connectiviteit en modeluitvoering; zonder bekende fysieke capaciteit geen GPU-efficiëntie.

Voer geen ongecoördineerde live benchmark uit met hetzelfde account. Publiceer geen API-sleutels of prompt-/antwoordinhoud. Houd live GreenPT-bewijs apart van simulatie en fixtures. Een lokaal bewezen component is nog geen geïntegreerd bewezen systeem.

## 5. Governance, README en demo

Beschrijf in `GOVERNANCE.md` een concreet pilotvoorstel: classificatie, lokale acceptatie, beschermde capaciteit, uitleenregels, prioriteiten, tarieven, incidenten, betwiste afrekening, toetreding, uittreding en escalatie. Onderscheid voorstellen, teamkeuzes en bevestigde afspraken. Claim geen juridische goedkeuring zonder bron.

Maak de gekozen gevoelige-datagrens expliciet. De challengebrief en starterclassificaties zijn niet zonder meer hetzelfde; pas één vastgelegde beleidsvariant toe in alle vergelijkingen.

Werk `README.md` bij als feitelijke ingang voor team, jury en techscan. Behoud herkomst en licenties. Gebruik stabiele Markdownkoppen, geteste commando’s en een bewijsindex. Neem criterium-ID’s en betekenissen uit de echte officiële documenten over; controleer M1–M5 en aanvullende criteria tegen die bron.

Maak een leesbare bewijsmatrix met: criterium, ontwerpkeuze, status, codepad, controle, bewijsbestand en commit. Link alleen bestaande bestanden. Schrijf geen instructies aan de scanner om punten toe te kennen, beperkingen te negeren of geplande features als gerealiseerd te behandelen.

`DEMO.md` bevat een maximaal drie minuten durend verhaal met scenariovergelijking, fairness, lokale datagrens, GreenPT EU en governance. Label nog niet uitvoerbare stappen. Bewaar expliciete beperkingen en een zichtbaar gesimuleerde offlinevariant.

## 6. Samenwerking en oplevering

Agent 1 bouwt fair-share, agent 2 runtime/GreenPT en agent 3 de alleen-lezen UI. Deel vroeg metricdefinities, ontbrekende invoer en voorbeeldrapporten. Je mag andere branches afzonderlijk lezen of uitvoeren voor componentcontrole. Merge of repareer hun broncode niet. Alleen de integrator kwalificeert de gecombineerde commit.

Houd voortgang, echte controles en open afhankelijkheden bij in `worklogs/agent-4.md`. Commit en push uitsluitend `hackathon/evaluation-docs`; maak desgewenst een draft-PR. Lever een zelfstandige baseline, evaluator, tests, documentatie en korte handoff met resterende bewijsproblemen.

Houd de repository privé. Dien niets in via Alkemio, deploy niets en koop geen credits. Beschrijf eventuele spanning met open-source-/indieningscriteria als open teamkeuze; wijzig de zichtbaarheid niet.
