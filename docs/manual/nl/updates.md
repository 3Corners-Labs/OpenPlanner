# Updates

Op dit scherm installeert de superuser een nieuwe versie van OpenPlanner of gaat terug naar de
vorige. U opent het met **Updates** in het menu. Alleen de superuser ziet het. Het werk zelf
doet de updater op de server: die controleert de handtekening van de nieuwe versie, maakt eerst
een back-up en zet bij problemen zelf de vorige versie terug. Dit scherm dient alleen het
verzoek in en toont wat de updater meldt.

Zoekt deze installatie niet naar nieuwe versies (de hostinstelling `UPDATE_REPOSITORY` is leeg),
dan zegt het scherm dat.

## Versie

De eerste kaart toont:

- **Draait nu**: de versie die draait. Een ontwikkelbuild is geen release en krijgt geen
  updates aangeboden.
- **Commit**: de commit waaruit de versie is gebouwd, met een link als die bekend is.
- **Kanaal**: *Releases*, of *Releasekandidaten (elke merge naar main) en releases*. Een
  label meldt als de installatie **werkt zichzelf bij**.
- **Nieuwste versie**: de nieuwste gevonden versie, met een link naar de toelichting.
- **Laatst gecontroleerd**: wanneer de server voor het laatst naar een nieuwe versie zocht. Is
  dat mislukt, dan geeft een label de code.
- **Lijn**: de minorversie die deze installatie volgt, zoals `1.4`: alleen de herstellingen van
  die versie worden dan aangeboden, niet de volgende minorversie. *Elke versie van het kanaal*
  als er geen lijn is ingesteld.
- **Updatevenster**: wanneer de installatie zichzelf mag bijwerken, bijvoorbeeld *zo
  03:00–05:00*, met de volgende opening; *Altijd* als er geen venster is ingesteld.
- **Ondersteuning van deze lijn**: of de draaiende versie nog herstellingen krijgt:
  *Ondersteund* (de nieuwste minorversie), *Alleen beveiligingsupdates* (vanaf 1.0.0 de
  minorversie daarvoor), *Verlengde lijn* (met de einddatum) of *Niet meer ondersteund*: werk
  dan bij naar een ondersteunde lijn.

De kaart **Updatekanaal** (onder deze kaart) laat de superuser het **kanaal** kiezen
(*Releases* of *Releasekandidaten*) en **Zelf updaten** aan of uit zetten, met **Kanaal
opslaan**. Het wijzigt dezelfde instellingen als Geavanceerde instellingen (`UPDATE_CHANNEL`,
`UPDATE_AUTO_APPLY`), met dezelfde regels en hetzelfde auditbericht, en werkt zonder
JavaScript. Releasekandidaten worden in een productie-installatie geweigerd en automatisch
bijwerken werkt daar alleen met een ingesteld venster. Zet de beheerder van de server een
waarde vast in `.env`, dan toont de kaart *Vastgezet door de beheerder van de server* met de
naam van de variabele en zonder bediening voor die waarde. Anderen zien de waarden als tekst.

Het interval tussen twee controles, de lijn en het venster stelt de superuser in bij
**Geavanceerde instellingen**, onderwerp Updates (`UPDATE_CHECK_MINUTES`, `UPDATE_LINE`,
`UPDATE_WINDOW`; de kaart verwijst er; zie [Geavanceerde instellingen](advanced-settings.md)). Het venster is maximaal zeven blokken
zoals `mon 02:00-04:00, sat 01:00-05:00` in de tijdzone van het portaal, elk minstens 30
minuten. Binnen een blok dient de server zelf een automatische update in en voert de updater
hem uit; daarbuiten wacht hij op het volgende blok. Een verzoek dat u zelf indient, houdt het
venster nooit tegen. In een productie-installatie werkt automatisch bijwerken alleen met een
ingesteld venster.

<!-- field: check_now -->
### Nu controleren

De server controleert zelf op het interval dat onder de knop staat (standaard elk uur). **Nu
controleren** vraagt de worker om vroeger te controleren; de pagina toont dan *Controle
aangevraagd* tot de worker het gedaan heeft. De knop is niet beschikbaar zolang er al een
controle is aangevraagd.

## Bijwerken

Is er een nieuwere versie, dan zegt een kaart dat, met de toelichting bij de release. Onder
elke versie opent **Wat is er nieuw (release notes)** de publieke pagina bij die versie: wat er
nieuw, verbeterd en opgelost is, en onder *Let op bij het bijwerken* wat u eerst moet doen. Lees
dat deel voordat u bijwerkt. **Deze versie op GitHub** opent de release zelf. Wat de versie die
hier draait heeft gebracht, staat onder *Help → Release notes*, zonder het portaal te verlaten.
Het adres van de publieke pagina is de instelling *Adres van de publieke release notes*
(Geavanceerde instellingen, onderwerp Updates); is die leeg, dan staat er alleen de link naar
GitHub. Twee dingen om te weten:

- De boekingspagina's zijn tijdens de update enkele seconden niet bereikbaar. Kies een rustig
  moment.
- Een update of herstel zet de onderhoudsmodus aan vóór de back-up en weer uit als het gelukt is
  of is teruggedraaid. Mislukt het helemaal, dan blijft de onderhoudsmodus aan (zie
  [Onderhoudsmodus](maintenance.md)).

<!-- field: apply_after -->
### Uitvoeren na

Onder elke versie neemt **Uitvoeren na** een datum en tijd (in de tijdzone van het portaal)
vanaf wanneer de updater het verzoek uitvoert, bijvoorbeeld vanavond om 23:00. Laat het leeg om
te beginnen zodra de updater het verzoek ziet (binnen een minuut). Het open verzoek zegt dan
vanaf wanneer de updater begint; tot dan kunt u het intrekken.

<!-- field: target -->
### Een versie kiezen

Er kunnen meerdere nieuwere versies worden aangeboden, de nieuwste bovenaan. Elke toont zijn
toelichting, of het een releasekandidaat is en wanneer hij is gepubliceerd. **Nu bijwerken naar
{version}** installeert de nieuwste; **Deze versie installeren** installeert de versie die u
kiest. Alleen nieuwere versies worden aangeboden: terug kan alleen met *Vorige versie
terugzetten*. U kunt één verzoek tegelijk indienen; zolang er een verzoek openstaat, wordt een
tweede geweigerd.

De toelichting heeft één regel per wijziging, met de titel van de wijziging. Een titel begint
met een type: `feat` is een nieuwe functie, `fix` een herstel, `docs` ontwerp of documentatie.
Een regel van het type `docs`, zoals `docs(adr): ...`, krijgt het label *ontwerp of
documentatie, niets gebouwd*: hij beschrijft een besluit, een ontwerp of een handleiding, en
geen scherm of functie die al werkt. Bestaat een versie alleen uit zulke regels, dan staat
boven de toelichting dat er niets verandert in hoe OpenPlanner werkt. Zo'n versie bijwerken kan,
maar levert geen nieuwe functie op. Het scherm zegt dit nooit van een versie zonder toelichting
of met een ingekorte toelichting. Het gaat af op de titels van de wijzigingen en vergelijkt met
de versie ervoor: slaat u bij het bijwerken versies over, lees dan ook de toelichting van de
versies ertussen.

## Het lopende verzoek

Na een verzoek tot bijwerken toont de kaart **Lopend verzoek** de stappen van de updater:
wachten tot de updater het oppakt, de versie downloaden, de handtekening controleren, een
back-up van de database maken en de nieuwe versie starten en controleren. Bij een herstel zijn
de stappen: back-up maken, de database terugzetten en starten. Elke stap is *nog niet*, *bezig*
of *klaar*. Gaat er iets mis, dan voegt de updater een stap toe om terug te draaien naar de
vorige versie en de back-up.

Meldt de updater bij een opgepakt verzoek 120 minuten geen stap (de instelling *Minuten voordat
een stille update wordt beëindigd*, bijvoorbeeld door een volle schijf), dan beëindigt de
applicatie het verzoek als *Mislukt*, zodat de volgende update kan starten.

De lijst werkt zichzelf bij: de updater kijkt elke minuut of er een verzoek is en meldt elke
stap, en de pagina neemt dat over zonder dat u hoeft te herladen. De pagina kondigt de huidige
stap aan voor schermlezers. Zonder scripts laadt **Stand bijwerken** de pagina opnieuw.

**Pauzeer verversen** zet het vragen van de pagina stil tot u **Hervat verversen** kiest, en de pagina zegt dat in woorden zolang het verversen stilstaat. Kon de pagina drie keer achter elkaar niet worden bijgewerkt, dan staat er in woorden dat wat u ziet verouderd kan zijn, en wordt dat één keer voorgelezen.

- **Verzoek intrekken** kan zolang de updater het verzoek nog niet heeft opgepakt.
- Heeft geen updater het verzoek na 10 minuten opgepakt, dan zegt een waarschuwing dat u moet
  controleren of de updater op de server is geïnstalleerd (zie het runbook).

Is het verzoek afgelopen, dan toont de kaart de uitkomst: *Geslaagd*, *Teruggedraaid*,
*Mislukt* of *Ingetrokken*, en bij terugdraaien of mislukken de reden: de handtekening is niet
geldig, het image is niet gevonden, de back-up is mislukt, de database kon niet worden
teruggezet, de nieuwe versie werd niet gezond, of de gevraagde versie draait daarna niet.
Mislukt ook het terugzetten, volg dan het runbook.

## Datamigraties

Sommige updates veranderen gegevens in veel rijen, bijvoorbeeld als een kolom door een andere
wordt vervangen. De update zelf bereidt dat alleen voor; de worker maakt het daarna op de
achtergrond af, in kleine porties, zodat het portaal bruikbaar blijft. Zolang zo'n stap niet af
is, staat de kaart **Datamigraties** op de pagina, met per stap de naam, de status (*Bezig* of
*Mislukt, wordt vanzelf opnieuw geprobeerd*) en hoeveel rijen klaar zijn. Een stap die mislukt
wordt vanzelf opnieuw geprobeerd na de instelling *Minuten voor een mislukte datamigratie
opnieuw wordt geprobeerd*; de instelling *Rijen per portie van een datamigratie* bepaalt hoeveel
één portie doet. De kaart verdwijnt als elke stap klaar is.

Een latere update die van zo'n stap afhangt, start niet zolang de stap niet af is (de updater
meldt de update als mislukt en draait terug). Wacht tot de kaart weg is en vraag de update dan
opnieuw aan. Een installatie die de versie overslaat waarin een stap is ingevoerd, heeft er nog
geen kaart voor: werk eerst bij naar die versie.

## Vorige versie terugzetten

Na een geslaagde update biedt een kaart aan om terug te gaan naar de versie die is vervangen.
Gegevens die sinds de update zijn ingevoerd blijven bewaard. Dit kan tot 24 uur na de update.
Daarna, of zonder recente update, staat de kaart er niet.

## De melding op elke pagina

Op elke beheerpagina meldt een balk dat er een nieuwere versie is, dat een verzoek loopt (met
de huidige stap) of wat de laatste uitkomst was. Kies **Naar updates** om hier te komen.
**Herinner me over 60 minuten** verbergt de balk 60 minuten, alleen in uw huidige sessie.

## Geschiedenis

De tabel toont elk verzoek en elke uitkomst met het tijdstip, wat er gebeurde (update of
herstel aangevraagd, geslaagd, mislukt of teruggedraaid, aanvraag ingetrokken), van welke
versie naar welke, en door wie: een persoon, het systeem (automatische updates), de updater op
de server of de server zelf buiten het portaal. Is de versie buiten het portaal gewisseld (door
het installatieprogramma of met de hand op de server), dan meldt een bericht dat. Dezelfde
gebeurtenissen staan in de auditlog; een link gaat naar de update-gebeurtenissen daar.

## Installaties zonder internet

Een installatie zonder route naar GitHub haalt releases uit releasebundels (het runbook,
*Offline updates*): de updater op de server kondigt de nieuwste bundel in zijn bronmap aan, en
deze pagina biedt die release dan aan zoals elke andere. Aanvraag, back-up, gezondheidscontrole en
terugdraaien zijn hetzelfde. Een bundel die is gewijzigd of niet is ondertekend door de
release-workflow wordt geweigerd (`signature_invalid`); er wordt niets van geladen.
