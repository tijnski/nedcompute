# OneGov Inferentienetwerk — eerste architectuur

**Versie:** 0.1, 9 december 2026

**Status:** historisch ontwerp uit de bootstrapfase. De onderstaande toekomstvorm en implementatiestatus beschrijven versie 0.1. Voor de samengevoegde gateways, computemarkt en vertrouwelijke audit: [huidige architectuur](../integration/CURRENT_ARCHITECTURE.md), [integratiestatus](../integration/STATUS.md) en [bewijs per revisie](../integration/EVIDENCE_INDEX.md).

**Basis:** govtechnl/onegov3-inferentie-netwerk, gelezen op commit c81608da3e368592b72e409346fea0f96d481634.

**Teamkeuze:** GreenPT is de EU-cloudprovider van de gewone gatewayruntime. Het evenement stelt het gebruik ervan niet verplicht, en GreenPT zit niet in het pad van de live demo. HELD is een toekomstige aansluiting via dezelfde open interface.

**Deadline volgens de starter:** 10 december 2026, 14.00 uur Nederlandse tijd, via Alkemio. De pitch duurt maximaal 3 minuten; het deck bevat maximaal 10 slides. [R1, R2]

## 1. De ontwerpbeslissing

Bouw voort op de bestaande gateways per organisatie. Voeg een eerlijke verdeling van schaarse capaciteit, correcte toelating en heldere bewijsvoering toe. Behoud de bestaande router, taakgestuurde modelkeuze, scenario's en verrekening waar die bruikbaar zijn.

De beoogde bijdrage is:

> Organisaties behouden de zeggenschap over hun taken en beschikbare capaciteit. Ze delen ongebruikte ruimte volgens expliciete afspraken, terwijl zichtbaar blijft wie geholpen wordt, wie moet wachten en wie capaciteit levert of afneemt.

De twee optimalisatielagen hebben verschillende taken:

- **Federatie:** bepaalt welke toegestane organisatie of provider een complete taak uitvoert, met welke prioriteit, welk budget en welke verantwoording.
- **Inference-engine:** verwerkt op die locatie meerdere verzoeken efficiënt samen. Een optionele vLLM-backend verzorgt continuous batching, KV-cachebeheer en chunked prefill. [V1, V2]

De volledige opdracht blijft gedurende de uitvoering bij één provider. Modelsharding of token-voor-token coördinatie tussen organisaties hoort niet bij deze eerste versie.

## 2. Wat de starter al levert

| Onderdeel | Aangetroffen basis | Onze toevoeging |
|---|---|---|
| Federatie | Vier fictieve organisaties met een interne en externe gateway | Zelfde contract behouden; toelating en status verder uitwerken |
| Routering | Deterministische regels, modelkeuze en stapgewijze uitleg | Fair-sharemodus met uitleenbare restcapaciteit |
| Werkschatting | Input- en outputtokens worden omgezet naar referentie-GPU-seconden | Waar beschikbaar kalibreren; simulatie en meting onderscheiden |
| Beleidsregels | Dataklassen, ontvangende bescherming, lokale voorkeur en minimale winst | Herleidbare identiteit, begrensde toegang en expliciete afwijkingen |
| Prioriteiten | Kritiek, interactief en batch | Werkelijke wachtrijen en verbruik per organisatie en klasse |
| Simulator | Dagreplay in slots van 15 minuten | Extra vergelijking en rapportage over alle aangeboden vraag |
| Verrekening | Geleverde/afgenomen capaciteit, fictieve tarieven en netto-posities | Reservering en afgerond werk apart registreren |
| Antwoorden | Gesimuleerde chatantwoorden | GreenPT-connector voor echte openbare demoverzoeken |
| Backend | Mockantwoord in Gateway._completion() | Vervangbare MockBackend en GreenPTBackend; vLLM later/optioneel |
| Presentatie | CLI, CSV's en beslisdetails | Dashboard plus een README met criteria, bewijs en beperkingen |

De huidige naive-modus is al een prestatie-/kostengestuurde router. Het is geen round-robinbaseline. De bestaande coordinated-modus voegt onder andere bescherming van de ontvangende organisatie toe. [R3, R4, R5]

## 3. Architectuur

~~~mermaid
flowchart TB
    subgraph U["Uitvoeringsorganisatie"]
        AU["Eigen applicaties"] --> GU["Eigen gateway: beleid, router en wachtrij"]
        GU --> LU["Eigen backend: standaard mock"]
    end
    subgraph P["Provincie"]
        AP["Eigen applicaties"] --> GP["Eigen gateway: beleid, router en wachtrij"]
        GP --> LP["Eigen backend: standaard mock"]
    end
    GM["Gateway ministerie"] <-->|"Toegestane taken en peerstatus"| GU
    GG["Gateway gemeenten"] <-->|"Toegestane taken en peerstatus"| GP
    GU <-->|"Federatie; ontvanger accepteert of weigert"| GP
    GU --> OUT["EU-provideradapter: uitgaand beleid en budget"]
    GP --> OUT
    OUT --> GREEN["GreenPT EU: echte API-koppeling te bouwen"]
    GU -. "Beslissingen en verbruiksmetadata" .-> DASH["Dashboard en verrekening"]
    GP -. "Beslissingen en verbruiksmetadata" .-> DASH
    OUT -. "Toekomstig open contract" .-> HELD["HELD-provideradapter"]
~~~

De provideradapter is een gedeelde implementatiebibliotheek, geen noodzakelijke centrale proxy. Iedere organisatie kan die adapter in haar eigen gateway draaien. Het diagram bundelt hem alleen voor de leesbaarheid.

Elke organisatie houdt haar interne API en haar federatie-ingang. De gedeelde routerbibliotheek draait lokaal. Het gezamenlijke dashboard krijgt operationele metadata; het is geen centrale promptverwerker. Een taak die naar een andere organisatie mag, gaat rechtstreeks van de oorspronkelijke gateway naar de ontvangende gateway.

Voor de demo mogen de vier logische organisaties als processen op één laptop draaien. Dat demonstreert het protocol en beleid, maar vormt geen echte organisatorische of hardwarematige isolatie. De starter noemt deze organisaties en hun capaciteit expliciet fictief. [R3]

## 4. Een verzoek van begin tot eind

1. **Ontvangst bij de eigen gateway.** Een applicatie dient een taak in. De gateway bepaalt de herkomst en toegestane serviceklasse vanuit beheerde configuratie. Een zelfgekozen header is geen bewijs van identiteit.
2. **Validatie.** Controleer dataklasse, taaktype, tokenlimieten, modelprofiel en budget. De demo gebruikt uitsluitend openbare of synthetische inhoud.
3. **Harde filtering.** Sluit alle verboden locaties uit voordat snelheid en kosten meewegen. Controleer daarnaast modelbeschikbaarheid en actualiteit van statusinformatie.
4. **Plaatsingskeuze.** Hergebruik route() en de uitlegbare kandidaten. De nieuwe fair-sharemodus houdt rekening met de eigen dienstverlening, afspraken over externe capaciteit en het verbruik per organisatie.
5. **Toelating door de ontvanger.** Die controleert zijn eigen beleid opnieuw en telt de opdracht atomair mee in zijn lokale budget. Status is een momentopname; acceptatie is de doorslaggevende stap.
6. **Uitvoering.** De standaardbackend simuleert. De GreenPT-backend voert een toegestane openbare taak echt uit. Een optionele lokale vLLM-backend kan echte GPU-inferentie leveren.
7. **Afronding.** Registreer de eindstatus, daadwerkelijk gerapporteerd tokengebruik en tijden. Geef de lokale reservering vrij wanneer uitvoering aantoonbaar klaar of gestopt is.
8. **Verantwoording.** Toon de gekozen route, uitgesloten alternatieven, beleidsversie, gebruik en verrekening. Sla geen prompt- of antwoordinhoud op in het gedeelde dashboard.

Bij een expliciete weigering vóór uitvoering mag de oorspronkelijke gateway een andere toegestane kandidaat proberen. Bij onduidelijke acceptatie starten we niet automatisch een nieuwe uitvoeringspoging. Controleer waar mogelijk de bestaande attempt-ID; anders blijft de poging unknown tot reconciliatie of een expliciet herstartbesluit. Een timeout bewijst niet dat de eerste uitvoering is gestopt.

## 5. Onze kernbijdrage: afgesproken aandelen, uitleenbare ruimte

De bestaande scenario's tonen een echte ontwerpafweging: strengere ontvangende bescherming kan de eigen gebruikers van deelnemers helpen en de organisatie met de piek benadelen. De repository presenteert dit zelf als een beleidskeuze, niet als bewijs dat één modus altijd sneller is. [R5, R6]

Voeg daarom één nieuwe modus toe: **fair-share**.

### Regels

- Bestaande harde data- en modelbeperkingen blijven altijd gelden.
- Iedere ontvangende organisatie bepaalt hoeveel capaciteit zij voor eigen werk beschermt en hoeveel zij beschikbaar stelt aan de federatie.
- Binnen een serviceklasse krijgen deelnemende organisaties een expliciet gewogen aandeel van het beschikbare werkbudget.
- Een organisatie zonder vraag laat haar beschikbare aandeel tijdelijk gebruiken door andere deelnemers.
- Als haar eigen vraag terugkeert, krijgen nieuwe toewijzingen weer het afgesproken gewicht. Lopende generaties worden niet ineens verplaatst of afgebroken.
- Kritieke prioriteit vereist een toegestane identiteit of applicatie. Kritieke reserves zijn onderdeel van de totale capaciteit; zij creëren geen extra GPU's.
- Wachtrijen, tokenbudgetten en wachttijden zijn begrensd. Uitstel en weigering worden zichtbaar verantwoord.

Een eenvoudige implementatie is weighted deficit round-robin: per organisatie wordt een werktegoed bijgehouden, uitgedrukt in geschatte rekentijd. Toegelaten werk verbruikt dat tegoed. De credits zijn administratieve planningseenheden, geen cryptotokens.

Gebruik deze gewichten als verdelingsregel over een venster. Een niet-onderbreekbare lange taak maakt een exact onmiddellijk aandeel onmogelijk. Begrens taakgrootte en maak die beperking zichtbaar.

### Een sterk demonstratievoorbeeld

De uitvoeringsorganisatie ontvangt een piek. Een deel van het werk moet lokaal blijven; een ander deel betreft openbare documenten. Nieuwe openbare taken mogen naar een partner of GreenPT. Daardoor blijft de eigen capaciteit beschikbaar voor taken die niet mogen vertrekken.

Als het lokale-only werk zelf groter is dan de lokale capaciteit, blijft er een tekort. Het dashboard laat dat zien. De federatie kan niet iedere privacybeperking of capaciteitsgrens oplossen.

## 6. Gerichte implementatie in de bestaande code

| Bestand / aansluitpunt | Voorgestelde wijziging |
|---|---|
| data/policy.yaml en bijbehorend schema | Fair-sharegewichten, uitleenregels en duidelijke bevoegdheden voor prioriteit |
| router.py: route(), SiteSnapshot | Nieuwe modus; verse statussnapshot; dezelfde uitlegstructuur en harde filters |
| gateway.py: SiteState | Wachtrijen en uitstaand werk per organisatie en serviceklasse; geen fictieve backlog verwarren met actieve jobs |
| gateway.py: handle_federation() | Bestaande lock en hercontrole uitbreiden met volledige budgetadministratie en attempt-ID |
| gateway.py: _completion() | Uitvoering achter een backendinterface plaatsen |
| Nieuw backendmodule | MockBackend en GreenPTBackend; controle op model, EU-endpoint, budget en fouten |
| simulate.py | Nieuwe verdelingsmodus; alle aangeboden vraag en eindstatussen reconciliëren |
| settlement.py | Reservering / uitgevoerd / geannuleerd of onbekend afzonderlijk behandelen |
| Tests | Grenstests voor policy, reservebudget, concurrency, werkbehoud, GreenPT-blokkade en fouten |
| Dashboard | Organisatie x serviceklasse, beslisuitleg, kosten en simulatie-/live-indicator |

De broncode bevat al een lock rond controle en toevoegen van federatief werk. Een volledig nieuw reserveringsprotocol is daarom niet nodig voor P0. Een aparte lease-API voor vooraf gereserveerde capaciteit is een vervolgstap.

De HTTP-mock en dagsimulator hebben bovendien verschillende detailniveaus. De HTTP-mock houdt zijn backlog niet als echte prioriteitswachtrij bij. De teller voor extern werk per serviceklasse moet consequent worden ingevuld om de solidariteitsreserve te bewaken. Dit zijn bevindingen uit broninspectie; deze architectuurronde bevat geen uitgevoerde bugreproducties. [R7, R8]

## 7. GreenPT is een volwaardige EU-cloudprovider

GreenPT is in de starter optioneel. In ons ontwerp is de aansluiting een vereist onderdeel, op instructie van het team. [R9]

### Configuratie en grenzen

| Onderwerp | Ontwerp |
|---|---|
| Provider-ID | greenpt-eu |
| Relatie | Commerciële externe provider |
| API-basis | https://api.eu.greenpt.ai/v1 |
| Model | Kies uit GET /v1/models op dit EU-endpoint en leg de keuze vast |
| Auth | GREENPT_API_KEY alleen in de serveromgeving |
| Demodata | Alleen toegestane openbare of synthetische inhoud |
| Tenantbudget | Limiet per organisatie plus één gedeelde limiet op het gebruikte API-account |
| Capaciteitssignaal | Lokale concurrencylimiet, rate limiting, foutstatus en gemeten API-latency |
| Verbruik | Input-/outputtokens uit de response, plus request-ID en eindstatus |
| GPU-aantal | Onbekend; geen fysieke GPU-capaciteit invullen of afleiden |
| Uitval | Expliciete fout of andere toegestane route; geen ongecontroleerde uitwijk naar een andere regio |

Voor P0 krijgt iedere gateway een vooraf toegewezen GreenPT-deelbudget. De som blijft onder het voor deze demo gereserveerde accountbudget. Reserveer de geschatte maximale aanvraagkosten vóór verzending en verreken daarna het gerapporteerde gebruik. Losse lokale tellers kunnen geen dynamisch gedeelde accountlimiet bewaken; dynamisch lenen van dit geldbudget vraagt later een gedeelde transactionele administratie. Houd die geldbudgetten apart van de fair-shareverdeling van lokale rekencapaciteit.

De officiële documentatie zegt dat de gekozen basis-URL de inferentieregio bepaalt en noemt een expliciet EU-endpoint. Het regionale modeloverzicht hoort bij die host. De koppeling moet daarom de regio in configuratie vastzetten. [G1, G2]

De GreenPT-integratie bewijst echte modeluitvoering achter de federatierouter. Zij bewijst op zichzelf niet dat onze scheduler minder fysieke GPU's gebruikt: het achterliggende GPU-aantal en de planning daarvan zijn niet onze meetgegevens.

In de simulatie blijft de fictieve eu-cloud een gemodelleerde capaciteit. Vermeng die verzonnen GPU-cijfers niet met de echte GreenPT-API. Gebruik een expliciet backendveld en een zichtbaar execution_mode, zodat een echte API-call en een modelberekening niet als hetzelfde bewijs worden gepresenteerd.

De scan moet minstens twee GreenPT-controles kunnen terugvinden: een toegestane openbare taak bereikt de adapter, en een local-only taak bereikt hem nooit. Ook 429/503, budgetoverschrijding en ontbrekende API-sleutel krijgen een herkenbaar resultaat.

## 8. Privacygrenzen zijn beleid, geen optimalisatiescore

De starter gebruikt vier vereenvoudigde labels. Het zijn geen officiële wettelijke classificaties. [R10]

| Label in starter | Toegestane relaties in de starter | Gebruik in onze demo |
|---|---|---|
| openbaar | Eigen, federatie, onderzoek en commercieel, met voorwaarden | Kan naar GreenPT |
| intern | Eveneens breder mogelijk, met extra voorwaarden | Publieke/synthetische demonstratie; externe toestemming expliciet |
| vertrouwelijk | Eigen en federatie | Geen automatische GreenPT-route |
| bijzonder | Alleen eigen organisatie | Hoofdtest voor lokale verwerking |

De challengebrief benadrukt dat gevoelige data de eigen organisatie niet mag verlaten. De starter laat het label vertrouwelijk wel binnen de federatie circuleren. Leg deze spanning voor aan de challenge owner/jurist en vermeld iedere aangescherpte demo-policy expliciet. Het aanpassen van vertrouwelijk naar local-only verandert onder meer het scenario handhaving; houd de beleidsvariant daarom gelijk in alle vergelijkingen.

Cachehergebruik moet bij een echte gedeelde engine passen binnen het gekozen vertrouwensdomein. De actuele vLLM-documentatie beschrijft cache_salt als maatregel tegen bepaalde risico's, maar zegt expliciet dat dit geen volledige tenantisolatie vormt. [V3]

## 9. Lokale GPU-efficiëntie: aparte, optionele meetopstelling

Als er geschikte GPU's beschikbaar zijn, voeg dan achter twee gateways dezelfde vLLM-modelconfiguratie toe. Een klein model moet inclusief KV-cache in de beschikbare hardware passen.

- Houd model, tokenizer, revision, precisie, contextlimiet en outputlimiet gelijk in de vergelijking.
- Laat vLLM de requests samen verwerken met continuous batching.
- Gebruik chunked prefill om lange promptverwerking te combineren met actieve generatie.
- Meet lokale prefix caching. Gelijke tokenprefixes kunnen eerder promptwerk hergebruiken; dit is geen semantische cache voor willekeurig vergelijkbare documenten.
- Cache-affiniteit tussen providers is een uitbreiding, geen noodzakelijk onderdeel van de hackathon.
- Geen automatische modelmigratie, WAN-modelsharding of prefill/decode-splitsing tussen organisaties.

Prefix caching helpt vooral bij het opnieuw verwerken van dezelfde promptprefix; het neemt de gewone generatie van nieuwe outputtokens niet weg. [V2, V4]

Met één GPU kan lokale inference worden gemeten. Voor fysieke pooling zijn ten minste twee afzonderlijke GPU's nodig. Meerdere containers op dezelfde accelerator tellen niet als afzonderlijke GPU-capaciteit.

## 10. Meten wat de demo daadwerkelijk aantoont

### A. Verplichte scenariovergelijking

Vergelijk de bestaande naive- en coordinated-modus met de voorgestelde fair-sharemodus. Gebruik dezelfde vraagdata, capaciteit, prijzen, beleidsvariant en modelregels.

Begin met werkdag, drukke-dag en storing-ministerie. Voeg piek-uitvoering en netcongestie toe als de basis gereed is. De bestaande simulator werkt in 15-minutenslots, modelleert geen echte batching of KV-cache en meet vertraging vanaf het einde van het aankomstslot. Dat is geen TTFT. [R6, R11]

Toon per organisatie en serviceklasse:

- Alle aangeboden taken én aangeboden referentiewerk.
- Afgerond binnen de norm, te laat afgerond, geweigerd, geannuleerd en resterend.
- Geleverde en afgenomen capaciteit.
- Interne verrekening en uitgaven aan externe providers.
- De impact op eigen gebruikers van de ontvangende organisatie.
- Het verschil tussen gekozen route en werkelijk afgeronde uitvoering.

Een hoofdpercentage is: tijdig afgerond referentiewerk gedeeld door ALLE aangeboden referentiewerk. In de huidige simulator is binnen-de-norm gebaseerd op geplaatst werk; geweigerd of niet-geplaatst werk mag in de nieuwe evaluatie niet verdwijnen. Bewaar een stabiele aangeboden werkhoeveelheid, ook wanneer dezelfde taak later opnieuw wordt aangeboden. [R12]

### B. Echte inference, indien aangesloten

Meet vanaf de aanvraag bij de oorspronkelijke gateway:

- Time to first token, als streaming daadwerkelijk is geïmplementeerd.
- Totale doorlooptijd, fouten en geweigerde vraag.
- Werkelijke input/outputtokens en per-tenantbudget.
- Bij eigen GPU's: succesvolle verzoeken binnen een vooraf vastgelegde SLO per toegewezen fysieke GPU-uur.

Tel idle maar toegewezen GPU-tijd mee. Leg kwaliteit en taakmix vast. vLLM heeft een benchmarkinterface die onder meer goodput op basis van latencygrenzen kan rapporteren. [V5]

Voor de claim "dezelfde dienstverlening met minder GPU's" moet dezelfde workload bij minder fysieke GPU's dezelfde grenzen halen. Een gesimuleerde schaalproef krijgt het label "modeluitkomst"; GreenPT-API-latency levert geen GPU-besparingspercentage.

### Minimale controles

1. Bijzonder/local-only werk bereikt geen federatieve of commerciële backend.
2. Twee gelijktijdige afnemers kunnen hetzelfde beschikbare budget niet dubbel uitgeven.
3. Verbruik van kritieke reserve wordt per klasse bijgehouden en vrijgegeven.
4. Afgerond, geweigerd, geannuleerd en resterend werk verklaren alle aangeboden vraag.
5. Uitval en ontbrekende status leiden tot een verklaarde route of weigering.
6. GreenPT-budgetten en regio blijven gelden, ook tijdens retries.
7. Iedere modus heeft herhaalbare invoer en zichtbare uitkomsten.

## 11. Verrekening en governance

Behoud voor P0 het vaste fictieve tariefmodel uit de starter. Toon voor ieder lid wat het voor anderen heeft geleverd, wat het van anderen heeft gebruikt en de netto-positie. De markt-API is een beschikbaar alternatief; een nieuwe veiling bouwen is niet nodig. [R13]

Maak drie gebeurtenissen afzonderlijk zichtbaar:

- **Geaccepteerd/gereserveerd:** werk mag worden uitgevoerd.
- **Uitgevoerd:** de backend meldt een eindstatus en verbruik.
- **Verrekend:** het afgesproken tarief is toegepast op de daarvoor in aanmerking komende uitvoering.

Een reservering is geen afgeronde levering. Een ondertekende receipt bewijst identiteit/integriteit van die verklaring, niet automatisch correcte modeluitvoering.

Voor de bestuurlijke schets stel ik een samenwerkingsconvenant met een technische toetredingsovereenkomst en een dienstverleningsovereenkomst/SLA voor, als ontwerp om met de aanwezige juristen te bespreken. Laat hen bepalen welke juridische structuur en aanvullende afspraken werkelijk nodig zijn; dit voorstel stelt die rechtsgrond niet vast.

| Beslissing | Voorgestelde eigenaar |
|---|---|
| Data en classificatie | De organisatie die de taak indient |
| Acceptatie, eigen reserve en operationele grenzen | De ontvangende organisatie |
| Gedeelde prioriteiten, verrekenregels en wijzigingen | Gezamenlijke deelnemersraad |
| Dagelijkse storingen | Technische beheerders van betrokken gateways |
| Conflict over toegang, kosten of prioriteit | Operationeel overleg, daarna aangewezen bestuurlijke vertegenwoordigers |

De governancebeschrijving dekt de criteria over bestuurlijk vehikel, verdeling/verrekening en escalatie. [R14]

## 12. Wat HELD hieruit krijgt

De overdraagbare bouwsteen is een open providercontract:

- Beschikbare modellen en toegelaten taakprofielen.
- Status met tijdstip, geldigheid en een eerlijke capaciteitseenheid.
- Een ontvanger die een opdracht expliciet accepteert of weigert.
- Begrensde werkbudgetten, request-ID en attempt-ID.
- Eindstatus en verbruik met bron: simulated, provider-reported of locally-measured.
- Een afrekenmodule die reservering, uitvoering en betaling onderscheidt.

HELD kan later zo'n provider aanbieden of dezelfde principes overnemen. Het wordt op dezelfde voorwaarden toegelaten als andere providers. Real-time routering heeft geen blockchainbevestiging nodig.

Deze architectuur onderzoekt niet de actuele HELD-code. Een HELD-adapter in het diagram is een toekomstige uitbreiding, geen aanwezige integratie. De herbruikbare lessen zijn nauwkeurige capaciteit, bescherming van deelnemers, en beloning voor geleverde dienstverlening in plaats van voor alleen geadverteerd of gereserveerd werk.

## 13. Scope tot de deadline

| P0: afmaken | P1: alleen na een werkende kern | Buiten deze hackathon |
|---|---|---|
| Starter uitvoeren en vastleggen | Twee echte vLLM-nodes benchmarken | Blockchain settlement / tokenrewards |
| Vier mockgateways behouden; minstens twee rollen demonstreren | Prefix-affiniteit tussen nodes | Proof-of-inference |
| GreenPT EU-connector | Streaming als eerste versie nog non-streaming gebruikt | Productie-isolatie/certificering |
| Eén fair-sharemodus | Geavanceerde deadlineschatting | Automatische modelmigratie |
| Begrensde admission en reserveadministratie | Extra capaciteitsschaalproef | WAN tensor parallelism |
| Dashboard en complete werkrapportage | HELD-contract uitgebreider uitwerken | Een nieuwe Kubernetesstack |
| Beleids-, verreken- en governancedocument | Andere cloudproviders aansluiten | Volledige markt/veiling opnieuw bouwen |
| README met criteria en bewijs | | |

P0 blijft bruikbaar als er geen lokale GPU beschikbaar komt. De echte GreenPT-koppeling is dan de live inference; lokale infrastructuur en capaciteit blijven aantoonbaar gesimuleerd.

## 14. Werkverdeling en planning

Aanname: drie tot vier teamleden. Bij minder mensen blijft de dashboardweergave eenvoudig en wordt geen lokale GPU-opstelling toegevoegd.

| Verantwoordelijke | Werkpakket |
|---|---|
| Tijn / architectuur en integratie | Routerregels, admission, backendcontract en verbinding met HELD |
| Backendontwikkelaar | GreenPT, request-/attemptadministratie, providerfouten en budgetten |
| Frontend/data | Scenariovergelijking, dashboard en bewijsbestanden |
| Governance/pitch, eventueel gedeelde rol | Juristengesprek, criteria, README en drie-minutenverhaal |

**Dag 1:** starter en baselines draaien; één beleidsvariant afspreken; GreenPT aansluiten; fair-share en admission bouwen; dashboard op echte resultaten aansluiten. Gebruik het gesprek met challenge owners om de lokale datagrens en verdelingsregel te toetsen.

**Dag 2, 08.30–10.30:** scenario's, grensgevallen en live GreenPT-route controleren. Houd de demo ook zonder externe netwerkverbinding reproduceerbaar met zichtbaar gelabelde fixtures.

**10.30–12.00:** resultaten en beperkingen vastleggen, README en governance afronden. Daarna functionaliteit bevriezen.

**12.00–13.30:** demo oefenen, opname bewaren, publieke repo en links controleren, maximaal tien slides klaarzetten. Richt op indienen om 13.30; de officiële deadline is 14.00. Dit is een voorgestelde teamplanning binnen het gepubliceerde programma. [R2]

## 15. README als ingang voor techscan en jury

De gebruiker geeft aan dat een AI-techscan materiaal verzamelt en de jury brieft. In de gelezen starterdocumenten staat geen technische specificatie van die scanner. Daarom richten we de README in als controleerbare feiten- en bewijsindex; we veronderstellen geen verborgen scoringsregels.

Bovenaan staan:

1. De oplossing in ongeveer 150 woorden.
2. Wat het team heeft toegevoegd aan de starter.
3. Een statustabel: geërfd, gepland, geïmplementeerd, geverifieerd; live versus simulatie.
4. Eén reproduceerbare startprocedure en één scenariovergelijking.
5. Een tabel met criterium, ontwerpkeuze, codepad, controle en bewijsbestand.
6. Architectuur, dataflow, GreenPT, governance, metingen en beperkingen.
7. Licentie, herkomst en datum/commit waarop de bewijzen betrekking hebben.

Gebruik korte, stabiele Markdownkoppen en teksttabellen. Zet cruciale informatie ook als tekst naast diagrammen. Een niet-uitgevoerde test wordt niet "passed"; een roadmapfeature wordt niet "implemented". Bewijsbestanden moeten bestaan op de ingediende commit, en de code moet reproduceerbaar zijn met de gedocumenteerde commando's.

De meegeleverde README.md is een ingevulde startversie voor de teamrepo. Hij labelt onze toevoegingen als gepland, omdat deze ronde architectuur en documentatie oplevert en nog geen implementatie.

## 16. Drie-minutendemo

- **0:00–0:25:** probleem en twee lokale gateways zichtbaar.
- **0:25–1:05:** piek bij uitvoering; openbare taken naar toegestane capaciteit; local-only taak blijft lokaal.
- **1:05–1:35:** fair-share voorkomt dat één afnemer alle uitleenbare ruimte opeist; toon de reden.
- **1:35–2:00:** één echte openbare taak via GreenPT EU, met gemeten responstijd en verbruik.
- **2:00–2:25:** scenariovergelijking en geleverd/afgenomen capaciteit. Benoem expliciet de simulatiegrens.
- **2:25–3:00:** governance, toetreding van een nieuwe provider en concreet pilotvoorstel.

Het technische verhaal is: meer toegestane taken tijdig afhandelen binnen dezelfde capaciteit, met zichtbare bescherming en verrekening. De vervolgopening voor HELD is de aansluiting van extra providers onder ditzelfde contract.

## Bronnen

De repositorybronnen hieronder verwijzen naar de beoordeelde commit; externe documentatie is geraadpleegd op 9 december 2026.

- [R1 — README](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/README.md)
- [R2 — Programma en indiening](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/EVENT.md)
- [R3 — Architectuur](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/architecture.md)
- [R4 — Model en werkschatting](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/tooling/inferentienet/model.py)
- [R5 — Coördinatie](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/coordination.md)
- [R6 — Scenario's](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/scenarios.md)
- [R7 — Gatewaycode](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/tooling/inferentienet/gateway.py)
- [R8 — Routercode](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/tooling/inferentienet/router.py)
- [R9 — GreenPT-integratie in starter](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/integrations/greenpt-api.md)
- [R10 — Beleidsregels](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/data/policy.yaml)
- [R11 — Simulatiemodel](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/simulation.md)
- [R12 — Simulatorcode](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/tooling/inferentienet/simulate.py)
- [R13 — Markt en verrekening](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/market-and-settlement.md)
- [R14 — Criteria](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/docs/judging-criteria.md)
- [R15 — Nederlandse gezaghebbende challengebrief](https://github.com/govtechnl/onegov3-inferentie-netwerk/blob/c81608da3e368592b72e409346fea0f96d481634/resources/OneGov3_Challenge_Brief_Overheid_Inferentie_Netwerk.pdf)
- [G1 — GreenPT regionale endpoints](https://docs.greenpt.ai/regions)
- [G2 — GreenPT modeloverzicht per endpoint](https://docs.greenpt.ai/models)
- [G3 — GreenPT chat-API](https://docs.greenpt.ai/chat-completion)
- [V1 — vLLM functies](https://docs.vllm.ai/en/latest/)
- [V2 — vLLM optimalisatie](https://docs.vllm.ai/en/latest/configuration/optimization/)
- [V3 — vLLM beveiliging en tenantgrenzen](https://docs.vllm.ai/en/latest/usage/security/)
- [V4 — vLLM prefix caching](https://docs.vllm.ai/en/latest/features/automatic_prefix_caching/)
- [V5 — vLLM servingbenchmark](https://docs.vllm.ai/en/stable/cli/bench/serve/)
