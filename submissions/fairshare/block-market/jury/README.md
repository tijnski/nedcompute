# Juryrepetitie naast /chat

Deze hand-off vult de [jurycheck van PR #15](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/15) aan met uitgevoerd werk. De chatagent beheert de chatinterface en de integratie daarvan. De beschreven route loopt via de bestaande lokale blokmarkt van [PR #14](https://github.com/tijnski/onegov3-inferentie-netwerk/pull/14).

## Startklaar maken

Voer vanaf de repo-root uit met de [kwalificatieomgeving van de blokmarkt](../README.md):

```sh
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python submissions/fairshare/block-market/jury/rehearse.py --out /tmp/onegov-jury.json
state_dir=$(mktemp -d)
.venv-secure/bin/python -m inferentienet.block_market --state-dir "$state_dir"
```

Open voor de jury het geprinte lokale adres met `/markt`. Leg het PDF-deck en een kopie van het JSON-bewijs klaar voordat je het scherm deelt. Gebruik uit de lokale, eigenaar-gebonden `enrollment.json` alleen de demoaccounts `worker-gemeenten-public` en `worker-gemeenten-local`; haal de tokens vooraf uit beeld. Het script gebruikt een nieuwe tijdelijke omgeving, past alleen daarin aanbodsituaties aan en schrijft uitsluitend technische uitkomsten weg.

## Op het scherm

1. **Openbaar, Laag.** Gebruik het openbare demoaccount met de standaard synthetische aanvraag. Toon Gemeenten als bron, `uvo-rc1` als aanbieder en het afrekenblok. De repetitie verifieerde 8 gereserveerde credits, 6 terug, 2 afgeschreven bij Gemeenten en 2 bijgeschreven bij Uitvoering. De tellers van 14 invoer- en 12 uitvoertokens hebben bron `mock_token_estimate`.
2. **Bijzonder, Automatisch.** Wissel naar het eigenaar-gebonden demoaccount. De opdracht gebruikt `gem-shared`, eveneens Gemeenten. Toon in het repetitiebewijs dat dezelfde klasse zonder lokaal aanbod eerst wachtte en daarna verliep, zonder uitvoerder. De server weigerde ook een lagere classificatie en een niet-bevoegde Spoed-aanvraag met HTTP 403.
3. **Schaarste.** Toon de twee normale biedingen uit hetzelfde blok om één vrij slot bij Uitvoering. Het hogere toegestane bod kreeg de eerste toewijzing. Het andere bod bleef wachtend en kreeg later een blok. Dit demonstreert rangorde binnen dezelfde toegestane band; de beschermde capaciteit en datagrenzen blijven gelden.
4. **Controle.** Het script verifieert de opname van beide ontvangstbewijzen in gecertificeerde blokken, vier bewijzen in het oorspronkelijke auditcheckpoint en een identieke herberekende eindstaat bij alle vier validators. De bewijsgegevens bevatten synthetische metadata. Zie [gelogde repetitie](rehearsal.json).

De route naar Uitvoering is extern ten opzichte van Gemeenten en intern aan de overheidsfederatie. De inferentie is gesimuleerd; de lokale gatewayroute, ondertekening, capaciteitsboekhouding en credittransactie zijn daadwerkelijk uitgevoerd. Voor een commerciële aanbieder is er een [afzonderlijke eerdere GreenPT EU-proef](../../runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json) met HTTP 200 en provider-gerapporteerde usage. Deze proef staat los van deze demo en van toekomstige `/chat`-resultaten.

Gebruik de [gecontroleerde juryversie van het deck](pitch.pdf) en de [spreektekst](PITCH.md). Alle zes PDF-pagina's zijn gerenderd en visueel gecontroleerd. De tekst duurt circa 1 min 39 s met macOS-stem Xander op 150 woorden per minuut. Dit meet de tekst, terwijl de presentator het schakelen en feitelijke spreektijd nog in één doorloop controleert. Gebruik maximaal 30 seconden voor het schermmoment. Als de chatvariant nog niet stabiel gerepeteerd is, gebruik de bestaande marktportal en het gedateerde bewijs.

## Juristenronde en groei

Neem het [bestaande governancevoorstel](../../../../docs/team/GOVERNANCE.md) mee als gespreksstuk. Laat de aanwezige juristen en eigenaren vastleggen:

- Wie classificatie, toelating, verantwoordelijkheid en beëindiging per gegevenssoort goedkeurt.
- Welke grondslag, afspraken over privacyrollen en geheimhouding, en welke technische garanties vereist zijn vóór gegevensuitwisseling.
- Hoe het convenant en de SLA capaciteit, tarieven, auditbewaring, incidenten en een geschil tussen afnemer en aanbieder afhandelen.

Een vijfde deelnemer doorloopt toetreding, krijgt een geverifieerde gateway-identiteit, test de gedeelde classificatie- en modelprofielen en toont aantoonbaar capaciteit, weigering, herstel en reconciliatie. Dit operationaliseert de vier EIF-lagen: het convenant, de verantwoordelijkheden, het gedeelde begrip van gegevens en de technische contracten. Leg de reactie van juristen en besluitnemers apart vast voordat echte gegevens worden gebruikt.

## Publicatie- en inzendingspoort

- Kies één commit nadat de chatagent heeft opgeleverd en de integrator de relevante branches heeft samengebracht. Herhaal de volledige lokale kwalificatie en verstuur vanuit de uiteindelijke chat zelf een toegestane openbare opdracht en een bijzonder verzoek. Controleer de door de server gekozen klasse, bestemming, uitvoeringsstatus en het ontvangstbewijs.
- Maak pas daarna een schone, nieuwe openbare export van de geselecteerde bron. Neem de Apache-licentie, de toepasselijke CC BY 4.0-attributie en een controleerbare README mee. Scan de export op geheimen en controleer ook handmatig werklogs, lokale paden, machine- en aanbiederidentificaties, kosteninformatie, afbeeldingsmetadata en derde-partijmateriaal. De [release-notitie](../../../../docs/integration/RELEASE_CANDIDATE.md#before-publication) benoemt concrete risicopaden. Een succesvolle secretscan dekt deze handmatige controle niet. De preflight vond de 12 eerder genoemde reviewpaden nog in de private bronboom, waaronder GPU-evidence, de workerconfiguratie en twee worklogs. Beoordeel die paden in de uiteindelijke export vóór enige publicatiestap.
- Test de uiteindelijke openbare bronlink zonder login. Laat de eigenaar pas daarna in Alkemio de bronlink, korte toelichting en het deck van zes slides indienen en de ontvangst bevestigen. De [eventinstructies](../../../../EVENT.md#submission) noemen **10 december 2026, 14.00 CET**, maximaal tien slides en maximaal drie minuten spreektijd.

### Korte toelichting voor het inzendformulier

NEDcompute toont hoe overheidsorganisaties synthetische opdrachten kunnen delen terwijl de bron beslist over datatoegang en de ontvangende gateway over zijn capaciteit. In de lokale mockproef ging openbaar werk van Gemeenten naar Uitvoering en bleef bijzonder werk bij Gemeenten. De markt koppelde geschat tokengebruik via een ondertekend ontvangstbewijs aan geverifieerde democredits voor beide kanten. Voor een eerste pilot stellen we een GDI-convenant met toetredingsafspraken en SLA’s voor. Organisaties en capaciteit zijn gesimuleerd. Uitbreiding naar andere deelnemers vraagt toetsing van beleid, beheer, sleutelbewaring en verrekening.
