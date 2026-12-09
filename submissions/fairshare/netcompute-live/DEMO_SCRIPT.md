# Live demo in drie minuten

Draaiboek voor een juryronde met de [live-demo](README.md). Alles op het scherm is synthetisch: gesimuleerde inferentie, één vaste oefenvraag, fictieve credits, een ontwikkelsetup voor het bewijssysteem en alle onderdelen op één machine. Zeg dat één keer hardop aan het begin.

## Voorbereiding

Start de demo ruim voor de presentatie en laat het venster open staan. De eerste start bouwt de bewijssleutels en duurt op de ontwikkelmachine ongeveer een halve minuut; met `--artifacts` gaat elke volgende start in enkele seconden.

```bash
export PYTHONPATH="$PWD/tooling:$PWD"
.venv-secure/bin/python -m inferentienet.netcompute --artifacts "$HOME/.cache/netcompute-artifacts"
```

Controleer vooraf met `--selftest` dat beide routes slagen. Een sessie verwerkt ongeveer 45 opdrachten in de open klassen; start de demo opnieuw voor een nieuwe ronde met veel publiek. Stop eerst elke andere demo.

## Verloop

| Tijd | Doe | Zeg |
|---|---|---|
| 0:00–0:20 | Open **Live demo**. Wijs op de vier keuzes en op de melding dat de inhoud vastligt | Vier overheidsorganisaties delen rekenkracht en houden elk hun eigen zeggenschap. U kiest zelf een opdracht; de inhoud ligt vast en is synthetisch |
| 0:20–1:10 | Kies **Gemeenten · Openbaar · Interactief · Chat** en verstuur. Loop de negen stappen langs | De gemeente heeft het model niet zelf. De markt kiest uit ondertekend aanbod een andere organisatie. De credits worden gereserveerd in een blok van het marktgrootboek. Na uitvoering tekent de uitvoerende gateway een ontvangstbewijs met een klassieke en een post-kwantumhandtekening. De verrekening boekt de werkelijke kosten af en geeft de rest van de reservering terug. Daarna wordt dezelfde opdracht versleuteld geregistreerd en bewezen met een zero-knowledge-bewijs, dat vier validatoren controleren voordat ze tekenen |
| | Wijs op **Kosten gelijk aan de marktverrekening: Ja** en op het creditoverzicht rechts | Twee grootboeken beschrijven dezelfde opdracht onafhankelijk van elkaar, en ze komen overeen. De gemeente betaalt, de leverende organisatie ontvangt |
| 1:10–1:50 | Kies **Provincie · Vertrouwelijk · Interactief · Samenvatten** en verstuur | Vertrouwelijk werk krijgt geen transactie per opdracht. Reservering en verrekening zijn hier bewust niet van toepassing. De opdracht blijft binnen de eigen organisatie, wordt versleuteld geregistreerd en telt mee in een bewezen batch. De eigen auditor kan haar dertig dagen inzien; daarna is het record weg en blijft het bewijs geldig |
| 1:50–2:15 | Kies **Gemeenten · Bijzonder · Batch · Analyse** en verstuur | Het beleid weigert deze route. Er wordt niets uitgevoerd. Ook de weigering wordt geregistreerd en bewezen, zodat een controleur later ziet dat niets is weggelaten |
| 2:15–2:45 | Open **Verkenner**. Klap een blok van het marktgrootboek open en daarna een blok van het auditgrootboek | Elk blok is getekend door ten minste drie van de vier organisaties. Op het marktgrootboek staat de open opdracht met klasse, taak en kosten. Op het auditgrootboek staan alleen commitments en bewijzen. De vertrouwelijke opdracht van zojuist staat nergens afzonderlijk |
| 2:45–3:00 | Terug naar **Live demo** | Dit is een prototype op één machine met gesimuleerde inferentie. De volgende stap is een pilot met synthetische of openbare data, eigen sleutelbeheer per organisatie en een echte sleutelceremonie |

## Als iemand doorvraagt

- **Waarom twee grootboeken?** Het marktgrootboek rekent open werk per opdracht af. Het auditgrootboek bewijst totalen zonder gegevens per opdracht. Vertrouwelijke financiële verrekening bestaat in dit prototype niet.
- **Wat ziet een andere organisatie van mijn vertrouwelijke werk?** Per periode een commitment en een bewijs. Totalen worden pas zichtbaar na een vrijgave die minstens vijf pogingen omvat; het paneel **Bewijsstatus per organisatie** toont dat.
- **Kan er iets verdwijnen?** Het versleutelde record wordt na uiterlijk dertig dagen verwijderd. Wat op een grootboek staat, verdwijnt niet; daarom staat daar niets dat moet verlopen. Van elke bewezen periode bewaren de vier validatoren wel een versleutelde kopie naast het grootboek, die zij op de vervaldatum wissen; op het grootboek staat alleen de vingerafdruk ervan. De laatste stap van een opdracht toont bij hoeveel validatoren die kopie ligt.
- **Is dit post-kwantumveilig?** Alle applicatiehandtekeningen in deze demo zijn hybride, klassiek plus post-kwantum: de ontvangstbewijzen, de verklaringen van de registrar, de berichten tussen gateways en ook elke transactie en elke stem van een validator op beide grootboeken. De verkenner toont dat per grootboek. Het transport gebruikt een hybride sleuteluitwisseling; de TLS-certificaten zelf zijn klassiek (ECDSA P-256). Het zero-knowledge-bewijs zelf is klassiek.
- **Draait hier een echte aanbieder?** Nee. De live route gebruikt alleen de vier gesimuleerde organisaties. De eerdere proef met GreenPT is als afzonderlijk bewijs vastgelegd.

## Als het misgaat

- Een stap blijft op **Bezig** staan: wacht tot twee minuten; daarna meldt de pagina een mislukte stap. Start de demo opnieuw.
- De pagina meldt dat het marktgrootboek vol is: de sessie heeft haar maximum aan open opdrachten bereikt. Vertrouwelijke opdrachten werken nog; start opnieuw voor een nieuw grootboek.
- Geen browser beschikbaar: `--selftest` drukt dezelfde levensloop af in de terminal.
