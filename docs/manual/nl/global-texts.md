# Teksten van het platform

De superuser kan elke tekst van OpenPlanner voor het hele platform aanpassen, in elke taal, en
kan een vertaling toevoegen met een `.po`-bestand. U opent het scherm met **Platform → Geavanceerde
instellingen → Teksten**.

De volgorde waarin een tekst wordt gekozen is:

1. de eigen tekst van een groep, ingesteld bij [de berichtteksten van de groep](group-settings.md);
2. de eigen tekst van de organisatie, ingesteld bij [de teksten van de organisatie](organisation-texts.md);
3. de tekst van het platform, ingesteld op dit scherm;
4. de tekst die met OpenPlanner wordt meegeleverd.

Een tekst die u hier aanpast, geldt voor elke organisatie die er geen eigen tekst voor heeft.

## De talen

De eerste pagina toont de talen en hoeveel teksten elke taal heeft. Een tekst telt als vertaald
als de taal er een tekst voor heeft, meegeleverd of hier ingesteld. Nederlands is de bron: elke
andere taal wordt aan de Nederlandse teksten gehouden.

## Een taal toevoegen

Onder de lijst voeg je een taal toe. Vul de **taalcode** in (de code die een browser stuurt, zoals
`de`, `fr` of `pt-br`) en, als je wilt, de **naam in die taal** zoals bezoekers hem in de taalkeuze
zien (`Deutsch`); leeg laten neemt de naam uit de taalgegevens van het platform. OpenPlanner weigert
een code waarvoor het geen gegevens heeft (maandnamen, weekdagen, datums).

Een nieuwe taal staat **uit**. Ze heeft geen meegeleverde teksten: schrijf of importeer ze eerst
(de onderdelen hieronder werken voor elke taal) en kies dan **Zet aan**. Vanaf dan staat de taal in
de taalkeuze van de pagina's voor deelnemers en van het portaal, bij de teksten van de
organisaties en als standaardtaal van een organisatie. Wat nog niet vertaald is, toont Nederlands,
nooit een sleutel. **Zet uit** haalt de taal weer weg en bewaart de teksten. Een taal die uitstaat
kun je met haar platformteksten **verwijderen** (teksten van organisaties in die taal blijven
bewaard en worden niet getoond). Een taal die een organisatie als standaardtaal gebruikt, kun je
niet uitzetten of verwijderen zolang die organisatie niet een andere taal kiest. Nederlands en
Engels staan altijd aan en kun je hier niet wijzigen.

Hoeveel talen erbij mogen is een instelling van het platform (**Geavanceerde instellingen →
Waarden**). Het taalkenmerk van de widget en de taal van de contactgegevens blijven Nederlands of
Engels en vallen voor elke andere taal daarop terug.

## Een tekst aanpassen

Open een taal, kies een onderdeel (de eerste woorden van de sleutels, bijvoorbeeld `booked` of
`admin.settings`) of zoek een woord in een sleutel of tekst. De teksten staan met 25 per pagina.
Pas een tekst aan en kies **Opslaan**; de wijziging geldt binnen ongeveer vijf seconden voor
nieuwe pagina's en berichten. E-mails die al zijn verstuurd veranderen niet. Maak een veld leeg,
of zet er de meegeleverde tekst in, om de meegeleverde tekst terug te krijgen. Sla uw wijzigingen
op voordat u naar de volgende pagina gaat.

Onder elk veld ziet u of de tekst een eigen tekst van het platform is, welke plaatshouders hij
gebruikt en, bij een andere taal dan Nederlands, de Nederlandse tekst. Een tekst moet **precies**
de plaatshouders van de Nederlandse tekst gebruiken, zoals `{date}`: OpenPlanner vult ze in, en
een pagina werkt niet zonder. Een tekst heeft hooguit 2000 tekens en een regeleinde alleen waar
de Nederlandse tekst er een heeft. Teksten zijn gewone tekst: opmaak zoals `<b>` wordt getoond
zoals het er staat, niet uitgevoerd.

Ook andere teksten dan die voor deelnemers kunnen worden aangepast, zoals de knoppen en de
schermen van dit portaal. Een wijziging daar geldt voor iedereen die die taal leest.

## Vertalen met een .po-bestand

Kies **.po-bestand downloaden** bij een taal. Het bestand bevat elke tekst van het platform, met
de tekst die geldt als vertaling en de Nederlandse tekst als commentaar erboven, zodat een
vertaler in Poedit of Weblate kan werken. Upload het vertaalde bestand met **Uploaden en
opslaan**.

- Alleen vertaalde regels worden overgenomen. Een regel zonder vertaling, en een sleutel die
  het bestand weglaat, blijft zoals hij is.
- Een tekst die gelijk is aan de meegeleverde tekst wordt niet als eigen tekst opgeslagen: hij
  haalt de platformtekst van die sleutel weg, als die er was.
- Eén regel die niet mag (een onbekende sleutel, een lege tekst, een te lange tekst of een tekst
  met andere plaatshouders) weigert het hele bestand: er wordt niets opgeslagen, en de melding
  noemt de sleutel.
- Een bestand downloaden en weer uploaden verandert niets.
- De maximale bestandsgrootte is een instelling van het platform (**Geavanceerde instellingen →
  Waarden**).

Voor een wijziging is een recente aanmelding nodig. Elke wijziging staat in het auditlog met de
taal en de namen van de gewijzigde teksten, niet met de teksten zelf. Zet geen persoonsgegevens
in een tekst: alle deelnemers zien dezelfde tekst.

## In het configuratiedocument

De talen die u hebt toegevoegd en de eigen teksten van het platform zijn onderdeel van het
configuratiedocument (**Geavanceerde instellingen → Configuratiepakket**), onder `platform`:
`languages` noemt elke taal met haar code, haar naam in die taal zelf en of ze aan staat, en
`texts` bevat de teksten per taal en sleutel. Dezelfde regels als op dit scherm gelden: een tekst
houdt de plaatsaanduidingen van de Nederlandse tekst, een taal heeft een code waarvoor het
platform gegevens heeft, en een taal die een organisatie als standaard heeft kan niet worden
uitgezet of verwijderd. Een taal wordt pas verwijderd als ze uit staat: zet haar uit in het ene document en verwijder
haar in het volgende. Een document kan een taal en haar teksten in één keer toevoegen. Een taal
weglaten in de modus *vervangen* verwijdert ook haar teksten, dus lees het plan voordat u het
toepast. Alleen de superuser kan dit deel wijzigen, met een recente aanmelding, en het document
van een organisatie bevat het nooit.
