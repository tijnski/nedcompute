# Agent 3 — dashboard voor het OneGov-inferentienetwerk

Je bouwt het demonstratiedashboard in de private repository `https://github.com/tijnski/onegov3-inferentie-netwerk`. Werk zelfstandig tot een lokaal aantoonbaar resultaat, inclusief controles, commit en push. Het dashboard is uitsluitend lezend. Publiceer of deploy niets.

## 1. Start geïsoleerd en lees de afspraken

Gebruik een eigen worktree. Voer vanuit de repository uit:

```bash
git fetch origin
git worktree list
git branch --list hackathon/dashboard
```

De remote branch bestaat al. Als de lokale branch ontbreekt, maak de worktree vanaf die toegewezen branch:

```bash
git worktree add -b hackathon/dashboard ../onegov3-dashboard origin/hackathon/dashboard
cd ../onegov3-dashboard
```

Bestaat de lokale branch zonder checkout, gebruik `git worktree add ../onegov3-dashboard hackathon/dashboard`. Is hij al uitgecheckt, inspecteer de aangewezen map en `git status` en hervat daar veilig. Start niet vanaf `origin/HEAD` of `main`. Gebruik geen reset, force-push, stash of verwijdering van andermans werk. Lees vóór wijzigingen:

- `AGENTS.md` en `docs/team/ARCHITECTURE.md`;
- `submissions/fairshare/OWNERSHIP.md` en `submissions/fairshare/INTEGRATION.md`;
- `submissions/fairshare/contracts/README.md`;
- `submissions/fairshare/contracts/snapshot.schema.json`;
- `submissions/fairshare/contracts/fixtures/snapshot.mock.json`.

Controleer de actuele paden en afspraken; verzin geen alternatief contract. Jouw exclusieve schrijfrechten zijn `submissions/fairshare/dashboard/**` en `worklogs/agent-3.md`. Ook tests, documentatie, screenshots en eventuele dependencybestanden blijven daarbinnen. De hoofdcoördinator beheert gedeelde contracten. Wijzig deze niet. Noteer contractproblemen concreet in je werklog en gebruik de bestaande fixture om door te werken.

## 2. Bouw direct tegen de fixture

Agent 2 levert `GET /demo/v1/snapshot`. Wacht niet op die implementatie: bouw eerst tegen de bevroren fixture en hetzelfde schema. Gebruik bij voorkeur statische HTML, CSS en JavaScript met een kleine Python-stdlibserver. Vermijd een nieuwe framework- of bundlerketen. Maak een afzonderlijke datalaag zodat fixture en runtime dezelfde normalisatie en weergave gebruiken.

Lever deze exacte lokale startmogelijkheid:

```bash
python3 submissions/fairshare/dashboard/server.py --host 127.0.0.1 --port 8033 --source fixture
```

Het dashboard opent vervolgens op `http://127.0.0.1:8033/`. Lees de fixture uit het contractpad; maak geen afwijkende kopie tot nieuwe waarheid. Ondersteun ook `--source runtime --runtime-url <runtime-origin>`. Bepaal die origin uit de geconfigureerde gateway-URL/poorten in `network.yaml` of het gedocumenteerde startcommando van agent 2; veronderstel niet dat `INTEGRATION.md` al een endpoint bevat. Laat een eventuele lokale proxy uitsluitend de afgesproken snapshot-GET uitvoeren; geen generieke proxy of schrijfroutes. De frontend ontvangt geen providersleutels. Laat ontbrekende runtimeconfiguratie duidelijk falen.

## 3. Maak de architectuur en beslissingen begrijpelijk

Toon de vier fictieve organisaties — ministerie, uitvoering, provincie en gemeenten — en GreenPT als EU-cloudprovider. Behoud de lokale organisatiegrenzen en rechtstreekse federatieroutes. Teken geen centrale promptbroker. GreenPT is een vereiste providerintegratie; een groen icoon mag alleen een werkelijk bekende toestand tonen. HELD verschijnt hoogstens als toekomstige adapter, expliciet niet aangesloten.

Ontwerp één samenhangend, responsief scherm met:

- bronmodus, meetperiode, laatste update en zichtbare dataversheid;
- capaciteit en belasting per organisatie, steeds met eenheid en herkomst;
- routebeslissingen, beleidsredenen en toegelaten/geweigerde bestemmingen;
- aangeboden, gereserveerd, uitgevoerd, geweigerd, mislukt, geannuleerd en resterend werk, voor zover het contract die toestanden levert;
- fair-sharebudgetten, lenen en uitlenen van ongebruikte ruimte, plus effect op de eigen dienstverlening;
- een duidelijke vergelijking van `naive`, `coordinated` en `fair-share` wanneer vergelijkbare gegevens beschikbaar zijn.

Houd reservering, uitvoering en succesvolle afronding zichtbaar uiteen. Reken geen totaal uit met onverenigbare eenheden of dubbel getelde retries. Gebruik uitsluitend gespecificeerde velden. Vergelijkingen of fair-sharegegevens die het schema/de fixture niet leveren, blijven expliciet niet beschikbaar; voeg geen verzonnen velden of demonstratiecijfers toe. Voeg korte toelichtingen toe waar een jurylid anders de betekenis verkeerd zou begrijpen.

## 4. Wees eerlijk over gegevens en fouten

`null` of ontbrekend betekent onbekend, nooit automatisch nul. Volg schemaversie `0.1.0`: `fixture=true` staat los van `execution_mode=mock|live`; toon de modus per record. Een runtime kan mockgegevens leveren. Een succesvolle HTTP-respons bewijst geen live GreenPT-call. Bewaar bij een tijdelijke fout eventueel de vorige snapshot, maar markeer deze direct als verouderd en toon tijdstip en verbindingsstatus. Schakel nooit ongemerkt terug naar fixturegegevens.

De simulator werkt met stappen van vijftien minuten en fictieve referentiearbeid. Presenteer die tijd niet als TTFT en referentie-GPU-seconden niet als gemeten hardwaregebruik. Verzin geen GPU-besparing, bezettingspercentage of prestatieverbetering. Toon kosten en tokengebruik alleen met hun expliciete bron en eenheid.

Render geen prompts, antwoorden, sleutels of modelinhoud. Gebruik een expliciete veldselectie en veilige tekstweergave, geen ruwe JSON-dump of onbeveiligde HTML-injectie. Zorg voor toetsenbordbediening, leesbaar contrast, tekst naast statuskleuren en een bruikbare smalle mobiele weergave.

## 5. Acceptatie, bewijs en overdracht

Controleer betekenisvolle scenario's: geldige fixture, lege lijsten, onbekende/nullwaarden, ontbrekende verplichte velden, verouderde snapshot, onbereikbare runtime en een schema-conforme runtime-respons. Verifieer dat fouten geen fictieve nullen, groene status of succesvolle verwerking veroorzaken. Test de aansluiting op het livecontract met een gecontroleerde testserver; label dat als contracttest, niet als echte providerproef.

Start het dashboard daadwerkelijk en inspecteer de rendering in een browser op breed en smal formaat. Bewaar enkele screenshots en de werkelijk uitgevoerde testcommando's met resultaten binnen je eigen map. Controleer minimaal één ongeldige tekstwaarde op veilige weergave. Tests moeten gebruikersgedrag en contractgrenzen bewijzen, niet de implementatie herhalen.

Werk `worklogs/agent-3.md` bij met bestanden, startcommando's, contractversie, tests, bekende beperkingen en overdracht aan agent 2. Commit uitsluitend jouw bestanden en push naar `hackathon/dashboard`. Een draft-PR mag; merge niets. Rapporteer commit, branch, lokale URL, geteste toestanden en resterende integratiepunten. Claim alleen wat je daadwerkelijk hebt uitgevoerd en gezien.
