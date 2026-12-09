# Three-minute jury demonstration

Start the [canonical offline demo](../../README.md#quickstart) before the pitch. Keep the printed dashboard URL and the saved [native comparison](../../evidence/integration/aef7b9a/scenarios/comparison.json) available. Use ordinary browser zoom and select **Drukke dag** in the comparison. The dashboard identifies mock runtime and saved simulation evidence separately.

| Time | Show | Say |
|---|---|---|
| 0:00–0:25 | Overzicht | Vier organisaties houden hun eigen beslisbevoegdheid. De demo draait echte lokale gateways die gesimuleerde inferentie uitvoeren. |
| 0:25–1:05 | Routering and the terminal checks | Een bijzonder verzoek blijft lokaal. Een toegestaan verzoek gaat naar een andere organisatie voor een model dat lokaal ontbreekt. De ontvangende gateway weigert een bijzonder verzoek van een peer. Een gestopte gateway verdwijnt uit de capaciteit en keert na herstart terug. |
| 1:05–1:45 | Capaciteit, Drukke dag | Ontvangers beschermen eigen en kritieke capaciteit en lenen ongebruikte ruimte uit. Op de drukke dag is 53,28% van het aangeboden referentiewerk op tijd met naïeve routering, 51,71% met gecoördineerde routering en 49,98% met fair-share. De aparte deadline-spread-simulatie haalt 83,32% met hetzelfde kritieke traject. De p95 van afgerond werk stijgt van 5,88 naar 9,29 gesimuleerde uren. |
| 1:45–2:20 | Verrekening | Leg uit wie betaalt voor geverifieerd gebruik en wie krediet krijgt voor geleverde capaciteit. Toon de ondertekende ontvangstbewijzen van de beveiligde mock-gateways en drie-van-vier auditondertekening. Het afwikkelvoorbeeld draait op een afzonderlijk synthetisch logboek. |
| 2:20–3:00 | Veiligheid and next pilot decision | Begin met synthetische of openbare data en leg bevoegdheden vast in een convenant met toetredingsafspraken en SLA's. Voor echte data zijn onafhankelijke sleutelbewaring, goedgekeurde classificatie en herstelafspraken nodig. |

If the dashboard is unavailable, use the saved [runtime screenshots](../../evidence/integration/8afb969/browser-fde8b85) and label their source revision. The canonical demo uses mock inference. The separate [bounded GreenPT EU smoke evidence](../../submissions/fairshare/runtime/evidence/55d293f9-e311-4880-a052-34521d4a6efb.json) records a live HTTP 200 response on `glm-5.3-flash` for the public synthetic fixture.

## Alkemio explanation draft

Overheden kunnen rekenruimte delen terwijl iedere organisatie haar eigen data- en capaciteitsbeleid toepast. De ontvangende gateway controleert identiteit, classificatie, model, prioriteit en beschikbare ruimte. In de demo blijft bijzonder werk bij de bron, wordt toegestaan werk naar een peer gerouteerd, en herstelt de routeplanning na een gatewaystoring. Tijdelijk ongebruikte capaciteit kan worden geleend, met beschermde ruimte voor lokaal en kritisch werk.

Het voorstel is een tijdelijk samenwerkingsconvenant met toetredingsafspraken en SLA's. Leg rollen voor classificatie, capaciteit, tarieven, geschillen en incidenten vast. Een geverifieerd verbruik vormt de grondslag voor een debet bij de afnemer en een credit bij de aanbieder. De beveiligde mock-gateways ondertekenen ontvangstbewijzen en drie auditidentiteiten bevestigen het checkpoint. Alle sleutels en bewijskopieën bevinden zich op één host.

Alle demonstratieverzoeken, capaciteiten en tarieven zijn fictief. De simulaties tonen meetbare verschillen in tijdige afhandeling. Op de drukke dag haalt de aparte deadline-spread-simulatie 83,32% tijdig behandeld referentiewerk tegenover 49,98% met standaard fair-share. De p95-doorlooptijd na het aankomstslot stijgt van 5,88 naar 9,29 gesimuleerde uren. Eén begrensd live GreenPT EU-verzoek met openbare synthetische inhoud is geslaagd en apart vastgelegd; GreenPT zit niet in het pad van de live demo. Productie-identiteiten en juridische toestemming staan open. [Criteriabewijs](../integration/EVIDENCE_INDEX.md)

## Pitch deck

The [six-slide Dutch PDF](JURY_PITCH.pdf) is prepared for rehearsal and owner review. Its evidence links point to the current integration branch. Its last slide still reports the earlier GreenPT attempt that ended in HTTP 402; the later request that completed with HTTP 200 is in the runtime evidence above. Update that slide before submission. Confirm those links resolve for the jury before submitting the deck through Alkemio.
