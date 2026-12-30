# Koppelingen

Dit scherm toont de staat van de koppelingen met Webex (videomeetings) en Webex Contact Center
(WxCC) voor de hele installatie. U opent het met **Koppelingen** in het menu. Alleen de
superuser ziet het. Geheimen staan versleuteld opgeslagen en worden nooit getoond.

Bovenaan staat **Zo test u de koppelingen**: de controles in de volgorde waarin u ze doet,
elk met een link naar de kaart. Drie ervan zijn knoppen op dit scherm: **Service App
controleren**, **Registraties controleren** en **Aflevering testen**. Geen van de drie verandert
een afspraak. Alleen het registreren en het opruimen van webhooks blijven op de opdrachtregel
van de webcontainer (runbook, *Webex meetings and Webex Contact Center*, stap 4 en 8).

## Webex Service App

De kaart toont of de Service App verbonden is, tot wanneer het toegangstoken en het
verversingstoken geldig zijn, en of Webex Contact Center verbonden is. *Nog niet gebruikt*
betekent dat er nog geen token is opgevraagd.

Loopt het verversingstoken bijna af, dan staat bovenaan het scherm een waarschuwing met de
datum. Maak vóór die datum een nieuw token, zoals het runbook beschrijft; anders kunnen er
geen meetings en werkitems meer worden aangemaakt.

## Koppelingen per organisatie

Een tabel met één rij per organisatie toont de stand van elke dienst: de **Webex-verbinding**
(Meetings), het **contactcenter**, **e-mail**, **sms** en de **Webex-bot** voor meldingen. De
stand staat er altijd in woorden:

- **Eigen verbinding**: de organisatie gebruikt haar eigen gegevens, en die zijn compleet.
- **Onvolledig**: er zijn eigen gegevens opgeslagen, maar er ontbreekt iets, zoals een geheim. Het
  contactcenter zet dan geen taken klaar bij de installatie: ze wachten tot de verbinding compleet
  is.
- **Via de installatie (standaard)**: de organisatie heeft geen eigen Webex-verbinding of geen
  eigen mailserver en gebruikt de Service App of de mailserver van de installatie. Dat blijft zo
  tot ze een eigen verbinding heeft.
- **Via de installatie (tijdelijk)**: de organisatie heeft geen eigen contactcenter en gebruikt dat
  van de installatie. Een volgende versie biedt dat niet meer; richt het eigen contactcenter in
  voordat u bijwerkt.
- **Niet gebruikt**: geen eigen gegevens en niets van de installatie om op terug te vallen.

De naam van de organisatie leidt naar haar scherm **Koppelingen**, waar u alles instelt en test
(zie [Koppelingen van de organisatie](organisation-integrations.md)). Op dit scherm wijzigt u
niets van een organisatie.

## Service App controleren

<!-- field: service_app_check -->
### Knop Service App controleren

De knop doet elke soort aanroep die OpenPlanner naar Webex en WxCC doet, zonder iets te
veranderen: WxCC weigert een lege taak en een onbekend taak-id, en dat is het verwachte
antwoord. Per aanroep toont de tabel de HTTP-status en een uitslag:

- **OK**: de aanroep slaagt.
- **Mislukt**: een verplichte aanroep mislukt. Lees de toelichting; bij een 401 of 403 staat
  daar de scope die waarschijnlijk ontbreekt. Zie het runbook (Service App).
- **Waarschuwing**: een aanroep die niet verplicht is, mislukt.

De uitslag blijft staan met het tijdstip van de laatste controle. De controle komt ook in de
auditlog, als geslaagd of mislukt. Ook als de onderhoudsmodus aanstaat kunt u hem gebruiken,
om een herstelde koppeling te testen. Is er nog niet gecontroleerd, dan toont het scherm het
alternatief op de opdrachtregel (`python -m app.cli wxcc-check`).

## Gezondheid en laatste meldingen

Hoe het met de koppelingen gaat. **Laatste melding per platform** zegt wanneer Webex en het
contactcenter voor het laatst iets meldden, welk soort melding en wat OpenPlanner ermee deed
(`recorded` vastgelegd, `duplicate` al eerder binnen, `unknown` niet van OpenPlanner,
`ignored` niet nodig). Komt er lang niets terwijl er gesprekken zijn, dan staat de webhook
waarschijnlijk uit.

**Gezondheid per organisatie** wordt elke paar minuten door het achtergrondproces berekend uit
de verzoeken die OpenPlanner zelf deed in het laatste kwartier:

- **In orde**: weinig of geen mislukte verzoeken.
- **Verstoord**: meer dan een kwart mislukt (instelling *Verstoord boven dit aandeel*).
- **Onbereikbaar**: meer dan driekwart mislukt, het vernieuwen van het token van de Service App
  mislukte, of de proef-werkopdracht van de groepscontrole kwam niet rond.
- **Onbekend**: minder dan drie verzoeken; te weinig om iets over te zeggen.

Een verstoorde of onbereikbare koppeling is een melding op het overzicht en in de banner. Ze
gaat pas weer naar *In orde* na tien minuten zonder fouten (instelling *Hersteld na*).

Taken die het contactcenter niet terugmeldde, loopt OpenPlanner zelf na: een taak die na de
starttijd te lang *in wachtrij* of *verbonden* blijft, vraagt het achtergrondproces op bij het
contactcenter. Wijkt die af, dan komt dat met `reconciled` op de tijdlijn van de afspraak en
volgt de melding *Meldingen van het contactcenter*: kijk dan bij de registraties hieronder.

## Meldingen aan beheerders

**Opnieuw inloggen.** Dit is nodig voor een wijziging bij de meldingen. U moet kort geleden zelf
uw wachtwoord of tweede factor hebben ingevoerd, ook als u al in het portaal werkt. Zo kan iemand
met een gestolen sessie dit niet doen. U gaat eerst naar het inlogscherm, of de pagina toont
**Opnieuw inloggen**: gebruik dat voordat u het formulier invult. De login telt daarna 60 minuten,
tenzij de superuser een kortere tijd koos.
Heeft uw installatie gekozen wie zulke wijzigingen goedkeurt, dan wachten de meeste daarna op
[Goedkeuringen](approvals.md).

De adressen en de Webex-bot voor meldingen van het hele platform (updates, certificaten, het
achtergrondproces, verzoeken zonder organisatie). Ze werken zoals bij een organisatie: zie
[Koppelingen van de organisatie](organisation-integrations.md). Het aanmaken van de bot is stap 11 van
[Contactcenter inrichten](contact-center-setup.md).

### Twee bevestigde ontvangers

Een adres op de lijst bewijst niet dat iemand de meldingen leest. Daarom vraagt OpenPlanner het:

1. Voeg twee adressen toe, van twee verschillende mensen. De kaart stelt als eerste adres dat van
   de eerste superuser voor die inlogde.
2. Kies bij elk adres **Testmelding sturen**.
3. De ontvanger opent de link in dat bericht en kiest **Bevestigen**. De kolom **Bevestigd** toont
   tot wanneer dat geldt.

De link werkt één keer en een beperkte tijd. Vóór de bevestiging afloopt, vraagt OpenPlanner het
de ontvanger zelf opnieuw (instelling *Bevestiging van een ontvanger geldt*, standaard 180 dagen).
Verandert u de mailserver of de bot, dan vervalt de bevestiging: stuur daarna een
nieuwe testmelding. Zijn er minder dan twee bevestigd, dan staat dat als waarschuwing op deze kaart, op het overzicht
en op **Systeemstatus**. Er wordt niets geblokkeerd: ook een adres dat niet bevestigde, krijgt de
meldingen. OpenPlanner ziet twee adressen, niet of er twee mensen achter zitten.

Haalt u een adres weg, dan krijgt dat adres nog één laatste bericht en horen de andere adressen het
ook. Dat geldt ook voor de Webex-ruimtes als u de bot vervangt of verwijdert, en voor de
e-mailadressen als u de mailserver wijzigt: zij krijgen het bericht nog via de oude weg. De tekst van dat laatste
bericht ligt vast.

## Webhooks

De twee adressen die de meldingen van Webex en WxCC ontvangen, elk met de vermelding of er een
geheim is ingesteld. Een adres zonder geheim staat uit. Registreer de adressen bij de
platforms met `python -m app.cli register-webhooks`.

## Registraties bij Webex en WxCC

Een lijst van alle webhooks en abonnementen bij de platforms die naar OpenPlanner verwijzen,
met hun staat bij de laatste controle:

- **Actueel**: in orde.
- **Verouderd**: staat er nog, maar klopt niet meer. De reden staat onder de staat: een ander
  adres (een oude tunnel of basis-URL), geen hostfilter, een hostaccount dat geen groep
  gebruikt, een gebeurtenis die OpenPlanner niet gebruikt, inactief, of een dubbele.
- **Niet van OpenPlanner**: hoort bij een andere toepassing en blijft met rust.

Onder **Ontbreekt** staan registraties die er zouden moeten zijn maar er niet zijn. De knop
**Registraties controleren** vraagt de lijst opnieuw op bij Webex en WxCC en verandert daar
niets; op de opdrachtregel doet `python -m app.cli webhooks-list` hetzelfde. De knop staat er
pas als de Service App en `WEBEX_WEBHOOK_SECRET` zijn ingesteld. Verouderde registraties ruimt
u op met `python -m app.cli webhooks-reset` (runbook, *Webex meetings and Webex Contact
Center*, stap 8).

## Afleveringstest

Ondertekende testberichten via het webhookadres naar OpenPlanner zelf, met onbekende ids zodat
er geen afspraak verandert. Per adres en test zegt het resultaat of het bericht is afgeleverd
en gecontroleerd, geweigerd zoals het hoort (een verkeerde handtekening), of wat er misgaat:
een handtekening die afwijkt van het geheim van de webcontainer, controle die uitstaat, een
adres dat OpenPlanner niet bereikt, een fout in tunnel of proxy, of een adres dat niet
bereikbaar is. De knop **Aflevering testen** stuurt de berichten opnieuw; op de opdrachtregel
doet `python -m app.cli webhooks-health` hetzelfde. Zonder webhookgeheim staat het adres uit en
is er niets te testen: de kaart **Webhooks** noemt dan de variabele die in de omgeving moet.
Een afgeleverd ondertekend testbericht toont ook het adres waarvan de applicatie de aanroep zag
komen: lees dat voordat u op een lijst met toegestane netwerken vertrouwt, want de lijst moet het
adres bevatten dat de keten voor de applicatie bewaart (`docs/runbook.md`, *Webhooks behind your
own proxy or ingress*). Hebben de webhooks een eigen naam, dan vraagt een extra regel de naam van
de portal om het adres van het videoplatform met een verkeerde handtekening: die mag geen
webhooks serveren, en een fout daar betekent dat de naam van de portal ze nog aanneemt.
Is het webhookadres geen https-adres, dan staat op deze kaart een waarschuwing: Webex en WxCC
roepen alleen openbare https-adressen aan, dus ze leveren daar niet af, ook als de test slaagt.

## Groepen

Een tabel van alle groepen met of video aanstaat en of werkitems naar WxCC gaan (met de
routeringswaarde). De naam van de groep leidt naar de instellingen, waar u dit wijzigt.
