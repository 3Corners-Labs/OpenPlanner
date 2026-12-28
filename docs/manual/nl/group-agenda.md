# Agenda van de groep

De agenda laat per tijdslot zien hoeveel medewerkers er zijn en hoeveel afspraken er staan.
U opent hem via het tabblad **Agenda** van een groep. Iedereen die de afspraken van de groep
mag zien, kan de agenda openen: groepsbeheerders, organisatiebeheerders en de superuser, en
een eigen rol met het recht om afspraken te bekijken.

Het aantal medewerkers komt uit de bezetting van de groep: de vaste blokken, de
uitzonderingen, de feestdagen en een noodsluiting. Verandert u de bezetting, dan ziet u het
meteen in de agenda.

## Dagoverzicht

Elk tijdslot van de dag staat in een eigen blok, met de tijd, het aantal medewerkers en het
aantal bevestigde afspraken. Daaronder staan de afspraken met de voornaam van de deelnemer,
de stand van de videomeeting (met daaronder het Webex-meeting-ID) en de contactcentertaak. De
volledige naam, het e-mailadres en het telefoonnummer staan alleen op de detailpagina van een
afspraak (**Details**), en ook daar pas als u erom vraagt (zie *De deelnemer bereiken*).

- **Gesloten**: een noodsluiting valt over dit tijdslot.
- **Buiten de bezetting**: er staat hier alleen een geannuleerde of afgelopen afspraak; de
  bezetting heeft op dit moment geen tijdslot meer.
- **Direct gesprekken**: gesprekken die zonder afspraak zijn gestart, staan onderaan.

Met **Vorige dag**, **Vandaag** en **Volgende dag** bladert u. **Weekoverzicht** opent de
week van de gekozen dag.

### De stand van de meetings blijft actueel

De kolommen **Meeting**, **Medewerker** en **Deelnemers** verversen zichzelf, zonder dat de
pagina opnieuw laadt. Een schermlezer hoort daarbij één korte zin ("Status bijgewerkt: 1
gesprekken bezig, 0 niet opgepakt"); de focus verspringt alleen als die in de tabel stond.
Vandaag en in de toekomst gebeurt dat elke 30 seconden; een dag in het verleden verandert
niet meer en ververst dus niet. De superuser stelt de 30 seconden in bij de
platforminstellingen (**Meetingstatus in de agenda verversen**, 10 tot 300 seconden).

De stand komt in de eerste plaats van Webex zelf, dat een gebeurtenis stuurt zodra een meeting
begint of eindigt of iemand erbij komt of weggaat. Komt zo'n gebeurtenis niet aan, dan vraagt
OpenPlanner Webex om de stand zodra die ouder is dan de verversingstijd, en alleen voor
afspraken die een lopende meeting kunnen hebben: bevestigd, met een meeting, vanaf 15 minuten
voor het begin tot 30 minuten na het einde. Een gemiste gebeurtenis ziet u dus binnen een halve
minuut gecorrigeerd. In **Verloop** staat zo'n gebeurtenis met de toevoeging *polled*.

Werkt Webex niet, dan blijft de agenda zoals hij was. Op de detailpagina van de afspraak staat
bij **Verloop** een gebeurtenis *Koppeling mislukt* met de code (bijvoorbeeld
`polled:rejected_403`) en, onder *Antwoord van Webex*, wat Webex zelf als reden gaf. Dat
staat er één keer per soort fout, niet bij elke verversing.

Werkt uw browser zonder scripts of staat JavaScript uit, dan staat de agenda er zoals hij
laadde en ververst de link **Vernieuwen** hem.

**Pauzeer verversen** zet het vragen van de pagina stil tot u **Hervat verversen** kiest, en de pagina zegt dat in woorden zolang het verversen stilstaat. Kon de pagina drie keer achter elkaar niet worden bijgewerkt, dan staat er in woorden dat wat u ziet verouderd kan zijn, en wordt dat één keer voorgelezen.

## Een afspraak uitzoeken

Op de detailpagina van een afspraak (**Details**) staat alles wat nodig is als een
videogesprek of contactcentertaak niet goed gaat:

- **Meeting-ID**: het eigen ID van de Webex-meeting, om aan Webex-support door te geven. Het
  blijft staan als een deelnemer stopt met wachten op een direct gesprek: OpenPlanner blijft de
  meeting volgen zolang de medewerker erin zit, en de plaats van dat gesprek blijft bezet tot
  Webex het einde van de meeting meldt.
- **Verloop**: wat er met de meeting en de taak gebeurde. Achter elke gebeurtenis staat de
  versie van OpenPlanner die haar schreef. Op een testomgeving die vaak bijwerkt, ziet u zo of
  een fout van een oudere versie komt. *Versie onbekend* betekent: geschreven voordat
  OpenPlanner de versie bewaarde.
- **Alle stappen**: één lijst met de gebeurtenissen, de taken en de verzoeken van de
  afspraak, op volgorde van tijd. Een taak staat op het moment dat hij draaide of gepland is. Met
  *Alleen problemen* blijft over wat misging: een mislukte meeting, proefmeeting of taak, een
  taak die niet beëindigd kon worden, een afspraak die naar de eigen wachtrij uitweek, een
  integratiefout, een mislukte taak (bijvoorbeeld een bericht dat niet aankwam), een geweigerd of
  mislukt verzoek en de melding dat niemand in het proefgesprek kwam. Elke stap die misging
  heeft het woord *Probleem*, niet alleen een kleur.
- **Proefgesprek, niemand binnen**: een waarschuwing boven het verloop. Die verschijnt als de
  deelnemer de link van het proefgesprek volgde en Webex na de ingestelde wachttijd (zie de
  instellingen van de organisatie) niemand in het gesprek meldde, meestal een gast in de lobby
  of bij de vraag over de app. Een medewerker in het proefgesprek telt niet als de deelnemer. De
  waarschuwing verdwijnt zodra de deelnemer binnenkomt.
- **Nog geen meeting**: heeft een actieve afspraak geen meeting, dan staat boven de
  contactgegevens een melding met de reden: de dienst heeft geen video, de groep heeft geen
  Webex-host, er is geen Webex-verbinding om hem mee aan te maken (de organisatie heeft geen
  eigen verbinding en de installatie geen Service App), de taak is gepland of loopt, is mislukt,
  is klaar zonder meeting, of er staat geen taak. Op de eerste twee na zijn het waarschuwingen;
  los de genoemde oorzaak op en gebruik **Opnieuw proberen** bij de taak (ADR 0139).
- **Achtergrondtaken**: elke taak van de afspraak (videomeeting, contactcentertaak, berichten,
  persoonsgegevens verwijderen) met het geplande tijdstip, de stand, het aantal pogingen en de
  foutcode. Is de videomeeting of de contactcentertaak mislukt, dan staat er **Opnieuw
  proberen**. Die knop ziet u als u afspraken van de groep mag wijzigen. De worker voert de
  taak binnen een minuut uit; vernieuw de pagina voor de uitkomst. Een taak die niets hoefde te
  doen (de meeting bestond al, of de groep gebruikt de eigen wachtrij) staat in het logboek als
  *Overgeslagen* met de reden, niet als geslaagd.
- **Verzoeken aan Webex en Webex Contact Center**: elke oproep die OpenPlanner voor de afspraak
  deed, met het antwoord (statuscode), de duur, de *tracking-id* en de versie. De tracking-id
  geeft u door aan Cisco-support als Webex de fout moet uitzoeken. Er staan geen
  persoonsgegevens in. Deze verzoeken worden standaard 30 dagen bewaard.

## De deelnemer bereiken

Op de detailpagina staan de contactgegevens van de deelnemer niet zomaar: u ziet ze pas als u
**Contactgegevens tonen** kiest. Dan staan er de voor- en achternaam, het e-mailadres en het
telefoonnummer, als de deelnemer dat opgaf (anders staat er *Niet opgegeven*). Met een klik op
het nummer of het adres belt of mailt u vanuit uw eigen programma.

- Toon ze alleen als u de deelnemer moet bereiken, bijvoorbeeld als een afspraak niet meer kan
  worden gewijzigd (zie *Afspraken wijzigen*). Wie de pagina opent om een storing uit te
  zoeken, ziet ze niet.
- Elke keer dat u ze toont, legt het auditlog vast wie dat deed, bij welk team en bij welke
  afspraak (*Contactgegevens van de deelnemer getoond*). De gegevens zelf staan er niet in.
- Toont één persoon de contactgegevens binnen een uur vaker dan de grens van het platform
  (standaard 20 keer), dan komt er één waarschuwing in het auditlog: *Veel verzoeken om
  contactgegevens door één persoon*, met wie het was en hoe vaak. Ook dezelfde afspraak opnieuw
  telt mee. Het tonen gaat gewoon door; de superuser stelt de grens in (zie
  [Geavanceerde instellingen](advanced-settings.md)).
- Er is een recente login voor nodig, net als voor een wijziging (standaard hooguit 60 minuten
  oud). Is die van u ouder, dan gaat u eerst langs de inlogpagina en komt u terug op deze
  pagina; kies dan opnieuw **Contactgegevens tonen**. Houdt uw organisatie u ingelogd, dan merkt
  u daar weinig van.
- Na veel verzoeken (standaard 50 binnen 24 uur) logt het platform u op elk apparaat uit en vraagt
  het om echt in te loggen, met uw wachtwoord of tweede factor. Daarna gaat u verder met een
  nieuwe telling. Uw beheerder krijgt een melding. Sla open werk op andere apparaten op tijd op.
- Met **Contactgegevens verbergen** haalt u ze weer van het scherm, bijvoorbeeld voordat u een
  schermafdruk maakt voor Webex-support.
- Alleen de knop op de pagina zelf toont ze. Opent u de pagina via een gedeelde link (in een
  mail of chat), een bladwijzer of een link op een andere website of pagina, dan staan ze er
  niet en komt er niets in het auditlog; kies dan zelf **Contactgegevens tonen**. Toont ook de
  knop ze niet, dan geeft uw browser of het netwerk niet door vanaf welke pagina u kwam (de
  *referrer*); vraag uw beheerder dat voor het portaal toe te staan.
- Zijn de persoonsgegevens van de afspraak verwijderd (zie
  [Gegevensvelden en persoonsgegevens](data-fields.md)), dan staat dat er en is er niets meer
  te tonen.

Iedereen die de afspraken van de groep mag zien, kan ze tonen. De rol Compliance en privacy kan
dat nooit, en medewerkers in de wachtrij zien alleen de voornaam.

## Weekoverzicht

Een tabel met de tijden in de rijen en de dagen van maandag tot en met zondag in de kolommen.
Elke cel noemt het aantal medewerkers en afspraken en opent dat tijdslot in het dagoverzicht.
Een streepje betekent dat er op die dag geen tijdslot is. Het weekoverzicht toont alleen
aantallen, geen namen.

## Tekorten

Een tijdslot met meer bevestigde afspraken dan medewerkers heeft een **tekort**. Dat gebeurt
als u de bezetting verlaagt nadat er al is geboekt: afspraken blijven altijd staan. Een
tekort staat er in woorden bij (**Tekort: 1**) met een waarschuwingsteken, nooit alleen als
kleur.

Het overzicht van de groep, de pagina's **Bezetting**, **Afwijkende bezetting** en **Feestdagen**
en het dashboard melden hoeveel tijdsloten in de komende 14 dagen een tekort hebben, met een
link naar het eerste. Zo ziet u direct na een wijziging van de bezetting of die een tekort
geeft.

Een tekort lost u op door de bezetting weer te verhogen, of door afspraken te wijzigen (hieronder).

## Niet bevestigde afspraken

Een nieuwe afspraak wacht tot de deelnemer haar bevestigt met de link in de e-mail. In het
dagoverzicht en bij de afspraak zelf staat dan **Niet bevestigd, uiterlijk** met het moment
waarop de afspraak vervalt als niemand bevestigt. Zo'n afspraak houdt haar plek vast: bij het
tijdslot staat hoeveel van de afspraken nog niet bevestigd zijn, en ze tellen mee voor tekorten.
Met **Alleen niet bevestigd** ziet u alleen deze afspraken; **Alle afspraken** toont weer alles.

Belt de deelnemer, dan kunt u met het recht **Boekingen wijzigen** kiezen voor **Bevestigen
namens deelnemer**. De deelnemer krijgt dan dezelfde bevestiging met alle gegevens als na het
eigen bevestigen, en het auditlog legt vast wie bevestigde. Na het moment van vervallen kan dat
niet meer.

Een niet bevestigde afspraak kunt u ook **Verplaatsen** of **Annuleren** zoals een bevestigde.
Een verplaatste afspraak blijft niet bevestigd en krijgt een nieuw moment van vervallen. Om een
nieuwe tijd vragen kan niet: die afspraak vervalt vanzelf als niemand bevestigt.

## Afspraken wijzigen

Met het recht **Boekingen wijzigen** (groepsbeheerders, organisatiebeheerders en een eigen
rol Planner) staan in het dagoverzicht bij elke afspraak die nog kan worden gewijzigd de links
**Verplaatsen** en **Annuleren**. De deelnemer krijgt van elke wijziging altijd bericht: per
e-mail, en per sms als de deelnemer een telefoonnummer opgaf. U logt daarvoor soms opnieuw in.

Een afspraak kan niet meer worden gewijzigd als die binnen de tijd van **Wijzigen door een
planner** begint (instelling van de groep, standaard 60 minuten), als die al naar het
contactcenter is gegaan, als die al in de wachtrij is opgepakt, of als die al is geannuleerd. Neem dan zelf contact op met de
deelnemer: kies bij de afspraak **Details** en dan **Contactgegevens tonen** (zie *De deelnemer
bereiken*).

### Verplaatsen

Kies een vrij tijdslot van hetzelfde team in de komende 28 dagen. De deelnemer krijgt een bericht
met de nieuwe tijd en een nieuwe link om zelf nog te wijzigen. Heeft het gekozen tijdslot
daarna meer afspraken dan medewerkers, dan vraagt OpenPlanner u dat eerst te bevestigen met
het vinkje **Ik accepteer dat het nieuwe tijdslot dan meer afspraken dan medewerkers heeft**.

### Annuleren

Kies een van de vaste redenen: **Te weinig medewerkers**, **Technische storing** of
**Onvoorziene omstandigheden**. De deelnemer leest de bijbehorende tekst in het bericht. U kunt
zelf geen tekst typen; de organisatie past de woorden aan bij **Berichtteksten**, onder
**Redenen bij wijzigingen door een planner**.

### Veel nieuwe afspraken nakijken

Een bot kan een groep vol boeken met afspraken van mensen die niet bestaan. U krijgt dan de
melding *Veel meer boekingen dan gebruikelijk*. De titel van die melding opent **Nieuwe afspraken
nakijken**; u vindt het scherm ook als link in het dagoverzicht, met hetzelfde recht als
verplaatsen en annuleren.

1. Kies de periode waarin de afspraken zijn gemaakt: 24 uur, 3, 7 of 28 dagen.
2. Kijk bij **Wat deze afspraken gemeen hebben**. U ziet wat drie of meer afspraken delen: nooit
   bevestigd via de e-mail, gemaakt in dezelfde tien minuten of hetzelfde maildomein (het deel na
   de @). Met **Alleen deze tonen** ziet u alleen die afspraken; met **Tonen en aanvinken** staan
   ze ook meteen aangevinkt.
3. Vink aan wat weg moet en haal het vinkje weg bij wat echt lijkt. U ziet er 100
   tegelijk; met **Oudere afspraken** gaat u verder. Vinkjes gelden alleen voor wat u ziet.
4. Kies **Aangevinkte afspraken nakijken**. U ziet de gekozen afspraken nog één keer. Kies een
   reden en klik op **Annuleer deze afspraken**. Terugdraaien kan niet.

Elke deelnemer krijgt het gewone annuleringsbericht met de gekozen reden. Is een afspraak
intussen gewijzigd of alsnog bevestigd sinds u de lijst opende, of begint hij te
snel, dan slaat OpenPlanner die over en meldt dat.

Wat afspraken delen, is een aanwijzing en geen bewijs. Veel echte deelnemers gebruiken dezelfde
grote maildienst, en na een nieuwsbrief boeken er veel in dezelfde minuten. Twijfelt u, kijk dan
bij **Details** of bel de deelnemer. De melding verdwijnt niet door het annuleren: hij telt
gemaakte afspraken en eindigt vanzelf als er minder bijkomen.

### Om een nieuwe tijd vragen

Met **Om nieuwe tijd vragen** bij een afspraak kiest de deelnemer zelf een nieuwe tijd. De plek in
het tijdslot komt meteen vrij, dus het tekort verdwijnt direct. De deelnemer krijgt een bericht
met de reden en een link om een nieuwe tijd te kiezen, zonder de gegevens opnieuw in te
vullen. Drie dagen voor het verlopen volgt één herinnering. Kiest de deelnemer binnen 14 dagen na
de oorspronkelijke tijd niets, dan vervalt de afspraak; de deelnemer krijgt daarvan een kort
bericht en de persoonsgegevens worden een dag later verwijderd.

Bij een tijdslot met een tekort staat ook **Deelnemers om een nieuwe tijd vragen**. U ziet dan
eerst welke afspraken het betreft: de laatst gemaakte, zoveel als het tekort. Na uw
bevestiging krijgen precies die deelnemers de vraag. Is het tijdslot intussen veranderd, dan
toont OpenPlanner de nieuwe lijst en vraagt het u opnieuw te bevestigen.

De afspraken die op een nieuwe tijd wachten, staan in de lijst **Wacht op nieuwe tijd** bij de
agenda, met de oorspronkelijke tijd, de reden en de datum waarop de vraag vervalt. Ook daar
kunt u een afspraak zelf verplaatsen of annuleren.

### Een nieuwe tijd voorstellen

Met **Nieuwe tijd voorstellen** bij een bevestigde afspraak zoekt de assistent een vrije tijd
voor de deelnemer: eerst hetzelfde tijdstip op een andere dag, dan het kleinste verschil in
tijdstip, dan de dichtstbijzijnde dag. U kunt die tijd houden of een andere vrije tijd kiezen.
De oude plek komt meteen vrij; de voorgestelde tijd wordt voor de deelnemer vastgehouden en telt
in de agenda mee als niet bevestigd. De deelnemer krijgt het voorstel per e-mail (en sms als er
een telefoonnummer is) en kan de nieuwe tijd bevestigen, zelf een andere tijd kiezen of
annuleren. Zonder bevestiging verplaatsen we niets: na de termijn komt de vastgehouden tijd vrij
en kan de deelnemer nog zelf kiezen tot de vraag vervalt.

Bij een tijdslot met een tekort staat ook **Nieuwe tijden voorstellen**. U ziet per afspraak
(de laatst gemaakte, zoveel als het tekort) de voorgestelde tijd. Per afspraak kunt u een
andere tijd kiezen, de deelnemer zelf laten kiezen of de afspraak uitvinken. Alles gaat in één
keer; past een gekozen tijd intussen niet meer, dan verstuurt OpenPlanner niets en toont het de
lijst opnieuw. Met **Nieuwe tijden voorstellen voor deze dag** (dagoverzicht) of **voor deze week**
(weekoverzicht) beoordeelt u alle tijdsloten met een tekort in één keer; de assistent geeft twee
afspraken nooit dezelfde laatste plek. Een tijd zonder vrije medewerker stelt OpenPlanner niet voor.

In **Wacht op nieuwe tijd** staat bij een voorstel de voorgestelde tijd en tot wanneer die wordt
vastgehouden. Na een telefoongesprek kunt u daar **Bevestigen namens deelnemer** kiezen; de
deelnemer krijgt dan de bevestiging met de nieuwe tijd. Met **Voorstel intrekken** komt de
vastgehouden tijd vrij en wacht de afspraak verder op een tijd van de deelnemer.

Hoe lang een voorstel wordt vastgehouden, wanneer de herinnering gaat en hoe ver de assistent
zoekt, stelt de beheerder van de organisatie in bij de instellingen (onderwerp Planner).

### Automatische voorstellen

Een groep kan de assistent zijn voorstellen zelf laten versturen (groepsinstellingen,
**Voorstellen automatisch versturen**). Hij kijkt dan om de paar minuten naar de tijdsloten met
een tekort. Blijft een tekort de hele wachttijd van de groep precies hetzelfde, dan krijgen de
laatst gemaakte afspraken een voorstel, met de reden *bezetting*; verandert of verdwijnt het
tekort, dan begint het wachten opnieuw. Zijn er meer afspraken betrokken dan het maximum van de
groep, dan wordt er niets verstuurd en krijgen de planners daar één keer bericht van; het tekort
blijft in de agenda staan om op de gewone manier te bekijken.

### Tekort accepteren

Helpt er bijvoorbeeld een collega van een ander team, dan kiest u bij het tijdslot **Tekort
accepteren**. Het tekort telt dan niet meer mee in de meldingen. Veranderen daarna de
bezetting of de afspraken van dat tijdslot, dan verschijnt het tekort weer.

Elke wijziging staat in de auditlog met wie, welk team, het afspraaknummer en de reden. Doet
één persoon in een uur veel wijzigingen, dan meldt een systeemgebeurtenis dat aan de
beheerders.
